# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Compare native generations with a fixed external LLVM toolchain."""

import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


# Direct harness runs default to the shared compiler root used by Make.
compiler_root = Path(os.environ.get("XLLC_ROOT", "src/xllc.xlls"))


# Keep generation identities independent of the shared executable basename.
generations = {"stage-1": Path("build/stage-1/xllc"), "stage-2": Path("build/stage-2/xllc"),
	"final": Path("build/xllc")}


def digest(path):
	"""Identify the exact bytes even in a dirty checkout or source archive."""
	return hashlib.sha256(path.read_bytes()).hexdigest()


def native_reproduction():
	"""Build A with Stage 1 and B from A's IR, then exercise both expanders."""
	compare_generations(Path("build/reproduction"), native=False)


def native_fixpoint(out=Path("build/fixpoint")):
	"""Verify the shipping generations, keeping evidence in the caller's directory."""
	return compare_generations(out, native=True)


def compare_generations(out, *, native):
	"""Share expansion comparison and settings without changing how E13 builds B."""
	label = "native_fixpoint" if native else "native_reproduction"
	out.mkdir(parents=True, exist_ok=True)
	root = compiler_root
	bootstrap = Path("bootstrap/xllc.py")
	llvm = Path(os.environ.get("LLVM_BIN", ""))
	assembler = llvm / "llvm-as"
	lli = llvm / "lli"
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	link = clang + shlex.split(os.environ.get("LDFLAGS", ""))
	if native:
		# Compare the actual artifacts without rebuilding away a discrepancy.
		a, b, c = generations.values()
	else:
		# The independent reproduction still builds its own pair.
		a, b = out / "a", out / "b"
	first, second = out / "a.ll", out / "b.ll"
	commands = []

	# Isolate both providers from any override in the calling shell.
	embedded = os.environ.copy()
	embedded.pop("XLLC_BINDINGS_DIR", None)
	disk = dict(embedded, XLLC_BINDINGS_DIR=str(Path("bindings").resolve()))

	def run(*args, check=True, env=embedded):
		"""Retain the actual argument order and show tool diagnostics on failure."""
		commands.append(list(map(str, args)))
		result = subprocess.run(args, env=env, capture_output=True, timeout=120)
		if check and result.returncode:
			# Include driver and assembler errors without dumping the compiler IR.
			sys.exit(f"{label}: {args} failed: {result.stderr.decode(errors='replace')}")
		return result

	def link_native(executable):
		"""Use identical link flags and retain the actual linker's version banner."""
		result = run(*link, "-Wl,-v", executable.with_suffix(".bc"), "-o", executable)
		executable.with_suffix(".link.log").write_bytes(result.stdout + result.stderr)

	def expand(driver, source, target, env=embedded):
		"""Keep generated text on disk for byte comparison and failure diagnosis."""
		result = run(driver, "expand", source, env=env)
		if result.stderr or not result.stdout:
			# A missing module must never reuse an earlier run's successful output.
			sys.exit(f"{label}: unexpected output from {driver}: {result.stderr!r}")
		target.write_bytes(result.stdout)

	def compare(left, right):
		"""Identify the first differing byte, including strict prefix mismatches."""
		before, after = left.read_bytes(), right.read_bytes()
		if before != after:
			# Retain both expansion files for direct inspection.
			offset = next((i for i, pair in enumerate(zip(before, after)) if pair[0] != pair[1]),
				min(len(before), len(after)))
			sys.exit(f"{label}: {left} and {right} first differ at byte {offset}")

	# A failed rerun must never leave a previous successful comparison on display.
	(out / "record.json").unlink(missing_ok=True)
	if native:
		# Verify disk-built and embedded-built bitcode before invoking either compiler.
		compare(b.with_suffix(".bc"), c.with_suffix(".bc"))
		fingerprints = {name: digest(path) for name, path in generations.items()}
	else:
		# E13 builds its own A independently of Make's bootstrap and LLVM selection.
		run(sys.executable, bootstrap, "build", root, "-o", a.with_suffix(".bc"))
		link_native(a)
	expand(a, root, first, disk)
	if not native:
		# E13 deliberately bypasses the compiler's native assembler wrapper.
		run(assembler, first, "-o", b.with_suffix(".bc"))
		link_native(b)
	expand(b, root, second, disk)
	compare(first, second)
	# Compaction drops header comments. Compare exact IR within each provider.
	expand(a, root, out / "a.embedded.ll")
	expand(b, root, out / "b.embedded.ll")
	compare(out / "a.embedded.ll", out / "b.embedded.ll")

	# Inspect through A so every source identity can be hashed directly from disk.
	sources = json.loads(run(a, "inspect", root, "--json", env=disk).stdout)["sources"]
	# Both compilers must see the same header keys through distinct providers.
	other = json.loads(run(b, "inspect", root, "--json").stdout)["sources"]
	prefix = disk["XLLC_BINDINGS_DIR"] + "/"
	headers = [path.removeprefix(prefix) for path in sources if path.startswith(prefix)]
	if not headers or headers != [path.removeprefix("builtin/") for path in other if path.startswith("builtin/")]:
		# Equal output alone cannot distinguish accidental reuse of the disk override.
		sys.exit(f"{label}: disk and embedded header inventories differ")
	revision = None
	if shutil.which("git"):
		# Source archives can lack repository metadata even with git installed.
		revision = run("git", "rev-parse", "HEAD", check=False).stdout.decode().strip() or None
	record = {
		"revision": revision, "bootstrap_sha256": digest(bootstrap),
		"bindings": {"directory": disk["XLLC_BINDINGS_DIR"], "headers": headers,
			"embedded_sha256": digest(out / "b.embedded.ll")},
		"sources": [{"path": os.path.relpath(path), "sha256": digest(Path(path))} for path in sources],
		"python": sys.version, "target": run(*link, "-print-target-triple").stdout.decode().strip(),
		"tools": {}, "commands": commands, "fixtures": {},
		"host": sys.platform, "root": str(root), "llvm_bin": os.environ.get("LLVM_BIN", ""), "link": link,
		"ir_bytes": first.stat().st_size, "a_sha256": digest(first), "b_sha256": digest(second),
	}
	for tool in ([assembler], clang, [lli]):
		# Use the same binaries for version reporting and actual execution.
		record["tools"][str(tool[0])] = run(*tool, "--version").stdout.decode().strip()

	if native:
		# Use the shipping executable and retain its own evidence alongside both stages.
		record["bindings"]["bitcode_sha256"] = digest(c.with_suffix(".bc"))
		record["generations"] = {name: {"path": str(path), "sha256": fingerprints[name]}
			for name, path in generations.items()}
		third = out / "c.ll"
		expand(c, root, third, disk)
		compare(second, third)
		expand(c, root, out / "c.embedded.ll")
		compare(out / "b.embedded.ll", out / "c.embedded.ll")
		record["c_sha256"] = digest(third)
		verify_native_builds(run, out, generations, lli, record["fixtures"])
		for name, path in generations.items():
			# A simultaneous rebuild invalidates a comparison across toolchains.
			if digest(path) != fingerprints[name]:
				sys.exit(f"{label}: {path} changed during verification")
		(out / "record.json").write_text(json.dumps(record, indent=2) + "\n")
		print(f"{label}: {root}, {record['ir_bytes']} bytes, SHA-256 {record['a_sha256']}")
		return record

	# Compare shared examples including generic calls without requiring identical
	# instruction selection or generated names from the Python implementation.
	fixtures = ("plain", "variables", "scalar", "storage", "control", "literals",
		"calls", "skip", "buffer", "try", "include", "constants", "generic", "generic_inference", "generic_collections", "generic_aliases",
		"generic_storage", "generic_receivers")
	# The whitespace scanner reports the skipped byte count. Other examples return 42.
	cases = [(Path(f"tests/run/{name}.xlls"), 2 if name == "skip" else 42) for name in fixtures]
	cases.extend([(Path("tests/pass/headers.xlls"), None), (Path("tests/native/native_storage.xlls"), 0)])
	# Compare the native argument evidence and forwarded layouts against Stage 1.
	cases.append((Path("tests/native/generic_evidence.xlls"), 42))
	# Compare fixed initialization and aligned slot addresses across generations.
	cases.append((Path("tests/native/generic_slots.xlls"), 0))
	# Compare typed allocation, growth and rejection with the Python baseline.
	cases.append((Path("tests/fixtures/pilot/allocation.xlls"), 0))
	# Compare the G6 reserve path independently of later append and receiver syntax.
	cases.append((Path("tests/fixtures/pilot/reserve.xlls"), 0))
	# Compare the G7 reference snapshot through both rejected and successful growth.
	cases.append((Path("tests/fixtures/pilot/append.xlls"), 0))
	# Compare the same append path with a borrowed receiver and inferred layout.
	cases.append((Path("tests/fixtures/pilot/receiver.xlls"), 0))
	# Inferring the snapshot must preserve the same growth and alias behavior.
	cases.append((Path("tests/fixtures/pilot/collections.xlls"), 0))
	for path, expected in cases:
		# Stage 1 defines the observable result, including both output streams.
		bitcode = out / f"{path.stem}.bc"
		run(sys.executable, bootstrap, "build", path, "-o", bitcode)
		if expected is not None:
			# A shared failure in both compilers must not make the test pass.
			baseline = run(lli, bitcode, check=False)
			if baseline.returncode != expected:
				# Distinguish a broken baseline from a native translation failure.
				sys.exit(f"{label}: unexpected Stage 1 result for {path}: {baseline}")
		for driver in (a, b):
			# Both generations must independently produce externally valid IR.
			text = out / f"{path.stem}.{driver.name}.ll"
			expand(driver, path, text, disk if driver == a else embedded)
			run(assembler, text, "-o", bitcode)
			if expected is None:
				# Header declarations have no executable behaviour.
				continue
			actual = run(lli, bitcode, check=False)
			if (actual.returncode, actual.stdout, actual.stderr) != (expected, baseline.stdout, baseline.stderr):
				# Identify which generation differed without relying on IR naming.
				sys.exit(f"{label}: {driver} disagrees with Stage 1 for {path}: {actual}")
		record["fixtures"][str(path)] = expected

	# The real allocator still requires ptr(ptr). Only an explicit local
	# reference may reinterpret the typed slot, as exercised by native_storage.
	bad = out / "typed-slot.xlls"
	bad.write_text('&include "../../src/lib/array.xlls"\n'
		'; Passing the typed pointer slot directly must fail before assembly.\n'
		'define i1 @bad(ptr(i8) ~data, i64 ~cap) {\n'
		' &ret @array.reserve(&addr(~data), &addr(~cap), 0, 1, 1)\n}\n')
	for driver in (a, b):
		# Neither generation may silently erase the nested pointee annotation.
		result = run(driver, "expand", bad, check=False)
		if result.returncode != 1 or result.stdout or b"error[invalid_reference_argument]" not in result.stderr:
			# Reject a missing include or an unrelated expansion failure.
			sys.exit(f"{label}: missing slot mismatch from {driver}: {result}")
	(out / "record.json").write_text(json.dumps(record, indent=2) + "\n")


