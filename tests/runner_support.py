# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Shared runner paths, source builds and checks for compiler reports."""

import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys

from reproduction import compiler_root


# Bootstrap-only syntax and raw assembler forwarding still exercise Stage 1 directly.
bootstrap = "bootstrap/xllc.py"
llvm = Path(os.environ.get("LLVM_BIN", ""))
build = Path("build")
compiler = os.environ.get("COMPILER", "build/xllc")


def run_example(name, expected, directory="tests/run", stderr=None, *, builder=compiler):
	"""Check deterministic bootstrap output and run the selected compiler's bitcode."""
	path = Path(directory) / (name + ".xlls")
	output = build / (name + ".bc")
	driver = runpy.run_path("bootstrap/xllc.py")
	source = driver["read_module"](path)
	ir = driver["expand"](source)
	if ir != driver["expand"](source):
		# Counters and literal collections must start fresh for each module.
		sys.exit(f"{name}: unstable generated text")
	subprocess.run([builder, "build", path, "-o", output], check=True)
	result = subprocess.run([llvm / "lli", output], timeout=10, capture_output=stderr is not None)
	if result.returncode != expected:
		# Use the unoptimized program's observable result as the integration gate.
		sys.exit(f"{name}: expected {expected}, got {result.returncode}")
	if stderr is not None and (result.stdout or result.stderr != stderr):
		# A duplicated diagnostic or output on the wrong stream is a failure.
		sys.exit(f"{name}: unexpected streams: {result}")
	return ir


def unique(pairs):
	"""Reject duplicate keys at every nesting depth before building a dictionary."""
	obj = dict(pairs)
	if len(obj) != len(pairs):
		# A last-value-wins parse could hide an extra field.
		sys.exit(f"native_json: repeated key in {pairs!r}")
	return obj


def report(result, status):
	"""Require exactly one document with unique keys and stable primary codes."""
	if result.returncode != status or result.stderr or result.stdout.count(b"\n") != 1 or not result.stdout.endswith(b"\n"):
		# Machine output must stay on stdout even for a failed command.
		sys.exit(f"unexpected JSON command result: {result}")
	doc = json.loads(result.stdout.decode(), object_pairs_hook=unique)
	if doc["success"] is not (status == 0) or bool(doc["diagnostics"]) != bool(status):
		# The process and document must agree on the outcome.
		sys.exit(f"inconsistent report: {doc}")
	for error in doc["diagnostics"]:
		# Validate every primary independently of the expected example code.
		if not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z][a-z0-9]*)*", error["code"]) or not isinstance(error["data"], dict):
			# Missing machine identifiers cannot be recovered from English text.
			sys.exit(f"invalid diagnostic: {error}")
	return doc


def inspect_json(path, status=0):
	"""Run without LLVM on PATH and check text parity for each primary error."""
	args = [build / "xllc", "inspect"]
	if path is not None:
		# Omit the positional argument only for the usage case.
		args.append(path)
	env = {**os.environ, "PATH": str(build / "no-tools"), "LLVM_BIN": str(build / "no-tools")}
	doc = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), status)
	if status:
		# Failed collection must never publish incomplete declarations.
		text = subprocess.run(args, env=env, capture_output=True, timeout=15)
		codes = re.findall(rb"error\[([a-z0-9_]+)\]", text.stderr)
		if (text.returncode != status or text.stdout or set(doc) != {"success", "diagnostics"} or
				codes != [item["code"].encode() for item in doc["diagnostics"]]):
			# Unlocated errors use the same code in both renderers too.
			sys.exit(f"diagnostic mismatch: {text}, {doc}")
	return doc


def selected(data, item, key="range"):
	"""Read a half-open selection from the original bytes, before UTF-8 decoding."""
	start, end = item[key]
	if not 0 <= start <= end <= len(data):
		# Python slicing alone would silently clamp out-of-bounds endpoints.
		sys.exit(f"bad {key}: {item}")
	return data[start:end].decode()


def fingerprint(data):
	"""Compute FNV-1a over the original binary contents, including zero bytes."""
	value = 14695981039346656037
	for byte in data:
		# Wrap at the same width as the native unsigned multiply.
		value = ((value ^ byte) * 1099511628211) & ((1 << 64) - 1)
	return f"{value:016x}"


def source_build(root):
	"""Prepare a source-only Make fixture and trace each Python invocation."""
	shutil.copyfile("Makefile", root / "Makefile")
	shutil.copytree("src", root / "src")
	shutil.copytree("bindings", root / "bindings")
	(root / "tools").mkdir()
	for tool in ("build-info.sh", "bindings.py", "generate_bindings.py"):
		# Source-only builds must regenerate both inputs without prebuilt files.
		shutil.copy(Path("tools") / tool, root / "tools" / tool)
	(root / "bootstrap").mkdir()
	shutil.copy("bootstrap/xllc.py", root / "bootstrap/xllc.py")
	# Record Python's actual invocation independently of Make's recipe echo.
	probe = root / "python3"
	probe.write_text("""#!/bin/sh
# Record the bootstrap translation and delegate to the harness interpreter.
# Inventory checks and generation are independent of compiler selection.
if [ "$2" != tools/generate_bindings.py ]; then
	printf '%s\\n' "$@" >> python.args
fi
exec "$INTERPRETER" "$@"
""")
	probe.chmod(0o755)
	env = {**os.environ, "PATH": str(root) + os.pathsep + os.environ["PATH"], "INTERPRETER": sys.executable}
	# A source archive has no .git and must not inherit the parent checkout's revision.
	env["XLLC_BUILD_VERSION"] = "261219.1114-2e5445d"
	# The outer Make has already applied host SDK flags. Pass them through once.
	args = ["make", f"XLLC_ROOT={compiler_root}"]
	if "LDFLAGS" in env:
		# Command-line assignment prevents appending the SDK options a second time.
		args.append("LDFLAGS=" + env["LDFLAGS"])
	return args, env
