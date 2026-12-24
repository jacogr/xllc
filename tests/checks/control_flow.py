# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check call evaluation, conditional continuations and loop exits."""

from pathlib import Path
import re
import runpy
import subprocess
import sys

from checks.generic_calls import (
	native_generic_abi, native_generic_calls, native_generic_evidence_lowering, native_generic_paths,
)
from checks.generic_types import native_aliases, native_erased, native_generic_headers, native_slots
from checks.literals import native_expand_literals
from checks.operands import check_operand_rejections
from runner.discovery import legacy, legacy_execution
from runner.legacy import execute_fixtures
from runner.operations import bootstrap, compile_ir
from runner.plan import groups
from runner.profiles import snippets
from runner.rejections import case_sources, rejections
from runner.support import build, llvm


driver = build / "xllc"
fixtures = Path("tests/fixtures")


def registered():
	"""Keep borrowing under calls and retain the separate execution and rejection selectors."""
	return (
		*groups(
			legacy(native_expand_calls, "expand_calls", "borrowing"),
			legacy_execution(native_expand_conditionals), legacy_execution(native_expand_loops),
			legacy_execution(native_expand_literals), legacy(native_generic_abi),
			legacy(native_generic_calls), native_generic_evidence_lowering, native_generic_paths,
			legacy(native_generic_headers), native=True
		),
		*groups(legacy(native_aliases), native=True, bindings=True),
		*groups(native_slots, native=True),
		*groups(legacy(native_erased), native=True, bindings=True),
	)


def check_depth(source, header, body, code, *, timeout=15, require_help=True):
	"""Require the nesting diagnostic without publishing a partial expansion."""
	source.write_bytes(header + body + b"\n}\n")
	result = subprocess.run([driver, "expand", source], capture_output=True, timeout=timeout)
	if (result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr
			or require_help and b"help:" not in result.stderr):
		# Control diagnostics also suggest how to reduce the nesting depth.
		sys.exit(f"{source}: expected {code!r} for {body!r}: {result}")


def check_borrowing(driver):
	"""Compare implicit paths and explicit addresses through both translators."""
	path = Path("tests/native/borrow.xlls")
	output = build / "borrow.bc"
	for ir in (subprocess.check_output([driver, "expand", path], timeout=15), runpy.run_path(bootstrap)["expand"](path.read_bytes())):
		forward = ir.split(b"define void @forward(", 1)[1].split(b"}", 1)[0]
		if b"call void @bump(ptr %xllc.arg.0)" not in forward or b"load " in forward or b"alloca " in forward:
			# A matching reference forwards the original address without a spill.
			sys.exit(f"borrow changed object identity: {forward!r}")
		compile_ir(ir, output, timeout=15)
		if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
			# Conditional exits distinguish early capture from late index evaluation.
			sys.exit("borrowed the wrong object or evaluated a skipped cleanup")

	source = build / "borrow-cases.xlls"
	folder = fixtures / "borrowing"
	inputs = case_sources(folder.name, folder)
	source.write_text(inputs.pop("valid"))
	subprocess.run([driver, "build", source, "-o", output], check=True, timeout=15)
	check_operand_rejections(driver, source, folder, inputs)


