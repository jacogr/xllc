# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check Clang verification and diagnostic mapping through both renderers."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys

from checks.dependencies import native_depfile
from checks.cli import usage_vectors
from runner_support import build, clang_args, report, selected
from runner.operations import binding_args
from runner.plan import groups


def registered():
	"""Run the independent Clang contract before the parallel check and dependency tests."""
	return (
		*groups(clang_ir),
		*groups(native_check, native=True, context=True, parallel=True, bindings=True),
		*groups(native_depfile, native=True),
	)


def invalid_dominance():
	"""Return parseable IR rejected only by the verifier."""
	# The branch to join can bypass the only definition of %v.
	return (b"define i32 @f(i1 %c) {\nentry:\n br i1 %c, label %left, label %join\n"
		b"left:\n %v = add i32 40, 2\n br label %join\njoin:\n ret i32 %v\n}\n")


def clang_ir():
	"""Check the real Clang IR reader across verification and every product kind."""
	valid = b"define i32 @main() { ret i32 42 }\n"
	syntax = b"define i32 @main() { ret i32 }\n"
	dominance = invalid_dominance()
	# Darwin wraps the bitcode header. Other hosts emit the raw signature.
	bitcode = (b"BC\xc0\xde", b"\xde\xc0\x17\x0b")
	o0 = ("-O0", "-c", "-emit-llvm", "-Xclang", "-disable-llvm-passes")
	for mode, flags in (
		("check", (*o0, "-Xclang", "-emit-llvm-only")),
		("bitcode", o0),
		("bitcode", ("-O2", "-c", "-emit-llvm")),
		("text", ("-O2", "-S", "-emit-llvm")),
		("object", ("-O0", "-c")),
		("assembly", ("-O0", "-S")),
	):
		# Every emission mode must reject broken IR before running transformations.
		cmd = [*clang_args(), "-x", "ir", "-", "-Xclang", "-v", *flags, "-o", "-"]
		for source, diagnostic in ((valid, None), (syntax, b"<stdin>:1:30: error:"), (dominance, b"does not dominate")):
			# The same invocation supplies the frontend identity and any rejection.
			result = subprocess.run(cmd, input=source, capture_output=True, timeout=15)
			if not re.search(rb"(?m)^clang -cc1 version [0-9]+\.", result.stderr):
				# SDK warnings can precede the banner.
				sys.exit(f"missing frontend identity for {cmd}: {result.stderr!r}")
			if diagnostic:
				# Reject a crash, option error or partial bitcode.
				if result.returncode != 1 or result.stdout or diagnostic not in result.stderr:
					# Keep the rejecting command and the actual diagnostic together.
					sys.exit(f"expected {diagnostic!r} from {cmd}: {result.stderr!r}")
				continue
			if result.returncode or bool(result.stdout) != (mode != "check"):
				# Only verification consumes the module without serializing an artifact.
				sys.exit(f"unexpected output for {cmd}: {result.stdout[:16]!r}, {result.stderr!r}")
			if mode == "bitcode" and not result.stdout.startswith(bitcode):
				# Textual LLVM output would corrupt a bitcode consumer.
				sys.exit(f"missing bitcode signature for {cmd}: {result.stdout[:16]!r}")


