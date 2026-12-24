# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check generic call ABI, argument evidence and nested path evaluation."""

from pathlib import Path
import re
import runpy
import subprocess
import sys

from runner.operations import compile_ir, report
from runner.rejections import cases as rejection_cases, named_rejections
from runner.support import build, inspect_json, llvm, selected


driver = build / "xllc"
fixtures = Path("tests/fixtures")


def check_execution(ir, program, failure):
	"""Run the inspected expansion so code generation cannot mask a layout mismatch."""
	compile_ir(ir, program)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# Each caller identifies the observation made by its own entry point.
		sys.exit(failure)


def native_generic_abi():
	"""Verify the erased header independently with native LLVM calls."""
	source = Path("tests/native/generic_abi.xlls")
	output = build / "generic-abi.bc"
	ir = subprocess.check_output([driver, "expand", source], timeout=15)
	for expected in (
		b"%Header = type { ptr, i64 }",
		b"declare void @external(ptr %xllc.out.0, i32, ptr, ptr, ptr, i64 %xllc.size.0, i64 %xllc.align.0, i64 %xllc.size.1, i64 %xllc.align.1)",
		b"declare void @varargs(i32, i64 %xllc.size.0, i64 %xllc.align.0, ...)",
		b"define void @never(ptr %xllc.out.0, i64 %xllc.size.0, i64 %xllc.align.0)",
		b"define ptr @forward(ptr %p, i64 %xllc.size.0, i64 %xllc.align.0)",
		b"i64 %xllc_.align.0, i64 %xllc_.size.1, i64 %xllc_.align.1, i64 %xllc_.size.2",
	):
		# Execution alone cannot distinguish every unused scalar or pointer.
		if expected not in ir:
			sys.exit(f"missing generic ABI fragment {expected!r}: {ir!r}")
	if ir.count(b"alloca i64") != 1 or b"alloca ptr" in ir:
		# Only the concrete mutable integer needs a callee copy.
		sys.exit(f"unexpected generic parameter copy: {ir!r}")
	compile_ir(ir, output)
	subprocess.run([llvm / "lli", output], check=True, timeout=15)
	items = inspect_json(source)["declarations"]
	external = items[1]
	if (external["return"]["kind"] != "variable" or len(external["parameters"]) != 4 or
			external["parameters"][1]["abi"] != "ptr" or external["parameters"][2]["mode"] != "&ref"):
		# Hidden operands do not replace the source-level parameter inventory.
		sys.exit(f"lost generic source interface: {external}")

	path = build / "generic-abi-invalid.xlls"
	sources, expected = rejection_cases("native_generic_abi", fixtures / "generic_abi")
	for case, body in sources.items():
		code, site = expected[case]
		if site != "-":
			# These stderr checks accept either the parameter or the first body line.
			sys.exit(f"native_generic_abi: {case} expected '-' for {code}, got {site!r}")
		path.write_text(body)
		result = subprocess.run([driver, "expand", path], capture_output=True, timeout=15)
		if (result.returncode != 1 or result.stdout or b"help:" not in result.stderr or
				not re.search(rb":[23]:\d+: error\[" + code.encode() + rb"\]", result.stderr)):
			# Check the original body or parameter site after directive removal.
			sys.exit(f"native_generic_abi: {case} expected {code} at line 2 or 3 for {body!r}: {result}")


