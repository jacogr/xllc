# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check scalar, binding, operand and field lowering."""

import json
import re
import runpy
import subprocess
import sys

from checks.expansion import expansion_probes
from checks.operands import native_expand_operands, native_expand_paths
from runner.discovery import legacy, legacy_execution
from runner.legacy import execute_fixtures
from runner.operations import binding_args, bootstrap, compile_ir, unique
from runner.plan import groups
from runner.rejections import check_rejections, named_rejections
from runner.support import build, compiler, llvm, run_example


def registered():
	"""Preserve selector order and the requirements of each expansion check."""
	return (
		*groups(
			native_expand_bindings_lowering, legacy_execution(native_expand_scalar),
			legacy_execution(native_expand_operands), native=True, bindings=True
		),
		*groups(legacy_execution(native_expand_paths, "opaque_elements"), native=True),
		*groups(
			legacy(native_expand_fields, "expand_fields", "ssa_fields", execute=True), native=True,
			bindings=True
		),
	)


def native_expand_bindings_lowering():
	"""Verify entry setup, source annotations and sparse collision checks."""
	source = build / "local-bindings.xlls"
	output = build / "bindings.bc"
	layout = b"%Pair = &struct { left: i32, right: ptr(i8) }\n"

	def expand(data):
		"""Exercise the same standalone expansion path for success and diagnostics."""
		source.write_bytes(layout + data)
		return subprocess.run([build / "xllc", "expand", source], capture_output=True, timeout=15)

	result = expand(
		b'define i32 @consume(i32 ~x, i32 %x, &ref [2 x i8] ~data, %Pair %p) {\n'
		b'"entry\\2Ename":\n'
		b'  %p.right = %p/right\n  %q: ptr(i8) = freeze ptr %p.right\n'
		b'  %raw.name = add i32 %x, %p/left\n'
		b'  %sum = add i32 %raw.name, 1\n  ret i32 %sum\n}\n'
		b'define i32 @main() {\n'
		b'  %pair: %Pair = insertvalue %Pair zeroinitializer, i32 40, 0\n'
		b'  %right = %pair/right ; keep this comment\n'
		b'  %r = call i32 @consume(i32 9, i32 1, ptr null, %Pair %pair)\n'
		b'  ret i32 %r\n}\n'
		b'define i32 @local(%Pair %p) {\n  %copy: %Pair = freeze %Pair %p\n'
		b'  ret i32 %copy/left\n}\n'
		b'define i32 @quoted(%Pair %"a\\2Eb") { ret i32 %a.b/left }\n'
		b'define i32 @forward(i1 %flag) {\n  br label %loop\nloop:\n'
		b'  %a = phi i32 [ 0, %0 ], [ %later, %loop ]\n'
		b'  %later: i32 = add i32 %a, 1\n  br i1 %flag, label %loop, label %exit\nexit:\n  ret i32 %later\n}\n')
	entry = (b'"entry\\2Ename":\n  %xllc.1 = alloca i32\n\tstore i32 %xllc.arg.0, ptr %xllc.1\n'
		b'\t%p.right = extractvalue %Pair %p, 1\n  %q = freeze ptr %p.right')
	if (result.returncode or result.stderr or entry not in result.stdout or result.stdout.count(b"alloca ") != 1
			or result.stdout.count(b"store ") != 1 or b"%right = extractvalue %Pair %pair, 1 ; keep" not in result.stdout
			or b"extractvalue %Pair %copy, 0" not in result.stdout):
		# Direct references must not introduce slots or stores alongside the copied parameter.
		sys.exit(f"native_expand_bindings_lowering: wrong entry or local extraction: {result}")
	compile_ir(result.stdout, output)
	if subprocess.run([llvm / "lli", output], timeout=10).returncode != 42:
		# The SSA parameter and the original aggregate remain usable after entry setup.
		sys.exit("native_expand_bindings_lowering: wrong execution result")
	run_example("native_bindings", 0, "tests/native", stderr=b"")
	source = build / "bindings-negative.xlls"

	result = expand(b'define void @compact([2xptr(i8)] ~p, <2xptr(i8)> ~v, [2x[3xptr(i32)]] ~n) { ret void }')
	for spelling in (b"[2x ptr]", b"<2x ptr>", b"[2x[3x ptr]]"):
		# The header, hoisted slot and entry store must all separate x from ptr.
		if result.returncode or result.stderr or result.stdout.count(spelling) != 3:
			# Check the generated instructions even if a future LLVM accepts fused tokens.
			sys.exit(f"native_expand_bindings_lowering: wrong compact type {spelling!r}: {result}")
	compile_ir(result.stdout, output)

	for name, example in expansion_probes("expand_binding_names"):
		# Field selection must never reserve an LLVM spelling in either definition order.
		result = expand(example)
		if result.returncode or result.stderr or result.stdout.count(b"%x = extractvalue %Pair %p, 0") != 1:
			# Plain, annotated and escaped dotted names all remain independent.
			sys.exit(f"native_expand_bindings_lowering: SSA name collision for {name}: {result}")
		compile_ir(result.stdout, output)

	for alternate in (b"ret i32 0", b"br label %join"):
		# Changing only the other arm determines whether the annotated value dominates.
		result = expand(b'define i32 @arms(i1 %flag) {\n br i1 %flag, label %yes, label %no\n'
			b'yes:\n %v: i32 = add i32 1, 2\n br label %join\nno:\n ' + alternate + b'\njoin:\n ret i32 %v\n}')
		if result.returncode or result.stderr:
			# Expansion retains both uses and leaves graph validation to LLVM.
			sys.exit(f"native_expand_bindings_lowering: premature dominance check: {result}")
		verified = compile_ir(result.stdout, output, check=False)
		if alternate.startswith(b"ret"):
			# The defining arm is the sole predecessor of the join.
			verified.check_returncode()
		elif not verified.returncode or b"dominate" not in verified.stderr:
			# A bypass edge makes the same raw SSA use invalid.
			sys.exit(f"native_expand_bindings_lowering: missing dominance rejection: {verified}")