def native_expand_calls():
	"""Run observable call ordering and check diagnostics against resolved interfaces."""
	check_borrowing(driver)
	program = build / "calls-native.bc"
	result = subprocess.run([driver, "expand", "tests/native/calls.xlls"], capture_output=True, timeout=15)
	if result.returncode or result.stderr:
		# Distinguish an expansion failure from invalid generated LLVM.
		sys.exit(f"native_expand_calls: expansion failed: {result}")
	ir = result.stdout
	compile_ir(ir, program)
	for name, expected in (("loads", 15), ("nested", 113), ("destination", 1), ("main", 42)):
		# Execute each scenario separately so one wrong result cannot cancel another.
		status = subprocess.run([llvm / "lli", "--entry-function=" + name, program], timeout=10).returncode
		if status != expected:
			# Include the scenario name to identify the failed ordering guarantee.
			sys.exit(f"native_expand_calls: {name} returned {status}, expected {expected}")
	main = ir.split(b"define i32 @main()", 1)[1].split(b"}", 1)[0]
	if not re.search(rb"%xllc[\w.]+ = call i32 @take\(ptr [^)]*\).*%0 = add", main, re.S):
		# Discarding a non-void call must preserve the first numeric slot.
		sys.exit(f"native_expand_calls: missing discarded result name: {main!r}")

	source = build / "call-cases.xlls"
	source.write_bytes(snippets(fixtures / "expand_calls/abi.xlls")["annotation"])
	result = subprocess.run([driver, "expand", source], capture_output=True, timeout=10)
	if (result.returncode or b"%p = call ptr @alloc(i64 4)" not in result.stdout
			or b"call fastcc i32 @native(i32 %x)" not in result.stdout or b"call i32 @read(ptr %p)" not in result.stdout):
		# Explicit annotations can refine an opaque result and raw calls keep their ABI.
		sys.exit(f"native_expand_calls: incorrect ABI or missing annotation: {result}")
	compile_ir(result.stdout, program)

	header = (b"define i32 @take(&ref i32 ~n) { &ret ~n }\n"
		b"declare void @sink()\ndeclare i32 @id(i32)\ndeclare i32 @var(i32, ...)\n"
		b"declare fastcc i32 @fast(i32)\ndeclare i32 @attr(i32 noundef)\n")
	for name, context, result, _ in rejections("native_expand_calls", driver, source, timeout=10):
		if name == "ref-storage" and (b":8:8: error[" not in result.stderr or b":1:18: note:" not in result.stderr):
			# Point to the mismatched storage argument and the original parameter.
			sys.exit(f"{context}, wrong reference locations: {result.stderr!r}")
		if name == "missing-arg" and (b":8:2: error[" not in result.stderr or b":1:17: note:" not in result.stderr):
			# A missing operand has no source span, so cite the complete call and parameter list.
			sys.exit(f"{context}, wrong arity locations: {result.stderr!r}")

	# Generated calls exceed the expression limit after a valid definition.
	body = b"&ret " + b"@id(" * 80 + b"0" + b")" * 80
	check_depth(source, header + b"define i32 @bad(i32 ~n, ptr(i8) %wrong) {\n ", body,
		b"expression_depth", timeout=10, require_help=False)


