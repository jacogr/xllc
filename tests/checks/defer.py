# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check deferred calls, conditional cleanup and cross-stage execution traces."""

import json
from pathlib import Path
import re
import subprocess
import sys

from runner.operations import bootstrap, compile_ir, report
from runner.rejections import cases as rejection_cases
from runner.support import build, llvm, optimize_host, run_example, selected


driver = build / "xllc"


def native_defer(job):
	"""Check the shared bootstrap fixture and native lexical cleanup on all exits."""
	# Use the local driver built by the native_defer Make dependency.
	run_example("defer", 42, "tests/fixtures/bootstrap", builder=driver)
	path = Path("tests/native/defer.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	observer = path.read_bytes().split(b"define internal i1 @statuses()", 1)[1].split(b"\n}", 1)[0]
	if observer not in ir or b"&defer" in ir:
		# The raw ABI observer remains byte-exact while the managed registrations disappear.
		sys.exit("native_defer: changed native observer or unexpanded registration")
	capture = ir.split(b"define internal i32 @capture(", 1)[1].split(b"\n}", 1)[0]
	if not re.search(rb"(%\S+) = load i32, [^\n]+\s+call void @\"finish cell\".*call i32 @read\(.*ret i32 \1\b", capture, re.S):
		# Preserve the return read before the receiver mutation and late argument evaluation.
		sys.exit(f"native_defer: misplaced return read or cleanup: {capture!r}")
	program = build / "defer.bc"
	optimized = build / "defer-opt.bc"
	compile_ir(ir, program, timeout=15)
	optimize_host(job, program, optimized)
	for binary in (program, optimized):
		# Verify dynamic path counts, captured bindings, snapshots and failure publication.
		result = subprocess.run([llvm / "lli", binary], timeout=15)
		if result.returncode != 42:
			# The fixture returns a distinct code for each violated invariant.
			sys.exit(f"native_defer: {binary} returned {result.returncode}")

	source = build / "defer-cases.xlls"
	unwind = ("declare void @drop()\ndeclare i32 @personality(...)\n"
		"define void @test({ ptr, i32 } %ex) personality ptr @personality {\n")
	resume = " resume { ptr, i32 } %ex\n}\n"
	source.write_text(unwind + resume)
	native = subprocess.check_output([driver, "expand", source], timeout=15)
	if native != source.read_bytes():
		# A native exceptional exit has no lexical cleanup obligation.
		sys.exit("native_defer: changed native resume")
	compile_ir(native, program, timeout=15)
	source.write_text(unwind + " &defer @drop()\n" + resume)
	result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
	error, = report(result, 1)["diagnostics"]
	if (error["code"] != "pending_cleanup" or selected(source.read_bytes(), error["location"]) != "resume"
		or selected(source.read_bytes(), error["related"]["location"]) != "&defer" or not error.get("help")):
		# LLVM accepts the same resume even if the compiler accidentally drops the registration.
		sys.exit(f"native_defer: missing exceptional exit diagnostic: {error}")

	sources, expected = rejection_cases("native_defer", Path("tests/fixtures/defer"))
	for case, body in sources.items():
		code, site = expected[case]
		source.write_text(body)
		# Inspect collects declarations without evaluating or validating the body.
		subprocess.run([driver, "inspect", source], stdout=subprocess.DEVNULL, check=True, timeout=15)
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Diagnose the actual registration, operand or transfer before LLVM runs.
			sys.exit(f"native_defer: {case} expected {code} at {site!r} for\n{body}got {error}")


def run_defer_trace(job, path):
	"""Assemble each cleanup trace and run it before and after optimization."""
	program = build / (path.stem + ".bc")
	optimized = build / (path.stem + "-opt.bc")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	compile_ir(ir, program, timeout=15)
	optimize_host(job, program, optimized)
	for binary in (program, optimized):
		# Compare the observable argument effects and cleanup order before and after optimization.
		result = subprocess.run([llvm / "lli", binary], timeout=15)
		if result.returncode != 42:
			# The fixture identifies the first incorrect path by its exit code.
			sys.exit(f"native_conditional_defer: {binary} returned {result.returncode}")
	return ir