def native_expand_scalar():
	"""Execute scalar storage and inspect native instruction placement and reads."""
	run_example("scalar", 42, stderr=b"")
	run_example("native_scalar", 0, "tests/native", stderr=b"")
	driver = build / "xllc"
	output = build / "scalar-native.bc"
	# The two reads double 20 and the reference assignment adds two.
	ir = execute_fixtures("native_expand_scalar", output)["scalar"]
	before, label, body = ir.partition(b"start:")
	entry, marker, rest = body.partition(b"%marker = add")
	if (not label or not marker or b"alloca " in before or entry.count(b"alloca ") != 3
			or b"store " in entry or b"alloca " in rest or rest.count(b"store ") != 4):
		# The uninitialized slot gets only its later assignment and references have no slot.
		sys.exit(f"native_expand_scalar: wrong slot or store placement: {ir!r}")
	loads = re.findall(rb"(%[\w.]+) = load i32, ptr (%[\w.]+)", rest)
	if len(loads) != 4 or loads[0][1] != loads[1][1] or loads[0][0] == loads[1][0]:
		# Address arguments, named addresses and pointer initializers add no reads.
		sys.exit(f"native_expand_scalar: unexpected independent loads: {loads}")
	slot = loads[0][1]
	if (b"add i32 " + loads[0][0] + b",\n\t\t" + loads[1][0] not in rest
			or b"%address = getelementptr i32, ptr " + slot + b", i64 0" not in rest
			or b"call void @bump(ptr " + slot + b")" not in rest or loads[-1][0] != b"%result"):
		# Source order and the requested snapshot destination must survive materialization.
		sys.exit(f"native_expand_scalar: wrong operands: {rest!r}")

	source = build / "scalar-cases.xlls"
	source.write_bytes(
		b'define void @pointers() {\n ~a: ptr = null\n ~b: ptr(i32) = null\n ~a = null\n ~b = null\n ret void\n}\n'
		b'define i32 @main() {\n ~x: i32 = 1\n store i32 42, ptr &addr(~x)\n ret i32 ~x\n}\n'
		b'define i32 @native(ptr %p) { store i32 42, ptr %p ret i32 42 }\n'
		b'define i32 @atomic(i32 ~x) {\n %old = atomicrmw add ptr &addr(~x), i32 1 monotonic\n ret i32 %old\n}\n')
	result = subprocess.run([driver, "expand", source], capture_output=True, timeout=15)
	if (result.returncode or result.stderr or result.stdout.count(b"store ptr null, ptr ") != 4
			or b"store i32 42, ptr %p ret i32 42" not in result.stdout):
		# Null supports both pointer forms and ordinary compact LLVM remains untouched.
		sys.exit(f"native_expand_scalar: pointer or native regression: {result}")
	compile_ir(result.stdout, output)
	if subprocess.run([llvm / "lli", output], timeout=10).returncode != 42:
		# The return load must observe the preceding store through the captured address.
		sys.exit("native_expand_scalar: return read moved before store")

	source.write_bytes(b"define i32 @main() {\n ~x: i32 = 1\n store i32 42, ptr &addr(~x) ret i32 ~x\n}\n")
	result = subprocess.run([driver, "expand", source, "-o", output], capture_output=True, timeout=15)
	if (result.returncode != 1 or result.stdout or b"error[mixed_storage_instructions]" not in result.stderr
			or b"separate line" not in result.stderr or subprocess.run([llvm / "lli", output], timeout=10).returncode != 42):
		# Do not publish reordered IR or overwrite the previously verified program.
		sys.exit(f"native_expand_scalar: unsafe same-line store and read: {result}")


