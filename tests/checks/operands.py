# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Generated operands, bootstrap comparisons and path-specific procedures."""

from pathlib import Path
import re
import runpy
import subprocess
import sys

from execution_tests import execute_fixture, execute_fixtures
from rejection_tests import cases as rejection_cases, check_rejections, check_type_rejection, rejections
from runner_support import bootstrap, build, llvm, run_example


def native_expand_operands():
	"""Check nested evaluation, replacement lifetimes and LLVM placement policies."""
	driver = build / "xllc"
	program = build / "operands.bc"

	programs = execute_fixtures("native_expand_operands", program)
	ir = programs["operands"]
	write = ir.split(b"define void @write(", 1)[1].split(b"}", 1)[0]
	gep = b"ptr getelementptr ([4 x i32], ptr @items, i64 0, i64 1)"
	if write.count(b"load i32, ptr") != 1 or write.count(gep) != 1 or b"store i32 %" not in write:
		# A constant-expression GEP belongs to the store and needs no temporary.
		sys.exit(f"native_expand_operands: wrong constant destination: {write!r}")
	main = ir.split(b"define i32 @main()", 1)[1]
	ordered = re.search(
		rb"(%[\w.]+) = load i32, ptr [^\n]+\s+(%[\w.]+) = load i32, ptr [^\n]+\s+"
		rb"(%[\w.]+) = load i32, ptr [^\n]+\s+(%[\w.]+) = mul i32 \2, \3\s+"
		rb'%"~n &\(ignored\)" = add nsw i32 \1, \4 ; ~\(ignored\)', main)
	if (not ordered or b"%named = add i32 %loaded," not in main
			or not re.search(rb"add i32 40, 2\s+%[\w.]+ = sub i32 2, 1\s+%v = select", main)):
		# The outer left operand loads first, followed by eager nested operands in order.
		sys.exit(f"native_expand_operands: wrong evaluation order: {main!r}")
	if (b"phi ptr [ %xllc.arg.0, %start ]" not in ir or b"i32 42, label %yes" not in ir
			or not re.search(rb"musttail call i32 @choose\(i32 %[\w.]+\)\s+ret i32 %r", ir)):
		# Direct inputs and case constants stay in place without splitting a musttail return.
		sys.exit(f"native_expand_operands: unsafe native operand placement: {ir!r}")

	args = b", ".join([b"i32 ~n"] * 12)
	good = (b"define i32 @good(i32 ~n) {\n %sum = add nsw i32 ~n, &(call i32 (i32, ...) @first("
		+ args + b"))\n ret i32 %sum\n}\n")
	bad = good.replace(b"@good", b"@bad").replace(b"~n))", b"~missing))")
	# A standalone shorthand parent cannot rely on a raw instruction to unwind its mark.
	inner = b"@wide(" + b"~n, " * 11 + b"27)"
	parent = b"define void @outer(i32 ~n) {\n @pair(~n, " + inner + b")\n &ret\n}\n"
	failed = parent.replace(b"@outer", b"@failed").replace(b"27)", b"~missing)")
	signatures = b"declare void @pair(i32, i32)\ndeclare i32 @wide(" + b"i32, " * 11 + b"i32)\n"
	(build / "operand-stack.xlls").write_bytes(good + bad + parent + failed + signatures)
	run_example("native_operands", 0, "tests/native", stderr=b"")
	source = build / "operand-cases.xlls"
	source.write_bytes(
		b"@a = global i32 42\n"
		b"define fastcc i32 @read(ptr %p) { %v = load i32, ptr %p ret i32 %v }\n"
		b"define i32 @main() {\n ret i32 &(call fastcc i32 @read(ptr getelementptr ; ignored (\r\n"
		b" inbounds ; ignored )\n (i32, ptr @a, i32 0)))\n}\n")
	constant = execute_fixture("native_expand_operands", source, program, 42)
	if b"call fastcc i32 @read(ptr getelementptr ; ignored (\r\n" not in constant:
		# A nonvoid result and literal index keep the convention and surrounding trivia.
		sys.exit("native_expand_operands: lost multiline constant expression")

	for name, context, result, _ in rejections("native_expand_operands", driver, source):
		if name == "phi-expression" and b"incoming path" not in result.stderr:
			# Give the author a placement that does not alter the predecessor edges.
			sys.exit(f"{context}, missing phi guidance: {result.stderr!r}")

	# Keep generated stress inputs and exact byte sequences outside the text fixtures.
	for body, code in (
		(b"call void @use(ptr getelementptr ; )\r\n inbounds ; (\n (i32, ptr @a, i32 ~x))", b"constant_operand_required"),
		(b"ret i32 " + b"&(add i32 1, " * 90 + b"2" + b")" * 90, b"expression_depth"),
	):
		# Verify failures at the requester without publishing any prerequisites.
		source.write_bytes(b"define i32 @bad(i32 ~x) {\n " + body + b"\n}\n")
		result = subprocess.run([driver, "expand", source], capture_output=True, timeout=15)
		if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr:
			# A parser error or stack overflow must not masquerade as an operand diagnostic.
			sys.exit(f"native_expand_operands: expected {code!r} for {body!r}: {result}")