def verify_native_builds(run, out, drivers, lli, fixtures):
	"""Require working builds and specific failures from each named generation."""
	for name in ("control", "include", "storage"):
		# Execute control flow, source composition and pointer operations independently.
		source = Path(f"tests/run/{name}.xlls")
		for generation, driver in drivers.items():
			# Require fresh output even if a previous run left valid bitcode behind.
			target = out / f"{name}.{generation}.bc"
			target.unlink(missing_ok=True)
			result = run(driver, "build", source, "-o", target)
			if result.stdout or result.stderr:
				# A successful build has no diagnostic output.
				sys.exit(f"native_fixpoint: noisy build from {driver}: {result}")
			actual = run(lli, target, check=False)
			if (actual.returncode, actual.stdout, actual.stderr) != (42, b"", b""):
				# Matching incorrect behavior between generations must still fail.
				sys.exit(f"native_fixpoint: {driver} failed {source}: {actual}")
		fixtures[str(source)] = 42

	for code, text, position in (
		("unknown_binding", "define i32 @bad() {\n &ret ~missing\n}\n", "2:7"),
		("llvm_rejected_ir", "; Pass through to LLVM.\ninvalid IR\n", "2:1"),
	):
		# Exercise both translator diagnostics and mapped downstream rejection.
		source = out / f"{code}.xlls"
		source.write_text(text)
		for generation, driver in drivers.items():
			# Failure must preserve old output rather than publishing a partial module.
			target = out / f"{code}.{generation}.bc"
			target.write_bytes(b"previous")
			result = run(driver, "build", source, "-o", target, check=False)
			prefix = f"{source.resolve()}:{position}: error[{code}]: ".encode()
			if (result.returncode != 1 or result.stdout or not result.stderr.startswith(prefix)
					or target.read_bytes() != b"previous"):
				# Reject a crash, unrelated error, misplaced location or damaged destination.
				sys.exit(f"native_fixpoint: {driver} failed to diagnose {source}: {result}")
		fixtures[str(source)] = code