def check_ssa_fields(driver):
	"""Check branch-local SSA projections and the transition to pointer storage."""
	ir = subprocess.check_output([driver, "expand", "tests/native/ssa_fields.xlls"], timeout=15)
	branch = ir.split(b"define internal i32 @branch(", 1)[1].split(b"\n}", 1)[0]
	if branch.count(b"extractvalue ") != 2 or b"alloca " in branch or b"load " in branch:
		# Each incoming block must extract directly from the original aggregate.
		sys.exit(f"native_expand_fields: indirect or repeated extraction: {branch!r}")
	for label, dest in ((b"first", b"one"), (b"second", b"two")):
		# A sibling's result cannot dominate the selected incoming edge.
		block = branch.split(label + b":", 1)[1].split(b"br label", 1)[0]
		if b"%" + dest + b" = extractvalue %Token %a.b, 0, 1\n" not in block:
			# The final instruction must take the requested name and both ordinals.
			sys.exit(f"native_expand_fields: misplaced extraction: {block!r}")
	probe = ir.split(b"define internal i32 @probe(", 1)[1].split(b"\n}", 1)[0]
	if probe.count(b"extractvalue %Parser %parser, 1, 0") != 4 or probe.count(b"call i64 @once(") != 1:
		# A layout query and generic discovery add no instructions or index effects.
		sys.exit(f"native_expand_fields: unexpected pointer traversal: {probe!r}")
	program = build / "ssa-fields.bc"
	compile_ir(ir, program, timeout=15)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# Check both incoming edges, receiver dispatch and writes via extracted pointers.
		sys.exit("native_expand_fields: unexpected SSA field result")

	source = build / "ssa-fields-negative.xlls"
	# Failed extraction must leave stdout empty and the primary diagnostic on stderr.
	check_rejections("ssa_fields", driver, source, timeout=10)


