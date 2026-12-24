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
binding_args = ("-I", os.environ.get("BINDINGS_DIR", "vendor/ll-libc/bindings"))


# Keep generation identities independent of the shared executable basename.
generations = {"stage-1": Path("build/stage-1/xllc"), "stage-2": Path("build/stage-2/xllc"),
	"final": Path("build/xllc")}


def fingerprint(data):
	"""Compute FNV-1a over the original binary contents, including zero bytes."""
	value = 14695981039346656037
	for byte in data:
		# Wrap at the same width as the native unsigned multiply.
		value = ((value ^ byte) * 1099511628211) & ((1 << 64) - 1)
	return f"{value:016x}"


def digest(path):
	"""Identify the exact bytes even in a dirty checkout or source archive."""
	return hashlib.sha256(path.read_bytes()).hexdigest()


def native_reproduction():
	"""Assemble stage 1 output independently before exercising both expanders."""
	compare_generations(Path("build/reproduction"), native=False)


def native_fixpoint(out=Path("build/fixpoint"), *, emit=print):
	"""Verify the shipping generations, keeping evidence in the caller's directory."""
	return compare_generations(out, native=True, emit=emit)


def compare_generations(out, *, native, emit=print):
	"""Use the same shipping pair for independent Clang compilation and native fixpoint checks."""
	label = "native_fixpoint" if native else "native_reproduction"
	out.mkdir(parents=True, exist_ok=True)
	root = compiler_root
	bootstrap = Path("bootstrap/xllc.py")
	llvm = Path(os.environ.get("LLVM_BIN", ""))
	lli = llvm / "lli"
	clang = [os.environ.get("CLANG") or str(llvm / "clang")]
	# Keep this reference command independent of the compiler and bootstrap implementations.
	reference = [*clang, "-x", "ir", "-", "-Xclang", "-v", "-O0", "-c", "-emit-llvm",
		"-Xclang", "-disable-llvm-passes", "-o", "-"]
	link = clang + shlex.split(os.environ.get("LDFLAGS", ""))
	a, b, c = generations.values()
	first, second = out / "a.ll", out / "b.ll"
	commands = []

	directory = str(Path(binding_args[1]).resolve())

	def run(*args, check=True, stdin=None):
		"""Retain the actual argument order and show tool diagnostics on failure."""
		commands.append(list(map(str, args)))
		result = subprocess.run(args, stdin=stdin, capture_output=True, timeout=120)
		if check and result.returncode:
			# Include driver and frontend errors without dumping the compiler IR.
			sys.exit(f"{label}: {args} failed: {result.stderr.decode(errors='replace')}")
		return result

	def expand(driver, source, target):
		"""Keep generated text on disk for byte comparison and failure diagnosis."""
		result = run(driver, "expand", source, *binding_args)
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

	# Match every angle import to its explicit registration, even for renamed files.
	def inputs(driver):
		"""Collect actual sources and reject fallback headers before hashing inputs."""
		inventory = json.loads(run(driver, "inspect", "--bindings", *binding_args, "--json").stdout)["bindings"]
		registered = {row["key"]: row["origin"] for row in inventory}
		module = json.loads(run(driver, "inspect", root, *binding_args, "--json").stdout)
		sources = module["sources"]
		headers = {}
		for entry in module["imports"]:
			# Quoted module imports have no catalogue key.
			if "header" not in entry:
				continue
			key = entry["header"]
			path = sources[entry["provider_source"]]
			if registered.get(key) != path:
				# Matching IR cannot prove the compiler used the requested tree.
				sys.exit(f"{label}: {driver} used {path} for <{key}> outside explicit registrations")
			headers[key] = path
		if not headers:
			# The compiler itself always needs host declarations.
			sys.exit(f"{label}: {driver} reported no compiler headers")
		return sources, headers

	# A failed rerun must never leave a previous successful comparison on display.
	(out / "record.json").unlink(missing_ok=True)
	if native:
		# Verify both translations with the configured bindings before invoking either compiler.
		compare(b.with_suffix(".bc"), c.with_suffix(".bc"))
		fingerprints = {name: digest(path) for name, path in generations.items()}
	expand(a, root, first)
	if not native:
		# Match the driver's unnamed input and stdout while bypassing its process wrapper.
		external = out / "external.bc"
		with first.open("rb") as source:
			external.write_bytes(run(*reference, stdin=source).stdout)
		# Keep both files available on failure. Never relink or replace the shipping stage.
		compare(external, b.with_suffix(".bc"))
	expand(b, root, second)
	compare(first, second)
	sources, headers = inputs(a)
	for driver in ((b, c) if native else (b,)):
		# Compare the full ordered source graph as well as the key-to-path mapping.
		if inputs(driver) != (sources, headers):
			sys.exit(f"{label}: {a} and {driver} selected different compiler inputs")
	revision = None
	if shutil.which("git"):
		# Source archives can lack repository metadata even with git installed.
		revision = run("git", "rev-parse", "HEAD", check=False).stdout.decode().strip() or None
	record = {
		"revision": revision, "bootstrap_sha256": digest(bootstrap),
		"bindings": {"directory": directory, "headers": headers},
		"sources": [{"path": os.path.relpath(path), "sha256": digest(Path(path))} for path in sources],
		"python": sys.version, "target": run(*link, "-print-target-triple").stdout.decode().strip(),
		"tools": {}, "commands": commands, "fixtures": {},
		"host": sys.platform, "root": str(root), "llvm_bin": os.environ.get("LLVM_BIN", ""), "link": link,
		"ir_bytes": first.stat().st_size, "a_sha256": digest(first), "b_sha256": digest(second),
	}
	for tool in (clang, [lli]):
		# Use the same binaries for version reporting and actual execution.
		record["tools"][str(tool[0])] = run(*tool, "--version").stdout.decode().strip()

	if native:
		# Use the shipping executable and retain its own evidence alongside both stages.
		record["bindings"]["bitcode_sha256"] = digest(c.with_suffix(".bc"))
		record["generations"] = {name: {"path": str(path), "sha256": fingerprints[name]}
			for name, path in generations.items()}
		third = out / "c.ll"
		expand(c, root, third)
		compare(second, third)
		record["c_sha256"] = digest(third)
		verify_native_builds(run, out, generations, lli, record["fixtures"])
		for name, path in generations.items():
			# A simultaneous rebuild invalidates a comparison across toolchains.
			if digest(path) != fingerprints[name]:
				sys.exit(f"{label}: {path} changed during verification")
		(out / "record.json").write_text(json.dumps(record, indent=2) + "\n")
		emit(f"{label}: {root}, {record['ir_bytes']} bytes, SHA-256 {record['a_sha256']}")
		return record

	# Retain the identity of the independently compiled compiler alongside its IR.
	record["external_sha256"] = digest(external)
	# Compare shared examples including generic calls without requiring identical
	# instruction selection or generated names from the Python implementation.
	# Keep the original program order across both source directories.
	fixtures = ("run/plain", "run/variables", "run/scalar", "run/storage", "run/control", "run/literals",
		"run/calls", "fixtures/skip/skip", "fixtures/buffer/buffer", "fixtures/try_condition/try",
		"run/include", "fixtures/constants/constants", "fixtures/generic/generic",
		"fixtures/generic_inference/generic_inference", "run/generic_collections", "run/generic_aliases",
		"run/generic_storage", "run/generic_receivers")
	# The whitespace scanner reports the skipped byte count. Other examples return 42.
	cases = [(Path(f"tests/{name}.xlls"), 2 if name == "fixtures/skip/skip" else 42) for name in fixtures]
	cases.extend([(Path("tests/pass/headers.xlls"), None), (Path("tests/fixtures/native_storage/native_storage.xlls"), 0)])
	# Compare the native argument evidence and forwarded layouts against Stage 1.
	cases.append((Path("tests/native/generic_evidence.xlls"), 42))
	# Compare fixed initialization and aligned slot addresses across generations.
	cases.append((Path("tests/native/generic_slots.xlls"), 0))
	# Compare typed allocation, growth and rejection with the Python baseline.
	cases.append((Path("tests/fixtures/generic_allocation/allocation.xlls"), 0))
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
		run(sys.executable, bootstrap, "build", path, *binding_args, "-o", bitcode)
		if expected is not None:
			# A shared failure in both compilers must not make the test pass.
			baseline = run(lli, bitcode, check=False)
			if baseline.returncode != expected:
				# Distinguish a broken baseline from a native translation failure.
				sys.exit(f"{label}: unexpected Stage 1 result for {path}: {baseline}")
		for generation, driver in (("stage-1", a), ("stage-2", b)):
			# Both generations must independently produce externally valid IR.
			text = out / f"{path.stem}.{generation}.ll"
			expand(driver, path, text)
			compiled = text.with_suffix(".bc")
			with text.open("rb") as source:
				compiled.write_bytes(run(*reference, stdin=source).stdout)
			if expected is None:
				# Header declarations have no executable behaviour.
				continue
			actual = run(lli, compiled, check=False)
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
		result = run(driver, "expand", bad, *binding_args, check=False)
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
			result = run(driver, "build", source, *binding_args, "-o", target)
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
			result = run(driver, "build", source, *binding_args, "-o", target, check=False)
			prefix = f"{source.resolve()}:{position}: error[{code}]: ".encode()
			if (result.returncode != 1 or result.stdout or not result.stderr.startswith(prefix)
					or target.read_bytes() != b"previous"):
				# Reject a crash, unrelated error, misplaced location or damaged destination.
				sys.exit(f"native_fixpoint: {driver} failed to diagnose {source}: {result}")
		fixtures[str(source)] = code