def native_generic_calls():
	"""Compare explicit G2 calls and check the native caller's substituted types."""
	output = build / "generic-calls.bc"

	g2 = fixtures / "generic/generic.xlls"
	bootstrap = runpy.run_path("bootstrap/xllc.py")["expand"](g2.read_bytes())
	native = subprocess.check_output([driver, "expand", g2], timeout=15)
	compile_ir(native, output)
	status = subprocess.run([llvm / "lli", output], timeout=15).returncode
	if status != 42:
		# The result checks the runtime ABI independently of the IR assertions.
		sys.exit(f"native_generic_calls: {g2} returned {status}")
	for name in (b"@check", b"@unused"):
		# Compare the entire hidden suffix independently of generated SSA names.
		pattern = rb"call i32 " + name + rb"\(.*?(i64 ptrtoint .*)\)"
		expected, = re.findall(pattern, bootstrap)
		actual, = re.findall(pattern, native)
		if actual != expected:
			# Report the exact pair sequence emitted for the shared callee.
			sys.exit(f"native_generic_calls: G2 layout mismatch for {name!r}: {actual!r}")

	path = build / "explicit-call.xlls"
	header = ("&generic T, U\ndeclare i32 @query(ptr(T))\n"
		"&generic V\ndeclare i32 @slot(&ref ptr(V))\n"
		"&generic W\ndeclare ptr(W) @forward(ptr(W))\n"
		"&generic X\ndeclare X @output()\n"
		"&generic Y\ndeclare i32 @snapshot(Y)\n"
		"&generic Z\ndeclare i32 @deep(" + "ptr(" * 65 + "Z" + ")" * 65 + ")\n"
		"declare i32 @plain()\n&generic Caller\n"
		"define i32 @bad(ptr(i16) %p, ptr(ptr(i16)) %pp) {\n &ret ")
	sources, expected = rejection_cases("native_generic_calls", fixtures / "generic_calls")
	for case, call in sources.items():
		code, site = expected[case]
		# Locate the requested spelling inside the call, excluding the generated declarations.
		before, marker, _ = call.partition(site)
		if not marker:
			# A stale selection must identify the fixture before invoking the compiler.
			sys.exit(f"native_generic_calls: {case} missing {site!r} in {call!r} for {code}")
		prefix = (header + before).encode()
		line = prefix.count(b"\n") + 1
		column = len(prefix) - prefix.rfind(b"\n")
		path.write_text(header + call + "}\n")
		result = subprocess.run([driver, "expand", path], capture_output=True, timeout=15)
		location = f":{line}:{column}: error[{code}]".encode()
		if result.returncode != 1 or result.stdout or location not in result.stderr or b"help:" not in result.stderr:
			# Separate call syntax errors from declaration and assembly failures.
			sys.exit(f"native_generic_calls: {case} expected {location!r} for {site!r} in {call!r}: {result}")
		if code == "wrong_type_arity" and b":1:1: note:" not in result.stderr:
			# The declaration note must select the callee's binder list.
			sys.exit(f"native_generic_calls: {case} missing type declaration: {result}")
		if code == "invalid_reference_argument" and b"expected ptr(ptr(i32)), got ptr(ptr(i16))" not in result.stderr:
			# Render the substituted nested type even though both operands lower to ptr.
			sys.exit(f"native_generic_calls: {case} stale template annotation: {result}")