def check_removed_syntax(driver):
	"""Both front ends reject retired spellings before invoking LLVM."""
	expand = runpy.run_path(bootstrap)["expand"]
	source = build / "removed-syntax.xlls"
	for name, data, (code, hint, reason) in named_rejections("removed_syntax"):
		# Isolate each use so an earlier failure cannot mask acceptance.
		source.write_bytes(data)
		result = subprocess.run([driver, "expand", source], capture_output=True, timeout=10)
		if (result.returncode != 1 or result.stdout or f"error[{code}]".encode() not in result.stderr
				or hint.encode() not in result.stderr):
			# Migration errors must explain the replacement without emitting partial IR.
			sys.exit(f"native_expand_fields: missing migration diagnostic for {name}: {result}")
		try:
			expand(data)
		except ValueError as error:
			# Check the bootstrap's replacement separately from the native wording.
			if reason not in str(error):
				# Surface unexpected parser failures at their original location.
				raise
		else:
			# LLVM cannot identify which dotted names used to come from unpack.
			sys.exit(f"native_expand_fields: bootstrap accepted {name}")


def native_expand_fields():
	"""Execute nested field accesses and verify stable diagnostic facts."""
	driver = build / "xllc"
	check_ssa_fields(driver)
	check_removed_syntax(driver)
	program = build / "fields.bc"
	# The saved reference must retain its first address across pointer reassignment.
	ir = execute_fixtures("native_expand_fields", program)["fields"]
	if ir.count(b" = alloca ") != 2 or b" = load %" in ir or b" = load [" in ir:
		# Only the two original nodes require slots and all reads are scalar.
		sys.exit(f"native_expand_fields: implicit storage or aggregate load: {ir!r}")
	if not re.search(rb"%captured = getelementptr %Node, ptr %[^,]+, i64 0\n", ir):
		# An already captured address needs an identity GEP to define a new name.
		sys.exit(f"native_expand_fields: missing identity address: {ir!r}")
	if not re.search(rb"%field = getelementptr %Leaf, ptr %[^,]+, i32 0, i32 1\n", ir):
		# The final field calculation should own the requested SSA destination.
		sys.exit(f"native_expand_fields: wrong field ordinal or address: {ir!r}")

	source = build / "fields-missing.xlls"
	names = ["z", "a", "m", "b", "c", "d", "e", "f", "g"]
	layout = ", ".join(name + ": i32" for name in names)
	text = "%Node = &struct { " + layout + " }\ndefine i32 @bad(&ref %Node ~node) {\n ret i32 ~node/nope\n}\n"
	source.write_text(text)
	result = subprocess.run([driver, "expand", source], capture_output=True, timeout=10)
	if result.returncode != 1 or result.stdout or ", ".join(names).encode() not in result.stderr:
		# Human guidance remains usable without the structured renderer.
		sys.exit(f"native_expand_fields: missing field choices: {result}")
	helper = build / "native_fields.bc"
	subprocess.run([compiler, "build", "tests/native/native_fields.xlls", *binding_args(), "-o", helper], check=True)
	report = subprocess.run([llvm / "lli", helper], capture_output=True, check=True, timeout=15)
	error, scratch = json.loads(report.stdout, object_pairs_hook=unique)["diagnostics"]
	if error["code"] != "unknown_field" or "data_truncated" in error or error["data"] != {
			"type": "%Node", "field": "nope", "available": names}:
		# More than eight alternatives must still fit in a single fact.
		sys.exit(f"native_expand_fields: invalid field facts: {error}")
	start = text.index("nope")
	if error["location"]["range"] != [start, start + 4] or error["related"]["location"]["range"] != [0, 5]:
		# The selected component and original layout name have independent spans.
		sys.exit(f"native_expand_fields: wrong use or declaration span: {error}")
	if scratch.get("data_truncated") is not True or scratch["data"] != {"available": list('za"bcdefgh'), "empty": []}:
		# Both the slice descriptors and the escaped bytes must survive scratch reuse.
		sys.exit(f"native_expand_fields: unstable string list: {scratch}")

	source = build / "fields-negative.xlls"
	check_rejections("native_expand_fields", driver, source, timeout=10)