def check_boolean_defer(job):
	"""Check the shape of boolean exits as well as their observable traces."""
	ir = run_defer_trace(job, Path("tests/native/boolean_defer.xlls"))

	def body(name):
		"""Isolate one fixture function without depending on generated names."""
		return ir.split(b"define internal i1 @" + name + b"(", 1)[1].split(b"\n}", 1)[0]

	dynamic = body(b"dynamic")
	if (dynamic.count(b"call i1 @operation(") != 1 or
			not re.search(rb"(%\S+) = call i1 @operation\([^\n]+\s+br i1 \1,", dynamic)):
		# Branch on the one saved result before the first cleanup effect.
		sys.exit(f"native_conditional_defer: repeated or delayed operation: {dynamic!r}")
	literal = body(b"literal")
	if literal.count(b"br i1 ") != 2 or literal.count(b"ret i1 false") != 2 or literal.count(b"ret i1 true") != 1:
		# Only the authored guard and conditional arm require branches.
		sys.exit(f"native_conditional_defer: split literal return: {literal!r}")
	shared = body(b"shared")
	if (shared.count(b"ret i1 false") != 1 or b"ret i1 %a" not in shared or
			shared.count(b"br i1 ") != 3):
		# The completed arm cannot disable P4 or split a later direct return.
		sys.exit(f"native_conditional_defer: unshared failure: {shared!r}")
	ordinary = body(b"ordinary")
	if b"br i1 " in ordinary or b"ret i1 %result" not in ordinary:
		# An ordinary defer needs no outcome dispatch.
		sys.exit(f"native_conditional_defer: split ordinary return: {ordinary!r}")


def check_defer_parity():
	"""Run identical controlled input through Python and both numbered stages."""
	path = Path("tests/fixtures/bootstrap/conditional_defer.xlls")
	# Snapshots, nested rejection and both operation results, then failed and successful loops.
	expected = b"3821" + b"8431" + b"52" + b"671" + b"672" + b"142537" + b"14253676" + b"0"
	for name, driver in (("python", bootstrap), ("a", build / "stage-1/xllc"), ("b", build / "stage-2/xllc")):
		# Compare actual effects with an independent trace so shared mistakes also fail.
		program = build / f"conditional-defer-{name}.bc"
		subprocess.run([driver, "build", path, "-o", program], check=True, timeout=15)
		result = subprocess.run([llvm / "lli", program], capture_output=True, timeout=15)
		if result.returncode or result.stdout != expected or result.stderr:
			# The exit code identifies the incorrect status or saved payload.
			sys.exit(f"native_conditional_defer: {name} expected {expected!r}, got {result}")


def native_conditional_defer(job):
	"""Verify selected exit calls, ownership obligations and selector diagnostics."""
	path = Path("tests/native/conditional_defer.xlls")
	run_defer_trace(job, path)
	check_boolean_defer(job)
	check_defer_parity()

	doc = json.loads(subprocess.check_output([driver, "inspect", path, "--symbol", "@mixed", "--json"], timeout=15))
	cleanup = doc["symbol"]["cleanup"]
	steps = [(e["kind"], [s["action"] for s in e["steps"]]) for e in cleanup["events"]]
	if len(cleanup["actions"]) != 5 or steps != [("try_failure", [5, 4, 3, 1]), ("return", [5, 3, 2, 1])]:
		# Both exits share the same owner but select distinct pending calls.
		sys.exit(f"native_conditional_defer: {cleanup}")

	source = build / "conditional-defer-cases.xlls"
	sources, expected = rejection_cases("native_conditional_defer", Path("tests/fixtures/conditional_defer"))
	for case, body in sources.items():
		code, site = expected[case]
		source.write_text(body)
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Keep selector, operand and ownership errors independently actionable.
			sys.exit(f"native_conditional_defer: {case} expected {code} at {site!r} for\n{body}got {error}")

	header = ("%H = &struct { n: i32 }\n&builtin destroy\ndeclare void @drop(&ref %H)\n"
		"declare void @read(i32)\ndeclare !i32 @f()\n")
	# A failure-only action still holds the owner even when this function always succeeds.
	source.write_text(header + "; Exercise an invalid registration or move.\ndefine !void @test() {\n"
		" &own ~a: %H = zeroinitializer\n &defer(failure) @read(~a/n)\n ~b = &move ~a\n &ret\n}\n")
	result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
	error, = report(result, 1)["diagnostics"]
	if (error["code"] != "deferred_move" or selected(source.read_bytes(), error["location"]) != "&move ~a"
			or not error.get("help")):
		# The diagnostic must select the move that would invalidate cleanup.
		sys.exit(f"native_conditional_defer: wrong deferred move diagnostic: {error}")