def native_check(job):
	"""Verify real IR and isolate mapping and process failures with a controlled tool."""
	driver = (build / "xllc").resolve()

	def exercise(root):
		"""Keep the controlled Clang and its inputs until the coordinator finishes."""
		root.mkdir()
		source = root / "main.xlls"
		tool = root / "clang"

		def check(status, *expected, inputs=(source,), **env):
			"""Compare text and JSON for the same invocation, including the original tool message."""
			before = set(root.iterdir())
			args = [driver, "check", *inputs]
			options = dict(cwd=root, env={**os.environ, **env}, capture_output=True, timeout=15)
			result = subprocess.run(args, **options)
			if result.returncode != status or result.stdout or not all(part in result.stderr for part in expected):
				# Check the status independently of any matching error fragments.
				sys.exit(f"native_check: unexpected response: {result}")
			doc = report(subprocess.run([*args, "--json"], **options), status)
			if set(doc) != {"success", "diagnostics"} or before != set(root.iterdir()):
				# Verification never publishes bitcode or an inspection inventory.
				sys.exit(f"native_check: leaked output: {doc}")
			if not status:
				# The text mode has no success report.
				if result.stderr:
					# Successful verification warnings must not escape capture.
					sys.exit(f"native_check: unexpected stderr: {result}")
				return
			error, = doc["diagnostics"]
			prefix = "xllc"
			if "location" in error:
				# Text and JSON must agree on the original file and byte position.
				loc = error["location"]
				prefix = f"{loc['path']}:{loc['line']}:{loc['column']}"
			header = f"{prefix}: error[{error['code']}]: {error['message']}"
			if not result.stderr.startswith(header.encode()) or error.get("help", "").encode() not in result.stderr:
				# This includes every line of verifier output and any suggested correction.
				sys.exit(f"native_check: mismatched diagnostics: {result}, {error}")
			return error

		# These roots must resolve platform and CLI declarations without compiler siblings.
		for unit in ("lib/process", "ir_stream", "commands/forward", "commands/driver", "commands/usage"):
			check(0, inputs=(Path(f"src/{unit}.xlls").resolve(), *binding_args()))

		# Exercise field layouts, shared diagnostics and both recursive module families.
		for unit in ("type", "contexts", "implementations", "aliases", "cleanup", "scalar", "path"):
			check(0, inputs=(Path(f"src/module/{unit}.xlls").resolve(), *binding_args()))

		# Recovery across functions must still produce one ordered document.
		source.write_bytes(b"define i32 @one() {\n &ret ~unknown\n}\ndefine i32 @two() {\n &ret ~missing\n}\n")
		doc = report(subprocess.run([driver, "check", source, "--json"], capture_output=True), 1)
		if [(e["code"], e["location"]["line"]) for e in doc["diagnostics"]] != [
				("unknown_binding", 2), ("unknown_binding", 5)]:
			# Do not lose earlier diagnostics when releasing a failed function.
			sys.exit(f"native_check: expected both function errors: {doc}")
		for line, code, inputs in usage_vectors("native_check"):
			# Keep the paired text and JSON probes and their directory snapshot together.
			error = check(2, inputs=inputs)
			if error["code"] != code or "location" in error:
				# check() already requires stderr to start with this diagnostic's full header.
				sys.exit(f"native_check: native_check.tsv:{line}: expected unlocated {code}, got {error}")
		source.write_bytes(b"%Node = &struct { x: i32, y: i32 }\ndefine i32 @f(&ref %Node ~node) {\n ret i32 ~node/nope\n}\n")
		error = check(1, b"unknown_field", b"x, y")
		if (error["data"] != {"type": "%Node", "field": "nope", "available": ["x", "y"]} or
				selected(source.read_bytes(), error["location"]) != "nope" or
				selected(source.read_bytes(), error["related"]["location"]) != "%Node"):
			# Expansion facts and the related type declaration survive emitter teardown.
			sys.exit(f"native_check: lost field context: {error}")
		source.write_bytes(b"define i32 @f() {\n\t~n: i32 = 1\n\t&ret ~n\n}\n")
		check(0)
		with open(os.devnull, "rb") as readonly:
			result = subprocess.run([driver, "check", source, "--json"], stdout=readonly, stderr=subprocess.PIPE)
		if result.returncode != 1 or b"error[output_write_failed]" not in result.stderr:
			# Failed JSON publication must leave human reporting enabled.
			sys.exit(f"native_check: missed report write failure: {result}")
		error = check(1, b"error[llvm_launch_failed]", bytes(tool), b"LLVM_BIN", CLANG="", LLVM_BIN=str(root))
		data = error["data"]
		if data["executable"] != str(tool) or data["selection"] != "LLVM_BIN" or not data["errno"]:
			# Keep the executable with spaces intact and expose the system error.
			sys.exit(f"native_check: missing launch facts: {error}")
		check(1, b"error[llvm_launch_failed]", b"clang", b"PATH", CLANG="", LLVM_BIN="", PATH=str(root))
		banner = b"clang -cc1 version 21.1.8 based upon LLVM 21.1.8 default target test\n"
		prefix = b"clang: warning: missing SDK\n" + banner

		# Count process launches independently of the driver's invocation report.
		trace = root / "trace"
		tool.write_text('#!/bin/sh\necho "$@" >> trace\ncat >/dev/null\nprintf "discard me"\nprintf "%s" "$REPORT" >&2\nexit "$STATUS"\n')
		tool.chmod(0o755)
		for action in ("inspect", "expand", "check"):
			# Only check may reach the driver and it must not probe first.
			subprocess.run([driver, action, source], cwd=root, capture_output=True, check=True, timeout=15,
				env=dict(os.environ, CLANG=str(tool), REPORT=prefix.decode(), STATUS="0"))
		if trace.read_text().splitlines() != [
				"-x ir - -Xclang -v -O0 -c -emit-llvm -Xclang -disable-llvm-passes -Xclang -emit-llvm-only -o -"]:
			# A second invocation would indicate a capability or version probe.
			sys.exit(f"native_check: unexpected tool calls: {trace.read_text()}")

		def reject(report, *parts):
			"""A frontend exit 127 remains distinct from an exec failure."""
			return check(1, report, *parts, CLANG=str(tool), REPORT=(prefix + report).decode(), STATUS="127")

		# A successful wrapper without an admitted frontend cannot claim verification.
		for identity in (b"", banner * 2, banner.rstrip() + b" extra", b"warning: " + banner, banner.replace(b"21.", b"20."),
				banner.replace(b"LLVM 21.1.8", b"LLVM 21."),
				b"clang -cc1 version 22.0.0 (clang-2100.4.1.1) default target test\n",
				b"clang -cc1 version 21.0.0 (clang-2000.1) default target test\n"):
			# Reject a missing, malformed or unsupported identity even with exit zero.
			check(1, b"unsupported_clang", CLANG=str(tool), REPORT=identity.decode(), STATUS="0")
		for identity in (prefix, banner.replace(b"21.", b"25."),
				b"clang -cc1 version 21.0.0 (clang-2100.4.1.1) default target test\n"):
			# The selected executable takes priority over an empty tool directory.
			check(0, CLANG=str(tool), LLVM_BIN=str(root / "absent"), REPORT=identity.decode(), STATUS="0")
		message = b'<stdin>:4:12: error: "load"\nmore\n'
		error = reject(message, b"main.xlls:3:7:", b"generated IR")
		data = error["data"]
		if (error["message"].encode() != prefix + message or data["exit_code"] != 127 or data["origin"] != "generated" or
				(data["ir_line"], data["ir_column"]) != (4, 12) or selected(source.read_bytes(), error["location"]) != "~n"):
			# Retain the full operand span separately from the reported IR coordinates.
			sys.exit(f"native_check: wrong generated origin: {error}")
		source.write_bytes(";\té\r\n; next\n".encode())
		# UTF-8 bytes, tabs and CR count towards the column. LF starts the next row.
		# Check out-of-range positions and unrelated tool messages separately.
		probes = json.loads(Path("tests/fixtures/check_locations/cases.json").read_bytes())
		if not isinstance(probes, list) or not probes:
			# Never silently skip the controlled tool's location checks.
			sys.exit("native_check: expected location probes")
		for row in probes:
			if not isinstance(row, list) or len(row) < 2 or not all(isinstance(part, str) and part.strip() for part in row):
				# Every probe must assert more than the tool's own message.
				sys.exit(f"native_check: invalid location probe {row!r}")
			reject(*(part.encode() for part in row))
		# An instruction dump cannot relocate an earlier verifier error.
		reject(b"error: invalid LLVM IR input: verifier\n<stdin>:1:1: error: later", b"xllc: error[llvm_rejected_ir]")
		# LLVM 21/22 reset the column after bare CR. LLVM 23 points at the CR itself.
		global_ir = b"@abc = global i32 1"
		source.write_bytes(global_ir + b"\rinvalid\n")
		columns = (1, len(global_ir) + 1)
		unlocated = b"xllc: error[llvm_generated_ir]"
		for column in columns:
			# Exercise both reports on every host without attributing either to the global.
			reject(f"<stdin>:1:{column}: error: invalid".encode(), unlocated)
		error = check(1, unlocated)
		data = error["data"]
		column = data["ir_column"]
		if ("location" in error or data["origin"] != "synthetic" or data["ir_line"] != 1 or
				column not in columns or f"<stdin>:1:{column}: error:" not in error["message"]):
			# Preserve the actual frontend coordinate even when its source is ambiguous.
			sys.exit(f"native_check: wrong bare CR origin: {error}")
		source.write_bytes(b'@text = global ptr &z"hello"\n')
		reject(b"<stdin>:2:1: error: separator", b"xllc: error[llvm_generated_ir]")
		tool.write_text("#!/bin/sh\nprintf partial >&2\nkill -TERM $$\n")
		check(1, b"error[llvm_signaled]", b"partial", b"signal 15", CLANG="", LLVM_BIN=str(root))
		source.write_bytes(b'&include "missing.xlls"\n')
		check(1, b"missing.xlls", CLANG="", LLVM_BIN=str(root))
		# Record even a launch whose result the driver later discards.
		tool.write_text('#!/bin/sh\necho called >> "$TRACE"\nexit 1\n')
		guard = dict(CLANG=str(tool), LLVM_BIN=str(root), TRACE=str(root / "unexpected-launch"))
		# Reject unsupported authored target choices before either compiled route launches a tool.
		for directive in (b'target triple = "x86_64-linux-musl"\ntarget datalayout = "e-p:32:32"', b'target datalayout = "e-p:32:32"',
				b'target\x00triple = "x86_64-linux-musl"\ntarget datalayout = "e-p:32:32"', b'target\x00datalayout = "e-p:32:32"',
				b'target ;foo\rtriple = "x86_64-linux-musl"\ntarget datalayout = "e-p:32:32"', b';foo\rtarget datalayout = "e-p:32:32"'):
			# LLVM accepts NUL as trivia and bare CR as a comment terminator.
			source.write_bytes(directive + b"\n")
			check(1, b"unsupported_target_directive", **guard)
			result = subprocess.run([driver, "build", source, "-o", root / "bad.bc"], capture_output=True, timeout=15,
				env=dict(os.environ, **guard))
			if result.returncode != 1 or b"unsupported_target_directive" not in result.stderr or (root / "bad.bc").exists():
				# A build must not publish a silently retargeted module.
				sys.exit(f"native_check: accepted target {result}")
			if Path(guard["TRACE"]).exists():
				# Both routes must fail during expansion.
				sys.exit(f"native_check: tool launched for {directive!r}")
		# An ordinary CRLF still gives the next line its own exact source position.
		source.write_bytes(b"@abc = global i32 1\r\ninvalid\r\n")
		check(1, b"main.xlls:2:1: error[llvm_rejected_ir]", b"invalid")
		source.write_bytes(b'&include "included.xlls"\n')
		(root / "included.xlls").write_bytes(b"; first\n\tinvalid IR\n")
		error = check(1, b"included.xlls:2:2:", b"error[llvm_rejected_ir]", b"included from here", b"<stdin>:")
		if error["data"]["origin"] != "exact" or error["location"]["range"] != [9, 10]:
			# A copied byte retains its position in the included source.
			sys.exit(f"native_check: wrong exact location: {error}")
		source.write_bytes(b"define i32 @bad(i1 %c) {\n br i1 %c, label %a, label %b\na:\n %n = add i32 1, 2\n br label %b\nb:\n ret i32 %n\n}\n")
		error = check(1, b"xllc: error[llvm_rejected_ir]", b"dominate", b"%n = add", b"ret i32 %n")
		if "location" in error or "origin" in error["data"] or "ret i32 %n" not in error["message"]:
			# An instruction dump does not imply a source position.
			sys.exit(f"native_check: wrong verifier report: {error}")

	# A space in the tool path exercises argument handling.
	exercise(job.group.work.resolve() / "check tool")