def native_generic_evidence_lowering():
	"""Check simultaneous substitution and source origins before erasing pointers."""
	program = build / "generic-evidence.bc"
	ir = subprocess.check_output([driver, "expand", "tests/native/generic_evidence.xlls"], timeout=15)
	for expected in (
		b"@sizes(ptr %b, ptr %a, i64 %xllc.size.1, i64 %xllc.align.1, i64 %xllc.size.0, i64 %xllc.align.0)",
		b"i64 %xllc.size.0, i64 %xllc.align.0, i64 ptrtoint (ptr getelementptr (ptr, ptr null, i32 1)",
		b"@measure(ptr %wrapped, i64 ptrtoint (ptr getelementptr (i32, ptr null, i32 1)",
	):
		# Execution checks sizes while these assertions also cover unused alignments.
		if expected not in ir:
			# Fail independently of the caller and callee agreeing on a wrong order.
			sys.exit(f"native_generic_evidence_lowering: missing layout sequence {expected!r}: {ir!r}")
	# Distinct exit codes in the fixture identify incorrect substitutions.
	check_execution(ir, program, "native_generic_evidence_lowering: incorrect forwarded layouts")

	path = build / "evidence-errors.xlls"
	for case, source, (first, later) in named_rejections("generic_evidence_lowering"):
		# Compare the two use sites even when the LLVM operands have identical types.
		path.write_bytes(source)
		result = subprocess.run([driver, "check", path, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		data = path.read_bytes()
		if (error["code"] != "conflicting_type_arguments" or "T" not in error["message"] or not error.get("help") or
				selected(data, error["location"]) != later or selected(data, error["related"]["location"]) != first or
				error["location"]["line"] != 6 or error["related"]["location"]["line"] != 6):
			# Retain the first disagreement, including its initial binding site.
			sys.exit(f"native_generic_evidence_lowering: wrong conflict origins for {case}: {error}")


def native_generic_paths():
	"""Check discovery, source order and replacement ownership across nested calls."""
	program = build / "generic-paths.bc"
	fixture = Path("tests/native/generic_paths.xlls")
	ir = subprocess.check_output([driver, "expand", fixture], timeout=15)
	source = build / "nested-evidence.xlls"
	prefix, body = fixture.read_text().split("define i32 @main()", 1)
	source.write_text(prefix + "define i32 @main()" + body.replace("@keep(", "@keep<i32>(").replace("@choose(", "@choose<i32>("))
	if subprocess.check_output([driver, "expand", source], timeout=15) != ir:
		# Explicit calls bypass discovery, exposing any extra loads or consumed names.
		sys.exit("native_generic_paths: inferred and explicit instructions differ")
	for step in (b"call i32 @redirect(", b"call ptr @choose(", b"call ptr @fixed("):
		# A second evaluation can be hidden when both invocations return the same pointer.
		if ir.count(step) != 1:
			# Identify which discovery step leaked into emitted instructions.
			sys.exit(f"native_generic_paths: expected one {step!r}")
	# The fixture checks snapshots on either side of a mutating index.
	check_execution(ir, program, "native_generic_paths: incorrect evaluation order or base capture")

	header = ("&generic T\ndefine ptr(T) @pick(i32 %tag, ptr(T) %p, i32 %tail) { &ret %p }\n")
	expr = "&addr(~value)"
	for tag in range(24):
		# Force growth with each parent's first replacement still on the stack.
		expr = f"@pick({tag}, {expr}, {100 + tag})"
	source.write_text(header + "define i32 @main() {\n ~value: i32 = 42\n %p = " + expr + "\n &ret %p[]\n}\n")
	ir = subprocess.check_output([driver, "expand", source], timeout=15)
	pairs = re.findall(rb"call ptr @pick\(i32 (\d+), ptr [^,]+, i32 (\d+),", ir)
	if [(int(a), int(b)) for a, b in pairs] != [(i, 100 + i) for i in range(24)]:
		# Compare the two siblings around each nested operand in evaluation order.
		sys.exit(f"native_generic_paths: lost pending replacements: {pairs}")
	# The deepest address must reach the outermost annotated result.
	check_execution(ir, program, "native_generic_paths: incorrect nested result")

	deep = "@pick(1, " * 65 + "&addr(~value)" + ", 2)" * 65
	source.write_text(header + "define void @test() {\n ~value: i32\n " + deep + "\n ret void\n}\n")
	result = subprocess.run([driver, "expand", source], capture_output=True, timeout=15)
	if result.returncode != 1 or result.stdout or b"expression_depth" not in result.stderr or b":5:" not in result.stderr:
		# Recursive discovery must stop before building an unbounded scanner stack.
		sys.exit(f"native_generic_paths: missing nesting limit: {result}")

	header += "&generic U\ndeclare void @same(ptr(U), ptr(U))\ndefine void @test(ptr(i16) %a, ptr(i32) %b) {\n "
	first = "@pick(1, &addr(%a[0]), 2)"
	later = "&addr(%b[0])"
	source.write_text(header + f"@same({first}, {later})\n ret void\n}}\n")
	error, = report(subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15), 1)["diagnostics"]
	data = source.read_bytes()
	if (error["code"] != "conflicting_type_arguments" or not error.get("help")
			or selected(data, error["location"]) != later or selected(data, error["related"]["location"]) != first):
		# The parent must cite its actual argument spans, including the nested call.
		sys.exit(f"native_generic_paths: wrong conflict locations: {error}")