def native_expand_conditionals():
	"""Check conditional continuations and region requirements in both directions."""
	program = build / "conditional.bc"
	source = build / "conditional-cases.xlls"

	def expand(data):
		"""Exercise the native command independently of LLVM verification."""
		source.write_bytes(data)
		return subprocess.run([driver, "expand", source], capture_output=True, timeout=15)

	# Both outcomes of the first test must avoid eager alternate evaluation.
	ir = execute_fixtures("native_expand_conditionals", program)["conditional"]
	finish = ir.split(b"define i32 @finish(", 1)[1].split(b"}", 1)[0]
	if finish.count(b"br i1 ") != 1 or finish.count(b"ret i32 ") != 2 or b"br label" in finish or b"xor i1" in finish:
		# Fully terminated arms need neither a synthetic continuation nor an inversion.
		sys.exit(f"native_expand_conditionals: unexpected merge or negation: {finish!r}")
	if b"label %done[]" not in ir or b'i32 7, label %"se\\6Cected"' not in ir:
		# Only the selector and symbolic constant should change in the switch.
		sys.exit(f"native_expand_conditionals: damaged native switch: {ir!r}")

	for other in (b"&ret 0", b""):
		# Only the terminating alternate leaves the definition dominating its use.
		result = expand(b"define i32 @f(i1 %flag) {\n &if %flag { %v: i32 = add i32 1, 2 } &else { "
			+ other + b" }\n &ret %v\n}\n")
		if result.returncode or result.stderr:
			# SSA annotations survive arm exit irrespective of dominance.
			sys.exit(f"native_expand_conditionals: premature SSA rejection: {result}")
		verified = compile_ir(result.stdout, program, check=False)
		if other:
			# The successful arm is the sole predecessor of the merge.
			verified.check_returncode()
		elif not verified.returncode or b"dominate" not in verified.stderr:
			# LLVM must reject the bypassing edge instead of accepting a repaired graph.
			sys.exit(f"native_expand_conditionals: missing dominance rejection: {verified}")

	# Native whitespace can separate a return type from its operand or join two blocks.
	boundaries = snippets(fixtures / "expand_conditionals/boundaries.xlls")
	result = expand(boundaries["whitespace"])
	if result.returncode or b"ret i32\n %n" not in result.stdout or b"br label %a a: ret i32 %n" not in result.stdout:
		# Raw return operands and same-line block boundaries retain their original bytes.
		sys.exit(f"native_expand_conditionals: lost native instruction boundary: {result}")
	compile_ir(result.stdout, program)

	native = boundaries["indirect"]
	result = expand(native)
	if result.returncode or result.stdout != native:
		# Entirely native exceptional or indirect transfers remain LLVM's responsibility.
		sys.exit(f"native_expand_conditionals: changed native transfer: {result}")
	result = expand(boundaries["digits"])
	if result.returncode or result.stderr:
		# The numeric slot and quoted digit name belong to different regions.
		sys.exit(f"native_expand_conditionals: conflated label identities: {result}")
	compile_ir(result.stdout, program)

	# Nested arms must fail before any staged instructions become visible.
	body = b"&if true { " * 80 + b"&ret" + b" }" * 80
	check_depth(source, b"define void @bad(i1 %flag, i32 %n, ptr %ptr) {\nentry:\n ", body, b"control_depth")


def native_expand_loops():
	"""Verify structured exits, lexical regions and single-evaluation propagation."""
	program = build / "loops-native.bc"

	programs = execute_fixtures("native_expand_loops", program)
	guard = programs["try"]
	if guard.count(b"call i1 @advance(") != 1 or guard.count(b"ret i1 false") != 1:
		# All three guards share one failure return without duplicating the operand.
		sys.exit(f"native_expand_loops: duplicated guard or failure path: {guard!r}")
	shared = programs["shared_failure"]
	run = shared.split(b"define internal i1 @run(", 1)[1].split(b"\n}", 1)[0]
	check = shared.split(b"define internal i1 @check(", 1)[1].split(b"\n}", 1)[0]
	if run.count(b"ret i1 false") != 3 or run.count(b"call void @count(") != 3:
		# One shared return, two inline failures and the normal arm cleanup.
		sys.exit(f"native_expand_loops: incorrect failure or cleanup sharing: {run!r}")
	if check.count(b"ret i1 false") != 1:
		# Repeated guards in a second function need their own definition.
		sys.exit(f"native_expand_loops: missing function-local return: {check!r}")
	ir = programs["loops"]
	closed = ir.split(b"define void @closed()", 1)[1].split(b"}", 1)[0]
	if closed.count(b"br label %") != 1 or b"ret void" not in closed or b"unreachable" not in closed:
		# LLVM accepts anonymous dead blocks, so also forbid a redundant back edge.
		sys.exit(f"native_expand_loops: unexpected transfer after return: {closed!r}")
	if b"xor i1" in ir or ir.count(b"call i1 @visit(") != 1:
		# A negated condition swaps destinations and header work is emitted only once.
		sys.exit("native_expand_loops: incorrect condition lowering")

	# Alternate loop and conditional frames to exercise the shared control limit.
	body = b"&while true { &if true { " * 34 + b"&break" + b" } }" * 34
	check_depth(build / "loop-cases.xlls", b"define void @bad(i1 %flag, i32 %n) {\nentry:\n ", body, b"control_depth")