def check_address_paths(driver):
	"""Check address lowering and migration diagnostics in both compilers."""
	python = runpy.run_path(bootstrap)
	current = Path("tests/native/addr.xlls").read_bytes()
	source = build / "explicit-addr.xlls"
	output = build / "explicit-addr.bc"

	def native(data):
		"""Expand one native module through the command line."""
		source.write_bytes(data)
		return subprocess.check_output([driver, "expand", source], timeout=15)

	for expand in (native, python["expand"]):
		ir = expand(current)
		if ir.count(b"call i64 @once()") != 1 or ir.count(b"&addr(~x)") != 2:
			# Nested indices execute once and native data stays untouched.
			sys.exit(f"address lowering differs for {expand}: {ir!r}")
		subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
		if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
			# The selected field and nested array slot must alias the intended objects.
			sys.exit(f"address execution failed for {expand}")
	raw = b'@bytes = constant [5 x i8] c"&~ &%"\n; &~slot and &%p[]\ndefine void @"&~name"() { ret void }\n'
	for expand in (native, python["expand"]):
		# Neither comments nor LLVM strings and quoted identifiers are operands.
		if expand(raw) != raw:
			sys.exit("retired syntax altered raw LLVM")
	for data, code, hint in (
		(b"define ptr @bad(i32 ~n) { &ret &~n }", b"removed_address", b"&addr(path)"),
		(b"define ptr @bad(ptr(i32) %p) { ret ptr &%p[] }", b"removed_address", b"&addr(path)"),
		(b"declare void @bad(&ref [i32])", b"unbounded_array", b"[N x T] or ptr(T)"),
	):
		# Expansion and interface inspection must agree on retired spellings.
		source.write_bytes(data + b"\n")
		for action in ("expand", "inspect"):
			result = subprocess.run([driver, action, source], capture_output=True, timeout=15)
			if result.returncode != 1 or code not in result.stderr or hint not in result.stderr:
				# A generic parse error would lose the migration advice.
				sys.exit(f"missing migration diagnostic for {data!r}: {result}")
		try:
			python["expand"](data + b"\n")
		except ValueError as error:
			# The bootstrap must also point at the replacement syntax.
			if hint not in str(error).encode():
				raise
		else:
			sys.exit(f"bootstrap accepted retired syntax {data!r}")
	for path in (b"%p", b"%box/n"):
		data = b"%Box = &struct { n: i32 }\ndefine ptr @bad(ptr %p, %Box %box) {\n &ret &addr(" + path + b")\n}\n"
		source.write_bytes(data)
		result = subprocess.run([driver, "expand", source], capture_output=True, timeout=15)
		if result.returncode != 1 or result.stdout or b"invalid_ssa_address" not in result.stderr:
			# Neither a register nor an extracted SSA field owns storage.
			sys.exit(f"addressable SSA value {path}: {result}")
		try:
			python["expand"](data)
		except ValueError as error:
			# Require rejection by the address parser or SSA field resolver.
			if "cannot address" not in str(error):
				raise
		else:
			# The controlled bootstrap must reject the same two shapes.
			sys.exit(f"bootstrap accepted address of {path}")
	source.write_text("define void @bad(&const i32 ~n) {\n ~p = &addr(~n)\n ~p[] = 1\n &ret\n}\n")
	result = subprocess.run([driver, "expand", source], capture_output=True, timeout=15)
	if result.returncode != 1 or b"readonly_store" not in result.stderr:
		# A captured pointer must retain the original protection.
		sys.exit(f"address lost read-only access: {result}")


