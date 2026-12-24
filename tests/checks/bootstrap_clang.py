# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check the build-only Python translator independently of the native compiler."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from runner.operations import bootstrap
from runner.support import build, llvm


def clang_command():
	"""Reproduce the O0 product and complete diagnostics outside the translator."""
	return [os.environ.get("CLANG") or llvm / "clang", "-x", "ir", "-", "-Xclang", "-v",
		"-O0", "-c", "-emit-llvm", "-Xclang", "-disable-llvm-passes", "-o", "-"]


def assembly_error():
	"""Keep Clang's parser and verifier errors intact without publishing partial output."""
	with tempfile.TemporaryDirectory(dir=build) as directory:
		root = Path(directory)
		source = root / "invalid.xlls"
		output = root / "keep.bc"
		output.write_bytes(b"keep")
		for data, message in (
			(b"invalid IR\n", b"<stdin>:1:1: error:"),
			(b"define i32 @bad(i1 %c) {\n br i1 %c, label %a, label %b\na:\n %n = add i32 1, 2\n"
			 b" br label %b\nb:\n ret i32 %n\n}\n", b"does not dominate"),
		):
			# A failing launch or unrelated syntax error cannot substitute for the verifier.
			source.write_bytes(data)
			expected = subprocess.run(clang_command(), input=data, capture_output=True, timeout=15)
			actual = subprocess.run([bootstrap, "build", source, "-o", output], capture_output=True, timeout=15)
			if (expected.returncode != 1 or message not in expected.stderr or actual.stderr != expected.stderr
					or actual.returncode != expected.returncode or actual.stdout or output.read_bytes() != b"keep"):
				# Include the actual diagnostic even if Clang failed before reading stdin.
				sys.exit(f"expected Clang rejection {expected.stderr!r}, got {actual}")


def bootstrap_clang():
	"""Exercise tool precedence, one compilation per build and transactional output."""
	with tempfile.TemporaryDirectory(dir=build, prefix="bootstrap clang ") as directory:
		root = Path(directory).resolve()
		source = root / "input.xlls"
		source.write_bytes(b'; target triple = "ignored"\nsource_filename = "target datalayout"\n'
			b'define i32 @main() { ret i32 42 }\n')
		expected = subprocess.check_output(clang_command(), input=source.read_bytes(), stderr=subprocess.PIPE, timeout=15)
		output, deps, trace = root / "result.bc", root / "result.d", root / "trace"
		tool = root / "clang"
		tool.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$TRACE"\nexec "$REAL_CLANG" "$@"\n')
		tool.chmod(0o755)
		# Resolve the real tool before the PATH case shadows its name.
		env = dict(os.environ, TRACE=str(trace), REAL_CLANG=shutil.which(clang_command()[0]))
		command = [sys.executable, bootstrap, "build", source, "-o"]
		for options, args in (
			(dict(CLANG=str(tool), LLVM_BIN="missing"), [output]),
			(dict(CLANG="", LLVM_BIN=str(root)), [output, "--depfile", deps]),
			(dict(CLANG="", LLVM_BIN="", PATH=str(root) + os.pathsep + env["PATH"]), ["-"]),
		):
			# A probe or fallback would add another command or miss the selected wrapper.
			trace.write_bytes(b"")
			output.write_bytes(b"old")
			result = subprocess.run([*command, *args], env={**env, **options}, capture_output=True, timeout=15)
			if (result.returncode or result.stderr or trace.read_text().splitlines() != [" ".join(clang_command()[1:])]
					or result.stdout != (expected if args == ["-"] else b"")
					or output.read_bytes() != (b"old" if args == ["-"] else expected)):
				# Direct output, paired output and stdout must all use the same verified bytes.
				sys.exit(f"incorrect bootstrap invocation or bitcode: {result.stderr!r}")
		if not deps.read_bytes().startswith(os.fsencode(str(output).replace(" ", "\\ ") + ": ")):
			# A private staging name cannot become the Make target.
			sys.exit(f"incorrect dependency target: {deps.read_bytes()!r}")

		# A tool may write bytes before reporting failure or an unsupported identity.
		env["CLANG"] = str(tool)
		tool.write_text('#!/bin/sh\ncat >/dev/null\necho "$BANNER" >&2\nprintf partial\nexit "$STATUS"\n')
		banner = "clang -cc1 version 21.1.8 based upon LLVM 21.1.8 default target test"
		before = {p: p.read_bytes() for p in root.iterdir()}
		for identity, status, message in (
			(banner, 7, b"clang -cc1"),
			("driver failed before cc1", 9, b"driver failed"),
			(banner, 0, b"invalid bitcode"),
			(banner.replace("21.", "20."), 0, b"unsupported"),
			("clang -cc1 version 21.0.0 (clang-9999) default target test", 0, b"unsupported"),
			("unknown", 0, b"unidentified"),
		):
			# Failed compilation must leave no partial stream, replacement or staging file.
			for args in ([output], [output, "--depfile", deps], ["-"]):
				result = subprocess.run([*command, *args], env=dict(env, BANNER=identity, STATUS=str(status)),
					capture_output=True, timeout=15)
				if (result.returncode != (status or 1) or result.stdout or message not in result.stderr
						or {p: p.read_bytes() for p in root.iterdir()} != before):
					# A successful write to either destination would hide the original error.
					sys.exit(f"unsafe bootstrap failure: {result}")
		for directive in (
			b'target triple = "wasm32-unknown-unknown"',
			b'target ; gap\n datalayout = "e-p:32:32"',
			b'target\x00triple = "wasm32-unknown-unknown"',
			b'target\x00datalayout = "e-p:32:32"',
		):
			# Never let the host backend silently retarget an authored module.
			source.write_bytes(directive + b"\n")
			result = subprocess.run([*command, output], env=env, capture_output=True, timeout=15)
			if result.returncode != 1 or b"target directives" not in result.stderr or output.read_bytes() != b"old":
				# Reject before invoking even the deliberately failing tool.
				sys.exit(f"unexpected target handling: {result}")
