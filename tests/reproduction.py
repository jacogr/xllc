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


# Direct harness runs use the same host spelling as the Make-selected root.
compiler_root = Path(os.environ.get("XLLC_ROOT", f"src/xllc-{sys.platform}.xlls"))


def digest(path):
	"""Identify the exact bytes even in a dirty checkout or source archive."""
	return hashlib.sha256(path.read_bytes()).hexdigest()


def native_reproduction():
	"""Build A with Stage 1 and B from A's IR, then exercise both expanders."""
	out = Path("build/reproduction")
	out.mkdir(parents=True, exist_ok=True)
	root = compiler_root
	bootstrap = Path("bootstrap/xllc.py")
	llvm = Path(os.environ.get("LLVM_BIN", ""))
	assembler = llvm / "llvm-as"
	lli = llvm / "lli"
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	link = clang + shlex.split(os.environ.get("LDFLAGS", ""))
	a, b = out / "a", out / "b"
	first, second = out / "a.ll", out / "b.ll"
	commands = []

	def run(*args, check=True):
		"""Retain the actual argument order and show tool diagnostics on failure."""
		commands.append(list(map(str, args)))
		result = subprocess.run(args, capture_output=True, timeout=120)
		if check and result.returncode:
			# Include driver and assembler errors without dumping the compiler IR.
			sys.exit(f"native_reproduction: {args} failed: {result.stderr.decode(errors='replace')}")
		return result

	def link_native(executable):
		"""Use identical link flags and retain the actual linker's version banner."""
		result = run(*link, "-Wl,-v", executable.with_suffix(".bc"), "-o", executable)
		executable.with_suffix(".link.log").write_bytes(result.stdout + result.stderr)

	def expand(driver, source, target):
		"""Keep generated text on disk for byte comparison and failure diagnosis."""
		result = run(driver, "expand", source)
		if result.stderr or not result.stdout:
			# A missing module must never reuse an earlier run's successful output.
			sys.exit(f"native_reproduction: unexpected output from {driver}: {result.stderr!r}")
		target.write_bytes(result.stdout)

	# Rebuild A independently of Make timestamps and any earlier LLVM selection.
	run(sys.executable, bootstrap, "build", root, "-o", a.with_suffix(".bc"))
	link_native(a)
	expand(a, root, first)
	run(assembler, first, "-o", b.with_suffix(".bc"))
	link_native(b)
	expand(b, root, second)
	left, right = first.read_bytes(), second.read_bytes()
	if left != right:
		# Include a length-only difference when one module is a strict prefix.
		offset = next((i for i, pair in enumerate(zip(left, right)) if pair[0] != pair[1]), min(len(left), len(right)))
		sys.exit(f"native_reproduction: {first} and {second} first differ at byte {offset}")

	# Use the native include order and content hashes to identify the inputs.
	sources = json.loads(run(a, "inspect", root, "--json").stdout)["sources"]
	revision = None
	if shutil.which("git"):
		# Source archives can lack repository metadata even with git installed.
		revision = run("git", "rev-parse", "HEAD", check=False).stdout.decode().strip() or None
	record = {
		"revision": revision, "bootstrap_sha256": digest(bootstrap),
		"sources": [{"path": os.path.relpath(path), "sha256": digest(Path(path))} for path in sources],
		"python": sys.version, "target": run(*link, "-print-target-triple").stdout.decode().strip(),
		"tools": {}, "commands": commands, "fixtures": {},
		"ir_bytes": len(left), "a_sha256": digest(first), "b_sha256": digest(second),
	}
	for tool in ([assembler], clang, [lli]):
		# Use the same binaries for version reporting and actual execution.
		record["tools"][str(tool[0])] = run(*tool, "--version").stdout.decode().strip()

	# Compare the entire shared pre-generics set without requiring identical
	# instruction selection or generated names from the Python implementation.
	fixtures = ("plain", "variables", "scalar", "storage", "control", "literals",
		"calls", "skip", "buffer", "try", "include", "constants")
	# The whitespace scanner reports the skipped byte count. Other examples return 42.
	cases = [(Path(f"tests/run/{name}.xlls"), 2 if name == "skip" else 42) for name in fixtures]
	cases.extend([(Path("tests/pass/headers.xlls"), None), (Path("tests/native/native_storage.xlls"), 0)])
	for path, expected in cases:
		# Stage 1 defines the observable result, including both output streams.
		bitcode = out / f"{path.stem}.bc"
		run(sys.executable, bootstrap, "build", path, "-o", bitcode)
		if expected is not None:
			# A shared failure in both compilers must not make the test pass.
			baseline = run(lli, bitcode, check=False)
			if baseline.returncode != expected:
				# Distinguish a broken baseline from a native translation failure.
				sys.exit(f"native_reproduction: unexpected Stage 1 result for {path}: {baseline}")
		for driver in (a, b):
			# Both generations must independently produce externally valid IR.
			text = out / f"{path.stem}.{driver.name}.ll"
			expand(driver, path, text)
			run(assembler, text, "-o", bitcode)
			if expected is None:
				# Header declarations have no executable behaviour.
				continue
			actual = run(lli, bitcode, check=False)
			if (actual.returncode, actual.stdout, actual.stderr) != (expected, baseline.stdout, baseline.stderr):
				# Identify which generation differed without relying on IR naming.
				sys.exit(f"native_reproduction: {driver} disagrees with Stage 1 for {path}: {actual}")
		record["fixtures"][str(path)] = expected

	# The real allocator still requires ptr(ptr). Only an explicit local
	# reference may reinterpret the typed slot, as exercised by native_storage.
	bad = out / "typed-slot.xlls"
	bad.write_text('&include "../../src/lib/array.xlls"\n'
		'; Passing the typed pointer slot directly must fail before assembly.\n'
		'define i1 @bad(ptr(i8) ~data, i64 ~cap) {\n'
		' &ret @array.reserve(&~data, &~cap, 0, 1, 1)\n}\n')
	for driver in (a, b):
		# Neither generation may silently erase the nested pointee annotation.
		result = run(driver, "expand", bad, check=False)
		if result.returncode != 1 or result.stdout or b"error[invalid_reference_argument]" not in result.stderr:
			# Reject a missing include or an unrelated expansion failure.
			sys.exit(f"native_reproduction: missing slot mismatch from {driver}: {result}")
	(out / "record.json").write_text(json.dumps(record, indent=2) + "\n")