def check_opaque_elements(driver):
	"""Check opaque operand diagnostics at their disambiguated source sites."""
	source = build / "opaque-element-cases.xlls"
	# The second dereference has no inherited layout, and the width conflict is at the use of %n.
	positions = {"reused-layout": (4, 9), "scalar-width": (3, 12)}
	inputs, expected = rejection_cases("native_expand_paths", Path("tests/fixtures/opaque_elements"))
	for name, body in inputs.items():
		# A prefix supplies only the missing final layout for this operation.
		check_type_rejection(driver, source, name, body, *expected[name], position=positions.get(name))


def native_expand_paths():
	"""Check storage traversal, index widths and evaluation order through LLVM."""
	driver = build / "xllc"
	check_address_paths(driver)
	check_opaque_elements(driver)
	program = build / "paths.bc"
	# A late base load or recomputed destination changes the observed matrix.
	ir = execute_fixtures("native_expand_paths", program)["paths"]
	if any(word in ir for word in (b"inbounds", b"sext ", b"zext ", b"trunc ")):
		# Neither bounds guarantees nor signedness can be inferred from a path.
		sys.exit("native_expand_paths: implicit bounds or index conversion")
	for fragment in (
		b"getelementptr ptr, ptr %args, i64 1",
		b"load ptr, ptr %xllc.arg.1",
		b"%row = load ptr, ptr ",
		b"getelementptr i32, ptr %row, i16 %col",
		b"getelementptr i32, ptr %data, i64 %i",
		b"getelementptr i32, ptr %data, i32 1",
		b"getelementptr i32, ptr %p, i32 %i",
		b"%base = getelementptr [2 x ptr], ptr ",
		b", i32 0, i16 1", b", i32 0, i16 %", b", i32 %"):
		# Inspect widths and direct base selection even when zero indices alias.
		if fragment not in ir:
			# Identify the missing operation without depending on temporary numbering.
			sys.exit(f"native_expand_paths: missing {fragment!r} in {ir!r}")
	read = ir.split(b"define i32 @read(", 1)[1].split(b"}", 1)[0]
	if read.count(b" = load ") != 2 or b"load ptr, ptr %table" in read:
		# The SSA root already supplies the first address of the two-level path.
		sys.exit(f"native_expand_paths: wrong dereference depth: {read!r}")
	source = build / "paths-negative.xlls"
	check_rejections("native_expand_paths", driver, source)

	# Exercise the generated nesting limit without a long literal fixture.
	(body, code) = (b'ret i32 ' + b'%p[' * 80 + b'0' + b']' * 80, b'expression_depth')
	# Each failure must discard all intermediate loads and address calculations.
	source.write_bytes(b"define i32 @bad(ptr %opaque, ptr(i32) %p, i16 %i, &ref [2 x i32] ~view) {\n " + body + b"\n}\n")
	result = subprocess.run([driver, "expand", source], capture_output=True, timeout=15)
	if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr:
		# Distinguish the requested diagnostic from an unrelated scanner failure.
		sys.exit(f"native_expand_paths: expected {code!r} for {body!r}: {result}")
