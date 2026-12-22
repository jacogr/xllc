# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile

from reproduction import compiler_root, native_fixpoint, native_reproduction


# Bootstrap-only syntax and raw assembler forwarding still exercise Stage 1 directly.
bootstrap = "bootstrap/xllc.py"
compiler = os.environ.get("COMPILER", "build/xllc")
llvm = Path(os.environ.get("LLVM_BIN", ""))
build = Path("build")


def plain():
	"""Run unoptimized bitcode to check the selected compiler's build interface."""
	output = build / "plain.bc"
	subprocess.run([compiler, "build", "tests/run/plain.xlls", "-o", output], check=True)
	status = subprocess.run([llvm / "lli", output]).returncode
	if status != 42:
		# A zero exit would also be incorrect for this fixture.
		sys.exit(f"plain: expected 42, got {status}")


def assembly_error():
	"""Check that the driver forwards a real assembler diagnostic unchanged."""
	source = build / "invalid.xlls"
	source.write_bytes(b"invalid IR\n")
	output = build / "invalid.bc"
	expected = subprocess.run([llvm / "llvm-as", "-o", output],
		input=source.read_bytes(), stderr=subprocess.PIPE)
	actual = subprocess.run([bootstrap, "build", source, "-o", output], stderr=subprocess.PIPE)
	if not actual.returncode or not expected.stderr or actual.stderr != expected.stderr:
		# An unrelated driver failure must not count as an assembler rejection.
		sys.exit(f"assembly_error: expected llvm-as failure, got {actual.returncode}, {actual.stderr!r}")


def scanner():
	"""Check byte offsets internally without adding a compiler inspection command."""
	driver = runpy.run_path("bootstrap/xllc.py")
	prefix = "; π }\r\n".encode()
	fields = b"{ a: i32, b: [2 x i8], }"
	typedef = b"%Pair = ; {\n &type " + fields
	gap = b'\n%Raw = type { i32 }\nmodule asm "a;{\nb}"\n'
	global_var = b'@msg = constant [2 x i8] c"}{"'
	prototype = b"declare void @put(\n i8, ptr,\n)"
	# The function passes its aggregate through while exercising quoted delimiters.
	header = b'define { i32, i8 } @"f;}"(\n { i32, i8 } %p, ; }\n) '
	# The body stays opaque even with nested braces and literal punctuation.
	body = b"""{ ; } ignored
	; Return the aggregate unchanged on either path.
	&if true {
		; Exercise a quoted delimiter inside a nested scope.
		@put('}', &z";{")
		&ret %p
	}
	; The fallthrough returns the same argument.
	&ret %p
}"""
	source = prefix + typedef + gap + global_var + b"\n" + prototype + b"\n" + header + body + b" ; tail"
	items = driver["index_module"](source)
	expected = [
		(b"&type", typedef, fields),
		(b"type", b"%Raw = type { i32 }", None),
		(b"global", global_var, None),
		(b"declare", prototype, None),
		(b"define", header + body, body),
	]
	if len(items) != len(expected):
		# Only top-level interfaces and named type definitions enter the index.
		sys.exit(f"scanner: unexpected index {items}")
	for item, (kind, text, block) in zip(items, expected):
		# Unique fixture fragments give independent absolute byte positions.
		start = source.index(text)
		end = start + len(text)
		header_end = end
		body_span = None
		if block is not None:
			# Both braces belong to the body, even for an aggregate return type.
			header_end -= len(block)
			body_span = slice(header_end, end)
		if (item["kind"], item["full"], item["header"], item["body"]) != (
			kind, slice(start, end), slice(start, header_end), body_span
		):
			# Matching text alone could conceal a misplaced boundary.
			sys.exit(f"scanner: wrong offsets for {kind}: {item}")
	# Use a raw body for byte preservation now that structured arms are lowered.
	source = source.replace(body, b"{ ret { i32, i8 } %p }")
	# Only the managed type and trailing parameter commas should change.
	expected_ir = source.replace(typedef, b"%Pair = type { i32, [2 x i8] }")
	expected_ir = expected_ir.replace(b"ptr,\n)", b"ptr\n)").replace(b"%p, ;", b"%p ;")
	if driver["expand"](source) != expected_ir:
		# Include raw gaps, CRLF and a suffix without a terminating newline.
		sys.exit("scanner: module bytes changed")


def scanner_lists():
	"""Exercise continuation and list boundaries before shorthand lowering exists."""
	spans = runpy.run_path("bootstrap/xllc.py")["spans"]
	args = [b"@g(1, &(add i32 2, 3))", b"{ i32, [2 x <4 x i8>] }", b"','", b'&z",;"']
	params = b", ; )\n ".join(args) + b", ; trailing\n"
	call = b"@f(" + params + b")"
	actual = []
	for part in spans(call, 3, len(call) - 1, b","):
		# Bound the scan to the argument list, excluding both parentheses.
		actual.append(call[part])
	if actual != args:
		# A nested comma must not introduce another argument.
		sys.exit(f"scanner_lists: unexpected arguments {actual}")

	assignment = b"%x = ; }\n\n ; blank\n " + call
	add = b"%y = add i32 %x, ; more\n\n 1"
	source = assignment + b"\n" + add + b"\nret i32 %y"
	actual = []
	for part in spans(source, 0, len(source)):
		# Keep physical trivia within a continued statement.
		actual.append(source[part])
	if actual != [assignment, add, b"ret i32 %y"]:
		# End the final statement at EOF even without a newline.
		sys.exit(f"scanner_lists: unexpected statements {actual}")


def generic():
	"""Run an explicit two-type call and check the fixed layout ABI."""
	ir = run_example("generic", 42, builder=bootstrap)
	if b"define i32 @unused(i64 %xllc.size.Element, i64 %xllc.align.Element)" not in ir:
		# An unused type variable must still contribute both scalars.
		sys.exit("generic: missing unused layout pair")
	if b"ptr %word, i64 %xllc.size.T, i64 %xllc.align.T, i64 %xllc.size.U, i64 %xllc.align.U)" not in ir:
		# Caller and callee could agree on the same incorrect parameter order.
		sys.exit("generic: wrong layout order")


def generic_allocation():
	"""Run the isolated typed pilot with production records and allocation helpers."""
	run_example("allocation", 0, "tests/fixtures/pilot", stderr=b"")


def native_allocation():
	"""Compare the pilot layout operands and reject mismatched output annotations."""
	driver = build / "xllc"
	path = Path("tests/fixtures/pilot/allocation.xlls")
	stage1 = runpy.run_path(bootstrap)
	baseline = stage1["expand"](stage1["read_module"](path))
	native = subprocess.check_output([driver, "expand", path], timeout=15)

	def layouts(ir, name):
		"""Collect only computed layout pairs, excluding injected raw overflow probes."""
		calls = [line for line in ir.splitlines() if b"call i1 @" + name + b"(" in line]
		return [line[line.index(b"i64 ptrtoint"):] for line in calls if b"i64 ptrtoint" in line]

	for name, record, count in ((b"arena.create", b"%Type", 1), (b"array.reserve_typed", b"%Binding", 4)):
		# Compare both operands independently of temporary names and instruction selection.
		pairs = layouts(native, name)
		if pairs != layouts(baseline, name) or sum(b"getelementptr (" + record + b"," in pair for pair in pairs) != count:
			# The two translators must agree on every inferred layout including rejected ones.
			sys.exit(f"native_allocation: incorrect layout pairs for {name!r}: {pairs!r}")

	source = build / "allocation-mismatch.xlls"
	source.write_text('&include "../tests/fixtures/pilot/typed.xlls"\n'
		'; Explicit type arguments cannot reinterpret the writable pointer slot.\n'
		'define i1 @bad(&ref %Arena ~arena, &ref ptr(i32) ~out) {\n'
		' &ret @arena.create<i8>(&addr(~arena), &addr(~out))\n}\n')
	output = build / "allocation-mismatch.ll"
	output.write_bytes(b"previous output\n")
	result = subprocess.run([driver, "expand", source, "-o", output], capture_output=True, timeout=15)
	if result.returncode != 1 or result.stdout or output.read_bytes() != b"previous output\n":
		# A rejected call may not replace an earlier successful expansion.
		sys.exit(f"native_allocation: failed output preservation: {result}")
	result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
	error, = report(result, 1)["diagnostics"]
	if (error["code"] != "invalid_reference_argument" or not error.get("help")
			or selected(source.read_bytes(), error["location"]) != "&addr(~out)"):
		# Point to the actual output operand before erasing the incompatible pointees.
		sys.exit(f"native_allocation: incorrect slot diagnostic: {error}")


def erased_errors():
	"""Fail before LLVM sees a bare SSA value or a mismatched erased assignment."""
	expand = runpy.run_path("bootstrap/xllc.py")["expand"]
	header = b"&generic T, U\ndefine void @probe(&ref T ~a, &ref U ~b) {\n"
	for statement, reason in (
		(b"%bad = ~a", "cannot load"),
		(b"%bad: T = add i32 1, 2", "cannot bind"),
		(b"~a = ~b", "incompatible erased copy"),
		(b"~tmp: T = zeroinitializer", "expected an erased storage source"),
		(b"%bad = &addr(~a/field)", "cannot select a field"),
	):
		# Each unsupported operation must fail in the translator.
		try:
			expand(header + statement + b"\nret void\n}")
		except ValueError as error:
			# Check the reason independently of assembly diagnostics.
			if reason in str(error):
				# This operation reached the intended guard.
				continue
			raise
		sys.exit(f"erased_errors: accepted {statement!r}")
	if expand(header + b"ret void\n}").count(b"@llvm.memmove"):
		# Merely receiving references does not require the intrinsic.
		sys.exit("erased_errors: unused intrinsic")
	for name in (b"llvm.memmove.p0.p0.i64", b'"llvm.memmove.p0.p0.i64"', rb'"\6Clvm\2ememmove.p0.p0.i64"'):
		# A later native declaration owns the original spelling, including byte escapes.
		declaration = b"declare void @" + name + b"(ptr, ptr, i64, i1 immarg)\n"
		ir = expand(header + b"~a = ~a\nret void\n}\n" + declaration)
		if ir.count(b"declare void @") != 1 or declaration not in ir:
			# Counting only the original bytes would miss an added unquoted declaration.
			sys.exit(f"erased_errors: changed or duplicated {name!r}")


def check_append(ir):
	"""Prove snapshot order even when the host allocator grows in place."""
	body = ir.split(b"define internal i1 @array.append(", 1)[1].split(b"}", 1)[0]
	before, after = body.split(b"call i1 @array.grow(")
	copies = rb"call void @llvm\.memmove\.p0\.p0\.i64\(ptr (\S+), ptr (\S+), i64 %xllc\.size\.(?:T|0), i1 false\)"
	first = re.findall(copies, before)
	last = re.findall(copies, after)
	if len(first) != 1 or len(last) != 1 or first[0][1] != b"%xllc.arg.1" or last[0][1] != first[0][0]:
		# The post-growth copy must read the pre-growth snapshot, never the source.
		sys.exit("generic_reserve: missing independent append snapshot")
	fresh = re.search(rb"(%\S+) = load ptr,", after)
	if fresh is None:
		# Growth can invalidate every earlier pointer into the buffer.
		sys.exit("generic_reserve: missing data reload")
	load = fresh.start()
	slot = after.find(last[0][0] + b" = getelementptr i8, ptr " + fresh[1] + b",")
	copy = after.find(b"call void @llvm.memmove")
	if not 0 <= load < slot < copy < after.find(b"store i64 ") or b"store i64 " in before:
		# Reacquire the data address before copying and publish the length last.
		sys.exit("generic_reserve: append publication order")


def append_shape(ir, name, *, native):
	"""Compare generated names and equivalent failure edges in one pilot helper."""
	body = re.search(rb"^define [^\n]*@" + re.escape(name) + rb"\(.*?^\}", ir, re.M | re.S)
	if not body:
		# Require a definition even if both compilers dropped the same helper.
		sys.exit(f"native_append_parity: missing {name!r}")
	names = {}

	def rename(match):
		"""Retain each generated name's identity across definitions and uses."""
		return b"xllc." + str(names.setdefault(match[0], len(names))).encode()

	# Layout names use the binder in Python and its ordinal in native output.
	text = body[0].replace(b"%xllc.size.T", b"%xllc.size.0").replace(b"%xllc.align.T", b"%xllc.align.0")
	if name == b"array.reserve_typed":
		# Only this helper has two cleanup-free guards. Python emits both returns.
		exits = list(re.finditer(rb"^(xllc\.(?:if\.)?\d+):\n\tret i1 false\n", text, re.M))
		if len(exits) != (1 if native else 2):
			# Check the actual return blocks before comparing their predecessors.
			sys.exit("native_append_parity: unexpected reserve failure blocks")
		for block in exits:
			# Each guard must still send its negative edge to a false return.
			if text.count(b", label %" + block[1] + b"\n") != (2 if native else 1):
				# An unused return cannot stand in for a missing failure edge.
				sys.exit("native_append_parity: incorrect reserve failure target")
		if not native:
			# Redirect only the second negative edge and remove its identical return.
			first, second = exits
			text = text[:second.start()] + text[second.end():]
			text = text.replace(b", label %" + second[1] + b"\n", b", label %" + first[1] + b"\n")
	return re.sub(rb"xllc\.(?:if\.)?\d+\b", rename, text)


def native_append_parity():
	"""Run the same direct, receiver and inferred append checks through both front ends."""
	pilot = Path("tests/fixtures/pilot")
	python = runpy.run_path(bootstrap)

	def compare(*args):
		"""Python lacks inspect. Compare its compiler A and native rebuild B on the same path."""
		a = subprocess.check_output([build / "stage-1/xllc", *args], timeout=15)
		b = subprocess.check_output([build / "stage-2/xllc", *args], timeout=15)
		if a != b:
			# Identify the failing command without dumping the included modules.
			sys.exit(f"native_append_parity: A/B mismatch for {args}")
		return b

	baseline = {}
	for stem, snapshot, grow, push in (
		("append", "~snapshot: T", "@array.grow(&addr(~items), 1)", "@array.append(&addr(~items), &addr(~source))"),
		("receiver", "~snapshot: T", "~items.grow(1)", "~items.append(&addr(~source))"),
		("collections", "~snapshot", "~items.grow(1)", "~items.append(&addr(~source))"),
	):
		# Compare the interface across variants after accounting for the root path.
		path = pilot / (stem + ".xlls")
		root = str(path.resolve())
		text = compare("inspect", path).replace(os.fsencode(root), b"<pilot>")
		if text != baseline.setdefault("inspection", text):
			# The body spelling should have no effect on the published interface.
			sys.exit(f"native_append_parity: changed interface for {stem}")
		doc = json.loads(compare("inspect", path, "--json"), object_pairs_hook=unique)
		source = path.read_bytes()
		bodies = {d["name"]: selected(source, d, "body_range") for d in doc["declarations"]
			if doc["sources"][d["source"]] == root and "body_range" in d}
		append = bodies["@array.append"]
		if snapshot + " = ~source" not in append or grow not in append or push not in bodies["@pilot.push"]:
			# Accidentally comparing the same spelling three times would hide a regression.
			sys.exit(f"native_append_parity: wrong inspected body for {stem}")

		# Execute the exact IR being compared, including the shared failure and retry checks.
		bootstrap_ir = python["expand"](python["read_module"](path))
		for label, ir in (("bootstrap", bootstrap_ir), ("native", compare("expand", path))):
			# Receiver selection and local inference must add no instructions.
			if ir != baseline.setdefault(label, ir):
				sys.exit(f"native_append_parity: {label} IR changed for {stem}")
			check_append(ir)
			check_reserve(ir)
			output = build / f"append-{stem}-{label}.bc"
			subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
			result = subprocess.run([llvm / "lli", output], capture_output=True, timeout=15)
			if result.returncode or result.stdout or result.stderr:
				# Exit three identifies append failure, other errors include reserve checks.
				sys.exit(f"native_append_parity: {label} {stem}: {result}")

	for name in (b"array.append", b"pilot.push", b"array.grow", b"array.reserve_typed"):
		# Preserve control flow, call arguments, layout forwarding and copy order.
		expected = append_shape(baseline["bootstrap"], name, native=False)
		if expected != append_shape(baseline["native"], name, native=True):
			# Only equivalent false returns can differ between these implementations.
			sys.exit(f"native_append_parity: bootstrap/native mismatch in {name!r}")


def generic_locals():
	"""Check bounded result completion and require evidence at the declaration."""
	ir = run_example("generic_locals", 42, builder=bootstrap)
	for call in (b"call %Pair @pair(", b"call i64 @width("):
		# Both nested and enclosing calls must agree on both layouts for each sibling case.
		lines = [line for line in ir.splitlines() if call in line]
		if len(lines) != 2 or not all(re.search(rb"getelementptr \(i32,.*getelementptr \(i16,", line) for line in lines):
			# Checking only the returned first stride could miss a wrong second binding.
			sys.exit(f"generic_locals: inconsistent pair layouts for {call!r}")
	expand = runpy.run_path("bootstrap/xllc.py")["expand"]
	header = b"""
&generic T
declare ptr(T) @make()
&generic T
declare ptr(T) @identity(ptr(T))

; Native arithmetic supplies no annotation for subsequent inference.
define void @probe(ptr %opaque) {
	%raw = add i32 1, 2
"""
	for statement, reason in (
		(b"~x = @make()\n~y: ptr(i32) = ~x", "missing layout"),
		(b"~x = @identity(@make())", "missing layout"),
		(b"~x = 42", "missing initializer type"),
		(b"~x = null", "missing initializer type"),
		(b"~x = zeroinitializer", "missing initializer type"),
		(b"~x = add i32 1, 2", "missing initializer type"),
		(b"~x = %raw", "missing initializer type"),
		(b"&ref ~x = %opaque", "missing reference type"),
		(b"~x = ~x", "unknown storage"),
		(b"~x/field = true", "unknown storage"),
		(b"~x[0] = true", "unknown storage"),
	):
		# Later statements, raw operations and unknown path roots give no type.
		try:
			expand(header + statement + b"\nret void\n}")
		except ValueError as error:
			# Check the failure at discovery without relying on the assembler.
			if reason in str(error):
				# This case reached the expected guard.
				continue
			raise
		sys.exit(f"generic_locals: accepted {statement!r}")


def generic_receivers():
	"""Check conventional dispatch without implicit spills or pointer conversions."""
	ir = run_example("generic_receivers", 42)
	if b"%native.result = call i32 @data.cell.read(%Data.Cell %cell.value)" not in ir:
		# Native calls retain both their dotted symbols and explicit types.
		sys.exit("generic_receivers: changed native call")
	expand = runpy.run_path("bootstrap/xllc.py")["expand"]
	header = b"""
%Cell = &type { value: i32 }
declare void @cell.write(&ref %Cell)
declare void @cell.consume(%Cell)
declare void @cell.pointer(ptr(%Cell))

; An addressable receiver and a typed pointer permit different operations.
define void @probe(%Cell %value, ptr(%Cell) %p, ptr %opaque, &ref %Cell ~slot) {
"""
	for call, reason in (
		(b"%value.write()", "requires storage"),
		(b"%p.consume()", "incompatible receiver"),
		(b"~slot.pointer()", "incompatible receiver"),
		(b"%opaque.write()", "unknown receiver owner"),
		(b"~slot.other()", "missing receiver signature"),
		(b"~slot.write().other()", "chained receiver"),
	):
		# No overload search or pointer coercion may repair these calls.
		try:
			expand(header + call + b"\nret void\n}")
		except ValueError as error:
			# Check the failure at receiver selection rather than assembly.
			if reason in str(error):
				# This case reached the expected guard.
				continue
			raise
		sys.exit(f"generic_receivers: accepted {call!r}")


def generic_storage():
	"""Verify entry-only allocation and runtime byte addressing in the loop."""
	check_storage(run_example("generic_storage", 42))


def check_storage(ir):
	"""Require the same erased storage invariants in both translators."""
	if ir.count(b"declare void @llvm.memmove.p0.p0.i64(") != 1:
		# All erased operations share one intrinsic declaration.
		sys.exit("generic_storage: missing or duplicate memmove")
	swap = ir.split(b"define i1 @swap(", 1)[1].split(b"}", 1)[0]
	entry, loop = swap.split(b"br label", 1)
	if entry.count(b"alloca i8, i64") != 1 or b" = alloca " in loop or b"ptrtoint" in loop:
		# Both storage and alignment arithmetic belong in entry.
		sys.exit("generic_storage: repeated allocation or alignment")
	if b"@llvm.memmove" in entry or loop.count(b"@llvm.memmove") != 4:
		# The initializer runs inside the loop and self-assignment is a legal copy.
		sys.exit("generic_storage: incorrect copy placement")
	for fragment in (b"@llvm.memmove.p0.p0.i64(ptr %xllc.arg.0, ptr %xllc.arg.0,",
			b"getelementptr i8, ptr %slot, i64 0", b"sext i32 %back to i64", b"trunc i128 1 to i64", b"sext i8 -1 to i64",
			b"%slot = getelementptr i8,", b"getelementptr ptr, ptr %table, i32 0"):
		# The signed byte path must coexist with ordinary typed pointer indexing.
		if fragment not in ir:
			# Identify the lost representation or width conversion.
			sys.exit(f"generic_storage: missing {fragment!r}")


def generic_aliases():
	"""Check transparent signatures, native SSA names and definition cycles."""
	ir = run_example("generic_aliases", 42)
	check_aliases(ir)
	alias_errors()


def check_aliases(ir):
	"""Keep aliases out of LLVM types and preserve identically named values."""
	if b"&alias" in ir or re.search(rb"%(Nodes|Record|Word|Pointers|Link|List|Identity) = type", ir):
		# Alias declarations must never create named LLVM layouts.
		sys.exit("generic_aliases: emitted an alias")
	if b"%Nodes = add i32 %Word, 1" not in ir or b"ret i32 %Nodes" not in ir:
		# A matching alias spelling in a native instruction still names a value.
		sys.exit("generic_aliases: rewrote native SSA names")


def alias_errors():
	"""Check that the bootstrap rejects unused invalid definitions."""
	expand = runpy.run_path("bootstrap/xllc.py")["expand"]
	for source, reason in (
		(b"%A = &alias ptr(%A)", "alias cycle"),
		(b"%A = &alias %B\n%B = &alias %A", "alias cycle"),
		(b"&generic T\n%A = &alias ptr(%A(T))", "alias cycle"),
		(b"&generic T\n%A = &alias ptr(T)\n%B = &alias %A", "missing type arguments"),
	):
		# Resolve every template, including those with no use in a body.
		try:
			expand(source)
		except ValueError as error:
			# Check the definition error before any assembler invocation.
			if reason in str(error):
				# This case reached the intended diagnostic.
				continue
			raise
		sys.exit(f"generic_aliases: accepted {source!r}")


def generic_reserve():
	"""Compare concrete and shared reserve paths on real compiler records."""
	ir = run_example("collections", 0, "tests/fixtures/pilot", stderr=b"")
	check_reserve(run_example("reserve", 0, "tests/fixtures/pilot", stderr=b""))
	check_append(ir)
	check_reserve(ir)


def check_reserve(ir):
	"""Require one shared implementation with an inferred stride at each call."""
	if ir.count(b"define internal i1 @array.grow(") != 1 or ir.count(b"%Array = type { ptr, i64, i64 }") != 1:
		# Both element types must share one reserve body and one header.
		sys.exit("generic_reserve: unexpected specialization")
	calls = [line for line in ir.splitlines() if b"call i1 @array.grow(" in line]
	for record in (b"%Binding", b"%Definition"):
		# Initial allocation and forced growth both require the actual record stride.
		stride = b"getelementptr (" + record + b", ptr null, i32 1)"
		if sum(stride in line for line in calls) != 2:
			# Reading back a small field alone could miss a wrong stride.
			sys.exit(f"generic_reserve: wrong stride for {record!r}")


def generic_collections():
	"""Check shared header layouts and a bare reference call without layout pairs."""
	ir = run_example("generic_collections", 42)
	for header in (b"%Array = type { ptr, i64 }", b"%Map = type { %Array, %Array, %Array }"):
		# A specialized or repeated definition would break the shared ABI.
		if ir.count(header) != 1:
			# Identify the missing or duplicated layout.
			sys.exit(f"generic_collections: expected one {header!r}")
	if not re.search(rb"call void @clear\(ptr %[^,\s)]+\)", ir):
		# An erased operation receives only the direct address.
		sys.exit("generic_collections: unexpected erased ABI")
	expand = runpy.run_path("bootstrap/xllc.py")["expand"]
	# A bare receiver cannot supply an element type through a dependent field.
	header = b"&generic T\n%Box = &type { value: "
	erased = header + b"""ptr(T) }

; An erased data pointer has no element stride for indexing.
define void @probe(&ref %Box ~box) {
	~box/value[] = 0
	&ret
}
"""
	for source, reason in (
		(erased, "missing element annotation"),
		(header + b"T }", "variable-size inline"),
		(header + b"[16 x T] }", "variable-size inline"),
		(header + b"ptr(U) }", "undeclared field variable"),
		(header + b"%Box(T, T) }", "type argument count"),
	):
		# Check both declaration errors and lost evidence at an erased use.
		try:
			expand(source)
		except ValueError as error:
			# An unrelated translation failure cannot satisfy the diagnostic check.
			if reason in str(error):
				# This case failed for the expected reason.
				continue
			raise
		sys.exit(f"generic_collections: accepted {source!r}")


def generic_inference():
	"""Check call-local layout bindings, typed results and single evaluation."""
	run_example("generic_inference", 42)


def generic_wrappers():
	"""Check that callee variables cannot capture same-named caller layouts."""
	run_example("generic_wrappers", 4, builder=bootstrap)


def generic_errors():
	"""Reject ambiguous declarations and incomplete or surplus explicit type lists."""
	path = build / "generic-error.xlls"
	for variables, call, reason in (
		("T, T", "<i8, i16>", b"duplicate generic variable"),
		("T, U", "<i8>", b"type argument count"),
		("T", "", b"missing layout"),
		("T, U", "<i8, i16, i32>", b"type argument count"),
	):
		# An opaque pointer alone cannot supply its missing pointee layout.
		path.write_text(f"""
&generic {variables}
declare i32 @query(ptr(T))

; The unannotated pointer must not bind T when no explicit types are supplied.
define i32 @probe(ptr %opaque) {{
	&ret @query{call}(%opaque)
}}
""")
		result = subprocess.run([bootstrap, "build", path, "-o", build / "generic-error.bc"], stderr=subprocess.PIPE)
		if not result.returncode or reason not in result.stderr:
			# An assembler error would leave the ABI mismatch undiagnosed.
			sys.exit(f"generic_errors: unexpected result for {variables} and {call}: {result.stderr!r}")


def managed_types():
	"""Check shared syntax without conflating pointer and fixed array values."""
	types = runpy.run_path("bootstrap/xllc.py")["Types"]()
	fixed = types.get(b"[0x ptr(ptr(%Node))]")
	if fixed.count != 0 or fixed.llvm != b"[0x ptr]":
		# A zero-length array still has an LLVM value type.
		sys.exit("managed_types: lost array extent")
	pointer = fixed.element
	if pointer is not types.get(b"ptr(ptr(%Node))") or pointer.element.element is not types.get(b"%Node"):
		# The same nested syntax must be shared across different declaration contexts.
		sys.exit("managed_types: nested pointer layers were rebuilt or lost")
	if types.pointer(pointer.element) is not pointer or types.get(b"ptr").element is not None:
		# Taking an address restores one layer while opaque pointers have no pointee.
		sys.exit("managed_types: inconsistent pointer construction")
	try:
		# Count-free arrays were retired even at reference boundaries.
		types.get(b"[ptr(ptr(%Node))]")
	except ValueError as error:
		# The diagnostic must identify both supported replacements.
		if "[N x T] or ptr(T)" not in str(error):
			raise
	else:
		# Never cache a partial layout.
		sys.exit("managed_types: accepted a count-free array")
	wrapper = types.get(b"<{ i8, <2 x ptr(%Node)> }>")
	if wrapper.llvm != b"<{ i8, <2 x ptr> }>" or wrapper.element is not None:
		# Packed aggregates and vectors retain LLVM syntax without array indexing.
		sys.exit("managed_types: incorrect native wrapper lowering")


def bootstrap_imports():
	"""Build a cyclic selective graph using only the Python bootstrap and LLVM."""
	driver = runpy.run_path(bootstrap)
	# Type-only sources need modifier handling even without a symbolic literal.
	types = b"private %Word = &alias i32\ninternal %Pair = &type { value: %Word }\n"
	if driver["expand"](types).strip() != b"%Pair = type { i32 }":
		# The layout pass must see the alias and record after stripping modifiers.
		sys.exit("bootstrap_imports: type-only visibility")
	with tempfile.TemporaryDirectory(dir=build) as directory:
		base = Path(directory).resolve()
		sub = base / "sub"
		sub.mkdir()
		root = base / "root.xlls"
		api = sub / "api.xlls"
		leaf = base / "shared.xlls"
		root.write_bytes(
			b'; &import "missing" {}\n'
			b'&import "sub/api.xlls" {\r\n  %Box, ; type\r\n  &Code::Answer, @box.read,\r\n}\r\n'
			b'&import "./sub/api.xlls" { &Code::Answer }\n'
			b'&include "shared.xlls"\n'
			b'define i32 @main() {\n  ~box: %Box = zeroinitializer\n  ~box/value = &Code::Answer\n'
			b'  &ret @box.read(&addr(~box))\n}\n')
		api.write_bytes(
			b'&import "../root.xlls" {}\n&import "../shared.xlls" {}\n'
			b'internal &enum Code { Base = 41, Answer }\n'
			b'private %Box = &type { value: %Word, extra: [&Count x i8] }\n'
			b'define internal i32 @box.read(&ref %Box ~box) {\n  &ret ~box/value\n}\n')
		leaf.write_bytes(
			b'internal %Word = &alias i32\nprivate &const Count = 2\n'
			b'@"private %Box" = private constant i32 1 ; no final LF')
		deps = {}
		ir = driver["expand"](driver["read_module"](root, deps))
		if list(deps) != list(map(str, (root, api, leaf))):
			# The empty import reaches the shared leaf before its ordinary include.
			sys.exit(f"bootstrap_imports: wrong dependencies {deps}")
		for part in (b'; &import "missing" {}', b'@"private %Box" = private constant i32 1',
				b'%Box = type { i32, [2 x i8] }', b'define internal i32 @box.read', b'define i32 @main'):
			# Check exact linkage and single emission independently of assembly.
			if ir.count(part) != 1:
				# Show the actual translation for a misplaced modifier or duplicate.
				sys.exit(f"bootstrap_imports: missing or repeated {part!r}: {ir!r}")
		output = base / "module.bc"
		subprocess.run([bootstrap, "build", root, "-o", output], check=True, timeout=15)
		if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
			# Include-once composition must retain the enum and resolved field layout.
			sys.exit("bootstrap_imports: wrong value through the cyclic graph")
		for clause in (b'"shared.xlls" as ns', b'<stdlib.h> as ns', b'"shared.xlls" { * }',
				b'"shared.xlls" { @open as @other }', b'"shared.xlls" { &Code:: }'):
			# Never turn an unsupported directive into an unrestricted include.
			root.write_bytes(b"&import " + clause)
			try:
				driver["read_module"](root)
			except ValueError:
				# Reject before an assembler can consume a partial translation.
				continue
			sys.exit(f"bootstrap_imports: accepted {clause!r}")


def bootstrap_headers():
	"""Select physical symbols from an isolated checkout on both supported hosts."""
	with tempfile.TemporaryDirectory(dir=build, prefix="headers-") as directory:
		base = Path(directory).resolve()
		repo = base / "checkout"
		shutil.copytree("tests/fixtures/bootstrap/headers", repo)
		script = repo / bootstrap
		script.parent.mkdir()
		shutil.copyfile(bootstrap, script)
		driver = runpy.run_path(str(script))
		root = repo / "main.xlls"
		api = repo / "bindings/sys/test-api_2.xlls"
		expected = list(map(str, (root, repo / "sibling.xlls", api)))
		output = base / "module.bc"
		for host, other in (("darwin", "linux"), ("linux", "darwin")):
			# Select the source OS independently of the filesystem's real platform.
			deps = {}
			source = driver["read_module"](root, deps, host=host)
			if list(deps) != expected or b"; Leave @read here" not in source or b"&export" in source:
				# Repeated imports share the physical file but keep separate local selections.
				sys.exit(f"bootstrap_headers: {host} traversal or comment mismatch: {deps}, {source!r}")
			ir = driver["expand"](source)
			subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
			actual = subprocess.check_output([llvm / "llvm-dis", output, "-o", "-"], timeout=15)
			physical = b"@" + host.encode() + b".read"
			if actual.count(b"call i32 " + physical + b"()") != 2 or b"@" + other.encode() + b".read" in actual:
				# Both the native and shorthand forward calls use the active mapping.
				sys.exit(f"bootstrap_headers: wrong host calls for {host}: {actual!r}")
			for fragment in (b"declare i32 " + physical + b"()",
					b"@addresses = constant [2 x ptr] [ptr " + physical + b", ptr @ordinary]",
					b"select i1 true, ptr " + physical + b", ptr @ordinary",
					b"@sibling.local = constant ptr @read", b"@sibling.imported = constant ptr @physical.other",
					b"@unselected = constant ptr @other", b"@longer = constant ptr @read.more",
					b'@"@read" = constant [5 x i8] c"@read"', b'c"@read\\00"', b"add i32 %result, 42"):
				# Inspect assembled addresses, isolated mappings and opaque tokens independently.
				if actual.count(fragment) != 1:
					# Distinguish an incorrect rewrite from an omitted or duplicated declaration.
					sys.exit(f"bootstrap_headers: {host} expected {fragment!r}: {actual!r}")

		def reject(source, message):
			"""Require the intended failure before translation or assembler invocation."""
			root.write_text(source)
			try:
				driver["read_module"](root)
			except ValueError as error:
				# A missing file error would still mean the key reached the filesystem.
				if message not in str(error):
					# Keep unrelated validation errors visible.
					raise
			else:
				# A successful composition would hide an invalid key or ambiguous alias.
				sys.exit(f"bootstrap_headers: expected {message} for {source!r}")

		other = repo / "bindings/other.xlls"
		other.write_text("&export @one as @read\n&export @two as @read\n")
		reject("&import <other.h> { @read }", "conflicting export")
		other.write_text("&export @different as @read\n")
		reject("&import <sys/test-api_2.h> { @read }\n&import <other.h> { @read }", "conflicting imports")
		for key in ("../escape.h", "/sys/test.h", "sys//test.h", "sys/./test.h", "sys/../test.h",
				"sys/test.xlls", "a.b.h", ".h", "test h.h", "café.h", "sys\\test.h"):
			# Reject malformed keys before any provider path is opened.
			reject(f"&import <{key}> {{ @read }}\n", "invalid header key")


def bootstrap_record_order():
	"""Assemble an early field address across a cycle without disturbing native IR."""
	driver = runpy.run_path(bootstrap)
	root = Path("tests/fixtures/bootstrap/record_order/root.xlls")
	ir = driver["expand"](driver["read_module"](root))
	parts = (b'source_filename = "record_order.xlls"', b"%Peer = type", b"%Word = type i32",
		b"%Node = type", b"define internal i32 @read", b"define i32 @main")
	cursor = 0
	for part in parts:
		# Each declaration must appear once despite the back edge to the root.
		if ir.count(part) != 1 or part not in ir[cursor:]:
			# Check the order independently of LLVM's forward-reference rules.
			sys.exit(f"bootstrap_record_order: misplaced or repeated {part!r}: {ir!r}")
		cursor = ir.index(part, cursor) + len(part)
	output = build / "bootstrap-record-order.bc"
	subprocess.run([bootstrap, "build", root, "-o", output], check=True, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# The reader and writer must agree on the second field's address.
		sys.exit("bootstrap_record_order: incorrect value through the cyclic include")

	preamble = b'source_filename = "raw"\ntarget datalayout = "e-p:64:64"\n'
	native = preamble + b'@g = global ptr null\n%"late.type" = type opaque\n'
	if driver["expand"](native) != native:
		# A native-only module must keep its late opaque declaration verbatim.
		sys.exit("bootstrap_record_order: reordered native types")
	mixed = driver["expand"](native + b"%Box = &type { value: i32 }\n")
	if not mixed.startswith(preamble + b'%"late.type" = type opaque\n%Box = type { i32 }\n@g ='):
		# A global can be the first layout user even without a function body.
		sys.exit(f"bootstrap_record_order: lost preamble or global order: {mixed!r}")


def headers():
	"""Check pass-one forward lookup and assemble the same module through the CLI."""
	path = Path("tests/pass/headers.xlls")
	source = path.read_bytes()
	driver = runpy.run_path("bootstrap/xllc.py")
	items, fields, calls = driver["collect"](source, driver["Types"]())
	if items[0]["name"] != b"@first" or calls[b"@later"]["result"].source != b"ptr(%Node)":
		# The first body needs the later result annotation before emission begins.
		sys.exit("headers: missing forward signature")
	node = fields[b"%Node"]
	if (node[b"next"]["index"], node[b"links"]["index"], node[b"tag"]["index"]) != (0, 1, 2):
		# Named lookup and LLVM extraction must agree on field order.
		sys.exit("headers: wrong field ordinals")
	if node[b"links"]["type"].element.source != b"ptr(ptr(%Node))":
		# Indexing must recover the full annotation after array erasure.
		sys.exit("headers: lost array element annotation")
	if not calls[b"@accept"]["eligible"] or calls[b"@external"]["abi"] != [b"ptr", b"%Node"]:
		# Ordinary direct signatures include unnamed external arguments.
		sys.exit("headers: missing fixed call interface")
	args = calls[b"@accept"]["args"]
	modes = []
	for arg in args:
		# Equal pointer ABIs must not collapse distinct entry bindings.
		modes.append(arg["mode"])
	if modes != [b"ssa", b"copy", b"&ref", b"&ref", b"ssa"]:
		# Later prologue generation depends on these source modes.
		sys.exit(f"headers: wrong modes {modes}")
	if args[2]["type"].element.source != b"ptr(%Node)" or args[2]["type"].llvm != b"[2 x ptr]":
		# The array reference preserves its full layout.
		sys.exit("headers: wrong reference array")
	if calls[b"@accept"]["abi"] != [b"%Node", b"i32", b"ptr", b"ptr", b"[2 x [3 x ptr]]"]:
		# Calls need erased types even when the source includes nested annotations.
		sys.exit("headers: wrong argument ABI")
	fixed = calls[b"@borrow"]["args"][0]["type"]
	if fixed.llvm != b"[2x i8]" or fixed.element.source != b"i8":
		# A compact count still requires indexing through the fixed array.
		sys.exit("headers: compact fixed array mistaken for a view")
	raw = b"declare fastcc i32 @native(i32 signext)\ndeclare void @var(ptr, ...)\n"
	_, _, native = driver["collect"](raw, driver["Types"]())
	if native[b"@native"]["eligible"] or native[b"@var"]["eligible"] or driver["expand"](raw) != raw:
		# Unsupported call conventions belong to LLVM and must survive unchanged.
		sys.exit("headers: native interface changed or marked eligible")
	ir = driver["expand"](source)
	for fragment in (b"%Node = type { ptr, [2 x ptr], i8 }", b"declare ptr @external(ptr, %Node)",
			b"declare void @fixed([2x i8])", b"declare void @borrow(ptr %xllc.arg.0)",
			b"define ptr @first(ptr %links)", b"[2 x [3 x ptr]] %table ; preserve this comment"):
		# Assembly alone would not reveal a reordered field or discarded comment.
		if fragment not in ir:
			# Report the specific missing ABI fragment.
			sys.exit(f"headers: missing {fragment!r}")
	subprocess.run([compiler, "build", path, "-o", build / "headers.bc"], check=True)


def variables():
	"""Check entry layout and execute the snapshot and evaluation-order regression."""
	path = Path("tests/run/variables.xlls")
	output = build / "variables.bc"
	subprocess.run([compiler, "build", path, "-o", output], check=True)
	status = subprocess.run([llvm / "lli", output]).returncode
	if status != 42:
		# A live alias, hoisted initializer or reordered call changes the result.
		sys.exit(f"variables: expected 42, got {status}")

	driver = runpy.run_path("bootstrap/xllc.py")
	source = path.read_bytes()
	ir = driver["expand"](source)
	if ir != driver["expand"](source):
		# Function-local names must be stable across consecutive builds.
		sys.exit("variables: unstable generated names")
	body = ir.split(b"@compute(", 1)[1].split(b"}", 1)[0]
	if body.count(b"alloca i32") != 3 or body.count(b"call i32 @next()") != 2:
		# Each mutable binding owns one slot and each nested call executes once.
		sys.exit("variables: unexpected allocation or nested call count")
	position = 0
	for fragment in (b"start:", b"alloca", b"alloca", b"alloca", b"store i32 %xllc.arg.",
			b"%before = load", b"add i32", b"store", b"load", b"store", b"call i32 @next()"):
		# Only allocations and parameter setup belong ahead of the snapshot.
		position = body.find(fragment, position)
		if position < 0:
			# Identify the first missing or misplaced instruction.
			sys.exit(f"variables: out of order or missing {fragment!r}")
		position += len(fragment)


def storage():
	"""Execute the pointer table under both interpretations and check index widths."""
	path = Path("tests/run/storage.xlls")
	output = build / "storage.bc"
	subprocess.run([compiler, "build", path, "-o", output], check=True)
	status = subprocess.run([llvm / "lli", output]).returncode
	if status != 42:
		# The result depends on local rebinding, caller-visible writes and both aliases.
		sys.exit(f"storage: expected 42, got {status}")

	driver = runpy.run_path("bootstrap/xllc.py")
	ir = driver["expand"](path.read_bytes())
	for fragment in (b"%boxptr = getelementptr %Box,", b"getelementptr ptr, ptr %base, i32 1",
			b"%xllc.1 = extractvalue %Box %box, 0", b"getelementptr i32, ptr %xllc.1, i32 %i"):
		# Equal small indices produce the same result even with the wrong LLVM width.
		if fragment not in ir:
			# Identify the lost named address or index annotation.
			sys.exit(f"storage: missing {fragment!r}")


def control():
	"""Run nested control flow and check the placement of loads and terminators."""
	path = Path("tests/run/control.xlls")
	output = build / "control.bc"
	subprocess.run([compiler, "build", path, "-o", output], check=True)
	status = subprocess.run([llvm / "lli", output], timeout=10).returncode
	if status != 42:
		# A stale boolean, misplaced initializer or wrong loop edge changes the score.
		sys.exit(f"control: expected 42, got {status}")

	driver = runpy.run_path("bootstrap/xllc.py")
	ir = driver["expand"](path.read_bytes())
	finish = ir.split(b"@finish(", 1)[1].split(b"}", 1)[0]
	if not finish.rstrip().endswith(b"ret i32 1"):
		# The final else terminates without an extra branch or empty merge block.
		sys.exit("control: unexpected continuation after both returns")
	main = ir.split(b"@main()", 1)[1]
	header = main.split(b"br label %", 1)[1].splitlines()[0]
	test = main.split(header + b":", 1)[1].split(b"br i1", 1)[0]
	if b"load i1" not in test or b"store i32 1," in test:
		# Reload the condition in the header and initialize the local only in the body.
		sys.exit("control: wrong loop condition or initializer placement")


def literals():
	"""Run decoded byte checks and verify module-wide backing storage order."""
	path = Path("tests/run/literals.xlls")
	output = build / "literals.bc"
	subprocess.run([compiler, "build", path, "-o", output], check=True)
	status = subprocess.run([llvm / "lli", output]).returncode
	if status != 42:
		# Each failing byte comparison returns its own diagnostic status.
		sys.exit(f"literals: expected 42, got {status}")
	driver = runpy.run_path("bootstrap/xllc.py")
	source = path.read_bytes() + b'; &s"ignored"'
	ir = driver["expand"](source)
	if ir != driver["expand"](source) or ir.count(b"private unnamed_addr constant") != 5:
		# Ordering is per module and comments cannot create additional literals.
		sys.exit("literals: unexpected backing constants")
	for fragment in (b"@empty = private constant %Str { ptr @.xllc.str.1, i64 0 }",
			b'@.xllc.str.1 = private unnamed_addr constant [1 x i8] c"\\00"',
			b'c"&sizeof(i8); { &if }\\00"', b"@byte = private constant i8 42",
			b"ptrtoint (ptr getelementptr ([2 x ptr], ptr null, i32 1) to i64)",
			b'; &s"ignored"\n@.xllc.str.0'):
		# Check only the relevant constant or raw boundary, independent of temporary names.
		if fragment not in ir:
			# Identify the specific substitution that failed.
			sys.exit(f"literals: missing {fragment!r}")


def sizeof():
	"""Let LLVM fold both forms of the padded struct stride under explicit layouts."""
	path = build / "sizeof.xlls"
	output = build / "sizeof.bc"
	for bits, stride in ((32, 12), (64, 24)):
		# Only the pointer size and alignment vary between these two modules.
		path.write_text(f'target datalayout = "e-p:{bits}:{bits}"\n' + """
; Packed fields and fixed vector elements both require nested annotation erasure.
@packed = constant i64 &sizeof(<{i8,ptr(i8)}>)
@vector = constant i64 &sizeof(<2 x ptr(i8)>)

; Return the allocation stride as a constant expression.
define i64 @direct() {
	&ret &sizeof({ i8, ptr, i8 })
}

; Force the same size through a named instruction result.
define i64 @named() {
	%size = &sizeof({ i8, ptr(i8), i8 })
	ret i64 %size
}
""")
		subprocess.run([compiler, "build", path, "-o", output], check=True)
		ir = subprocess.check_output([llvm / "opt", "-S", "-passes=instcombine", output, "-o", "-"])
		if ir.count(f"ret i64 {stride}\n".encode()) != 2:
			# Both paths must agree with LLVM's padded allocation size.
			sys.exit(f"sizeof: expected two {stride}-byte strides for {bits}-bit pointers")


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


def calls():
	"""Check argument effects and protect user numbering after a discarded result."""
	ir = run_example("calls", 42)
	before = ir.split(b"%0 =", 1)[0]
	if before.count(b" = call i32 @next(") != 2 or b"call void @write(" not in ir:
		# Both the discarded and nested results need names, while void has none.
		sys.exit("calls: missing named results or standalone void call")


def skip():
	"""The documented slice scanner should skip exactly two whitespace bytes."""
	run_example("skip", 2)


def buffer():
	"""The documented one-byte buffer should retain the first successful write."""
	run_example("buffer", 42)


def bootstrap_defer():
	"""Check observable cleanup effects using only Python and LLVM."""
	run_example("defer", 42, "tests/fixtures/bootstrap", builder=bootstrap)

	expand = runpy.run_path(bootstrap)["expand"]
	header = (b"declare void @drop()\ndeclare void @use(i32)\ndeclare !i32 @read()\n"
		b"define void @test() {\nentry:\n")
	for body, reason in (
		(b"&defer()", "invalid &defer filter"),
		(b"&defer(other) @drop()", "invalid &defer filter"),
		(b"&defer(success) @drop()", "conditional &defer requires"),
		(b"&defer", "expected a direct or receiver call"),
		(b"&defer { @drop() }", "expected a direct or receiver call"),
		(b"&defer @use(&try @read())", "unexpected &try"),
		(b"&defer @read()", "unhandled fallible call"),
		(b"&defer @use(~later)\n~later: i32 = 1", "unknown storage"),
		(b"&defer @drop()\nret void", "pending &defer"),
		(b"&defer @drop()\nresume { ptr, i32 } undef", "pending &defer"),
		(b"&defer @drop()\nbr label %entry", "pending &defer"),
		(b"&defer @drop()\nnext: ret void", "pending &defer"),
		(b"&defer @drop()\n%v = invoke i32 @read() to label %ok unwind label %bad", "pending &defer"),
		(b"br label %next\nnext:\n&defer @drop()", "native branch"),
	):
		# Reject unsupported exits in Python before relying on LLVM verification.
		try:
			expand(header + body + b"\n&ret\n}\n")
		except ValueError as error:
			# Check the diagnostic so a later terminator error cannot mask a bypass.
			if reason in str(error):
				# This case reached the expected guard.
				continue
			raise
		sys.exit(f"bootstrap_defer: accepted {body!r}")


def bootstrap_fallible():
	"""Check status separation, private results, successful publication and loop exits."""
	ir = run_example("fallible", 42, builder=bootstrap)
	forward = ir.split(b"define internal i1 @forward(", 1)[1].split(b"\n}", 1)[0]
	slot, = re.findall(rb"call i1 @read_token\(ptr (%[^,]+),", forward)
	if slot + b" = alloca " not in forward or slot == b"%xllc.out.0":
		# The forwarding callee may overwrite its output before reporting failure.
		sys.exit("bootstrap_fallible: missing independent result")
	failure = forward.index(b"ret i1 false")
	load = forward.index(b"load %Token, ptr " + slot)
	if not failure < load < forward.index(b"store %Token") < forward.index(b"ret i1 true"):
		# Never read or commit the payload on the negative edge.
		sys.exit("bootstrap_fallible: publication outside success")
	run = ir.split(b"define internal i1 @run(", 1)[1].split(b"\n}", 1)[0]
	flags = re.findall(rb"call i1 @flag\(ptr (%[^)]+)\)", run)
	if len(set(flags)) != 3 or b"load i1, ptr " + flags[-1] + b"\n" in run:
		# A guard branches on status alone, even for a successful false payload.
		sys.exit("bootstrap_fallible: shared or loaded discarded result")
	start = ir.index(b"define internal i1 @read_token(")
	fail = ir.index(b"ret i1 false", start, ir.index(b"\n}", start))
	dirty = ir[:fail] + b"store i32 -1, ptr %xllc.out.0\n\t" + ir[fail:]
	output = build / "fallible-dirty.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=dirty, check=True)
	if subprocess.run([llvm / "lli", output], timeout=10).returncode != 42:
		# The old field and the caller's result must both survive a partial write.
		sys.exit("bootstrap_fallible: failed producer published partial bytes")

	expand = runpy.run_path("bootstrap/xllc.py")["expand"]
	for producer, consumer in (
		(b"[2 x i32]", b"[2 x  i32]"),
		(b"{ i32, i1 }", b"{i32,i1}"),
		(b"ptr(i32)", b"ptr( i32 )"),
	):
		# Equivalent payloads need no spelling comparison at the status boundary.
		source = (b"declare !" + producer + b" @read()\n"
			+ b"define !" + consumer + b" @forward() { &ret &try @read() }\n")
		subprocess.run([llvm / "llvm-as", "-o", output], input=expand(source), check=True)

	header = b"declare !i32 @read()\ndeclare !void @check()\ndeclare i1 @plain()\ndeclare i32 @use(i32)\n"
	for case in (
		b"define i1 @bad() { &fail }",
		b"define !void @bad() { &fail 1 }",
		b"define !void @bad() { &ret 1 }",
		b"define !i32 @bad() { &ret }",
		b"define !i32 @bad() { ret i1 true }",
		b"define !i32 @bad() { &ret @read() }",
		b"define !i32 @bad() { &ret &try @check() }",
		b"define !void @bad() { &ret &try @read() }",
		b"define !i1 @bad() { &ret &try @plain() }",
		b"define i1 @bad() { &try @read() }",
		b"define !i32 @bad() { ~n: i32 = @use(&try @read())\n&ret ~n }",
		b"define !i32 @bad() { &try !@read() }",
		b"define !i32 @bad() { %v = &try @check() }",
		b"define !i32 @bad() { ~v: i8 = &try @check() }",
		b"declare ?i32 @bad()",
		b"&generic T\ndeclare !T @bad()",
	):
		# Rejection must occur in the translator, independently of LLVM syntax checks.
		try:
			expand(header + case + b"\n")
		except ValueError:
			# An unsupported status use cannot reach the assembler.
			continue
		sys.exit(f"bootstrap_fallible: accepted {case!r}")


def try_condition():
	"""Check single evaluation and early boolean returns inside a loop."""
	run_example("try", 42)


def include():
	"""Check layout placement, depth-first value order and module-wide numbering."""
	ir = run_example("include", 42)
	if not (ir.index(b"%Box =") < ir.index(b"define i32 @base()")
			< ir.index(b"define i32 @left()") < ir.index(b"define i32 @right")):
		# The record moves ahead of the shared leaf. The leaf still precedes both arms.
		sys.exit("include: wrong depth-first order")
	if (b"@left_msg = private constant ptr @.xllc.str.0" not in ir or
			b"@right_msg = private constant ptr @.xllc.str.1" not in ir):
		# Both arms must draw names from the same module counter.
		sys.exit("include: literal numbering restarted across dependencies")


def include_missing():
	"""Require a missing dependency to fail with the requested filename."""
	path = build / "include-missing.xlls"
	path.write_bytes(b'&include "absent dependency.xlls"')
	result = subprocess.run([compiler, "build", path, "-o", build / "missing.bc"], stderr=subprocess.PIPE)
	if not result.returncode or b"absent dependency.xlls" not in result.stderr:
		# A generic assembler failure would not identify the missing file.
		sys.exit(f"include_missing: unexpected result {result.returncode}, {result.stderr!r}")


def constants():
	"""Verify forward substitution, exact token boundaries and protected text."""
	ir = run_example("constants", 42)
	for fragment in (b"%Type = type { [2 x i8] }", b"@kind = constant i32 2",
			b'@"&Type.Pointer" = constant i32 -1', b'c"&Type.Pointer\\00"',
			b"; &Type.Pointer is the next implicit member.", b"; Keep &Type.Pointer literal", b"icmp eq i32 %kind, 2", b"call i1 @is_pointer(i32 2)"):
		# Execution alone cannot reveal a rewritten comment or an unused global.
		if fragment not in ir:
			# Identify the specific substitution or protected token that changed.
			sys.exit(f"constants: missing {fragment!r}")


def constants_errors():
	"""Require unknown and duplicate keys to fail with the original qualified name."""
	path = build / "constant-error.xlls"
	for source, key in (
		(b"&const Type.Pointer = 1\n@x = constant i32 &Type.PointerExtra", b"Type.PointerExtra"),
		(b"&const Flag = false\n&const Flag = true", b"Flag"),
		(b"&enum Type { Pointer }\n&const Type.Pointer = 2", b"Type.Pointer"),
	):
		# Each failure must come from the shared symbol table before assembly.
		path.write_bytes(source)
		result = subprocess.run([compiler, "build", path, "-o", build / "constant-error.bc"], stderr=subprocess.PIPE)
		if not result.returncode or key not in result.stderr or b"Traceback" in result.stderr:
			# An unrelated compiler exception cannot stand in for a brief diagnostic.
			sys.exit(f"constants_errors: unexpected result for {key!r}: {result.stderr!r}")


def native_str():
	"""Exercise borrowed string operations independently of the compiler driver."""
	run_example("str", 0, "tests/native")


def native_storage():
	"""Check non-moving blocks, checked growth and owned byte storage."""
	run_example("native_storage", 0, "tests/native")


def link_host_fixture(name):
	"""Use the compiler's host, linker and SDK flags for executable fixtures."""
	source = Path("tests/native") / f"{name}.xlls"
	program = build / f"native_{name}"
	bitcode = program.with_suffix(".bc")
	subprocess.run([compiler, "build", source, "-o", bitcode], check=True)
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	flags = shlex.split(os.environ.get("LDFLAGS", ""))
	subprocess.run([*clang, *flags, bitcode, "-o", program], check=True)
	return program


def native_process():
	"""Run a real host executable so execvp can launch it again."""
	subprocess.run([link_host_fixture("process")], check=True, timeout=15)


def native_assembler():
	"""Compare descriptor-based assembly to a direct invocation of the same tool."""
	with tempfile.TemporaryDirectory(prefix="assembler tools ", dir=build) as temp:
		# Isolate symlinks so a previous test or a parallel runner cannot select a stand-in.
		check_assembler(link_host_fixture("assembler"), Path(temp).resolve())


def check_assembler(program, directory):
	"""Check real tool output, PATH search, launch failures and signal status."""
	source = build / "assembler-input.ll"
	pending = build / "assembler-pending.bc"
	tool = (llvm / "llvm-as").absolute() if os.environ.get("LLVM_BIN") else Path(shutil.which("llvm-as"))
	link = directory / "llvm-as"
	link.symlink_to(tool)
	valid = b"; padding\n" * 2048 + b"define i32 @main() { ret i32 42 }\n"

	def invoke(data, configured, expected, output):
		"""Control tool lookup without changing the environment of other groups."""
		source.write_bytes(data)
		env = {**os.environ, "PATH": str(directory)}
		if configured is None:
			# Only the fallback case should search PATH.
			env.pop("LLVM_BIN", None)
		else:
			# A missing configured directory must not fall through to a working PATH.
			env["LLVM_BIN"] = str(configured)
		return subprocess.run([program, source, expected], env=env, stdout=output,
			stderr=subprocess.PIPE, timeout=20)

	# Compare the actual bitcode bytes written to a caller-owned pending file.
	direct = subprocess.run([link, "-o", "-"], input=valid, capture_output=True, check=True)
	with pending.open("wb") as stream:
		# A trailing separator and spaces must not change argv boundaries.
		result = invoke(valid, str(directory) + "/", link, stream)
	if result.returncode or result.stderr != direct.stderr or pending.read_bytes() != direct.stdout:
		# A truncated input can still be valid IR, so require exact bitcode parity.
		sys.exit(f"native_assembler: pending output mismatch: {result}")
	result = invoke(valid, None, "llvm-as", subprocess.DEVNULL)
	if result.returncode or result.stderr != direct.stderr:
		# PATH lookup and discard require neither a destination path nor a shell.
		sys.exit(f"native_assembler: PATH or discard failed: {result}")
	bad = b"define i32 @bad() {" + b" " * 8192 + b"ret i32 %missing }\n"
	direct = subprocess.run([link, "-o", "-"], input=bad, capture_output=True)
	result = invoke(bad, directory, link, subprocess.PIPE)
	if not direct.returncode or len(direct.stderr) <= 4096 or (
			result.returncode, result.stdout, result.stderr) != (direct.returncode, direct.stdout, direct.stderr):
		# Avoid pinning the wording of LLVM's parser diagnostics.
		sys.exit(f"native_assembler: lost rejection details: {result}")
	missing = directory / "missing"
	result = invoke(valid, missing, missing / "llvm-as", subprocess.PIPE)
	if result.returncode != 126 or result.stdout or result.stderr:
		# Launch records are private, with operation and errno checked in the fixture.
		sys.exit(f"native_assembler: wrong launch failure: {result}")
	link.unlink()
	link.symlink_to(program.resolve())
	result = invoke(valid, directory, link, subprocess.PIPE)
	if result.returncode != 143 or result.stdout or result.stderr:
		# The stand-in verifies argv before raising SIGTERM.
		sys.exit(f"native_assembler: lost signal status: {result}")


def native_source():
	"""Write binary fixtures without host newline translation and check byte locations."""
	(build / "source-binary").write_bytes(b"\xff\x00\xfe\n")
	for suffix in "abcdefghijklmnop":
		# Distinct paths force descriptor and hash table growth despite deduplication.
		(build / f"source-grow-{suffix}").write_bytes(suffix.encode())
	(build / "source-empty").write_bytes(b"")
	(build / "source-mixed").write_bytes("A\r\n\né\0Z".encode())
	(build / "source-large").write_bytes(b"x" * 4095 + b"\r\n" + b"\n" * 9)
	run_example("native_source", 0, "tests/native")


def unique(pairs):
	"""Reject duplicate keys at every nesting depth before building a dictionary."""
	obj = dict(pairs)
	if len(obj) != len(pairs):
		# A last-value-wins parse could hide an extra field.
		sys.exit(f"native_json: repeated key in {pairs!r}")
	return obj


def native_json():
	"""Parse a compact native document with strict byte and key checks."""
	output = build / "native_json.bc"
	subprocess.run([compiler, "build", "tests/native/native_json.xlls", "-o", output], check=True)
	data = (bytes(range(32)) + b'"\\' + "café雪🪴".encode() + b"x" * 512
		+ b"\x80\xc0\xaf|\xed\xa0\x80|\xf4\x90\x80\x80|\xe2\x82Z\xf0\x9f")
	(build / "json-input.bin").write_bytes(data)
	result = subprocess.run([llvm / "lli", output], capture_output=True, timeout=10)
	if result.returncode or result.stderr:
		# The native fixture checks cleanup and propagation before publishing.
		sys.exit(f"native_json: writer failed: {result}")
	raw = result.stdout
	if not raw.endswith(b"\n") or any(byte in raw[:-1] for byte in b" \t\r\n"):
		# This fixture has no literal spaces in strings, so any whitespace is extra.
		sys.exit("native_json: expected compact output and exactly one final newline")
	if "café雪🪴".encode() not in raw:
		# Valid multi-byte runs should pass through unchanged.
		sys.exit("native_json: UTF-8 run was rewritten")
	obj = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
	text = data.decode("utf-8", errors="replace")
	expected = {
		text: text,
		"nested": [{}, [], None, True, "", 0, 2**63 - 1],
		"numbers": {"min": -(2**63), "max": 2**64 - 1},
		"flag": False,
		"nothing": None,
	}
	if obj != expected or obj["flag"] is not False or obj["nested"][3] is not True:
		# Compare decoded values rather than choosing an escape spelling.
		sys.exit(f"native_json: unexpected decoded document: {obj!r}")


def native_fmt():
	"""Check exact substitutions, binary data and both internal arity errors."""
	run_example("native_fmt", 0, "tests/native", stderr=b"")


def native_diagnostic():
	"""Require one actionable error after the worker's temporary storage is gone."""
	(build / "decl.xlls").write_bytes(b"i32 %value\n")
	for prefix, token, location, line, marker in (
		("first\r\n\t", "i128", "2:2", "\ti128", "\t^^^^"),
		('&"éé" ', "i128", "1:9", '&"éé" i128', "      ^^^^"),
		('&"éé" ', "éé", "1:9", '&"éé" éé', "      ^^"),
	):
		# The same [8, 12) byte range can have different marker offsets and widths.
		(build / "use.xlls").write_bytes(f"{prefix}{token}\r\n".encode())
		run_example("native_diagnostic", 1, "tests/native", stderr=(
			f"build/use.xlls:{location}: error[type_mismatch]: expected 'i32', found '{token}'\n"
			f"  | {line}\n"
			f"  | {marker}\n"
			"build/decl.xlls:1:1: note: parameter declared here\n"
			"help: use i32\n"
		).encode())


def native_scanner():
	"""Check nested lexical traversal and exact original spans on structural errors."""
	prefix = (
		b'{ "x\\2E]": (%"a,;" &(%nested.name)) ";\n'
		b'}" &s"," \';\' ; }\n'
		b'} lexer::&Token::Identifier lexer::@token.read lexer::%"a::b" %default[]\n'
		b'%x = ; a\n\nadd i32 1,\n; b\n2 ; end\n'
		b'( <{ i32, [2 x i8] }>,\n @"a,b", )\n'
	)
	for tail, column, code, message, help_text, opener in (
		("([)", 3, "mismatched_closing_delimiter", "mismatched closing delimiter", "close this group with ']'", 2),
		("([; ]", 6, "unclosed_delimiter", "unclosed delimiter", "close this group with ']'", 2),
		("]", 1, "unexpected_closing_delimiter", "unexpected closing delimiter", "remove the extra closer", None),
		(",", 1, "missing_list_element", "missing list element", "remove the extra comma", None),
		('"abc', 1, "unterminated_quoted_text", "unterminated quoted text", "add the matching closing quote", None),
	):
		# The final range ends at physical EOF, even after a comment.
		(build / "scan.xlls").write_bytes(prefix + tail.encode())
		report = (f"build/scan.xlls:11:{column}: error[{code}]: {message}\n"
			f"  | {tail}\n  | {' ' * (column - 1)}^\n")
		if opener is not None:
			# The related location must identify the innermost unmatched delimiter.
			report += f"build/scan.xlls:11:{opener}: note: group opened here\n"
		report += f"help: {help_text}\n"
		run_example("native_scanner", 1, "tests/native", stderr=report.encode())


def native_bitrows():
	"""Check fixed row dimensions, word boundaries and reflexive reachability."""
	run_example("native_bitrows", 0, "tests/native", stderr=b"")


def native_index():
	"""Check byte hashing, wrapped probes, duplicate IDs and checked table growth."""
	run_example("native_index", 0, "tests/native", stderr=b"")


def native_inspect_imports():
	"""Check import navigation, selection order and failure envelopes in both renderers."""
	driver = build / "xllc"
	headers = Path("bindings").resolve()
	env = dict(os.environ, XLLC_BINDINGS_DIR=str(headers))
	with tempfile.TemporaryDirectory(dir=build, prefix="inspect imports ") as folder:
		work = Path(folder).resolve()
		root = work / "root.xlls"
		child = work / "child.xlls"
		api = work / "api.xlls"
		other = work / "other.xlls"
		fragment = work / "functions.ll"
		fragment.write_text('declare void @"api.open"()\ndeclare void @close()\ndeclare void @hidden()\n')
		api.write_text('&export @api.open as @open\n&include "functions.ll"\n')
		other.write_text('declare void @api.open()\n&export @api.open as @open\n')
		child.write_text('&import "./api.xlls" as local\n@callback = constant ptr local::@open\n')
		root.write_text(
			'; π\n@address = global ptr api::@open\n&include "child.xlls"\n'
			'&import "api.xlls" as api ; keep\n&import "other.xlls" as api\n'
			'&import <stdlib.h> as unused\n&import "api.xlls" as api\n'
			'declare void @close()\ndefine void @run() {\n  call void api::@close()\n'
			'  call void api::@open()\n  ret void\n}\n'
		)

		def inspect_once(path, status):
			"""Require stable text, JSON and exit status across fresh compiler processes."""
			args = [driver, "inspect", path]
			outputs = []
			for flags in ([], ["--json"]):
				# Separate executions detect hash order and accidental pointer identities.
				first = subprocess.run([*args, *flags], env=env, capture_output=True, timeout=15)
				again = subprocess.run([*args, *flags], env=env, capture_output=True, timeout=15)
				if first.returncode != status or again.returncode != status or (first.stdout, first.stderr) != (again.stdout, again.stderr):
					# Both streams are part of the command contract.
					sys.exit(f"native_inspect_imports: unstable output {first} {again}")
				outputs.append(first)
			human, machine = outputs
			if (human.stdout and status) or (human.stderr and not status):
				# Human failures must not leak a partially rendered inventory.
				sys.exit(f"native_inspect_imports: wrong stream {human}")
			return (human.stderr if status else human.stdout).decode(), report(machine, status)

		text, doc = inspect_once(root, 0)
		sources = list(map(Path, doc["sources"]))
		rows = doc["imports"]
		expected = [
			(child, "local", "./api.xlls", api, 3, ["open"]),
			(root, "api", "api.xlls", api, 3, ["open", "close"]),
			(root, "api", "other.xlls", other, 1, ["open"]),
			(root, "unused", "stdlib.h", headers / "stdlib.xlls", 9, []),
			(root, "api", "api.xlls", api, 3, ["open", "close"]),
		]
		actual = [(sources[r["source"]], r["namespace"], r.get("path", r.get("header")),
			sources[r["provider_source"]], r["available_count"], r["symbols"]) for r in rows]
		if actual != expected or "@hidden" in text or "@hidden" in json.dumps(doc):
			# Unused names contribute to availability without exposing the private table.
			sys.exit(f"native_inspect_imports: registrations {actual}")
		names = [item["name"] for item in doc["declarations"]]
		if names.count('@"api.open"') != 1 or names.count("@close") != 1 or "@api.open" in names or "@malloc" in names:
			# Aliases and compatible providers share a single selected physical target.
			sys.exit(f"native_inspect_imports: physical targets {names}")
		targets = {(item["source"], tuple(item["name_range"])): item["name"] for item in doc["declarations"]}
		for row in rows:
			# Every range is measured in the original file's bytes, including UTF-8 trivia.
			requester = sources[row["source"]]
			data = requester.read_bytes()
			directive = selected(data, row)
			if not directive.startswith("&import ") or f'{directive}  available {row["available_count"]}' not in text:
				# Trailing comments must remain outside the selected directive.
				sys.exit(f"native_inspect_imports: directive {row}")
			if [item["name"] for item in row["bindings"]] != row["symbols"]:
				# Parallel lists must agree even for unused providers.
				sys.exit(f"native_inspect_imports: selection order {row}")
			for item in row["bindings"]:
				# The first reference may be an address preceding the registration.
				use = f'{row["namespace"]}::@{item["name"]}'
				start = data.index(use.encode())
				if item["first_use_range"] != [start, start + len(use)]:
					# A later direct call cannot displace the address.
					sys.exit(f"native_inspect_imports: first use {item}")
				origin = sources[item["source"]]
				physical = selected(origin.read_bytes(), item, "name_range")
				target = targets[item["target_source"], tuple(item["target_range"])]
				if physical != item["physical"] or f"used {use} -> {physical}  {origin}:" not in text:
					# The declaration may live below the registration's provider root.
					sys.exit(f"native_inspect_imports: origin {item}")
				if item["name"] == "open":
					# The second provider uses an equivalent unquoted LLVM spelling.
					mapping = sources[item["export_source"]]
					if mapping != sources[row["provider_source"]] or selected(mapping.read_bytes(), item, "export_range") != "@open" or target != '@"api.open"':
						# Every compatible contributor needs its own mapping and the common target.
						sys.exit(f"native_inspect_imports: override {item}")
				elif origin != fragment or sources[item["target_source"]] != root or target != "@close" or "export_source" in item or "export_range" in item:
					# Untouched defaults retain their catalogue origin even with explicit reuse.
					sys.exit(f"native_inspect_imports: default {item}")
		if "as unused  available 9  unused" not in text or text.count("used api::@open") != 3 or f"export {api}:1:22" not in text or f"target {root}:8:14" not in text:
			# Duplicate directives remain separate while repeated uses are collapsed.
			sys.exit(f"native_inspect_imports: text {text}")
		# Preserve each authored entry independently of catalogue activation.
		names = ["@open", "@close", '@"hidden"', '@"\\6fpen"', "@open"]
		clause = "{\r\n  " + ", ; 雪\r\n  ".join(names) + ",\r\n}"
		directives = [f'&import "api.xlls" {clause}', '&import <stdlib.h> {}',
			'&import "api.xlls" as local', '&import "api.xlls" as local']
		root.write_bytes(("; π\r\n" + " ; tail\r\n".join(directives) + "\r\n").encode())
		text, doc = inspect_once(root, 0)
		data = root.read_bytes()
		rows = doc["imports"]
		edges = [edge for edge in doc["edges"] if edge["kind"] == "import"]
		if ([selected(data, row) for row in rows] != directives or
				[(r["source"], r["provider_source"], r["range"]) for r in rows] !=
				[(e["source"], e["provider_source"], e["range"]) for e in edges] or
				any(text.count(d) != directives.count(d) for d in directives)):
			# Include edges from the provider must not displace registrations.
			sys.exit(f"native_inspect_imports: directive inventory {doc} {text}")
		entries = rows[0]["selections"]
		if ([entry["name"] for entry in entries] != names or [selected(data, entry) for entry in entries] != names or
				entries[-1]["range"][0] <= entries[2]["range"][0] or
				[selected(data, r, "selection_range") for r in rows[:2]] != [clause, "{}"] or
				rows[1]["selections"] or any("namespace" in r for r in rows[:2]) or
				any(selected(data, r, "namespace_range") != "local" or "selections" in r for r in rows[2:]) or
				any(r["symbols"] or r["bindings"] for r in rows)):
			# Syntax alone cannot establish qualified use, even for an existing provider.
			sys.exit(f"native_inspect_imports: authored selections {rows}")
		# Valid syntax still reaches binding for unsupported or absent public names.
		for name in ("%Token", "&Token::Identifier", "@token.read", '@"a,;::b"', '%"a.b"', "&Width",
				"@12", "%12", '@"12abc"', '%"12Foo"'):
			root.write_text('&import "api.xlls" { ' + name + ' }\n')
			error = inspect_once(root, 1)[1]["diagnostics"][0]
			# The complete selection token is the diagnostic site.
			if error["code"] != "missing_import_export" or selected(root.read_bytes(), error["location"]) != name:
				sys.exit(f"native_inspect_imports: missing selection {error}")
		for entry, token in (("bare", "bare"), ("*", "*"), ("@", "@"), ("@open as @other", "as"),
				("@12abc", "@12abc"), ("%12Foo", "%12Foo"), ("@1.2", "@1.2"),
				("%Type @open", "@open"), ("&Token::", "&Token::"), ("&Token::Id::More", "&Token::Id::More"),
				("nested::@open", "nested::@open"), ("nested::%Type", "nested::%Type"),
				("nested::&Enum::Member", "nested::&Enum::Member"), ("&Token::*", "&Token::")):
			# Point to the invalid element or the first unexpected token after it.
			root.write_text('&import "api.xlls" {\n  @close, ' + entry + '\n}\n')
			error = inspect_once(root, 1)[1]["diagnostics"][0]
			if error["code"] != "invalid_import" or selected(root.read_bytes(), error["location"]) != token:
				# Do not defer malformed selections to catalogue lookup.
				sys.exit(f"native_inspect_imports: malformed entry {entry} {error}")
		for name, code in (("api::@absent", "missing_import_export"), ("unknown::@open", "unknown_import_namespace")):
			# Failed lookup must suppress all registrations and declarations.
			root.write_text(f'&import "api.xlls" as api\n@bad = global ptr {name}\n')
			message, failed = inspect_once(root, 1)
			error = failed["diagnostics"][0]
			if set(failed) != {"success", "diagnostics"} or error["code"] != code or selected(root.read_bytes(), error["location"]) != name or f"error[{code}]" not in message:
				# Preserve the existing failure envelope and physical identifier range.
				sys.exit(f"native_inspect_imports: failure {failed}")

		# Both provider spellings resolve through one physical root, even when
		# a symlink is the first request and nested paths belong to its target.
		bindings = work / "bindings"
		bindings.mkdir()
		env["XLLC_BINDINGS_DIR"] = str(bindings)
		shipped = bindings / "stdlib.xlls"
		(work / "alias.ll").symlink_to(shipped)
		fragment.write_text("declare void @shared()\n")
		shipped.write_text('&include "../functions.ll"\n&export @shared as @run\n')
		other.write_text('&include "functions.ll"\n&export @shared as @call\n')
		root.write_text('&include "functions.ll"\n&include "child.xlls"\n')
		header = '&import <stdlib.h> as sys'
		quoted = '&import "alias.ll" as disk'
		separate = '&import "other.xlls" as alt'
		uses = '@a = global ptr sys::@run\n@b = global ptr disk::@run\n@c = global ptr alt::@call\n'
		for first, second in ((header, quoted), (quoted, header)):
			# All three uses precede their registrations in the included requester.
			child.write_text(uses + "\n".join((first, second, separate, first)) + "\n")
			_, doc = inspect_once(root, 0)
			sources = list(map(Path, doc["sources"]))
			rows = doc["imports"]
			# Neither repeated aliases nor private views duplicate a physical declaration.
			if (sources != [root, fragment, child, shipped, other] or len(rows) != 4
					or [d["name"] for d in doc["declarations"]].count("@shared") != 1):
				sys.exit(f"native_inspect_imports: shared source identity {doc}")
			offset = len(uses)
			for row, directive in zip(rows, (first, second, separate, first)):
				# Every request retains its own spelling, site and local alias.
				provider = other if directive == separate else shipped
				name = "call" if directive == separate else "run"
				key = "header" if directive == header else "path"
				spelling = directive.split()[1][1:-1]
				binding, = row["bindings"]
				# Lookup and emission refer to the shared leaf, exports to the private root.
				if (sources[row["source"]] != child or row["range"] != [offset, offset + len(directive)]
						or row.get(key) != spelling or row["namespace"] != directive.split()[-1]
						or sources[row["provider_source"]] != provider or row["symbols"] != [name]
						or sources[binding["export_source"]] != provider or sources[binding["source"]] != fragment
						or sources[binding["target_source"]] != fragment):
					sys.exit(f"native_inspect_imports: lost provider origin {row}")
				offset += len(directive) + 1
			ir = subprocess.check_output([driver, "expand", root], env=env, timeout=15)
			# All aliases resolve to one native declaration shared with ordinary inclusion.
			if ir.count(b"declare void @shared()") != 1 or ir.count(b"global ptr @shared") != 3:
				sys.exit(f"native_inspect_imports: duplicate or unresolved declaration {ir!r}")

		for directive, missing in (('&import "absent.ll" as lib', work / "absent.ll"),
				('&import <string.h> as lib', bindings / "string.xlls")):
			# A missing provider reports the original requester even after a valid import.
			child.write_text(header + "\n" + directive + "\n")
			_, failed = inspect_once(root, 1)
			error, = failed["diagnostics"]
			# The path identifies the attempted physical file, the span the authored directive.
			if (error["code"] != "unreadable_source" or error["data"]["path"] != str(missing)
					or error["location"]["path"] != str(child) or selected(child.read_bytes(), error["location"]) != directive):
				sys.exit(f"native_inspect_imports: wrong provider diagnostic {error}")


def native_import_calls():
	"""Verify selected declarations, mapped operands and execution through the host ABI."""
	driver = build / "xllc"
	probe = Path("tests/native/import_calls.xlls")
	env = dict(os.environ, XLLC_BINDINGS_DIR=str(Path("bindings").resolve()))
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	link = clang + shlex.split(os.environ.get("LDFLAGS", ""))
	with tempfile.TemporaryDirectory(dir=build, prefix="import calls ") as folder:
		work = Path(folder).resolve()

		def expand(path):
			"""Return exact expanded bytes so every untouched source gap is testable."""
			return subprocess.run([driver, "expand", path], env=env, capture_output=True, check=True, timeout=15).stdout

		ir = expand(probe)
		expected = [b"declare ptr @malloc(i64)", b"declare i64 @strlen(ptr)", b"declare void @free(ptr)", b"declare i32 @printf(ptr, ...)"]
		if [line for line in ir.splitlines() if line.startswith(b"declare ")] != expected or b"::" in ir or b"&import" in ir:
			# One declaration per used physical name, in use order including the child.
			sys.exit(f"native_import_calls: unexpected activation {ir!r}")
		for operand in (b"@length = global ptr @strlen", b"@callback = global ptr @malloc", b"call ptr %fn(i64 8)",
				b"call i32 (ptr, ...) @printf(ptr @format, i32 42)"):
			# A generated wrapper or rewritten call argument would change the native operand.
			if operand not in ir:
				# Report the precise identity that failed to survive lowering.
				sys.exit(f"native_import_calls: missing {operand!r}")
		bc = work / "host.bc"
		app = work / "host"
		subprocess.run([driver, "build", probe, "-o", bc], env=env, check=True, timeout=30)
		subprocess.run([*link, bc, "-o", app], check=True, timeout=30)
		run = subprocess.run([app], capture_output=True, timeout=10)
		if run.returncode or run.stdout != b"42\n" or run.stderr:
			# Both direct and indirect allocations must succeed before printf runs.
			sys.exit(f"native_import_calls: host execution {run}")

		api = work / "api.xlls"
		api.write_text("declare i32 @test(i32)\ndeclare void @unused()\n")
		root = work / "main.xlls"
		registration = '&import "api.xlls" as api'
		callback = "@cb = global ptr api::@test\n"
		raw = '; api::@test\n@"api::test" = global i32 1\n@api.test = global i32 2\n@"api::@test" = global i32 3\n'
		for existing in ("declare i32 @test(i32)", 'declare ccc i32 @"test"(i32)', "define i32 @test(i32 %a) { ret i32 %a }"):
			# A compatible explicit symbol can appear after its qualified reference.
			root.write_text(registration + " ; keep\n" + raw + callback + existing + "\n")
			name = '@"test"' if '"' in existing else "@test"
			expected_ir = " ; keep\n" + raw + callback.replace("api::@test", name) + existing + "\n"
			if expand(root) != expected_ir.encode():
				# Only the registered directive and the qualified operand may change.
				sys.exit(f"native_import_calls: changed native bytes for {existing}")
			subprocess.run([driver, "check", root], check=True, timeout=15)
		root.write_text(registration + "\n@test = global i32 1\n")
		if expand(root) != b"\n@test = global i32 1\n":
			# An unused provider cannot reserve a physical name or emit declarations.
			sys.exit("native_import_calls: unused provider activated")
		for invalid in ("api::@test = global i32 1", "declare i32 api::@test(i32)", "define i32 api::@test(i32 %x) { ret i32 %x }"):
			# A qualified declaration must fail even when the requested export exists.
			root.write_text(registration + "\n" + invalid + "\n" + callback)
			error = inspect_json(root, 1)["diagnostics"][0]
			if error["code"] != "qualified_declaration" or selected(root.read_bytes(), error["location"]) != "api::@test" or error["location"]["line"] != 2:
				# The valid callback is a separate occurrence on the next line.
				sys.exit(f"native_import_calls: declaration position {error}")
		for conflict in ("@test = global i32 1", "declare void @test(i32)", "declare i32 @test(i64)",
				"declare i32 @test(i32, ...)", "declare fastcc i32 @test(i32)", "declare i32 @test(i32 signext)",
				"declare i32 @test(i32) nounwind", "define internal i32 @test(i32 %x) { ret i32 %x }"):
			# Occupied symbols and uncertain ABI compatibility need both physical origins.
			root.write_text(registration + "\n" + conflict + "\n" + callback)
			error = inspect_json(root, 1)["diagnostics"][0]
			if error["code"] != "conflicting_import" or error["location"]["path"] != str(api) or error["related"]["location"]["path"] != str(root):
				# A later LLVM error would lose one of the declarations.
				sys.exit(f"native_import_calls: conflict {conflict} gave {error}")
		root.write_text(registration + "\n" + callback + "define i32 @use() {\n  &ret @test(1)\n}\n")
		result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
		if result.returncode != 1 or b"error[missing_import]" not in result.stderr:
			# Activation cannot authorize an unqualified shorthand call.
			sys.exit(f"native_import_calls: implicit lookup {result}")
		second = work / "second.xlls"
		child = work / "child.xlls"
		second.write_text("declare i32 @other(i32)\n&export @other as @test\n")
		child.write_text('&import "second.xlls" as api\n@child = global ptr api::@test\n')
		root.write_text(registration + '\n&include "child.xlls"\n' + callback)
		independent = expand(root)
		if b"@child = global ptr @other" not in independent or b"@cb = global ptr @test" not in independent:
			# A spelling alone cannot select a physical function across source files.
			sys.exit(f"native_import_calls: wrong source binding {independent}")
		second.write_text("declare i32 @test(i64)\n")
		error = inspect_json(root, 1)["diagnostics"][0]
		if error["code"] != "conflicting_import" or error["related"]["location"]["path"] != str(second):
			# Separate namespaces still share one physical LLVM module.
			sys.exit(f"native_import_calls: cross-provider mismatch {error}")
		root.write_text(registration + "\n@cb = global i32 api::@test\n")
		error = report(subprocess.run([driver, "check", root, "--json"], capture_output=True, timeout=20), 1)["diagnostics"][0]
		if error["code"] != "llvm_rejected_ir" or selected(root.read_bytes(), error["location"]) != "api::@test":
			# LLVM sees the shorter physical identifier, while the user sees the full use.
			sys.exit(f"native_import_calls: mapped LLVM diagnostic {error}")
		api.write_text('declare i32 @"name.with.dot"(i32)\n&export @name.with.dot as @test\n')
		root.write_text(registration + "\ndefine i32 @use() {\n  &ret api::@test(3)\n}\n")
		if b'call i32 @"name.with.dot"(i32 3)' not in expand(root):
			# An exposed alias can select a quoted physical callee without mangling.
			sys.exit("native_import_calls: quoted physical name lost")
		subprocess.run([driver, "check", root], check=True, timeout=15)


def bootstrap_opaque_types(driver, work):
	"""Assemble the same composed handles through Python and the native compiler."""
	script = work / bootstrap
	script.parent.mkdir()
	shutil.copyfile(bootstrap, script)
	python = runpy.run_path(str(script))
	headers = work / "bindings"
	headers.mkdir()
	env = dict(os.environ, XLLC_BINDINGS_DIR=str(headers))
	root = work / "main.xlls"
	left, right = headers / "a.xlls", headers / "b.xlls"
	layout = b"%FILE = type opaque\n"
	comment = b"; %FILE = type opaque"
	string = b'@"%FILE = type opaque" = constant i8 0'
	left.write_bytes(comment + b"\n" + layout + b"declare ptr(%FILE) @make()\n")
	right.write_bytes(b'%"F\\49LE" = ; retain this comment\ntype\nopaque\n' + string + b"\ndeclare void @take(ptr(%FILE))\n")
	body = b"define void @use() {\n %v = @make()\n @take(%v)\n &ret\n}\n"
	for edges in ([b'&include "bindings/a.xlls"\n', b'&include "bindings/b.xlls"\n'],
			[b'&import "bindings/a.xlls" { @make }\n', b'&import <b.h> { @take }\n']):
		for order in (1, -1):
			root.write_bytes(b"".join(edges[::order]) + body)
			deps = {}
			source = python["read_module"](root, deps)
			if list(deps) != list(map(str, [root] + [left, right][::order])) or b"; retain this comment" not in source:
				# Removing repeated tokens must preserve dependencies and intervening comments.
				sys.exit(f"bootstrap opaque: traversal or trivia lost {deps} {source!r}")
			native = subprocess.check_output([driver, "expand", root], env=env, timeout=15)
			for ir in (python["expand"](source), native):
				if comment not in ir or string not in ir or ir.count(b"opaque") != 3:
					# One declaration and two lookalikes must survive in either order.
					sys.exit(f"bootstrap opaque: wrong surviving text {ir!r}")
				subprocess.run([llvm / "llvm-as", "-o", os.devnull], input=ir, check=True, timeout=15)
	root.write_bytes(b'&include "bindings/a.xlls"\n&include "bindings/b.xlls"\n')
	right.write_bytes(layout + b'&include "a.xlls"\n' + layout)
	try:
		python["read_module"](root)
	except ValueError as error:
		# The second physical file contributes two fragments around an include.
		if "duplicate opaque type" not in str(error) or str(right) not in str(error):
			# An unrelated error cannot establish duplicate detection.
			raise
	else:
		# The earlier provider must never hide this duplicate.
		sys.exit("bootstrap opaque: accepted duplicate in later provider")
	for other in (b"%FILE = type { i8 }\n", b"%FILE = &type { n: i8 }\n"):
		right.write_bytes(other)
		ir = python["expand"](python["read_module"](root))
		result = subprocess.run([llvm / "llvm-as", "-o", os.devnull], input=ir, capture_output=True, timeout=15)
		if not result.returncode or b"redefinition" not in result.stderr:
			# Mixed layouts still reach LLVM as conflicting definitions.
			sys.exit(f"bootstrap opaque: lost layout conflict {ir!r}")
	raw = b"%0 = type opaque\nprivate %FILE = type opaque\ninternal %FILE = type opaque\n"
	left.write_bytes(raw)
	right.write_bytes(raw)
	if python["read_module"](root).count(raw) != 2:
		# Numbered slots and nonpublic spellings remain untouched.
		sys.exit("bootstrap opaque: changed unrelated declarations")
	root.write_bytes(layout * 2)
	if python["read_module"](root) != layout * 2:
		# Standalone inputs still reach LLVM verbatim.
		sys.exit("bootstrap opaque: changed standalone input")


def opaque_layouts(driver, work):
	"""Require managed layout errors at the operation with the opaque declaration attached."""
	root = work / "layout.xlls"
	header = ("%FILE = type opaque\n%Alias = &alias %FILE\n&generic T\ndeclare i32 @query(ptr(T))\n"
		"declare void @take(ptr(%FILE))\ndeclare void @raw(ptr)\n")
	signature = "define void @test(ptr(%Alias) %p, ptr(ptr(%FILE)) %q, ptr %raw) {\n"

	def invalid(source, site, owner=root):
		"""Check expansion independently of LLVM and validate both JSON ranges."""
		root.write_text(source)
		result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
		if result.returncode != 1 or result.stdout or b"error[unsized_type]" not in result.stderr:
			# No partial module should reach the assembler.
			sys.exit(f"opaque_layouts: accepted {source!r} or wrong error {result}")
		result = subprocess.run([driver, "check", root, "--json"], capture_output=True, timeout=15)
		error = report(result, 1)["diagnostics"][0]
		primary = error["location"]
		related = error["related"]["location"]
		if (error["code"] != "unsized_type" or Path(primary["path"]) != root or
				source[slice(*primary["range"])] != site or Path(related["path"]) != owner or
				related["range"] != [0, 5] or "pointer" not in error["help"] or "handle" not in error["help"]):
			# The use and the actual declaration must be actionable even through aliases.
			sys.exit(f"opaque_layouts: expected {site!r} and {owner}, got {error}")

	for line, site in (
			("~v = %p[]", "[]"), ("~v = %p[1]", "[1]"), ("~v = %q[][]", "[]"),
			("~v = &addr(%p[])", "[]"), ("~v = &sizeof(%FILE)", "&sizeof(%FILE)"),
			("~v = &alignof(%Alias)", "&alignof(%Alias)"),
			("~v = @query<%FILE>(%p)", "%FILE"), ("~v = @query(%p)", "%p")):
		invalid(header + signature + line + "\n &ret\n}\n", site)
	for typ in ("%FILE", "%Alias", "[3 x %Alias]", "{ i32, %FILE }"):
		line = f"~v: {typ} = zeroinitializer"
		invalid(header + signature + line + "\n &ret\n}\n", line)
	invalid(header + "%Box = &type { file: %Alias }\n", "%Alias")
	invalid(header + "@n = constant i64 &sizeof(%FILE)\n", "&sizeof(%FILE)")
	for imports, name in (('as b', 'b::%FILE'), ('{ %FILE }', '%FILE')):
		invalid(f'&import "a.xlls" {{ @make }}\n&import "b.xlls" {imports}\n'
			f'define void @bad(ptr({name}) %p) {{\n ~v = %p[2]\n &ret\n}}\n', "[2]", work / "b.xlls")
	mixed = '&include "a.xlls"\n&import "b.xlls" { %FILE }\n'
	invalid(mixed + "%Alias = &alias %FILE\ndefine void @bad(ptr(%Alias) %p) {\n ~v = %p[]\n &ret\n}\n",
		"[]", work / "b.xlls")
	invalid(mixed + "%Box = &type { file: %FILE }\n", "%FILE", work / "b.xlls")
	invalid(mixed + '&import "a.xlls" as a\n%Box = &type { file: a::%FILE }\n', "a::%FILE", work / "a.xlls")
	address = "define void @address(&ref %Alias ~v) {\n %addr = &addr(~v)\n @take(%addr)\n &ret\n}\n"
	root.write_text(header + address + signature +
		" ~slot: ptr(%FILE) = null\n ~slot = %p\n @take(~slot)\n @raw(%p)\n @take(%raw)\n"
		" ~v = %q[]\n ~n = &sizeof(ptr(%Alias))\n ~a = &alignof(ptr(%FILE))\n"
		" ~result = @query<ptr(%FILE)>(%q)\n &ret\n}\n")
	ir = subprocess.check_output([driver, "expand", root], timeout=15)
	subprocess.run([llvm / "llvm-as", "-o", os.devnull], input=ir, check=True, timeout=15)
	raw = b"%FILE = type opaque\ndefine void @raw(ptr %p) {\n %v = load %FILE, ptr %p\n ret void\n}\n"
	root.write_bytes(raw)
	if subprocess.check_output([driver, "expand", root], timeout=15) != raw:
		# Raw LLVM operations still pass through to LLVM's own verifier.
		sys.exit("opaque_layouts: changed raw load")


def native_opaque_types():
	"""Share public opaque identities without sharing access between files."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build) as folder:
		work = Path(folder).resolve()
		bootstrap_opaque_types(driver, work)
		env = dict(os.environ, XLLC_BINDINGS_DIR=str(work))
		root = work / "main.xlls"
		left, right = work / "a.xlls", work / "b.xlls"
		layout = "%FILE = type opaque\n"
		maker = layout + "declare ptr(%FILE) @make()\n"
		taker = layout + "declare void @take(ptr(%FILE))\n"
		left.write_text(maker)
		right.write_text(taker)
		opaque_layouts(driver, work)
		body = "define void @use() {\n %v = @make()\n @take(%v)\n &ret\n}\n"
		raw = "@z = external global %FILE\n"

		def accept(source):
			"""Require a single layout in valid LLVM output."""
			root.write_text(source)
			ir = subprocess.check_output([driver, "expand", root], env=env, timeout=15)
			if ir.count(b"type opaque") != 1:
				# LLVM acceptance alone would miss a dropped, unused layout.
				sys.exit(f"native_opaque_types: wrong layout count {ir!r}")
			subprocess.run([llvm / "llvm-as", "-o", os.devnull], input=ir, check=True, timeout=15)

		def reject(source, code, path=root):
			"""Check the first diagnostic at the offending physical source."""
			root.write_text(source)
			result = subprocess.run([driver, "check", root, "--json"], env=env, capture_output=True, timeout=15)
			error = report(result, 1)["diagnostics"][0]
			if error["code"] != code or Path(error["location"]["path"]) != path:
				# A provider failure could otherwise mask an invalid consumer.
				sys.exit(f"native_opaque_types: expected {code} at {path}, got {error}")
			return error

		def inspect(*args, status=0):
			"""Collect one complete inspection report from the current root."""
			result = subprocess.run([driver, "inspect", root, *args, "--json"], env=env, capture_output=True, timeout=15)
			return report(result, status)

		def navigation(source, providers, queries):
			"""Compare physical ranges, including signatures collected before bodies."""
			root.write_text(source)
			doc = inspect("--usage")
			files = [Path(path) for path in doc["sources"]]
			types = [row for row in doc["usage"] if row["name"] == "%FILE"]
			if [(files[row["source"]], row["kind"], files[row["target_source"]]) for row in types] != providers:
				# Neither provider depends on the other's copy of its local declaration.
				sys.exit(f"native_opaque_types: incorrect provider attribution {types}")
			for row in types:
				if row.get("provider_source", row["target_source"]) != row["target_source"]:
					# Each direct import must explain its own authored declaration.
					sys.exit(f"native_opaque_types: unexpected registration {row}")
			expected = []
			for index, path in enumerate(files):
				data = path.read_bytes()
				for match in re.finditer(rb"(?:[abc]::)?%FILE", data):
					if match.start() and b"&import" not in data[:match.start()].split(b"\n")[-1]:
						# Ignore the declaration at offset zero and import selection entries.
						expected.append((index, list(match.span())))
			for query, provider in queries:
				refs = inspect("--refs", query)
				owners = [files[d["source"]] for d in refs["declarations"] if d["name"] == "%FILE"]
				actual = [(row["source"], row["range"]) for row in refs["references"]]
				if sorted(owners) != sorted([left, right]) or actual != expected:
					# A duplicated signature must not mask a missing body reference.
					sys.exit(f"native_opaque_types: {query} {owners} {actual} expected {expected}")
				if provider and files[refs["target"]["target_source"]] != provider:
					# A qualified query navigates to its own declaration.
					sys.exit(f"native_opaque_types: wrong target for {query}")
			return doc

		for order in (1, -1):
			imports = ['&import "a.xlls" { @make }\n', '&import "b.xlls" { @take }\n']
			navigation("".join(imports[::order]) + body, [], [("%FILE", None)])
			imports[1] = imports[1].replace(" }", ", %FILE }")
			uses = "declare void @test(ptr(%FILE))\n" + body.replace("%v =", "%v: ptr(%FILE) =")
			navigation("".join(imports[::order]) + uses, [(root, "selective", right)], [("%FILE", right)])
			namespaces = ['&import "a.xlls" as a\n', '&import "b.xlls" as b\n']
			uses = uses.replace("%FILE", "b::%FILE", 1).replace("ptr(%FILE)", "ptr(a::%FILE)")
			uses = uses.replace("@make", "a::@make").replace("@take", "b::@take")
			navigation("".join(namespaces[::order]) + uses, [(root, "namespace", right), (root, "namespace", left)],
				[("%FILE", None), ("a::%FILE", left), ("b::%FILE", right)])
			shared = ("".join(namespaces[::order]) + uses).replace("as a", "as c").replace("as b", "as c")
			root.write_text(shared.replace("a::", "c::").replace("b::", "c::"))
			if len(inspect("--refs", "c::%FILE")["references"]) != 4:
				# Compatible contributors in one namespace denote one type.
				sys.exit("native_opaque_types: missing shared namespace references")
		doc = navigation('&import "a.xlls" { @make }\n&include "b.xlls"\ndeclare void @test(ptr(%FILE))\n',
			[(root, "direct", right)], [("%FILE", right)])
		if [(s["path"], s["names"]) for s in doc["suggestions"]] != [("b.xlls", ["%FILE"])]:
			# Suggestions must name the included provider.
			sys.exit(f"native_opaque_types: wrong suggestion {doc['suggestions']}")

		accept('&include "a.xlls"\n&include "b.xlls"\n' + raw + body)
		for a, b in (('"a.xlls"', '"b.xlls"'), ("<a.h>", "<b.h>"), ('"a.xlls"', "<b.h>")):
			for order in (1, -1):
				imports = [f"&import {a} {{ @make }}\n", f"&import {b} {{ @take }}\n"]
				functions = "".join(imports[::order])
				accept(functions + body)
				reject(functions + "declare void @hidden(ptr(%FILE))\n", "missing_import")
				reject(functions + raw, "missing_import")
				for selected in ((0,), (1,), (0, 1)):
					lines = imports.copy()
					for index in selected:
						lines[index] = lines[index].replace(" }", ", %FILE }")
					accept("".join(lines[::order]) + raw + body.replace("%v =", "%v: ptr(%FILE) ="))
				qualified = "".join([f"&import {a} as a\n", f"&import {b} as b\n"][::order])
				accept(qualified + "declare void @test(ptr(b::%FILE))\n" +
					body.replace("%v = @make", "%v: ptr(a::%FILE) = a::@make").replace("@take", "b::@take"))
				reject(qualified + raw, "missing_import")

		both = '&import "a.xlls" { @make }\n&import "b.xlls" { @take }\n'
		child = work / "child.xlls"
		child.write_text(both + raw)
		reject('&import "a.xlls" { %FILE }\n&include "child.xlls"\n', "missing_import", child)
		error = inspect("--usage", status=1)["diagnostics"][0]
		if error["code"] != "missing_import" or Path(error["location"]["path"]) != child:
			# A type selection in the root cannot repair an unqualified child use.
			sys.exit(f"native_opaque_types: wrong requester {error}")
		right.write_text(taker.replace("%FILE", "%DIR"))
		reject(both + body, "argument_type_mismatch")
		for concrete in ("type { i8 }", "&type { n: i8 }"):
			right.write_text(taker.replace("type opaque", concrete))
			reject(both, "duplicate_type_definition", right)
		right.write_text(taker + layout)
		error = reject(both, "duplicate_type_definition", right)
		related = error["related"]["location"]
		if Path(related["path"]) != right or related["line"] != 1 or error["location"]["line"] != 3:
			# The first provider must never mask a duplicate in the second.
			sys.exit(f"native_opaque_types: wrong duplicate spans {error}")
		root.write_text(layout * 2)
		if subprocess.check_output([driver, "expand", root], env=env, timeout=15) != root.read_bytes():
			# Standalone raw IR retains LLVM's own validation.
			sys.exit("native_opaque_types: standalone IR changed")


def native_imports():
	"""Check file-local imports and pass-one discovery outside the repository cwd."""
	driver = (build / "xllc").resolve()
	headers = Path("bindings").resolve()
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	link = clang + shlex.split(os.environ.get("LDFLAGS", ""))
	env = dict(os.environ)
	env.pop("XLLC_BINDINGS_DIR", None)
	configured = dict(env, XLLC_BINDINGS_DIR=str(headers))
	with tempfile.TemporaryDirectory(dir=build, prefix="imports ") as folder:
		work = Path(folder).resolve()
		sub = work / "child"
		sub.mkdir()
		root = work / "main.xlls"
		child = sub / "request.xlls"
		user = sub / "user api.xlls"
		user.write_text('declare void @"free"(ptr)\n')
		root.write_text('&include "child/request.xlls"\n')
		ordinary = (
			'; ignored::@comment\n@text = constant [11 x i8] c"ignored::@x"\n'
			'declare void @libc.free()\ndeclare void @"ignored::quoted"()\n'
		)
		source = (
			'@release = internal constant ptr libc::@free\n'
			'declare void @header() prefix ptr libc::@strlen\n'
			'define ptr @allocate() {\n  %p = call ptr mem::@malloc(i64 1)\n  ret ptr %p\n}\n'
			+ ordinary + '&import <stdlib.h> as libc\n&import <stdlib.h> as libc\n'
			'&import "user api.xlls" as libc\n&import <string.h> as libc\n&import <stdlib.h> as mem\n'
		)
		child.write_text(source)

		def inspect_file(status, environment=configured):
			"""Run from a directory that contains neither the user nor shipped provider."""
			return report(subprocess.run([driver, "inspect", root, "--json"], cwd=work, env=environment,
				capture_output=True, timeout=15), status)

		doc = inspect_file(0)
		if [item["name"] for item in doc["declarations"]] != ["@release", "@header", "@allocate", "@text", "@libc.free", '@"ignored::quoted"', "@free", "@strlen", "@malloc"]:
			# Only selected physical names follow the ordinary declarations.
			sys.exit(f"native_imports: unexpected declarations {doc}")
		for label, compiler in (("bootstrap", [sys.executable, bootstrap]), ("native", [driver])):
			# Check resolved matches through internal records rather than extending inspect.
			bc = work / (label + ".bc")
			app = work / label
			subprocess.run([*compiler, "build", "tests/native/imports.xlls", "-o", bc], check=True, timeout=30)
			subprocess.run([*link, bc, "-o", app], check=True, timeout=30)
			subprocess.run([app, root, str(headers) + "/"], check=True, cwd=work, env=env, timeout=15)
		result = subprocess.run([driver, "expand", root], cwd=work, env=configured, capture_output=True, check=True, timeout=15)
		if b"prefix ptr @strlen" not in result.stdout or ordinary.encode() not in result.stdout:
			# Header references change while quoted and dotted native spellings survive.
			sys.exit(f"native_imports: unexpected expansion {result}")
		for environment in (dict(env, XLLC_BINDINGS_DIR=""), dict(env, XLLC_BINDINGS_DIR="relative")):
			# Empty and cwd-relative overrides both need a located correction.
			error = inspect_file(1, environment)["diagnostics"][0]
			if error["code"] != "missing_bindings_directory" or "XLLC_BINDINGS_DIR" not in error["help"]:
				# The remedy must identify the development configuration.
				sys.exit(f"native_imports: provider configuration {error}")
		child.write_text(ordinary + '&import "user api.xlls" as local\n@p = constant ptr local::@free\n')
		inspect_file(0, env)
		inspect_file(0, dict(env, XLLC_BINDINGS_DIR="relative"))
		for text, code, token in (
			('&import <stdlib.h> libc', "invalid_import", "&import <stdlib.h> libc"),
			('&import <stdlib.h> as bad.name', "invalid_import", "&import <stdlib.h> as bad.name"),
			('&import <stdlib.h> { , @free }', "missing_list_element", ","),
			('&import <stdlib.h> { @free,, @malloc }', "missing_list_element", ","),
			('&import <stdlib.h> {} as libc', "invalid_import", "&import <stdlib.h> {} as libc"),
			('&import <stdlib.h> {}\n@p = constant ptr libc::@free', "unknown_import_namespace", "libc::@free"),
			('define void @f() {\n&import <stdlib.h> as libc\n}', "invalid_import", "&import"),
			('@p = constant ptr @libc::free', "invalid_qualified_name", "@libc::free"),
			('@p = constant ptr libc::free', "invalid_qualified_name", "libc::free"),
			('@p = constant ptr bad.name::@free', "invalid_qualified_name", "bad.name::@free"),
			('declare void @f(lexer::%Token)', "unknown_import_namespace", "lexer::%Token"),
			('@p = constant ptr lexer::&Token::Id', "unknown_import_namespace", "lexer::&Token::Id"),
			('@p = constant ptr libc::@', "invalid_qualified_name", "libc::@"),
			('@p = constant ptr libc::@bad.name', "unknown_import_namespace", "libc::@bad.name"),
			('define void @f() {\ncall void other::@free()\n}', "unknown_import_namespace", "other::@free"),
			('&import <stdlib.h> as libc\n@p = constant ptr libc::@Free', "missing_import_export", "libc::@Free"),
		):
			# Only the offending directive or qualified spelling belongs to the primary range.
			child.write_text(text + "\n")
			error = inspect_file(1)["diagnostics"][0]
			location = error["location"]
			if error["code"] != code or location["path"] != str(child) or selected(child.read_bytes(), location) != token:
				# Physical origins must survive inclusion and deferred lookup.
				sys.exit(f"native_imports: expected {code} at {token}, got {error}")
		for declaration in ('declare void @other(ptr)\n&export @other as @free', 'declare i32 @free(ptr)'):
			# A different symbol or an incompatible prototype makes the use ambiguous.
			user.write_text(declaration + "\n")
			child.write_text('@p = constant ptr api::@free\n&import <stdlib.h> as api\n&import "user api.xlls" as api\n')
			errors = inspect_file(1)["diagnostics"]
			if ([item["related"]["location"]["line"] for item in errors] != [2, 3] or
					any(item["code"] != "ambiguous_import" or selected(child.read_bytes(), item["location"]) != "api::@free" for item in errors)):
				# Both registrations must be locatable from the conflicting use.
				sys.exit(f"native_imports: ambiguity {errors}")
		sibling = sub / "sibling.xlls"
		use = "@callback = constant ptr api::@free\n"
		registration = "&import <stdlib.h> as api\n"
		for owner, consumer in ((child, sibling), (root, child), (child, root)):
			# A namespace never crosses a sibling, child or parent boundary.
			root.write_text('&include "child/request.xlls"\n&include "child/sibling.xlls"\n')
			child.write_text("")
			sibling.write_text("")
			owner.write_text(owner.read_text() + registration)
			consumer.write_text(consumer.read_text() + use)
			error = inspect_file(1)["diagnostics"][0]
			if error["code"] != "unknown_import_namespace" or error["location"]["path"] != str(consumer):
				# The error belongs to the physical consumer.
				sys.exit(f"native_imports: namespace leaked {error}")


def native_provider():
	"""Compare one leaf through the production disk loader and a fixture-only byte provider."""
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	link = clang + shlex.split(os.environ.get("LDFLAGS", ""))
	with tempfile.TemporaryDirectory(dir=build, prefix="provider ") as folder:
		work = Path(folder).resolve()
		native = work / "tests/native"
		headers = work / "bindings"
		native.mkdir(parents=True)
		headers.mkdir(parents=True)
		# Keep relative paths intact while mutating only the private payload.
		(work / "src").symlink_to(Path("src").resolve())
		for name in ("provider_disk", "provider_embedded", "provider_probe"):
			# Both builds must use the same selection and rendering code.
			shutil.copy(Path("tests/native") / (name + ".xlls"), native)
		leaf = headers / "stdlib.xlls"
		shutil.copy("bindings/stdlib.xlls", leaf)
		directory = str(headers) + "/"
		target = f"stdlib.h v1 {sys.platform}64".encode()

		# Both probes now compile the real loader with its generated static inventory.
		generated = [str((build / path).resolve()) for path in runpy.run_path("tools/bindings.py")["inventory"]().values()]

		def compile_probe(kind):
			"""Check compiler-build inputs before linking each optimized test binary."""
			bc = work / (kind + ".bc")
			app = work / kind
			report = work / "build.json"
			deps = work / "build.d"
			subprocess.run([build / "xllc", "build", native / f"provider_{kind}.xlls", "-o", bc,
				"--report", report, "--depfile", deps], check=True, timeout=30)
			items = json.loads(report.read_bytes(), object_pairs_hook=unique)["inputs"]
			assets = [item["path"] for item in items if item.get("embedded")]
			expected = [str(leaf)] if kind == "embedded" else []
			payloads = [item["path"] for item in items if item["path"] == str(leaf)]
			# Imported compiler sources also have a catalogue role. The runtime
			# binding must remain an opaque asset, never a compiled catalogue.
			catalogues = [item["path"] for item in items if item.get("catalogue")
				and ("source" not in item or item.get("embedded") or not item["path"].endswith(".xlls"))]
			if (assets != generated + expected or payloads != expected or catalogues
					or (str(leaf).replace(" ", "\\ ") in deps.read_text()) != bool(expected)):
				# The bundle is an opaque asset during compilation, parsed only at lookup.
				sys.exit(f"native_provider: unexpected build inventory {assets} {payloads} {catalogues} {deps.read_text()}")
			subprocess.run([*link, "-O2", bc, "-o", app], check=True, timeout=60)
			return app

		def lookup(app, path, key, *args, status=0):
			"""Run from an unrelated directory so missing assets cannot resolve by accident."""
			result = subprocess.run([app, path, key, *args], cwd=work, capture_output=True, timeout=20)
			if result.returncode != status:
				# Include parser diagnostics when a provider fails unexpectedly.
				sys.exit(f"native_provider: unexpected lookup {result}")
			return result

		disk = compile_probe("disk")
		bundle = compile_probe("embedded")
		for key, decl in (("@malloc", b"declare ptr @malloc(i64)"), ("@free", b"declare void @free(ptr)")):
			# Exercise the disk override too, keeping the disk loader live in both executables.
			for app, path in ((disk, directory), (bundle, ""), (bundle, directory)):
				# Only runtime disk loads should report a consumer file.
				meta = target + (b" " + os.fsencode(leaf) if path else b"")
				result = lookup(app, path, key)
				if result.stdout != meta + b"\n" + decl or result.stderr:
					# Compare the entire selected span, excluding every unrequested declaration.
					sys.exit(f"native_provider: wrong selection {result}")
		if os.environ.get("XLLC_PROVIDER_BENCH"):
			# Keep machine-dependent timings informational and outside ordinary CI.
			from statistics import median
			from time import perf_counter_ns
			for app, path in ((disk, directory), (bundle, "")):
				# Warm up the binary and filesystem before measuring fresh contexts.
				lookup(app, path, "@malloc", "batch")
				samples = []
				for _ in range(11):
					# One process per thousand parses amortizes launch and output costs.
					start = perf_counter_ns()
					lookup(app, path, "@malloc", "batch")
					samples.append((perf_counter_ns() - start) / 1000)
				print(f"{app.name}: {app.stat().st_size} bytes, median {median(samples):.0f} ns/load")
		leaf.unlink()
		lookup(disk, directory, "@malloc", status=1)
		if lookup(bundle, "", "@malloc").stdout != target + b"\ndeclare ptr @malloc(i64)":
			# The embedded build must remain deployable without its original payload.
			sys.exit("native_provider: lost bundled bytes")
		leaf.write_bytes(b"; broken mapping\n&export @missing as @local\n")
		broken = compile_probe("embedded")
		for app, path, source in ((disk, directory, str(leaf)), (broken, "", "builtin/v1/stdlib.xlls")):
			# Rebuilding the bundle must expose the same location and parser error as disk.
			result = lookup(app, path, "@malloc", status=1)
			if result.stdout or os.fsencode(source + ":2:9") not in result.stderr or b"unknown_export" not in result.stderr:
				# Virtual source identities retain ordinary byte and line coordinates.
				sys.exit(f"native_provider: wrong diagnostic {result}")


def native_catalogue():
	"""Verify isolated disk catalogues with both bootstrap and native collection."""
	headers = str(Path("bindings").resolve()) + "/"
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	link = clang + shlex.split(os.environ.get("LDFLAGS", ""))
	with tempfile.TemporaryDirectory(dir=build, prefix="catalogue ") as folder:
		work = Path(folder).resolve()
		src = work / "sub"
		src.mkdir()
		# Resolve both header-first and path-first requests through canonical aliases.
		(src / "allocator.ll").symlink_to(Path(headers) / "stdlib.xlls")
		(src / "strings.ll").symlink_to(Path(headers) / "string.xlls")
		root = work / "root.xlls"
		root.write_text('&include "sub/request.xlls"\n')
		(src / "request.xlls").write_text('declare void @request()\n&include "../shared.ll"\n')
		(work / "shared.ll").write_text("declare void @shared()\n")
		(src / "b.xlls").write_text('&include "../shared.ll"\ndeclare i32 @factory()\n')
		catalogue = src / "a.xlls"
		valid = (
			'&export @factory as @create\n&export @factory as @create\n'
			'&include "b.xlls"\n&include "../shared.ll"\n&include "./a.xlls"\n'
			'declare void @"a.b"()\n&export @a.b as @safe\n'
			'declare void @"simple"()\ndeclare void @"\\65scaped"()\n'
			'declare void @"0"()\n&export @"0" as @zero\n'
			'declare void @left()\ndeclare void @right()\n'
			'&export @left as @right\n&export @right as @left\n'
		)
		for label, compiler in (("bootstrap", [sys.executable, bootstrap]), ("native", [build / "xllc"])):
			# Both front ends must preserve the catalogue implementation's source subset.
			bc = work / (label + ".bc")
			app = work / label
			subprocess.run([*compiler, "build", "tests/native/catalogue.xlls", "-o", bc], check=True, timeout=30)
			subprocess.run([*link, bc, "-o", app], check=True, timeout=30)
			catalogue.write_text(valid)
			subprocess.run([app, root, headers], check=True, timeout=10)
			for source, code, location, related in (
				("&export @missing as @local", "unknown_export", "1:9", None),
				("&export @x as @bad.name", "invalid_export", "1:1", None),
				("declare void @x()\n&export @x as @y\n&export @x as @z", "conflicting_export", "3:15", "2:15"),
				('declare void @x()\n&export @x as @shared\n&include "../shared.ll"', "duplicate_export", None, "2:15"),
				('declare void @"\\73imple"()\ndeclare void @x()\n&export @x as @simple', "duplicate_export", "3:15", "1:14"),
			):
				# Use fresh processes so each failure sees a new immutable snapshot.
				catalogue.write_text(source + "\n")
				result = subprocess.run([app, root, headers], capture_output=True, text=True, timeout=10)
				primary = f"{catalogue}:{location}" if location else f"{work / 'shared.ll'}:1:14"
				expected = [primary, f"error[{code}]"]
				if related:
					# Both competing spellings must remain locatable across files.
					expected.append(f"{catalogue}:{related}")
				if result.returncode != 1 or any(part not in result.stderr for part in expected):
					# A crash or incidental lookup failure must never satisfy a rejection.
					sys.exit(f"native_catalogue: {label} expected {expected} for {source!r}, got {result}")


def check_package_set(work, root, tools, info):
	"""Exercise the data-only set check using synthetic platform labels on one host."""
	import hashlib

	verify_set = runpy.run_path("tools/verify_package.py")["verify_set"]
	artifacts = work / "artifacts"
	version, revision = info["version"], info["revision"]

	def write(host, **changes):
		"""Recompute the digest even for mismatched payloads to isolate each check."""
		directory = artifacts / ("xllc-" + host)
		directory.mkdir(parents=True, exist_ok=True)
		(root / "manifest.json").write_text(json.dumps({**info, "platform": host, **changes}))
		name = f"xllc-{version}-{host}"
		archive = directory / (name + ".tar.gz")
		with archive.open("wb") as stream:
			# These archives exercise set membership only and are never executed.
			tools["write_archive"](root, stream, name)
		checksum = directory / (archive.name + ".sha256")
		checksum.write_text(f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n")
		return checksum

	def reject(reason):
		"""Require failure for the intended invariant rather than an incidental error."""
		try:
			verify_set(artifacts, version, revision)
		except ValueError as error:
			# A different diagnostic could hide a broken earlier fixture.
			if reason in str(error):
				return
			raise
		sys.exit(f"native_package: accepted invalid set, expected {reason}")

	write("linux-x86_64")
	write("linux-arm64")
	reject("each native platform")
	sidecar = write("darwin-arm64")
	verify_set(artifacts, version, revision)
	sidecar.write_text("bad checksum\n")
	reject("checksum mismatch")
	sidecar.unlink()
	reject("expected only")
	for mismatch in ({"revision": "0" * 40}, {"version": "0.0.0"}, {"platform": "linux-arm64"}):
		# Each member must identify the same checkout and its assigned host.
		write("darwin-arm64", **mismatch)
		reject("manifest mismatch")
	# Recomputed checksums must not hide a changed license or a legacy header tree.
	license_file = root / "LICENSE-MIT"
	license_file.write_bytes(b"stale license\n")
	write("darwin-arm64")
	reject("mismatched LICENSE-MIT")
	shutil.copyfile("LICENSE-MIT", license_file)
	header = root / "share/xllc/bindings/stdio.xlls"
	header.parent.mkdir(parents=True)
	header.write_bytes(b"stale binding\n")
	write("darwin-arm64")
	reject("invalid archive layout")


def native_package():
	"""Verify a native package independently of its temporary install prefix."""
	import hashlib
	import platform
	import tarfile

	tools = runpy.run_path("tools/package.py")
	for system, machine, expected in (
		("Linux", "x86_64", "linux-x86_64"),
		("Linux", "aarch64", "linux-arm64"),
		("Darwin", "arm64", "darwin-arm64"),
	):
		# Native runners and archive consumers share these exact platform names.
		if tools["platform_name"](system, machine) != expected:
			# Catch differences between uname and the Test matrix.
			sys.exit(f"native_package: unexpected platform for {system} {machine}")

	with tempfile.TemporaryDirectory(dir=build, prefix="package test ") as folder:
		work = Path(folder).resolve()
		archive = tools["package"](work)
		version = "0.0." + (build / "version.txt").read_text().strip()
		host = sys.platform + "-" + platform.machine().replace("aarch64", "arm64")
		name = f"xllc-{version}-{host}"
		digest = hashlib.sha256(archive.read_bytes()).hexdigest()
		checksum = work / (archive.name + ".sha256")
		if archive.name != name + ".tar.gz" or checksum.read_text() != f"{digest}  {archive.name}\n":
			# The sidecar must work from any directory containing the pair.
			sys.exit(f"native_package: incorrect name or checksum for {archive}")
		files = {"bin/xllc": build / "xllc", "README.md": Path("docs/distribution.md"),
			"LICENSE-MIT": Path("LICENSE-MIT"), "LICENSE-APACHE": Path("LICENSE-APACHE")}
		expected = sorted(f"{name}/{path}" for path in [*files, "manifest.json"])
		with tarfile.open(archive, "r:gz") as payload:
			# Require exactly the expected relative regular files before extracting.
			if sorted(payload.getnames()) != expected or not all(item.isfile() for item in payload):
				# Reject duplicates, links, staging names and unrelated checkout files.
				sys.exit(f"native_package: unexpected contents {payload.getnames()}")
			payload.extractall(work)
		root = work / name
		for relative, source in files.items():
			# Check the actual final compiler and unmodified distribution inputs.
			if (root / relative).read_bytes() != source.read_bytes():
				# A matching version alone cannot distinguish the two generations.
				sys.exit(f"native_package: wrong contents for {relative}")
		revision = version.split("-")[-1]
		if Path(".git").exists():
			# A Git checkout must retain the full revision for cross-host comparison.
			revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
		info = json.loads((root / "manifest.json").read_bytes())
		if info != {"version": version, "platform": host, "revision": revision}:
			# Only portable build identity belongs in the manifest.
			sys.exit(f"native_package: unexpected metadata {info}")
		actual = subprocess.check_output([root / "bin/xllc", "--version"], cwd=work, text=True, timeout=15)
		if actual != f"xllc {version}\n":
			# The extracted executable must run independently of the staging prefix.
			sys.exit(f"native_package: unexpected version {actual!r}")
		check_package_set(work, root, tools, info)


def fingerprint(data):
	"""Compute FNV-1a over the original binary contents, including zero bytes."""
	value = 14695981039346656037
	for byte in data:
		# Wrap at the same width as the native unsigned multiply.
		value = ((value ^ byte) * 1099511628211) & ((1 << 64) - 1)
	return f"{value:016x}"


def native_inspect_bindings():
	"""Check both inventories and byte-exact retrieval independently of LLVM and parsing."""
	driver = (build / "xllc").resolve()
	env = dict(os.environ, PATH="", LLVM_BIN="")
	env.pop("XLLC_BINDINGS_DIR", None)

	def run(*args, settings=env):
		"""Invoke the input-free form without any external tools available."""
		return subprocess.run([driver, "inspect", "--bindings", *args], env=settings, capture_output=True, timeout=15)

	def inventory(settings, provider, files):
		"""Require identical ordered metadata for text, JSON and single-key selection."""
		rows = []
		text = provider + "\n"
		for key, path in sorted(files.items()):
			# Embedded offsets refer to compacted bytes. Disk aliases retain canonical origins.
			origin = "builtin/" + key[:-2] + ".xlls" if provider == "embedded" else str(path.resolve())
			data = path.read_bytes()
			row = {"key": key, "bytes": len(data), "origin": origin}
			rows.append(row)
			line = f"{key}\t{len(data)}\t{origin}\n"
			text += line
			single = report(run(key, "--json", settings=settings), 0)
			if single["bindings"] != [row] or single["provider"] != provider:
				# Selection must never include a sibling.
				sys.exit(f"native_inspect_bindings: wrong selection {single}")
			for args, expected in (((key,), (provider + "\n" + line).encode()), ((key, "--source"), data)):
				# Raw mode must not add separators or even one trailing newline.
				result = run(*args, settings=settings)
				if result.returncode or result.stderr or result.stdout != expected:
					sys.exit(f"native_inspect_bindings: unexpected {args} output {result}")
		for _ in range(2):
			# Filesystem enumeration order must not affect either rendering.
			doc = report(run("--json", settings=settings), 0)
			listing = run(settings=settings)
			if (doc["bindings"] != rows or doc["provider"] != provider or listing.returncode or
					listing.stderr or listing.stdout != text.encode()):
				# Include the actual rows to diagnose ordering and path differences.
				sys.exit(f"native_inspect_bindings: wrong inventory {doc}, {listing}")

	headers = runpy.run_path("tools/bindings.py")["inventory"]()
	inventory(env, "embedded", {key: build / path for key, path in headers.items()})
	# Use an actual import site to locate a declaration in the compacted source.
	probe = Path("tests/native/c_bindings.xlls")
	doc = report(subprocess.run([driver, "inspect", probe, "--json"], env=env, capture_output=True, timeout=15), 0)
	row = next(item for item in doc["declarations"] if item["name"] == "@strlen")
	raw = run("string.h", "--source").stdout
	if doc["sources"][row["source"]] != "builtin/string.xlls" or selected(raw, row, "name_range") != "@strlen":
		# Offsets in maintained headers include comments absent from the embedded source.
		sys.exit("native_inspect_bindings: wrong embedded declaration range")
	for args in (("--source",), ("stdio.h", "time.h"), ("--source", "--json"), ("stdio.h", "--json", "--source")):
		# Invalid combinations cannot publish raw source bytes.
		result = run(*args)
		if args[-1] == "--json":
			# A final JSON flag requests the usual structured usage error.
			if report(result, 2)["diagnostics"][0]["code"] != "unexpected_arguments":
				sys.exit(f"native_inspect_bindings: wrong usage error {args}")
		elif result.returncode != 2 or b"unexpected_arguments" not in result.stderr or result.stdout:
			# Human usage diagnostics belong exclusively on stderr.
			sys.exit(f"native_inspect_bindings: accepted {args}")
	with tempfile.TemporaryDirectory(dir=build, prefix="headers ") as folder:
		work = Path(folder).resolve()
		root = work / "override"
		root.mkdir()
		disk = dict(env, XLLC_BINDINGS_DIR=str(root))
		inventory(disk, "disk", {})
		(root / "sys").mkdir()
		(root / "sys/back").symlink_to(root, target_is_directory=True)
		# A directory link with a header suffix must not hide valid sibling files.
		(root / "dir.xlls").symlink_to(".", target_is_directory=True)
		(root / "bad.name.xlls").touch()
		(root / "ignored.txt").touch()
		(root / "z.xlls").write_bytes(b"bad\x00bytes")
		(root / "sys/custom.xlls").write_bytes(b"; test\r\n&export @missing as @api\n")
		(root / "--empty.xlls").touch()
		(root / "alias.xlls").symlink_to(root / "z.xlls")
		files = {name + ".h": root / (name + ".xlls") for name in ("z", "sys/custom", "--empty", "alias")}
		inventory(disk, "disk", files)
		# A selected source must not open even an unreadable sibling.
		(root / "broken.xlls").symlink_to(root / "absent")
		result = run("z.h", "--source", settings=disk)
		if result.returncode or result.stderr or result.stdout != (root / "z.xlls").read_bytes():
			# Fetching a valid key is independent of directory traversal.
			sys.exit("native_inspect_bindings: selected source depends on other headers")
		main = work / "main.xlls"
		main.write_text("&import <sys/custom.h> as api\n")
		doc = report(subprocess.run([driver, "inspect", main, "--json"], env=disk, capture_output=True, timeout=15), 1)
		error = doc["diagnostics"][0]
		raw = run("sys/custom.h", "--source", settings=disk).stdout
		if error["code"] != "unknown_export" or selected(raw, error["location"]) != "@missing":
			# The diagnostic points into the authored bytes, including CRLF and comments.
			sys.exit(f"native_inspect_bindings: wrong source range {error}")
		for settings, key, code in ((env, "missing.h", "unknown_header"), (disk, "../sys.h", "unknown_header"),
				(disk, "stdio.h", "unreadable_source"), (dict(env, XLLC_BINDINGS_DIR=""), "stdio.h", "missing_bindings_directory"),
				(dict(env, XLLC_BINDINGS_DIR="relative"), "stdio.h", "missing_bindings_directory")):
			# All failures are unlocated. No header was imported by a source file.
			error = report(run(key, "--json", settings=settings), 1)["diagnostics"][0]
			failure = run(key, "--source", settings=settings)
			if (error["code"] != code or "location" in error or failure.returncode != 1 or
					failure.stdout or code.encode() not in failure.stderr):
				# Never fall through to a builtin or emit a partial payload.
				sys.exit(f"native_inspect_bindings: wrong diagnostic {error} {failure}")


def native_embedded_bindings():
	"""Check lazy loading, compacted origins and source-only dependencies."""
	driver = (build / "xllc").resolve()
	env = os.environ.copy()
	env.pop("XLLC_BINDINGS_DIR", None)
	override = Path("bindings").resolve()
	version = subprocess.check_output([driver, "--version"], env=env, text=True).split()[1]
	with tempfile.TemporaryDirectory(dir=build) as folder:
		work = Path(folder).resolve()
		main = work / "main.xlls"
		quoted = work / "builtin/stdlib.xlls"
		quoted.parent.mkdir()
		quoted.write_text("declare void @local()\n")
		main.write_text('&import <stdlib.h> { @malloc }\n&import <sys/wait.h> as unused\n'
			'&import <stdlib.h> as mem\n&import "builtin/stdlib.xlls" { @local }\n'
			'@release = global ptr mem::@free\n')
		doc = report(subprocess.run([driver, "inspect", main, "--json"], env=env, capture_output=True, timeout=15), 0)
		virtual = ["builtin/stdlib.xlls", "builtin/sys/wait.xlls"]
		if (doc["sources"] != [str(main), *virtual, str(quoted)] or
				[row["provider_source"] for row in doc["imports"]] != [1, 2, 1, 3]):
			# One cache entry can serve multiple directives without hiding a disk namesake.
			sys.exit(f"native_embedded_bindings: unexpected source graph {doc}")
		functions = [row for row in doc["declarations"] if row["kind"] == "function"]
		if sorted(row["name"] for row in functions) != ["@free", "@local", "@malloc"]:
			# Explicit imports activate unused declarations, idle namespaces do not.
			sys.exit(f"native_embedded_bindings: wrong activation {functions}")
		for row in functions:
			# The original physical name must be selectable from the compacted source.
			data = quoted if row["source"] == 3 else build / "bindings/stdlib.xlls"
			if selected(data.read_bytes(), row, "name_range") != row["name"]:
				# Virtual ranges must index the selected file without a header prefix.
				sys.exit(f"native_embedded_bindings: misplaced declaration {row}")

		for disk in (False, True):
			# Rebuild the same consumer with each provider and compare input inventories.
			settings = dict(env, XLLC_BINDINGS_DIR=str(override)) if disk else env
			subprocess.run([driver, "build", main, "-o", "main.bc", "--depfile", "main.d", "--report", "main.json"],
				cwd=work, env=settings, check=True, timeout=30)
			items = json.loads((work / "main.json").read_bytes())["inputs"]
			paths = [override / "stdlib.xlls", override / "sys/wait.xlls"] if disk else []
			expected = [str(path).replace(" ", "\\ ") for path in [main, *paths, quoted]]
			rule = "main.bc: " + " ".join(expected) + "\n" + "".join(path + ":\n" for path in expected[1:])
			if (work / "main.d").read_text() != rule:
				# Check both prerequisites and fallback targets, including the later quoted file.
				sys.exit(f"native_embedded_bindings: wrong depfile {(work / 'main.d').read_text()}")
			names = [str(main), *(list(map(str, paths)) if disk else virtual), str(quoted)]
			if [item["path"] for item in items] != names:
				# Quoted sources retain their absolute spelling under both providers.
				sys.exit(f"native_embedded_bindings: wrong provider {items}")
			for item in items:
				# Disk catalogue and ordinary source inputs retain their original semantics.
				if item["path"] not in virtual:
					if "provider" in item or "compiler_version" in item:
						# Compiler version metadata describes only borrowed inputs.
						sys.exit(f"native_embedded_bindings: builtin provenance on disk {item}")
					continue
				raw = (build / "bindings" / item["path"].split("/", 1)[1]).read_bytes()
				if (item["provider"] != "embedded" or item["compiler_version"] != version or
						not item["catalogue"] or item["hash"] != fingerprint(raw) or item["bytes"] != len(raw)):
					# Hash the exact compacted bytes used by this compiler.
					sys.exit(f"native_embedded_bindings: wrong provenance {item}")

		for request, code in (("<unknown.h> as unused", "unknown_header"),
				("<stdlib.h> as libc\n@p = global ptr libc::@missing", "missing_import_export")):
			# A missing provider and a missing export require distinct diagnostics.
			main.write_text("&import " + request + "\n")
			error = report(subprocess.run([driver, "inspect", main, "--json"], env=env, capture_output=True, timeout=15), 1)
			if error["diagnostics"][0]["code"] != code:
				# Reject a generic parse error at the import site.
				sys.exit(f"native_embedded_bindings: expected {code}, got {error}")


def native_installed_bindings():
	"""Relocate a staged compiler and link a consumer outside the source tree."""
	env = dict(os.environ)
	env.pop("XLLC_BINDINGS_DIR", None)
	if sys.platform == "darwin":
		# Use the host SDK even when Make supplied it only in LDFLAGS.
		env["SDKROOT"] = env.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
	with tempfile.TemporaryDirectory(prefix="xllc external ") as folder:
		work = Path(folder).resolve()
		if Path.cwd().resolve() in work.parents:
			# A checkout-local temporary directory cannot establish relocation.
			sys.exit("native_installed_bindings: choose a temporary directory outside the checkout")
		stage = work / "staging"
		# Reuse the driver under test without rebuilding a parallel Make target.
		subprocess.run(["make", "-o", "build/xllc", "install", f"DESTDIR={stage}", "PREFIX=/opt/xllc"],
			check=True, capture_output=True, timeout=30)
		installed = stage / "opt/xllc/bin/xllc"
		files = [path for path in stage.rglob("*") if path.is_file() or path.is_symlink()]
		if files != [installed] or installed.is_symlink():
			# Installation must honor both prefix settings and stage a single real file.
			sys.exit(f"unexpected installed files: {files}")
		driver = work / "relocated compiler/bin/xllc"
		driver.parent.mkdir(parents=True)
		# The consumer has only the copied executable and the external toolchain.
		shutil.copy2(installed, driver)
		cwd = work / "unrelated"
		cwd.mkdir()
		source = work / "consumer.xlls"
		source.write_text('&import <stdlib.h> { @exit }\n&import <string.h> as text\n&import <stdio.h> as io\n'
			'@msg = private constant [4 x i8] c"ok\\0A\\00"\n'
			'; Exercise normal exit after buffered output.\ndefine i32 @main() {\n'
			' %size = text::@strlen(@msg)\n %written = call i32 (ptr, ...) io::@printf(ptr @msg)\n'
			' %code = trunc i64 %size to i32\n @exit(%code)\n unreachable\n}\n')

		def inspect_binding(status, **settings):
			"""Resolve the same consumer with an isolated environment."""
			return report(subprocess.run([driver, "inspect", source, "--json"], cwd=cwd,
				env={**env, **settings}, capture_output=True, timeout=15), status)

		doc = inspect_binding(0)
		if doc["sources"] != [str(source), "builtin/stdlib.xlls", "builtin/string.xlls", "builtin/stdio.xlls"]:
			# A lone executable resolves only its requested builtins.
			sys.exit(f"unexpected installed sources: {doc['sources']}")
		# Supply a separate development tree only after verifying embedded origins.
		headers = work / "override"
		shutil.copytree("bindings", headers)
		override = dict(env, XLLC_BINDINGS_DIR=str(headers))
		expected = [str(source), *(str(headers / name) for name in ("stdlib.xlls", "string.xlls", "stdio.xlls"))]
		if inspect_binding(0, XLLC_BINDINGS_DIR=str(headers))["sources"] != expected:
			# Every requested header must come from the absolute override.
			sys.exit("installed compiler ignored the bindings override")
		for name, settings in (("embedded", env), ("disk", override)):
			# Separate outputs prevent one successful build from masking the other.
			app = work / name
			subprocess.run([driver, "build", source, "--emit=exe", "-o", app], cwd=cwd, env=settings, check=True, timeout=30)
			result = subprocess.run([app], cwd=cwd, capture_output=True, timeout=15)
			if result.returncode != 3 or result.stdout != b"ok\n" or result.stderr:
				# The status comes from strlen and exit must flush the printf stream.
				sys.exit(f"unexpected {name} consumer result: {result}")
		# Simulate an upgrade that left a stale sibling tree under the old prefix.
		legacy = driver.parent.parent / "share/xllc/bindings"
		legacy.mkdir(parents=True)
		(legacy / "stdlib.xlls").write_text("invalid legacy header\n")
		if inspect_binding(0)["sources"] != doc["sources"]:
			# A nearby tree must never implicitly replace the embedded provider.
			sys.exit("installed compiler discovered legacy sibling bindings")
		for value in ("", "relative"):
			# Invalid explicit settings never fall through to a working installation.
			error = inspect_binding(1, XLLC_BINDINGS_DIR=value)["diagnostics"][0]
			if error["code"] != "missing_bindings_directory":
				# Diagnose the directory before resolving a header.
				sys.exit(f"invalid bindings override accepted: {error}")
		# A valid installation must not rescue a missing override file.
		empty = work / "empty"
		empty.mkdir()
		error = inspect_binding(1, XLLC_BINDINGS_DIR=str(empty))["diagnostics"][0]
		if error["code"] != "unreadable_source" or error["data"]["path"] != str(empty / "stdlib.xlls"):
			# Report the exact absolute directory selected by the caller.
			sys.exit(f"unexpected override fallback: {error}")
		# A cwd copy cannot rescue a missing file in an explicit disk provider.
		shutil.copytree(headers, cwd / "bindings")
		leaf = headers / "stdlib.xlls"
		leaf.rename(cwd / "stdlib.xlls")
		error = inspect_binding(1, XLLC_BINDINGS_DIR=str(headers))["diagnostics"][0]
		if (error["code"] != "unreadable_source" or error["data"]["path"] != str(leaf)
				or error["location"]["line"] != 1):
			# Missing override files must identify the actual path and requesting directive.
			sys.exit(f"unexpected missing binding diagnostic: {error}")


def native_c_bindings():
	"""Check both inventories against the compiler ABI and exercise host imports."""
	inventory = runpy.run_path("tools/bindings.py")["inventory"]
	headers = inventory()
	select = runpy.run_path(bootstrap)["selected_ranges"]
	driver = build / "xllc"
	env = dict(os.environ, XLLC_BINDINGS_DIR=str(Path("bindings").resolve()))
	link = shlex.split(os.environ.get("CLANG") or str(llvm / "clang")) + shlex.split(os.environ.get("LDFLAGS", ""))
	# Keep the C9 baseline and directory stream extensions independent of the maintained headers.
	common = {
		"declare ptr @opendir(ptr)", "declare ptr(i8) @readdir(ptr)", "declare i32 @closedir(ptr)",
		"declare i32 @access(ptr, i32)",
		"declare i32 @clock_gettime(i32, ptr)",
		"declare i32 @close(i32)",
		"declare i32 @dprintf(i32, ptr, ...)",
		"declare i32 @dup2(i32, i32)",
		"declare i32 @execvp(ptr, ptr)",
		"declare i32 @fclose(ptr(%FILE))",
		"declare i32 @fcntl(i32, i32, ...)",
		"declare i32 @ferror(ptr(%FILE))",
		"declare i32 @fflush(ptr(%FILE))",
		"declare i32 @fileno(ptr(%FILE))",
		"declare i32 @fork()",
		"declare i32 @fseek(ptr(%FILE), i64, i32)",
		"declare i32 @fsync(i32)",
		"declare i32 @link(ptr, ptr)",
		"declare i32 @mkstemp(ptr)",
		"declare i32 @puts(ptr)",
		"declare i32 @rename(ptr, ptr)",
		"declare i32 @rmdir(ptr)",
		"declare i32 @strcmp(ptr, ptr)",
		"declare i32 @unlink(ptr)",
		"declare i32 @waitpid(i32, ptr, i32)",
		"declare i64 @fread(ptr, i64, i64, ptr(%FILE))",
		"declare i64 @fwrite(ptr, i64, i64, ptr(%FILE))",
		"declare i64 @lseek(i32, i64, i32)",
		"declare i64 @readlink(ptr, ptr, i64)",
		"declare i64 @strlen(ptr)",
		"declare i64 @write(i32, ptr, i64)",
		"declare ptr @calloc(i64, i64)",
		"declare ptr(%FILE) @fopen(ptr, ptr)",
		"declare ptr @memcpy(ptr, ptr, i64)",
		"declare ptr @memmove(ptr, ptr(&const), i64)",
		"declare ptr @memset(ptr, i32, i64)",
		"declare i32 @memcmp(ptr(&const), ptr(&const), i64)",
		"declare ptr(&const) @memchr(ptr(&const), i32, i64)",
		"declare ptr @mkdtemp(ptr)",
		"declare ptr @realloc(ptr, i64)",
		"declare ptr @realpath(ptr, ptr)",
		"declare ptr(%FILE) @tmpfile()",
		"declare ptr(i8) @getenv(ptr)",
		"declare void @_exit(i32) noreturn",
		"declare void @free(ptr)",
		"declare ptr @malloc(i64)", "declare void @exit(i32)", "declare i32 @printf(ptr, ...)",
	}
	for host in ("darwin", "linux"):
		# Each host has a distinct errno accessor and scanner ABI.
		if host == "darwin":
			# Retain the C9 dyld surface after retiring executable-relative lookup.
			expected = common | {"declare ptr(i32) @__error()", "declare i32 @sscanf(ptr, ptr, ...)",
				"declare i32 @_NSGetExecutablePath(ptr, ptr(i32))"}
		else:
			# glibc maps the public scanner spelling to its ISO C99 symbol.
			expected = common | {"declare ptr(i32) @__errno_location()", "declare i32 @__isoc99_sscanf(ptr, ptr, ...)"}
		origins = {}
		requests = []
		skips = []
		for index, (key, source) in enumerate(headers.items()):
			# Reuse the bootstrap selector without opening dependencies on the other host.
			data = source.read_bytes()
			body = b"".join(data[a:b] for a, b in select(data, source, host)).decode()
			# Audit only active omission comments, retaining the header and reason.
			skips.extend((key, name, reason) for name, reason in re.findall(r"; @skip (\w+) — (.+)", body))
			aliases = dict(re.findall(r"&export (@\w+) as (@\w+)", body))
			requests.append(f"&import <{key}> as h{index}")
			for line in map(str.strip, body.splitlines()):
				# The public spelling may differ from the physical declaration.
				if not line.startswith("declare "):
					continue
				name = re.search(r"@\w+", line)[0]
				origins[line] = source.resolve()
				requests.append(f"@ref{len(requests)} = constant ptr h{index}::{aliases.get(name, name)}")
		if len(skips) != (5 if host == "darwin" else 7):
			# Host-specific omissions must remain inside their corresponding guards.
			sys.exit(f"native_c_bindings: {host} omissions {skips}")
		if set(origins) != expected or len(expected) != (51 if host == "darwin" else 50):
			# A symbol count alone misses changes in parameter types and varargs.
			sys.exit(f"native_c_bindings: {host} ABI difference {set(origins) ^ expected}")
		if host != sys.platform:
			# Only the native inventory can be linked on this runner.
			continue
		with tempfile.TemporaryDirectory(dir=build, prefix="C bindings ") as folder:
			work = Path(folder)
			all_headers = work / "all.xlls"
			all_headers.write_text("\n".join(requests) + "\n")
			doc = json.loads(subprocess.check_output([driver, "inspect", all_headers, "--json"], env=env))
			actual = {}
			for item in doc["declarations"]:
				# Check original physical spans for every activated function.
				if item["kind"] == "function":
					source = Path(doc["sources"][item["source"]])
					actual[selected(source.read_bytes(), item)] = source
			if actual != origins:
				# Missing or misplaced functions indicate a provider or alias mismatch.
				sys.exit(f"native_c_bindings: wrong host declarations {actual.items() ^ origins.items()}")
			expanded = subprocess.check_output([driver, "expand", all_headers], env=env, timeout=30).decode()
			streams = {line.replace("ptr(%FILE)", "ptr") for line in common if "ptr(%FILE)" in line}
			if len(streams) != 9 or not streams.issubset(expanded.splitlines()):
				# The nine source annotations must erase to their original LLVM signatures.
				sys.exit(f"native_c_bindings: changed stream ABI {streams.difference(expanded.splitlines())}")
			bad = work / "protected-match.xlls"
			bad.write_text('&import <string.h> { @memchr, @memset }\n'
				'define void @bad(ptr(&const) %p) {\n %hit = @memchr(%p, 0, 1)\n @memset(%hit, 1, 1)\n &ret\n}\n')
			result = subprocess.run([driver, "check", bad, "--json"], env=env, capture_output=True, timeout=15)
			if report(result, 1)["diagnostics"][0]["code"] != "argument_type_mismatch":
				# A match must never grant mutable access to protected bytes.
				sys.exit("native_c_bindings: writable search result")
			bad = work / "wrong-handle.xlls"
			bad.write_text('&import <stdio.h> { @fclose }\n%Other = type opaque\n'
				'define i32 @bad(ptr(%Other) %p) { &ret @fclose(%p) }\n')
			result = subprocess.run([driver, "check", bad, "--json"], env=env, capture_output=True, timeout=15)
			error = report(result, 1)["diagnostics"][0]
			if error["code"] != "argument_type_mismatch" or "ptr(%FILE)" not in error["message"]:
				# The physical pointer ABI must not erase a known handle mismatch.
				sys.exit(f"native_c_bindings: wrong stream diagnostic {error}")
			subprocess.run([driver, "build", all_headers, "-o", work / "all.bc"], env=env, check=True, timeout=30)
			embedded = env.copy()
			embedded.pop("XLLC_BINDINGS_DIR")
			subprocess.run([driver, "build", all_headers, "-o", work / "embedded.bc"], env=embedded, check=True, timeout=30)
			if (work / "embedded.bc").read_bytes() != (work / "all.bc").read_bytes():
				# Every physical function must lower identically with either provider.
				sys.exit("native_c_bindings: embedded and disk function inventories differ")
			invalid = work / "bad.name.xlls"
			invalid.touch()
			try:
				# The inventory must reject sources the disk loader cannot address.
				inventory(work)
			except ValueError as error:
				# A missing directory would not exercise the component grammar.
				if "invalid binding path" not in str(error):
					raise
			else:
				# A silently ignored file would drop part of the maintained surface.
				sys.exit("native_c_bindings: accepted invalid binding filename")
			for key in ("/stdlib.h", "../stdlib.h", "sys//wait.h", "sys/./wait.h", "sys/.h", "bad.h.h", "bad$.h"):
				# Invalid keys must fail before trying the disk provider.
				all_headers.write_text(f"&import <{key}> as invalid\n")
				result = subprocess.run([driver, "inspect", all_headers, "--json"], capture_output=True, env=env, timeout=15)
				if report(result, 1)["diagnostics"][0]["code"] != "unknown_header":
					# A missing file error would still imply an attempted lookup.
					sys.exit(f"native_c_bindings: invalid header reached disk: {key}")
			probe = Path("tests/native/c_bindings.xlls")
			bitcode = work / "probe.bc"
			app = work / "probe"
			subprocess.run([driver, "build", probe, "-o", bitcode], env=env, check=True, timeout=30)
			subprocess.run([driver, "build", probe, "-o", work / "builtin.bc"], env=embedded, check=True, timeout=30)
			if bitcode.read_bytes() != (work / "builtin.bc").read_bytes():
				# Compare the active aliases, layouts and constants before linking.
				sys.exit("native_c_bindings: embedded and disk consumer bitcode differs")
			# Link every physical reference, including the ones the runtime probe does not call.
			subprocess.run([*link, bitcode, work / "all.bc", "-o", app], check=True, timeout=30)
			result = subprocess.run([app], capture_output=True, timeout=10)
			if result.returncode or result.stdout != b"42\n" or result.stderr:
				# A correct exit alone cannot demonstrate that the variadic conversion worked.
				sys.exit(f"native_c_bindings: host calls failed: {result}")


def native_edges():
	"""Compare physical directive ranges in discovery and both inspection formats."""
	helper = build / "native_edges.bc"
	subprocess.run([compiler, "build", "tests/native/native_edges.xlls", "-o", helper], check=True)
	with tempfile.TemporaryDirectory(dir=build) as directory:
		base = Path(directory)
		(base / "sub").mkdir()
		(base / "asset").write_bytes(b'\0\xff&include "missing"')
		files = [base / name for name in ("root.xlls", "sub/peer.xlls", "a.xlls", "sub/common.ll", "leaf.ll", "stdlib.xlls")]
		other = {"darwin": "linux", "linux": "darwin"}[sys.platform]
		active = f'&cfg(os="{sys.platform}") &include "sub/peer.xlls"'
		repeat = '&include "./sub/peer.xlls"'
		first = '&import "a.xlls" as a'
		alias = '&import "./a.xlls" as alias'
		second = '&import <stdlib.h> as b'
		files[0].write_bytes((f'&cfg(os="{sys.platform}") {{\n'
			'@data = constant ptr &embed z"asset"\n' + first + '\n}\n'
			+ f'&cfg(os="{other}") &include "missing"\n  {active} ; active\r\n'
			+ f'{repeat}\n{repeat}\n{alias}\n{second}\n').encode())
		files[1].write_text('&include "../root.xlls"\n; One physical body.\ndefine void @peer() { ret void }\n')
		files[2].write_text('&include "sub/common.ll"\n')
		files[3].write_text('&include "../leaf.ll"\n')
		files[4].write_text('declare void @leaf()\n')
		files[5].write_text('&include "./sub/common.ll"\n')

		def edge(source, target, directive, last=False):
			"""Locate the complete directive independently in the original bytes."""
			data = files[source].read_bytes()
			token = directive.encode()
			start = data.rindex(token) if last else data.index(token)
			return source, target, int(directive.startswith("&import")), start, start + len(token)

		# Ordinary discovery precedes provider loading, including forward registrations.
		expected = [
			edge(0, 1, active), edge(1, 0, '&include "../root.xlls"'),
			edge(0, 1, repeat), edge(0, 1, repeat, last=True),
			edge(0, 2, first), edge(2, 3, '&include "sub/common.ll"'), edge(3, 4, '&include "../leaf.ll"'),
			edge(0, 2, alias), edge(0, 5, second), edge(5, 3, '&include "./sub/common.ll"'),
		]
		env = dict(os.environ, XLLC_BINDINGS_DIR=str(base.resolve()))
		trace = subprocess.check_output([llvm / "lli", helper, files[0]], env=env, timeout=15)
		actual = [tuple(map(int, row.split())) for row in trace.splitlines()]
		# A second provider may replay common.ll without duplicating its nested edge.
		if actual != expected:
			sys.exit(f"native_edges: expected {expected}, got {actual}")

		# Compare the two projections against independently located physical sites.
		args = [build / "xllc", "inspect", files[0]]
		doc = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 0)
		text = subprocess.check_output(args, env=env, timeout=15).decode()
		paths = [str(path.resolve()) for path in files]
		rows, lines = [], []
		for source, target, kind, start, end in expected:
			# Compute one-based byte coordinates before decoding any UTF-8.
			prefix = files[source].read_bytes()[:start]
			line = prefix.count(b"\n") + 1
			column = start - prefix.rfind(b"\n")
			label = ("include", "import")[kind]
			rows.append({"source": source, "provider_source": target, "kind": label, "range": [start, end]})
			lines.append(f"{paths[source]}:{line}:{column}  edge {label} source {source} provider {target} "
				f"range [{start}, {end})  {paths[target]}")
		if doc["sources"] != paths or doc["edges"] != rows or [row for row in text.splitlines() if "  edge " in row] != lines:
			# Repeated providers and include back edges must retain their original order.
			sys.exit(f"native_edges: inventory differs from discovery: {doc} {text}")


def native_include():
	"""Compose a cyclic diamond from another directory and verify failure ancestry."""
	base = (build / "native-includes").resolve()
	sub = base / "nested"
	sub.mkdir(parents=True, exist_ok=True)
	root = base / "root.xlls"
	left = sub / "left.xlls"
	leaf = base / "shared café.ll"
	root.write_bytes(b'; &include "ignored"\n&include "nested/left.xlls"\n'
		b'&include "./right.xlls"\nroot\n')
	left.write_text('left\n&include "../shared café.ll"\nresume\n')
	(base / "right.xlls").write_text('&include "nested/../shared café.ll"\nright\n')
	# Force growth during the left descent before either parent resumes.
	children = []
	for i in range(10):
		# Distinct content makes omissions and duplicate visits visible.
		(base / f"{i}.ll").write_text(f"child{i}")
		children.append(f'&include "{i}.ll"\n')
	leaf.write_text('&include "./root.xlls"\n' + "".join(children) + "; eof")
	output = (build / "native_include.bc").resolve()
	subprocess.run([compiler, "build", "tests/native/native_include.xlls", "-o", output], check=True)

	def compose(path="../root.xlls", *preload):
		"""Invoke the native fixture outside the root's directory."""
		return subprocess.run([llvm / "lli", output, path, *preload], cwd=sub,
			capture_output=True, timeout=10)

	result = compose()
	expected = ('; &include "ignored"\nleft\n\n' + "".join(f"child{i}\n" for i in range(10))
		+ "; eof\nresume\n\n\nright\n\nroot\n")
	if result.returncode or result.stderr or result.stdout != expected.encode():
		# The parent's retained newline must terminate the shared leaf's final comment.
		sys.exit(f"native_include: unexpected expansion: {result}")
	result = compose("../root.xlls", leaf)
	if result.returncode or result.stderr or result.stdout != expected.encode():
		# A data-only snapshot still needs its first visit through the nested include.
		sys.exit(f"native_include: preloaded leaf changed traversal: {result}")
	(sub / "asset").write_bytes(b"\0\xff")
	operands = b'call void @f(&embed "asset", &embed z"./asset")'
	(sub / "uses.ll").write_bytes(operands)
	result = compose("uses.ll")
	if result.returncode or result.stderr or result.stdout != operands:
		# The fixture checks retained sites and modes without lowering either use.
		sys.exit(f"native_include: lost embedded operands: {result}")
	leaf.write_text('&include "missing.ll"')
	result = compose("../root.xlls", leaf)
	expected = (f"{leaf}:1:1: error[unreadable_source]: cannot read '{base / 'missing.ll'}'\n"
		'  | &include "missing.ll"\n'
		'  | ^^^^^^^^^^^^^^^^^^^^^\n'
		f"{left}:2:1: note: included from here\n"
		f"{root}:2:1: note: included from here\n"
		"help: check the path and read permissions\n")
	if result.returncode != 1 or result.stdout or result.stderr != expected.encode():
		# A failed descendant needs one error and both original parent locations.
		sys.exit(f"native_include: unexpected failure: {result}")

	result = compose("../root.xlls/not-a-file")
	if result.returncode != 1 or result.stdout or b"xllc: error[unreadable_source]: cannot read '../root.xlls/not-a-file'" not in result.stderr:
		# An inaccessible root has no source descriptor or parent location.
		sys.exit(f"native_include: unexpected root failure: {result}")

	for invalid in (b'""', b'"/absolute"', b'"a" "b"', b'"bad\x00path"', b'"\xed\xa0\x80"', b'"\xf0\x90"'):
		# Reject invalid paths before libc can normalize or truncate the request.
		root.write_bytes(b"&include " + invalid)
		result = compose()
		if result.returncode != 1 or result.stdout or b"error[invalid_include_path]: invalid include path" not in result.stderr:
			# Only a directive error establishes that the path was never opened.
			sys.exit(f"native_include: accepted invalid path {invalid!r}: {result}")

	# Compare the standalone native walker with the exact bytes Python assembles.
	read_module = runpy.run_path("bootstrap/xllc.py")["read_module"]
	active = f'&cfg(os="{sys.platform}")'.encode()
	other = {"darwin": "linux", "linux": "darwin"}[sys.platform]
	inactive = f'&cfg ( os = "{other}" )'.encode()
	inert = b'; &cfg(os="other")\n@text = constant [4 x i8] c"&cfg"\n'
	root.write_bytes(inert + inactive + b' &include "missing.ll" ; skipped\r\n'
		+ inactive + b' &include "nested/left.xlls"\nmarker\n'
		+ active + b'\t&include"nested/left.xlls"\nend')
	left.write_bytes(active + b' &include "../root.xlls"\nleft ; eof')
	expected = inert + b' ; skipped\r\n\nmarker\n\nleft ; eof\nend'
	result = compose()
	if result.returncode or result.stderr or result.stdout != expected or read_module(root) != expected:
		# Skipping a file cannot reserve its place ahead of the marker or alter trivia.
		sys.exit(f"native_include: guarded cycle mismatch: {result}")

	# A skipped subtree is lexical only, even when it contains invalid predicates.
	hidden = (inactive + b' {\n&cfg(os="unknown") { &embed z"missing" }\n'
		b'&include "nested/left.xlls"\n&import "missing" {}\ndeclare void @hidden()\n'
		b'@"}\nname" = constant [2 x i8] c"{\n]" ; }\n}\n')
	left.write_bytes(b'declare void @child()\n')
	before = b'declare void @before()\n'
	inside = b'declare void @inside()\n'
	after = b'declare void @after()\n'
	body = (before + active + b' {\n' + hidden + active + b' {\n'
		b'&include "nested/left.xlls"\n' + inside + b'}\n}\n' + after)
	root.write_bytes(body)
	expected = before + b'\n\n\n' + left.read_bytes() + b'\n' + inside + b'\n\n' + after
	deps = {}
	result = compose()
	if result.returncode or result.stderr or result.stdout != expected or read_module(root, deps) != expected or list(deps) != [str(root), str(left)]:
		# An inactive visit cannot reserve the child or register a missing asset.
		sys.exit(f"native_include: block composition mismatch: {result}, {deps}")
	doc = json.loads(subprocess.check_output([compiler, "inspect", root, "--json"]))
	actual = [(d["source"], d["name"], d["range"][0]) for d in doc["declarations"]]
	if actual != [(0, "@before", 0), (1, "@child", 0), (0, "@inside", body.index(inside)), (0, "@after", body.index(after))] or len(doc["edges"]) != 1:
		# Native declarations and edges keep the original file and physical ranges.
		sys.exit(f"native_include: guard changed source locations: {doc}")

	for prefix in (active + b' {\n' + hidden, active + b' {\n' + hidden + b'}\n'):
		# Check the same failing request inside and after the selected range.
		root.write_bytes(prefix + b'  &include "missing.ll"\n' + (b'}' if prefix.endswith(hidden) else b''))
		result = compose()
		line_number = prefix.count(b"\n") + 1
		location = f":{line_number}:3: error[unreadable_source]".encode()
		if result.returncode != 1 or location not in result.stderr:
			# A relative range would report the wrong physical line.
			sys.exit(f"native_include: misplaced guard diagnostic: {result}")
		try:
			# Bootstrap diagnostics use absolute byte offsets.
			read_module(root)
		except ValueError as error:
			# Reject a failure attributed to an earlier skipped statement.
			if f"include at byte {len(prefix) + 2}:" not in str(error):
				sys.exit(f"native_include: misplaced bootstrap diagnostic: {error}")
		else:
			# Active includes must still be visited.
			sys.exit("native_include: skipped active include")

	for line, code in (
		(inactive + b' { &"a\nb" }', b"unterminated_quoted_text"),
		(inactive + b' { &s"a\nb" }', b"unterminated_quoted_text"),
		(inactive + b' { &z"a\nb" }', b"unterminated_quoted_text"),
		(inactive + b" { 'a\nb' }", b"unterminated_quoted_text"),
		(inactive + b' { [) }', b"mismatched_closing_delimiter"),
		(inactive + b' {', b"unclosed_delimiter"),
		(active + b' {} &else {}', b"invalid_include_guard"),
		(active + b' {} {}', b"invalid_include_guard"),
		((active + b' {') * 65 + b'}' * 65, b"guard_nesting_limit"),
		(active + b' &include "missing.ll"', b"unreadable_source"),
		(b'&cfg(os="windows") &include "missing.ll"', b"invalid_include_guard"),
		(b'&cfg(cpu="linux") &include "missing.ll"', b"invalid_include_guard"),
		(b'&cfg(os== "linux") &include "missing.ll"', b"invalid_include_guard"),
		(b'&cfg(os=\n"linux") &include "missing.ll"', b"invalid_include_guard"),
		(inactive + b'\n&include "missing.ll"', b"invalid_include_guard"),
		(inactive + b' &const X = 1', b"invalid_include_guard"),
		(inactive + b' &include "/absolute"', b"invalid_include_path"),
		(inactive + b' &include "bad\x00path"', b"invalid_include_path"),
		(inactive + b' &include "file" extra', b"invalid_include_path"),
	):
		# Both loaders must reject the directive before processing any later line.
		root.write_bytes(b"; test\n  " + line)
		result = compose()
		column = 3
		# Structural and depth failures point at the offending delimiter or selector.
		if code in (b"mismatched_closing_delimiter", b"unclosed_delimiter"):
			column += len(line) - (3 if code == b"mismatched_closing_delimiter" else 0)
		elif code == b"unterminated_quoted_text":
			# Extended quotes must close before the first physical newline.
			column += len(inactive) + 3
		elif code == b"guard_nesting_limit":
			# Each of the first 64 selectors was accepted.
			column += 64 * (len(active) + 2)
		if result.returncode != 1 or result.stdout or f":2:{column}: error[".encode() + code + b"]" not in result.stderr or b"help:" not in result.stderr:
			# A missing file error alone cannot establish validation of an inactive path.
			sys.exit(f"native_include: wrong guard diagnostic for {line!r}: {result}")
		try:
			# Use the same input without invoking an assembler that might reject raw text.
			read_module(root)
		except ValueError as error:
			# Only a real active visit may fail while opening the missing file.
			if ("missing.ll" in str(error)) != (code == b"unreadable_source"):
				# Distinguish invalid syntax from accidental traversal.
				sys.exit(f"native_include: unexpected Python error for {line!r}: {error}")
		else:
			# Successful expansion would leave the bootstrap and native subsets different.
			sys.exit(f"native_include: Python accepted {line!r}")


def native_module():
	"""Index the compiler and a cross-file module, then reject a broken header."""
	base = build / "module"
	base.mkdir(exist_ok=True)
	root = base / "root.xlls"
	child = base / "child.xlls"
	child.write_text(
		"&enum Code { First, Base = 41, Answer, Alias = 42, Minus = -1, Reset, Last, }\n"
		"declare void @external()\n"
		'@"future" = extension (private constant) "external global"\n'
		"%Opaque = type    opaque ; omitted\n"
		"%Packed = type ; layout\n  ; trivia\n  <{ i8, ; field\n  [2 x ptr] }>\n"
		'!0 = !{ptr @".xllc___\\2Eraw"}\n'
	)
	root.write_text(
		"@forward = constant i32 &Code::Answer\n"
		"%Pair = &type { bytes: [&Code::Answer x i8] }\n"
		'&include "child.xlls"\n'
		"&const Code.Alias = 99\n"
		"&enum Wide { Base = 99999999999999999999, Next }\n"
		"&const Byte = '\\FF'\n"
		+ "".join(f"&const Flag{i} = true\n" for i in range(32))
		+ 'define { i8, i8 } @nested(i8 %x) { bogus (%"xllc__\\2E1", &(bad)) }\n'
		'define void @raw() {\n"xllc_.label":\n'
		'  ; %xllc_______.ignored &ret @.xllc_______.ignored\n'
		'  opaque "xllc________.ignored &x @.xllc________.ignored"\n}\n'
		"define void @parameter(i8 %xllc.1) { ret void }\n"
		"define void @annotation() { %v: i8 = bogus }\n"
		"define void @indexed() { invalid %v[0] }\n"
		"define void @shorthand() { bogus (@nested()) }\n"
		"define void @character() { bogus ';' }\n"
		'define void @bytes() { bogus &s"x" }\n'
		"define void @external() { ret void }\n"
	)
	output = build / "native_module.bc"
	subprocess.run([compiler, "build", "tests/native/native_module.xlls", "-o", output], check=True)
	for args in ([compiler_root], [root, "check"]):
		# The compiler exercises real headers while the synthetic module checks IDs.
		result = subprocess.run([llvm / "lli", output, *args], capture_output=True, timeout=15)
		if result.returncode or result.stdout or result.stderr:
			# Indexing must stay quiet, even with deferred conflicts and invalid bodies.
			sys.exit(f"native_module: unexpected collection result: {result}")
	root = base / "broken.xlls"
	root.write_text("define void @broken { ret void }\n")
	result = subprocess.run([llvm / "lli", output, root], capture_output=True, timeout=10)
	if result.returncode != 1 or b"broken.xlls:1:13: error[missing_parameter_list]: missing parameter list" not in result.stderr:
		# A structural header error needs the original function name location.
		sys.exit(f"native_module: unexpected header diagnostic: {result}")


def native_functions():
	"""Check stable call interfaces, lexical facts and native fallback."""
	(build / "functions.xlls").write_text(
		"declare { ptr(i8), i32 } @ext(%Pair, ptr(i8), { i8, ptr(i32) },)\n"
		"define void @refs(&ref ptr(i8) ~p, &ref [2 x i8] ~bytes) { ret void }\n"
		"define void @plain(i8 %xllc_.1) { ret void }\n"
		"define void @annotated(ptr(i8) %p) { ret void }\n"
		"define internal void @copy(i32 ~n) { ret void }\n"
		"define private void @fields(%Pair %xllc__.pair) { ret void }\n"
		"define void @body() { %xllc___.left = %xllc___/left\n bogus &(invalid) }\n"
		"declare i32 @var(ptr, ...)\n"
		"declare fastcc void @fast(i32)\n"
		"declare void @attr(i8 signext %x)\n"
		"declare void @nested_attr(ptr noundef byval(%Pair) align 8 %x)\n"
		"%Pair = &type { left: i32, right: i32 }\n"
		# Force declaration growth after publishing inline parameter addresses.
		+ "".join(f"declare {{ ptr(i32), i8 }} @later{i}()\n" for i in range(64))
	)
	run_example("native_functions", 0, "tests/native", stderr=b"")
	for parameter, error in (
		("i32 ~", b"invalid mutable parameter name"),
		("&ref i8 ~9bad", b"invalid mutable parameter name"),
		("i32 ~bad/field", b"misplaced parameter binding or directive"),
		("i32 ~a i32 ~b", b"misplaced parameter binding or directive"),
		("i32 %a &ref i8 ~b", b"misplaced parameter binding or directive"),
		("ptr noundef byval(%Pair) align 8 %a i32 %b", b"misplaced parameter binding or directive"),
		("i32 &ref i8 ~b", b"misplaced parameter binding or directive"),
		("&ref &ref %Pair ~x", b"expected parameter type"),
		("&ref i8 %x", b"expected mutable reference binding"),
		("&const %Pair %x", b"expected input reference binding"),
		("&ref [2 x i8]", b"missing parameter binding"),
		("..., i32", b"parameter after ellipsis"),
	):
		# Isolate each error so a previous diagnostic cannot satisfy the check.
		(build / "functions-invalid.xlls").write_text(f"define void @bad({parameter}) {{ ret void }}\n")
		result = subprocess.run([llvm / "lli", build / "native_functions.bc", "invalid"], capture_output=True, timeout=10)
		if result.returncode != 1 or error not in result.stderr:
			# Check the production diagnostic as well as clean failure.
			sys.exit(f"native_functions: unexpected result for {parameter!r}: {result}")


def native_types():
	"""Check stored type occurrences after scratch reuse and reject invalid fields."""
	path = build / "types.xlls"
	(build / "array.xlls").write_text("[0 x ptr(%Later)]")
	path.write_text(
		"%Node = &type { raw: ptr, links: [2x ptr(ptr(%Node))],\n"
		"  packed: <{ i32, [4 x ptr(i8)] }>, vector: <2 x ptr(i8)>,\n"
		"  pending: [&Size.Count x %Later], comment: [3 x ; item\n ptr(i8)],\n"
		"  native: i32, pair: { i8, <vscale x 4 x ptr(i8)> }, }\n"
		"%Raw = type { i32 }\n%Later = &type {}\n&const Size.Count = 4\n"
		# Only top-level colons separate names from types in managed fields.
		'%Punctuation = &type { quoted: %"a:b", nested: opaque(a:b), next: i8 }\n'
	)
	run_example("native_types", 0, "tests/native", stderr=b"")
	for fields, errors in (
		("a: i32,\n  a: i64", (b":2:3: error[duplicate_field]: duplicate field name", b":1:16: note: first field declared here")),
		("a: i32 a: i64", (b":1:24: error[missing_field_separator]: unexpected ':'", b"insert a comma between fields")),
		("a: ptr(i8) b: [i8]", (b":1:28: error[missing_field_separator]: unexpected ':'", b"insert a comma between fields")),
		("a: ptr addrspace(1) b: i64", (b":1:37: error[missing_field_separator]: unexpected ':'", b"insert a comma between fields")),
		("a: [i8]", (b"array requires a count",)),
		("a: ptr([i8])", (b"array requires a count",)),
	):
		# Each failure must come from the production collector with its own source span.
		(build / "types-invalid.xlls").write_text(f"%Bad = &type {{ {fields} }}\n")
		result = subprocess.run([llvm / "lli", build / "native_types.bc", "invalid"], capture_output=True, timeout=10)
		if result.returncode != 1 or result.stdout or not all(error in result.stderr for error in errors):
			# A crash or unrelated parser error cannot stand in for the expected diagnostic.
			sys.exit(f"native_types: unexpected result for {fields!r}: {result}")


def native_visibility():
	"""Compare sibling isolation and selection hooks across opposite discovery orders."""
	base = build / "visibility"
	base.mkdir(exist_ok=True)
	for order in ("ab", "ba"):
		# Change both source and candidate IDs while retaining the same graph.
		(base / f"{order}.xlls").write_text("".join(f'&include "{key}.xlls"\n' for key in order))
	(base / "a.xlls").write_text('&include "leaf.xlls"\ndeclare void @left()\n')
	(base / "leaf.xlls").write_text('&include "a.xlls"\n%Token = &type { n: i32 }\n&enum Code { One, Two }\n&const Code.Other = 3\n'
		'define private void @secret() { ret void }\ndefine internal void @inside() { ret void }\n'
		'@local = private global i8 1\n@shared = internal global i8 2\n')
	(base / "b.xlls").write_text('; %Token &Code::One\n@right = global ptr api::@on\n&import "api.xlls" as api\n')
	(base / "api.xlls").write_text('&include "prototypes.ll"\n')
	(base / "prototypes.ll").write_text('declare void @on()\ndeclare void @off()\n')
	run_example("native_visibility", 0, "tests/native", stderr=b"")


def native_managed_visibility():
	"""Check managed linkage, inherited member visibility and inferred private layouts."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build, prefix="managed visibility ") as folder:
		leaf = Path(folder) / "leaf.xlls"
		root = Path(folder) / "main.xlls"
		forms = ("%Box = &type { value: i32 }", "%Alias = &alias i32", '&const Label = &s"ok"',
			"&enum State { Ready, Done }", "%Key = &trait { i32 @hash(&const Self) }")
		for linkage in ("private", "internal", "public"):
			# Public declarations have no written prefix.
			prefix = "" if linkage == "public" else linkage + " "
			lines = [prefix + form for form in forms]
			leaf.write_text("\n".join(lines) + "\n")
			items = inspect_json(leaf)["declarations"]
			data = leaf.read_bytes()
			if ([item["linkage"] for item in items] != [linkage] * len(forms) or
					[selected(data, item) for item in items] != lines or
					any(selected(data, item, "name_range") != item["name"] for item in items)):
				# The modifier is part of the declaration but outside its name.
				sys.exit(f"incorrect managed linkage or spans: {items}")
			subprocess.run([driver, "check", leaf], check=True)

		leaf.write_text("&generic T\ninternal %Box\n = &type { value: ptr(T) }\n")
		if b"internal &type %Box" not in subprocess.check_output([driver, "inspect", leaf]):
			# Trivia before the equals must not discard the modifier or binder.
			sys.exit("lost visibility on split generic layout")
		leaf.write_text("private %Box &type { value: i32 }\n")
		if inspect_json(leaf, 1)["diagnostics"][0]["code"] != "missing_equals":
			# Prefixes must preserve existing managed syntax diagnostics.
			sys.exit("missing separator after private type name")
		leaf.write_text("""private %Hidden = &type { value: i32 }
internal %Alias = &alias i32
private &enum Secret { One, Two }
internal &enum State { Ready, Done }
%Raw = type opaque
@storage = internal global i32 1
define private void @helper() { ret void }
define %Hidden @make() { ret %Hidden { i32 42 } }
""")
		items = {item["name"]: item for item in inspect_json(leaf)["declarations"]}
		if ("linkage" in items["%Raw"] or not items["%Raw"]["native"] or
				[items[key]["linkage"] for key in ("@storage", "@helper", "@make")] != ["internal", "private", "external"]):
			# Native declarations continue to use LLVM linkage rules.
			sys.exit(f"unexpected native linkage: {items}")
		for statement in ("declare void @take(%Hidden)", "@a = global i32 &Secret::Two"):
			# Includes never expose private constructors or members.
			root.write_text('&include "leaf.xlls"\n' + statement + "\n")
			error = report(subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True), 1)["diagnostics"][0]
			if error["code"] != "private_access" or "public operation" not in error["help"]:
				# Private names cannot be repaired by selecting the name.
				sys.exit(f"unexpected private diagnostic: {error}")
		root.write_text('&include "leaf.xlls"\ndeclare void @take(%Alias)\n@b = global i32 &State::Ready\n')
		usage = report(subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True), 0)["usage"]
		if [(row["name"], row["kind"]) for row in usage] != [("%Alias", "direct"), ("&State::Ready", "direct")]:
			# Internal symbols are available throughout the include closure.
			sys.exit(f"unexpected managed visibility: {usage}")
		for name in ("%Hidden", "%Alias", "&Secret::Two", "&State::Ready"):
			# Neither private nor internal names are public provider exports.
			root.write_text(f'&import "leaf.xlls" {{ {name} }}\n')
			expected = "private_access" if name in ("%Hidden", "&Secret::Two") else "internal_access"
			if inspect_json(root, 1)["diagnostics"][0]["code"] != expected:
				# Reject explicit hidden names at the import site.
				sys.exit(f"wrong hidden selection diagnostic for {name}")
		root.write_text('&import "leaf.xlls" { @make }\ndefine i32 @main() {\n %v = @make()\n &ret %v/value\n}\n')
		expanded = subprocess.check_output([driver, "expand", root])
		if b"extractvalue %Hidden %v, 0" not in expanded:
			# A returned value retains its layout without exposing the source name.
			sys.exit(f"lost inferred layout: {expanded}")
		subprocess.run([driver, "check", root], check=True)


def native_managed_access():
	"""Check authored names, inferred private layouts and receiver provenance."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build) as folder:
		base = Path(folder).resolve()
		root, api, ext = [base / name for name in ("main.xlls", "api.xlls", "ext.xlls")]
		api.write_text("""private %Hidden = &type { value: i32 }
internal %Inside = &alias i32
private %Key = &trait { i32 @hash(&const Self) }
private &const Width = 2
&enum Code { One, Two }
define private i32 @secret() { ret i32 1 }
define %Hidden @make() { ret %Hidden { i32 42 } }
define i32 @hidden.get(%Hidden %x) { &ret %x/value }
%Box = &type { field: i32 }
%Alias = &alias %Box
declare i32 @box.read(%Box)
""")
		ext.write_text('&import "api.xlls" { %Box }\ndefine i32 @box.extra(%Box %x) { &ret %x/field }\n')

		def reject(source, spelling, target, code, repair, owner=api):
			"""Compare both original byte ranges and the proposed remedy."""
			root.write_text(source)
			result = subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True)
			error = report(result, 1)["diagnostics"][0]
			related = error.get("related", {}).get("location", {})
			if (error["code"] != code or repair not in error["help"] or error["location"]["path"] != str(root)
					or selected(root.read_bytes(), error["location"]) != spelling or related.get("path") != str(owner)
					or selected(owner.read_bytes(), related) != target):
				# A lowered name or another registration would misdirect the repair.
				sys.exit(f"wrong managed diagnostic for {source!r}: {error}")
			expanded = subprocess.run([driver, "expand", root], capture_output=True)
			if expanded.returncode != 1 or expanded.stdout or code.encode() not in expanded.stderr:
				# Enforcement must also run when usage collection is disabled.
				sys.exit(f"unexpected managed expansion: {expanded}")

		include = '&include "api.xlls"\n'
		for code, word, target in (
				("%Bad = &alias %Hidden", "%Hidden", "%Hidden"),
				("declare void @take(ptr(%Hidden))", "%Hidden", "%Hidden"),
				("&generic T: %Key\ndefine void @use(ptr(T) %x) { ret void }", "%Key", "%Key"),
				("%Bad = &type { bytes: [&Width x i8] }", "&Width", "Width"),
				("define i32 @use() { &ret @secret() }", "@secret", "@secret"),
				("define ptr @use() { &ret @secret }", "@secret", "@secret")):
			# Includes cannot repair private access, even in unused contracts.
			reject(include + code + "\n", word, target, "private_access", "public operation")
		ns = '&import "api.xlls" as ns\n'
		reject(ns + "%Bad = &alias %Inside\n", "%Inside", "%Inside", "internal_access", "&include")
		reject('&import "api.xlls" { &Code::One }\n@bad = global i32 &Code::Two\n',
			"&Code::Two", "Two", "missing_import", "&import")
		body = "define i32 @run(%Box %box) { &ret %box.read() }\n"
		reject('&import "api.xlls" { %Box }\n' + body, "read", "@box.read", "missing_import", "&import")
		alias = "%Local = &alias ns::%Alias\n" + body.replace("%Box", "%Local")
		extra = body.replace("%Box", "ns::%Box").replace("read()", "extra()")
		reject(ns + '&import "ext.xlls" as other\n' + extra, "extra", "@box.extra", "missing_import", "&import", ext)
		for source, operation, kind in (
				(ns + alias, "@box.read", "namespace"),
				('&import "api.xlls" { %Box, @box.read }\n' + body, "@box.read", "selective"),
				(ns + '&import "ext.xlls" { @box.extra }\n' + extra, "@box.extra", "selective"),
				(ns + "define i32 @run() {\n %v = ns::@make()\n &alias %Local = &typeof(%v)\n"
					" ~copy: %Local = %v\n &ret ~copy.get()\n}\n", "@hidden.get", "namespace")):
			# Verify actual prototype activation as well as the selected source identity.
			root.write_text(source)
			subprocess.run([driver, "check", root], check=True)
			usage = json.loads(subprocess.check_output([driver, "inspect", root, "--usage", "--json"]))["usage"]
			if [(row["name"], row["kind"]) for row in usage if row["name"] == operation] != [(operation, kind)]:
				# Neither inference nor a transparent alias may change the provider.
				sys.exit(f"wrong receiver origin: {usage}")

		# Focused inspection must enforce access only in the selected body.
		root.write_text(ns + alias + "define i32 @bad() { &ret @secret() }\n")
		subprocess.run([driver, "inspect", root, "--symbol", "@run"], stdout=subprocess.PIPE, check=True)
		error = report(subprocess.run([driver, "inspect", root, "--symbol", "@bad", "--json"], capture_output=True), 1)
		if error["diagnostics"][0]["code"] != "private_access":
			# Resolving the sibling's signature alone cannot authorize its body.
			sys.exit(f"unexpected focused access result: {error}")


def native_operand_access():
	"""Verify original LLVM spans without turning validation into an IR rewrite."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build) as folder:
		base = Path(folder).resolve()
		root, leaf = base / "root.xlls", base / "leaf.xlls"
		leaf.write_text("""private %Hidden = &type { n: i32 }
%Remote = type { i32 }
@count = internal global i32 1
define private void @secret() { ret void }
define void @visible() { ret void }
declare void @idle()
""")
		include = '&include "leaf.xlls"\n'
		namespace = '&import "leaf.xlls" as api\n'

		def reject(source, code, name, declaration, fix):
			"""Require source and related ranges, a usable remedy and atomic failure."""
			root.write_text(source)
			doc = report(subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True), 1)
			error = doc["diagnostics"][0]
			related = error.get("related", {}).get("location", {})
			if ("usage" in doc or error["code"] != code or fix not in error["help"]
					or error["location"]["path"] != str(root) or selected(root.read_bytes(), error["location"]) != name
					or related.get("path") != str(leaf) or selected(leaf.read_bytes(), related) != declaration):
				# Never blame a lowered token or a declaration with similar text.
				sys.exit(f"wrong native diagnostic for {source!r}: {error}")
			result = subprocess.run([driver, "expand", root], capture_output=True)
			if result.returncode != 1 or result.stdout or code.encode() not in result.stderr:
				# Validation is independent of inspection and LLVM assembly.
				sys.exit(f"unexpected native expansion: {result}")

		for source, name in (
				('define void @run() {\n call void @"se\\63ret"()\n ret void\n}', '@"se\\63ret"'),
				("declare void @use(ptr)\ndefine void @run() {\n call void @use(ptr @secret)\n ret void\n}", "@secret"),
				("@table = constant [1 x ptr] [ptr @secret]", "@secret"),
				("!0 = !{ptr @secret}", "@secret"),
				("declare void @run() prefix ptr @secret", "@secret")):
			# Native calls, callbacks, initializers, metadata and attributes use one rule.
			reject(include + source + "\n", "private_access", name, "@secret", "public operation")
		for source, name in (
				("define void @run() {\n %v = freeze %Hidden zeroinitializer\n ret void\n}", "%Hidden"),
				('define void @run() {\n %v = freeze %"Hid\\64en" zeroinitializer\n ret void\n}', '%"Hid\\64en"'),
				("define void @run() {\nblockaddress:\n %v = freeze %Hidden zeroinitializer\n ret void\n}", "%Hidden"),
				("%Outer = type { %Hidden }", "%Hidden"),
				("@value = global %Hidden zeroinitializer", "%Hidden"),
				("declare void @run(ptr byval(%Hidden) %Hidden)", "%Hidden"),
				("define void @run(i32 %Hidden) {\n ~x: %Hidden = zeroinitializer\n ret void\n}", "%Hidden")):
			# A direct-copy body must be checked, and managed annotations remain strict.
			reject(include + source + "\n", "private_access", name, "%Hidden", "public operation")
		reject(namespace + "@p = global ptr @count\n", "internal_access", "@count", "@count", "&include")
		reject(namespace + "@p = global ptr @visible\n", "missing_import", "@visible", "@visible", "&import")
		reject(namespace + "@p = global ptr @idle\n", "missing_import", "@idle", "@idle", "&import")
		reject(namespace + "@x = global %Remote zeroinitializer\n", "missing_import", "%Remote", "%Remote", "&import")

		native = r"""define i32 @param(i32 %"Hid\64en") {
  %sum = add i32 %Hidden, %Hidden
  ret i32 %sum
}
define i32 @forward() {
entry:
  br label %loop
loop:
  %i = phi i32 [ 0, %entry ], [ %Hidden, %loop ]
  %Hidden = add i32 %i, 1
  %again = icmp ult i32 %Hidden, 2
  br i1 %again, label %loop, label %exit
exit:
  ret i32 %Hidden
}
define void @jump() {
  br label %Hidden
"Hid\64en":
  ret void
}
@address = global ptr blockaddress(@jump, %Hidden)
define ptr @other() {
  ret ptr blockaddress(@jump, %Hidden)
}
define void @opaque() {
  call void asm sideeffect "; @secret %Hidden", ""()
  ret void
}
@text = constant [7 x i8] c"@secret" ; %Hidden and @secret
"""
		root.write_text(include + native)
		ir = subprocess.check_output([driver, "expand", root])
		if native.encode() not in ir:
			# A visibility scan must preserve every byte of already native functions.
			sys.exit(f"native bytes changed: {ir}")
		subprocess.run([driver, "check", root], check=True)
		root.write_text(include + "define i32 @annotated() {\n %Hidden: i32 = add i32 1, 2\n &ret %Hidden\n}\n")
		subprocess.run([driver, "check", root], check=True)
		root.write_text(namespace + '&import "leaf.xlls" { @visible, %Remote }\n'
			'@p = global ptr @visible\n@x = global %Remote zeroinitializer\n@qualified = global ptr api::@idle\n')
		subprocess.run([driver, "check", root], check=True)
		unknown = "@p = global ptr @not_collected\ndefine void @raw() {\n %v = freeze %Unknown poison\n ret void\n}\n"
		root.write_text(include + unknown)
		if unknown.encode() not in subprocess.check_output([driver, "expand", root]):
			# Unknown operands and types still belong to LLVM.
			sys.exit("native_operand_access: unknown operands changed")


def native_mixed():
	"""Compose cyclic providers and check public spellings through assembly and inspection."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build, prefix="mixed providers ") as folder:
		work = Path(folder).resolve()
		root = work / "root.xlls"
		api = work / "api.xlls"
		leaf = work / "leaf.xlls"
		other = work / "other.xlls"
		api.write_text("""&include "leaf.xlls"
&export @memory.allocate as @go
&export @counter as @value
&import "other.xlls" {}
""")
		leaf.write_text("""&include "api.xlls"
%Token = &type { n: i32 }
&const Size = 2
&enum Code { One, Two }
@counter = global i32 1
@hidden = internal global i32 0
@unused = external global i8
declare i32 @abs(i32)
declare void @idle()
declare void @callback()
@cb = global ptr @"callback"
; Keep a private implementation in the emitted module.
define private void @secret() { ret void }
; Retain the helper even without a direct import.
define i32 @memory.allocate(i32 %x) {
  &ret @abs(%x)
}
""")
		other.write_text('&import "api.xlls" {}\n@nested = global i32 1\n')
		root.write_text("""&import "api.xlls" { @go, %Token, &Code::Two, &Size }
&import "api.xlls" as ns
@x = global ptr @go
@a = global i32 &Size
@b = global i32 ns::&Code::Two
@t = global ns::%Token zeroinitializer
@p = global ptr ns::@value
; Read a selected type with a qualified count.
define i32 @read(%Token %x, [ns::&Size x i8] %b) {
  &ret %x/n
}
; Call through a namespace using the selected member.
define i32 @main() {
  &ret ns::@go(&Code::Two)
}
""")
		ir = subprocess.check_output([driver, "expand", root], timeout=15)
		subprocess.run([llvm / "llvm-as", "-o", work / "out.bc"], input=ir, check=True, timeout=15)
		# A second expansion must use the same physical spellings and activation order.
		if ir != subprocess.check_output([driver, "expand", root], timeout=15):
			sys.exit("native_mixed: unstable activation")
		for fragment in (b"@x = global ptr @memory.allocate", b"call i32 @memory.allocate(i32 1)",
				b"@p = global ptr @counter", b"@a = global i32 2", b"@b = global i32 1",
				b"@t = global %Token zeroinitializer", b"@read(%Token %x, [2 x i8] %b)",
				b'@cb = global ptr @"callback"', b"define private void @secret", b"@nested = global",
				b"declare void @callback()", b"declare i32 @abs(i32)", b"define i32 @memory.allocate"):
			# Shared leaves contribute one definition, even when reached through a cycle.
			if ir.count(fragment) != 1:
				sys.exit(f"native_mixed: expected one {fragment!r} in {ir!r}")
		# Ignore unselected storage and functions while retaining callback-only declarations.
		if any(word in ir for word in (b"@idle", b"@unused", b"ns::", b"@go", b"&export")):
			sys.exit(f"native_mixed: leaked spelling {ir!r}")
		doc = report(subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True, timeout=15), 0)
		choice, ns = doc["imports"][:2]
		names = ["@go", "%Token", "&Code::Two", "&Size"]
		# Explicit selections have no namespace bindings, including after actual use.
		if (choice["symbols"] or choice["bindings"] or [row["name"] for row in choice["selections"]] != names
				or ns["symbols"] != ["&Code::Two", "%Token", "value", "&Size", "go"]):
			sys.exit(f"native_mixed: wrong inventory {doc['imports']}")
		member, typ, _, _, call = ns["bindings"]
		text = subprocess.check_output([driver, "inspect", root, "--usage"], text=True, timeout=15)
		# Text uses the complete qualified spelling and the member's own location.
		if (f"{root}:5:17  used ns::&Code::Two -> &Code::Two  {leaf}:4:19" not in text
				or f"{root}:6:13  used ns::%Token -> %Token  {leaf}:2:1" not in text):
			sys.exit(f"native_mixed: wrong qualified navigation {text}")
		# Both endpoints must navigate to original source bytes across an included leaf.
		if (selected(leaf.read_bytes(), typ, "target_range") != "%Token"
				or selected(root.read_bytes(), typ, "first_use_range") != "ns::%Token"
				or selected(leaf.read_bytes(), member, "target_range") != "Two"
				or selected(root.read_bytes(), member, "first_use_range") != "ns::&Code::Two"
				or selected(api.read_bytes(), call, "export_range") != "@go"
				or selected(leaf.read_bytes(), call, "name_range") != "@memory.allocate"):
			sys.exit(f"native_mixed: wrong binding ranges {ns}")
		uses = {(row["kind"], selected(root.read_bytes(), row)) for row in doc["usage"] if row["source"] == 0}
		# A namespace use never consumes its selective counterpart.
		if not all(("selective", name) in uses for name in names) or ("namespace", "ns::%Token") not in uses:
			sys.exit(f"native_mixed: wrong usage {uses}")
		root.write_text('&import "api.xlls" {}\n')
		empty = subprocess.check_output([driver, "expand", root], timeout=15)
		# An empty registration retains definitions and their required prototypes.
		if b"declare i32 @abs" not in empty or b"declare void @callback" not in empty or b"@idle" in empty:
			sys.exit(f"native_mixed: wrong implicit activation {empty!r}")
		for word in ("@secret", "@hidden", "@nested", "@counter", "@memory.allocate", "%Absent", "&Code::Bad"):
			# Private, internal, transitive, renamed and absent targets are all unavailable.
			root.write_text('&import "api.xlls" as ns\n@bad = global ptr ns::' + word + "\n")
			error = inspect_json(root, 1)["diagnostics"][0]
			expected = {"@secret": "private_access", "@hidden": "internal_access"}.get(word, "missing_import_export")
			if error["code"] != expected or selected(root.read_bytes(), error["location"]) != "ns::" + word:
				sys.exit(f"native_mixed: wrong inaccessible target {error}")
		for source, code in (("&export @missing as @name", "unknown_export"),
				("@counter = global i32 2", "duplicate_global_definition"),
				("define i32 @memory.allocate(i32 %x) { ret i32 %x }", "duplicate_function_definition")):
			# Root mappings and unrelated physical definitions must also be validated.
			root.write_text('&import "api.xlls" {}\n' + source + "\n")
			if inspect_json(root, 1)["diagnostics"][0]["code"] != code:
				sys.exit(f"native_mixed: expected {code} for {source}")
		root.write_text('&import "api.xlls" as ns\n&import "other.xlls" as ns\n@p = global ptr ns::@go\n')
		other.write_text("declare i32 @different(i32)\n&export @different as @go\n")
		# Competing providers cannot silently redirect an explicit qualified use.
		if inspect_json(root, 1)["diagnostics"][0]["code"] != "ambiguous_import":
			sys.exit("native_mixed: conflicting namespace accepted")
		(work / "data").write_bytes(b"payload")
		api.write_text('&const File = &embed z"data"\n@b = private constant ptr &File\n')
		root.write_text('&const First = &z"1"\n&const Second = &z"2"\n'
			'@a = private constant ptr &Second\n&import "api.xlls" {}\n')
		backing = subprocess.check_output([driver, "expand", root], timeout=15)
		# A later input ID must never reuse an earlier inline literal's backing.
		if b'c"2\\00"' not in backing or b'c"payload\\00"' not in backing:
			sys.exit(f"native_mixed: collided backing slots {backing!r}")


def native_mixed_headers():
	"""Check exact provider contracts, export scope and references in active headers."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build, prefix="provider headers ") as folder:
		work = Path(folder).resolve()
		root = work / "root.xlls"
		api = work / "api"
		left = work / "a"
		right = work / "b"
		root.write_text('&import "api" as ns\n@cb = global ptr ns::@f\n')
		for first, second in (("fastcc", "coldcc"), ("coldcc", "fastcc")):
			# Unmodelled conventions cannot share a header even with identical operands.
			api.write_text(f"declare {first} void @f()\ndeclare {second} void @f()\n")
			error = inspect_json(root, 1)["diagnostics"][0]
			if error["code"] != "conflicting_import" or selected(api.read_bytes(), error["location"]) != "@f":
				sys.exit(f"native_mixed_headers: conflicting ABI accepted {error}")
		left.write_text("declare void @f()\n")
		right.write_text("declare extern_weak void @f()\n")
		for first, second in (("a", "b"), ("b", "a")):
			# Keep registration order fixed and vary only the activating operands.
			root.write_text('&import "a" as a\n&import "b" as b\n'
				f'@{first} = global ptr {first}::@f\n@{second} = global ptr {second}::@f\n')
			error = inspect_json(root, 1)["diagnostics"][0]
			result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
			if (error["code"] != "conflicting_import" or result.returncode != 1 or result.stdout
					or b"error[conflicting_import]" not in result.stderr):
				sys.exit(f"native_mixed_headers: inconsistent linkage rejection {error} {result}")
		root.write_text('&import "api" as ns\n@cb = global ptr ns::@go\n')
		for first, second in (("a", "b"), ("b", "a")):
			# Only b can supply the declaration for its own mapping in this graph.
			api.write_text(f'&include "{first}"\n&include "{second}"\n')
			right.write_text("declare void @f()\n&export @f as @go\n")
			doc = inspect_json(root)
			binding = doc["imports"][0]["bindings"][0]
			ir = subprocess.check_output([driver, "expand", root], timeout=15)
			if (doc["sources"][binding["source"]] != str(right) or ir.count(b"declare void @f()") != 1
					or b"@cb = global ptr @f" not in ir):
				sys.exit(f"native_mixed_headers: order-dependent override {binding} {ir!r}")
			right.write_text("&export @f as @go\n")
			# A sibling's declaration alone cannot authorize an override.
			if inspect_json(root, 1)["diagnostics"][0]["code"] != "unknown_export":
				sys.exit("native_mixed_headers: sibling export accepted")
		left.write_text("%T = &type { n: i32 }\n&enum Len { Two = 2 }\n")
		for name, header, lowered, sites in (
			("@g", "@g = external global [&Count x i8]", "@g = external global [2 x i8]", []),
			("@g", "@g = external global [ty::&Len::Two x ty::%T]", "@g = external global [2 x %T]",
				[("ty::&Len::Two", "Two"), ("ty::%T", "%T")]),
			("@func", "declare void @func(ty::%T)", "declare void @func(%T)", [("ty::%T", "%T")]),
		):
			# Use separate requesters so earliest-site grouping cannot hide a missing header.
			root.write_text(f'&import "api" {{ {name} }}\n')
			api.write_text('&import "a" as ty\n&const Count = 2\n' + header + "\n")
			ir = subprocess.check_output([driver, "expand", root], timeout=15)
			subprocess.run([llvm / "llvm-as", "-o", work / "out.bc"], input=ir, check=True, timeout=15)
			doc = report(subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True, timeout=15), 0)
			actual = [(selected(api.read_bytes(), row), selected(left.read_bytes(), row, "target_range"))
				for row in doc["usage"] if row["kind"] == "namespace" and doc["sources"][row["source"]] == str(api)
				and doc["sources"][row["target_source"]] == str(left)]
			if lowered.encode() not in ir or actual != sites or len(doc["usage"]) != len(sites):
				sys.exit(f"native_mixed_headers: incorrect header or provenance {ir!r} {doc['usage']}")


def native_selective():
	"""Resolve public selections after discovery and keep each requester isolated."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build, prefix="selections ") as folder:
		work = Path(folder).resolve()
		root = work / "root.xlls"
		api = work / "api.xlls"
		other = work / "other.ll"
		child = work / "child.xlls"
		leaf = work / "leaf.ll"
		leaf.write_text('declare ptr(i8) @physical(ptr(i8))\ndeclare void @idle()\ndeclare void @hidden()\n')
		(work / "middle.ll").write_text('&include "leaf.ll"\n')
		api.write_text('&include "middle.ll"\n&export @physical as @use\n')
		other.write_text('declare ptr(i8) @"physical"(ptr(i8))\n&export @physical as @use\n')
		choice = '&import "api.xlls" { @use, @idle, @use }\n'
		duplicate = '&import "other.ll" { @use }\n'
		body = """@callback = constant ptr @use
define ptr(i8) @run(ptr(i8) %p) {
  %v = call ptr @use(ptr %p)
  &ret @use(%p)
}
"""
		root.write_text(body + choice + duplicate + '&import "api.xlls" {}\n')
		ir = subprocess.check_output([driver, "expand", root], timeout=15)
		subprocess.run([llvm / "llvm-as", "-o", work / "out.bc"], input=ir, check=True, timeout=15)
		# Repeated imports select once and an unused explicit selection still emits.
		if (ir.count(b"call ptr @physical(") != 2 or b"constant ptr @physical" not in ir
				or ir.count(b"declare ptr @physical(ptr)") != 1 or ir.count(b"declare void @idle()") != 1
				or b"@use" in ir or b"@hidden" in ir):
			sys.exit(f"native_selective: unexpected expansion {ir!r}")
		empty = inspect_json(root)["imports"][-1]
		# The last registration remains an independent empty row.
		if empty["selections"] or empty["bindings"] or empty["symbols"]:
			sys.exit(f"native_selective: nonempty dependency {empty}")
		root.write_text('&import "api.xlls" {}\n')
		# No candidate is active merely because the provider is reachable.
		if subprocess.check_output([driver, "expand", root], timeout=15).strip():
			sys.exit("native_selective: empty registration activated a prototype")
		root.write_text(choice + '&import "api.xlls" as ns\n@a = global ptr ns::@use\n@b = global ptr @use\n')
		usage = report(subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True, timeout=15), 0)["usage"]
		# Registration entries and the unused @idle selection supply no operand sites.
		if ([(row["kind"], selected(root.read_bytes(), row)) for row in usage] != [("namespace", "ns::@use"), ("selective", "@use")]
				or usage[0]["candidate"] != usage[1]["candidate"] or usage[1]["range"][0] != root.read_bytes().rindex(b"@use")):
			sys.exit(f"native_selective: wrong selection provenance {usage}")
		root.write_text('&import "api.xlls" { @physical }\n')
		# An override must hide the original physical spelling.
		if inspect_json(root, 1)["diagnostics"][0]["code"] != "missing_import_export":
			sys.exit("native_selective: selected hidden export")
		other.write_text("declare ptr(i32) @physical(ptr(i32))\n&export @physical as @use\n")
		# A common lowered prototype does not resolve an unqualified ambiguity.
		for source in (choice + duplicate, duplicate + choice, choice + "declare ptr(i8) @use(ptr(i8))\n"):
			root.write_text(source)
			error = inspect_json(root, 1)["diagnostics"][0]
			# Include the original declaration and a remedy for the selection.
			if error["code"] != "ambiguous_import" or not error["related"] or "namespaces" not in error["help"]:
				sys.exit(f"native_selective: ambiguous selection {error}")
		root.write_text(choice + '&import "other.ll" as words\n@word = constant ptr words::@use\n' + body)
		subprocess.run([driver, "check", root], check=True, timeout=15)
		# Selecting one alias must not make its physical name compete with another.
		other.write_text("declare void @x()\ndeclare void @y()\n&export @x as @y\n&export @y as @x\n")
		root.write_text('&import "other.ll" { @x, @y }\n@a = global ptr @x\n@b = global ptr @y\n')
		swapped = subprocess.check_output([driver, "expand", root], timeout=15)
		# Both references must be substituted once using the final exposed keys.
		if b"@a = global ptr @y\n@b = global ptr @x" not in swapped:
			sys.exit(f"native_selective: swapped aliases {swapped!r}")
		# Neither an including parent, an included child nor a sibling inherits @use.
		include = '&include "child.xlls"\n'
		(work / "sibling.xlls").write_text(body)
		child.write_text(choice + "@local = global ptr @use\n")
		root.write_text(include + "@outside = global ptr @use\n")
		unmapped = subprocess.check_output([driver, "expand", root], timeout=15)
		# The alias is unknown outside the child. Leave unknown native names to LLVM.
		if b"@local = global ptr @physical" not in unmapped or b"@outside = global ptr @use" not in unmapped:
			sys.exit(f"native_selective: inherited alias {unmapped!r}")
		for parent, nested in ((include + body, choice), (choice + include, body),
				(include + '&include "sibling.xlls"\n', choice)):
			root.write_text(parent)
			child.write_text(nested)
			result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
			# Native operands cannot implicitly grant shorthand access.
			if result.returncode != 1 or b"error[unknown_function]" not in result.stderr or result.stdout:
				sys.exit(f"native_selective: leaked registration {result}")


def native_candidates():
	"""Keep ordinary, inactive and emitting occurrence IDs separate across growth."""
	base = build / "candidates"
	base.mkdir(exist_ok=True)
	root = base / "root.xlls"
	(base / "shared.ll").write_text("declare void @common()\n")
	(base / "a.xlls").write_text('&include "shared.ll"\ndeclare void @"taken"()\n'
		'declare void @idle()\ndeclare void @on()\ndeclare void @f()\n')
	(base / "b.xlls").write_text('&include "./shared.ll"\ndeclare i64 @taken()\n'
		'declare i64 @idle()\ndeclare void @"on"()\n')
	# Fill sixteen ordinary slots so the imported header forces a reallocation.
	root.write_text('&const Value = 1\ndeclare void @f()\n@g = external global i8\n'
		'declare void @"\\66"()\ndefine void @f() { ret void }\n@g = global i8 1\n'
		'define i32 @taken() { ret i32 0 }\n&include "shared.ll"\n'
		'@hook = global ptr ns::@on\n@ref = global ptr ns::@f\n'
		+ "".join(f"declare void @extra{i}()\n" for i in range(6))
		+ '&import "a.xlls" as ns\n&import "./a.xlls" as again\n&import "b.xlls" as ns\n')
	run_example("native_candidates", 0, "tests/native", stderr=b"")


def native_external_views():
	"""Check independent external views through the native activation hook."""
	base = build / "external-views"
	base.mkdir(exist_ok=True)
	(base / "bytes.ll").write_text("declare ptr(ptr(i8)) @convert(ptr(ptr(i8)), i32)\ndeclare void @idle()\n")
	(base / "words.ll").write_text("declare ptr(ptr(i32)) @convert(ptr(ptr(i32)), i32)\n")
	(base / "root.xlls").write_text("""&import "bytes.ll" as bytes
&import "words.ll" as words
%R = &type { n: i32 }
&builtin destroy
declare void @drop(&ref %R)
declare ptr @opaque(ptr, i32)
define void @use(ptr(ptr(i8)) %a, ptr(ptr(i32)) %b) {
  %byteResult = bytes::@convert(%a, 1)
  %wordResult = words::@convert(%b, 2)
  ~byte: i8 = %byteResult[][]
  ~word: i32 = %wordResult[][]
  words::@convert(%byteResult, 3)
  ret void
}
declare ptr @protected(ptr(ptr(&const i8)), i32)
declare ptr(&const i8) @readonly(ptr, i32)
declare ptr @reference(&ref i8, i32)
declare ptr @input(&const i8, i32)
declare ptr @view(&ref [2 x i8], i32)
declare ptr @transfer(&own %R, i32)
declare !ptr @status(ptr, i32)
declare ?ptr @optional(ptr, i32)
declare ptr @variadic(ptr, i32, ...)
declare ptr @space(ptr addrspace(1), i32)
declare ptr @attribute(ptr nonnull, i32)
declare fastcc ptr @convention(ptr, i32)
declare ptr @width(ptr, i64)
declare ptr @aggregate({ ptr }, i32)
define ptr @body(ptr %x, i32 %n) { ret ptr %x }
""")
	run_example("native_external_views", 0, "tests/native", stderr=b"")


def native_physical():
	"""Assemble independent views, reused definitions and address-only imports."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build, prefix="physical ") as folder:
		work = Path(folder).resolve()
		root = work / "root.xlls"
		first = work / "first.ll"
		second = work / "second.ll"
		idle = work / "idle.ll"
		first.write_text("declare ptr(ptr(i8)) @convert(ptr(ptr(i8)))\n")
		second.write_text('declare ptr(ptr(i32)) @"convert"(ptr(ptr(i32)))\n')
		idle.write_text("declare i64 @convert(i64)\n")
		imports = '&import "first.ll" as a\n&import "second.ll" as b\n&import "idle.ll" as idle\n'

		def assemble(source):
			"""Check the exact expansion that LLVM receives before inspecting its bytes."""
			root.write_text(source)
			ir = subprocess.check_output([driver, "expand", root], timeout=15)
			subprocess.run([llvm / "llvm-as", "-o", work / "out.bc"], input=ir, check=True, timeout=15)
			return ir

		body = """define void @use(ptr(ptr(i8)) %p, ptr(ptr(i32)) %q) {
  %a = a::@convert(%p)
  %b = b::@convert(%q)
  ~byte: i8 = %a[][]
  ~word: i32 = %b[][]
  ret void
}
"""
		# The first active address chooses the physical spelling in either order.
		for alias, symbol in (("a", "@convert"), ("b", '@"convert"')):
			callback = f"@cb = global ptr {alias}::@convert\n"
			ir = assemble(imports + callback + body)
			# The third provider has an incompatible but unused prototype.
			if (ir.count(b"declare ") != 1 or f"declare ptr {symbol}(ptr)".encode() not in ir
					or f"@cb = global ptr {symbol}".encode() not in ir or ir.count(f"call ptr {symbol}(".encode()) != 2
					or b"load i8," not in ir or b"load i32," not in ir):
				sys.exit(f"native_physical: lost owner or selected type {ir!r}")
		# Activating the competitor from an initializer must identify all three sites.
		root.write_text(imports + "@cb = global ptr a::@convert\n@bad = constant ptr idle::@convert\n")
		doc = inspect_json(root, 1)
		error, = doc["diagnostics"]
		facts = error["data"]
		# Source ranges belong to the invoking file even with private provider tables.
		if (error["code"] != "conflicting_import" or error["location"]["path"] != str(idle)
				or error["related"]["location"]["path"] != str(first)
				or facts["activation_path"] != str(root)
				or root.read_bytes()[facts["activation_start"]:facts["activation_end"]] != b"idle::@convert"):
			sys.exit(f"native_physical: conflict provenance {error}")
		# Identical exposed spellings in one namespace still require exact types.
		root.write_text(imports.replace("as b", "as a") + "@cb = global ptr a::@convert\n")
		if inspect_json(root, 1)["diagnostics"][0]["code"] != "ambiguous_import":
			# Physical compatibility cannot resolve a source ambiguity.
			sys.exit("native_physical: ambiguous typed namespace accepted")
		# Root-included declarations participate even without qualified operands.
		raw_decl = "declare ptr @convert(ptr)\n"
		ir = assemble(imports + raw_decl + raw_decl + body)
		# Both typed calls must reuse the one opaque prototype in source order.
		if ir.count(b"declare ") != 1 or raw_decl.encode() not in ir:
			sys.exit(f"native_physical: duplicate ordinary prototype {ir!r}")
		# Both included prototypes must yield to the exact definition, preserving trivia.
		prototype = 'declare ptr(ptr(i8)) @"convert"(ptr(ptr(i8))) ; keep\n'
		(work / "included.ll").write_text(prototype)
		definition = "define ptr(ptr(i8)) @convert(ptr(ptr(i8)) %x) { ret ptr %x }\n"
		source = imports + '&include "included.ll"\n' + prototype + "@cb = global ptr a::@convert\n" + definition
		ir = assemble(source)
		# One body supplies every callback and neither prototype survives.
		if b"declare " in ir or ir.count(b"; keep") != 2 or ir.count(b"define ptr @convert(") != 1:
			sys.exit(f"native_physical: definition reuse {ir!r}")
		# Even an ABI-compatible definition must agree before erasing annotations.
		root.write_text(source.replace("a::@convert", "b::@convert"))
		if inspect_json(root, 1)["diagnostics"][0]["code"] != "conflicting_import":
			# A matching declaration cannot mask a conflicting definition.
			sys.exit("native_physical: accepted mismatched implementation")
		# Opaque attributes and native operands must survive unchanged.
		raw = "declare fastcc i32 @native(i32 signext)\n@hook = constant ptr @native\n"
		if assemble(raw) != raw.encode():
			# A native-only module needs no generated suffix.
			sys.exit("native_physical: changed raw LLVM")


def native_resolve():
	"""Resolve complete module interfaces while leaving body expressions opaque."""
	(build / "resolve.xlls").write_text(
		# LLVM preserves incomplete escapes in names, including a final backslash.
		'%"a\\q" = type { i32 }\n%"b\\5C1z" = type { i32 }\n%"c\\5C" = type { i32 }\n'
		'declare void @slashes(%"a\\5Cq", %"a\\\\q", %"b\\1z", %"c\\")\n'
		"%Node = &type { next: ptr(%Link), bytes: [&Size::Count x ptr(%Raw)] }\n"
		"declare { [&Size::Count x ptr(%Node)], ptr } @forward([&Size::Count x ptr(%Link)],\n"
		"  &ref [&Length x i8], &ref [&Length x i8])\n"
		# Compare the same nested children under packed, inline and counted wrappers.
		"declare void @wrappers(<{ [&Size::Count x ptr(i8)] }>, <{ [004x ptr(i8)] }>,\n"
		"  { { [4 x ptr(i8)] } }, <{ [4 x ptr] }>, <{ [5 x ptr(i8)] }>,\n"
		"  <4 x ptr(i8)>, [4 x ptr(i8)], { i8, i32 }, { i32, i8 })\n"
		"declare void @compare(ptr, ptr(i8), ptr(ptr), ptr(ptr(i8)), i8, i32, %A, %B,\n"
		"  { ptr }, { ptr(i8) }, <4 x i8>, <vscale x &Size::Count x i8>, opaque_native, float)\n"
		'declare void @"P\\61ir"(%"Pair", %"P\\61ir", %0, %"0", %"\\30", %Quoted)\n'
		'declare void @Pair(%Pair, %Pair, %0, %"0", %"0", %Quoted)\n'
		'&include "resolve-child.xlls"\n'
		"&generic T\ndeclare T @first(&ref T, { i32, [2 x ptr(T)] })\n"
		"&generic T\ndeclare T @second()\n"
		# Later dependent types repeatedly overwrite the shared spelling scratch.
		+ "".join(f"declare [2 x [&Length x i8]] @later{i}()\n" for i in range(64))
	)
	(build / "resolve-child.xlls").write_text(
		'%Pair = type { i32 }\n%"Qu\\6Fted" = &type {}\n'
		'%0 = &type {}\n%"0" = &type {}\n'
		"%Link = &type { back: ptr(%Node) }\n%Raw = type opaque\n"
		"%A = &type { n: i8 }\n%B = &type { n: i8 }\n"
		"&enum Size { Base = 3, Count }\n&const Length = 5\n"
		"define {[4x ptr(%Node)],ptr} @forward([4 x ptr(%Link)] ~copy,\n"
		"  &ref [5 x i8] ~array, &ref [5 x i8] ~other) { invalid &Missing }\n"
	)
	run_example("native_resolve", 0, "tests/native", stderr=b"")
	command = [llvm / "lli", build / "native_resolve.bc"]
	# Self-inspection exercises the compiler's complete real include graph.
	subprocess.run([*command, compiler_root], check=True, timeout=20)
	path = build / "resolve-invalid.xlls"
	child = build / "resolve-first.xlls"
	for source, diagnostic in (
		("&const Bad = '\\q'", b":1:14: error[invalid_constant_value]: invalid constant value"),
		("declare ptr(%Missing) @f()", b":1:13: error[unknown_named_type]: unknown named type"),
		("%A = &type { a: [&Absent x i8] }", b":1:18: error[unknown_symbolic_count]: unknown symbolic count"),
		("&const Bad = -1\ndeclare void @f([&Bad x i8])", b":2:18: error[invalid_symbolic_count]: invalid symbolic count"),
	):
		# Check use-site locations even inside erased return annotations.
		path.write_text(source + "\n")
		result = subprocess.run([*command, path], capture_output=True, timeout=10)
		if result.returncode != 1 or diagnostic not in result.stderr:
			# Include the original fixture for a misplaced error.
			sys.exit(f"native_resolve: unexpected diagnostic for {source!r}: {result}")
	for first, second, code, message, original, later in (
		("@f = global i8 1", "declare void @f()", "conflicting_global_and_function", "conflicting global and function", 1, 14),
		("declare void @f()", "@f = external global i8", "conflicting_global_and_function", "conflicting global and function", 14, 1),
		("declare void @f(ptr(ptr))", "declare void @f(ptr(ptr(i8)))", "conflicting_function_signatures", "conflicting function signatures", 14, 14),
		("declare ptr(i8) @f()", "declare ptr(i32) @f()", "conflicting_function_signatures", "conflicting function signatures", 17, 18),
		("declare ptr(i8) @f()", "define ptr(i32) @f() { &ret null }", "conflicting_function_signatures", "conflicting function signatures", 17, 17),
		("declare void @f(&ref i8)", "declare void @f(ptr(i8))", "conflicting_function_signatures", "conflicting function signatures", 14, 14),
		('%Pair = &type { a: i32 }', '%"Pair" = &type { b: i8 }', "duplicate_type_definition", "duplicate type definition", 1, 1),
		('%"P\\61ir" = &type {}', '%Pair = &type {}', "duplicate_type_definition", "duplicate type definition", 1, 1),
		('declare ptr(i32) @f()', 'declare ptr(i8) @"f"()', "conflicting_function_signatures", "conflicting function signatures", 18, 17),
		('declare ptr(i32) @"\\66"()', 'declare ptr(i8) @f()', "conflicting_function_signatures", "conflicting function signatures", 18, 17),
		("%A = &type {}", "%A = &type {}", "duplicate_type_definition", "duplicate type definition", 1, 1),
		("&enum Size { Count }", "&const Size.Count = 2", "duplicate_symbolic_key", "duplicate symbolic key", 14, 8),
		("&const Size.Count = 2", "&enum Size { Count }", "duplicate_symbolic_key", "duplicate symbolic key", 8, 14),
		# Intervening aliases must not replace the first body or cross-kind diagnostic site.
		('define void @f(i8 ~x) {}\ndeclare void @"\\66"(i8)', 'define void @"f"(i8 ~y) {}',
			"duplicate_function_definition", "duplicate function definition", 13, 13),
		('declare void @"f"()\ndeclare void @f()', '@"\\66" = global i8 1',
			"conflicting_global_and_function", "conflicting global and function", 14, 1),
		("define void @f(i8 ~x) {}", "define void @f(i8 ~y) {}", "duplicate_function_definition", "duplicate function definition", 13, 13),
	):
		# Put the prior declaration in another file to catch stale file IDs.
		child.write_text(first + "\n")
		path.write_text('&include "resolve-first.xlls"\n' + second + "\n")
		result = subprocess.run([*command, path], capture_output=True, timeout=10)
		error = f"resolve-invalid.xlls:2:{later}: error[{code}]: {message}".encode()
		note = f"resolve-first.xlls:1:{original}: note: first declaration here".encode()
		if result.returncode != 1 or error not in result.stderr or note not in result.stderr:
			# Both source sites must survive inclusion and index growth.
			sys.exit(f"native_resolve: unexpected conflict for {second!r}: {result}")


def native_inspect_literal_refs():
	"""Check exact constant and member identities without invoking LLVM."""
	driver = build / "xllc"
	env = {**os.environ, "PATH": str(build / "no-tools"), "LLVM_BIN": str(build / "no-tools")}
	with tempfile.TemporaryDirectory(dir=build) as directory:
		base = Path(directory).resolve()
		root, leaf = base / "root.xlls", base / "leaf.xlls"
		leaf.write_bytes(b'&const Status.Success = 7\n&enum Status { Idle, Ready, Unused }\n'
			b'&enum Peer { Ready }\n@local = global i32 &Status::Ready\n@dotted = global i32 &Status.Success\n'
			b'@noise = constant [14 x i8] c"&Status::Ready" ; &Status::Ready\n')
		root.write_bytes(b'&import "leaf.xlls" { &Status::Ready, &Status.Success, &Peer::Ready }\n'
			b'&import "leaf.xlls" as ns\n@first = global i32 ns::&Status::Ready\n'
			b'@second = global i32 ns::&Status.Success\n@third = global i32 &Peer::Ready\n'
			b'define i32 @read() {\n  ~value: i32 = &Status.Success\n  %p = &addr(~value)\n'
			b'  %sum = add i32 &Status::Ready, &Status::Ready\n  &ret %sum\n}\n')

		def query(name, status=0):
			"""Compare each selected operand and declaration with its text location."""
			args = [driver, "inspect", root, "--refs", name]
			doc = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), status)
			if status:
				# A missing member or invalid operand must not yield a successful empty array.
				if doc["diagnostics"][0]["code"] != "unknown_reference_target" or "references" in doc:
					# Reject a coincidental match on the enum or the declaration-only key.
					sys.exit(f"native_inspect_literal_refs: wrong diagnostic {doc}")
				return
			target = doc["target"]
			decl = doc["declarations"][target["declaration"]]
			site = decl
			if "member" in target:
				# Member positions are relative to the owning declaration.
				site = decl["members"][target["member"]]
			if (target["target_source"] != decl["source"] or target["target_range"] != site["name_range"] or
					target["name"] != name.removeprefix("ns::")):
				# Both qualified and ordinary queries must navigate to the authored name.
				sys.exit(f"native_inspect_literal_refs: wrong target {target}")
			lines = subprocess.check_output(args, env=env, timeout=15).splitlines()
			found = []
			for row, line in zip(doc["references"], lines[1:-1], strict=True):
				path = Path(doc["sources"][row["source"]])
				data = path.read_bytes()
				start, end = row["range"]
				owner = doc["declarations"][row["enclosing"]]
				number = data.count(b"\n", 0, start) + 1
				column = start - data.rfind(b"\n", 0, start)
				if (line != f'{path}:{number}:{column}  reference in {owner["name"]}'.encode() or
						row["kind"] != "reference" or owner["source"] != row["source"] or
						not owner["range"][0] <= start < end <= owner["range"][1]):
					# Preserve physical sites for both repeated and same-file references.
					sys.exit(f"native_inspect_literal_refs: wrong location {line} {row}")
				found.append((owner["name"], column, selected(data, row)))
			return target.get("member"), found

		ready = (1, [("@first", 21, "ns::&Status::Ready"), ("@read", 18, "&Status::Ready"),
			("@read", 34, "&Status::Ready"), ("@local", 21, "&Status::Ready")])
		dotted = (None, [("@second", 22, "ns::&Status.Success"), ("@read", 17, "&Status.Success"),
			("@dotted", 22, "&Status.Success")])
		for prefix in ("", "ns::"):
			# Selective and namespace imports expose the same physical symbols.
			for name, expected in (("&Status::Ready", ready), ("&Status.Success", dotted),
					("&Peer::Ready", (0, [("@third", 21, "&Peer::Ready")])), ("&Status::Unused", (2, []))):
				actual = query(prefix + name)
				if actual != expected:
					# Siblings, strings, registrations and address markers cannot create extra sites.
					sys.exit(f"native_inspect_literal_refs: {name} produced {actual}")
		for invalid in ("&Status.Ready", "&Status::Success", "&Status::Missing", "&Status", "&addr(~value)",
				"&enum", "ns::&Status.Ready", "missing::&Status::Ready"):
			# Keep declaration keys and directives outside the operand namespace.
			query(invalid, 1)

		api = base / "api.xlls"
		root.write_bytes(b'&import "api.xlls" { @active }\n')
		api.write_bytes(b'&import "leaf.xlls" as ty\ndeclare void @active([ty::&Status.Success x i8])\n'
			b'declare void @inactive([ty::&Status.Success x i8])\n')
		args = [driver, "inspect", root, "--refs", "&Status.Success", "--json"]
		doc = report(subprocess.run(args, env=env, capture_output=True, timeout=15), 0)
		active, inactive, local = doc["references"]
		if (doc["declarations"][active["enclosing"]]["name"] != "@active" or "enclosing" in inactive or
				doc["declarations"][local["enclosing"]]["name"] != "@dotted" or
				any(Path(doc["sources"][row["source"]]) != api or selected(api.read_bytes(), row) != "ty::&Status.Success"
					for row in (active, inactive))):
			# Resolved array extents remain authored references before physical activation.
			sys.exit(f"native_inspect_literal_refs: wrong provider sites {doc['references']}")


def native_inspect_type_refs():
	"""Check resolved annotation spans independently of native SSA names."""
	driver = build / "xllc"
	env = {**os.environ, "PATH": str(build / "no-tools"), "LLVM_BIN": str(build / "no-tools")}
	with tempfile.TemporaryDirectory(dir=build) as directory:
		base = Path(directory).resolve()
		root, leaf = base / "root.xlls", base / "leaf.xlls"
		leaf.write_bytes(b"%Node = &type { next: ptr(%Node), value: i32 }\n"
			b"%Alias = &alias %Node\n&generic T\n%Box = &type { value: ptr(T) }\n"
			b"%Holder = &type { p: ptr(ptr(%Node)), q: %Box(%Node), alias: %Alias }\n")
		root.write_bytes(b'&include "leaf.xlls"\n%Unused = &type { value: i32 }\n'
			b'&generic T\ndefine internal void @take(ptr(T) %p) { &ret }\n'
			b'define ptr(%Node) @sample(ptr(%Node) %arg, ptr(%Alias) %other, i32 %Node) {\n'
			b'  ~x: ptr(%Node) = %arg\n  ~y: ptr(%Alias) = %other\n  @take<%Node>(%arg)\n  @take(%arg)\n'
			b'  %n = add i32 %Node, 1\n  &ret %arg\n}\n')

		def check(name, expected):
			"""Compare both projections to exact byte offsets in the original files."""
			args = [driver, "inspect", root, "--refs", name]
			result = subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15)
			doc = report(result, 0)
			text = subprocess.check_output(args, env=env, timeout=15).splitlines()
			if result.stdout != subprocess.check_output([*args, "--json"], env=env, timeout=15):
				# Forward and repeated resolution must not affect observation order.
				sys.exit(f"native_inspect_type_refs: unstable report for {name}")
			target = doc["target"]
			decl = doc["declarations"][target["declaration"]]
			if (decl["name"] != target["name"] or decl["name_range"] != target["target_range"] or
					decl["source"] != target["target_source"] or len(text) != len(expected) + 2):
				# An alias query navigates to the alias declaration itself.
				sys.exit(f"native_inspect_type_refs: wrong target or text {target} {text}")
			actual = []
			for row, line in zip(doc["references"], text[1:-1], strict=True):
				path = Path(doc["sources"][row["source"]])
				data = path.read_bytes()
				start, end = row["range"]
				owner = doc["declarations"][row["enclosing"]]
				number = data.count(b"\n", 0, start) + 1
				column = start - data.rfind(b"\n", 0, start)
				if (line != f'{path}:{number}:{column}  reference in {owner["name"]}'.encode() or
						row["kind"] != "reference" or owner["source"] != row["source"] or
						not owner["range"][0] <= start < end <= owner["range"][1]):
					# Text and JSON must point at the same written constructor.
					sys.exit(f"native_inspect_type_refs: wrong enclosure or site {row} {line}")
				actual.append((path, owner["name"], number, column, data[start:end]))
			if actual != expected:
				# Neither the repeated SSA token nor an expanded alias target is a type use.
				sys.exit(f"native_inspect_type_refs: unexpected sites for {name}: {actual}")

		check("%Node", [(root, "@sample", line, col, b"%Node") for line, col in
			((5, 12), (5, 31), (6, 11), (8, 9))] + [
			(leaf, "%Node", 1, 27, b"%Node"), (leaf, "%Alias", 2, 17, b"%Node"),
			(leaf, "%Holder", 5, 30, b"%Node"), (leaf, "%Holder", 5, 47, b"%Node")])
		check("%Alias", [(root, "@sample", 5, 48, b"%Alias"), (root, "@sample", 7, 11, b"%Alias"),
			(leaf, "%Holder", 5, 62, b"%Alias")])
		check("%Box", [(leaf, "%Holder", 5, 42, b"%Box")])
		check("%Unused", [])
		leaf.write_bytes(b"%Node = &type { value: i32 }\n")
		root.write_bytes(b'&import "leaf.xlls" as ns\n&import "leaf.xlls" { %Node }\n'
			b'@zero = global ns::%Node zeroinitializer\n'
			b'define void @visit(ptr(%Node) %arg, ptr(ns::%Node) %next) { &ret }\n')
		expected = [(root, "@zero", 3, 16, b"ns::%Node"), (root, "@visit", 4, 24, b"%Node"),
			(root, "@visit", 4, 41, b"ns::%Node")]
		check("%Node", expected)
		check("ns::%Node", expected)
		args = [driver, "inspect", root]
		plain = subprocess.check_output(args, env=env, timeout=15)
		focused = subprocess.check_output([*args, "--refs", "ns::%Node"], env=env, timeout=15)
		if (b'&import "leaf.xlls" as ns' not in plain or
				not focused.startswith(f"{leaf}:1:1  References to %Node\n".encode())):
			# Keep the registration list in ordinary text and lead focused text with its target.
			sys.exit(f"native_inspect_type_refs: unexpected import listing {plain} {focused}")
		inventory = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 0)
		detailed = report(subprocess.run([*args, "--refs", "ns::%Node", "--json"],
			env=env, capture_output=True, timeout=15), 0)
		if not inventory.get("imports") or any(detailed[key] != inventory[key] for key in
				("sources", "edges", "declarations", "imports")):
			# Both JSON modes retain the same source, declaration and import ordinals.
			sys.exit("native_inspect_type_refs: changed inspection inventory")
		error = report(subprocess.run([driver, "inspect", root, "--refs", "wrong::%Node", "--json"],
			env=env, capture_output=True, timeout=15), 1)
		if error["diagnostics"][0]["code"] != "unknown_reference_target" or "references" in error:
			# The shared physical type cannot grant an unregistered namespace.
			sys.exit(f"native_inspect_type_refs: unexpected qualified target {error}")
		api = base / "api.xlls"
		root.write_bytes(b'&import "api.xlls" { @active }\n')
		for registration, spelling in ((b'&include "leaf.xlls"', b"%Node"),
				(b'&import "leaf.xlls" as ty', b"ty::%Node")):
			# Prototype annotations resolve even when no operand activates the external.
			api.write_bytes(registration + b"\ndeclare void @active(" + spelling +
				b")\ndeclare void @inactive(" + spelling + b")\n")
			args = [driver, "inspect", root, "--refs", "%Node"]
			doc = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 0)
			active, inactive = doc["references"]
			text = subprocess.check_output(args, env=env, timeout=15)
			if (doc["declarations"][active["enclosing"]]["name"] != "@active" or "enclosing" in inactive or
					b"reference in @inactive" not in text or
					any(Path(doc["sources"][row["source"]]) != api or selected(api.read_bytes(), row) != spelling.decode()
						for row in (active, inactive))):
				# Omit an unavailable inventory position while retaining the authored site.
				sys.exit(f"native_inspect_type_refs: misplaced prototype annotations {active} {inactive}")


def inspect_selected_definition(driver, env, root):
	"""Compare one worker with ordinary expansion, then isolate broken bodies."""
	sidecar = root.with_suffix(".json")
	(root.parent / "data").write_bytes(b"xyz")
	source = """%Cell = &type { n: i32 }
&const Blob = &embed z"data"
&generic T
define internal ptr(&const T) @pass(ptr(&const T) %p) { &ret %p }
define i32 @cell.read(%Cell %c) { &ret %c/n }
define i32 @pick(%Cell %c) {
 %a = @pass<i8>(&Blob)
 %b = @pass<i8>(&"abc")
 &ret %c.read()
}
"""
	root.write_text(source)
	ir = subprocess.check_output([driver, "expand", root, "--report", sidecar], env=env, timeout=15)
	full = json.loads(sidecar.read_bytes())
	expected, = [row for row in full["functions"] if row["name"] == "@pick"]
	if not all(token in ir for token in (b"call ptr @pass", b"call i32 @cell.read", b"@.xllc.embed.", b"@.xllc.str.")):
		# The comparison needs both kinds of calls and both kinds of backing bytes.
		sys.exit(f"missing selected definition coverage: {ir}")

	def query(name, error=None):
		"""Collect the sidecar separately from the compact symbol document."""
		args = [driver, "inspect", root, "--symbol", name, "--json", "--report", sidecar]
		result = subprocess.run(args, env=env, capture_output=True, timeout=15)
		doc = report(result, 1 if error else 0)
		details = json.loads(sidecar.read_bytes())
		if error:
			# Preparation and body failures must keep their source diagnostic.
			if (doc["diagnostics"][0]["code"] != error or "symbol" in doc or details.get("functions") or
					details["diagnostics"][0]["code"] != error):
				# A failed worker cannot contribute a committed function.
				sys.exit(f"unexpected focused failure for {name}: {doc}, {details}")
		elif details["invocations"] or "usage" in doc or "references" in doc:
			# Focused inspection neither invokes LLVM nor publishes replay results.
			sys.exit(f"unexpected inspection work: {doc}, {details}")
		return details

	# Keep the callee edit the same width so the worker's location remains comparable.
	broken = source.replace("&ret %c/n", "&ret ~bad") + "define void @sibling() { ~x = ~x }\n"
	for text in (source, broken):
		# A call requires the callee signature even when its implementation is invalid.
		root.write_text(text)
		details = query("@pick")
		stats = details["stats"]["expansion"]
		if (details["functions"] != [expected] or stats["functions"] != 1 or stats["literals"] != 1 or
				stats["output"] != stats["largest"] or not stats["literal_bytes"]):
			# Discard the temporary definition before final module publication.
			sys.exit(f"wrong focused emission: {details}")
	focused = subprocess.run([driver, "inspect", root, "--symbol", "@pick", "--stats"],
		env=env, capture_output=True, timeout=15, check=True)
	if b"committed: functions=1 " not in focused.stderr or b"define external @pick" not in focused.stdout:
		# The text counters describe the same worker even without a sidecar.
		sys.exit(f"missing focused statistics: {focused}")
	query("@sibling", "unknown_binding")
	query("@cell.read", "unknown_binding")
	for suffix, code in (('&import "absent.xlls" as missing\n', "unreadable_source"),
			("define void @other() {\n", "unclosed_delimiter")):
		# The entire source graph must still prepare successfully before selection.
		root.write_text(source + suffix)
		query("@pick", code)
	(root.parent / "unused.ll").write_text("declare void @external()\n")
	root.write_text(broken + '&import "unused.ll" as dormant\n')
	for name in ("dormant::@external", "%Cell", "&Blob"):
		# Declarations without bodies never start an expansion phase.
		details = query(name)
		if "expansion" in details["stats"] or "functions" in details:
			# Even an empty worker would incorrectly publish expansion counters.
			sys.exit(f"unexpected worker for {name}: {details}")


def inspect_symbol_locals(driver, env, root):
	"""Preserve local type facts, lexical scopes and distinct same-name declarations."""
	source = b"""%Node = &type { n: i32 }
%Alias = &alias %Node
define i32 @read(i32 %arg) { &ret %arg }
define i32 @sample(&ref i32 ~arg, i1 %flag) {
 &alias %Local = i32
 ~x: %Local = 1
 ~z = @read(~x)
 ~z = 12
 &ref ~borrow: i32 = &addr(~x)
 %native = add i32 1, 2
 %typed: i32 = add i32 2, 3
 %known = @read(%typed)
 &if %flag {
  ~tmp: %Local = %known
 } &else {
  &alias %Local = ptr(%Alias)
  ~tmp: %Local = null
 }
 &ret ~z
}
"""
	root.write_bytes(source)
	args = [driver, "inspect", root, "--symbol", "@sample"]
	doc = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 0)
	text = subprocess.check_output(args, env=env, timeout=15)
	item = doc["symbol"]
	body = [item["body_range"][0] + 1, item["body_range"][1] - 1]
	params = item["parameters"]
	if ([(p["name"], p["mode"]) for p in params] != [("~arg", "&ref"), ("%flag", "ordinary")] or
			any(p["scope_range"] != body for p in params)):
		# Named parameters remain visible throughout the whole body.
		sys.exit(f"wrong parameter scope: {params}")
	rows = item["locals"]
	if [(r["name"], r["mode"], r["type"], r["inferred"]) for r in rows] != [
			("~x", "mutable", "i32", False), ("~z", "mutable", "i32", True),
			("~borrow", "&ref", "i32", False), ("%typed", "ssa", "i32", False),
			("%known", "ssa", "i32", True), ("~tmp", "mutable", "i32", False),
			("~tmp", "mutable", "ptr(%Node)", False)]:
		# Reassignment adds no binding and a raw native opcode supplies no type.
		sys.exit(f"wrong local facts: {rows}")
	for row in params + rows:
		# Every record navigates to its own declaration and half-open body interior.
		start, end = row["scope_range"]
		if (selected(source, row, "name_range") != row["name"] or row["name"] not in selected(source, row) or
				source[start - 1:start] != b"{" or source[end:end + 1] != b"}" or
				f"scope [{start}, {end})".encode() not in text):
			# Text and JSON share source byte coordinates.
			sys.exit(f"wrong local location: {row}, {text}")
	left, right = rows[-2:]
	if (any(row["scope_range"] != body for row in rows[:-2]) or
			left["scope_range"][1] >= right["scope_range"][0] or
			"~tmp: %Local = %known" not in selected(source, left, "scope_range") or
			"~tmp: %Local = null" not in selected(source, right, "scope_range") or
			text.count(b"local mutable ~tmp:") != 2 or b"%native" in text):
		# A shadowed alias changes only its own arm's resolved object type.
		sys.exit(f"lost sibling scope or inferred raw SSA: {text}")
	shallow = inspect_json(root)["declarations"][-1]
	if "locals" in shallow or any("scope_range" in p for p in shallow["parameters"]):
		# Definition-only fields must not change the ordinary interface schema.
		sys.exit(f"unexpected shallow observations: {shallow}")

	root.write_bytes(source.replace(b"~tmp: %Local = %known", b"~x: %Local = %known"))
	failed = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 1)
	if "symbol" in failed or failed["diagnostics"][0]["code"] != "duplicate_binding":
		# A live outer mutable binding cannot be redeclared or publish partial facts.
		sys.exit(f"lost active binding diagnostic: {failed}")

	args = [driver, "inspect", "tests/native/result_bindings.xlls", "--symbol", "@choose", "--json"]
	choice = report(subprocess.run(args, env=env, capture_output=True, timeout=15), 0)["symbol"]
	if ([(r["name"], r["type"], r["inferred"]) for r in choice["locals"]] != [("~item", "T", True)] * 2 or
			any(r["name_range"][1] >= r["scope_range"][0] for r in choice["locals"])):
		# A conditional payload exists only on the success edge.
		sys.exit(f"wrong condition scope: {choice}")


def inspect_symbol_calls(driver, env, root):
	"""Check call decisions in source order without admitting address operands."""
	(root.parent / "api.ll").write_text("declare void @physical(i32)\n&export @physical as @go\n")
	root.write_text("""&import "api.ll" as api
&import "api.ll" { @go }
%Cell = &type { n: i32 }
define void @later() { &ret }
define i32 @cell.read(%Cell %c) { &ret %c/n }
define i32 @same(i32 %a) { &ret %a }
declare void @sink(ptr)
define void @sample(i1 %flag, %Cell %c, ptr %fp) {
 &defer @later()
 @go(@same(%c.read()))
 call void @sink(ptr @later)
 call void %fp()
 call void @unknown()
 call void api::@go(i32 9)
 ; call void @ignored()
 call void @"later" ; keep the argument opener on a separate line
 ()
 &if %flag { &ret }
 &ret
}
""")

	def calls(path, name):
		"""Navigate every operand and available target back to its own source."""
		args = [driver, "inspect", path, "--symbol", name]
		doc = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 0)
		text = subprocess.check_output(args, env=env, timeout=15)
		rows = doc["symbol"]["calls"]
		sites = [row["range"][0] for row in rows]
		if sites != sorted(set(sites)):
			# Nested resolution and multiple cleanup exits cannot reorder or duplicate sites.
			sys.exit(f"wrong outgoing call order: {rows}")
		for row in rows:
			# The operand spelling is independent of its provider declaration.
			if selected(path.read_bytes(), row) != row["spelling"] or row["spelling"].encode() not in text:
				# Receiver ranges cover only the operation token.
				sys.exit(f"wrong outgoing call site: {row}, {text}")
			if "target" in row:
				# Inline signatures stop before the callee body.
				target = row["target"]
				data = Path(doc["sources"][target["source"]]).read_bytes()
				if (selected(data, target, "name_range") != target["name"] or "calls" in target or "locals" in target or
						any("scope_range" in p for p in target["parameters"]) or target["name"].encode() not in text):
					# A callee parameter cannot inherit the caller's scope.
					sys.exit(f"wrong outgoing target: {target}, {text}")
		return rows

	rows = calls(root, "@sample")
	if [(r["spelling"], r["kind"], r.get("target", {}).get("name")) for r in rows] != [
			("@later", "direct", "@later"), ("@go", "direct", "@physical"), ("@same", "direct", "@same"),
			("read", "receiver", "@cell.read"), ("@sink", "native", "@sink"), ("%fp", "indirect", None),
			("@unknown", "native", None), ("api::@go", "native", "@physical"), ('@"later"', "native", "@later")]:
		# The address passed to sink is not itself a call.
		sys.exit(f"wrong outgoing decisions: {rows}")
	if ([r["deferred"] for r in rows] != [True] + [False] * 8 or rows[1]["target"] != rows[7]["target"] or
			rows[2]["target"]["parameters"][0]["name"] != "%a" or rows[3]["target"]["return"]["spelling"] != "i32"):
		# The two aliases share one provider, while the defer is registered once.
		sys.exit(f"wrong call context: {rows}")
	root.write_text("""%R = type { i32 }
declare fastcc %R @make(i32)
define void @sample(ptr %fp) {
 %v = call fastcc %R (i32) @make(i32 1)
 %w = call fastcc %R (i32) %fp(i32 2)
 ret void
}
""")
	rows = calls(root, "@sample")
	if ([(r["spelling"], r["kind"]) for r in rows] != [("@make", "native"), ("%fp", "indirect")] or
			rows[0]["target"]["return"]["name"] != "%R" or "target" in rows[1]):
		# The calling convention precedes a named return type and function type group.
		sys.exit(f"named return type mistaken for a callee: {rows}")
	rows = calls(Path("tests/native/traits.xlls"), "@probe")
	if ([(r["spelling"], r["target"]["trait"]) for r in rows if r["kind"] == "trait"] !=
			[("equal", "%Key"), ("read", "%Key"), ("destroy", "%Destroy")] or
			rows[1]["target"]["outcome"] != "fallible" or rows[0]["target"]["parameters"][0]["mode"] != "&const"):
		# Contract signatures survive the worker's temporary Self substitution.
		sys.exit(f"wrong trait targets: {rows}")
	rows = calls(Path("tests/native/nested_propagation.xlls"), "@nested")
	if [(r["spelling"], r["use"]) for r in rows] != [
			("@check", "guard"), ("@number", "propagate"), ("@identity", "condition"),
			("@identity", "propagate"), ("@number", "propagate"), ("@sum", "ordinary"),
			("@identity", "propagate"), ("@number", "propagate")]:
		# Each nested status consumer belongs to its own source expression.
		sys.exit(f"wrong nested propagation: {rows}")


def inspect_symbol_operations(driver, env, root):
	"""Check canonical receiver association independently of body expansion."""
	def inventory(path, name):
		"""Read inline signatures without invoking LLVM."""
		args = [driver, "inspect", path, "--symbol", name, "--json"]
		return report(subprocess.run(args, env=env, capture_output=True, timeout=15), 0)["symbol"]

	buffer = inventory("src/lib/buffer.xlls", "%Buffer")
	if [op["operation"] for op in buffer["operations"]] != ["view", "append_byte", "append", "append_decimal", "destroy"] or buffer["helpers"]:
		# A conventional destructor needs no registration.
		sys.exit(f"unexpected buffer operations: {buffer}")

	root.write_text("""%"Pkg.Box" = &type { n: i32 }
%Alias = &alias %"Pkg.Box"
declare void @"pkg.box.Read"(&const %Alias)
declare void @pkg.box.set(ptr(%Alias))
declare void @pkg.box.destroy(&ref %Alias)
&builtin destroy
declare void @release(&ref %Alias)
declare void @unrelated(&ref %Alias)
declare void @pkg.box.make()
declare void @pkg.box.other(i32)
declare void @pkg.box.borrow(&const ptr(%Alias))
&generic T
declare T @pkg.box.get(%Alias, T)
define internal void @pkg.box.test(%Alias %b) { &ret @bad() }
""")
	alias = inventory(root, "%Alias")
	owner = inventory(root, '%"Pkg.Box"')
	ops = alias["operations"]
	helpers = alias["helpers"]
	if alias["canonical"] != owner["name"] or alias["name"] != "%Alias" or ops != owner["operations"] or helpers != owner["helpers"]:
		# Only the authored identity changes across an alias.
		sys.exit(f"lost alias association: {alias}")
	if [op["name"] for op in ops] != ['@"pkg.box.Read"', "@pkg.box.set", "@release", "@pkg.box.get", "@pkg.box.test"]:
		# Exclude unrelated functions even when their first parameter matches.
		sys.exit(f"unexpected receiver order: {ops}")
	if [op["operation"] for op in helpers] != ["destroy", "make", "other", "borrow"] or ops[2]["operation"] != ops[2]["builtin"] or ops[2]["builtin"] != "destroy":
		# Registered destruction wins over the conventional operation.
		sys.exit(f"incorrect operation precedence: {alias}")
	if ops[0]["parameters"][0]["mode"] != "&const" or ops[0]["linkage"] != "external" or ops[3]["generics"][0]["name"] != ops[3]["return"]["spelling"]:
		# Reuse authored parameter and return descriptors.
		sys.exit(f"incomplete inline signature: {ops}")
	data = root.read_bytes()
	# Navigate each signature and reject recursive expansion of the broken body.
	for row in ops + helpers:
		if row["source"] != 0 or selected(data, row, "name_range") != row["name"] or {"calls", "locals"} & row.keys():
			# Nested signatures have no caller or worker scope.
			sys.exit(f"unexpected associated signature: {row}")
	text = subprocess.check_output([driver, "inspect", root, "--symbol", "%Alias"], env=env, timeout=15)
	if b"operation destroy -> " not in text or b"helper make -> " not in text or text.count(b"@release") != 1 or b"@unrelated" in text:
		# Both renderers use the same inventory.
		sys.exit(f"unexpected associated text: {text}")

	header = """&generic T
%Box = &type { value: ptr(T) }
&generic T
%View = &alias %Box(T)
%Int = &alias %Box(i32)
"""
	generic = "&generic T\n&builtin destroy\ndeclare void @drop(&ref %Box(T))\n"
	special = "&builtin destroy\ndeclare void @drop(&ref %Box(i32))\n"
	conventional = "declare void @box.destroy(&ref %Box({}))\n"
	# Check coverage in both directions. Partial overlap leaves a fallback.
	for role, fallback, covered in (
			(generic, "&generic T\n" + conventional.format("T"), True),
			(special, conventional.format("i32"), True),
			(special, conventional.format("i64"), False),
			(special, "&generic T\n" + conventional.format("T"), False)):
		root.write_text(header + role + fallback + "declare void @box.read(%Box(i32))\n")
		# Open headers and aliases retain signatures for applicable specializations.
		for name in ("%Box", "%View", "%Int"):
			symbol = inventory(root, name)
			shadowed = covered or name == "%Int"
			expected = ["@drop", "@box.read"] if shadowed else ["@drop", "@box.destroy", "@box.read"]
			if ([row["name"] for row in symbol["operations"]] != expected or
					[row["name"] for row in symbol["helpers"]] != (["@box.destroy"] if shadowed else [])):
				# A registration must cover the entire queried receiver or fallback.
				sys.exit(f"wrong generic destruction precedence for {name}: {symbol}")

	(root.parent / "type.xlls").write_text("%Box = &type { n: i32 }\n")
	include = '&include "type.xlls"\n'
	(root.parent / "raw.xlls").write_text(include + "declare i32 @box.read(ptr)\n")
	(root.parent / "typed.xlls").write_text(include + "declare i32 @box.read(ptr(%Box))\n")
	imports = '&import "raw.xlls" as a\n&import "typed.xlls" as b\n'
	# Activation may coalesce the LLVM declaration but never its source views.
	for body in ("", "define i32 @run(ptr(%Box) %p) {\n %v = a::@box.read(%p)\n &ret b::@box.read(%p)\n}\n"):
		root.write_text(include + imports + body)
		symbol = inventory(root, "%Box")
		if ([row["source"] for row in symbol["operations"]] != [3] or
				[row["source"] for row in symbol["helpers"]] != [2]):
			# Preserve the typed operation even when the opaque view emits first.
			sys.exit(f"lost provider contracts: {symbol}")

	# Compare the inspected candidate to an actual receiver in the same root.
	for name, reason in (("%Box", "inaccessible"), ("a::%Box", "other_candidate"), ("b::%Box", "namespace")):
		root.write_text(include + imports + f"define i32 @run(ptr({name}) %p) {{ &ret %p.read() }}\n")
		op, = inventory(root, name)["operations"]
		if op["reason"] != reason or op["eligible"] != (reason == "namespace"):
			# A physical symbol visible through one provider grants no other view.
			sys.exit(f"wrong root eligibility for {name}: {op}")
		if op["eligible"]:
			# The selected provider must supply the actual call contract.
			call, = inventory(root, "@run")["calls"]
			if call["target"]["source"] != op["source"] or call["target"]["range"] != op["range"]:
				# Provider IDs are stable across focused inspections.
				sys.exit(f"wrong provider: {op}, {call}")
		else:
			# Failed lookup must not silently activate the typed alternative.
			failed = subprocess.run([driver, "inspect", root, "--symbol", "@run", "--json"], env=env, capture_output=True, timeout=15)
			if not failed.returncode or not json.loads(failed.stdout)["diagnostics"]:
				# The real call should diagnose a missing import or invalid receiver.
				sys.exit(f"unexpected receiver success for {name}: {failed}")

	# A source alias can inherit a producer or use a root selection.
	for directives, target, reason in ((imports, "b::%Box", "namespace"), ('&import "typed.xlls" { @box.read }\n', "%Box", "selective")):
		root.write_text(include + directives + f"%Alias = &alias {target}\ndefine i32 @run(ptr(%Alias) %p) {{ &ret %p.read() }}\n")
		op, = inventory(root, "%Alias")["operations"]
		call, = inventory(root, "@run")["calls"]
		if not op["eligible"] or op["reason"] != reason or op["source"] != call["target"]["source"]:
			# Checking an alias must not erase the actual operation's provider.
			sys.exit(f"unexpected alias eligibility: {op}, {call}")

	(root.parent / "pointer.xlls").write_text(include + "%P = &alias ptr(%Box)\ndeclare i32 @box.get(ptr(%Box))\n")
	# The namespace can attach to the pointer alias or its pointee.
	for target in ("ns::%P", "ptr(ns::%Box)"):
		root.write_text(f'&import "pointer.xlls" as ns\n%Local = &alias {target}\ndefine i32 @run(%Local %p) {{ &ret %p.get() }}\n')
		op, = inventory(root, "%Local")["operations"]
		call, = inventory(root, "@run")["calls"]
		if (not op["eligible"] or op["reason"] != "namespace" or op["source"] != call["target"]["source"] or
				op["range"] != call["target"]["range"]):
			# Resolving the owner must preserve the original pointer provenance.
			sys.exit(f"lost pointer alias provider for {target}: {op}, {call}")

	root.write_text(header + generic + conventional.format("i32") + """&generic T, U
declare T @box.map(&const %Box(T), ptr(T), U)
declare void @"box.quoted"(%Int)
define void @run(&ref %Int ~x) {
	~x.destroy()
	&ret
}
""")
	symbol = inventory(root, "%Int")
	drop, mapping, quoted = symbol["operations"]
	call, = inventory(root, "@run")["calls"]
	if (drop["reason"] != "builtin" or not drop["eligible"] or drop["name"] != call["target"]["name"] or
			symbol["helpers"][0]["eligible"] or quoted["eligible"] or quoted["reason"] != "ineligible_call"):
		# A role wins before name lookup. Quoted local functions require native syntax.
		sys.exit(f"wrong builtin or shorthand eligibility: {symbol}")
	if (mapping["reason"] != "ordinary" or not mapping["eligible"] or mapping["return"]["spelling"] != "T" or
			mapping["specialized"] != {"return": "i32", "parameters": ["%Box(i32)", "ptr(i32)", "U"]}):
		# Project known receiver arguments without inventing evidence for U.
		sys.exit(f"wrong generic projection: {mapping}")
	text = subprocess.check_output([driver, "inspect", root, "--symbol", "%Int"], env=env, timeout=15)
	if b"eligible builtin" not in text or b"specialized (%Box(i32), ptr(i32), U) -> i32" not in text:
		# Human-readable reports retain the same partially bound signature.
		sys.exit(f"missing specialization: {text}")

def inspect_symbol_cleanup(driver, env, root):
	"""Check existing cleanup sites without executing a single path."""
	def definition(path, name):
		"""Retain original offsets for the selected function."""
		args = [driver, "inspect", path, "--symbol", name, "--json"]
		return report(subprocess.run(args, env=env, capture_output=True, timeout=15), 0)["symbol"]

	def exits(log):
		"""Read ordered action references independently of transition events."""
		return [(event["kind"], [step["action"] for step in event["steps"]]) for event in log["events"] if "steps" in event]

	pilot = Path("src/module/edits.xlls")
	item = definition(pilot, "@edits.incoming")
	log = item["cleanup"]
	action, = log["actions"]
	if (action["id"] != 1 or action["kind"] != "defer" or action["filter"] != "always" or action["target"] != "@buffer.destroy" or
			selected(pilot.read_bytes(), action) != "&defer @buffer.destroy(~name)" or action["scope_range"] != item["locals"][0]["scope_range"] or
			exits(log) != [("try_failure", [1]), ("return", [1])] or sum(call["deferred"] for call in item["calls"]) != 1):
		# Two static paths share one registration and one outgoing signature.
		sys.exit(f"unexpected R7 cleanup: {log}")
	text = subprocess.check_output([driver, "inspect", pilot, "--symbol", "@edits.incoming"], env=env, timeout=15)
	if text.count(b"cleanup #1 defer @buffer.destroy") != 1 or text.count(b"-> #1 direct") != 2:
		# Replaying the saved call never duplicates its action.
		sys.exit(f"unexpected R7 cleanup text: {text}")

	# A nested rejection and two return outcomes share the same four registrations.
	boolean = Path("tests/native/boolean_defer.xlls")
	item = definition(boolean, "@dynamic")
	log = item["cleanup"]
	events = log["events"]
	if ([a.get("filter") for a in log["actions"]] != ["always", "success", None, "failure"] or
			sum(call["deferred"] for call in item["calls"]) != 3 or
			selected(boolean.read_bytes(), log["actions"][1]) != "&defer(success) @record(2)" or
			exits(log) != [("try_failure", [4, 3, 1]), ("return", [3, 2, 1]), ("return", [4, 3, 1])] or
			[e["outcome"] for e in events] != ["failure", "success", "failure"] or
			events[0]["range"] == events[1]["range"] or events[1]["range"] != events[2]["range"]):
		# Distinguish alternatives by outcome while retaining the authored return range.
		sys.exit(f"unexpected boolean cleanup: {log}")
	text = subprocess.check_output([driver, "inspect", boolean, "--symbol", "@dynamic"], env=env, timeout=15)
	if (text.count(b"cleanup #") != 4 or b"defer @record filter failure" not in text or
			b"static return outcome success -> #3 available" not in text or
			b"static return outcome failure -> #4 direct" not in text):
		# Text and JSON expose the same alternatives and registration identities.
		sys.exit(f"unexpected boolean cleanup text: {text}")
	log = definition(Path("tests/fixtures/bootstrap/conditional_defer.xlls"), "@literal")["cleanup"]
	if exits(log) != [("return", []), ("return", [1])] or [e["outcome"] for e in log["events"]] != ["success", "failure"]:
		# Keep the empty success path visible even when only failure has a call.
		sys.exit(f"unexpected skipped cleanup: {log}")
	for path, name, outcomes in (
		(boolean, "@ordinary", ["either"]),
		(boolean, "@literal", ["failure", "success", "failure"]),
		(Path("tests/native/conditional_defer.xlls"), "@mixed", ["failure", "success"]),
		(Path("tests/native/conditional_defer.xlls"), "@maybe", ["failure", "success"]),
	):
		# Literal returns are direct and successful false payloads still select success.
		log = definition(path, name)["cleanup"]
		if [e["outcome"] for e in log["events"] if "steps" in e] != outcomes:
			# A shared dynamic exit must never imply guaranteed success.
			sys.exit(f"unexpected outcomes for {name}: {log}")

	defer = Path("tests/native/defer.xlls")
	log = definition(defer, "@iterations")["cleanup"]
	if (any(e["outcome"] != "success" for e in log["events"]) or
			exits(log) != [("continue", [3, 2]), ("break", [4, 2]), ("fallthrough", [2]), ("return", [1])] or
			selected(defer.read_bytes(), log["events"][2]) != "}" or len({tuple(row["scope_range"]) for row in log["actions"]}) != 4):
		# Inner transfers replay only the suffix above the loop mark.
		sys.exit(f"wrong iteration suffix: {log}")
	log = definition(defer, "@capture")["cleanup"]
	if [row["target"] for row in log["actions"]] != ["@record", "@record", '@"finish cell"']:
		# Neither a nested argument nor a receiver spelling replaces the actual target.
		sys.exit(f"wrong deferred targets: {log}")

	owners = Path("tests/native/owner_parameters.xlls")
	log = definition(owners, "@prepare")["cleanup"]
	first, second = log["actions"]
	events = log["events"]
	if ("outcome" in events[0] or not first["live_flag"].startswith("%") or "live_flag" in second or
			[row["kind"] for row in events] != ["reserve_own", "try_failure", "transfer_entry", "try_failure", "return"] or
			events[1]["range"] == events[3]["range"] or events[1]["steps"][-1]["state"] != "available" or
			events[3]["steps"][-1]["state"] != "moved" or exits(log)[0][1] != [2, 1]):
		# A later argument can fail before the caller releases the resource.
		sys.exit(f"wrong argument cleanup: {log}")
	log = definition(owners, "@pair")["cleanup"]
	if (any(row["kind"] != "provisional" or "live_flag" in row for row in log["actions"][:2]) or
			exits(log) != [("try_failure", []), ("return", [4, 3])]):
		# The callee cannot destroy a provisional snapshot on rejection.
		sys.exit(f"wrong provisional cleanup: {log}")
	first = definition(owners, "@generic")["cleanup"]["actions"][0]
	if first["target"] != "%Destroy" or first["slot"] != 0:
		# Generic dispatch retains the declaring contract and method index.
		sys.exit(f"missing cleanup witness: {first}")

	root.write_text("""%R = &type { n: i32 }
&builtin destroy
declare void @drop(&ref %R)
declare !void @adopt(&take %R)
define void @test(&own %R ~r) {
	&if @adopt(&move ~r) { } &else { }
	&ret
}
""")
	log = definition(root, "@test")["cleanup"]
	if ([row["kind"] for row in log["events"]] != ["reserve_take", "accept_success", "join_possibly_moved", "return"] or
			log["events"][-1]["steps"] != [{"action": 1, "state": "possibly_moved"}] or "live_flag" not in log["actions"][0]):
		# Static cleanup preserves the runtime test on a mixed ownership join.
		sys.exit(f"lost conditional transfer: {log}")

def native_inspect_symbol():
	"""Select one authored symbol without LLVM or external activation."""
	driver = build / "xllc"
	env = {**os.environ, "PATH": str(build / "no-tools"), "LLVM_BIN": str(build / "no-tools")}
	with tempfile.TemporaryDirectory(dir=build) as directory:
		base = Path(directory).resolve()
		root = base / "root.xlls"
		api = base / "api.ll"
		api.write_text('declare i32 @physical(i32)\n&export @physical as @go\n')
		leaf = base / "leaf.xlls"
		leaf.write_text("""%Node = &type { n: i32 }
%Alias = &alias %Node
%Native = type opaque
&generic T
%Box = &type { item: ptr(T) }
&generic T
%Wrap = &alias ptr(%Box(T))
%Outer = &alias %Wrap(%Alias)
&const Status.Success = 7
&enum Status { Zero, One }
private &enum Secret { Hidden }
@store = internal global i32 1
define private void @"hello.world"() { &ret }
""")
		root.write_text('&import "api.ll" as api\n&import "api.ll" { @go }\n&import "leaf.xlls" as ns\n')

		def symbol(name, expected, fragment):
			"""Check both renderings and navigate the original name even through aliases."""
			args = [driver, "inspect", root, "--symbol", name]
			doc = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 0)
			text = subprocess.check_output(args, env=env, timeout=15)
			if set(doc) != {"success", "diagnostics", "sources", "symbol"} or fragment not in text or b"edge " in text:
				# Focused output should never include the graph or unrelated declarations.
				sys.exit(f"unexpected symbol report for {name}: {doc}, {text}")
			item = doc["symbol"]
			path = Path(doc["sources"][item["source"]])
			if (item["kind"] != expected or selected(path.read_bytes(), item, "name_range") != item["name"] or
					not text.startswith(os.fsencode(path) + b":")):
				# Navigation must name the authored interface, even in a provider.
				sys.exit(f"wrong symbol location for {name}: {item}, {text}")
			return item

		external = symbol("api::@go", "function", b"declare external @physical -> i32")
		if (external["definition"] or "body_range" in external or "locals" in external or
				"scope_range" in external["parameters"][0] or external["parameters"][0]["type"]["spelling"] != "i32" or
				any(symbol(name, "function", b"@physical") != external for name in ("@go", "@physical", 'api::@"go"'))):
			# Querying a dormant external never needs an active LLVM owner.
			sys.exit(f"wrong external identity: {external}")
		helper = symbol("@hello.world", "function", b'define private @"hello.world"')
		if not helper["definition"] or "body_range" not in helper or symbol('@"hello.world"', "function", b"private") != helper:
			# Both spellings must select the same authored definition.
			sys.exit(f"wrong quoted helper: {helper}")
		symbol("@store", "global", b"internal global @store")
		symbol("%Native", "type", b"%Native = type opaque")
		symbol('ns::%"Node"', "type", b"field n: i32")
		alias = symbol("ns::%Outer", "alias", b"&alias %Outer = %Wrap(%Alias)\n  canonical ptr(%Box(%Node))")
		if alias["canonical"] != "ptr(%Box(%Node))" or alias["target"]["arguments"][0]["name"] != "%Alias":
			# The written argument retains its own identity alongside the expanded type.
			sys.exit(f"wrong nested alias: {alias}")
		symbol("&Status.Success", "constant", b"&const Status.Success = 7")
		owner = symbol("ns::&Status", "enum", b"&enum Status")
		member = symbol("&Status::One", "enum_member", b"&Status::One = 1")
		if (member != symbol("ns::&Status::One", "enum_member", b"&Status::One = 1") or
				member["owner_range"] != owner["name_range"] or member["range"] != owner["members"][1]["range"] or
				member["value"] != "1" or "members" in member):
			# Siblings belong to an owner query only.
			sys.exit(f"wrong member report: {member}")
		root.write_text(root.read_text() + 'declare void @many()\ndeclare void @many()\n')
		for name in ("@many", "@absent", "ns::&Secret", "&Status.One", "other::%Node", ""):
			# Error envelopes never include partial source inventories or symbols.
			args = [driver, "inspect", root, "--symbol", name]
			doc = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 1)
			text = subprocess.run(args, env=env, capture_output=True, timeout=15)
			code = "ambiguous_reference_target" if name == "@many" else "unknown_reference_target"
			if (set(doc) != {"success", "diagnostics"} or doc["diagnostics"][0]["code"] != code or
					text.returncode != 1 or text.stdout or code.encode() not in text.stderr):
				# Text and JSON must agree even when the target has no source site.
				sys.exit(f"wrong symbol error for {name}: {doc}, {text}")

		inspect_selected_definition(driver, env, root)
		inspect_symbol_locals(driver, env, root)
		inspect_symbol_calls(driver, env, root)
		inspect_symbol_operations(driver, env, root)
		inspect_symbol_cleanup(driver, env, root)

def native_inspect_refs():
	"""Find individual authored sites with no LLVM tools or linker available."""
	driver = build / "xllc"
	env = {**os.environ, "PATH": str(build / "no-tools"), "LLVM_BIN": str(build / "no-tools")}
	with tempfile.TemporaryDirectory(dir=build) as directory:
		base = Path(directory).resolve()
		root = base / "root.xlls"

		def refs(name, status=0):
			"""Require stable locations, enclosing inventory positions and text output."""
			args = [driver, "inspect", root, "--refs", name]
			doc = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), status)
			text = subprocess.run(args, env=env, capture_output=True, timeout=15)
			if status:
				# Failed queries must not leak a partial inventory.
				error, = doc["diagnostics"]
				if text.returncode != status or error["code"].encode() not in text.stderr or "references" in doc or "sources" in doc:
					# Both projections should preserve the target diagnostic.
					sys.exit(f"native_inspect_refs: inconsistent error {doc} {text}")
				return error["code"]
			if text.returncode or text.stderr or b"References to " not in text.stdout or "usage" in doc:
				# Focused text is independent of the ordinary inventory listing.
				sys.exit(f"native_inspect_refs: unexpected response {text}")
			target = doc["target"]
			data = Path(doc["sources"][target["target_source"]]).read_bytes()
			if data[slice(*target["target_range"])] != target["name"].encode():
				# The target range belongs to the provider even for an alias.
				sys.exit(f"native_inspect_refs: target mismatch {target}")
			actual = []
			for row in doc["references"]:
				item = doc["declarations"][row["enclosing"]]
				start, end = row["range"]
				lo, hi = item["range"]
				if (row["source"] != item["source"] or
						not lo <= start < end <= hi or
						b" in " + item["name"].encode() + b"\n" not in text.stdout):
					# A callback in a global is enclosed by that global, never the next function.
					sys.exit(f"native_inspect_refs: mismatched enclosing declaration {row} {item}")
				actual.append((item["name"], row["kind"], start, end))
			order = [(r["source"], r["range"]) for r in doc["references"]]
			if order != sorted(order):
				# Receiver discovery precedes replay but cannot reorder the final sites.
				sys.exit(f"native_inspect_refs: unstable site ordering {order}")
			callers = {owner for owner, kind, _, _ in actual if kind == "call"}
			files = {source for source, _ in order}
			summary = ", ".join(f"{n} {label}{'s' if n != 1 else ''}" for n, label in
				((len(actual), "site"), (len(callers), "caller"), (len(files), "file")))
			if not text.stdout.endswith((summary + "\n").encode()):
				# Repetition and callbacks affect site totals independently of callers.
				sys.exit(f"native_inspect_refs: wrong summary {text.stdout}")
			return sorted(actual)

		source = ('; 雪 @visit\r\n@callback = constant ptr @visit\n@text = constant [6 x i8] c"@visit"\n'
			'define void @visit() {\n  @visit()\n  &ret\n}\n'
			'define void @one() {\n  @visit()\n  @visit()\n  &defer @visit()\n  &ret\n}\n'
			'define void @two() {\n  call void @visit()\n  ret void\n}\n'
			'declare void @idle()\n@early = global ptr @cell.read\n%Cell = &type { value: i32 }\n'
			'define i32 @cell.read(%Cell %v) {\n  &ret 1\n}\n'
			'define i32 @read(%Cell %v) {\n  &ret %v.read()\n}\n').encode()
		root.write_bytes(source)
		positions = [m.start() for m in re.finditer(b"@visit", source)]
		expected = sorted((owner, "address" if owner == "@callback" else "call", pos, pos + 6) for owner, pos in zip(
			["@callback", "@visit", "@one", "@one", "@one", "@two"], [positions[1], *positions[4:]], strict=True))
		actual = refs("@visit")
		if actual != expected or refs("@idle") != []:
			# Preserve repeated, recursive and deferred calls but skip opaque text and declarations.
			sys.exit(f"native_inspect_refs: wrong local references {actual} expected {expected}")
		start = source.index(b".read()", source.index(b"@read("))
		receiver = refs("@cell.read")
		early = source.index(b"@cell.read")
		if receiver != [("@early", "address", early, early + 10), ("@read", "call", start + 1, start + 5)]:
			# A resolved receiver points at its operation, without the base expression.
			sys.exit(f"native_inspect_refs: unexpected operation {receiver}")
		if refs("@absent", 1) != "unknown_reference_target":
			# Missing names are different from unused declarations.
			sys.exit("native_inspect_refs: missing target accepted")
		if refs("@callback", 1) != "unknown_reference_target":
			# A global pointer is not a function target.
			sys.exit("native_inspect_refs: accepted global target")
		root.write_text('declare void @many()\ndeclare void @many()\n')
		if refs("@many", 1) != "ambiguous_reference_target":
			# A physical symbol cannot choose between authored prototypes.
			sys.exit("native_inspect_refs: ambiguous target accepted")
		(base / "api.ll").write_text('declare void @physical()\n&export @physical as @go\n')
		source = (b'&import "api.ll" { @go }\n&import "api.ll" as api\n'
			b'@addr = global ptr api::@go\ndefine void @run() {\n  @go()\n  &ret\n}\n')
		root.write_bytes(source)
		ns, alias = source.index(b"api::@go"), source.index(b"@go()")
		actual = refs("@physical")
		if refs("@go") != actual or refs("api::@go") != actual:
			# Querying the root alias and its qualified export selects the same authored target.
			sys.exit("native_inspect_refs: mismatched root aliases")
		if actual != [("@addr", "address", ns, ns + 8), ("@run", "call", alias, alias + 3)]:
			# Import clauses register spellings and must not appear as uses.
			sys.exit(f"native_inspect_refs: wrong imported sites {actual}")
		root.write_text('&import "api.ll" as api\n')
		if refs("api::@go") != []:
			# Resolving the query alone must not activate a provider or invent a use.
			sys.exit("native_inspect_refs: unused provider generated a site")

		source = (b'declare void @visit()\ndeclare void @save(ptr)\n'
			b'define void @run() {\n  call void @visit ; trivia\n  ()\n  call void @visit\n  ()\n  ret void\n}\n'
			b'define void @register() {\n  call void @save(ptr @visit)\n  ret void\n}\n')
		root.write_bytes(source)
		first, second, callback = [m.start() for m in re.finditer(b"@visit", source)][1:]
		actual = refs("@visit")
		if actual != [("@register", "address", callback, callback + 6),
				("@run", "call", first, first + 6), ("@run", "call", second, second + 6)]:
			# Native argument groups can follow trivia, while passing a callback is an address use.
			sys.exit(f"native_inspect_refs: wrong native roles {actual}")

		for fixture, target, spelling, count in (
			("native/generic_calls", "@pass", b"@pass", 2),
			("native/generic_calls", "@increment", b"@increment", 1),
			("run/generic_receivers", "@data.cell.stride", b"stride", 2),
		):
			# Exercise nested type groups and receiver dispatch with explicit arguments.
			root = Path(f"tests/{fixture}.xlls").resolve()
			source = root.read_bytes()
			actual = refs(target)
			if len(actual) != count or any(owner != "@main" or kind != "call" or source[start:end] != spelling
					for owner, kind, start, end in actual):
				# The range excludes the type list and the call's argument group.
				sys.exit(f"native_inspect_refs: wrong generic call sites for {target} {actual}")


def inspect_usage_guidance(driver, env, base):
	"""Check advice against actual provider contracts in the requester's directory."""
	consumer = base / "application"
	consumer.mkdir()
	root = consumer / "main.xlls"
	api = base / "provider.xlls"
	leaf = base / "values.xlls"

	def audit(source):
		"""Collect only this requester's suggestions without any LLVM tools."""
		root.write_text(source)
		result = subprocess.run([driver, "inspect", root, "--usage", "--json"], env=env, capture_output=True, timeout=15)
		doc = report(result, 0)
		return doc, [group for group in doc["suggestions"] if group["source"] == 0]

	leaf.write_text("%Cell = &type { n: i32 }\ndeclare i32 @cell.read(ptr(%Cell))\n"
		"declare void @public()\ndefine internal void @local() { &ret }\ndefine private void @secret() { &ret }\n")
	api.write_text('&include "values.xlls"\ndeclare void @physical()\n&export @physical as @go\n')
	source = ('&include "../provider.xlls"\n@p = global ptr @public\n@q = global ptr @local\n'
		'@r = global ptr @physical\ndefine i32 @run(ptr(%Cell) %p) { &ret %p.read() }\n')
	doc, groups = audit(source)
	forms = {(row["kind"], row["path"]): row["names"] for row in groups}
	if (set(forms) != {("selective", "../values.xlls"), ("include", "../values.xlls")} or
			set(forms["selective", "../values.xlls"]) != {"%Cell", "@cell.read", "@public"} or
			forms["include", "../values.xlls"] != ["@local"]):
		# A private function and a hidden physical spelling must not enter the list.
		sys.exit(f"invalid guidance: {groups}")
	mapped, = [row for row in doc["usage"] if row["name"] == "@physical"]
	if mapped["exposed"] != "@go" or mapped["guidance"] != "renamed_export":
		# Editing only the import would leave the wrong physical operand.
		sys.exit(f"wrong hidden name: {mapped}")
	names = ", ".join(forms["selective", "../values.xlls"])
	audit(f'&import "../values.xlls" {{ {names} }}\n' + source)

	# Select the same exported alias with and without a namespace.
	for directive, prefix, kind in (("as api", "api::", "namespace"), ('{ @"go", %Cell, @cell.read }', "", "selective")):
		source = (f'&import "../provider.xlls" {directive}\n@p = global ptr {prefix}@go\n'
			f'define i32 @run(ptr({prefix}%Cell) %p) {{\n ~v: ptr({prefix}%Cell) = %p\n &ret %p.read()\n}}\n')
		doc, groups = audit(source)
		rows = [row for row in doc["usage"] if row["source"] == 0]
		if (groups or len(rows) != 3 or {row["exposed"] for row in rows} != {"@go", "%Cell", "@cell.read"} or
				any(row["kind"] != kind or Path(doc["sources"][row["provider_source"]]) != api for row in rows) or
				any(row.get("namespace", "") != prefix.rstrip(":") for row in rows)):
			# One type occurs both before and after the selection table freezes.
			sys.exit(f"lost public registration: {rows}, {groups}")

	# Two providers can expose a shared operation through independent namespaces.
	other = base / "other.xlls"
	other.write_text('&include "values.xlls"\n')
	doc, groups = audit('&import "../provider.xlls" as a\n&import "../other.xlls" as b\n'
		'@p = global ptr a::@cell.read\n@q = global ptr a::@cell.read\n'
		'define i32 @get(ptr(b::%Cell) %p) { &ret %p.read() }\n')
	reads = [(row["namespace"], Path(doc["sources"][row["provider_source"]]), "receiver_range" in row)
		for row in doc["usage"] if row["name"] == "@cell.read"]
	if groups or sorted(reads) != [("a", api, False), ("b", other, True)]:
		# An earlier address through a must never absorb the call through b.
		sys.exit(f"merged receiver bindings: {reads}, {groups}")

	# Keep both public names when two wrappers project one physical function.
	api.write_text('&include "values.xlls"\n&export @public as @first\n')
	other.write_text('&include "values.xlls"\n&export @public as @second\n')
	for left, right, a, b in (("as a", "as b", "a::", "b::"), ("{ @first }", "{ @second }", "", "")):
		doc, groups = audit(f'&import "../provider.xlls" {left}\n&import "../other.xlls" {right}\n'
			f'@p = global ptr {a}@first\n@q = global ptr {b}@second\n@r = global ptr {b}@second\n')
		names = [(row["exposed"], Path(doc["sources"][row["provider_source"]]))
			for row in doc["usage"] if row["name"] == "@public"]
		if groups or names != [("@first", api), ("@second", other)]:
			# Deduplicate repeated uses only within the original binding.
			sys.exit(f"merged export bindings: {names}, {groups}")

	# Incompatible views can coexist behind independent namespaces.
	leaf.write_text("declare i32 @read(ptr(i32))\n")
	api.write_text("declare i32 @read(ptr(i8))\n")
	doc, groups = audit('&include "../values.xlls"\n&import "../provider.xlls" as alt\n'
		'@p = global ptr @read\n@q = global ptr alt::@read\n')
	if groups or not any(row.get("guidance") == "separate_namespaces" for row in doc["usage"]):
		# Sharing a lowered pointer ABI does not make the contracts interchangeable.
		sys.exit(f"ambiguous suggestion: {doc['usage']}, {groups}")

	# An inferred private payload can carry a private destructor across files.
	doc = report(subprocess.run([driver, "inspect", "tests/native/contracts/root.xlls", "--usage", "--json"],
		env=env, capture_output=True, timeout=15), 0)
	dep, = doc["behavior"]
	if (dep["kind"] != "destruction" or dep["name"] != "@drop" or dep["source"] != 0 or
			selected(Path(doc["sources"][dep["provider_source"]]).read_bytes(), dep, "provider_range") != "&builtin destroy" or
			any(row["name"] in ("@drop", "%H") for row in doc["usage"]) or doc["suggestions"]):
		# The concrete role must remain separate from selectable names.
		sys.exit(f"wrong inferred dependency: {doc}")

def native_inspect_usage():
	"""Audit explicit cross-file uses with the real emitter and no external tools."""
	driver = build / "xllc"
	env = {**os.environ, "PATH": str(build / "no-tools"), "LLVM_BIN": str(build / "no-tools")}
	with tempfile.TemporaryDirectory(dir=build) as directory:
		base = Path(directory).resolve()
		root, mid, leaf, peer, api = [base / name for name in ("root.xlls", "mid.xlls", "leaf.xlls", "peer.xlls", "api.ll")]
		root.write_bytes(('; 雪\r\nsource_filename = "usage"\n&include "mid.xlls"\n&include "peer.xlls"\n'
			'@x = global i32 &Code::Next\n@more = global i32 &Code::First\n'
			'@z = global ptr @"remote"\n@local = global ptr @z\n@indirect = global ptr @direct\n'
			'declare void @open()\n@callback = global ptr api::@open\n&import "api.ll" as api\n'
			'@early = global ptr @cell.read\n%Touch = &trait { void @touch(&ref Self) }\n'
			'define i32 @read(%Cell %v) {\n  &ret %v.read()\n}\n'
			'define i32 @raw(i32 %cell.read) {\n  %sum = add i32 %cell.read, &Code::Next\n  ret i32 %sum\n}\n'
			'@text = constant [8 x i8] c"@sibling" ; @hidden\n').encode())
		mid.write_text('&include "leaf.xlls"\ndeclare void @direct()\n@link = global ptr @sibling\n'
			'@also = global ptr @hidden\ndefine i32 @via(%Cell %v) {\n  &ret %v.read()\n}\n')
		leaf.write_text('&enum Code { First, Next }\n%Cell = &type { value: i32 }\n%cell.read = type opaque\n'
			'declare void @remote()\ndefine i32 @cell.read(%Cell %cell) {\n  %v = extractvalue %Cell %cell, 0\n  ret i32 %v\n}\n')
		peer.write_text('declare void @sibling()\ndeclare void @touch()\n@hidden = private global i8 0\n')
		api.write_text('declare void @open()\n')
		args = [driver, "inspect", root, "--usage"]
		# Raw references now fail before an incomplete usage inventory can escape.
		error = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 1)
		if [row["code"] for row in error["diagnostics"]] != ["missing_import", "private_access"] or "usage" in error:
			# Report both independent global initializers in declaration order.
			sys.exit(f"native_inspect_usage: wrong raw diagnostics {error}")
		mid.write_text('&include "peer.xlls"\n' + mid.read_text())
		peer.write_text(peer.read_text().replace("private global", "internal global"))
		text = subprocess.check_output(args, env=env, timeout=15)
		machine = subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15)
		doc = report(machine, 0)
		if (text != subprocess.check_output(args, env=env, timeout=15) or
				machine.stdout != subprocess.check_output([*args, "--json"], env=env, timeout=15)):
			# Hash storage and replay order must not affect either projection.
			sys.exit("native_inspect_usage: unstable report")
		rows = doc.pop("usage")
		doc.pop("suggestions")
		doc.pop("behavior")
		read, = [row for row in rows if row["source"] == 0 and row["name"] == "@cell.read"]
		if (selected(root.read_bytes(), read) != "@cell.read" or read["receiver"] != "@cell.read" or
				selected(root.read_bytes(), read, "receiver_range") != "read" or read["receiver_range"][0] <= read["range"][1]):
			# The earlier address still owns the grouped range, independently of receiver evidence.
			sys.exit(f"native_inspect_usage: hidden receiver {read}")
		if doc != inspect_json(root):
			# Running pass two must preserve the shallow inventory.
			sys.exit("native_inspect_usage: changed shallow inventory")
		files = list(map(Path, doc["sources"]))
		actual = []
		for row in rows:
			# Navigate using only original bytes and public declaration positions.
			source, target = files[row["source"]], files[row["target_source"]]
			site = selected(source.read_bytes(), row)
			name = selected(target.read_bytes(), row, "target_range")
			actual.append((source, site, target, name, row.get("reason", row["kind"])))
			if row["kind"] == "namespace":
				# The provider shares an ordinary LLVM owner, but keeps its own candidate.
				if "declaration" in row or row["candidate"] < len(doc["declarations"]):
					# A reused prototype cannot masquerade as an ordinary output row.
					sys.exit(f"native_inspect_usage: lost authored prototype {row}")
			else:
				# Resolve an individual enum member through its owner.
				item = doc["declarations"][row["declaration"]]
				if "member" in row:
					# Members inherit the declaration's source.
					item = item["members"][row["member"]]
				if item["name_range"] != row["target_range"]:
					# Raw gaps in the module cannot count as public declarations.
					sys.exit(f"native_inspect_usage: target mismatch {row}")
			if row["range"][0] != source.read_bytes().index(site.encode()):
				# The earlier address beats a later receiver observation for the same target.
				sys.exit(f"native_inspect_usage: wrong first site {row}")
		expected = [
			(root, "%Cell", leaf, "%Cell", "transitive"), (root, "@cell.read", leaf, "@cell.read", "transitive"),
			(mid, "%Cell", leaf, "%Cell", "direct"), (mid, "read", leaf, "@cell.read", "direct"),
			(mid, "@sibling", peer, "@sibling", "direct"), (mid, "@hidden", peer, "@hidden", "direct"),
			(root, "&Code::Next", leaf, "Next", "transitive"), (root, "&Code::First", leaf, "First", "transitive"),
			(root, '@"remote"', leaf, "@remote", "transitive"), (root, "@direct", mid, "@direct", "direct"),
			(root, "api::@open", api, "@open", "namespace"),
		]
		if sorted(actual) != sorted(expected) or text.count(b"  use ") != len(expected) or b"use direct @hidden" not in text:
			# Exclude dotted SSA names, genuine locals, comment text and quoted bytes.
			sys.exit(f"native_inspect_usage: unexpected rows {actual} {text}")
		root.write_text('define void @main() { invalid &Missing }\n')
		inspect_json(root)
		error = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 1)
		if set(error) != {"success", "diagnostics"} or error["diagnostics"][0]["code"] != "unknown_symbolic_literal":
			# Shallow inspection succeeds while body resolution suppresses every inventory.
			sys.exit(f"native_inspect_usage: incomplete body {error}")
		root.write_text('declare void @local()\n')
		if json.loads(subprocess.check_output([*args, "--json"], env=env, timeout=15))["usage"]:
			# An empty observation set is still a complete usage report.
			sys.exit("native_inspect_usage: unexpected local usage")

		# Same-name declarations can precede their requester's own or included prototype.
		(base / "cell.xlls").write_text("%Cell = &type { value: i32 }\n")
		peer.write_text('&include "cell.xlls"\ndeclare void @f()\ndeclare void @dup()\ndeclare void @chosen()\n'
			'declare i32 @cell.read(%Cell)\ndeclare i32 @cell.peek(%Cell)\ndeclare void @only()\n')
		leaf.write_text('&include "cell.xlls"\ndeclare void @chosen()\ndeclare i32 @cell.peek(%Cell)\n')
		mid.write_text('&include "leaf.xlls"\n'
			'define void @f() { ret void }\ndeclare void @dup()\ndeclare i32 @cell.read(%Cell)\n'
			'@cb = global ptr @f\n@again = global ptr @dup\n@chosen_ptr = global ptr @chosen\n'
			'@outside = global ptr @only\n@bare = global ptr @unknown\n&import "api.ll" as api\n'
			'define i32 @get(%Cell %v) {\n  &ret %v.read()\n}\n'
			'define i32 @peek(%Cell %v) {\n  &ret %v.peek()\n}\n')
		for order in ((peer, mid), (mid, peer)):
			# Keep both the selected site and the inaccessible fallback independent of traversal.
			root.write_text("".join(f'&include "{path.name}"\n' for path in order))
			before = mid.read_text()
			failure = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 1)
			if failure["diagnostics"][0]["code"] != "missing_import":
				# Sibling order cannot grant a missing declaration.
				sys.exit(f"native_inspect_usage: sibling leaked {failure}")
			mid.write_text(before.replace("@outside = global ptr @only", ""))
			graph = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 0)
			mid.write_text(before)
			files = list(map(Path, graph["sources"]))
			found = sorted((selected(mid.read_bytes(), row), files[row["target_source"]], row["kind"])
				for row in graph["usage"] if files[row["source"]] == mid and row["name"] != "%Cell")
			if found != [("@chosen", leaf, "direct"), ("peek", leaf, "direct")]:
				# Local definitions, repeated local prototypes and provider-only names stay out.
				sys.exit(f"native_inspect_usage: wrong authored candidates for {order}: {found}")


		inspect_usage_guidance(driver, env, base)

def native_inspect():
	"""Run only the native executable with no LLVM tools on the search path."""
	driver = build / "xllc"
	env = {**os.environ, "PATH": str(build / "no-tools"), "LLVM_BIN": str(build / "no-tools")}

	def inspect(path):
		"""Collect the inventory and diagnostics independently for each invocation."""
		return subprocess.run([driver, "inspect", path], env=env, capture_output=True, timeout=15)

	result = inspect(compiler_root)
	if result.returncode or result.stderr:
		# Self-inspection should succeed without compiler or assembler diagnostics.
		sys.exit(f"native_inspect: compiler root failed: {result.stderr!r}")
	compiler_doc = inspect_json(compiler_root)
	# Match the selected provider without treating virtual paths as checkout files.
	headers = Path(os.environ.get("XLLC_BINDINGS_DIR", "builtin"))
	if str(headers / "errno.xlls") not in compiler_doc["sources"]:
		# The shared wrapper selects the host accessor through the errno header.
		sys.exit("native_inspect: missing errno binding")
	# The driver shares usage reporting without pulling in the CLI dispatcher.
	driver_sources = inspect_json(Path("src/commands/driver.xlls"))["sources"]
	if str(Path("src/cli.xlls").resolve()) in driver_sources:
		# Including the dispatcher would introduce a cycle and mask missing dependencies.
		sys.exit("native_inspect: command driver depends on the CLI dispatcher")
	# Match each text anchor to its original declaration in the JSON index.
	anchors = {(compiler_doc["sources"][item["source"]], item["name"]) for item in compiler_doc["declarations"]}
	for source, name, entry in (
		("lib/platform.xlls", "@system.errno", "define internal @system.errno -> i32"),
		(headers / "string.xlls", "@strcmp", "declare external @strcmp -> i32"),
		("lib/buffer.xlls", "%Buffer", "&type %Buffer"),
		("lib/buffer.xlls", "@buffer.append", "define internal @buffer.append -> i1"),
		("module/type.xlls", "Type", "Type.Pointer = 2"),
		("commands/usage.xlls", "Status.Usage", "&const Status.Usage = 2"),
		("commands/usage.xlls", "@cli.usage", "define internal @cli.usage -> i32"),
		("xllc.xlls", "@main", "define external @main -> i32"),
	):
		# Check the originating file without pinning compiler line numbers.
		path = str(source if isinstance(source, Path) else (Path("src") / source).resolve()).encode() + b":"
		rows = [row for row in result.stdout.splitlines() if row.lstrip().startswith(path) and row.endswith(entry.encode())]
		if len(rows) != 1 or (path[:-1].decode(), name) not in anchors:
			# Shared includes must appear exactly once.
			sys.exit(f"native_inspect: expected one {entry!r} in {source}, got {rows!r}")

	root = (build / "inspect.xlls").resolve()
	child = (build / "inspect-child.xlls").resolve()
	root.write_text(
		"&const Width = 4\n"
		'&include "inspect-child.xlls"\n'
		'@data = global i8 0 ; %Ignored &type {}\n'
		"define ptr(%Pair) @main(i8 %a, i32 ~n, &ref [2 x i8] ~data, %Pair %p) {\n"
		"  invalid &Missing\n}\n"
	)
	child.write_text(
		"&enum Code { Base = 8, Next }\n"
		"%Raw = type opaque\n"
		"%Pair = &type { left: ptr(%Raw), right: [&Width x i8] }\n"
		"declare i32 @external(ptr, ...)\n"
		"define internal void @helper() { ret void }\n"
		"define private void @local() { ret void }\n"
		'@"external global" = private unnamed_addr constant %Str &s"alias ifunc"\n'
		"@import = external global i32\n"
		"@weak = extern_weak constant i8\n"
		"@addr = internal thread_local(localexec) addrspace(1) global i8 0\n"
		"@also = external alias i8, ptr @addr\n"
		"@dispatch = ifunc i8 (), ptr @resolver\n"
		'@future = extension (constant) "private global" ; alias\n'
		'@quoted = "external constant" ; global\n'
		'@bytes = global [5 x i8] c"ifunc"\n'
		"!0 = !{ptr @not_a_declaration}\n"
		"@fnref = global ptr\n  @external\n"
		"@varref = global ptr\n  @bytes\n"
		"@split = private ; global\n  constant i8 1\n"
		"%Packed = type\n  <{ i32, i8 }>\n"
		"@before ; name\n  ; trivia\n  = internal global i32 1\n"
		"@after = global i8 2\n"
		"%Layout\n  = type {i32}\n"
		"declare void @h(%Layout)\n"
		'&include "inspect.xlls"\n'
	)
	expected = (
		f"{root}:1:8  &const Width = 4\n"
		f"{child}:1:7  &enum Code\n"
		f"  {child}:1:14  Code.Base = 8\n"
		f"  {child}:1:24  Code.Next = 9\n"
		f"{child}:2:1  %Raw = type opaque\n"
		f"{child}:3:1  &type %Pair\n"
		f"  {child}:3:17  field left: ptr(%Raw)\n"
		f"  {child}:3:34  field right: [&Width x i8]\n"
		f"{child}:4:13  declare external @external -> i32\n"
		f"  {child}:4:23  param ordinary ptr\n"
		"  ...\n"
		f"{child}:5:22  define internal @helper -> void\n"
		f"{child}:6:21  define private @local -> void\n"
		f'{child}:7:1  define private constant @"external global"\n'
		f"{child}:8:1  declare external global @import\n"
		f"{child}:9:1  declare extern_weak constant @weak\n"
		f"{child}:10:1  define internal global @addr\n"
		f"{child}:11:1  define external alias @also\n"
		f"{child}:12:1  define external ifunc @dispatch\n"
		f"{child}:13:1  @future\n"
		f"{child}:14:1  @quoted\n"
		f"{child}:15:1  define external global @bytes\n"
		f"{child}:17:1  define external global @fnref\n"
		f"{child}:19:1  define external global @varref\n"
		f"{child}:21:1  define private constant @split\n"
		f"{child}:23:1  %Packed = type\n  <{{ i32, i8 }}>\n"
		f"{child}:25:1  define internal global @before\n"
		f"{child}:28:1  define external global @after\n"
		f"{child}:29:1  %Layout\n  = type {{i32}}\n"
		f"{child}:31:14  declare external @h -> void\n"
		f"  {child}:31:17  param ordinary %Layout\n"
		f"{root}:3:1  define external global @data\n"
		f"{root}:4:19  define external @main -> ptr(%Pair)\n"
		f"  {root}:4:25  param ordinary i8 %a\n"
		f"  {root}:4:32  param mutable i32 ~n\n"
		f"  {root}:4:40  param &ref [2 x i8] ~data\n"
		f"  {root}:4:61  param ordinary %Pair %p\n"
	)
	edges = f"{root}:2:1  edge include source 0 provider 1 range [17, 46)  {child}\n"
	edges += f"{child}:32:1  edge include source 1 provider 0 range [915, 938)  {root}\n"
	result = inspect(root)
	if result.returncode or result.stderr or result.stdout != (edges + expected).encode():
		# Exact rows check locations, interleaved includes and skipped body expressions.
		sys.exit(f"native_inspect: unexpected inventory: {result}")
	doc = inspect_json(root)
	items = doc["declarations"]
	# Every top-level name must occur in the corresponding text row in order.
	rows = [line for line in expected.splitlines() if line.startswith((str(root), str(child)))]
	if len(rows) != len(items) or any(item["name"] not in row for item, row in zip(items, rows)):
		# Top-level rows exclude indented children and multiline layout continuations.
		sys.exit(f"inventory differs between renderers: {items}")
	members = items[1]["members"]
	if ([(m["name"], m["value"]) for m in members] != [("Base", "8"), ("Next", "9")] or
			selected(child.read_bytes(), members[0]) != "Base = 8" or selected(child.read_bytes(), members[1], "name_range") != "Next" or
			items[2]["rhs"] != "opaque" or [item["linkage"] for item in items[4:7]] != ["external", "internal", "private"] or
			[item["storage"] for item in items[10:13]] != ["global", "alias", "ifunc"] or
			[arg["mode"] for arg in items[-1]["parameters"]] != ["ordinary", "mutable", "&ref", "ordinary"] or
			not items[-1]["definition"] or items[-1]["linkage"] != "external"):
		# Structured values must preserve the same modes, storage and member order.
		sys.exit(f"unexpected JSON interfaces: {items}")
	# A read-only stdout descriptor forces a write error without a broken pipe.
	with open(os.devnull, "rb") as readonly:
		result = subprocess.run([driver, "inspect", root], env=env, stdout=readonly, stderr=subprocess.PIPE, timeout=15)
	if result.returncode != 1 or b"xllc: error[output_write_failed]: cannot write inspection output" not in result.stderr:
		# A complete inventory in memory cannot mask a stream failure.
		sys.exit(f"native_inspect: unexpected write failure: {result}")
	bad = build / "inspect-invalid.xlls"
	for header, message in (
		("declare void @f()\n@f = private\n  constant i8 1", b":3:1: error[conflicting_global_and_function]"),
		("declare @bad()", b":2:1: error[missing_return_type]: missing function name or return type"),
		("declare external @bad()", b":2:18: error[missing_return_type]: missing return type"),
		("%Bad &type { x: i32 }", b":2:6: error[missing_equals]: expected '=' before &type"),
		("%Bad &type", b":2:6: error[missing_equals]: expected '=' before &type"),
		("define void @bad(&ref i8 %x) {}", b":2:26: error[invalid_reference_binding]: expected mutable reference binding"),
		("declare ptr(%Absent) @bad()", b":2:13: error[unknown_named_type]: unknown named type"),
	):
		# Neither collection nor resolution errors may leak an inventory prefix.
		bad.write_text("&const Before = 1\n" + header + "\n")
		result = inspect(bad)
		if result.returncode != 1 or result.stdout or message not in result.stderr or b"help:" not in result.stderr:
			# Require a source diagnostic on stderr and a failing exit status.
			sys.exit(f"native_inspect: unexpected failure for {header!r}: {result}")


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


def inspect_generics(path):
	"""Bind only the next declaration and compare its interface before erasure."""
	path.write_text("%T = type opaque\n&generic T, Value_2\n%Pair = &type { data: [2 x ptr(Value_2)] }\n"
		"&generic T, U\ndeclare T @copy(ptr(U), &ref T, %T)\n"
		"&generic V, W\ndefine V @copy(ptr(W) %src, &ref V ~dest, %T %n) { unreachable }\n")
	data = path.read_bytes()
	native, pair, decl, impl = inspect_json(path)["declarations"]
	element = pair["fields"][0]["type"]["element"]["element"]
	if ("generics" in native or [selected(data, p) for p in pair["generics"]] != ["T", "Value_2"] or
			element["kind"] != "variable" or selected(data, element) != "Value_2" or
			decl["parameters"][2]["type"]["kind"] != "named" or
			impl["generics"][0]["name"] != "V" or impl["return"]["kind"] != "variable" or
			selected(data, impl["return"]) != "V" or "llvm" in impl["return"]):
		# Declaration and occurrence ranges must retain their own source spelling.
		sys.exit(f"incorrect variable bindings: {pair}, {decl}, {impl}")
	text = subprocess.run([build / "xllc", "inspect", path], capture_output=True, timeout=15, check=True)
	if b":2:13  generic Value_2\n" not in text.stdout:
		# The second parameter starts at its own byte column.
		sys.exit(f"missing binder location: {text}")
	prefix = "&generic T, U\ndeclare T @f(ptr(ptr(U)))\n"
	for source, code, site in (
		("&generic", "missing_generic_parameter", "&generic"),
		("&generic T, T", "duplicate_generic_parameter", "T"),
		("&generic K.x", "invalid_generic_parameter", "K.x"),
		("&generic lower", "invalid_generic_parameter", "lower"),
		("&generic T\n%T = type opaque", "misplaced_generic", "&generic T"),
		("&generic T\ndeclare U @f()", "unknown_type_variable", "U"),
		("&generic T\ndeclare T @a()\ndeclare void @b(ptr(T))", "unknown_type_variable", "T"),
		("&generic T\n%Box = &type { data: [2 x T] }", "dynamic_member", "T"),
		("&generic T\ndeclare void @f(T)\n&generic U\ndeclare void @f(&ref U)", "conflicting_function_signatures", "@f"),
		(prefix + "&generic U, T\ndeclare T @f(ptr(ptr(U)))", "conflicting_function_signatures", "@f"),
		(prefix + "&generic K, V\ndeclare K @f(ptr(ptr))", "conflicting_function_signatures", "@f"),
		(prefix + "&generic K, V, W\ndeclare K @f(ptr(ptr(V)))", "conflicting_function_signatures", "@f"),
	):
		# Exercise invalid binders and mismatches with identical erased pointers.
		path.write_text(source + "\n")
		error, = inspect_json(path, 1)["diagnostics"]
		if (error["code"] != code or not error.get("help") or
				error["location"]["range"] != [source.rindex(site), source.rindex(site) + len(site)]):
			# Select the later occurrence for duplicates and conflicting signatures.
			sys.exit(f"unexpected generic diagnostic for {source!r}: {error}")


def native_inspect_json():
	"""Check source navigation, nested descriptors and independent diagnostics."""
	inspect_generics(build / "generics.xlls")
	base = (build / "inventory").resolve()
	base.mkdir(exist_ok=True)
	root = base / "root.xlls"
	child = base / 'café.xlls'
	empty = base / "empty.xlls"
	empty.write_bytes(b"")
	if inspect_json(empty)["edges"] != []:
		# A command root has no implicit incoming directive.
		sys.exit("native_inspect_json: unexpected edge for empty root")
	root.write_text('&const Width = 3\n&include "empty.xlls"\n&include "café.xlls"\n'
		'&include "empty.xlls"\n@tail = external global i8\n')
	child.write_bytes(('; 雪\r\n%Node = &type { next: ptr(%Node) }\r\n'
		'declare ptr(%Node) @walk(&ref [2 x ptr([&Width x %Node])] ~nodes, ptr, ...)\n'
		'%Packed = type\n  <{ i32, i8 }>\n'
		'@"quoted\\22" = private constant %Str &s"hidden initializer"\n'
		'@future = extension "alias"\n&include "root.xlls"\n').encode())
	doc = inspect_json(root)
	items = doc["declarations"]
	if (doc["sources"] != list(map(str, (root, empty, child))) or
			[item["source"] for item in items] != [0, 2, 2, 2, 2, 2, 0] or
			[item["name"] for item in items] != ["Width", "%Node", "@walk", "%Packed", '@"quoted\\22"', "@future", "@tail"]):
		# A repeated empty include must neither disappear nor shift later IDs.
		sys.exit(f"unexpected inventory order: {doc}")
	width, node, walk, packed, quoted, future, tail = items
	data = child.read_bytes()
	field, = node["fields"]
	if (width["value"] != "3" or selected(data, node) != "%Node = &type { next: ptr(%Node) }" or
			selected(data, node, "name_range") != "%Node" or selected(data, field) != "next: ptr(%Node)" or
			selected(data, field, "name_range") != "next" or field["type"]["element"]["name"] != "%Node" or
			selected(data, packed, "rhs_range") != packed["rhs"] or packed["rhs"] != "<{ i32, i8 }>" or "fields" in packed):
		# Multibyte trivia and CRLF must not shift original byte selections.
		sys.exit(f"incorrect layout ranges: {items}")
	arg, bare = walk["parameters"]
	view = arg["type"]
	pointer = view["element"]
	array = pointer["element"]
	if (arg["mode"] != "&ref" or arg["abi"] != "ptr" or selected(data, arg, "name_range") != "~nodes" or
			view["kind"] != "array" or pointer["kind"] != "pointer" or pointer["llvm"] != "ptr" or
			array["kind"] != "array" or array["count"] != "3" or selected(data, array, "count_range") != "&Width" or
			array["llvm"] != "[3 x %Node]" or array["element"]["name"] != "%Node" or
			walk["return"]["element"]["name"] != "%Node" or not walk["variadic"] or walk["definition"] or
			"name" in bare or "name_range" in bare or "element" in bare["type"] or "llvm" in bare["type"]):
		# The source signature contains information erased from the call ABI.
		sys.exit(f"unexpected signature: {walk}")
	if (quoted["storage"] != "constant" or quoted["linkage"] != "private" or not quoted["definition"] or
			tail["definition"] or tail["linkage"] != "external" or "hidden initializer" in str(doc) or
			set(future) != {"kind", "name", "source", "range", "name_range"}):
		# Uncertain assignments retain navigation without guessed properties.
		sys.exit(f"unexpected global classification: {items}")

	child.write_text("declare void @f()\n")
	root.write_text('&include "café.xlls"\n@f = global i8 0\n')
	error, = inspect_json(root, 1)["diagnostics"]
	if (error["code"] != "conflicting_global_and_function" or error["data"] or "data_truncated" in error or
			error["location"] != {"path": str(root), "line": 2, "column": 1, "range": [22, 24]} or
			error["related"]["location"] != {"path": str(child), "line": 1, "column": 14, "range": [13, 15]}):
		# Each site must remain navigable without the inspection source table.
		sys.exit(f"unexpected conflict: {error}")
	root.write_text("%Bad = &type { a: i8, b: i8, b: i32 }\n")
	error, = inspect_json(root, 1)["diagnostics"]
	if error["code"] != "duplicate_field" or error["data"] != {"field": "b", "first_ordinal": 1} or type(error["data"]["first_ordinal"]) is not int:
		# An ordinal is a JSON integer even when its value is one.
		sys.exit(f"incorrect field facts: {error}")
	missing = base / 'absent"\\\n.xlls'
	error, = inspect_json(missing, 1)["diagnostics"]
	usage, = inspect_json(None, 2)["diagnostics"]
	if (error["code"] != "unreadable_source" or error["data"] != {"path": str(missing)} or
			usage["code"] != "invalid_input_count" or "location" in usage or "location" in error):
		# Missing input and unreadable roots have no original byte locations.
		sys.exit(f"unexpected unlocated errors: {error}, {usage}")
	output = build / "native_report.bc"
	subprocess.run([compiler, "build", "tests/native/native_report.xlls", "-o", output], check=True)
	error, = report(subprocess.run([llvm / "lli", output], capture_output=True, timeout=10), 1)["diagnostics"]
	if error["data"] != {"original": '"\\\0\n', "offset": -42} or error.get("data_truncated") is not True:
		# The first value survives rejection of the duplicate integer key.
		sys.exit(f"incorrect incomplete facts: {error}")


def native_expand():
	"""Check exact publication and staging failures without any LLVM tools on PATH."""
	driver = build / "xllc"
	root = build / "expand.xlls"
	output = build / "expanded.ll"
	env = {**os.environ, "PATH": str(build / "no-tools"), "LLVM_BIN": str(build / "no-tools")}

	def expand(*args):
		"""Invoke the native command alone, including for invalid invocations."""
		return subprocess.run([driver, "expand", root, *args], env=env, capture_output=True, timeout=15)

	plain = Path("tests/run/plain.xlls").read_bytes()
	# Exercise both direct copies and false positives from the body candidate scan.
	module = (
		b'; &include "ignored" \xff\r\nsource_filename = "&ret } ; ~x"\r\n'
		b'%"~;{}" = type { i32 }\r\n'
		b'@"&foo" = private constant [4 x i8] c"&x;}"\r\n'
		b'declare i32 @callee(i32)\r\ndeclare %"~;{}" @other(i32)\r\n'
		b'; gap &const Ignored = 3\r\n'
		b'define i32 @f(i32 %"~arg") {\r\n'
		b'  %n = call i32 (i32)\r\n    @callee(i32 %"~arg")\r\n'
		b'  %q = call %"~;{}" (i32)\r\n    @other(i32 %n)\r\n'
		b'  switch i32 %n, label %done[] ; &if [\r\n'
		b'done:\r\n  %p = phi %"~;{}" [ zeroinitializer, %0 ]\r\n'
		b'  ret i32 %n\r\n}\r\n'
		b'!0 = !{!"&Size ; ~ [ }"}\r\n; final comment without LF')
	# A type and an indirect callee can have exactly the same spelling.
	collision = (b"%fp = type {i32}\ndeclare void @target()\n"
		b"define void @f(ptr %fp) {\n  call void %fp()\n  @target()\n  ret void\n}")
	native = collision.replace(b"  @target()", b"  call void @target()")
	split = b"define void @split() ; ignored {\r\n\r\n  ; another line\r\n{\r\n  ret void\r\n}"
	for source in (plain, module, native, split, b"", b"; only trivia\r\n", plain.rstrip(b"\n")):
		# Cover both final newline states and zero-length file truncation.
		root.write_bytes(source)
		result = expand()
		if result.returncode or result.stderr or result.stdout != source:
			# Byte equality includes leading gaps, quoted tokens and trailing comments.
			sys.exit(f"native_expand: changed stdout: {result}")
		output.write_bytes(b"old contents")
		result = expand("-o", output)
		if result.returncode or result.stderr or result.stdout or output.read_bytes() != source:
			# File mode must never duplicate the module on stdout.
			sys.exit(f"native_expand: wrong file output: {result}")
		# Assembly is an external check of the fixture, independent of expansion.
		subprocess.run([llvm / "llvm-as", output, "-o", build / "expanded.bc"], check=True)

	# A consumed direct call must release the next line even for unfamiliar native results.
	mmx = (b"declare x86_mmx @mm()\ndeclare void @target()\n"
		b"define void @f() {\n %v = call x86_mmx @mm()\n @target()\n ret void\n}")
	for data in (mmx, mmx.replace(b"x86_mmx", b"future_result"), collision,
			collision.replace(b"call void %fp()", b"%v = call x86_mmx %fp()"),
			collision.replace(b"call void %fp()", b"call void inttoptr (i64 32 to ptr)()")):
		# Preserve the preceding native call and lower only the standalone shorthand.
		root.write_bytes(data)
		result = expand()
		expected = data.replace(b"\n  @target()", b"\n  call void @target()").replace(b"\n @target()", b"\n call void @target()")
		if result.returncode or result.stderr or result.stdout != expected:
			# A stale native-call state would swallow the following shorthand.
			sys.exit(f"native_expand: incorrect call boundary: {result}")
	output.write_bytes(b"keep")
	for tail, code in (
		(b'@text = constant ptr &"late\\GG"', "invalid_string_escape"),
		(b'!0 = !{i32 &Width}', "unknown_symbolic_literal"),
		(b'define void @bad(i32 ~x) { &ret ~x }', "unexpected_return_value"),
		(b'define i8 @bad() { ret i8 \'xy\' }', "invalid_character"),
		(b'define void @bad() { ~x: i64 = @main() }', "storage_type_mismatch"),
		(b'define void @bad() { %v: i64 = @main() }', "storage_type_mismatch"),
		(b'define void @bad(ptr %p) { %v = %p[] }', "missing_element_annotation"),
		(b'define void @bad() { %v = @missing() }', "unknown_function"),
		(b'define void @bad() { @missing() }', "unknown_function"),
		(b'define void @bad()\n; no body\n', "missing_function_body"),
		(b'define void @bad()\ndeclare void @next()', "missing_function_body"),
		(b'define void @bad(i32 ~x)\n{ ret void }', "missing_function_body"),
		(b'define void @bad(ptr(i8) %x)\n{ ret void }', "missing_function_body"),
		(b'declare %Missing @bad()', "unknown_named_type"),
		(b'define void @bad() {', "unclosed_delimiter"),
	):
		# A valid earlier definition must stay private on late failure.
		root.write_bytes(plain + tail)
		for args in ((), ("-o", output)):
			# Both destinations share the same validation and staging boundary.
			result = expand(*args)
			if (result.returncode != 1 or result.stdout or output.read_bytes() != b"keep" or
					f"error[{code}]".encode() not in result.stderr or b"expand.xlls:" not in result.stderr or b"help:" not in result.stderr):
				# Check the diagnostic to exclude crashes and unrelated failures.
				sys.exit(f"native_expand: unexpected failure for {tail!r}: {result}")

	root.write_bytes(plain)
	result = expand("-o", build)
	if result.returncode != 1 or result.stdout or b"error[output_open_failed]" not in result.stderr:
		# A directory cannot be opened as an output file.
		sys.exit(f"native_expand: missed open failure: {result}")
	with open(os.devnull, "rb") as readonly:
		# A read-only stdout descriptor fails without relying on pipe signals.
		result = subprocess.run([driver, "expand", root], env=env, stdout=readonly, stderr=subprocess.PIPE, timeout=15)
	if result.returncode != 1 or b"error[output_write_failed]" not in result.stderr:
		# A staged result alone cannot signal a successful write.
		sys.exit(f"native_expand: missed write failure: {result}")


def native_expand_module():
	"""Assemble the composed output and verify source order, edits and diagnostics."""
	base = build / "expand-module"
	base.mkdir(exist_ok=True)
	root = base / "root.xlls"
	child = base / "child.xlls"
	leaf = base / "leaf.xlls"
	output = base / "module.ll"
	env = {**os.environ, "PATH": str(build / "no-tools"), "LLVM_BIN": str(build / "no-tools")}

	def expand(*args):
		"""Keep LLVM available only to the external verification steps."""
		return subprocess.run([build / "xllc", "expand", root, *args], env=env, capture_output=True, timeout=15)

	# Revisit the parent and a metadata-only leaf without duplicating either one.
	leaf.write_bytes(b'&include "root.xlls"\r\n!0 = !{i32 &Code::Next, i8 &Char.Semi, i1 &On, !"&Unknown"}\r\n; leaf')
	child.write_bytes(
		b'%Node = &type { next: ptr(%Node), links: [&Width x ptr(i8)], ; &Unknown\r\n}\r\n'
		b'&include "leaf.xlls"\r\n'
		b'declare fastcc ptr(%Node) @external(ptr(i8) align &Align %xllc.arg.1, &ref [2 x i8] ~data, ; keep\r\n)\r\n'
		b'declare void @other(%Node %node, i8 ~b, &ref i32, ...)\r\n'
		b'declare void @consume(ptr align &Align)\r\n'
		b'declare void @adjacent(ptr(i8)nonnull %p, &ref [2 x i8]nonnull ~q, ptr(i8)align &Align %r)\r\n'
		b'declare void @compact([2xptr(i8)] %xs)\r\n'
		b'declare void @nested({ ptr(i8), target("custom", &Width) })\r\n'
		b'&enum Code { Base = 41, ; &Code.Next\r\nNext, }\r\n'
		b'@last = constant i32 &Negative')
	root.write_bytes(
		b'@"&Code.Next" = constant i32 &Code::Next ; &Unknown\r\n'
		b'&include "child.xlls"\r\n&include "leaf.xlls"\r\n'
		b'&const Width = 2\r\n&const Align = 8\r\n&const On = true\r\n'
		b"&const Char.Semi = ';'\r\n&const Negative = -1\r\n"
		b'@text = constant [6 x i8] c"&Width"\r\n'
		b'define void @count([&Width x i8] %v) { ret void }\r\n'
		b'define void @caller(ptr %p) { call void @consume(ptr align &Align %p) ret void }\r\n'
		b'define i32 @main() { ret i32 &Code::Next }\r\n; tail')
	expected = (
		b'@"&Code.Next" = constant i32 42 ; &Unknown\r\n'
		b'%Node = type { ptr, [2 x ptr] ; &Unknown\r\n}\r\n'
		b'\r\n!0 = !{i32 42, i8 59, i1 true, !"&Unknown"}\r\n; leaf\r\n'
		b'declare fastcc ptr @external(ptr align 8 %xllc.arg.1, ptr %xllc_.arg.1 ; keep\r\n)\r\n'
		b'declare void @other(%Node %node, i8 %xllc.arg.1, ptr, ...)\r\n'
		b'declare void @consume(ptr align 8)\r\n'
		b'declare void @adjacent(ptr nonnull %p, ptr nonnull %xllc.arg.1, ptr align 8 %r)\r\n'
		b'declare void @compact([2x ptr] %xs)\r\n'
		b'declare void @nested({ ptr, target("custom", 2) })\r\n'
		b' ; &Code.Next\r\n\r\n'
		b'@last = constant i32 -1' + b"\r\n" * 7 +
		b'@text = constant [6 x i8] c"&Width"\r\n'
		b'define void @count([2 x i8] %v) { ret void }\r\n'
		b'define void @caller(ptr %p) { call void @consume(ptr align 8 %p) ret void }\r\n'
		b'define i32 @main() { ret i32 42 }\r\n; tail')
	result = expand()
	if result.returncode or result.stderr or result.stdout != expected:
		# Compare the entire module, including fragment boundaries and protected text.
		sys.exit(f"native_expand_module: unexpected composition: {result}")
	result = expand("-o", output)
	if result.returncode or result.stdout or result.stderr or output.read_bytes() != expected:
		# A second expansion to a different destination must be deterministic.
		sys.exit(f"native_expand_module: unexpected file output: {result}")
	subprocess.run([llvm / "llvm-as", output, "-o", base / "module.bc"], check=True)

	for use in (b"!1 = !{i32 &Code::NextExtra}", b"@missing = constant i32 &Code::NextExtra",
			b"declare void @bad(ptr align &Code::NextExtra)", b"define i32 @bad() { ret i32 &Code::NextExtra }"):
		# The longer key must never resolve by matching a declared prefix.
		leaf.write_bytes(b'&include "root.xlls"\n' + use)
		result = expand("-o", output)
		where = f"leaf.xlls:2:{use.index(b'&') + 1}: error[unknown_symbolic_literal]".encode()
		if (result.returncode != 1 or result.stdout or where not in result.stderr or b"&Code::NextExtra" not in result.stderr
				or b"help:" not in result.stderr or output.read_bytes() != expected):
			# Original file coordinates must survive substitution and nested inclusion.
			sys.exit(f"native_expand_module: bad symbolic diagnostic: {result}")


def native_record_order():
	"""Verify cyclic GEP layout dependencies without changing authored positions."""
	root = Path("tests/native/record_order/root.xlls")
	driver = build / "xllc"
	decls = inspect_json(root)["declarations"]
	expected = [(1, "%Peer"), (1, "@read"), (0, "%Word"), (0, "%Node"), (0, "@main")]
	# Physical source IDs and declaration order belong to inspection.
	if [(d["source"], d["name"]) for d in decls] != expected:
		sys.exit(f"native_record_order: unexpected inventory {decls}")
	sources = [root.read_bytes(), root.with_name("peer.xlls").read_bytes()]
	# Each name must still point into its original physical file.
	for decl in decls:
		start, end = decl["name_range"]
		# A relocated layout must retain its authored coordinates.
		if sources[decl["source"]][start:end] != decl["name"].encode():
			sys.exit(f"native_record_order: misplaced name {decl}")

	standalone = build / "record-native.xlls"
	standalone.write_bytes(
		b'source_filename = "native"\r\n'
		b'define void @before() { ret void }\r\n'
		b'%Handle = type opaque\r\n'
		b'%Word = type i32\r\n'
		b'@count = global %Word 0')
	native = subprocess.check_output([driver, "expand", standalone], timeout=15)
	# Untouched LLVM keeps its line endings and unterminated last line.
	if native != standalone.read_bytes():
		sys.exit(f"native_record_order: changed standalone input {native!r}")
	output = build / "record-order.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=native, check=True)

	ir = subprocess.check_output([driver, "expand", root], timeout=15)
	order = (b'source_filename = "record_order"', b"%Peer = type", b"%Word = type i32",
		b"%Node = type", b"define internal i32 @read", b"define i32 @main")
	# The native alias must precede the managed record that embeds it.
	if any(ir.count(key) != 1 for key in order) or sorted(order, key=ir.index) != list(order):
		sys.exit(f"native_record_order: incorrect layout order {ir!r}")
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True)
	# The field selected through the cyclic include must retain its index.
	if subprocess.run([llvm / "lli", output], timeout=10).returncode != 42:
		sys.exit("native_record_order: incorrect field value")

	# An early managed record still needs a later native field layout by value.
	with tempfile.TemporaryDirectory(dir=build) as temp:
		entry = Path(temp) / "root.xlls"
		peer = Path(temp) / "peer.xlls"
		entry.write_text('%Box = &type { embedded: %Native, value: i32 }\n'
			'&include "peer.xlls"\n%Native = type { i32 }\n')
		peer.write_text('&include "root.xlls"\n'
			'; Select a field after the embedded native record.\n'
			'define i32 @read(&ref %Box ~box) { &ret ~box/value }\n')
		subprocess.run([driver, "check", entry], check=True, timeout=15)

		# The same include cycle without managed records must preserve native order.
		entry.write_text('&include "peer.xlls"\n%Native = type { i32 }\n')
		peer.write_text('&include "root.xlls"\n; No layout required.\ndefine void @early() { ret void }\n')
		raw = subprocess.check_output([driver, "expand", entry], timeout=15)
		# Only include directives should disappear from these files.
		if raw != b"\n; No layout required.\ndefine void @early() { ret void }\n\n%Native = type { i32 }\n":
			sys.exit(f"native_record_order: reordered native composition {raw!r}")

	# A constant GEP can precede every function. Check the relocated field's
	# diagnostic against its own source even after the output lines shift.
	with tempfile.TemporaryDirectory(dir=build) as temp:
		entry = Path(temp) / "global.xlls"
		record = Path(temp) / "layout.xlls"
		entry.write_text('@field = global ptr getelementptr (%Row, ptr null, i32 0, i32 0)\n&include "layout.xlls"\n')
		record.write_text("%Row = &type { value: i32 }\n")
		subprocess.run([driver, "check", entry], check=True, timeout=15)
		record.write_text("%Row = &type { value: i0 }\n")
		result = subprocess.run([driver, "check", entry, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		# LLVM reports the invalid width in the reordered output.
		if (error["code"] != "llvm_rejected_ir" or error["location"]["path"] != str(record.resolve())
				or error["location"]["range"][0] != record.read_bytes().index(b"i0")):
			sys.exit(f"native_record_order: incorrect layout origin {error}")


def native_expand_sections():
	"""Check implicit slots, explicit entries and recovery through the native emitter."""
	source = build / "sections.xlls"
	output = build / "sections.ll"
	source.write_bytes(
		b'define ptr(i8) @implicit(ptr(i8) %0,) { ; implicit\r\n'
		b'  %2 = getelementptr i8, ptr %0, i64 1\r\n  ret ptr %2 }\r\n'
		b'define void @explicit(ptr(i8) %0) { 1: ret void }\r\n')
	expected = source.read_bytes().replace(b"ptr(i8)", b"ptr").replace(b",)", b")")
	result = subprocess.run([build / "xllc", "expand", source, "-o", output], capture_output=True, timeout=15)
	if result.returncode or result.stdout or result.stderr or output.read_bytes() != expected:
		# A header-only edit must leave both bodies and their numeric slots intact.
		sys.exit(f"native_expand_sections: unexpected header edits: {result}")
	subprocess.run([llvm / "llvm-as", output, "-o", build / "sections.bc"], check=True)

	source.write_bytes(
		b'define i32 @bad() { store ptr &"discard", ptr null\n ret i32 &Missing }\n'
		b'define void @other() { &ret void }\n'
		b'define ptr(i8) @good(ptr(i8) %"xllc\\2E1",) { ; entry\n'
		b'"start": ret ptr %"xllc\\2E1" }\n'
		b'@.xllc.str.1 = global i8 0\n')
	for args in ([], ["-o", output]):
		# A later valid definition cannot authorize either publication path.
		result = subprocess.run([build / "xllc", "expand", source, *args], capture_output=True, timeout=15)
		first = result.stderr.find(b"sections.xlls:2:10: error[unknown_symbolic_literal]")
		second = result.stderr.find(b"sections.xlls:3:24: error[unexpected_return_value]")
		if result.returncode != 1 or result.stdout or not 0 <= first < second or output.read_bytes() != expected:
			# Source errors must survive cleanup in traversal order.
			sys.exit(f"native_expand_sections: unexpected recovery: {result}")

	helper = build / "native_sections.bc"
	subprocess.run([compiler, "build", "tests/native/native_sections.xlls", "-o", helper], check=True)
	result = subprocess.run([llvm / "lli", helper], capture_output=True, timeout=15)
	if result.returncode or result.stderr or b'"start": %xllc_.1 = alloca i8\nbr label %xllc_.if.1' not in result.stdout:
		# The helper checks private state and exposes its generated entry for assembly.
		sys.exit(f"native_expand_sections: failed staged emission: {result}")
	subprocess.run([llvm / "llvm-as", "-o", build / "sections-private.bc"], input=result.stdout, check=True)


def native_expand_bindings():
	"""Verify entry setup, source annotations and sparse collision checks."""
	source = build / "local-bindings.xlls"
	output = build / "bindings.bc"
	layout = b"%Pair = &type { left: i32, right: ptr(i8) }\n"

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
		sys.exit(f"native_expand_bindings: wrong entry or local extraction: {result}")
	subprocess.run([llvm / "llvm-as", "-o", output], input=result.stdout, check=True)
	if subprocess.run([llvm / "lli", output], timeout=10).returncode != 42:
		# The SSA parameter and the original aggregate remain usable after entry setup.
		sys.exit("native_expand_bindings: wrong execution result")
	run_example("native_bindings", 0, "tests/native", stderr=b"")
	source = build / "bindings-negative.xlls"

	result = expand(b'define void @compact([2xptr(i8)] ~p, <2xptr(i8)> ~v, [2x[3xptr(i32)]] ~n) { ret void }')
	for spelling in (b"[2x ptr]", b"<2x ptr>", b"[2x[3x ptr]]"):
		# The header, hoisted slot and entry store must all separate x from ptr.
		if result.returncode or result.stderr or result.stdout.count(spelling) != 3:
			# Check the generated instructions even if a future LLVM accepts fused tokens.
			sys.exit(f"native_expand_bindings: wrong compact type {spelling!r}: {result}")
	subprocess.run([llvm / "llvm-as", "-o", output], input=result.stdout, check=True)

	for first, second in (
		(b'%p.left = add i32 1, 2', b'%x = %p/left'),
		(b'%x = %p/left', b'%"p\\2Eleft" = add i32 1, 2'),
		(b'%p.left: i32 = add i32 1, 2', b'%x = %p/left'),
		(b'%x = %p/left', b'%p.left: i32 = add i32 1, 2')):
		# Field selection must never reserve an LLVM spelling in either definition order.
		result = expand(b'define i32 @coexist(%Pair %p) {\n  ' + first + b'\n  ' + second + b'\n  ret i32 %x\n}')
		if result.returncode or result.stderr or result.stdout.count(b"%x = extractvalue %Pair %p, 0") != 1:
			# Plain, annotated and escaped dotted names all remain independent.
			sys.exit(f"native_expand_bindings: SSA name collision: {result}")
		subprocess.run([llvm / "llvm-as", "-o", output], input=result.stdout, check=True)

	for signature, body, code in (
		(b'i32 ~x, &ref i32 ~x', b'', b'duplicate_binding'),
		(b'i32 %p', b'%x = %p/left', b'invalid_field_base'),
		(b'', b'%x = %unknown/left', b'unknown_ssa_type'),
		(b'', b'%x: %Missing = freeze i32 0', b'unknown_named_type')):
		# Distinguish invalid binding modes and unavailable structural information.
		result = expand(b'define void @bad(' + signature + b') {\n' + body + b'\nret void\n}')
		if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr:
			# A crash or unrelated parser error cannot satisfy a rejection case.
			sys.exit(f"native_expand_bindings: expected {code!r}: {result}")

	for alternate in (b"ret i32 0", b"br label %join"):
		# Changing only the other arm determines whether the annotated value dominates.
		result = expand(b'define i32 @arms(i1 %flag) {\n br i1 %flag, label %yes, label %no\n'
			b'yes:\n %v: i32 = add i32 1, 2\n br label %join\nno:\n ' + alternate + b'\njoin:\n ret i32 %v\n}')
		if result.returncode or result.stderr:
			# Expansion retains both uses and leaves graph validation to LLVM.
			sys.exit(f"native_expand_bindings: premature dominance check: {result}")
		verified = subprocess.run([llvm / "llvm-as", "-o", output], input=result.stdout, capture_output=True)
		if alternate.startswith(b"ret"):
			# The defining arm is the sole predecessor of the join.
			verified.check_returncode()
		elif not verified.returncode or b"dominate" not in verified.stderr:
			# A bypass edge makes the same raw SSA use invalid.
			sys.exit(f"native_expand_bindings: missing dominance rejection: {verified}")


def native_expand_scalar():
	"""Execute scalar storage and inspect native instruction placement and reads."""
	run_example("scalar", 42, stderr=b"")
	run_example("native_scalar", 0, "tests/native", stderr=b"")
	driver = build / "xllc"
	output = build / "scalar-native.bc"
	result = subprocess.run([driver, "expand", "tests/run/scalar.xlls"], capture_output=True, timeout=15)
	if result.returncode or result.stderr:
		# The native compiler must accept the same reference update as the bootstrap.
		sys.exit(f"native_expand_scalar: failed to expand: {result}")
	subprocess.run([llvm / "llvm-as", "-o", output], input=result.stdout, check=True)
	if subprocess.run([llvm / "lli", output], timeout=10).returncode != 42:
		# The two reads double 20 and the reference assignment adds two.
		sys.exit("native_expand_scalar: wrong scalar execution result")
	before, label, body = result.stdout.partition(b"start:")
	entry, marker, rest = body.partition(b"%marker = add")
	if (not label or not marker or b"alloca " in before or entry.count(b"alloca ") != 3
			or b"store " in entry or b"alloca " in rest or rest.count(b"store ") != 4):
		# The uninitialized slot gets only its later assignment and references have no slot.
		sys.exit(f"native_expand_scalar: wrong slot or store placement: {result.stdout!r}")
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
		b'&const One = 1\n'
		b'define i32 @read(i32 ~x) {\n ~y: i32 =\n  add i32 ~x, &One\n ret i32 ~y\n}\n'
		b'define i32 @main() {\n ~p: ptr(i32)\n ~n: i32 = &One\n ~p = &addr(~n)\n'
		b' store i32 41, ptr &addr(~n)\n %r: i32 = call i32 @read(i32 ~n)\n ret i32 %r\n}\n')
	result = subprocess.run([driver, "expand", source], capture_output=True, timeout=15)
	slots, _, _ = result.stdout.partition(b"store i32")
	if result.returncode or result.stderr or slots.count(b"alloca i32") != 2:
		# Later locals still precede the parameter store in the implicit entry block.
		sys.exit(f"native_expand_scalar: wrong parameter or operand setup: {result}")
	subprocess.run([llvm / "llvm-as", "-o", output], input=result.stdout, check=True)
	if subprocess.run([llvm / "lli", output], timeout=10).returncode != 42:
		# A native store through the direct address must feed the subsequent call.
		sys.exit("native_expand_scalar: wrong parameter result")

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
	subprocess.run([llvm / "llvm-as", "-o", output], input=result.stdout, check=True)
	if subprocess.run([llvm / "lli", output], timeout=10).returncode != 42:
		# The return load must observe the preceding store through the captured address.
		sys.exit("native_expand_scalar: return read moved before store")

	source.write_bytes(b"define i32 @main() {\n ~x: i32 = 1\n store i32 42, ptr &addr(~x) ret i32 ~x\n}\n")
	result = subprocess.run([driver, "expand", source, "-o", output], capture_output=True, timeout=15)
	if (result.returncode != 1 or result.stdout or b"error[mixed_storage_instructions]" not in result.stderr
			or b"separate line" not in result.stderr or subprocess.run([llvm / "lli", output], timeout=10).returncode != 42):
		# Do not publish reordered IR or overwrite the previously verified program.
		sys.exit(f"native_expand_scalar: unsafe same-line store and read: {result}")

	for body, code in (
		(b"~x: i32 = ~x", b"unknown_binding"),
		(b"~x: i32 = add i32 1, ~x", b"unknown_binding"),
		(b"~x: ptr = &addr(~x)", b"unknown_binding"),
		(b"~missing/field = ~rhs", b"unknown_binding"),
		(b"~x: i32\n~x: i32 = ~missing", b"duplicate_binding"),
		(b"~arg: i32", b"duplicate_binding"),
		(b"~x: i32 = null", b"storage_type_mismatch"),
		(b"~x: i32\n~x = null", b"storage_type_mismatch"),
		(b"~arg = null", b"storage_type_mismatch"),
		(b"~x: [2 x i32] = null", b"storage_type_mismatch"),
		(b"store i32 42, ptr &addr(~arg) %v = add i32 ~arg, 0", b"mixed_storage_instructions"),
		(b"~x: i64 = ~arg", b"storage_type_mismatch"),
		(b"~x: ptr(i8) = &addr(~arg)", b"storage_type_mismatch"),
		(b"%x = ~arg\n~y: i64 = %x", b"storage_type_mismatch"),
		(b"%address = &addr(~arg)\n~p: ptr(i8) = %address", b"storage_type_mismatch"),
		(b"%bad: i64 = ~arg", b"storage_type_mismatch"),
		(b"~x: i32 =", b"missing_assignment_value"),
		(b"~x: i32\nbr label %next\nnext:", b"missing_terminator"),
		(b"br label %next\n~x: i32\nnext:", b"native_region_mismatch"),
		(b"~x: i32\nswitch i32 0, label %next []\nnext:", b"missing_terminator"),
		(b"%v = add i32 1, ~arg/field", b"invalid_field_base"),
		(b"ret i32 ~arg[0]", b"invalid_index_base"),
		(b"%x = phi i32 [ ~arg, %start ]", b"direct_operand_required")):
		# Check both declaration orders and every way to read an unpublished binding.
		source.write_bytes(b"define void @bad(i32 ~arg) {\n" + body + b"\n}")
		result = subprocess.run([driver, "expand", source], capture_output=True, timeout=15)
		if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr:
			# The first error discards every staged load and slot for this definition.
			sys.exit(f"native_expand_scalar: unexpected rejection for {body!r}: {result}")
		if body.startswith(b"~missing") and b":2:1: error[" not in result.stderr:
			# Target resolution must fail before lookup of the equally invalid RHS.
			sys.exit(f"native_expand_scalar: RHS visited before destination: {result}")


def native_expand_operands():
	"""Check nested evaluation, replacement lifetimes and LLVM placement policies."""
	driver = build / "xllc"
	program = build / "operands.bc"

	def execute(path):
		"""Ask LLVM to verify the expanded program and run its observable checks."""
		result = subprocess.run([driver, "expand", path], capture_output=True, timeout=15)
		if result.returncode or result.stderr:
			# Native expansion must succeed independently of the verification command.
			sys.exit(f"native_expand_operands: expansion failed: {result}")
		subprocess.run([llvm / "llvm-as", "-o", program], input=result.stdout, check=True)
		if subprocess.run([llvm / "lli", program], timeout=10).returncode != 42:
			# The original variables example also detects duplicated or reversed native calls.
			sys.exit(f"native_expand_operands: wrong execution result for {path}")
		return result.stdout

	execute("tests/run/variables.xlls")
	ir = execute("tests/native/operands.xlls")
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
	source.write_bytes(good + b"define i32 @first(i32 %x, ...) { ret i32 %x }\n"
		b"define i32 @main() { ret i32 &(call i32 @good(i32 21)) }\n")
	execute(source)

	source.write_bytes(
		b"@a = global i32 42\n"
		b"define fastcc i32 @read(ptr %p) { %v = load i32, ptr %p ret i32 %v }\n"
		b"define i32 @main() {\n ret i32 &(call fastcc i32 @read(ptr getelementptr ; ignored (\r\n"
		b" inbounds ; ignored )\n (i32, ptr @a, i32 0)))\n}\n")
	if b"call fastcc i32 @read(ptr getelementptr ; ignored (\r\n" not in execute(source):
		# A nonvoid result and literal index keep the convention and surrounding trivia.
		sys.exit("native_expand_operands: lost multiline constant expression")

	for body, code in (
		(b"%v = phi i32 [ &(add i32 1, 2), %start ]", b"direct_operand_required"),
		(b"switch i32 1, label %no [ i32 ~x, label %yes ]", b"constant_operand_required"),
		(b"store i32 ~x, ptr getelementptr (i32, ptr @a, i32 ~x)", b"constant_operand_required"),
		(b"call void @use(ptr getelementptr\n (i32, ptr @a, i32 ~x))", b"constant_operand_required"),
		(b"call void @use(ptr getelementptr ; )\r\n inbounds ; (\n (i32, ptr @a, i32 ~x))", b"constant_operand_required"),
		(b"ret i32 &(load i32, ptr getelementptr ; ignored\n (i32, ptr @a, i32 ~x))", b"constant_operand_required"),
		(b"call void @f(ptr align ~x null)", b"constant_operand_required"),
		(b"call void @f(ptr dereferenceable(~x) null)", b"constant_operand_required"),
		(b"call void @f(metadata i32 ~x)", b"constant_operand_required"),
		(b"invoke void @f(i32 ~x) to label %ok unwind label %err", b"constant_operand_required"),
		(b"%r = musttail call i32 @g(i32 ~x)\n ret i32 ~x", b"musttail_adjacency"),
		(b"store i32 42, ptr &addr(~x) ret i32 ~x", b"mixed_storage_instructions"),
		(b"ret i32 &(add i32 1, 2 ret i32 1)", b"mixed_storage_instructions"),
		(b"ret i32 &(phi i32 [ 1, %start ])", b"unsupported_extension"),
		(b"ret i32 &(call void @f())", b"unsupported_extension"),
		(b"ret i32 &(call fastcc void @f())", b"unsupported_extension"),
		(b"ret i32 &(call cc 8 void @f())", b"unsupported_extension"),
		(b"~x = call fastcc void @f()", b"unsupported_extension"),
		(b"ret i32 " + b"&(add i32 1, " * 90 + b"2" + b")" * 90, b"expression_depth")):
		# Verify failures at the requester without publishing any prerequisites.
		source.write_bytes(b"define i32 @bad(i32 ~x) {\n " + body + b"\n}\n")
		result = subprocess.run([driver, "expand", source], capture_output=True, timeout=15)
		if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr:
			# A parser error or stack overflow must not masquerade as an operand diagnostic.
			sys.exit(f"native_expand_operands: expected {code!r} for {body!r}: {result}")
		if code == b"direct_operand_required" and b"incoming path" not in result.stderr:
			# Give the author a placement that does not alter the predecessor edges.
			sys.exit(f"native_expand_operands: missing phi guidance: {result}")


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
		data = b"%Box = &type { n: i32 }\ndefine ptr @bad(ptr %p, %Box %box) {\n &ret &addr(" + path + b")\n}\n"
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
	"""Check final element context, destination order and erased strides."""
	path = Path("tests/native/opaque_elements.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	for fragment in (b"call i64 @index()", b"call i32 @next()", b"mul i64 2, %xllc.size.0",
			b"mul i64 1, %xllc.size.0", b"call void @llvm.memmove", b"store i32 42,"):
		if ir.count(fragment) != 1:
			# Both sides of the erased copy need their own element-based offset.
			sys.exit(f"opaque element count for {fragment}: {ir!r}")
	start = ir.index(b"call i64 @index()")
	end = ir.index(b"call i32 @next()")
	if b"getelementptr i32, ptr %p, i64 %" not in ir[start:end] or b"getelementptr ptr, ptr %p," in ir:
		# Capture the destination first and never load a pointer to borrow a word.
		sys.exit(f"opaque element evaluation order or stride: {ir!r}")
	output = build / "opaque-elements.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# The result depends on the selected word, both borrows and the erased copy.
		sys.exit("incorrect opaque element execution")
	source = build / "opaque-element-cases.xlls"
	header = """&generic T, U
define void @test(ptr %p, ptr(i8) %bytes, ptr(&const) %ro, ptr(U) %src, i32 %n) {
"""
	for statement, code in (
		("%p[] = 42", "missing_element_annotation"),
		("%p[1] = %n", "missing_element_annotation"),
		("%p[][0] = i32 42", "missing_element_annotation"),
		("%a: i32 = %p[0][1]", "missing_element_annotation"),
		("%p[] = i32 42\n %a = %p[]", "missing_element_annotation"),
		("%p[] = i64 %n", "storage_type_mismatch"),
		("%bytes[1] = i32 42", "storage_type_mismatch"),
		("%a = i32 %bytes[1]", "storage_type_mismatch"),
		("%ro[] = i32 42", "readonly_store"),
		("%p[] = T %src[]", "incompatible_erased_copy"),
		("%p[] = T 42", "erased_value"),
		("%p[] = T zeroinitializer", "erased_value"),
	):
		# A prefix supplies only the missing final layout for this operation.
		source.write_text(header + statement + "\n &ret\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code:
			# Keep parser failures distinct from rejected storage operations.
			sys.exit(f"{statement}: {error}")


def check_grouped_paths(driver):
	"""Check storage identity, SSA extraction and once-only grouped indices."""
	result = subprocess.run([driver, "expand", "tests/native/grouped_paths.xlls"], capture_output=True, timeout=15, check=True)
	ir = result.stdout
	if ir.count(b"call i64 @index(") != 4 or b"load %Cell," in ir or b"extractvalue %Array " not in ir:
		# Field selection must preserve storage and evaluate only runtime indices.
		sys.exit(f"incorrect grouped path expansion: {ir!r}")
	program = build / "grouped-paths.bc"
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True)
	if subprocess.run([llvm / "lli", program], timeout=10).returncode != 42:
		# The result includes a count of the actual index side effects.
		sys.exit("incorrect grouped path result")
	source = build / "invalid-group.xlls"
	for body, code in (
		(b"(%Cell %s)/n = 0", b"invalid_ssa_address"),
		(b"&ret &addr((%Cell %s)/n)", b"invalid_ssa_address"),
		(b"(%Cell ~ro)/n = 1", b"readonly_store"),
		(b"%x = (%s)/n", b"unsupported_extension"),
		(b"%x = (%Cell @f())/n", b"unsupported_extension"),
		(b"%x = (i32 %s)/n", b"storage_type_mismatch")):
		# Every invalid root must fail before producing any IR.
		source.write_bytes(b"%Cell = &type { n: i32 }\ndefine ptr @bad(%Cell %s, &const %Cell ~ro) { " + body + b" }\n")
		result = subprocess.run([driver, "expand", source], capture_output=True, timeout=15)
		if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr:
			# Check the actual diagnostic rather than a later LLVM failure.
			sys.exit(f"grouped path {body!r} expected {code!r}: {result}")


def native_expand_paths():
	"""Check storage traversal, index widths and evaluation order through LLVM."""
	driver = build / "xllc"
	check_address_paths(driver)
	check_grouped_paths(driver)
	check_opaque_elements(driver)
	program = build / "paths.bc"
	result = subprocess.run([driver, "expand", "tests/native/paths.xlls"], capture_output=True, timeout=15)
	if result.returncode or result.stderr:
		# Expansion must succeed before asking LLVM to verify the generated paths.
		sys.exit(f"native_expand_paths: expansion failed: {result}")
	ir = result.stdout
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True)
	if subprocess.run([llvm / "lli", program], timeout=10).returncode != 42:
		# A late base load or recomputed destination changes the observed matrix.
		sys.exit("native_expand_paths: wrong pointer or index evaluation order")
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
	for body, code in (
		(b"ret i32 %opaque[1]", b"missing_element_annotation"),
		(b"ret i32 %unknown[]", b"unknown_pointer_type"),
		(b"ret ptr &addr(%p)", b"invalid_ssa_address"),
		(b"ret ptr &addr()", b"invalid_address"),
		(b"%v = phi ptr [ &addr(%p[1]), %start ]", b"direct_operand_required"),
		(b"ret i32 ~view[]", b"invalid_dereference"),
		(b"ret i32 %p[0][]", b"invalid_index_base"),
		(b"ret i32 %p[i32 %i]", b"invalid_index_type"),
		(b"ret i32 %p[%p]", b"invalid_index_type"),
		(b"ret i32 %p[i32]", b"missing_index"),
		(b"%p[0] = %p", b"storage_type_mismatch"),
		(b"%v = phi ptr [ &addr(~view[0]), %start ]", b"direct_operand_required"),
		(b"ret i32 " + b"%p[" * 80 + b"0" + b"]" * 80, b"expression_depth")):
		# Each failure must discard all intermediate loads and address calculations.
		source.write_bytes(b"define i32 @bad(ptr %opaque, ptr(i32) %p, i16 %i, &ref [2 x i32] ~view) {\n " + body + b"\n}\n")
		result = subprocess.run([driver, "expand", source], capture_output=True, timeout=15)
		if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr:
			# Distinguish the requested diagnostic from an unrelated scanner failure.
			sys.exit(f"native_expand_paths: expected {code!r} for {body!r}: {result}")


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
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True, timeout=15)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# Check both incoming edges, receiver dispatch and writes via extracted pointers.
		sys.exit("native_expand_fields: unexpected SSA field result")

	source = build / "ssa-fields-negative.xlls"
	for body, code in (
		(b"%t/value = 1", b"invalid_ssa_address"),
		(b"%x = &addr(%t/value)", b"invalid_ssa_address"),
		(b"%x = &sizeof(&addr(%t/value))", b"invalid_ssa_address"),
		(b"%x = %t/absent", b"unknown_field"),
		(b"%x = %t/inner.value", b"invalid_field_name"),
		(b"%x = %t/inner .value", b"invalid_field_name"),
		(b"%x = add i32 %t/inner.value, 1", b"invalid_field_name"),
		(b"%x = &sizeof(%t/inner.value)", b"invalid_field_name"),
		(b"%raw = freeze %N %t\n %x = %raw/value", b"unknown_ssa_type"),
		(b"br label %join\njoin:\n %x = phi i32 [ %t/value, %before ]", b"direct_operand_required"),
		(b"%t/p[] = 1", b"readonly_store"),
		(b"%t/inner.mutate()", b"receiver_requires_storage"),
		(b"%x = %t/p/value", b"missing_dereference"),
		(b"%x = %t/values[0]", b"invalid_index_base")):
		# Keep every rejected operation independent of earlier diagnostics.
		source.write_bytes(b"%Inner = &type { value: i32 }\n"
			b"%N = &type { value: i32, p: ptr(&const i32), inner: %Inner, values: [2 x i32] }\n"
			b"define void @inner.mutate(&ref %Inner ~i) { ret void }\n"
			b"define void @bad(%N %t) {\nbefore:\n " + body + b"\n ret void\n}\n")
		result = subprocess.run([driver, "expand", source], capture_output=True, timeout=10)
		if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr:
			# No partial extraction can escape on a failed path.
			sys.exit(f"native_expand_fields: expected {code!r} for {body!r}: {result}")


def check_removed_syntax(driver):
	"""Both front ends reject retired spellings before invoking LLVM."""
	expand = runpy.run_path(bootstrap)["expand"]
	source = build / "removed-syntax.xlls"
	prefix = b"%S = &type { x: i32 }\n&enum E { X }\n"
	for body, code, hint, reason in (
		(b"define i32 @f(&unpack %S %s) { &ret 0 }", b"removed_unpack", b"%name/field", "removed &unpack parameter"),
		(b"define i32 @f(%S %s) {\n &unpack %s\n &ret %s.x\n}", b"removed_unpack", b"%name/field", "removed &unpack statement"),
		(b"define i32 @f(%S ~s) { ret i32 ~s.x }", b"invalid_field_name", b"use /", "use /"),
		(b"define void @f(%S ~s) {\n ~s.x = 2\n &ret\n}", b"invalid_field_name", b"use /", "use /"),
		(b"define i32 @f(ptr(%S) %p) { &ret %p[].x }", b"invalid_field_name", b"use /", "use /"),
		(b"@x = global i32 &E.X", b"invalid_enum_reference", b"&Owner::Member", "&E::X"),
		(b"%A = &type { a: [&E.X x i8] }", b"invalid_enum_reference", b"&Owner::Member", "&E::X"),
	):
		# Isolate each use so an earlier failure cannot mask acceptance.
		data = prefix + body + b"\n"
		source.write_bytes(data)
		result = subprocess.run([driver, "expand", source], capture_output=True, timeout=10)
		if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr or hint not in result.stderr:
			# Migration errors must explain the replacement without emitting partial IR.
			sys.exit(f"native_expand_fields: missing migration diagnostic for {body!r}: {result}")
		try:
			expand(data)
		except ValueError as error:
			# Check the bootstrap's replacement separately from the native wording.
			if reason not in str(error):
				# Surface unexpected parser failures at their original location.
				raise
		else:
			# LLVM cannot identify which dotted names used to come from unpack.
			sys.exit(f"native_expand_fields: bootstrap accepted {body!r}")


def native_expand_fields():
	"""Execute nested field accesses and verify stable diagnostic facts."""
	driver = build / "xllc"
	check_ssa_fields(driver)
	check_removed_syntax(driver)
	program = build / "fields.bc"
	result = subprocess.run([driver, "expand", "tests/native/fields.xlls"], capture_output=True, timeout=15)
	if result.returncode or result.stderr:
		# Do not let an assembly failure obscure a path resolution error.
		sys.exit(f"native_expand_fields: expansion failed: {result}")
	ir = result.stdout
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True)
	if subprocess.run([llvm / "lli", program], timeout=10).returncode != 42:
		# The saved reference must retain its first address across pointer reassignment.
		sys.exit("native_expand_fields: wrong nested write or reference snapshot")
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
	text = "%Node = &type { " + layout + " }\ndefine i32 @bad(&ref %Node ~node) {\n ret i32 ~node/nope\n}\n"
	source.write_text(text)
	result = subprocess.run([driver, "expand", source], capture_output=True, timeout=10)
	if result.returncode != 1 or result.stdout or ", ".join(names).encode() not in result.stderr:
		# Human guidance remains usable without the structured renderer.
		sys.exit(f"native_expand_fields: missing field choices: {result}")
	helper = build / "native_fields.bc"
	subprocess.run([compiler, "build", "tests/native/native_fields.xlls", "-o", helper], check=True)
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
	for body, code in (
		(b"ret i32 ~obj/next/value", b"missing_dereference"),
		(b"ret i32 ~obj/next[]/absent", b"unknown_field"),
		(b"~obj/deep = %other", b"storage_type_mismatch"),
		(b"%bad: ptr(ptr(i8)) = &addr(~obj/next)", b"storage_type_mismatch"),
		(b"&ref ~bad: i32 = ~obj/next", b"storage_type_mismatch"),
		(b"&ref ~bad: i32 = 1", b"invalid_reference_address"),
		(b"&ref ~bad: i32", b"missing_reference_address"),
		(b"&ref ~bad: i32 = &addr(~bad)", b"unknown_binding"),
		(b"&ref ~obj: i32 = &addr(~obj/value)", b"duplicate_binding"),
		(b"&ref ~x: i32 = &addr(~obj/value)\n br label %exit", b"unknown_branch_target")):
		# A failing path must discard all intermediate pointer loads and GEPs.
		source.write_bytes(b"%N = &type { value: i32, next: ptr(%N), deep: ptr(ptr(i32)) }\n"
			b"define i32 @bad(&ref %N ~obj, ptr(ptr(i8)) %other) {\n " + body + b"\n}\n")
		result = subprocess.run([driver, "expand", source], capture_output=True, timeout=10)
		if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr:
			# Check the failed rule independently from its human wording.
			sys.exit(f"native_expand_fields: expected {code!r} for {body!r}: {result}")


def check_borrowing(driver):
	"""Compare implicit paths and explicit addresses through both translators."""
	path = Path("tests/native/borrow.xlls")
	output = build / "borrow.bc"
	for ir in (subprocess.check_output([driver, "expand", path], timeout=15), runpy.run_path(bootstrap)["expand"](path.read_bytes())):
		forward = ir.split(b"define void @forward(", 1)[1].split(b"}", 1)[0]
		if b"call void @bump(ptr %xllc.arg.0)" not in forward or b"load " in forward or b"alloca " in forward:
			# A matching reference forwards the original address without a spill.
			sys.exit(f"borrow changed object identity: {forward!r}")
		subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
		if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
			# Conditional exits distinguish early capture from late index evaluation.
			sys.exit("borrowed the wrong object or evaluated a skipped cleanup")

	source = build / "borrow-cases.xlls"
	header = """%Cell = &type { n: i32 }
declare void @inc(&ref i32)
declare void @read(&const i32)
declare void @cell.write(&ref %Cell)
declare void @cell.swap(&ref ptr(%Cell))
&generic T
declare void @generic(&ref T)
define void @test(ptr %raw, ptr(i8) %bytes, ptr(%Cell) ~slot, i32 %scalar, %Cell %cell,
	&const i32 ~ro, &const ptr(i32) ~pc, ptr(i32) ~p, ptr ~unknown) {
"""
	source.write_text(header + """ %ssa = alloca i32
 @inc(%ssa)
 @inc(%raw)
 @inc(~p[])
 @inc(~pc[])
 @read(i32 ~ro)
 @generic(~unknown)
 @generic<i32>(%raw)
 ~slot[].write()
 ~slot.swap()
 &ret
}
""")
	subprocess.run([driver, "build", source, "-o", output], check=True, timeout=15)
	for body, code in (
		("@inc(~p)", "invalid_reference_argument"),
		("@inc(&addr(~p))", "invalid_reference_argument"),
		("@inc(%scalar)", "invalid_reference_argument"),
		("@inc(%cell/n)", "invalid_reference_argument"),
		("@inc(i32 ~ro)", "invalid_reference_argument"),
		("@inc(null)", "invalid_reference_argument"),
		("@inc(undef)", "invalid_reference_argument"),
		("@inc(poison)", "invalid_reference_argument"),
		("@inc(ptr(i32) null)", "invalid_reference_argument"),
		("@generic(%raw)", "missing_type_arguments"),
		("~slot.write()", "incompatible_receiver"),
		("&ref ~alias: i32 = %bytes", "storage_type_mismatch"),
		("&ref ~alias: i32 = null", "invalid_reference_address"),
		("&ref ~alias = i32 ~ro", "readonly_reference"),
	):
		# Supply a complete block so a missing terminator cannot mask acceptance.
		source.write_text(header + body + "\n &ret\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code:
			# Require the semantic failure before erasure to LLVM pointers.
			sys.exit(f"{body}: {error}")


def native_expand_calls():
	"""Run observable call ordering and check diagnostics against resolved interfaces."""
	driver = build / "xllc"
	check_borrowing(driver)
	program = build / "calls-native.bc"
	result = subprocess.run([driver, "expand", "tests/native/calls.xlls"], capture_output=True, timeout=15)
	if result.returncode or result.stderr:
		# Distinguish an expansion failure from invalid generated LLVM.
		sys.exit(f"native_expand_calls: expansion failed: {result}")
	ir = result.stdout
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True)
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
	source.write_bytes(
		b"declare ptr @alloc(i64)\ndeclare fastcc i32 @native(i32)\n"
		b"define i32 @read(&ref i32 ~v) { &ret ~v }\n"
		b"define i32 @use(i32 %x) {\n %p: ptr(i32) = @alloc(4)\n"
		b" %y = call fastcc i32 @native(i32 %x)\n %p[] = %y\n &ret @read(%p)\n}\n")
	result = subprocess.run([driver, "expand", source], capture_output=True, timeout=10)
	if (result.returncode or b"%p = call ptr @alloc(i64 4)" not in result.stdout
			or b"call fastcc i32 @native(i32 %x)" not in result.stdout or b"call i32 @read(ptr %p)" not in result.stdout):
		# Explicit annotations can refine an opaque result and raw calls keep their ABI.
		sys.exit(f"native_expand_calls: incorrect ABI or missing annotation: {result}")
	subprocess.run([llvm / "llvm-as", "-o", program], input=result.stdout, check=True)

	header = (b"define i32 @take(&ref i32 ~n) { &ret ~n }\n"
		b"declare void @sink()\ndeclare i32 @id(i32)\ndeclare i32 @var(i32, ...)\n"
		b"declare fastcc i32 @fast(i32)\ndeclare i32 @attr(i32 noundef)\n")
	for body, code in (
		(b"@take()", b"wrong_arity"),
		(b"@take(~missing, 1)", b"wrong_arity"),
		(b"@take(%wrong[])", b"invalid_reference_argument"),
		(b"@take(%wrong)", b"invalid_reference_argument"),
		(b"@take(1)", b"invalid_reference_argument"),
		(b"@id(%wrong)", b"argument_type_mismatch"),
		(b"@var(1)", b"ineligible_call"),
		(b"@fast(1)", b"ineligible_call"),
		(b"@attr(1)", b"ineligible_call"),
		(b"@unknown()", b"unknown_function"),
		(b"@id(@sink())", b"void_value"),
		(b"%x = @sink()", b"void_value"),
		(b"&ret @sink()", b"void_value"),
		(b"&ret", b"missing_return_value"),
		(b"&ret %wrong", b"return_type_mismatch"),
		(b"&ret @id(,)", b"missing_list_element"),
		(b"&ret " + b"@id(" * 80 + b"0" + b")" * 80, b"expression_depth")):
		# The failed function and its successfully expanded predecessor must stay private.
		source.write_bytes(header + b"define i32 @bad(i32 ~n, ptr(i8) %wrong) {\n " + body + b"\n}\n")
		result = subprocess.run([driver, "expand", source], capture_output=True, timeout=10)
		if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr:
			# Ensure each failure identifies the intended call rule.
			sys.exit(f"native_expand_calls: expected {code!r} for {body!r}: {result}")
		if body == b"@take(%wrong[])" and (b":8:8: error[" not in result.stderr or b":1:18: note:" not in result.stderr):
			# Point to the mismatched storage argument and the original parameter.
			sys.exit(f"native_expand_calls: wrong reference locations: {result}")
		if body == b"@take()" and (b":8:2: error[" not in result.stderr or b":1:17: note:" not in result.stderr):
			# A missing operand has no source span, so cite the complete call and parameter list.
			sys.exit(f"native_expand_calls: wrong arity locations: {result}")


def native_expand_conditionals():
	"""Check conditional continuations and region requirements in both directions."""
	driver = build / "xllc"
	program = build / "conditional.bc"
	source = build / "conditional-cases.xlls"

	def expand(data):
		"""Exercise the native command independently of LLVM verification."""
		source.write_bytes(data)
		return subprocess.run([driver, "expand", source], capture_output=True, timeout=15)

	result = expand(Path("tests/native/conditional.xlls").read_bytes())
	if result.returncode or result.stderr:
		# Include the original diagnostic for any unexpected rejection.
		sys.exit(f"native_expand_conditionals: expansion failed: {result}")
	ir = result.stdout
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True)
	if subprocess.run([llvm / "lli", program], timeout=10).returncode != 42:
		# Both outcomes of the first test must avoid eager alternate evaluation.
		sys.exit("native_expand_conditionals: incorrect branching or scope restoration")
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
		verified = subprocess.run([llvm / "llvm-as", "-o", program], input=result.stdout, capture_output=True)
		if other:
			# The successful arm is the sole predecessor of the merge.
			verified.check_returncode()
		elif not verified.returncode or b"dominate" not in verified.stderr:
			# LLVM must reject the bypassing edge instead of accepting a repaired graph.
			sys.exit(f"native_expand_conditionals: missing dominance rejection: {verified}")

	# Native whitespace can separate a return type from its operand or join two blocks.
	fragments = (
		b"define i32 @split(i1 %flag, i32 %n) {\nentry:\n &if %flag { &ret 1 }\n ret i32\n %n\n}\n",
		b"define i32 @inline(i1 %flag, i32 %n) {\nentry:\n ~x: i32 = 1\n br label %a a: ret i32 %n\n}\n",
		b'define i32 @chain(i32 ~n) {\n br label %a a: br label %"b" "b": ret\n i32 ; value\n ~n\n}\n',
		b"define { i32, i32 } @pair(i1 %flag) {\n &if %flag { unreachable }\n ret\n { i32, i32 }\n zeroinitializer\n}\n",
		b"define ptr @address(i1 %flag) {\n &if %flag { unreachable }\n ret ptr getelementptr\n (i8, ptr null, i64 1)\n}\n")
	result = expand(b"".join(fragments))
	if result.returncode or b"ret i32\n %n" not in result.stdout or b"br label %a a: ret i32 %n" not in result.stdout:
		# Raw return operands and same-line block boundaries retain their original bytes.
		sys.exit(f"native_expand_conditionals: lost native instruction boundary: {result}")
	subprocess.run([llvm / "llvm-as", "-o", program], input=result.stdout, check=True)

	native = b"define void @raw(ptr %p) {\n indirectbr ptr %p, [label %done]\ndone:\n ret void\n}\n"
	result = expand(native)
	if result.returncode or result.stdout != native:
		# Entirely native exceptional or indirect transfers remain LLVM's responsibility.
		sys.exit(f"native_expand_conditionals: changed native transfer: {result}")
	result = expand(b'define void @digits(i1 %c) {\nentry:\n br label %0\n0:\n'
		b' ~n: i32 = 1\n br label %"0"\n"0":\n &ret\n}\n')
	if result.returncode or result.stderr:
		# The numeric slot and quoted digit name belong to different regions.
		sys.exit(f"native_expand_conditionals: conflated label identities: {result}")
	subprocess.run([llvm / "llvm-as", "-o", program], input=result.stdout, check=True)

	header = b"define void @bad(i1 %flag, i32 %n, ptr %ptr) {\nentry:\n"
	for body, code in (
		(b"br i1 %flag, label %init\n , label %end\ninit:\n ~x: i32 = 1\n &ret\nend:\n &ret", b"native_region_mismatch"),
		(b"br i1 %flag, label %end, label %init\ninit:\n &ref ~x: i32 = %ptr\n &ret\nend:\n &ret", b"native_region_mismatch"),
		(b"br i1 %flag, label %end, label %init init:\n ~x: i32 = 1\n ret void end: ret void", b"native_region_mismatch"),
		(b"~x: i32\n br label %entry", b"native_region_mismatch"),
		(b'br label %"in\\6Eer"\n &if %flag { inner: &ret }', b"native_region_mismatch"),
		(b"&if %flag { br label %right } &else { right: &ret }", b"native_region_mismatch"),
		(b"&if %flag { br label %after }\nafter:\n &ret", b"native_region_mismatch"),
		(b"switch i32 %n, label %init [\n i32 1, label %end\n]\ninit:\n ~x: i32\n &ret\nend:\n &ret", b"native_region_mismatch"),
		(b"switch i32 %n, label %end[]\n ~x: i32\nend:\n &ret", b"native_region_mismatch"),
		(b"~x: i32\n indirectbr ptr %ptr, [label %end]\nend:\n &ret", b"unsupported_native_edge"),
		(b"invoke void @f() to label %ok unwind label %err\nok:\n ~x: i32\n &ret", b"unsupported_native_edge"),
		(b"~x: i32 = 1\n switch i32 ~x, label %end [ i32 %n, label %end ]\nend:\n &ret", b"constant_operand_required"),
		(b"~x: i32 = 1\n switch i32 ~x, label %end\n [ i32 ~x, label %end ]\nend:\n &ret", b"constant_operand_required"),
		(b"&if %flag { &ret } &else { unreachable }\n ; blank\n &ret", b"instruction_after_terminator"),
		(b"&ret\n unreachable", b"instruction_after_terminator"),
		(b"&if %flag { &ret }", b"missing_terminator"),
		(b"&if %flag { ~x: i32 = 0 }\n ~x = ~x", b"unknown_binding"),
		(b"&if %n { &ret }", b"condition_type_mismatch"),
		(b"&if !!%flag { &ret }", b"invalid_condition"),
		(b"&if { &ret }", b"missing_condition"),
		(b"&if %flag", b"missing_arm_body"),
		(b"&if %flag { &ret }\n &else { &ret }", b"unexpected_arm"),
		(b"&if %flag {} &else {} &else {}", b"unexpected_arm"),
		(b"&if true { " * 80 + b"&ret" + b" }" * 80, b"control_depth")):
		# Each failure must withhold already staged instructions and labels.
		result = expand(header + b" " + body + b"\n}\n")
		if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr or b"help:" not in result.stderr:
			# Checking the rule prevents unrelated parsing errors from passing.
			sys.exit(f"native_expand_conditionals: expected {code!r} for {body!r}: {result}")
		if code == b"native_region_mismatch" and (b"note:" not in result.stderr or b"at line " not in result.stderr):
			# Retain the branch, conflicting target and region boundary together.
			sys.exit(f"native_expand_conditionals: incomplete jump diagnostic: {result}")
		if body.startswith(b"&if %flag { &ret } &else") and b":3:2: note:" not in result.stderr:
			# The whole conditional closed the block, not just its last return.
			sys.exit(f"native_expand_conditionals: wrong terminator origin: {result}")


def native_expand_loops():
	"""Verify structured exits, lexical regions and single-evaluation propagation."""
	driver = build / "xllc"
	program = build / "loops-native.bc"

	def execute(path):
		"""Ask LLVM to check every block and execute the fixture's observable counters."""
		result = subprocess.run([driver, "expand", path], capture_output=True, timeout=15)
		if result.returncode or result.stderr:
			# Preserve the native diagnostic independently of any LLVM failure.
			sys.exit(f"native_expand_loops: failed expansion of {path}: {result}")
		subprocess.run([llvm / "llvm-as", "-o", program], input=result.stdout, check=True)
		status = subprocess.run([llvm / "lli", program], timeout=10).returncode
		if status != 42:
			# Each failure path in the execution fixtures has its own return code.
			sys.exit(f"native_expand_loops: {path} returned {status}, expected 42")
		return result.stdout

	execute("tests/run/control.xlls")
	guard = execute("tests/run/try.xlls")
	if guard.count(b"call i1 @advance(") != 1 or guard.count(b"ret i1 false") != 1:
		# All three guards share one failure return without duplicating the operand.
		sys.exit(f"native_expand_loops: duplicated guard or failure path: {guard!r}")
	shared = execute("tests/native/shared_failure.xlls")
	run = shared.split(b"define internal i1 @run(", 1)[1].split(b"\n}", 1)[0]
	check = shared.split(b"define internal i1 @check(", 1)[1].split(b"\n}", 1)[0]
	if run.count(b"ret i1 false") != 3 or run.count(b"call void @count(") != 3:
		# One shared return, two inline failures and the normal arm cleanup.
		sys.exit(f"native_expand_loops: incorrect failure or cleanup sharing: {run!r}")
	if check.count(b"ret i1 false") != 1:
		# Repeated guards in a second function need their own definition.
		sys.exit(f"native_expand_loops: missing function-local return: {check!r}")
	ir = execute("tests/native/loops.xlls")
	closed = ir.split(b"define void @closed()", 1)[1].split(b"}", 1)[0]
	if closed.count(b"br label %") != 1 or b"ret void" not in closed or b"unreachable" not in closed:
		# LLVM accepts anonymous dead blocks, so also forbid a redundant back edge.
		sys.exit(f"native_expand_loops: unexpected transfer after return: {closed!r}")
	if b"xor i1" in ir or ir.count(b"call i1 @visit(") != 1:
		# A negated condition swaps destinations and header work is emitted only once.
		sys.exit("native_expand_loops: incorrect condition lowering")

	source = build / "loop-cases.xlls"
	for result_type, body, code in (
		(b"void", b"&break", b"outside_loop"),
		(b"void", b"&if %flag { &continue }", b"outside_loop"),
		(b"void", b"&while false { &break }\n &continue", b"outside_loop"),
		(b"void", b"&while true { &break %flag }", b"unexpected_loop_operand"),
		(b"void", b"&while true { &continue }", b"missing_terminator"),
		(b"void", b"&while true { &ret }", b"missing_terminator"),
		(b"void", b"&while true { &break\n &ret }", b"instruction_after_terminator"),
		(b"void", b"&while true { &continue\n &ret }", b"instruction_after_terminator"),
		(b"void", b"&while true { ~n: i32 = 1\n &break }\n ~n = ~n", b"unknown_binding"),
		(b"void", b"&while true { br label %entry }\n &ret", b"native_region_mismatch"),
		(b"void", b"&while true { br label %done }\ndone: &ret", b"native_region_mismatch"),
		(b"void", b"br i1 %flag, label %inside, label %start\nstart:\n &while %flag { inside: &break }\n &ret",
			b"native_region_mismatch"),
		(b"void", b"&while true { switch i1 %flag, label %next [i1 true, label %end]\nnext: &continue }\nend: &ret",
			b"native_region_mismatch"),
		(b"void", b"&while true { &while false { br label %outer }\nouter: &break }\n &ret", b"native_region_mismatch"),
		(b"void", b"&while %n { &break }", b"condition_type_mismatch"),
		(b"void", b"&while { &break }", b"missing_condition"),
		(b"void", b"&while true", b"missing_loop_body"),
		(b"void", b"&while true {} &else {}", b"unexpected_loop_suffix"),
		(b"void", b"&while true {} &ret", b"unexpected_loop_suffix"),
		(b"void", b"&while true {} &if true { &ret }", b"unexpected_loop_suffix"),
		(b"void", b"&while true {} &unknown", b"unexpected_loop_suffix"),
		(b"void", b"&if true {} &ret", b"unexpected_arm"),
		(b"i32", b"&try %flag", b"invalid_try_result"),
		(b"void", b"&try true", b"invalid_try_result"),
		(b"i1", b"&try", b"missing_condition"),
		(b"i1", b"&try !%n", b"condition_type_mismatch"),
		(b"i1", b"&try true", b"missing_terminator"),
		(b"void", b"&while true { &if true { " * 34 + b"&break" + b" } }" * 34, b"control_depth")):
		# The binding and transfer scope must be correct even after earlier arms close.
		source.write_bytes(b"define " + result_type + b" @bad(i1 %flag, i32 %n) {\nentry:\n " + body + b"\n}\n")
		result = subprocess.run([driver, "expand", source], capture_output=True, timeout=15)
		if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr or b"help:" not in result.stderr:
			# Reject silent failures, partial IR and unrelated syntax diagnostics.
			sys.exit(f"native_expand_loops: expected {code!r} for {body!r}: {result}")
		if code == b"invalid_try_result" and (b":3:2: error[" not in result.stderr or b":1:8: note:" not in result.stderr):
			# Cite both the propagation directive and the incompatible return type.
			sys.exit(f"native_expand_loops: missing guard locations: {result}")


def native_generic_evidence():
	"""Check simultaneous substitution and source origins before erasing pointers."""
	driver = build / "xllc"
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
			sys.exit(f"native_generic_evidence: missing layout sequence {expected!r}: {ir!r}")
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# Distinct exit codes in the fixture identify incorrect substitutions.
		sys.exit("native_generic_evidence: incorrect forwarded layouts")

	path = build / "evidence-errors.xlls"
	header = ("&generic T\ndeclare void @same(ptr(T), ptr(T), ptr(T))\n"
		"&generic K, V\ndefine void @test(ptr(K) %a, ptr(V) %b, ptr %opaque, "
		"ptr(ptr) %slot, ptr(ptr(i8)) %typed) {\n %raw = inttoptr i64 0 to ptr\n ")
	for call, first, later in (
		("@same(%a, %b, %slot)", "%a", "%b"),
		("@same(%opaque, %slot, %typed)", "%slot", "%typed"),
		("@same(%raw, %a, %b)", "%a", "%b"),
	):
		# Compare original use ranges even when two LLVM operands have identical types.
		path.write_text(header + call + "\n ret void\n}\n")
		result = subprocess.run([driver, "check", path, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		data = path.read_bytes()
		if (error["code"] != "conflicting_type_arguments" or "T" not in error["message"] or not error.get("help") or
				selected(data, error["location"]) != later or selected(data, error["related"]["location"]) != first or
				error["location"]["line"] != 6 or error["related"]["location"]["line"] != 6):
			# Retain the first disagreement, including its initial binding site.
			sys.exit(f"native_generic_evidence: wrong conflict origins for {call}: {error}")
	for call, code in (
		("@same(null, %opaque, %raw)", "missing_type_arguments"),
		("@same<K>(%a, %b, %opaque)", "argument_type_mismatch"),
		("@same<ptr>(%slot, %typed, null)", "argument_type_mismatch"),
	):
		# Opaque arguments supply no guesses and explicit lists cannot override known types.
		path.write_text(header + call + "\n ret void\n}\n")
		result = subprocess.run([driver, "expand", path], capture_output=True, timeout=15)
		if result.returncode != 1 or result.stdout or b":6:" not in result.stderr or code.encode() not in result.stderr:
			# An assembler failure cannot stand in for source validation.
			sys.exit(f"native_generic_evidence: wrong diagnostic for {call}: {result}")


def native_inferred_bindings():
	"""Check local scope, destination evidence and single evaluation against explicit calls."""
	driver = build / "xllc"
	path = Path("tests/native/inferred_bindings.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	source = build / "inferred-cases.xlls"
	text = path.read_text().replace("= @obtain(", "= @obtain<i32>(").replace("&(@obtain(", "&(@obtain<i32>(")
	text = text.replace("&ret @box(", "&ret @box<i32>(").replace("= @first(", "= @first<i32>(")
	text = text.replace("= @pair(", "= @pair<i32, i16>(").replace("= @relay(", "= @relay<i32>(")
	text = text.replace("&ret @readValue(", "&ret @readValue<U>(")
	source.write_text(text)
	if subprocess.check_output([driver, "expand", source], timeout=15) != ir:
		# Resolving layouts from the destination must consume no names or instructions.
		sys.exit("native_inferred_bindings: destination and explicit calls differ")
	if ir.count(b"call i64 @index(") != 3 or ir.count(b"call ptr @obtain(") != 4:
		# Discovery cannot execute a producer or an index on either side of the assignment.
		sys.exit("native_inferred_bindings: missing or repeated effect")
	output = build / "inferred-bindings.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# The runtime trace checks order, copy independence and active binding updates.
		sys.exit("native_inferred_bindings: incorrect result")

	pilot = Path("tests/fixtures/pilot")
	inferred = subprocess.check_output([driver, "expand", pilot / "collections.xlls"], timeout=15)
	if inferred != subprocess.check_output([driver, "expand", pilot / "receiver.xlls"], timeout=15):
		# Inferring an erased local must preserve the independent pre-growth snapshot.
		sys.exit("native_inferred_bindings: changed erased snapshot")
	check_append(inferred)

	header = """
&generic T
declare ptr(T) @make()
&generic T
declare T @pick(T, T)
&generic T
declare ptr(T) @id(ptr(T))
&generic A, B
%Pair = &type { left: ptr(A), right: ptr(B) }
&generic A, B
declare %Pair(A, B) @pair(ptr(A))
&generic T
declare %Pair(T, T) @same()

; The unannotated arithmetic result cannot supply initializer evidence.
define void @probe(ptr %opaque, i16 %small, i32 %wide, ptr(i16) %short) {
 %raw = add i32 1, 2
"""
	for statement, code, site in (
		("~x = ~x", "unknown_binding", "~x"),
		("~x = &addr(~x)", "unknown_binding", "~x"),
		("~x/field = true", "unknown_binding", "~x"),
		("~x[0] = 4", "unknown_binding", "~x"),
		("~count = &Unknown.Count", "unknown_symbolic_literal", "&Unknown.Count"),
		("~count: i64 = &Unknown.Count", "unknown_symbolic_literal", "&Unknown.Count"),
		("~x = null", "missing_initializer_type", "null"),
		("~x = undef", "missing_initializer_type", "undef"),
		("~x = poison", "missing_initializer_type", "poison"),
		("~x = zeroinitializer", "missing_initializer_type", "zeroinitializer"),
		("~x = { i32 1 }", "missing_initializer_type", "{ i32 1 }"),
		("~x = add i32 1, 2", "missing_initializer_type", "add i32 1, 2"),
		("~x = %raw", "missing_initializer_type", "%raw"),
		("~x = @make()\n~y: ptr(i32) = ~x", "missing_type_arguments", "@make"),
		("~x: ptr = @make()", "missing_type_arguments", "@make"),
		("&ref ~x = %opaque", "missing_reference_type", "%opaque"),
		("~x = true\n~x = i32 42", "storage_type_mismatch", "i32 42"),
		("~x = %wide\n~x: i32 = 0", "duplicate_binding", "~x"),
		("~x: %Pair(i32, i16) = @pair(%short)", "storage_type_mismatch", "@pair(%short)"),
		("~x: %Pair(i32, i16) = @same()", "incompatible_result_type", "@same"),
		("~x: ptr(i32) = @id(%short)", "storage_type_mismatch", "@id(%short)"),
		("~x: i32 = @pick(%small, %wide)", "conflicting_type_arguments", "%wide"),
		("~x: i32 = @pick<i16>(0, 1)", "storage_type_mismatch", "@pick<i16>(0, 1)"),
	):
		# A later declaration or an expected result cannot repair a conflicting use.
		source.write_text(header + statement + "\nret void\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Retain the problematic initializer or path alongside a concrete correction.
			sys.exit(f"native_inferred_bindings: {statement}: {error}")


def native_nested_inference():
	"""Compare nested decisions with explicit layouts and preserve original diagnostic spans."""
	driver = build / "xllc"
	path = Path("tests/native/nested_inference.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	source = build / "nested-cases.xlls"
	text = path.read_text().replace("&ret @pass(@make(", "&ret @pass<i16>(@make<i16>(")
	text = text.replace("= @first(@make(", "= @first<i32>(@make<i32>(")
	text = text.replace("= @first(&(@make(", "= @first<i32>(&(@make<i32>(").replace(", @pass(&addr(~word))", ", @pass<i32>(&addr(~word))")
	text = text.replace("~default = @id(@id(", "~default = @id<i64>(@id<i64>(")
	text = text.replace("= @id(@id(", "= @id<i32>(@id<i32>(")
	text = text.replace("= @id(@choose(", "= @id<i32>(@choose<i32>(")
	text = text.replace("= @width('*', @forward(@pair(", "= @width<i32, i16>('*', @forward<i32, i16>(@pair<i32, i16>(")
	source.write_text(text)
	if subprocess.check_output([driver, "expand", source], timeout=15) != ir:
		# Discovery cannot consume names, add instructions or change hidden layouts.
		sys.exit("native_nested_inference: explicit and inferred calls differ")
	output = build / "nested-inference.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# The runtime trace covers evaluation order, widths and sibling completion.
		sys.exit("native_nested_inference: wrong layout or repeated effect")

	header = """
&generic T
declare T @id(T)
&generic T
declare T @choose(T, T)
&generic T
declare ptr(T) @make()
&generic T
declare ptr(T) @pass(ptr(T))
&generic T
declare ptr(T) @first(ptr(T), ptr(T))
&generic T
declare i64 @only(T)
&generic T
declare i32 @hidden()

; Provide established evidence independently of any literal defaults.
define void @probe(i16 %small, i32 %wide, ptr(i16) %short, ptr(i32) %word) {
"""
	# A long chain must finish within one discovery and one completion per call.
	source.write_text(header + "~x: i32 = " + "@id(" * 63 + "42" + ")" * 63 + "\nret void\n}\n")
	chain = subprocess.check_output([driver, "expand", source], timeout=15)
	if chain.count(b"call void @id(") != 63:
		# Each nested result needs one independent output slot and invocation.
		sys.exit("native_nested_inference: incomplete or repeated call chain")
	for statement, code, site, first in (
		("~x: i32 = " + "@id(" * 65 + "42" + ")" * 65, "expression_depth", "@id(42)", None),
		("~x: ptr(i32) = &(select i1 true, ptr &(@pass(@make())), ptr null)", "missing_type_arguments", "@pass", None),
		("~x = @first(@make(), @make())", "missing_type_arguments", "@first", None),
		("~x = @pass(@make())\n~y: ptr(i16) = ~x", "missing_type_arguments", "@pass", None),
		("~x = @only(@hidden())", "missing_type_arguments", "@hidden", None),
		("~x: i32 = @id(@id(i16 42))", "storage_type_mismatch", "@id(@id(i16 42))", None),
		("~x: i32 = @id(@id<i16>(42))", "storage_type_mismatch", "@id(@id<i16>(42))", None),
		("~x = @id(@choose(%small, %wide))", "conflicting_type_arguments", "%wide", "%small"),
		("~x: i32 = @choose(@id(%small), %wide)", "conflicting_type_arguments", "%wide", "@id(%small)"),
		("~x = @choose(@id('*'), @id(42))", "conflicting_type_arguments", "@id(42)", "@id('*')"),
		("~x = @first(@pass(%short), %word)", "conflicting_type_arguments", "%word", "@pass(%short)"),
		('~x = @first(@pass(&z"x"), %word)', "argument_type_mismatch", '&z"x"', None),
	):
		# A weaker context cannot repair conflicting hard evidence or reinterpret a byte pointer.
		source.write_text(header + statement + "\nret void\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		data = source.read_bytes()
		if error["code"] != code or selected(data, error["location"]) != site or not error.get("help"):
			# Missing evidence and mismatches must cite the original operand or callee.
			sys.exit(f"native_nested_inference: {statement}: {error}")
		if first and selected(data, error["related"]["location"]) != first:
			# A second argument must never replace the first constraint's origin.
			sys.exit(f"native_nested_inference: lost first origin: {error}")


def native_local_queries():
	"""Check unevaluated local types, array counts and source-qualified layouts."""
	driver = build / "xllc"
	path = Path("tests/native/local_queries.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	pure = ir.split(b"define i32 @main()", 1)[0]
	if (b" = load " in pure or b" = getelementptr " in pure or b"store " in pure or
			b"alloca " in pure or b"private unnamed_addr" in ir or pure.count(b"call ") != 1):
		# Null bases, dynamic indices and byte literals must not generate prerequisites.
		sys.exit("native_local_queries: materialized an unevaluated value")
	if (b"call i64 @width(i64 %xllc.size.0, i64 %xllc.align.0)" not in pure or
			b"[2 x ptr addrspace(1)]" not in pure or b"%inner = add i64 0, 4" not in pure):
		# Preserve the original binder, address space and resolved symbolic count.
		sys.exit("native_local_queries: lost layout evidence")
	output = build / "local-queries.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# A misplaced load through a null pointer also fails the runtime check.
		sys.exit("native_local_queries: incorrect query result")

	source = build / "local-query-cases.xlls"
	header = """
%Name = &type { rows: [2 x [4 x i16]] }
declare i32 @effect()
&generic T
define void @f(i32 %i, ptr([4 x i32]) %ptr, ptr %opaque, ptr(i8) ~view, &ref T ~item, &ref %Name ~n) {
 %raw = add i32 1, 2
 ~slice = &s"abc"
"""
	for statement, code, site in (
		("~x: &typeof(%Name)", "unknown_query_value", "%Name"),
		("~x = &sizeof(%raw)", "unknown_query_value", "%raw"),
		("~x = &alignof(%missing)", "unknown_query_value", "%missing"),
		("~x = &len(~view)", "invalid_length_type", "&len(~view)"),
		("~x = &len(~item)", "invalid_length_type", "&len(~item)"),
		("~x = &len(~n)", "invalid_length_type", "&len(~n)"),
		("~x = &len(~slice)", "invalid_length_type", "&len(~slice)"),
		("~x = &len(%ptr)", "invalid_length_type", "&len(%ptr)"),
		("~x = &len(%opaque[])", "missing_element_annotation", "[]"),
		("~x = &len(~n/rows[])", "invalid_dereference", "[]"),
		("~x = &len(~n/rows[~missing])", "unknown_binding", "~missing"),
		("~x = &len(~n/rows[%opaque])", "invalid_index_type", "%opaque"),
		("~x = &len(~n/rows[i8 300])", "integer_literal_overflow", "300"),
		("~x = &len(~n/rows[i64 %i])", "invalid_index_type", "%i"),
		("~x = &sizeof(~n/rows[%raw])", "unknown_query_value", "%raw"),
		("~x: &typeof(~n/rows[@effect()])", "invalid_query_operand", "@effect()"),
		("~x = &sizeof(@effect())", "invalid_query_operand", "@effect()"),
		("~x = &alignof(~n.run())", "invalid_query_operand", "~n.run()"),
		("~x: &typeof(&(add i32 1, 2))", "invalid_query_operand", "&(add i32 1, 2)"),
		("~x: [2 x &typeof(~item)]", "dynamic_member", "&typeof(~item)"),
		("~x: &typeof(&addr(~n/rows[0][0])) = &addr(~n/rows)", "storage_type_mismatch", "&addr(~n/rows)"),
		("~x: &typeof(~n).rows", "invalid_typeof", "&typeof(~n).rows"),
		("~x = &len", "invalid_len", "&len"),
		("~x = &len([18446744073709551616 x i8])", "length_overflow", "&len([18446744073709551616 x i8])"),
		("~x = &alignof(&Unknown)", "unknown_symbolic_literal", "&Unknown"),
		('~x = &sizeof(&z"\\GG")', "invalid_string_escape", '&z"\\GG"'),
	):
		# Invalid uses must fail before an operand can reach LLVM verification.
		source.write_text(header + statement + "\nret void\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Report the original index, type query or unresolved name with a correction.
			sys.exit(f"native_local_queries: {statement}: {error}")


def native_local_aliases():
	"""Check alias lifetime, canonical type identity and native name isolation."""
	driver = build / "xllc"
	path = Path("tests/native/local_aliases.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	if (b"&alias" in ir or b"%increment = add i16 %Shared, 1" not in ir or
			b"call i64 @width(i64 %xllc.size.1, i64 %xllc.align.1)" not in ir):
		# Local types are transparent and never rename a same-spelled SSA use.
		sys.exit("native_local_aliases: lost native spelling or binder identity")
	aliases = [item["name"] for item in inspect_json(path)["declarations"] if item["kind"] == "alias"]
	if aliases != ["%Word", "%Link"]:
		# Inspection owns the written module interface only.
		sys.exit(f"native_local_aliases: unexpected module aliases: {aliases}")
	output = build / "local-aliases.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# Both sibling arms, a nested scope and the post-loop use must agree.
		sys.exit("native_local_aliases: incorrect result")

	source = build / "local-alias-cases.xlls"
	# Force growth after capturing an outer type, then reuse the inner table slots.
	chain = "".join(f" &alias %A{i} = %A{i - 1}\n" for i in range(1, 96))
	source.write_text("define i64 @large() {\n &alias %A0 = i32\n &if true {\n" + chain +
		" %saved: %A95 = add i32 1, 2\n }\n &alias %A1 = i8\n &ret &sizeof(&typeof(%saved))\n}\n")
	grown = subprocess.check_output([driver, "expand", source], timeout=15)
	if b"getelementptr (i32, ptr null, i32 1)" not in grown:
		# The function-wide annotation outlives the arm that provided its alias.
		sys.exit("native_local_aliases: alias array growth changed a saved type")

	header = """
%Native = type { i32 }
%Word = &alias i32
&generic T
%Box = &type { item: ptr(T) }
&generic T
%Link = &alias ptr(T)

; A local alias can use T, but it cannot declare another generic template.
&generic T
define void @probe(&ref T ~item) {
 %raw = add i32 1, 2
"""
	for statement, code, site, first in (
		("&alias %A = i32\n&if true {\n &alias %A = ptr(%A)\n &alias %A = i8\n}", "duplicate_local_alias", "%A", "%A"),
		("&alias %A = i32\n&alias %A = i8", "duplicate_local_alias", "%A", "%A"),
		('&alias %"A" = i32\n&alias %A = i8', "duplicate_local_alias", "%A", '%"A"'),
		("&alias %A = i32\nbr label %next\nnext:\n&alias %A = i8", "duplicate_local_alias", "%A", "%A"),
		("&alias %Native = i32", "local_alias_conflict", "%Native", "%Native"),
		("&alias %Word = i32", "local_alias_conflict", "%Word", "%Word"),
		("&alias %Box = i32", "local_alias_conflict", "%Box", "%Box"),
		("&alias %Link = i32", "local_alias_conflict", "%Link", "%Link"),
		("&alias %A = %A", "unknown_named_type", "%A", None),
		("&alias %A = ptr(%B)\n&alias %B = i32", "unknown_named_type", "%B", None),
		("&alias %A = ptr(%Missing(i32))", "unknown_named_type", "%Missing", None),
		("&alias %A = &typeof(%raw)", "unknown_query_value", "%raw", None),
		("&alias %A = ptr(i32 garbage)", "invalid_local_alias", "i32 garbage", None),
		("&alias %A(T) = ptr(T)", "invalid_local_alias", "(T)", None),
		("&generic U\n&alias %A = ptr(U)", "misplaced_generic", "&generic", None),
		("&alias %A = i32\n~x: %A(i16)", "unexpected_type_arguments", "(i16)", "%A"),
		("&alias %A = T\n~x: [2 x %A]", "dynamic_member", "%A", None),
		("&if true { &alias %A = i8 } &else { ~x: %A }", "unknown_named_type", "%A", None),
		("&while false { &alias %A = i8 }\n~x: %A", "unknown_named_type", "%A", None),
	):
		# Reject unresolved targets at the declaration even if nobody uses them.
		source.write_text(header + statement + "\nret void\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		data = source.read_bytes()
		if error["code"] != code or selected(data, error["location"]) != site or not error.get("help"):
			# Identify the original name or type fragment and a usable correction.
			sys.exit(f"native_local_aliases: {statement}: {error}")
		if first:
			# A duplicate or template application must identify the earlier declaration.
			related = error["related"]["location"]
			if selected(data, related) != first or related["range"][0] >= error["location"]["range"][0]:
				# Matching spellings alone cannot distinguish the two declaration sites.
				sys.exit(f"native_local_aliases: missing original declaration: {error}")


def native_type_substitution():
	"""Verify pure native edits, inspected source ranges and erased layout errors."""
	driver = build / "xllc"
	path = Path("tests/native/type_substitution.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	for fragment in (
		b"%Data = type { i32, [2 x ptr] }", b"%Native = type { i32, ptr }",
		b"@list = constant [2 x i32] [ i32 41, i32 42 ]",
		b'@"&type(%Missing)" = constant [11 x i8] c"&typeof(%x)"',
		b"comment keep &type(%Missing) and &typeof(%missing).",
		b"%box = alloca %Box", b"%links = alloca [2 x ptr]", b"%a = alloca [16 x ptr]",
		b"done:\n\t%r = phi i32 [ %v, %a ], [ 41, %b ]",
		b'%"&typeof(~missing)" = add i32 0, %r',
		b'%y = call i32 @get(i32 %"&typeof(~missing)")',
	):
		# Each form has a single exact expansion, including opaque quoted text.
		if fragment not in ir:
			sys.exit(f"native_type_substitution: missing {fragment!r}")
	if ir.count(b"load ") != 1 or b"getelementptr" in ir:
		# Neither path discovery nor a phi type can materialize prerequisites.
		sys.exit("native_type_substitution: evaluated a type query")
	fn = next(d for d in inspect_json(path)["declarations"] if d["name"] == "@get")
	for typ in (fn["return"], fn["parameters"][0]["type"]):
		# The range belongs to the entire marker even after alias resolution.
		if selected(path.read_bytes(), typ) != "&type(%Word)" or typ["llvm"] != "i32":
			sys.exit(f"native_type_substitution: lost signature range: {typ}")
	output = build / "type-substitution.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# The global, phi and explicitly typed native call must agree.
		sys.exit("native_type_substitution: incorrect result")

	source = build / "type-substitution-cases.xlls"
	# Import resolution selects the qualified name while each adjacent type has its own edit.
	source.write_text("""&import <string.h> as libc
%Size = &alias i64
@address = global &type(ptr) libc::@strlen

; The argument type is discovered without evaluating the mutable operand twice.
define i64 @length(ptr ~value) {
 %n = call &type(%Size) libc::@strlen(&typeof(~value) ~value)
 ret &type(%Size) %n
}
""")
	env = dict(os.environ, XLLC_BINDINGS_DIR=str(Path("bindings").resolve()))
	calls = subprocess.check_output([driver, "expand", source], env=env, timeout=15)
	if b"@address = global ptr @strlen" not in calls or b"call i64 @strlen(ptr %" not in calls or calls.count(b"load ptr") != 1:
		# The call requires one load and the global needs only a constant address.
		sys.exit(f"native_type_substitution: qualified operand edits: {calls!r}")
	subprocess.run([llvm / "llvm-as", "-o", output], input=calls, check=True, timeout=15)

	header = "&generic T\ndefine void @probe(&ref T ~item) {\n&alias %Cell = T\n%slot = alloca "
	for expr, code, site in (
		("&type(T)", "invalid_native_type", "&type(T)"),
		("&type(%Cell)", "invalid_native_type", "&type(%Cell)"),
		("&typeof(~item)", "invalid_native_type", "&typeof(~item)"),
		("&type([2 x %Cell])", "dynamic_member", "%Cell"),
		("&type([i32])", "unbounded_array", "[i32]"),
		("&type(ptr(%Missing(i32)))", "unknown_named_type", "%Missing"),
		("&typeof(%unknown)", "unknown_query_value", "%unknown"),
		("&typeof(@next())", "invalid_query_operand", "@next()"),
		("&type(i32, i16)", "invalid_native_type", "i32, i16"),
		("&type", "invalid_type_marker", "&type"),
	):
		# Require a source correction before any invalid type reaches LLVM.
		source.write_text(header + expr + "\nret void\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Select the original occurrence even for a transparent alias.
			sys.exit(f"native_type_substitution: {expr}: {error}")


def native_materialized_operands():
	"""Check native type/value pairs, evaluation order and placement diagnostics."""
	driver = build / "xllc"
	path = Path("tests/native/materialized_operands.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	if ir.count(b"ret ptr addrspace(1) %p") != 2 or b" = addrspace(" in ir:
		# Both inferred and asserted qualified pointers must remain single operands.
		sys.exit("native_materialized_operands: lost pointer address space")
	dispatch = ir.split(b"define i32 @dispatch(", 1)[1].split(b"\n}", 1)[0]
	steps = re.findall(rb" = (load ptr|load i32|call i64 @advance|getelementptr i32|call i32 %callback)", dispatch)
	index = [b"load ptr", b"call i64 @advance", b"getelementptr i32"]
	if steps != index + [b"load i32"] + index + [b"load i32", b"call i32 %callback"]:
		# Only the first index reads its element. The last load reads the counter.
		sys.exit(f"native_materialized_operands: incorrect evaluation order: {steps}")
	for fragment in (
		b"ptr nonnull %next)", b"ret i32 %answer", b"ret ptr %xllc.arg.0",
		b"call void (...) %sink(i64 42, i1 true, i8 65, double 1.5,",
		b"ptr null, i32 %raw, i16 %", b'%"&typed(~unknown)" = call i32 @dispatch(',
		b"comments keep &typed(~unknown) verbatim.",
	):
		# Preserve explicit attributes, defaults, quoted names and comments.
		if fragment not in ir:
			sys.exit(f"native_materialized_operands: missing {fragment!r}")
	output = build / "materialized-operands.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# The indirect call checks pointer identity and the final side-effect count.
		sys.exit("native_materialized_operands: incorrect result")

	source = build / "materialized-operand-cases.xlls"
	header = """&generic T
define void @probe(&ref T ~item, ptr %fn, i32 %n) {
 %raw = add i32 1, 2
"""
	for statement, code, site in (
		("@g = global &typed(42)", "invalid_typed_placement", "&typed"),
		("declare &typed(42) @bad()", "invalid_typed_placement", "&typed"),
		("&typed(42)", "invalid_typed_placement", "&typed"),
		("%v = &typed(42)", "invalid_typed_placement", "&typed"),
		("%v = alloca &type(ptr(&typed(42)))", "invalid_typed_placement", "&typed"),
		("call void %fn(&typed(~item))", "erased_value", "~item"),
		("call void %fn(&typed(i32 %raw), &typed(%raw))", "missing_typed_operand_type", "%raw"),
		("call void %fn(&typed(null))", "missing_typed_operand_type", "null"),
		("call void %fn(&typed(undef))", "missing_typed_operand_type", "undef"),
		("call void %fn(&typed(&(add i32 1, 2)))", "missing_typed_operand_type", "&(add i32 1, 2)"),
		("call void %fn(&typed(ptr addrspace(1)))", "invalid_operand_type", "ptr addrspace(1)"),
		("call void %fn(&typed(ptr addrspace(1) ptr addrspace(2) null))", "duplicate_operand_type", "ptr"),
		("call void %fn(&typed(ptr addrspace(1) %Box(i32) %n))", "duplicate_operand_type", "%Box"),
		("call void %fn(&typed(i16 %n))", "storage_type_mismatch", "%n"),
		("call void %fn(&typed())", "invalid_typed_operand", "&typed()"),
		("call void %fn(&typed(1, 2))", "invalid_typed_operand", "&typed(1, 2)"),
		("call void %fn(&typed)", "invalid_typed_operand", "&typed"),
		("%v = phi i32 [ &typed(1), %pred ]", "direct_operand_required", "&typed"),
		("call void %fn(ptr align &typed(1) %fn)", "constant_operand_required", "&typed"),
		("call void %fn(metadata &typed(%n))", "constant_operand_required", "&typed"),
		("call void %fn(ptr inttoptr (&typed(1) to ptr))", "constant_operand_required", "&typed"),
		("switch i32 %n, label %out [ &typed(1), label %out ]", "constant_operand_required", "&typed"),
		("invoke void %fn(&typed(1)) to label %ok unwind label %bad", "constant_operand_required", "&typed"),
		("%v = musttail call i32 %fn()\nret &typed(i32 %v)", "musttail_adjacency", "ret &typed(i32 %v)"),
	):
		# Exercise module and body diagnostics before any LLVM verification.
		module = statement.startswith(("@", "declare"))
		source.write_text(statement + "\n" if module else header + statement + "\nret void\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# The correction must identify the original marker or operand.
			sys.exit(f"native_materialized_operands: {statement}: {error}")
		if code == "erased_value" and "&typed(&addr(~item))" not in error["help"]:
			# Address extraction is the direct alternative for an erased value.
			sys.exit(f"native_materialized_operands: missing address correction: {error}")


def check_pointer_operands(driver):
	"""Use the same SSA snapshot from native and managed consumers."""
	path = Path("tests/native/pointer_operands.xlls")
	output = build / "pointer-operands.bc"
	for ir in (subprocess.check_output([driver, "expand", path], timeout=15), runpy.run_path(bootstrap)["expand"](path.read_bytes())):
		if ir.count(b"load ptr,") != 1 or ir.count(b"load i32,") != 1 or b"getelementptr i8, ptr %bytes, i64 1" not in ir:
			# Only the slot and the final word need reads. The byte base stays unchanged.
			sys.exit(f"pointer operand changed storage or stride: {ir!r}")
		subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
		if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
			# A snapshot must retain the exact incoming address.
			sys.exit("incorrect pointer snapshot")

	source = build / "pointer-operand-cases.xlls"
	header = """&generic T
%Box = &type { p: ptr(T) }
&generic T
declare void @fill(ptr(T), i64, T)
&generic T
define void @probe(ptr(i8) %bytes, ptr(&const i8) %ro, ptr(ptr(&const i8)) %nested,
	ptr(%Box(i32)) %box, ptr addrspace(1) %remote, T ~x,
	ptr(ptr addrspace(1)) %slot, ptr([2 x %Box(i32)]) %array, ptr({ i32, %Box(i32) }) %record) {
"""
	source.write_text(header + """ %other = ptr addrspace(1) %remote
 %a = ptr(ptr addrspace(1)) %slot
 %b = ptr([2 x %Box(i32)]) %array
 %c = ptr({ i32, %Box(i32) }) %record
 ~copy: T = T ~x
 @fill(ptr(i32) %bytes, 64, 42)
 &ret
}
""")
	ir = subprocess.check_output([driver, "expand", source], timeout=15)
	if b"call void @llvm.memmove" not in ir or b"store i32 42," not in ir:
		# The erased source keeps its address and the pointer settles the literal width.
		sys.exit(f"lost typed storage or evidence: {ir!r}")
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
	for statement, code in (
		("%p: ptr(i32) = %bytes", "storage_type_mismatch"),
		("%p = ptr(i32) %ro", "storage_type_mismatch"),
		("%p = ptr(ptr(i8)) %nested", "storage_type_mismatch"),
		("%p = ptr(%Box(i8)) %box", "storage_type_mismatch"),
		("%p = ptr(i32) %remote", "storage_type_mismatch"),
		("%p = ptr addrspace(2) %remote", "storage_type_mismatch"),
		("%p = ptr(ptr addrspace(2)) %slot", "storage_type_mismatch"),
		("%p = ptr(ptr) %slot", "storage_type_mismatch"),
		("%p = ptr([2 x %Box(i8)]) %array", "storage_type_mismatch"),
		("%p = ptr({ i32, %Box(i8) }) %record", "storage_type_mismatch"),
		("@fill(ptr(i32) %bytes, 64, i64 42)", "conflicting_type_arguments"),
		("@fill<i32>(%bytes, 64, 42)", "argument_type_mismatch"),
	):
		# Reject a known conflict before asking LLVM to assemble anything.
		source.write_text(header + statement + "\n &ret\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code:
			# A parser error would hide a missing compatibility check.
			sys.exit(f"{statement}: {error}")


def native_typed_operands():
	"""Check provisional literal layouts, single-use assertions and untouched native operands."""
	driver = build / "xllc"
	check_pointer_operands(driver)
	path = Path("tests/native/typed_operands.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	for fragment in (
		b"%opaque = call i32 @raw(\n\t\ti32 41)", b"%sum = add i32 %n, 1",
		b"%copy = load i32,", b"store i64 -42,", b"store i8 42,", b"store i64 42,", b"store i1 true,",
		b"store double 1.5,", b"store double 1.0e+2,", b"store float 1.5,",
		b"store i32 65,", b"store i32 -1,", b"store i128 18446744073709551616,",
		b"store { ptr, i64 } { ptr @", b"store %Bytes { ptr @", b"store %Bytes zeroinitializer,", b"store %Native { ptr @",
	):
		# Inspect the actual snapshot type before the shared ABI erases it.
		if fragment not in ir:
			# Identify the lost category or rewritten native token sequence.
			sys.exit(f"native_typed_operands: missing {fragment!r}")
	if ir.count(b"%result = call %Bytes @empty()") != 2:
		# Both the named and aliased prefix must produce ordinary typed LLVM calls.
		sys.exit("native_typed_operands: named result assertion bypassed lowering")
	if ir.count(b"store i32 42,") != 2 or ir.count(b"add i64 40, 2") != 1:
		# The later i32 settles both defaults without executing a wrapped instruction twice.
		sys.exit("native_typed_operands: wrong contextual width or repeated instruction")
	output = build / "typed-operands.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# Runtime checks exercise both direct values and generic snapshot layouts.
		sys.exit("native_typed_operands: wrong result")

	source = build / "typed-operand-cases.xlls"
	(build / "typed-asset.bin").write_bytes(b"abc")
	for terminator in ("ret void", "&ret"):
		# A native terminator must give the same result as a managed one.
		source.write_text(f"define void @alias(i32 %n) {{\n %r = i32 %n\n {terminator}\n}}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != "invalid_ssa_operand" or selected(source.read_bytes(), error["location"]) != "%n":
			# The assertion cannot invent an instruction to define the destination.
			sys.exit(f"native_typed_operands: unchecked assertion with {terminator}: {error}")
	header = """
%Bad = &type { data: ptr, len: i32 }
%Other = &alias %Bad
&const Byte = '*'
&const Huge = 256
&generic T
declare i64 @width(T)
&generic T
declare i64 @pair(T, T)

; The raw instruction has no registered source type.
define i32 @probe(i16 %fixed) {
 %raw = add i32 1, 2
"""
	for statement, code, site in (
		("@width(null)", "missing_type_arguments", "@width"),
		("@width(zeroinitializer)", "missing_type_arguments", "@width"),
		("@width(undef)", "missing_type_arguments", "@width"),
		("@width(poison)", "missing_type_arguments", "@width"),
		("@width({ i32 1 })", "missing_type_arguments", "@width"),
		("@width(&(add i32 1, 2))", "missing_type_arguments", "@width"),
		("@width(i32 %raw)\n@width(%raw)", "missing_type_arguments", "@width"),
		("@width(i32 %fixed)", "storage_type_mismatch", "%fixed"),
		("@width(i32 null)", "storage_type_mismatch", "null"),
		("~a: %Bad = %Bad %Bad zeroinitializer", "duplicate_operand_type", "%Bad"),
		("~a: %Bad = %Bad %Other zeroinitializer", "duplicate_operand_type", "%Other"),
		("@pair(&Byte, 42)", "conflicting_type_arguments", "42"),
		("~a: i32 = i64 42", "storage_type_mismatch", "i64 42"),
		("~a: i32 = i32 add i32 1, 2", "typed_instruction", "add i32 1, 2"),
		("~a: i32 = true", "storage_type_mismatch", "true"),
		("~a: i32 = 1.0", "storage_type_mismatch", "1.0"),
		("~a: double = 5", "storage_type_mismatch", "5"),
		('~a: ptr(i32) = &z"x"', "storage_type_mismatch", '&z"x"'),
		('~a: %Bad = &s"x"', "storage_type_mismatch", '&s"x"'),
		('~a: i32 = &embed "typed-asset.bin"', "storage_type_mismatch", '&embed "typed-asset.bin"'),
		('~a: %Bad = &embed z"typed-asset.bin"', "storage_type_mismatch", '&embed z"typed-asset.bin"'),
		("~a: i8 = &Huge", "integer_literal_overflow", "&Huge"),
		("~a: i8 = -129", "integer_literal_overflow", "-129"),
		("@width(18446744073709551616)", "integer_literal_overflow", "18446744073709551616"),
	):
		# The second call must remain unresolved after an assertion on the first use.
		source.write_text(header + statement + "\n&ret 0\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		location = error["location"]
		if code == "conflicting_type_arguments" and "i8 and i64" not in error["message"]:
			# The original literals remain selectable while the message explains their defaults.
			sys.exit(f"native_typed_operands: missing provisional types: {error}")
		if error["code"] != code or selected(source.read_bytes(), location) != site or not error.get("help"):
			# Require a correction and the original source operand before LLVM assembly.
			sys.exit(f"native_typed_operands: {statement}: {error}")
		if location["line"] != header.count("\n") + statement.count("\n") + 1:
			# Repeated names must point at the failing use.
			sys.exit(f"native_typed_operands: wrong occurrence for {statement}")


def native_contexts():
	"""Verify nested capture lifetimes and an independently linked provider."""
	driver = build / "xllc"
	root = Path("tests/native/contexts")
	link = shlex.split(os.environ.get("CLANG") or str(llvm / "clang")) + shlex.split(os.environ.get("LDFLAGS", ""))
	with tempfile.TemporaryDirectory(dir=build, prefix="trait contexts ") as folder:
		work = Path(folder).resolve()

		def assemble(name):
			"""Compile one side without giving it the other side's definitions."""
			ir = subprocess.check_output([driver, "expand", root / (name + ".xlls")], timeout=15)
			subprocess.run([llvm / "llvm-as", "-o", work / (name + ".bc")], input=ir, check=True, timeout=15)
			return ir

		# A layout-only registration preserves direct calls and shares constants across functions.
		layout = assemble("layout")
		# Both callers must refer to a single immutable capture.
		if layout.count(b"internal constant { ptr, i64, i64 }") != 1 or layout.count(b"call void @release(") != 2:
			sys.exit(f"native_contexts: unexpected layout-only adapter {layout!r}")
		subprocess.run([llvm / "lli", work / "layout.bc"], check=True, timeout=15)
		# Two method slots consume reordered and subset bounds across two binders.
		assemble("ordered")
		subprocess.run([llvm / "lli", work / "ordered.bc"], check=True, timeout=15)
		client = assemble("client")
		provider = assemble("provider")
		record = b"{ ptr, i64, i64, ptr }"
		# Two traits on two nested levels require four records per lifetime and two shared generic wrappers.
		if (client.count(b"internal constant " + record) != 4 or client.count(b"alloca " + record) != 4
				or client.count(b"call void @drop_box(") != 1 or client.count(b"call i1 @read_box(") != 1
				or client.count(b"store ptr %xllc.impl.0,") != 1 or client.count(b"store ptr %xllc.impl.1,") != 1):
			sys.exit(f"native_contexts: unexpected capture layout {client!r}")
		dynamic = client.split(b"@dynamic(", 1)[1].split(b"\n}", 1)[0]
		# Repeated branches must share all entry allocations and initializers.
		if (dynamic.count(b"call i1 @provider(") != 2 or dynamic.split(b"br i1", 1)[0].count(b"alloca " + record) != 4
				or b"store ptr @.xllc.adapter." in dynamic.split(b"br i1", 1)[1]):
			sys.exit(f"native_contexts: repeated setup {dynamic!r}")
		# The provider knows only the shared prefix. It passes the same table as final context.
		if (b"ptr %xllc.impl.1)" not in provider or b"getelementptr ptr, ptr %xllc.impl.1" not in provider
				or b"@.xllc.adapter." in provider or record in provider):
			sys.exit(f"native_contexts: provider depends on private payload {provider!r}")
		# Link separate binaries so cross-module inlining cannot conceal ABI mistakes.
		if sys.platform == "darwin":
			library = work / "libcontexts.dylib"
			flags = ["-dynamiclib", "-Wl,-install_name," + str(library)]
		else:
			# The absolute path in the consumer locates this isolated provider.
			library = work / "libcontexts.so"
			flags = ["-shared"]
		subprocess.run([*link, "-fPIC", *flags, work / "provider.bc", "-o", library], check=True, timeout=60)
		app = work / "client"
		subprocess.run([*link, work / "client.bc", library, "-o", app], check=True, timeout=60)
		subprocess.run([app], cwd=work, check=True, timeout=15)

		source = work / "probe.xlls"
		report = work / "report.json"
		base = (root / "contracts.xlls").read_text()
		read = "&generic T: %Read\n&impl %Read for %Box(T)\n"
		target = "&generic U: %Read\ndeclare !i64 @box.read(&const %Box(U), i1)\n"
		use = "&generic T: %Read\ndeclare void @use(&const T)\n"

		def reject(body, code):
			"""Distinguish a missing leaf, missing evidence and a non-progressing obligation."""
			source.write_text(base + body)
			result = subprocess.run([driver, "expand", source, "--report", report], capture_output=True, timeout=15)
			# No malformed table should reach LLVM.
			if result.returncode != 1 or result.stdout:
				sys.exit(f"native_contexts: unexpected result {body} {result}")
			error = json.loads(report.read_bytes(), object_pairs_hook=unique)["diagnostics"][0]
			# Every conflict should identify both the request and its origin.
			if (error["code"] != code or not error.get("help")
					or error["location"]["range"] == error["related"]["location"]["range"]):
				sys.exit(f"native_contexts: expected {code} for {body}, got {error}")

		reject("&generic T: %Read\n&impl %Read for T\n", "implementation_cycle")
		reject("&generic V\n%Identity = &alias V\n&generic T: %Read\n&impl %Read for %Identity(T)\n", "implementation_cycle")
		reject("&generic T, V\n&impl %Read for %Box(T)\n" + target, "uninferred_implementation")
		reject("&generic T\n&impl %Read for %Box(T)\n" + target, "missing_constraint")
		reject(read + target + "&impl %Read for %Box(i32)\n", "duplicate_implementation")
		reject(read + target + use + "define void @test(&const %Box(%Buffer) ~b) {\n @use(&addr(~b))\n &ret\n}\n", "missing_implementation")
		reject(read + target + use + "&generic U\ndefine void @test(&const %Box(U) ~b) {\n @use(&addr(~b))\n &ret\n}\n", "missing_implementation")
		reject("&generic U\n&builtin destroy\ndeclare void @release(&ref %Box(U))\n"
			+ "&generic T\n&impl %Destroy for %Box(T) { destroy = @release }\n", "duplicate_implementation")

		# A bare implementation accepts an ordinary application but cannot erase a protected subtree.
		touch = ("%Touch = &trait { void @touch(&ref Self) }\n&impl %Touch for %Box\n"
			+ "declare void @box.touch(&ref %Box)\n&generic V: %Touch\n"
			+ "; Forward the original writable address.\ndefine void @apply(&ref V ~v) {\n ~v.touch()\n &ret\n}\n")
		destroy = ("&builtin destroy\ndeclare void @release(&ref %Box)\n"
			+ "&generic V: %Destroy\ndeclare void @apply(&ref V)\n")
		nested = (destroy + "&generic W\n%Outer = &type { p: ptr(W) }\n"
			+ "&generic W: %Destroy\n&builtin destroy\ndeclare void @outer.drop(&ref %Outer(W))\n")
		# Resolve explicit, derived and recursively captured implementations through the same access check.
		for declarations, owner in ((touch, "%Box(E)"), (destroy, "%Box(E)"), (nested, "%Outer(%Box(E))")):
			probe = declarations + f"; Request the receiver's implementation.\ndefine void @test(&ref {owner} ~b) {{\n @apply(&addr(~b))\n &ret\n}}\n"
			reject(probe.replace("(E)", "(ptr(&const i8))"), "invalid_reference_argument")
			source.write_text(base + probe.replace("(E)", "(i32)"))
			control = subprocess.check_output([driver, "expand", source], timeout=15)
			subprocess.run([llvm / "llvm-as", "-o", work / "control.bc"], input=control, check=True, timeout=15)
		# Access is checked after selection and never makes overlapping registrations disjoint.
		reject(touch + "&impl %Touch for %Box(ptr(&const i8))\n", "duplicate_implementation")


def native_witness_access():
	"""Check concrete reachability independently of forwarded tables and name visibility."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build) as folder:
		base = Path(folder).resolve()
		root, cell, box, client, warm, other = (base / (name + ".xlls") for name in
			("main", "cell", "box", "client", "warm", "other"))
		(base / "contracts.xlls").write_text("""%Key = &trait { i64 @hash(&const Self) }
%Cell = &type { n: i64 }
%Alias = &alias %Cell
&generic T
%Box = &type { value: ptr(T) }
&generic T: %Key
declare void @use(&const T)
""")
		common = '&include "contracts.xlls"\n'
		cell_import = '&import "cell.xlls" {}\n'
		box_import = '&import "box.xlls" {}\n'
		method = "define private i64 @cell.hash(&const %Cell ~c) { &ret ~c/n }\n"
		registration = "&impl %Key for %Cell"
		cell.write_text(common + method + registration + "\n")
		box.write_text(common + """&generic T: %Key
define private i64 @box.hash(&const %Box(T) ~b) { &ret ~b/value[].hash() }
&generic T: %Key
&impl %Key for %Box(T)
""")

		def caller(name, typ):
			"""Repeat one request in a worker to exercise the local witness cache."""
			return f"define void @{name}(&const {typ} ~b) {{\n @use(&addr(~b))\n @use(&addr(~b))\n &ret\n}}\n"

		def reject(code, requester, provider, spelling, remedy):
			"""Verify the failing request and the provider independently of root order."""
			result = subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True)
			error = report(result, 1)["diagnostics"][0]
			related = error.get("related", {}).get("location", {})
			if (error["code"] != code or error["location"]["path"] != str(requester)
					or selected(requester.read_bytes(), error["location"]) != spelling
					or related.get("path") != str(provider) or remedy not in error["help"]):
				# Both locations must belong to physical source files.
				sys.exit(f"unexpected witness diagnostic: {error}")
			ir = subprocess.run([driver, "expand", root], capture_output=True)
			if ir.returncode != 1 or ir.stdout or code.encode() not in ir.stderr:
				# A cached association cannot grant access during ordinary emission.
				sys.exit(f"unexpected witness expansion: {ir}")

		root.write_text('&include "warm.xlls"\n&include "client.xlls"\n')
		for typ, available, missing in (("%Cell", "", cell), ("%Box(%Cell)", cell_import, box),
				("%Box(%Cell)", box_import, cell)):
			# Populate the module-wide table before the sibling makes an identical request.
			warm.write_text(common + cell_import + box_import + caller("warm", typ))
			client.write_text(common + available + caller("client", typ))
			reject("unreachable_implementation", client, missing, "&addr(~b)", "&import")
			client.write_text(client.read_text() + f'&import "{missing.name}" {{}}\n')
			subprocess.run([driver, "check", root], check=True)
			doc = json.loads(subprocess.check_output([driver, "inspect", root, "--usage", "--json"]))
			files = list(map(Path, doc["sources"]))
			expected = {cell, box} if typ.startswith("%Box") else {cell}
			# A warmed cache cannot erase a second requester's empty-import dependency.
			for requester in (warm, client):
				rows = [row for row in doc["behavior"] if files[row["source"]] == requester]
				if (len(rows) != len(expected) or {files[row["provider_source"]] for row in rows} != expected or
						any(row["kind"] != "implementation" or row["name"] != "%Key" for row in rows) or
						any(files[g["source"]] == requester and files[g["provider_source"]] in expected for g in doc["suggestions"])):
					# Neither private hash operation is an explicit selection.
					sys.exit(f"lost implicit witness dependency for {requester}: {rows}")
			ir = subprocess.check_output([driver, "expand", root])
			if (ir.count(b"call void @use(") != 4 or ir.count(b"call i64 @cell.hash(") != 1
					or ir.count(b"internal constant { ptr, i64, i64, ptr }") != int(typ.startswith("%Box"))):
				# The two legal requesters still share one concrete adapter and capture.
				sys.exit(f"witness reuse changed: {ir}")
		client.write_text(common + cell_import + "define i64 @bad(&const %Cell ~v) { &ret @cell.hash(&addr(~v)) }\n")
		reject("private_access", client, cell, "@cell.hash", "public operation")

		# A generic forwarding body cannot see any provider. Its caller supplies the table.
		client.write_text(common + "&generic U: %Key\n" + caller("pass", "U"))
		ir = subprocess.check_output([driver, "expand", root])
		if ir.count(b"call void @use(ptr %xllc.arg.0, i64 %xllc.size.0, i64 %xllc.align.0, ptr %xllc.impl.0)") != 2:
			# Preserve layout order and the actual incoming context pointer.
			sys.exit(f"bound forwarding changed: {ir}")

		# A private method in another source is unavailable even to an unused implementation.
		root.write_text('&include "other.xlls"\n')
		cell.write_text(common + method)
		other.write_text('&include "cell.xlls"\n' + registration + "\n")
		reject("private_access", other, cell, registration, "public operation")
		other.write_text('&include "cell.xlls"\n' + registration + " { hash = @cell.hash }\n")
		reject("private_access", other, cell, "@cell.hash", "public operation")

		# Bind a selected override to its physical symbol even with a forward import.
		cell.write_text(common + 'declare i64 @hash_cell(&const %Cell)\n&export @hash_cell as @hash\n')
		other.write_text(common + registration + ' { hash = @hash }\n&import "cell.xlls" { @hash }\n' + caller("mapped", "%Cell"))
		ir = subprocess.check_output([driver, "expand", root])
		if b"call i64 @hash_cell(ptr %arg0)" not in ir:
			# The public spelling is absent from the adapter ABI.
			sys.exit(f"wrong physical method target: {ir}")

		# Canonical duplicates and overlapping applications conflict across separate providers.
		cell.write_text(common + method + registration + "\n")
		for first, owner in (("cell", "%Alias"), ("box", "%Box(%Cell)")):
			# Neither sibling needs to import the other to participate in coherence.
			root.write_text(f'&import "{first}.xlls" {{}}\n&import "other.xlls" {{}}\n')
			duplicate = "&impl %Key for " + owner
			other.write_text(common + duplicate + "\n")
			reject("duplicate_implementation", other, base / (first + ".xlls"), duplicate, "one implementation")


def native_traits():
	"""Check ordered context arguments, adaptation, failures and explicit membership."""
	driver = build / "xllc"
	path = Path("tests/native/traits.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	inventory = subprocess.check_output([driver, "inspect", path, "--json"], timeout=15)
	rows = {row["name"]: row for row in json.loads(inventory, object_pairs_hook=unique)["declarations"]}
	# Expose the authored slot order, role and bounds without generated operands.
	if ([slot["name"] for slot in rows["%Key"]["methods"]] != ["@hash", "@equal", "@read"]
			or rows["%Destroy"]["methods"][0]["builtin"] != "destroy"
			or [bound["name"] for bound in rows["@probe"]["generics"][0]["constraints"]] != ["%Destroy", "%Key"]):
		sys.exit(f"native_traits: unexpected inspection {rows}")
	# Two layouts precede both tables. Each method receives its own table again as context.
	if (b"i64 %xllc.align.1, ptr %xllc.impl.0, ptr %xllc.impl.1)" not in ir
			or b"getelementptr ptr, ptr %xllc.impl.1, i64 2" not in ir
			or b"i1 %ready, ptr %xllc.impl.1)" not in ir or b"ptr %arg0, %Box %value1" not in ir
			or ir.count(b"internal constant [") != 2 or ir.count(b"ptr %context) {") != 4
			or b"call i64 @box.hash(ptr " not in ir or b"&trait" in ir or b"&impl" in ir):
		sys.exit(f"native_traits: unexpected table ABI {ir!r}")
	with tempfile.TemporaryDirectory(dir=build, prefix="traits ") as folder:
		work = Path(folder).resolve()
		output = work / "app.bc"
		subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
		subprocess.run([llvm / "lli", output], check=True, timeout=15)
		source = work / "probe.xlls"
		report = work / "report.json"
		key = "%Key = &trait { i64 @hash(&const Self) }\n"
		role = "%Destroy = &trait { &builtin destroy\n void @destroy(&ref Self) }\n"
		head = "%Box = &type { n: i64 }\n%Alias = &alias %Box\n"
		method = "declare i64 @box.hash(&const %Box)\n"
		impl = "&impl %Key for %Box\n"
		use = "&generic T: %Key\ndeclare void @use(&const T)\n"
		call = "define void @caller(&const %Box ~b) {\n @use(&addr(~b))\n &ret\n}\n"

		def reject(body, code, related=False):
			"""Require an actionable diagnostic without partial LLVM output."""
			source.write_text(head + body)
			result = subprocess.run([driver, "expand", source, "--report", report], capture_output=True, timeout=15)
			# Distinguish normal rejection from silent acceptance or a crash.
			if result.returncode != 1 or result.stdout:
				sys.exit(f"native_traits: unexpected result {body} {result}")
			error = json.loads(report.read_bytes(), object_pairs_hook=unique)["diagnostics"][0]
			# Conflicts identify the other declaration as well as the current site.
			if (error["code"] != code or error["location"]["path"] != str(source) or not error.get("help")
					or related and error["related"]["location"]["range"] == error["location"]["range"]):
				sys.exit(f"native_traits: expected {code} for {body}, got {error}")

		reject(key + impl, "missing_trait_method", True)
		reject(key + method + impl + "&impl %Key for %Alias\n", "duplicate_implementation", True)
		reject(key + method + "&impl %Key for %Box { hash = @absent }\n", "invalid_override")
		reject(key + method + "&impl %Key for %Box { hash = @box.hash, hash = @box.hash }\n", "duplicate_override", True)
		reject(role + "&builtin destroy\ndeclare void @box.destroy(&ref %Box)\n&impl %Destroy for %Box\n", "duplicate_implementation", True)
		reject(key + method + use + call, "missing_implementation", True)
		reject(key + key.replace("%Key", "%Other") + "&generic T: %Key + %Other\ndefine i64 @f(&const T ~t) {\n &ret ~t.hash()\n}\n", "ambiguous_trait_method", True)
		reject(key + "&generic T: %Key + %Key\ndeclare void @f(&const T)\n", "duplicate_constraint", True)
		reject(use, "unknown_trait")
		reject(key + "&generic T: %Key\n%Holder = &type { value: ptr(T) }\n", "invalid_constraint")
		reject(key + "&impl %Key for void\n", "invalid_implementation")
		reject(key + "&impl %Key for %Box {} extra\n", "invalid_implementation")
		reject(key + use + "&generic U\ndefine void @f(&const U ~v) {\n @use(&addr(~v))\n &ret\n}\n", "missing_implementation", True)
		reject(role + "&generic T: %Destroy\ndefine void @f(&const T ~t) {\n ~t.destroy()\n &ret\n}\n", "invalid_reference_argument")
		reject(key + use + "&generic T\ndeclare void @use(&const T)\n", "conflicting_function_signatures", True)
		reject("%Bad = &trait { i64 @hash(Self) }\n", "invalid_trait_method")
		reject("%Bad = &trait { void @a(&ref Self), i1 @a(&const Self) }\n", "duplicate_trait_method", True)
		reject(role + "&impl %Destroy for %Box\ndeclare void @box.destroy(%Box)\n", "incompatible_trait_method", True)
		reject("&generic T\ndefine void @f(&ref T ~t) {\n ~t.destroy()\n &ret\n}\n", "missing_constraint")
		# Access, result, arity, owner and status remain independent contract checks.
		for signature in ("i64 @box.hash(&ref %Box)", "i32 @box.hash(&const %Box)", "i64 @box.hash(&const %Box, i32)",
				"i64 @box.hash(i64)", "!i64 @box.hash(&const %Box)", "i64 @box.hash(&const %Box, ...)"):
			reject(key + impl + "declare " + signature + "\n", "incompatible_trait_method", True)
		# Native scalar owners keep their full conventional prefix and share a single table.
		source.write_text(key + "&impl %Key for i64\n"
			+ "define i64 @i64.hash(i64 %n) {\n ret i64 %n\n}\n"
			+ "&generic T: %Key\ndefine i64 @hash(&const T ~t) {\n &ret ~t.hash()\n}\n"
			+ "define i32 @main() {\n ~n: i64 = 7\n %a = @hash(&addr(~n))\n %b = @hash(&addr(~n))\n"
			+ " %sum = add i64 %a, %b\n ; Both calls must use the scalar adapter.\n &if icmp ne i64 %sum, 14 { &ret 1 }\n &ret 0\n}\n")
		scalar = subprocess.check_output([driver, "expand", source], timeout=15)
		# Demand-driven emission should generate a single definition for both calls.
		if scalar.count(b"ptr %context) {") != 1 or scalar.count(b"internal constant [") != 1:
			sys.exit(f"native_traits: duplicated scalar table {scalar!r}")
		subprocess.run([llvm / "llvm-as", "-o", output], input=scalar, check=True, timeout=15)
		subprocess.run([llvm / "lli", output], check=True, timeout=15)

		# A forward association alone must not emit references to unused library symbols.
		source.write_text(head + impl + key + method)
		unused = subprocess.check_output([driver, "expand", source], timeout=15)
		# Only a constrained call requires an actual table.
		if b".table." in unused or b".adapter." in unused:
			sys.exit(f"native_traits: unused table {unused!r}")


def native_builtin_destroy():
	"""Verify explicit role selection, generic evidence and diagnostics without a prelude."""
	driver = build / "xllc"
	path = Path("tests/native/builtin_destroy.xlls")
	lib = path.with_name("destroy_library.xlls").read_bytes()
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	# Prefix erasure must leave intervening comments and the physical call ABI.
	if b"&builtin" in ir or b"Preserve comments" not in ir or b"call void @release(ptr " not in ir:
		sys.exit(f"native_builtin_destroy: unexpected expansion {ir!r}")
	raw = subprocess.check_output([driver, "inspect", path, "--json"], timeout=15)
	rows = {row["name"]: row for row in json.loads(raw, object_pairs_hook=unique)["declarations"]}
	# Convention alone cannot grant membership.
	if "builtin" in rows["@box.destroy"] or rows["@release"]["builtin"] != "destroy" or selected(lib, rows["@release"], "builtin_range") != "&builtin destroy":
		sys.exit(f"native_builtin_destroy: incorrect role metadata {rows}")
	with tempfile.TemporaryDirectory(dir=build, prefix="builtin ") as folder:
		work = Path(folder).resolve()
		output = work / "app.bc"
		subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
		subprocess.run([llvm / "lli", output], check=True, timeout=15)
		source = work / "probe.xlls"
		report = work / "report.json"
		head = "%Box = &type { n: i32 }\n%Alias = &alias %Box\n"
		role = "&builtin destroy\n"
		drop = "declare void @drop(&ref %Box)\n"
		pair = "&generic A, B\n%Pair = &type { a: ptr(A), b: ptr(B) }\n"

		def reject(body, code="invalid_destroy_signature"):
			"""Require a located rejection before any partial output escapes."""
			source.write_text(head + body)
			result = subprocess.run([driver, "expand", source, "--report", report], capture_output=True, timeout=15)
			# Distinguish ordinary errors from crashes and silent acceptance.
			if result.returncode != 1 or result.stdout:
				sys.exit(f"native_builtin_destroy: unexpected result {body} {result}")
			error = json.loads(report.read_bytes(), object_pairs_hook=unique)["diagnostics"][0]
			# The role or operand must be actionable in its own file.
			if error["code"] != code or error["location"]["path"] != str(source) or not error.get("help"):
				sys.exit(f"native_builtin_destroy: expected {code} for {body}, got {error}")
			# Both registrations must be identifiable even through aliases.
			if code == "duplicate_builtin":
				sites = [error["location"], error["related"]["location"]]
				# Distinguish the primary marker from its earlier counterpart.
				if sites[0]["range"][0] <= sites[1]["range"][0] or any(selected(source.read_bytes(), site) != role.strip() for site in sites):
					sys.exit(f"native_builtin_destroy: incorrect markers {error}")

		# Reject invalid ABI, arity, owner, mode and missing layout evidence even if unused.
		for signature in ("i32 @f(&ref %Box)", "!void @f(&ref %Box)", "void @f()", "void @f(%Box)",
				"void @f(&const %Box)", "void @f(&ref i32)", "void @f(&ref ptr(%Box))",
				"void @f(&ref %Box, i32)", "void @f(&ref %Box, ...)"):
			reject(role + "declare " + signature + "\n")
		reject("&generic T\n" + role + drop)
		reject(role + "&generic T\ndeclare void @drop(&ref T)\n")
		reject("&builtin other\n" + drop, "unknown_builtin")
		reject("&builtin destroy extra\n" + drop, "invalid_builtin")
		reject(role, "misplaced_builtin")
		reject(role + "%Other = &type { n: i32 }\n", "misplaced_builtin")
		reject(role + role + drop, "duplicate_builtin")
		reject(role + drop + role + "declare void @other(&ref %Alias)\n", "duplicate_builtin")
		reject(pair + "&generic T\n" + role + "declare void @first(&ref %Pair(T, i32))\n"
			+ role + "&generic U\ndeclare void @second(&ref %Pair(i64, U))\n", "duplicate_builtin")
		reject(role + drop + "declare void @box.destroy(&const %Box)\n"
			+ "define void @test(&const %Box ~b) {\n ~b.destroy()\n &ret\n}\n", "invalid_reference_argument")

		# Repeated variables constrain siblings. Disjoint applications can still use convention.
		source.write_text(pair + "&generic A\n%Twice = &alias %Pair(A, A)\n"
			+ "&generic T\n" + role + "declare void @same(&ref %Twice(T))\n"
			# Overlap with Twice would require the impossible finite type U = ptr(U).
			+ role + "&generic U\ndeclare void @linked(&ref %Pair(U, ptr(U)))\n"
			+ role + "declare void @mixed(&ref %Pair(i32, i64))\n"
			+ "declare void @pair.destroy(&ref %Pair(i64, i32))\n"
			+ "define void @test(&ref %Pair(i32, i32) ~a, &ref %Pair(i32, i64) ~b, &ref %Pair(i64, i32) ~c, &ref %Pair(i32, ptr(i32)) ~d) {\n"
			+ " ~a.destroy()\n ~b.destroy()\n ~c.destroy()\n ~d.destroy()\n &ret\n}\n")
		ir = subprocess.check_output([driver, "expand", source], timeout=15)
		# Each receiver selects exactly one target.
		if any(ir.count(b"call void @" + name + b"(") != 1 for name in (b"same", b"mixed", b"linked", b"pair.destroy")):
			sys.exit(f"native_builtin_destroy: wrong receiver selection {ir!r}")


def native_input_access():
	"""Check shallow input aliases, exact source permissions and opaque LLVM lowering."""
	driver = build / "xllc"
	path = Path("tests/native/input_access.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	if (b"define internal i32 @both(ptr %p)" not in ir or b"%byte = load i8, ptr %p" not in ir
			or b"&const" in ir or b"readonly" in ir or b"noalias" in ir):
		# Access qualifiers are source checks and cannot promise LLVM aliasing properties.
		sys.exit(f"native_input_access: incorrect lowering {ir!r}")
	text = subprocess.check_output([driver, "inspect", path], timeout=15)
	raw = subprocess.check_output([driver, "inspect", path, "--json"], timeout=15)
	rows = {row["name"]: row for row in json.loads(raw, object_pairs_hook=unique)["declarations"]}
	arg = rows["@get"]["parameters"][0]
	outer = rows["@both"]["parameters"][0]["type"]
	opaque = rows["@first"]["parameters"][0]["type"]
	if (arg["mode"] != "&const" or arg["abi"] != "ptr" or b"param &const [2 x i32] ~a" not in text
			or not outer["readonly"] or not outer["element"]["readonly"] or not opaque["readonly"]
			or "element" in opaque or selected(path.read_bytes(), outer["element"]) != "ptr(&const i32)"):
		# Inspection must retain each qualifier and the original inner type span.
		sys.exit(f"native_input_access: wrong inspection {arg} {outer} {opaque}")
	with tempfile.TemporaryDirectory(dir=build, prefix="input access ") as folder:
		work = Path(folder).resolve()
		output = work / "app.bc"
		subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
		subprocess.run([llvm / "lli", output], check=True, timeout=15)
		bad = work / "bad.xlls"
		report = work / "report.json"
		(work / "data").write_bytes(b"abc")
		head = '''%Box = &type { n: i32, p: ptr(i32), cells: [3 x i32] }
%Wrapper = &type { node: %Node }
%Node = &type { parent: ptr(%Wrapper), texts: [2 x %Alias] }
%Alias = &alias %Text
%Text = &type { data: ptr(&const i8), len: i64 }
%Legacy = &type { data: ptr(i8), len: i64 }
&generic T
%Array = &type { data: ptr(T) }
; Forward the captured subtree through the erased value ABI.
&generic T
define T @identity(T ~value) {
  &ret ~value
}
declare void @legacy(ptr)
declare void @bytes(ptr(i8))
declare void @change(&ref i32)
declare void @byte(&ref i8)
declare void @box.mutate(&ref %Box)
declare void @base(%Array)
declare void @erase(&ref %Array)
declare void @unsafe(ptr(ptr(&const i32)))
declare void @take(%Array(ptr(&const i32)))
; Each failing statement is isolated from other access errors.
define void @test(&const %Box ~b, &const [2 x i32] ~a, ptr(&const i32) %p, ptr(ptr(i32)) %pp, ptr(&const ptr(i32)) %pi, ptr(ptr(&const i32)) %ip, %Array(ptr(&const i32)) ~items, %Array(ptr(i32)) ~plain, ptr(&const) %opaque) {
'''
		def reject(source, code, location=None):
			"""Require a located diagnostic and no partial expansion from a rejected module."""
			bad.write_text(source)
			report.write_bytes(b"")
			result = subprocess.run([driver, "expand", bad, "--report", report], capture_output=True, timeout=15)
			if result.returncode != 1 or result.stdout:
				# A successful lowering or a crash loses the source-level contract.
				sys.exit(f"native_input_access: accepted or crashed on {source} {result}")
			error = json.loads(report.read_bytes(), object_pairs_hook=unique)["diagnostics"][0]
			if (error["code"] != code or error["location"]["path"] != str(bad) or not error.get("help")
					or location and selected(bad.read_bytes(), error["location"]) != location):
				# Check the actual operand or store instead of the enclosing function.
				sys.exit(f"native_input_access: expected {code} at {location} for {source[-100:]} got {error}")
			return error

		for source in ("declare void @f(&in i32)\n", "declare void @f(ptr(&in))\n",
				"declare void @f(ptr(&const ptr(&in i8)))\n",
				"define void @f(ptr(i32) %p) {\n &in ~n = %p\n &ret\n}\n"):
			# The retired marker cannot become an unprotected native type fragment.
			error = reject(source, "removed_input", "&in")
			if "&const" not in error["help"]:
				# Every rejected use should point to the replacement.
				sys.exit(f"native_input_access: missing migration hint {error}")
		reject("define void @f() {\n &const ~n: i32 = 42\n &ret\n}\n", "invalid_reference_address", "42")
		raw = b'; &const ~n = &in\n@text = constant [10 x i8] c"&in &const"\n'
		bad.write_bytes(raw)
		if subprocess.check_output([driver, "expand", bad], timeout=15) != raw:
			# Comments and native strings retain both spellings as data.
			sys.exit("native_input_access: rewrote qualifier lookalikes")
		for statement, code, location in (
				("~b/n = 2", "readonly_store", "~b/n"),
				("&alias %Input = ptr(&const i32)\n  ~alias: %Input = %p\n  ~alias[] = 1", "readonly_store", "~alias[]"),
				("~b/p = null", "readonly_store", "~b/p"),
				("~b/cells[1] = 3", "readonly_store", "~b/cells[1]"),
				("~a[0] = 3", "readonly_store", "~a[0]"),
				("%pi[] = null", "readonly_store", "%pi[]"),
				("%ip[][] = 4", "readonly_store", "%ip[][]"),
				("@change(&addr(~a))", "invalid_reference_argument", "&addr(~a)"),
				("~b.mutate()", "invalid_reference_argument", "~b"),
				("@unsafe(%pp)", "argument_type_mismatch", "%pp"),
				("@take(~plain)", "argument_type_mismatch", "~plain"),
				("@base(~items)", "argument_type_mismatch", "~items"),
				("@erase(&addr(~items))", "invalid_reference_argument", "&addr(~items)"),
				("~items/data[][] = 3", "readonly_store", "~items/data[][]"),
				("@legacy(%ip)", "argument_type_mismatch", "%ip"),
				("@legacy(%p)", "argument_type_mismatch", "%p"),
				("&ref ~alias: ptr = %ip", "storage_type_mismatch", "%ip"),
				("&ref ~alias: i32 = %opaque", "readonly_reference", "%opaque"),
				("&const ~alias = %p\n  ~alias = 2", "readonly_store", "~alias"),
				("%q = &addr(~b/n)\n  @change(%q)", "invalid_reference_argument", "%q"),
				("~q: &typeof(&addr(~b/n)) = %p\n  ~q[] = 1", "readonly_store", "~q[]"),
				("~q = @identity(%p)\n  ~q[] = 1", "readonly_store", "~q[]"),
				('~q = &z"x"\n  ~q[] = 2', "readonly_store", "~q[]"),
				('~q = &embed z"data"\n  @legacy(~q)', "argument_type_mismatch", "~q"),
				('~s: %Text = &s"x"\n  &ref ~t: %Legacy = &addr(~s)\n  ~t/data[] = 1', "storage_type_mismatch", "&addr(~s)"),
				('~s: %Text = &s"x"\n  &const ~t: %Legacy = &addr(~s)\n  ~t/data[] = 1', "storage_type_mismatch", "&addr(~s)"),
				('~s: %Text = &s"x"\n  @legacy(&addr(~s))', "argument_type_mismatch", "&addr(~s)"),
				("~w: %Wrapper\n  @legacy(&addr(~w))", "argument_type_mismatch", "&addr(~w)"),
				("~w: %Wrapper\n  &ref ~t: %Legacy = &addr(~w)", "storage_type_mismatch", "&addr(~w)"),
				("~w: %Wrapper\n  &const ~t: %Legacy = &addr(~w)", "storage_type_mismatch", "&addr(~w)"),
				("~xs: %Array(%Text)\n  @base(~xs)", "argument_type_mismatch", "~xs"),
				('~s: %Text = &s"x"\n  ~s/data[] = 2', "readonly_store", "~s/data[]"),
				('@byte(&z"x")', "invalid_reference_argument", '&z"x"'),
				('&ref ~x: i8 = &z"x"', "readonly_reference", '&z"x"'),
				('@bytes(@identity(&z"x"))', "argument_type_mismatch", '&z"x"')):
			# Check direct and inferred values through both ordinary and erased calls.
			error = reject(head + "  " + statement + "\n  &ret\n}\n", code, location)
			if statement == "@unsafe(%pp)" and "ptr(ptr(&const i32))" not in error["message"]:
				# A mismatch between two opaque LLVM pointers needs the source qualification.
				sys.exit(f"native_input_access: ambiguous error {error}")
		for left, right in (("&const i32", "&ref i32"), ("ptr(&const i32)", "ptr(i32)")):
			# ABI-equivalent declarations cannot disagree about write access.
			reject(f"declare void @f({left})\ndeclare void @f({right})\n", "conflicting_function_signatures")
		reject("declare void @f(ptr(&const &const i32))\n", "invalid_input_type", "&const")
		reject("&generic T\ndefine void @f(&const T ~a, &const T ~b) {\n  ~a = ~b\n  &ret\n}\n", "readonly_store", "~a")


def native_receivers():
	"""Compare direct and borrowed collection calls and locate rejected receivers."""
	driver = build / "xllc"
	pilot = Path("tests/fixtures/pilot")
	ir = subprocess.check_output([driver, "expand", pilot / "receiver.xlls"], timeout=15)
	if ir != subprocess.check_output([driver, "expand", pilot / "append.xlls"], timeout=15):
		# Receiver selection must preserve hidden layout operands and reference identity.
		sys.exit("native_receivers: receiver and direct append IR differ")
	check_append(ir)
	run_example("receiver", 0, pilot)
	path = Path("tests/native/receiver_results.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	if ir.count(b"call i32 @cell.read(%Cell %v)") != 3:
		# Both suffix spellings and the discarded result must survive body discovery.
		sys.exit("native_receivers: missing SSA receiver call")
	if b"%result.dot = call i32 %fn.dot(i32 %v.dot)" not in ir:
		# An indirect native call is never a receiver operation.
		sys.exit("native_receivers: changed native indirect call")
	output = build / "receiver-results.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# Both nested inference and erased forwarding must preserve the pointee.
		sys.exit("native_receivers: wrong nested result")

	source = build / "receiver-cases.xlls"
	header = """
%Cell = &type { value: i32 }
%Other = &type { value: i32 }
declare void @cell.write(&ref %Cell)
declare void @cell.consume(%Cell)
declare void @cell.pointer(ptr(%Cell))
declare void @cell.empty()
declare void @cell.wrong(&ref %Other)

; Exercise each first-parameter mode against the same receiver types.
define void @probe(%Cell %value, ptr(%Cell) %p, ptr %opaque, ptr(ptr(%Cell)) %pp, &ref %Cell ~slot) {
"""
	for statement, code, site in (
		("%value.write()", "receiver_requires_storage", "%value"),
		("%p.consume()", "incompatible_receiver", "%p"),
		("~slot.pointer()", "incompatible_receiver", "~slot"),
		("~slot.wrong()", "incompatible_receiver", "~slot"),
		("%opaque.write()", "unknown_receiver_owner", "%opaque"),
		("%pp.write()", "unknown_receiver_owner", "%pp"),
		("~slot.empty()", "missing_receiver_parameter", "empty"),
		("~slot.other()", "unknown_receiver_operation", "other"),
		("~slot.write().other()", "chained_receiver", "other"),
	):
		# Diagnose the original spelling even when the conventional name is synthesized.
		source.write_text(header + statement + "\nret void\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Each failure must identify the offending receiver or operation and a correction.
			sys.exit(f"native_receivers: {statement}: {error}")


def native_result_producers():
	"""Verify the physical result ABI with an independent raw LLVM caller."""
	driver = build / "xllc"
	path = Path("tests/native/result_producers.xlls")
	data = path.read_bytes()
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	for fragment in (
		b"define internal i1 @check(i1 %ok)",
		b"define internal i1 @flag(ptr %xllc_.out.0, i1 %xllc.out.0)",
		b"store i1 false, ptr %xllc_.out.0\n\tret i1 true",
		b"@llvm.memmove.p0.p0.i64(ptr %xllc.out.0, ptr %xllc.arg.0, i64 %xllc.size.1, i1 false)",
		b"declare i1 @external(ptr %xllc.out.0, ...)",
		data[data.index(b"define i32 @main"):],
	):
		# Keep the raw caller verbatim and use the exact source layout for the copy.
		if fragment not in ir:
			# Surface the first ABI change before executing the fixture.
			sys.exit(f"native_result_producers: missing {fragment!r}")
	output = build / "result-producers.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# The caller checks status independently of sentinels and successful payloads.
		sys.exit("native_result_producers: wrong status or publication")

	inspection = subprocess.check_output([driver, "inspect", path], text=True, timeout=15)
	index = json.loads(subprocess.check_output([driver, "inspect", path, "--json"], timeout=15))
	decls = {item["name"]: item for item in index["declarations"]}
	for name, spelling, count in (("@check", "!void", 1), ("@flag", "!i1", 1), ("@copy", "?T", 2), ("@external", "?ptr(i8)", 0)):
		# Inspection exposes the source payload separately from its status marker.
		fn = decls[name]
		expected = "fallible" if spelling.startswith("!") else "optional"
		if (f"{name} -> {spelling}" not in inspection or fn["outcome"] != expected or
				selected(data, fn, "return_range") != spelling or selected(data, fn["return"]) != spelling[1:] or
				len(fn["parameters"]) != count):
			# Hidden outputs and layout pairs must never enter source parameter lists.
			sys.exit(f"native_result_producers: wrong source signature: {fn}")

	source = build / "result-producer-cases.xlls"
	for body, code, site in (
		("define i1 @f() { &fail }", "invalid_result_exit", "&fail"),
		("define ?i1 @f() { &fail }", "invalid_result_exit", "&fail"),
		("define !i1 @f() { &none }", "invalid_result_exit", "&none"),
		("define ?i32 @f() { &none 1 }", "unexpected_return_value", "1"),
		("define !void @f() { &ret false }", "unexpected_return_value", "&ret false"),
		("define ?void @f() { &none }", "invalid_optional_void", "?void"),
		("define !i32 @f() { &ret }", "missing_return_value", "&ret"),
		("define !i32 @f() { &ret true }", "return_type_mismatch", "true"),
		("define !i32 @f() { ret i1 true }", "raw_status_return", "ret"),
		("define ?i1 @f() { &try true\n&ret false }", "invalid_try_result", "&try"),
		("define !?i1 @f() { &fail }", "combined_outcome", "?"),
		("define ! @f() { &fail }", "missing_return_type", "!"),
		("declare ?i32 @f()\ndeclare !i32 @f()", "conflicting_function_signatures", "@f"),
		("declare !void @g()\ndefine void @f() { @g()\n&ret }", "unchecked_result", "@g"),
		("declare ?i1 @g()\ndefine i1 @f() { &ret @g() }", "unchecked_result", "@g"),
		("declare void @f(!i32)", "invalid_result_marker", "!"),
		("declare !ptr(?i32) @f()", "invalid_result_marker", "?"),
		("&generic T, U\ndefine !T @f(&ref U ~v) { &ret ~v }", "incompatible_erased_copy", "~v"),
	):
		# Check the original location before any transformed LLVM is assembled.
		source.write_text(body + "\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Each invalid producer or unchecked call needs an actionable correction.
			sys.exit(f"native_result_producers: {body}: {error}")


def native_result_propagation():
	"""Check independent outputs, early exits and single evaluation across whole calls."""
	driver = build / "xllc"
	path = Path("tests/native/result_propagation.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	caller = ir.split(b"define internal i1 @run(", 1)[1].split(b"\n}", 1)[0]
	slots = re.findall(rb"call i1 @produce\(ptr (%[^,]+),", caller)
	if len(set(slots)) != 2 or not all(slot + b" = alloca i32" in caller for slot in slots):
		# Neither the existing field nor the enclosing output is a private call slot.
		sys.exit(f"native_result_propagation: shared output: {slots}")
	if path.read_bytes().split(b"define i32 @main()", 1)[1] not in ir:
		# The native caller is independent of the managed propagation machinery.
		sys.exit("native_result_propagation: changed raw caller")

	partial = ir
	for name in (b"produce", b"copy"):
		# Simulate a foreign callee leaving partial bytes in its hidden result on failure.
		start = partial.index(b"define internal i1 @" + name + b"(")
		stop = partial.index(b"\n}", start)
		failure = partial.index(b"ret i1 false", start, stop)
		partial = partial[:failure] + b"store i8 -1, ptr %xllc.out.0\n\t" + partial[failure:]
	output = build / "result-propagation.bc"
	for program in (ir, partial):
		# The same sentinels must survive either implementation of the physical ABI.
		subprocess.run([llvm / "llvm-as", "-o", output], input=program, check=True, timeout=15)
		if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
			# The fixture also distinguishes successful false, void forwarding and erased copies.
			sys.exit("native_result_propagation: incorrect publication or call count")

	source = build / "result-propagation-cases.xlls"
	header = ("declare !i32 @f()\ndeclare !void @g()\ndeclare ?i32 @opt()\n"
		"declare i32 @regular()\ndeclare !i32 @outer(i32)\ndeclare i1 @cond(i32)\n")
	for result_type, body, code, site in (
		("!i32", "&ret &try @opt()", "try_optional", "@opt"),
		("!void", "&try @opt()\n&ret", "try_optional", "@opt"),
		("!void", "~n = &try @opt()\n&ret", "try_optional", "@opt"),
		("i1", "&try @f()\n&ret true", "invalid_try_result", "@f"),
		("i32", "&ret &try @f()", "invalid_try_result", "@f"),
		("?i32", "&ret &try @f()", "invalid_try_result", "@f"),
		("!void", "&ret &try @f()", "try_payload_mismatch", "@f"),
		("!i32", "&ret &try @g()", "try_payload_mismatch", "@g"),
		("!void", "%n = &try @g()\n&ret", "try_payload_mismatch", "@g"),
		("!i32", "&ret &try @regular()", "invalid_try_operand", "@regular"),
		("!i32", "&ret &try true", "invalid_try_operand", "&try"),
		("!i32", "&ret &try", "invalid_try_operand", "&try"),
		("!i32", "&ret &try @outer(@f())", "unchecked_result", "@f"),
		("!void", "&try @cond(@f())\n&ret", "unchecked_result", "@f"),
		("!void", "&try !@f()\n&ret", "unchecked_result", "@f"),
		("!i64", "&ret &try @f()", "return_type_mismatch", "@f()"),
		("!void", "~n: i64 = &try @f()\n&ret", "storage_type_mismatch", "@f()"),
		("!void", "%n: i64 = &try @f()\n&ret", "storage_type_mismatch", "@f()"),
	):
		# Require a source diagnostic before handing any physical types to LLVM.
		source.write_text(header + "define " + result_type + " @test() {\n" + body + "\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Keep the marker or original call site available for correction.
			sys.exit(f"native_result_propagation: {body}: {error}")


def native_result_bindings():
	"""Verify local outcome control flow, lexical visibility and function-wide SSA identity."""
	driver = build / "xllc"
	path = Path("tests/native/result_bindings.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	for callee, name, typ in ((b"cursor.next", b"value", b"i32"), (b"scan", b"token", b"i8")):
		# The output can only be loaded in the true successor of its own call.
		pattern = (rb"(%\S+) = call i1 @" + re.escape(callee) + rb"\(ptr (%[^,]+),[^\n]*\n\s*"
			rb"br i1 \1, label %([^,]+), label %\S+\n\3:\s*%" + name + rb" = load " + typ + rb", ptr \2\b")
		if not re.search(pattern, ir):
			# Check the actual branch edge and slot independently of runtime values.
			sys.exit(f"native_result_bindings: premature or missing load for {name!r}")
	program = build / "result-bindings.bc"
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True, timeout=15)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# The scanner must recognize EOF and reject malformed input after a good prefix.
		sys.exit("native_result_bindings: wrong iteration, binding or scanner result")

	source = build / "result-binding-cases.xlls"
	header = ("declare ?i32 @opt()\ndeclare !i32 @fall()\ndeclare !void @check()\n"
		"declare i32 @regular()\ndeclare ?i32 @outer(i32)\n")
	for body, code, site in (
		("&if %v = @opt() {} &else { &ret %v }", "condition_scope", "%v"),
		("&if %v = @opt() {}\n&ret %v", "condition_scope", "%v"),
		("&if ~v = @opt() {}\n&ret ~v", "unknown_binding", "~v"),
		("&if ~v = @opt() {} &else { &ret ~v }", "unknown_binding", "~v"),
		("~v = 1\n&if ~v = @opt() {}", "duplicate_binding", "~v"),
		("&if %v = @opt() {} &else { &if %v = @opt() {} }", "duplicate_condition_ssa", "%v"),
		("&if %v = @opt() {}\n&while %v = @opt() { &break }", "duplicate_condition_ssa", "%v"),
		("%v = add i32 1, 2\n&if %v = @opt() {}", "duplicate_condition_ssa", "%v"),
		("&if %v = @opt() {}\n%v = add i32 1, 2", "duplicate_condition_ssa", "%v"),
		("&if %arg = @opt() {}", "duplicate_condition_ssa", "%arg"),
		("&if %v = @fall() {}", "missing_failure_arm", "@fall()"),
		("&if @check() {}", "missing_failure_arm", "@check()"),
		("&if %v = @fall() {} &elif true {} &else {}", "missing_failure_arm", "@fall()"),
		("&while %v = @fall() {}", "fallible_loop", "@fall"),
		("&while @check() {}", "fallible_loop", "@check"),
		("&if %v = @check() {} &else {}", "condition_payload_mismatch", "@check"),
		("&if @fall() {} &else {}", "condition_payload_mismatch", "@fall"),
		("&if %v = @regular() {}", "expected_outcome", "@regular"),
		("&if %v = 4 {}", "expected_condition_call", "4"),
		("&if %v = {}", "missing_condition_call", "="),
		("&if %v = @outer(@opt()) {}", "unchecked_result", "@opt"),
		("&if %v = @outer(%v) {}", "condition_scope", "%v"),
		("&if %v = @opt() { %v = add i32 1,2 }", "duplicate_condition_ssa", "%v"),
		("&if %v = @opt() {}\n&ret %\"v\"", "condition_scope", "%\"v\""),
		("&if %v = @opt() {}\n&if %\"v\" = @opt() {}", "duplicate_condition_ssa", "%\"v\""),
		("&if %v = @opt() {}\n%n = add i32 %v, 1", "condition_scope", "%v"),
		("entry:\n&if %entry = @opt() {}", "duplicate_condition_ssa", "%entry"),
		("&if %v = @get(&addr(~source)) {}", "erased_value", "%v"),
	):
		# Use a genuinely erased caller for the SSA restriction.
		if code == "erased_value":
			# A concrete instantiation could load the result into an SSA register.
			prefix = "&generic T\ndeclare ?T @get(&const T ~source)\n&generic T\ndefine i32 @test(&const T ~source) {\n"
		else:
			# Keep the remaining cases independent of generic evidence.
			prefix = header + "define i32 @test(i32 %arg) {\n"
		source.write_text(prefix + body + "\n&ret 0\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Every rejection should point at the original reference, binding or call.
			sys.exit(f"native_result_bindings: {body}: {error}")

	# Module types and local aliases may share the condition's spelling.
	named = "%v = &type { n: i32 }\ndeclare void @sink(%v)\ndeclare fastcc %v @val()\n"
	for types, body in (
		(named, "&if %v = @opt() {}\n%p = alloca { i32, %v }"),
		(named, "&if %v = @opt() {}\n%p = call fastcc %v @val()"),
		(named, "&if %v = @opt() {}\ncall void @sink(%v\n zeroinitializer)"),
		(named, "&if %v = @opt() {}\n%p = alloca %v\n%x = load %v, ptr %p\ncall void @sink(%v %x)"),
		("", "&alias %v = i32\n&if %v = @opt() {}\n~n: %v = 2"),
		("", "&if %v = @opt() {}\n&alias %v = i32\n%p = alloca &type(%v)"),
	):
		# Type declarations and type operands must not reserve or consume a value.
		source.write_text(types + header + "define i32 @test() {\n" + body + "\n&ret 0\n}\n")
		expanded = subprocess.check_output([driver, "expand", source], timeout=15)
		subprocess.run([llvm / "llvm-as", "-o", program], input=expanded, check=True, timeout=15)
	for types, body in (
		(named, "&if %v = @opt() {}\n%n = add i32 %v, 1"),
		(named, "&if %v = @opt() {}\n%n = add i32 1, %v"),
		(named, "&if %v = @opt() {} &else {\n%n = add i32 1, %v\n&ret 1\n}"),
		("", "&alias %v = i32\n&if %v = @opt() {}\n%n = add i32 %v, 1"),
	):
		# A like-named type never authorizes a raw use outside the success block.
		source.write_text(types + header + "define i32 @test() {\n" + body + "\n&ret 0\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != "condition_scope" or error["location"]["range"][0] != source.read_bytes().rindex(b"%v"):
			# Blame the escaped use, never the alias, module type or binding.
			sys.exit(f"native_result_bindings: wrong namespace: {error}")


def native_nested_propagation():
	"""Check nested call continuations, snapshots and placement restrictions."""
	driver = build / "xllc"
	path = Path("tests/native/nested_propagation.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	if path.read_bytes().split(b"define i32 @main()", 1)[1] not in ir:
		# The raw ABI observer must stay independent of managed argument lowering.
		sys.exit("native_nested_propagation: raw observer changed")
	for name in (b"early", b"change", b"pick"):
		# Each marked producer needs exactly one call followed by its own status test.
		pattern = rb"(%\S+) = call i1 @" + name + rb"\([^\n]*\)\n\s*br i1 \1, label %"
		if len(re.findall(pattern, ir)) != 1:
			# A payload or surrounding condition must never drive this branch.
			sys.exit(f"native_nested_propagation: missing status edge for {name!r}")
	program = build / "nested-propagation.bc"
	optimized = build / "nested-propagation-opt.bc"
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True, timeout=15)
	subprocess.run([llvm / "opt", "-passes=default<O2>", program, "-o", optimized], check=True, timeout=15)
	for binary in (program, optimized):
		# Failure produces trace 12, success produces 1234 and returns the earlier snapshot.
		if subprocess.run([llvm / "lli", binary], timeout=15).returncode != 42:
			# The fixture also tests inference, local handling and staged native operands.
			sys.exit(f"native_nested_propagation: wrong evaluation order or publication in {binary}")

	source = build / "nested-propagation-cases.xlls"
	header = ("declare !i32 @f()\ndeclare !void @g()\ndeclare ?i32 @opt()\ndeclare i32 @regular()\n"
		"declare !i32 @outer(i32)\ndeclare i32 @consume(i32)\ndeclare i1 @cond(i32)\ndeclare void @sink(i32)\n")
	split = "%m = add i32 &(&try @f()), 1\n"
	join = "br label %done\ndone:\n%n = phi i32 [ %m, %entry ]\n&ret %n"
	fixed = "entry:\n" + split + "br label %incoming\nincoming:\n" + join.replace("%entry", "%incoming")
	for body in (fixed, "entry:\n%m = add i32 41, 1\n" + join):
		# An explicit bridge and an unsplit source block both retain their native edges.
		source.write_text(header + "define !i32 @test() {\n" + body + "\n}\n")
		output = subprocess.check_output([driver, "expand", source], timeout=15)
		if body.split("done:\n")[1].split("\n")[0].encode() not in output:
			# No generated continuation may replace the user's incoming label.
			sys.exit("native_nested_propagation: rewrote a native phi")
		subprocess.run([llvm / "llvm-as", "-o", program], input=output, check=True, timeout=15)
	backedge = ("entry:\nbr label %loop\nloop:\n%n = phi i32 [ 0, %entry ], [ %m, %later ]\n"
		"br label %later\nlater:\n" + split + "br label %loop")
	for body, label in (
		("entry:\n" + split + join, "%entry"),
		(split + join.replace("%entry", "%0"), "%0"),
		('"entry":\n' + split + join.replace("i32 [", "i32\n["), "%entry"),
		(backedge, "%later"),
	):
		# The incoming edge can precede its split and use a different label spelling.
		source.write_text(header + "define !i32 @test() {\n" + body + "\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if (error["code"] != "split_phi_predecessor" or selected(source.read_bytes(), error["location"]) != label
			or selected(source.read_bytes(), error["related"]["location"]) != "&(&try @f())" or "fresh explicit label" not in error["help"]):
			# Point to both the stale predecessor and the propagation requiring a bridge.
			sys.exit(f"native_nested_propagation: stale predecessor: {error}")

	for result_type, body, code, site in (
		("!i32", "&ret &try @outer(@f())", "unchecked_result", "@f"),
		("!i32", "&ret &try @outer(&try @opt())", "try_optional", "@opt"),
		("!i32", "&ret @consume(&try @g())", "try_payload_mismatch", "@g"),
		("!i32", "&ret @consume(&try @regular())", "invalid_try_operand", "@regular"),
		("!i32", "&ret @consume(&try true)", "invalid_try_operand", "&try"),
		("!i32", "&ret @consume(&try)", "invalid_try_operand", "&try"),
		("!i32", "&ret &try @outer(&try @outer(@f()))", "unchecked_result", "@f"),
		("!void", "&try @cond(&try @g())\n&ret", "try_payload_mismatch", "@g"),
		("i1", "&try @cond(&try @f())\n&ret true", "invalid_try_result", "@f"),
		("i32", "&ret @consume(&try @f())", "invalid_try_result", "@f"),
		("?i32", "&ret @consume(&try @f())", "invalid_try_result", "@f"),
		("!void", "%n = phi i32 [ &(&try @f()), %start ]\n&ret", "direct_operand_required", "&"),
		("!void", "%n = phi i32 [ &typed(&try @f()), %start ]\n&ret", "direct_operand_required", "&typed"),
		("!void", "call void @sink(metadata &typed(&try @f()))\n&ret", "constant_operand_required", "&typed"),
		("!void", "call void @sink(i32 immarg &(&try @f()))\n&ret", "constant_operand_required", "&"),
		("!void", "call void @sink(i32 add (i32 &(&try @f()), i32 1))\n&ret", "constant_operand_required", "&"),
		("!void", "switch i32 0, label %done [ &typed(&try @f()), label %done ]\ndone:\n&ret", "constant_operand_required", "&typed"),
		("!void", "invoke void @sink(&typed(&try @f())) to label %ok unwind label %bad", "constant_operand_required", "&typed"),
		("!void", "%n = musttail call i32 @regular()\n%v = &try @outer(&try @f())\n&ret", "musttail_adjacency", "%v = &try @outer(&try @f())"),
		("!void", "%n = add i32 &try @f(), 1\n&ret", "unsupported_extension", "&try"),
		("!void", "&if %x = @outer(@f()) {} &else {}\n&ret", "unchecked_result", "@f"),
	):
		# Reject missing handlers and protected placements before LLVM verification.
		source.write_text(header + "define " + result_type + " @test() {\n" + body + "\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Diagnostics identify the original child or the protected operand boundary.
			sys.exit(f"native_nested_propagation: {body}: {error}")


def native_defer():
	"""Check the shared bootstrap fixture and native lexical cleanup on all exits."""
	driver = build / "xllc"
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
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True, timeout=15)
	subprocess.run([llvm / "opt", "-passes=default<O2>", program, "-o", optimized], check=True, timeout=15)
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
	subprocess.run([llvm / "llvm-as", "-o", program], input=native, check=True, timeout=15)
	source.write_text(unwind + " &defer @drop()\n" + resume)
	result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
	error, = report(result, 1)["diagnostics"]
	if (error["code"] != "pending_cleanup" or selected(source.read_bytes(), error["location"]) != "resume"
		or selected(source.read_bytes(), error["related"]["location"]) != "&defer" or not error.get("help")):
		# LLVM accepts the same resume even if the compiler accidentally drops the registration.
		sys.exit(f"native_defer: missing exceptional exit diagnostic: {error}")

	header = ("declare void @drop()\ndeclare void @use(i32)\ndeclare !i32 @f()\n"
		"define void @test(i1 %flag, ptr %p) {\nentry:\n")
	for body, code, site in (
		("&defer", "invalid_defer", "&defer"),
		("&defer { @drop() }", "invalid_defer", "&defer"),
		("&defer &ret", "invalid_defer", "&defer"),
		("&defer @use(&try @f())", "defer_propagation", "&try"),
		("&defer @f()", "unchecked_result", "@f"),
		("&defer @use(~later)\n~later: i32 = 1", "unknown_binding", "~later"),
		("&defer @drop()\nret void", "pending_cleanup", "ret"),
		("&defer @drop()\nbr label %entry", "native_region_mismatch", "%entry"),
		("br i1 %flag, label %init, label %end\ninit:\n&defer @drop()\nbr label %end\nend:", "native_region_mismatch", "%end"),
		("&defer @drop()\nindirectbr ptr %p, [ label %end ]\nend:", "unsupported_native_edge", "indirectbr"),
		("&defer @drop()\ninvoke void @drop() to label %ok unwind label %bad\nok:", "unsupported_native_edge", "invoke"),
	):
		# Inspect collects declarations without evaluating or validating the body.
		source.write_text(header + body + "\n&ret\n}\n")
		subprocess.run([driver, "inspect", source], stdout=subprocess.DEVNULL, check=True, timeout=15)
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Diagnose the actual registration, operand or transfer before LLVM runs.
			sys.exit(f"native_defer: {body}: {error}")


def run_defer_trace(path):
	"""Assemble each cleanup trace and run it before and after optimization."""
	driver = build / "xllc"
	program = build / (path.stem + ".bc")
	optimized = build / (path.stem + "-opt.bc")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True, timeout=15)
	subprocess.run([llvm / "opt", "-passes=default<O2>", program, "-o", optimized], check=True, timeout=15)
	for binary in (program, optimized):
		# Compare the observable argument effects and cleanup order before and after optimization.
		result = subprocess.run([llvm / "lli", binary], timeout=15)
		if result.returncode != 42:
			# The fixture identifies the first incorrect path by its exit code.
			sys.exit(f"native_conditional_defer: {binary} returned {result.returncode}")
	return ir


def check_boolean_defer():
	"""Check the shape of boolean exits as well as their observable traces."""
	ir = run_defer_trace(Path("tests/native/boolean_defer.xlls"))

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


def native_conditional_defer():
	"""Verify selected exit calls, ownership obligations and selector diagnostics."""
	driver = build / "xllc"
	path = Path("tests/native/conditional_defer.xlls")
	run_defer_trace(path)
	check_boolean_defer()
	check_defer_parity()

	doc = json.loads(subprocess.check_output([driver, "inspect", path, "--symbol", "@mixed", "--json"], timeout=15))
	cleanup = doc["symbol"]["cleanup"]
	steps = [(e["kind"], [s["action"] for s in e["steps"]]) for e in cleanup["events"]]
	if len(cleanup["actions"]) != 5 or steps != [("try_failure", [5, 4, 3, 1]), ("return", [5, 3, 2, 1])]:
		# Both exits share the same owner but select distinct pending calls.
		sys.exit(f"native_conditional_defer: {cleanup}")

	source = build / "conditional-defer-cases.xlls"
	header = ("%H = &type { n: i32 }\n&builtin destroy\ndeclare void @drop(&ref %H)\n"
		"declare void @read(i32)\ndeclare !i32 @f()\n")
	for result_type, body, code, site in (
		("void", "&defer(success) @read(1)", "invalid_defer_outcome", "(success)"),
		("i32", "&defer(failure) @read(1)", "invalid_defer_outcome", "(failure)"),
		("!void", "&defer() @read(1)", "invalid_defer_filter", "()"),
		("!void", "&defer(always) @read(1)", "invalid_defer_filter", "(always)"),
		("!void", "&defer(success)", "invalid_defer", "&defer"),
		("!void", "&defer(failure) @read(&try @f())", "defer_propagation", "&try"),
		("!void", "&defer(failure) @read(~later)\n ~later: i32 = 1", "unknown_binding", "~later"),
		("!void", "&own ~a: %H = zeroinitializer\n &defer(failure) @read(~a/n)\n ~b = &move ~a",
			"deferred_move", "&move ~a"),
	):
		# Validate even a failure-only action in a function that always succeeds.
		source.write_text(header + "; Exercise an invalid registration or move.\ndefine " + result_type +
			" @test() {\n " + body + "\n &ret\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Keep selector, operand and ownership errors independently actionable.
			sys.exit(f"native_conditional_defer: {body}: {error}")


def native_owner_contracts():
	"""Check ownership at the authored API before any call or local adoption."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build) as folder:
		root = Path(folder).resolve() / "root.xlls"
		api = root.with_name("api.xlls")
		root.write_text('&import "api.xlls" {}\n')

		def reject(source, code, spelling):
			"""Even dormant declarations must report the original ownership span."""
			api.write_text(source)
			error, = inspect_json(root, 1)["diagnostics"]
			location = error["location"]
			if (error["code"] != code or Path(location["path"]) != api or
					selected(api.read_bytes(), location) != spelling):
				# Inference must preserve the requester and the complete annotation.
				sys.exit(f"native_owner_contracts: {source}: {error}")

		handle = "%H = &type { n: i32 }\n"
		for signature, spelling in (
			("declare &own %H @make()", "&own %H"),
			("declare &own !%H @acquire()", "&own !%H"),
			("; No present result is needed to require cleanup.\ndefine &own ?%H @next() { &none }", "&own ?%H"),
			("declare void @consume(&own %H)", "&own %H"),
			("declare !void @accept(&take %H)", "&take %H"),
			("; A definition must also prove the incoming transfer.\ndefine void @use(&own %H ~h) { &ret }", "&own %H ~h"),
		):
			# Check the unused API with no possible cleanup provider.
			reject(handle + signature + "\n", "missing_destroy", spelling)

		role = "%Destroy = &trait { &builtin destroy\n void @destroy(&ref Self) }\n"
		bare = "&generic V\ndeclare &own V @make()\n"
		reject(role + bare, "missing_constraint", "&own V")
		api.write_text(role + bare.replace("generic V", "generic V: %Destroy"))
		inspect_json(root)
		pair = role + "&generic T, U\n%Pair = &type { p: ptr(T), q: ptr(U) }\n"
		result = "&own %Pair(%Pair(V,i8),i32)"
		for registration in (
			"&generic T: %Destroy, U\n&impl %Destroy for %Pair(T,U) { destroy = @drop }\n"
			"&generic A, B\ndeclare void @drop(&ref %Pair(A,B))\n",
			"&generic A: %Destroy, B\n&builtin destroy\ndeclare void @drop(&ref %Pair(A,B))\n",
		):
			# Only the first argument requires membership at either nesting level.
			base = pair + registration
			signature = "declare " + result + " @make()\n"
			reject(base + "&generic V\n" + signature, "missing_implementation", result)
			reject(base + handle + signature.replace("V", "%H"), "missing_implementation", result.replace("V", "%H"))
			api.write_text(base + "&generic V: %Destroy\n" + signature + handle +
				signature.replace("V", "%H").replace("@make", "@create") +
				"&builtin destroy\ndeclare void @leaf(&ref %H)\n")
			inspect_json(api)
			ir = subprocess.check_output([driver, "expand", api], timeout=15)
			if b"@.xllc.table." in ir or b"@.xllc.adapter." in ir:
				# A declaration proof never requests a physical witness.
				sys.exit(f"native_owner_contracts: unexpected witness: {ir!r}")

		# Root reachability alone cannot grant a sibling's registration to the API.
		root.with_name("types.xlls").write_text(handle)
		types = '&import "types.xlls" { %H }\n'
		root.with_name("provider.xlls").write_text(types + "&builtin destroy\ndeclare void @release(&ref %H)\n")
		provider = '&import "provider.xlls" {}\n'
		root.write_text(root.read_text() + provider)
		declaration = types + "declare &own %H @create()\n"
		reject(declaration, "unreachable_implementation", "&own %H")
		api.write_text(provider + declaration)
		inspect_json(root)

	# Import only the constructors and counter, leaving the type and cleanup private.
	ir = subprocess.check_output([driver, "expand", "tests/native/contracts/root.xlls"], timeout=15)
	if b"define i1 @acquire(ptr %xllc.out.0, i1 %ok)" not in ir or b"define i1 @next(ptr %xllc.out.0)" not in ir:
		# The return ABI must carry only status and payload.
		sys.exit(f"native_owner_contracts: changed result ABI: {ir!r}")
	program = build / "owner-contracts.bc"
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True, timeout=15)
	subprocess.run([llvm / "lli", program], check=True, timeout=15)


def native_owned_bindings():
	"""Verify acquisition, lexical ordering and physical destructor calls."""
	driver = build / "xllc"
	path = Path("tests/native/owned_bindings.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	local = ir.split(b"define internal i32 @local(", 1)[1].split(b"\n}", 1)[0]
	if (local.count(b"alloca i1") != 3 or local.count(b"load i1, ptr") != 3
			or local.count(b"store i1 true") != 3 or local.count(b"store i1 false") != 3
			or local.count(b'call void @"release resource"') != 2 or local.count(b"call void @release_box(") != 1):
		# Each explicit or inferred owner has one private flag, never the ordinary copy.
		sys.exit(f"native_owned_bindings: unexpected local cleanup: {local!r}")
	loop = ir.split(b"define internal void @loop(", 1)[1].split(b"\n}", 1)[0]
	if (loop.count(b"alloca i1") != 1 or loop.count(b"store i1 true") != 1
			or loop.find(b"alloca i1") > loop.find(b"call i1 @next(")
			or loop.find(b"store i1 true") < loop.find(b"br i1")):
		# Allocation belongs to entry while activation belongs to the present edge.
		sys.exit(f"native_owned_bindings: unexpected loop activation: {loop!r}")
	generic = ir.split(b"define internal void @generic(", 1)[1].split(b"\n}", 1)[0]
	if not re.search(rb"call void %\S+\(ptr %\S+, ptr %xllc.impl.0\)", generic):
		# Erased destruction borrows the bound slot and its original context.
		sys.exit(f"native_owned_bindings: missing destroy context: {generic!r}")
	program = build / "owned-bindings.bc"
	optimized = build / "owned-bindings-opt.bc"
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True, timeout=15)
	subprocess.run([llvm / "opt", "-passes=default<O2>", program, "-o", optimized], check=True, timeout=15)
	for binary in (program, optimized):
		# Observe successful and failed acquisitions both before and after optimization.
		result = subprocess.run([llvm / "lli", binary], timeout=15)
		if result.returncode != 42:
			# The fixture assigns each violated cleanup invariant its own exit code.
			sys.exit(f"native_owned_bindings: {binary} returned {result.returncode}")

	source = build / "owner-cases.xlls"
	base = ("%Destroy = &trait { &builtin destroy\n void @destroy(&ref Self) }\n"
		"&generic T\n%Box = &type { p: ptr(T) }\n&generic V: %Destroy\ndeclare void @use(&ref V)\n")
	# Two bound operations can share a slot number while using distinct contexts.
	bound = (base + "%Touch = &trait { void @touch(&ref Self) }\n&generic T: %Destroy + %Touch\n"
		"define void @test(T ~arg) {\n &own ~x = ~arg\n ~x.touch()\n &ret\n}\n")
	source.write_text(bound)
	control = subprocess.check_output([driver, "expand", source], timeout=15)
	if re.findall(rb"call void %\S+\(ptr %\S+, ptr %xllc\.impl\.(\d+)\)", control) != [b"1", b"0"]:
		# The ordinary method runs first and automatic destruction follows it.
		sys.exit(f"native_owned_bindings: wrong dispatch contexts: {control!r}")
	source.write_text(bound.replace("~x.touch()", "~x.destroy()"))
	result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
	error, = report(result, 1)["diagnostics"]
	if error["code"] != "duplicate_destroy" or selected(source.read_bytes(), error["location"]) != "~x.destroy()":
		# Only the destroy role consumes this tracked generic receiver.
		sys.exit(f"native_owned_bindings: missing bound destruction conflict: {error}")

	bare = "declare void @drop(&ref %Box)\n"
	subset = ("&generic T: %Destroy\n&impl %Destroy for %Box(T) { destroy = @drop }\n"
		"&generic U\ndeclare void @drop(&ref %Box(U))\n")
	leaf = "%Leaf = &type { n: i32 }\n&builtin destroy\ndeclare void @leaf(&ref %Leaf)\n"
	for declarations, invalid, valid, code in (
		("&builtin destroy\n" + bare, "ptr(&const i8)", "i32", "invalid_reference_argument"),
		("&impl %Destroy for %Box { destroy = @drop }\n" + bare, "ptr(&const i8)", "i32", "invalid_reference_argument"),
		(leaf + subset, "i32", "%Leaf", "missing_implementation"),
		(leaf + subset, "%Box(i32)", "%Box(%Leaf)", "missing_implementation"),
	):
		# Compare the same application through an owning declaration and an ordinary constraint.
		for prefix, use, site in (("&own ", "", "~b"), ("", " @use(&addr(~b))\n", "&addr(~b)")):
			# Only the element type changes between the rejected and accepted receiver.
			probe = (base + declarations + "; Select destruction for this application.\ndefine void @test() {\n "
				+ prefix + "~b: %Box(E) = zeroinitializer\n" + use + " &ret\n}\n")
			source.write_text(probe.replace("(E)", "(" + invalid + ")"))
			result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
			error, = report(result, 1)["diagnostics"]
			if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
				# Synthetic destruction must preserve the same access and membership requirements.
				sys.exit(f"native_owned_bindings: invalid destroy application: {error}")
			source.write_text(probe.replace("(E)", "(" + valid + ")"))
			control = subprocess.check_output([driver, "expand", source], timeout=15)
			subprocess.run([llvm / "llvm-as", "-o", program], input=control, check=True, timeout=15)
			if prefix and b"call void @drop(ptr " not in control.split(b"define void @test()", 1)[1].split(b"\n}", 1)[0]:
				# Checking an association must preserve the direct destructor ABI.
				sys.exit(f"native_owned_bindings: missing direct destructor: {control!r}")

	# A bound on the association alone must not create a reference to the declaration-only leaf.
	implementation = subset.replace("declare void @drop(&ref %Box(U))",
		"; This physical method needs layouts alone.\ndefine void @drop(&ref %Box(U) ~box) { &ret }")
	link = shlex.split(os.environ.get("CLANG") or str(llvm / "clang")) + shlex.split(os.environ.get("LDFLAGS", ""))
	executable = build / "owner-subset"
	for element in ("%Leaf", "%Box(%Leaf)"):
		# The nested form must validate recursively without constructing either table.
		source.write_text(base + leaf + implementation + "; Trigger direct destruction on return.\n"
			+ "define i32 @main() {\n &own ~b: %Box(" + element + ") = zeroinitializer\n &ret 0\n}\n")
		control = subprocess.check_output([driver, "expand", source], timeout=15)
		if b"@.xllc.table." in control or b"@.xllc.adapter." in control or b"call void @leaf(" in control:
			# Check the emitted symbols even on targets whose linker discards unused functions.
			sys.exit(f"native_owned_bindings: unexpected witness for {element}: {control!r}")
		subprocess.run([llvm / "llvm-as", "-o", program], input=control, check=True, timeout=15)
		# Link without optimization so dead code removal cannot hide an unresolved symbol.
		subprocess.run([*link, "-O0", program, "-o", executable], check=True, timeout=30)
		subprocess.run([executable], check=True, timeout=15)

	header = ("%R = &type { n: i32 }\n%Plain = &type { n: i32 }\n"
		"&builtin destroy\ndeclare void @drop(&ref %R)\ndeclare &own %R @make()\n"
		"declare &own ?%R @next()\ndeclare void @use(%R)\n")
	owner = "&own ~r: %R = zeroinitializer\n"
	for prefix, body, code, site in (
		("", "&own ~r", "missing_owner_initializer", "&own"),
		("", "&own ~r: %R", "missing_owner_initializer", "~r"),
		("", "&own %x = @make()", "invalid_owner", "%x"),
		("", "&own ~x: %Plain = zeroinitializer", "missing_destroy", "~x"),
		("", "&own ~x: ptr = null", "missing_destroy", "~x"),
		("", "@make()", "unbound_owner", "@make()"),
		("", "%x = @make()", "unbound_owner", "@make()"),
		("", "@use(@make())", "unbound_owner", "@make()"),
		("", "&if %x = @next() {}", "invalid_owner", "%x"),
		("", owner + "~r = zeroinitializer", "live_owner_assignment", "~r"),
		("", owner + "~copy = ~r", "owned_copy", "~r"),
		("", owner + "@use(~r)", "owned_copy", "~r"),
		("", owner + "~r.destroy()", "duplicate_destroy", "~r.destroy()"),
		("", owner + "&defer @drop(&addr(~r))", "duplicate_destroy", "@drop(&addr(~r))"),
		("", owner + "ret void", "pending_cleanup", "ret"),
		("", owner + "br label %entry", "native_region_mismatch", "%entry"),
		("&generic T\n", "&own ~x = ~arg", "missing_constraint", "~x"),
	):
		# An unconstrained rigid variable cannot select a destructor by spelling alone.
		params = "T ~arg" if prefix else ""
		source.write_text(header + prefix + "define void @test(" + params + ") {\nentry:\n" + body + "\n&ret\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# A later verifier failure cannot stand in for the ownership diagnostic.
			sys.exit(f"native_owned_bindings: {body}: {error}")


def native_owner_moves():
	"""Verify whole transfers, reachable joins and registration reuse."""
	driver = build / "xllc"
	path = Path("tests/native/owner_moves.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	restore = ir.split(b"define internal i1 @restore(", 1)[1].split(b"\n}", 1)[0]
	if restore.count(b"alloca i1") != 2 or restore.count(b"store i1 true") != 3:
		# Three acquisitions share two registrations and two active flags.
		sys.exit(f"native_owner_moves: unexpected flags: {restore!r}")
	program = build / "owner-moves.bc"
	optimized = build / "owner-moves-opt.bc"
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True, timeout=15)
	subprocess.run([llvm / "opt", "-passes=default<O2>", program, "-o", optimized], check=True, timeout=15)
	for binary in (program, optimized):
		# Observe successful and failed acquisitions both before and after optimization.
		result = subprocess.run([llvm / "lli", binary], timeout=15)
		if result.returncode != 42:
			# The fixture assigns each violated cleanup invariant its own exit code.
			sys.exit(f"native_owner_moves: {binary} returned {result.returncode}")

	source = build / "move-cases.xlls"
	header = ("%R = &type { n: i32 }\n&builtin destroy\ndeclare void @drop(&ref %R)\n"
		"declare &own %R @make()\ndeclare void @use(%R)\ndeclare void @read(i32)\ndeclare void @see(&const %R)\n")
	move = "~b = &move ~a\n"
	for body, code, site, prior in (
		(move + "~c = &move ~a", "use_after_move", "~a", "&move ~a"),
		(move + "@read(~a/n)", "use_after_move", "~a", "&move ~a"),
		(move + "~a/n = 1", "use_after_move", "~a", "&move ~a"),
		(move + "@see(&addr(~a))", "use_after_move", "~a", "&move ~a"),
		(move + "~a = zeroinitializer", "missing_acquisition", "zeroinitializer", None),
		("~a = &move ~a", "live_owner_assignment", "~a", "~a"),
		("~b = &move ~a/n", "invalid_move", "&move ~a/n", None),
		("~b = &move ~a[0]", "invalid_move", "&move ~a[0]", None),
		("~b = &move ~p[]", "invalid_move", "&move ~p[]", None),
		("~b = &move ~borrow", "not_owner", "~borrow", None),
		("&ref ~alias = &addr(~a)\n~b = &move ~alias", "not_owner", "~alias", None),
		("~v: %R = zeroinitializer\n~v = &move ~a", "invalid_move_target", "&move ~a", None),
		("%b = &move ~a", "invalid_move_target", "&move ~a", None),
		("&ret &move ~a", "invalid_move_target", "&move ~a", None),
		("@use(&move ~a)", "invalid_move", "&move ~a", None),
		("&ref ~field = &addr(~a/n)\n&defer @read(~field)\n" + move, "deferred_move", "&move ~a", "~field"),
		("&ref ~field = &addr(~a/n)\n" + move + "@read(~field)", "use_after_move", "~field", "&move ~a"),
		("&ref ~field = ~a/n\n" + move + "@read(~field)", "use_after_move", "~field", "&move ~a"),
		("&ref ~field = (%R ~a)/n\n" + move + "@read(~field)", "use_after_move", "~field", "&move ~a"),
		("&ref ~field = &addr((%R ~a)/n)\n" + move + "@read(~field)", "use_after_move", "~field", "&move ~a"),
		("&ref ~field = i32 ~a/n\n" + move + "@read(~field)", "use_after_move", "~field", "&move ~a"),
		("&ref ~f: i32 = ptr(i32) &addr(~a/n)\n&defer @read(~f)\n" + move, "deferred_move", "&move ~a", "~f"),
		("&ref ~f: i32 = ptr(i32) &addr(~a/n)\n" + move + "@read(~f)", "use_after_move", "~f", "&move ~a"),
		("&ref ~f: i32 = ptr &addr(~a/n)\n&defer @read(~f)\n" + move, "deferred_move", "&move ~a", "~f"),
		("&ref ~f: i32 = ptr &addr(~a/n)\n" + move + "@read(~f)", "use_after_move", "~f", "&move ~a"),
		("&defer @read(~a/n)\n" + move, "deferred_move", "&move ~a", "~a"),
		("&defer @see(&addr(~a))\n" + move, "deferred_move", "&move ~a", "~a"),
		("&if %c { ~b = &move ~a }\n@read(~a/n)", "possibly_moved", "~a", "&move ~a"),
		("&if %c { ~b = &move ~a }\n~a = @make()", "possibly_moved", "~a", "&move ~a"),
		("&if %c { &ret } &else { ~b = &move ~a }\n@see(&addr(~a))", "use_after_move", "~a", "&move ~a"),
		("&while %c { ~b = &move ~a\n&break }\n@see(&addr(~a))", "possibly_moved", "~a", "&move ~a"),
		("&while %c { ~b = &move ~a\n&continue }", "loop_owner_state", "&continue", "~a"),
	):
		# Isolate each error so secondary diagnostics cannot satisfy the case.
		source.write_text(header + "define void @test(i1 %c, &ref %R ~borrow) {\n~a = @make()\n" + body + "\n&ret\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		data = source.read_bytes()
		if error["code"] != code or selected(data, error["location"]) != site or not error.get("help"):
			# Report the offending body together with its actual source location.
			sys.exit(f"native_owner_moves: {body}: {error}")
		if prior and selected(data, error["related"]["location"]) != prior:
			# A move or pending borrow must be actionable at both sites.
			sys.exit(f"native_owner_moves: missing related location: {error}")


def native_owner_parameters():
	"""Verify entry commitments, grouped acceptance and retry cleanup."""
	driver = build / "xllc"
	path = Path("tests/native/owner_parameters.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	forward = ir.split(b"define internal i1 @forward(", 1)[1].split(b"\n}", 1)[0]
	if forward.count(b"%Resource %xllc.arg.") < 2 or b"alloca i1" in forward or b'@"release resource"' in forward:
		# Provisional forwarding uses ordinary payloads without competing cleanup.
		sys.exit(f"native_owner_parameters: unexpected provisional ABI: {forward!r}")
	program = build / "owner-parameters.bc"
	optimized = build / "owner-parameters-opt.bc"
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True, timeout=15)
	subprocess.run([llvm / "opt", "-passes=default<O2>", program, "-o", optimized], check=True, timeout=15)
	for binary in (program, optimized):
		# Observe successful and failed acquisitions both before and after optimization.
		result = subprocess.run([llvm / "lli", binary], timeout=15)
		if result.returncode != 42:
			# The fixture assigns each violated cleanup invariant its own exit code.
			sys.exit(f"native_owner_parameters: {binary} returned {result.returncode}")

	source = build / "transfer-cases.xlls"
	header = ("%R = &type { n: i32, slots: [2 x i32] }\n&builtin destroy\ndeclare void @drop(&ref %R)\n"
		"declare &own %R @make()\ndeclare void @use(&own %R)\ndeclare !void @accept(&take %R)\n"
		"declare !void @enter(&own %R)\ndeclare void @pair(&own %R, &own %R)\n"
		"declare i32 @eat(&own %R)\ndeclare !i32 @grab(&take %R)\ndeclare i32 @id(i32)\n"
		"declare void @borrow(&const i32, &own %R)\ndeclare void @observe(&own %R, i32)\n"
		"declare void @write(&ref %R)\ndeclare void @read(i32)\n")
	local = "define !void @test(i1 %ok) {\n~a = @make()\n"
	take = "define !void @test(&take %R ~r, i1 %ok) {\n"
	for body, code, site, prior in (
		("declare void @bad(&take %R)", "invalid_take", "&take %R", None),
		("declare ?%R @bad(&take %R)", "invalid_take", "&take %R", None),
		("declare void @bad(&own ptr)", "invalid_transfer_type", "&own ptr", None),
		("define void @bad(&own %R %r) { &ret }", "invalid_owner", "%r", None),
		("define void @bad(&own %R) { &ret }", "missing_parameter_binding", "&own %R", None),
		("define void @use(%R ~r) { &ret }", "conflicting_function_signatures", "@use", None),
		(local + "@use(~a)\n&ret\n}", "owned_copy", "~a", "~a"),
		(local + "@use(zeroinitializer)\n&ret\n}", "missing_transfer", "zeroinitializer", None),
		(local + "&try @accept(@make())\n&ret\n}", "take_requires_move", "@make()", None),
		(local + "@accept(&move ~a)\n&ret\n}", "unchecked_result", "@accept", None),
		(local + "@pair(&move ~a, &move ~a)\n&ret\n}", "reserved_owner", "~a", "&move ~a"),
		(local + "@observe(&move ~a, ~a/n)\n&ret\n}", "reserved_owner", "~a", "&move ~a"),
		(local + "@borrow(&addr(~a/n), &move ~a)\n&ret\n}", "borrowed_move", "&move ~a", "~a"),
		(local + "~a/slots[@eat(&move ~a)] = 1\n&ret\n}", "borrowed_move", "&move ~a", "~a"),
		(local + "~a/n = @eat(&move ~a)\n&ret\n}", "borrowed_move", "&move ~a", "~a"),
		(local + "~a/n = &try @grab(&move ~a)\n&ret\n}", "borrowed_move", "&move ~a", "~a"),
		(local + "&ref ~f = &addr(~a/n)\n~f = @eat(&move ~a)\n&ret\n}", "borrowed_move", "&move ~a", "~f"),
		(local + "&ref ~f: i32 = ptr(i32) &addr(~a/n)\n~f = @id(&try @grab(&move ~a))\n&ret\n}", "borrowed_move", "&move ~a", "~f"),
		(local + "~a/n = @id(@eat(&move ~a))\n&ret\n}", "borrowed_move", "&move ~a", "~a"),
		(local + "&defer @use(&move ~a)\n&ret\n}", "deferred_transfer", "&move ~a", None),
		(local + "&try @accept(&move ~a)\n@read(~a/n)\n&ret\n}", "use_after_move", "~a", "&move ~a"),
		(local + "&if @accept(&move ~a) { } &else { }\n@read(~a/n)\n&ret\n}", "possibly_moved", "~a", "&move ~a"),
		(local + "&if @enter(&move ~a) { &ret } &else { @read(~a/n) }\n&ret\n}", "use_after_move", "~a", "&move ~a"),
		(take + "&ret\n}", "unconsumed_take", "&ret", "~r"),
		(take + "~r/n = 1\n&fail\n}", "readonly_store", "~r/n", None),
		(take + "@write(&addr(~r))\n&fail\n}", "invalid_reference_argument", "&addr(~r)", None),
		(take + "~a = &move ~r\n&fail\n}", "failure_after_take", "&fail", "&move ~r"),
		(take + "@use(&move ~r)\n&try %ok\n&ret\n}", "failure_after_take", "&try", "&move ~r"),
		(take + "&try @enter(&move ~r)\n&ret\n}", "failure_after_take", "&try", "&move ~r"),
		(take + "&if %ok { @use(&move ~r) }\n&fail\n}", "failure_after_take", "&fail", "&move ~r"),
		("define !void @test(&take %R ~a, &take %R ~b) {\n@use(&move ~a)\n&ret\n}", "unconsumed_take", "&ret", "~b"),
	):
		# Check the complete contract in isolation, including the failing edge.
		source.write_text(header + body + "\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		data = source.read_bytes()
		if error["code"] != code or selected(data, error["location"]) != site or not error.get("help"):
			# A downstream verifier failure cannot diagnose ownership.
			sys.exit(f"native_owner_parameters: {body}: {error}")
		if prior and selected(data, error["related"]["location"]) != prior:
			# Keep the original reservation or commitment visible for repair.
			sys.exit(f"native_owner_parameters: missing related location: {error}")


def native_owner_slots():
	"""Verify external slot lifetimes, overlapping relocation and return preservation."""
	driver = build / "xllc"
	path = Path("tests/native/owner_slots.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	install = ir.split(b"define internal i1 @install(", 1)[1].split(b"\n}", 1)[0]
	dst = re.search(rb"(%\S+) = getelementptr %Resource, ptr %dst,", install)
	tmp = re.search(rb"call i1 @acquire\(ptr (%\S+),", install)
	if not dst or not tmp or dst[1] == tmp[1] or install.count(b"call i64 @index(") != 1:
		# The fallible producer must have private storage and a single captured target.
		sys.exit(f"native_owner_slots: unsafe result publication: {install!r}")
	remove = ir.split(b"define internal i1 @slots.remove(", 1)[1].split(b"\n}", 1)[0]
	if remove.count(b"call void @llvm.memmove.") != 2 or b"alloca i1" in remove:
		# Erased relocation and return each copy once without an intermediate owner.
		sys.exit(f"native_owner_slots: unexpected erased transfer: {remove!r}")
	program = build / "owner-slots.bc"
	optimized = build / "owner-slots-opt.bc"
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True, timeout=15)
	subprocess.run([llvm / "opt", "-passes=default<O2>", program, "-o", optimized], check=True, timeout=15)
	for binary in (program, optimized):
		# Observe successful and failed acquisitions both before and after optimization.
		result = subprocess.run([llvm / "lli", binary], timeout=15)
		if result.returncode != 42:
			# The fixture assigns each violated cleanup invariant its own exit code.
			sys.exit(f"native_owner_slots: {binary} returned {result.returncode}")

	source = build / "slot-cases.xlls"
	header = ("%R = &type { n: i32 }\n%Other = &type { n: i32 }\n"
		"%Holder = &type { field: %R, inline: [2 x %R], data: ptr(%R) }\n"
		"&builtin destroy\ndeclare void @drop(&ref %R)\n&builtin destroy\ndeclare void @release(&ref %Holder)\n"
		"declare &own %R @make()\ndeclare void @use(%R)\ndeclare i64 @eat(&own %R)\ndeclare i64 @consume(&own %Holder)\n")
	params = "ptr(%R) %p, ptr(&const %R) %ro, &ref %R ~ref, &const %R ~in, &ref [2 x %R] ~view, ptr(%Other) %q"
	owner = "~r = @make()\n"
	holder = "&own ~h: %Holder = zeroinitializer\n"
	restore = (owner + "&own ~src: %Holder = zeroinitializer\n~src/data = &addr(~r)\n"
		"&own ~dest: %Holder = zeroinitializer\n~prev = &move ~dest\n~dest = &move ~src\n")
	for body, code, site in (
		("&init %p = @make()", "invalid_lifetime_path", "&init %p"),
		("&init %p[]", "missing_slot_initializer", "&init"),
		("~a = &extract %p", "invalid_lifetime_path", "&extract %p"),
		("&init ~ref = @make()", "invalid_lifetime_path", "&init ~ref"),
		("~a = &extract ~ref", "invalid_lifetime_path", "&extract ~ref"),
		("~a = &extract ~in", "invalid_lifetime_path", "&extract ~in"),
		("&init %ro[] = @make()", "readonly_lifetime", "%ro[]"),
		("&init (ptr(&const %R) %ro)[] = @make()", "readonly_lifetime", "(ptr(&const %R) %ro)[]"),
		("%alias = &addr(~ref)\n~a = &extract (ptr(%R) %alias)[]", "managed_lifetime", "(ptr(%R) %alias)[]"),
		('%raw = getelementptr i8, ptr %p, i64 0\n(ptr(ptr(%R)) %raw)[] = &addr(~ref)\n~a = &extract (ptr(ptr(%R)) %"raw")[][]',
			"managed_lifetime", '(ptr(ptr(%R)) %"raw")[][]'),
		(owner + "~alias = &addr(~r)\n&init (ptr(%R) ~alias)[] = @make()", "managed_lifetime", "(ptr(%R) ~alias)[]"),
		(owner + "~alias = &addr(~r)\n~a = &extract (ptr(%R) ~alias)[]", "managed_lifetime", "(ptr(%R) ~alias)[]"),
		("~a = &extract %ro[]", "readonly_lifetime", "%ro[]"),
		("&init %p[] = &extract %ro[]", "readonly_lifetime", "%ro[]"),
		("&init ~view[0] = @make()", "managed_lifetime", "~view[0]"),
		("~a = &extract ~view[0]", "managed_lifetime", "~view[0]"),
		(owner + "&init ~r = @make()", "invalid_lifetime_path", "&init ~r"),
		(owner + "~a = &extract ~r", "invalid_lifetime_path", "&extract ~r"),
		(holder + "&init ~h/field = @make()", "invalid_lifetime_path", "&init ~h/field"),
		(holder + "~a = &extract ~h/field", "invalid_lifetime_path", "&extract ~h/field"),
		(holder + "&init ~h/inline[0] = @make()", "managed_lifetime", "~h/inline[0]"),
		(holder + "%alias = &addr(~h/field)\n~a = &extract %alias[]", "managed_lifetime", "%alias[]"),
		(owner + "~alias = &addr(~r)\n&init ~alias[] = @make()", "managed_lifetime", "~alias[]"),
		("%alias = &addr(~ref)\n&init %alias[] = @make()", "managed_lifetime", "%alias[]"),
		("~alias = &addr(~ref)\n~a = &extract ~alias[]", "managed_lifetime", "~alias[]"),
		("~a = &addr(~ref)\n&ref ~b = &addr(~a)\n~x = &extract ~b[]", "managed_lifetime", "~b[]"),
		("~a = %p\n&ref ~b = &addr(~a)\n~b = &addr(~ref)\n&init ~a[] = @make()", "managed_lifetime", "~a[]"),
		(owner + "~a = &addr(~r)\n~b = &addr(~a)\n~x = &extract ~b[][]", "managed_lifetime", "~b[][]"),
		("~a = &addr(~ref)\n%b = &addr(~a)\n&init %b[][] = @make()", "managed_lifetime", "%b[][]"),
		(owner + "~a = %p\n~b = &addr(~a)\n~a = &addr(~r)\n~x = &extract ~b[][]", "managed_lifetime", "~b[][]"),
		(owner + "~h: %Holder = zeroinitializer\n~h/data = &addr(~r)\n~x = &extract ~h/data[]", "managed_lifetime", "~h/data[]"),
		("~h: %Holder = zeroinitializer\n&ref ~f = &addr(~h/data)\n~f = &addr(~ref)\n&init ~h/data[] = @make()", "managed_lifetime", "~h/data[]"),
		(owner + "~a = %p\n~i: i32 = 0\n&while icmp ult i32 ~i, 2 {\n~x = &extract ~a[]\n~a = &addr(~r)\n~i = add i32 ~i, 1\n}", "managed_lifetime", "~a[]"),
		(owner + "~a = %p\n&while true {\n~x = &extract ~a[]\n~a = &addr(~r)\n&continue\n}", "managed_lifetime", "~a[]"),
		("~a = %p\n&while true {\n&init ~a[] = @make()\n~a = &addr(~ref)\n&continue\n}", "managed_lifetime", "~a[]"),
		(owner + "~a = %p\n~b = &addr(~a)\n&while true {\n~x = &extract ~b[][]\n~a = &addr(~r)\n}", "managed_lifetime", "~b[][]"),
		(owner + "~h: %Holder = zeroinitializer\n~h/data = %p\n&while true {\n~x = &extract ~h/data[]\n~h/data = &addr(~r)\n}", "managed_lifetime", "~h/data[]"),
		(owner + "~a = %p\n&while true {\n~b = &addr(~a[])\n~x = &extract ~b[]\n~a = &addr(~r)\n}", "managed_lifetime", "~b[]"),
		(restore + "~x = &extract ~dest/data[]", "managed_lifetime", "~dest/data[]"),
		(restore + "&init ~dest/data[] = @make()", "managed_lifetime", "~dest/data[]"),
		("&init %q[] = &extract %p[]", "extraction_type_mismatch", "%p[]"),
		("~a: %Other = &extract %p[]", "extraction_type_mismatch", "%p[]"),
		("~a: %R = zeroinitializer\n~a = &extract %p[]", "invalid_extraction", "%p[]"),
		("%a = &extract %p[]", "invalid_extraction", "%p[]"),
		("@use(&extract %p[])", "invalid_extraction", "&extract %p[]"),
		("&ret &extract %p[]", "invalid_extraction", "%p[]"),
		(owner + "&init %p[@eat(&move ~r)] = &move ~r", "use_after_move", "~r"),
		(holder + "~a = &extract ~h/data[@consume(&move ~h)]", "borrowed_move", "&move ~h"),
		(holder + "&init ~h/data[@consume(&move ~h)] = @make()", "borrowed_move", "&move ~h"),
		(owner + "&init %p[] = ~r", "owned_copy", "~r"),
		(owner + "&init %p[] = &move ~r\n@use(~r)", "use_after_move", "~r"),
	):
		# Isolate the invalid operation from unrelated lifetime errors.
		source.write_text(header + "define void @test(" + params + ") {\n" + body + "\n&ret\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Preserve the offending source path and actionable guidance.
			sys.exit(f"native_owner_slots: {body}: {error}")


def native_indirect():
	"""Check independent snapshots and hidden outputs for fixed and erased callers."""
	driver = build / "xllc"
	path = Path("tests/native/generic_indirect.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	output = build / "generic-indirect.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# Each failing mutation or raw ABI check returns a different small integer.
		sys.exit("native_indirect: wrong snapshot or result")

	optimized = build / "generic-indirect-opt.bc"
	subprocess.run([llvm / "opt", "-passes=default<O2>", output, "-o", optimized], check=True, timeout=15)
	if subprocess.run([llvm / "lli", optimized], timeout=15).returncode != 42:
		# Optimization may fold distinct zero-byte allocas to identical addresses.
		sys.exit("native_indirect: optimized snapshots lost their identity")
	empty = ir.split(b"define internal i1 @empty_slots()", 1)[1].split(b"\n}", 1)[0]
	backing = set(re.findall(rb"(%\S+) = alloca \{ %Empty, i8 \}", empty))
	pair, = re.findall(rb"call void @identity\(ptr (%\S+), ptr (%\S+), i64 ptrtoint", empty)
	if len(backing) != 4 or pair[0] == pair[1] or not set(pair) <= backing:
		# The hidden result and all three snapshots need nonempty aligned storage.
		sys.exit(f"native_indirect: missing empty-record backing: {empty!r}")

	relay = ir.split(b"define internal void @relay(", 1)[1].split(b"\n}", 1)[0]
	pairs = re.findall(rb"call void @identity\(ptr (%\S+), ptr (%\S+), i64 %xllc.size.0, i64 %xllc.align.0\)", relay)
	addresses = {address for pair in pairs for address in pair}
	if (len(pairs) != 4 or len(addresses) != 8 or relay.count(b"alloca i8, i64 ") != 9
			or b"%xllc.out.0" in addresses or b"%xllc.arg.0" in addresses
			or b"ptr %xllc.out.0, ptr " + pairs[-1][0] + b"," not in relay):
		# Four erased calls need eight independent slots in addition to the local.
		sys.exit(f"native_indirect: reused or forwarded a slot: {pairs}")
	main = ir.split(b"define i32 @main()", 1)[1]
	concrete = re.findall(rb"call void @identity\(ptr (%\S+), ptr (%\S+), i64 ptrtoint", main)
	fixed = {address for pair in concrete for address in pair}
	if (len(concrete) != 4 or len(fixed) != 8 or any(name + b" = alloca i32" not in main for name in fixed)
			or b"load i32, ptr " + concrete[1][0] + b"\n" in main):
		# The discarded concrete result still needs storage, but no subsequent load.
		sys.exit(f"native_indirect: wrong concrete call storage: {concrete}")
	identity = inspect_json(path)["declarations"][0]
	param, = identity["parameters"]
	if (identity["return"]["kind"] != "variable" or param["name"] != "~value"
			or param["type"]["kind"] != "variable" or param["abi"] != "ptr"):
		# Hidden pointers and layout pairs do not enter the source signature.
		sys.exit(f"native_indirect: changed source interface: {identity}")

	source = build / "indirect-cases.xlls"
	prefix = "&generic T\ndeclare T @id(T)\n&generic T\ndeclare T @produce()\n"
	source.write_text(prefix + "define i32 @use() {\n &ret @id(@produce<i32>())\n}\n")
	nested = subprocess.check_output([driver, "expand", source], timeout=15)
	if not re.search(rb"call void @produce\(ptr %\S+, i64 ptrtoint", nested):
		# Nullary producers put their result immediately before the first layout pair.
		sys.exit(f"native_indirect: wrong nullary hidden argument: {nested!r}")
	subprocess.run([llvm / "llvm-as", "-o", build / "indirect-nullary.bc"], input=nested, check=True, timeout=15)
	for body, code, site in (
		("&ret 0", "erased_value", "0"),
		("&ret @id<T>(42)", "erased_value", "42"),
		("&ret &sizeof(@id(~x))", "erased_value", "&sizeof(@id(~x))"),
		("&ret @id(~y)", "incompatible_erased_copy", "@id(~y)"),
		("%v = @id(~x)\n &ret ~x", "erased_value", "@id(~x)"),
		("&ret @id<i32>(0)", "incompatible_erased_copy", "@id<i32>(0)"),
	):
		# A hidden address cannot supply a direct register or a different variable.
		source.write_text(prefix + "&generic T, U\ndefine T @bad(T ~x, &ref U ~y) {\n " + body + "\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Check the actual operand, including the complete nested call site.
			sys.exit(f"native_indirect: {body}: {error}")


def native_erased():
	"""Check runtime strides, overlap-safe copies and reference append publication."""
	driver = build / "xllc"
	for path, expected, verify in (
		(Path("tests/run/generic_storage.xlls"), 42, check_storage),
		(Path("tests/fixtures/pilot/append.xlls"), 0, check_append),
	):
		# Execute the same native IR whose instruction order was checked.
		ir = subprocess.check_output([driver, "expand", path], timeout=15)
		verify(ir)
		output = build / f"native-{path.stem}.bc"
		subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
		if subprocess.run([llvm / "lli", output], timeout=15).returncode != expected:
			# Identify the failing fixture without dumping its included compiler modules.
			sys.exit(f"native_erased: wrong result for {path}")

	source = build / "erased-cases.xlls"
	header = "&generic T, U\ndefine void @probe(&ref T ~a, &ref U ~b, ptr(T) %p, i32 ~fixed, &ref [1 x i32] ~view) {\n"
	for statement, code, site in (
		("~a = ~b", "incompatible_erased_copy", "~b"),
		("~a = ~fixed", "incompatible_erased_copy", "~fixed"),
		("~a = &addr(~a)", "erased_value", "&addr(~a)"),
		("~a = add i32 1, 2", "erased_value", "add i32 1, 2"),
		("~a = %p", "invalid_ssa_address", "%p"),
		("~a = ~view[]", "invalid_dereference", "[]"),
		("~tmp: T = ~tmp", "unknown_binding", "~tmp"),
		("%v = %p[]", "erased_value", "%p[]"),
	):
		# No source can rely on byte size alone or on a direct erased register.
		source.write_text(header + statement + "\nret void\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# The original path must remain selectable after address lowering.
			sys.exit(f"native_erased: {statement}: {error}")

	source.write_text(header + "%address = &addr(%p[])\nret void\n}\n")
	ir = subprocess.check_output([driver, "expand", source], timeout=15)
	if b"@llvm.memmove" in ir or b"%address = getelementptr i8, ptr %p, i64 0" not in ir:
		# Naming the pointee requires neither a copy nor a dynamic stride.
		sys.exit(f"native_erased: unexpected address lowering: {ir!r}")
	for name in ("llvm.memmove.p0.p0.i64", '"llvm.memmove.p0.p0.i64"', r'"\6Clvm\2ememmove.p0.p0.i64"'):
		# An equivalent native declaration may appear after the first use.
		declaration = f"declare void @{name}(ptr, ptr, i64, i1 immarg)\n"
		source.write_text(header + "~a = ~a\nret void\n}\n" + declaration)
		ir = subprocess.check_output([driver, "expand", source], timeout=15)
		if declaration.encode() not in ir or ir.count(b"declare void @") != 1:
			# Preserve quoted original bytes and avoid duplicate intrinsic symbols.
			sys.exit(f"native_erased: changed declaration: {ir!r}")
		subprocess.run([llvm / "llvm-as", "-o", build / "erased-decl.bc"], input=ir, check=True, timeout=15)


def native_slots():
	"""Check entry-only allocation and per-visit initialization independently."""
	driver = build / "xllc"
	path = Path("tests/native/generic_slots.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	probe = ir.split(b"define internal i1 @probe(", 1)[1].split(b"\n}", 1)[0]
	slots = ir.split(b"define internal i1 @slots(", 1)[1].split(b"\n}", 1)[0]
	entry, store, body = slots.partition(b"store i32 %xllc.arg.0, ptr ")
	if (not store or b"entry:" not in entry or b" = alloca " in probe or b" = alloca " in body
			or entry.count(b"alloca i32") != 3 or entry.count(b"alloca ptr") != 1
			or entry.count(b"alloca i8, i64 ") != 2 or entry.count(b"getelementptr i8, ptr ") != 2
			or entry.count(b"add i64 %xllc.size.1, %xllc.align.1") != 2):
		# Both dynamic slots must use the second layout pair before any parameter store.
		sys.exit(f"native_slots: unexpected entry storage: {slots!r}")
	if (b"call i32 @tick(" in entry or body.count(b"call i32 @tick(") != 1
			or b"call i32 @tick(" not in body.partition(b"br label ")[2]):
		# Hoisting the initializer would lose the counter update on later visits.
		sys.exit(f"native_slots: misplaced loop initializer: {body!r}")
	output = build / "generic-slots.bc"
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True, timeout=15)
	subprocess.run([llvm / "lli", output], check=True, timeout=15)

	source = build / "slots-invalid.xlls"
	source.write_text("&generic T\ndefine void @bad() {\n ~local: T = zeroinitializer\n ret void\n}\n")
	result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
	error, = report(result, 1)["diagnostics"]
	if (error["code"] != "erased_value" or selected(source.read_bytes(), error["location"]) != "zeroinitializer"
			or "address" not in error.get("help", "")):
		# Point to the invalid direct value while leaving the slot declaration legal.
		sys.exit(f"native_slots: wrong initializer diagnostic: {error}")


def native_aliases():
	"""Exercise transparent aliases across collection, inspection and emission."""
	driver = build / "xllc"
	path = Path("tests/run/generic_aliases.xlls")
	check_aliases(subprocess.check_output([driver, "expand", path], timeout=15))
	check_reserve(subprocess.check_output([driver, "expand", "tests/fixtures/pilot/reserve.xlls"], timeout=15))
	inventory = report(subprocess.run([driver, "inspect", path, "--json"], capture_output=True, timeout=15), 0)
	data = path.read_bytes()
	nodes = inventory["declarations"][0]
	target = nodes["target"]
	record, = target["arguments"]
	if (nodes["kind"] != "alias" or nodes["name"] != "%Nodes" or "fields" in nodes
			or target["name"] != "%Pointers" or selected(data, target) != "%Pointers(%Record)"
			or target["llvm"] != "%Array" or record["llvm"] != "%Node" or selected(data, record) != "%Record"
			or b"&alias %Nodes = %Pointers(%Record)" not in subprocess.check_output([driver, "inspect", path], timeout=15)):
		# Both renderers must retain written targets even after forward resolution.
		sys.exit(f"native_aliases: lost source identity: {nodes}")

	source = build / "alias-cases.xlls"
	# Assemble compact aliases in both signature replacements and generated slots.
	source.write_text(
		"%Word = &alias i32\n"
		"%Real = &alias double\n"
		"&generic T\n"
		"%Link = &alias ptr(T)\n"
		"%Row = &alias [2x%Word]\n"
		"%Pair = &alias <2x%Real>\n"
		"declare %Row @copy(%Row, %Pair, [2x%Word], <2x%Link(i32)>)\n"
		"define i32 @main() {\n"
		" ~x: [2x%Word] = zeroinitializer\n"
		" ~y: <2x%Real> = zeroinitializer\n"
		" ~z: [2x%Link(i32)] = zeroinitializer\n"
		" &ret 0\n"
		"}\n")
	compact = subprocess.check_output([driver, "expand", source], timeout=15)
	subprocess.run([llvm / "llvm-as", "-o", build / "alias-compact.bc"], input=compact, check=True, timeout=15)

	for body, code, site in (
		("%A = &alias", "invalid_alias", "%A = &alias"),
		("%A = &alias %A", "alias_cycle", "%A"),
		("%A = &alias ptr(%B)\n%B = &alias %A", "alias_cycle", "%A"),
		("&generic T\n%A = &alias %B(T)\n&generic U\n%B = &alias ptr(%A(U))", "alias_cycle", "%A(U)"),
		("%A = &alias %Unknown", "unknown_named_type", "%Unknown"),
		("&generic T\n%A = &alias ptr(T)\n%B = &alias %A", "missing_type_arguments", "%A"),
		("&generic T\n%A = &alias T\n%B = &alias %A(i32,i8)", "wrong_type_arity", "(i32,i8)"),
		("%A = &alias i32\n%B = &alias %A(i32)", "unexpected_type_arguments", "(i32)"),
		("&generic T\n%A = &alias T\n&generic U\n%B = &type { value: %A(U) }", "dynamic_member", "%A(U)"),
	):
		# Invalid targets must fail even when no function refers to them.
		source.write_text(body + "\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Check the authored use and correction independently of LLVM.
			sys.exit(f"native_aliases: {body}: {error}")
		if code == "alias_cycle" and error["related"]["location"]["range"] != [body.index("%A"), body.index("%A") + 2]:
			# Distinguish the back edge from the declaration that started the chain.
			sys.exit(f"native_aliases: missing cycle origin: {error}")

	header = build / "alias-word.xlls"
	header.write_text("%Word = &alias i32\ndeclare void @take([2 x %Word])\n")
	source.write_text('&include "alias-word.xlls"\ndefine void @bad([2 x i16] %xs) {\n @take(%xs)\n ret void\n}\n')
	result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
	error, = report(result, 1)["diagnostics"]
	if (error["code"] != "argument_type_mismatch" or error["message"] != "expected [2 x i32], got [2 x i16]"
			or selected(source.read_bytes(), error["location"]) != "%xs"
			or selected(header.read_bytes(), error["related"]["location"]) != "[2 x %Word]"):
		# A substituted element can live in another source than its enclosing use.
		sys.exit(f"native_aliases: wrong cross-file mismatch: {error}")


def native_generic_headers():
	"""Check shared header layouts, substituted field annotations and direct erasure."""
	driver = build / "xllc"
	path = Path("tests/native/generic_headers.xlls")
	program = build / "generic-headers.bc"
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	for header in (b"%Pair = type { [2 x ptr], ptr, ptr }", b"%Map = type { %Pair, %Pair, %Pair }"):
		# Each declaration has a single fixed LLVM layout across all applications.
		if ir.count(header) != 1:
			# Include the affected header without dumping the whole module.
			sys.exit(f"native_generic_headers: unexpected layout for {header!r}")
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# The fixture exercises bare calls, recursive links and by-value field selection.
		sys.exit("native_generic_headers: wrong instantiated field or stride")

	inventory = report(subprocess.run([driver, "inspect", path, "--json"], capture_output=True, timeout=15), 0)
	data = path.read_bytes()
	nested = inventory["declarations"][0]["fields"][1]["type"]
	inner, fixed = nested["arguments"]
	if (nested["name"] != "%Pair" or nested["llvm"] != "%Pair" or "element" in nested
			or selected(data, nested) != "%Pair(%Pair(K, V), i64)" or selected(data, fixed) != "i64"
			or [selected(data, arg) for arg in inner["arguments"]] != ["K", "V"]):
		# Each argument retains its own original range even after recursive erasure.
		sys.exit(f"native_generic_headers: lost application ranges: {nested}")

	source = build / "header-cases.xlls"
	header = "&generic T\n%Box = &type { data: ptr(T) }\n"
	for body, code, site in (
		("declare void @bad(%Box())", "wrong_type_arity", "()"),
		("declare void @bad(%Box(i32, i8))", "wrong_type_arity", "(i32, i8)"),
		("declare void @bad(%Box(U))", "unknown_type_variable", "U"),
		("declare void @bad(%Box(%Missing))", "unknown_named_type", "%Missing"),
		("&generic U\n%Bad = &type { value: U }", "dynamic_member", "U"),
		("&generic U\n%Bad = &type { value: [2 x U] }", "dynamic_member", "U"),
		("define i32 @bad(&ref %Box ~b) { &ret ~b/data[][0] }", "missing_element_annotation", "[]"),
		("declare void @sink(%Box(i8))\ndefine void @bad(%Box %x) {\n @sink(%x)\n ret void\n}",
			"argument_type_mismatch", "%x"),
		("declare void @sink(ptr(ptr(%Box)))\ndefine void @bad(ptr(ptr(%Box(i8))) %x) {\n @sink(%x)\n ret void\n}",
			"argument_type_mismatch", "%x"),
		("declare void @sink(%Box(%Box))\ndefine void @bad(%Box(%Box(i8)) %x) {\n @sink(%x)\n ret void\n}",
			"argument_type_mismatch", "%x"),
		("declare void @sink(&ref ptr(%Box))\ndefine void @bad(&ref ptr(%Box(i8)) ~x) {\n @sink(&addr(~x))\n ret void\n}",
			"invalid_reference_argument", "&addr(~x)"),
		("&generic U\ndeclare void @sink(%Box(U), %Box(U))\n"
			"define void @bad(%Box(i8) %x, %Box(i32) %y) {\n @sink(%x, %y)\n ret void\n}",
			"conflicting_type_arguments", "%y"),
	):
		# Keep invalid uses isolated so each one must fail for its own reason.
		source.write_text(header + body + "\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# A generic assembler failure cannot establish the source-level boundary.
			sys.exit(f"native_generic_headers: {body}: {error}")

	raw = b"%Plain = type { i32 }\ndeclare void @native(ptr byval(%Plain))\n"
	source.write_bytes(raw + b"define void @use() {\n %Box = alloca %Plain\n ret void\n}\n")
	if subprocess.check_output([driver, "expand", source], timeout=15) != source.read_bytes():
		# Native attribute groups and local names must survive unchanged.
		sys.exit("native_generic_headers: rewrote native LLVM")


def native_generic_paths():
	"""Check discovery, source order and replacement ownership across nested calls."""
	driver = build / "xllc"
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
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# The fixture checks snapshots on either side of a mutating index.
		sys.exit("native_generic_paths: incorrect evaluation order or base capture")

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
	subprocess.run([llvm / "llvm-as", "-o", program], input=ir, check=True)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# The deepest address must reach the outermost annotated result.
		sys.exit("native_generic_paths: incorrect nested result")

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


def native_generic_calls():
	"""Compare explicit G2 calls and check the native caller's substituted types."""
	driver = build / "xllc"
	output = build / "generic-calls.bc"

	def execute(path):
		"""Verify the complete expansion and observe argument evaluation under lli."""
		ir = subprocess.check_output([driver, "expand", path], timeout=15)
		subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True)
		status = subprocess.run([llvm / "lli", output], timeout=15).returncode
		if status != 42:
			# The result checks the runtime ABI independently of the IR assertions.
			sys.exit(f"native_generic_calls: {path} returned {status}")
		return ir

	g2 = Path("tests/run/generic.xlls")
	bootstrap = runpy.run_path("bootstrap/xllc.py")["expand"](g2.read_bytes())
	native = execute(g2)
	for name in (b"@check", b"@unused"):
		# Compare the entire hidden suffix independently of generated SSA names.
		pattern = rb"call i32 " + name + rb"\(.*?(i64 ptrtoint .*)\)"
		expected, = re.findall(pattern, bootstrap)
		actual, = re.findall(pattern, native)
		if actual != expected:
			# Report the exact pair sequence emitted for the shared callee.
			sys.exit(f"native_generic_calls: G2 layout mismatch for {name!r}: {actual!r}")
	ir = execute("tests/native/generic_calls.xlls")
	if (ir.count(b"call i32 @take(") != 3 or b"getelementptr i32, ptr %p" not in ir or
			b"call ptr @view(ptr " not in ir or b"call void @increment(ptr " not in ir):
		# Every nested argument runs once and a dependent result remains indexable.
		sys.exit(f"native_generic_calls: missing or duplicate calls: {ir!r}")

	path = build / "explicit-call.xlls"
	header = ("&generic T, U\ndeclare i32 @query(ptr(T))\n"
		"&generic V\ndeclare i32 @slot(&ref ptr(V))\n"
		"&generic W\ndeclare ptr(W) @forward(ptr(W))\n"
		"&generic X\ndeclare X @output()\n"
		"&generic Y\ndeclare i32 @snapshot(Y)\n"
		"&generic Z\ndeclare i32 @deep(" + "ptr(" * 65 + "Z" + ")" * 65 + ")\n"
		"declare i32 @plain()\n&generic Caller\n"
		"define i32 @bad(ptr(i16) %p, ptr(ptr(i16)) %pp) {\n &ret ")
	line = header.count("\n") + 1
	column = len(header.split("\n")[-1]) + 1
	for call, code, site in (
		("@query(%p)", "missing_type_arguments", "@query"),
		("@query<>(%p)", "wrong_type_arity", "<>"),
		("@query<i16>(~missing)", "wrong_type_arity", "<i16>"),
		("@query<i16,i32,i8>(%p)", "wrong_type_arity", "<i16,i32,i8>"),
		("@query<i16,i32>", "missing_call_arguments", "<i16,i32>"),
		("@query<i16,i32>()", "wrong_arity", "@query"),
		("@query<i16,i32>(%p, %p)", "wrong_arity", "@query"),
		("@query<i32,i8>(%p)", "argument_type_mismatch", "%p"),
		("@query<i32,i8>(@forward<i16>(%p))", "argument_type_mismatch", "@forward"),
		("@slot<i32>(%pp)", "invalid_reference_argument", "%pp"),
		("@query<i16,void>(%p)", "unsized_type", "void"),
		("@query<Caller,i16>(%p)", "argument_type_mismatch", "%p"),
		("@output<i16>()", "return_type_mismatch", "@output"),
		("@snapshot<i32>(%p)", "argument_type_mismatch", "%p"),
		("@deep<i8>(null)", "type_substitution_limit", "<i8>"),
		("@plain<i8>()", "unexpected_type_arguments", "<i8>"),
	):
		# Require a located source diagnostic before LLVM sees any partial module.
		path.write_text(header + call + "\n}\n")
		result = subprocess.run([driver, "expand", path], capture_output=True, timeout=15)
		location = f":{line}:{column + call.index(site)}: error[{code}]".encode()
		if result.returncode != 1 or result.stdout or location not in result.stderr or b"help:" not in result.stderr:
			# Separate call syntax errors from declaration and assembly failures.
			sys.exit(f"native_generic_calls: expected {location!r} for {call}: {result}")
		if code == "wrong_type_arity" and b":1:1: note:" not in result.stderr:
			# The declaration note must select the callee's binder list.
			sys.exit(f"native_generic_calls: missing type declaration: {result}")
		if code == "invalid_reference_argument" and b"expected ptr(ptr(i32)), got ptr(ptr(i16))" not in result.stderr:
			# Render the substituted nested type even though both operands lower to ptr.
			sys.exit(f"native_generic_calls: stale template annotation: {result}")


def native_generic_abi():
	"""Verify the erased header independently with native LLVM calls."""
	driver = build / "xllc"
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
	subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True)
	subprocess.run([llvm / "lli", output], check=True, timeout=15)
	items = inspect_json(source)["declarations"]
	external = items[1]
	if (external["return"]["kind"] != "variable" or len(external["parameters"]) != 4 or
			external["parameters"][1]["abi"] != "ptr" or external["parameters"][2]["mode"] != "&ref"):
		# Hidden operands do not replace the source-level parameter inventory.
		sys.exit(f"lost generic source interface: {external}")

	path = build / "generic-abi-invalid.xlls"
	for body, code in (
		("define void @bad(T %arg) { ret void }", "erased_ssa_parameter"),
		("define T @bad(T ~x) { &ret }", "missing_return_value"),
		("define void @bad(&ref T ~x) {\n %v = ~x\n ret void\n}", "erased_value"),
		("define i64 @bad() { &ret &alignof(Missing) }", "unknown_type_variable"),
		("define i64 @bad() { &ret &alignof(void) }", "unsized_type"),
		("define i64 @bad() { &ret &alignof }", "invalid_alignof"),
		("define i64 @bad(ptr %p) {\n %v = load i64, ptr %p, align &alignof(T)\n ret i64 %v\n}", "constant_operand_required"),
	):
		# An unsupported operation must leave no partial header or body.
		path.write_text("&generic T\n" + body + "\n")
		result = subprocess.run([driver, "expand", path], capture_output=True, timeout=15)
		if (result.returncode != 1 or result.stdout or b"help:" not in result.stderr or
				not re.search(rb":[23]:\d+: error\[" + code.encode() + rb"\]", result.stderr)):
			# Check the original body or parameter site after directive removal.
			sys.exit(f"wrong generic diagnostic for {body!r}: {result}")


def native_expand_literals():
	"""Check byte storage, declaration order, failure handling and target layouts."""
	driver = build / "xllc"
	root = build / "literal-native.xlls"
	output = build / "literal-native.bc"

	def assemble(path):
		"""Verify the native output before execution or target-specific folding."""
		result = subprocess.run([driver, "expand", path], capture_output=True, timeout=15)
		if result.returncode or result.stderr:
			# Surface the source diagnostic before asking LLVM to parse the result.
			sys.exit(f"native_expand_literals: {path}: {result}")
		subprocess.run([llvm / "llvm-as", "-o", output], input=result.stdout, check=True)
		return result.stdout

	# Resolve both spellings through the same declaration, including forward uses.
	members = Path("tests/native/enum_members.xlls")
	ir = assemble(members)
	subprocess.run([llvm / "lli", output], check=True, timeout=10)
	for fragment in (b"%Packet = type { [2 x i8] }", b'@"&Token::Identifier" = constant i32 42',
			b"@Token.Identifier = constant i32 42", b'c"&Token::Missing"', b"; &Token::Missing stays",
			b"icmp eq i32 %token.kind, 42", b"call i32 @token.identity(i32 42)"):
		# Quoted text, comments and LLVM identifiers must survive expansion verbatim.
		if fragment not in ir:
			# Report the precise spelling lost during operand substitution.
			sys.exit(f"native_expand_literals: missing enum fragment {fragment!r}")
	data = members.read_bytes()
	decls = inspect_json(members)["declarations"]
	owner, = [item for item in decls if item["kind"] == "enum"]
	if (selected(data, owner, "name_range") != "Token" or owner["name"] != "Token" or
			[(m["name"], selected(data, m, "name_range"), m["value"]) for m in owner["members"]] !=
			[("Width", "Width", "2"), ("Base", "Base", "41"), ("Identifier", "Identifier", "42")]):
		# A second lookup key cannot introduce another member or change its identity.
		sys.exit(f"native_expand_literals: changed enum identity {owner}")
	for use, code in (("&Token::Missing", "unknown_symbolic_literal"),
			("&Status::Success", "unknown_symbolic_literal"), ("&Token::Expected", "unknown_symbolic_literal"),
			("&Token::", "invalid_enum_reference"), ("&::Identifier", "invalid_enum_reference"),
			("&Token::lower", "invalid_enum_reference"), ("&Token::Identifier::More", "invalid_enum_reference"),
			("lexer::&Token::Identifier", "unknown_import_namespace")):
		# A declared dotted constant never grants a member spelling, even under a real enum owner.
		root.write_bytes(b"@bad = constant i32 " + use.encode() + b"\n" + data)
		result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
		start = 0
		marker = b"^" * (len(use) - start)
		if (not result.returncode or result.stdout or f":1:{21 + start}: error[{code}]".encode() not in result.stderr or
				marker not in [line.split(b"|")[-1].strip() for line in result.stderr.splitlines()]):
			# Require the complete original token as the highlighted source range.
			sys.exit(f"native_expand_literals: {use}: {result}")

	for fixture in ("calls", "literals"):
		# Both untyped call arguments and global byte initializers must execute.
		ir = assemble(f"tests/run/{fixture}.xlls")
		if subprocess.run([llvm / "lli", output], timeout=10).returncode != 42:
			# The literal fixture checks escaped bytes and the extra terminator.
			sys.exit(f"native_expand_literals: {fixture} returned the wrong value")
	for fragment in (b"@message = private constant %Str { ptr @.xllc.str.1, i64 6 }",
			b'@.xllc.str.2 = private unnamed_addr constant [1 x i8] c"\\00"',
			b'c"&sizeof(i8); { &if }\\00"', b"@byte = private constant i8 42",
			b"ptrtoint (ptr getelementptr ([2 x ptr], ptr null, i32 1) to i64)"):
		# Verify unreferenced globals too, before LLVM can discard them.
		if fragment not in ir:
			# Pin the exact constant expression or decoded length that diverged.
			sys.exit(f"native_expand_literals: missing {fragment!r}")

	(build / "literal-leaf.xlls").write_bytes(
		b'@".xllc\\2Estr.1" = global i8 0\n@leaf = constant ptr &z"last"\n')
	root.write_bytes(
		b'@first = constant ptr &"one"\n'
		b'; Return both constant pointers without instruction prerequisites.\n'
		b'define { ptr, ptr } @pair() { &ret { ptr &z"two", ptr &"three" } }\n'
		b'; Raw returns also participate in the module sequence.\n'
		b'define ptr @raw() { ret ptr &"four" }\n'
		b'&include "literal-leaf.xlls"\n; &s"ignored"')
	ir = assemble(root)
	# Each occurrence owns one terminated array in source order across files.
	expected = [f'@.xllc_.str.{i} = private unnamed_addr constant [{len(word)+1} x i8] c"{word}\\00"'.encode()
		for i, word in enumerate(("one", "two", "three", "four", "last"), 1)]
	if ir.split(b'; &s"ignored"\n')[-1].splitlines() != expected or assemble(root) != ir:
		# A later included collision must affect even the first reference.
		sys.exit(f"native_expand_literals: unstable or reordered globals: {ir!r}")

	for bits, stride in ((32, 12), (64, 24)):
		# Set the intended pointer width before any optimization takes place.
		root.write_bytes(f'target datalayout = "e-p:{bits}:{bits}"\n'.encode() +
			b'%Node = &type { tag: i8, next: ptr(%Node), flag: i8 }\n'
			b'&const Count = 2\n@nodes = constant i64 &sizeof([&Count x %Node])\n'
			b'@node_align = constant i64 &alignof(%Node)\n'
			b'@packed = constant i64 &sizeof(<{i8,ptr(i8)}>)\n'
			b'@vector = constant i64 &sizeof(<2 x ptr(i8)>)\n'
			b'; Ask LLVM for a named record stride.\n'
			b'define i64 @direct() { &ret &sizeof(%Node) }\n'
			b'; Compute the equivalent anonymous stride with named instructions.\n'
			b'define i64 @named() {\n %size = &sizeof({ i8, ptr(i8), i8 })\n ret i64 %size\n}\n'
			b'; Match concrete queries even when the pointer references a variable.\n'
			b'&generic T\ndefine i64 @pointer_align() { &ret &alignof(ptr(T)) }\n'
			b'; A named alignment uses the second field offset.\n'
			b'define i64 @named_align() {\n %a = &alignof(%Node)\n ret i64 %a\n}\n'
			b'; Packed record alignment is independent of pointer width.\n'
			b'define i64 @packed_align() { ret i64 &alignof(<{ i8, ptr }>) }\n'
			b'; Use an embedded query in a raw instruction.\n'
			b'define i64 @width() { ret i64 &sizeof(ptr(%Node)) }\n')
		ir = assemble(root)
		if b"%size = ptrtoint ptr " not in ir or b"getelementptr inbounds" in ir or b"[2 x %Node]" not in ir:
			# Constant and named queries require distinct LLVM syntax.
			sys.exit(f"native_expand_literals: incorrect size lowering: {ir!r}")
		folded = subprocess.check_output([llvm / "opt", "-S", "-passes=instcombine", output, "-o", "-"])
		if (folded.count(f"ret i64 {stride}\n".encode()) != 2 or folded.count(f"ret i64 {bits//8}\n".encode()) != 3 or
				b"ret i64 1\n" not in folded or b"@node_align = constant i64 ptrtoint (ptr getelementptr ({ i8, %Node }" not in ir):
			# The named and constant forms must agree on padding and pointer width.
			sys.exit(f"native_expand_literals: wrong {bits}-bit layout: {folded!r}")

	root.write_bytes(
		b'target datalayout = "e-p:64:64-p1:32:32"\n'
		b'; The measured pointer belongs to the narrower address space.\n'
		b'define i64 @size() { &ret &sizeof(ptr addrspace(1)) }\n'
		b'; Preserve the same element spelling inside a named array query.\n'
		b'define i64 @array() {\n %n = &sizeof([4 x ptr addrspace(1)])\n ret i64 %n\n}\n')
	ir = assemble(root)
	if b"getelementptr (ptr addrspace(1), ptr null" not in ir or b"getelementptr [4 x ptr addrspace(1)], ptr null" not in ir:
		# The null base stays in the default space while the element keeps its own.
		sys.exit(f"native_expand_literals: lost address space: {ir!r}")
	folded = subprocess.check_output([llvm / "opt", "-S", "-passes=instcombine", output, "-o", "-"])
	if b"ret i64 4\n" not in folded or b"ret i64 16\n" not in folded:
		# Applying the default pointer layout would produce 8 and 32 instead.
		sys.exit(f"native_expand_literals: wrong address-space layout: {folded!r}")

	root.write_bytes(
		b'%Loop = &type { item: %Loop }\n'
		b'%Scalable = &type { items: <vscale x 2 x i32> }\n'
		b'@recursive = constant i64 &sizeof(%Loop)\n'
		b'@varying = constant i64 &sizeof(%Scalable)\n'
		b'@pointer = constant i64 &sizeof(ptr(%Scalable))\n')
	result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
	if result.returncode != 1 or result.stdout or result.stderr.count(b"error[unsized_type]") != 2:
		# Pointer layout is independent of the two invalid by-value layouts.
		sys.exit(f"native_expand_literals: wrong managed layout diagnostics: {result}")

	for value, code in ((b"''", b"invalid_character"), (b"'ab'", b"invalid_character"),
			(b"'\\GG'", b"invalid_character"), (b'&s"\\0G"', b"invalid_string_escape"),
			(b'&"\\F"', b"invalid_string_escape"), (b"&sizeof", b"invalid_sizeof"),
			(b"&sizeof([i8])", b"unbounded_array"), (b"&sizeof(void)", b"unsized_type"),
			(b"&sizeof(ptr addrspace(~n))", b"unsized_type"),
			(b"&sizeof(ptr addrspace(1) null)", b"unsized_type"),
			(b"&sizeof(42)", b"unsized_type"), (b"&sizeof(~n)", b"unsized_type"),
			(b"&sizeof({ i8, <vscale x 2 x i32> })", b"unsized_type")):
		# The first initializer cannot escape if a later constant fails.
		root.write_bytes(b'@ok = constant ptr &"ok"\n@bad = constant i64 ' + value + b"\n")
		result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
		if result.returncode != 1 or result.stdout or b"error[" + code + b"]" not in result.stderr:
			# Exclude partial output and unrelated parse errors.
			sys.exit(f"native_expand_literals: expected {code!r} for {value!r}: {result}")


def native_standalone():
	"""Verify the active compiler and each of its sources without sibling entry points."""
	driver = build / "xllc"

	def audit(root):
		"""Use each root's own source IDs to locate inaccessible references."""
		result = subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True, timeout=30)
		doc = report(result, 0)
		sources = doc["sources"]
		if not sources or sources[0] != str(root.resolve()):
			# A missing entry point could otherwise leave the entire check empty.
			sys.exit(f"native_standalone: missing root {root} in {sources}")
		for row in doc["usage"]:
			# Only explicit inaccessible references block compiler adoption.
			if row["kind"] == "inaccessible":
				source = sources[row["source"]]
				target = sources[row["target_source"]]
				sys.exit(f"native_standalone: {root}: {source} at bytes {row['range']} uses "
					f"{row['name']} from {target} ({row['reason']})")
		return doc

	inventory = audit(compiler_root)
	# Virtual catalogues are checked through their importers and have no filesystem root.
	sources = [path for path in inventory["sources"] if not path.startswith("builtin/")]
	for path in sources:
		root = Path(path)
		result = subprocess.run([driver, "check", root], capture_output=True, timeout=30)
		if result.returncode or result.stdout or result.stderr:
			# Diagnostics may name an included leaf, so retain the failing entry point too.
			detail = (result.stderr or result.stdout).decode(errors="replace")
			sys.exit(f"native_standalone: check failed for {root} (exit {result.returncode})\n{detail}")
		if path != sources[0]:
			# A different root can resolve a different declaration for the same spelling.
			audit(root)
	print(f"native_standalone: {sys.platform}, {len(sources)} roots, "
		f"{len(inventory['usage'])} compiler usage groups, no inaccessible references")


def native_check():
	"""Verify real IR and isolate mapping and process failures with a controlled tool."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="check tool ") as directory:
		root = Path(directory).resolve()
		source = root / "main.xlls"
		tool = root / "llvm-as"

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
					# Successful assembly warnings must not escape capture.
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
		for unit in ("lib/process", "assembler", "commands/forward", "commands/driver", "commands/usage"):
			check(0, inputs=(Path(f"src/{unit}.xlls").resolve(),))

		# Exercise field layouts, shared diagnostics and both recursive module families.
		for unit in ("type", "contexts", "implementations", "aliases", "cleanup", "scalar", "path"):
			check(0, inputs=(Path(f"src/module/{unit}.xlls").resolve(),))

		# Recovery across functions must still produce one ordered document.
		source.write_bytes(b"define i32 @one() {\n &ret ~unknown\n}\ndefine i32 @two() {\n &ret ~missing\n}\n")
		doc = report(subprocess.run([driver, "check", source, "--json"], capture_output=True), 1)
		if [(e["code"], e["location"]["line"]) for e in doc["diagnostics"]] != [
				("unknown_binding", 2), ("unknown_binding", 5)]:
			# Do not lose earlier diagnostics when releasing a failed function.
			sys.exit(f"native_check: expected both function errors: {doc}")
		check(2, b"invalid_input_count", inputs=())
		check(2, b"unknown_option", inputs=("--unknown",))
		source.write_bytes(b"%Node = &type { x: i32, y: i32 }\ndefine i32 @f(&ref %Node ~node) {\n ret i32 ~node/nope\n}\n")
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
		error = check(1, b"error[llvm_launch_failed]", bytes(tool), b"LLVM_BIN", LLVM_BIN=str(root))
		data = error["data"]
		if data["executable"] != str(tool) or data["selection"] != "LLVM_BIN" or not data["errno"]:
			# Keep the executable with spaces intact and expose the system error.
			sys.exit(f"native_check: missing launch facts: {error}")
		check(1, b"error[llvm_launch_failed]", b"llvm-as", b"PATH", LLVM_BIN="", PATH=str(root))
		tool.write_text("#!/bin/sh\ncat >/dev/null\nprintf 'discard me'\nprintf '%s' \"$REPORT\" >&2\nexit \"$STATUS\"\n")
		tool.chmod(0o755)

		def reject(report, *parts):
			"""Exit 127 without a launch record is an ordinary assembler rejection."""
			return check(1, report, *parts, LLVM_BIN=str(root), REPORT=report.decode(), STATUS="127")

		check(0, LLVM_BIN=str(root), REPORT="warning", STATUS="0")
		reject(b"", b"without diagnostics", b"status 127", bytes(tool))
		message = b'llvm-as: <stdin>:4:12: error: "load"\nmore\n'
		error = reject(message, b"main.xlls:3:7:", b"generated IR")
		data = error["data"]
		if (error["message"].encode() != message or data["exit_code"] != 127 or data["origin"] != "generated" or
				(data["ir_line"], data["ir_column"]) != (4, 12) or selected(source.read_bytes(), error["location"]) != "~n"):
			# Retain the full operand span separately from the reported IR coordinates.
			sys.exit(f"native_check: wrong generated origin: {error}")
		source.write_bytes(";\té\r\n; next\n".encode())
		for position in ("1:1", "1:5", "1:6", "2:1"):
			# UTF-8 bytes, tabs and CR count towards the column, LF starts the next row.
			reject(f"<stdin>:{position}: error: exact".encode(), f"main.xlls:{position}:".encode())
		for position in ("1:7", "3:1", "4:1"):
			# A column spilling onto the next line and EOF have no source origin.
			reject(f"<stdin>:{position}: error: outside".encode(), b"xllc: error[llvm_generated_ir]", b"generated IR")
		for header in ("<stdin>:0:1: error:", "<stdin>:1:0: error:", "<stdin>:1:1: warning:",
				"<stdin>:18446744073709551617:1: error:", "other:1:1: error:", "note: <stdin>:1:1: error:"):
			# Invalid coordinates and unrelated messages must stay unlocated.
			reject(header.encode(), b"xllc: error[llvm_rejected_ir]")
		source.write_bytes(b'@text = global ptr &"hello"\n')
		reject(b"<stdin>:2:1: error: separator", b"xllc: error[llvm_generated_ir]")
		tool.write_text("#!/bin/sh\nprintf partial >&2\nkill -TERM $$\n")
		check(1, b"error[llvm_signaled]", b"partial", b"signal 15", LLVM_BIN=str(root))
		source.write_bytes(b'&include "missing.xlls"\n')
		check(1, b"missing.xlls", LLVM_BIN=str(root))
		# LLVM reports column one twice on a bare-CR line. Never blame the global.
		source.write_bytes(b"@abc = global i32 1\rinvalid\n")
		check(1, b"xllc: error[llvm_generated_ir]", b"invalid")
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


def check_embedded_program(root, inputs):
	"""Require identical ordered Make records and execution in both stages."""
	output = root.parent / "output.bc"
	deps = root.parent / "output.d"
	expected = runpy.run_path(bootstrap)["make_rule"](str(output), list(map(str, inputs)))
	for tool in (bootstrap, build / "xllc"):
		# Use the same target so even ordering and duplicate dependencies are observable.
		subprocess.run([tool, "build", root, "-o", output, "--depfile", deps], check=True, timeout=15)
		if deps.read_bytes() != expected:
			# Include the actual depfile to distinguish omitted assets from reordered paths.
			sys.exit(f"{root}: wrong dependencies from {tool}: {deps.read_bytes()!r}")
		if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
			# The fixture checks its payload through the assembled aggregate.
			sys.exit(f"{root}: incorrect embedded bytes from {tool}")
		output.unlink()
		deps.unlink()


def bootstrap_embed():
	"""Assemble nested slice constants and compare both stages' dependency records."""
	fixtures = Path("tests/fixtures/bootstrap/embed")
	driver = runpy.run_path(bootstrap)
	with tempfile.TemporaryDirectory(dir=build, prefix="bootstrap-embed-") as folder:
		base = Path(folder).resolve()
		nested = base / "nested"
		nested.mkdir()
		root = base / "main.xlls"
		data = nested / "data.xlls"
		shutil.copyfile(fixtures / root.name, root)
		shutil.copyfile(fixtures / "nested" / data.name, data)
		binary = nested / "binary"
		empty = nested / "empty"
		binary.write_bytes(b'\x00\xff"\\')
		empty.write_bytes(b"")
		check_embedded_program(root, [root, data, binary, empty])
		ir = driver["expand"](driver["read_module"](root))
		if b"call %Span (i8) @empty" not in ir or b'; &embed "missing" and &type(%Missing)' not in ir:
			# Raw function types and commented markers must survive unchanged.
			sys.exit("bootstrap_embed: rewrote unmarked syntax")
		try:
			driver["expand"](data.read_bytes().split(b"@entries")[0] + b"@bad = constant &type(%Span(T)) zeroinitializer\n")
		except ValueError as error:
			# A fixed erased layout does not close a free type argument.
			if "expected closed type" not in str(error):
				# Preserve unrelated failures from the fixture.
				raise
		else:
			# Erasing the application too early would accept this input.
			sys.exit("bootstrap_embed: accepted an open type")


def native_slice_inventory():
	"""Check a static, borrowed inventory and canonical operations on two element types."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build, prefix="inventory-") as folder:
		# Preserve the fixture's depth so it uses the real shared library files.
		base = Path(folder).resolve() / "inventory"
		shutil.copytree("tests/fixtures/inventory", base)
		root = base / "main.xlls"
		(base / "empty").write_bytes(b"")
		(base / "binary").write_bytes(b"\xff\x00*")
		library = Path("src/lib").resolve()
		inputs = [root, base / "table.xlls", library / "slice.xlls", library / "str.xlls",
			base / "empty", base / "binary", base / "operations.xlls"]
		check_embedded_program(root, inputs)

		def symbol(name):
			"""Inspect in the consumer so explicit import visibility participates."""
			return json.loads(subprocess.check_output([driver, "inspect", root, "--symbol", name, "--json"],
				timeout=15))["symbol"]

		for alias, canonical, names in (
			("%Bindings", "%Slice(%Binding)", {"@slice.empty"}),
			("%Bytes", "%Slice(i8)", {"@slice.empty", "@slice.has_zero"}),
		):
			# An identical LLVM representation cannot widen the byte operation to records.
			item = symbol(alias)
			eligible = {op["name"] for op in item["operations"] if op["eligible"] and op["reason"] == "selective"}
			if item["canonical"] != canonical or eligible != names:
				# An alias must retain its element type and the canonical operation prefix.
				sys.exit(f"native_slice_inventory: unexpected receiver lookup for {alias}: {item}")
		calls = [(call["kind"], call["target"]["name"]) for call in symbol("@main")["calls"]
			if call["target"]["name"].startswith("@slice.")]
		if calls != [("receiver", "@slice.has_zero"), ("direct", "@slice.has_zero"),
				("receiver", "@slice.has_zero"), ("receiver", "@slice.empty")]:
			# Check actual selection for a direct call, a literal binding and an inferred result.
			sys.exit(f"native_slice_inventory: unexpected calls: {calls}")

		source = root.read_text()
		for before, after, code, site in (
			("%items.empty()", "%items.has_zero()", "argument_type_mismatch", "%items"),
			("@slice.empty, @slice.has_zero", "@slice.empty", "missing_import", "has_zero"),
		):
			# Native validation owns compatibility and import visibility for invalid inputs.
			root.write_text(source.replace(before, after))
			result = subprocess.run([driver, "check", root, "--json"], capture_output=True, timeout=15)
			error, = report(result, 1)["diagnostics"]
			if error["code"] != code or selected(root.read_bytes(), error["location"]) != site:
				# Diagnose the offending receiver or the omitted operation at its use.
				sys.exit(f"native_slice_inventory: wrong rejection for {after}: {error}")


def native_embed():
	"""Discover unused assets in original statement order without evaluating bodies."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="embed ") as folder:
		base = Path(folder).resolve()
		sub = base / "nested"
		sub.mkdir()
		root = base / "root.xlls"
		child = sub / "child.ll"
		before = sub / "before.ll"
		after = sub / "after.ll"
		asset = sub / "binary café"
		empty = sub / "empty"
		report = base / "report.json"
		root.write_text('&include "nested/child.ll"\n')
		before.write_text('; before\n')
		after.write_text('declare void @last()\n')
		asset.write_bytes(b"\xff\0")
		empty.write_bytes(b"")
		(sub / "alias").symlink_to(asset)
		body = ('&include "before.ll"\n'
			'define ptr @unused() {\n'
			' ; &embed "missing"\n'
			' @"&embed" "&embed" &s"&embed" &embedded &embed.more\n'
			' &embed s"binary café"\n'
			' &embed "empty"\n'
			' &embed "after.ll"\n'
			' &embed "./before.ll"\n'
			+ ' &embed "alias"\n' * 12 + ' &ret &embed z"alias"\n}\n'
			'&include "./after.ll"\n').encode()
		child.write_bytes(body)

		def inspect(status):
			"""Run from outside both source directories and capture the independent report."""
			result = subprocess.run([driver, "inspect", root, "--json", "--report", report],
				capture_output=True, timeout=10)
			if result.returncode != status or result.stderr:
				# JSON mode must carry even load errors on stdout.
				sys.exit(f"native_embed: unexpected inspection: {result}")
			return json.loads(result.stdout), json.loads(report.read_bytes())

		def site(request):
			"""Calculate original byte positions independently of decoded character counts."""
			start = body.index(request.encode())
			return {"source": 1, "range": [start, start + len(request.encode())]}

		view, doc = inspect(0)
		files = doc["inputs"]
		if (not doc["sources_complete"] or view["sources"] != list(map(str, (root, child, before, after)))
				or [item["source"] for item in view["declarations"]] != [1, 3]
				or [item["path"] for item in files] != list(map(str, (root, child, before, asset, empty, after)))
				or [item.get("source") for item in files] != [0, 1, 2, None, None, 3]
				or [item.get("embedded") for item in files] != [None, None, True, True, True, True]):
			# Only inclusions assign source IDs, even when a prior asset becomes a source.
			sys.exit(f"native_embed: wrong traversal: {view}, {files}")
		if (files[2]["site"] != site('&include "before.ll"') or files[2]["include_site"] != files[2]["site"]
				or files[3]["site"] != site('&embed s"binary café"') or files[3]["hash"] != "0a99a607b6f60bea"
				or files[4]["bytes"] or "lines" in files[3] or "include_site" in files[4]
				or files[5]["site"] != site('&embed "after.ll"') or files[5]["include_site"] != site('&include "./after.ll"')):
			# Repeated aliases and later inclusions must preserve the earliest request.
			sys.exit(f"native_embed: wrong snapshot: {files}")
		stats = doc["stats"]["sources"]
		if (stats["input_bytes"] != stats["bytes"] + 2
				or stats["embedded_bytes"] != before.stat().st_size + after.stat().st_size + 2):
			# Role totals overlap, while the combined total counts each snapshot once.
			sys.exit(f"native_embed: wrong totals: {stats}")

		prefix = body + b'&const Unused = '
		request = b'&embed z"../absent"'
		child.write_bytes(prefix + request)
		view, doc = inspect(1)
		error = view["diagnostics"][0]
		if (doc["sources_complete"] or doc["failed_stage"] != "load" or doc["inputs"][-1] != files[-1]
				or len(doc["inputs"]) != len(files) or error["code"] != "unreadable_source"
				or error["location"]["path"] != str(child) or error["data"]["path"] != str(sub / "../absent")
				or error["location"]["range"] != [len(prefix), len(prefix) + len(request)]):
			# A missing unused asset stops the walk before named constant collection.
			sys.exit(f"native_embed: wrong failure: {doc}")
		output = base / "prior.bc"
		deps = base / "prior.d"
		missing = base / "absent"
		output.write_bytes(b"prior")
		deps.write_bytes(b"prior")
		result = subprocess.run([driver, "build", root, "--report", missing, "--depfile", deps, "-o", output],
			capture_output=True, timeout=10)
		if (result.returncode != 1 or result.stdout or missing.exists() or b"included from here" not in result.stderr
				or output.read_bytes() != b"prior" or deps.read_bytes() != b"prior"):
			# Reporting must neither supply the missing dependency nor replace earlier build outputs.
			sys.exit(f"native_embed: failed build changed dependency state: {result}")
		for operand in (b'""', b'"/absolute"', b'&Name', b'b"empty"', b'z "empty"', b'"a\0b"', b'"\xff"', b'"a\nb"'):
			# Invalid names must fail at the request without probing the filesystem.
			child.write_bytes(b'define ptr @unused() { &ret &embed ' + operand + b' }')
			view, doc = inspect(1)
			if view["diagnostics"][0]["code"] != "invalid_embed_path" or len(doc["inputs"]) != 2:
				# No failed spelling may enter the inventory.
				sys.exit(f"native_embed: wrong path handling for {operand!r}: {doc}")


def native_assets():
	"""Verify shared immutable backing arrays through LLVM assembly and execution."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="assets ") as folder:
		base = Path(folder).resolve()
		nested = base / "nested"
		nested.mkdir()
		root = base / "main.xlls"
		leaf = nested / "leaf.xlls"
		asset = nested / "binary"
		empty = nested / "empty"
		output = base / "program.bc"
		deps = base / "program.d"
		asset.write_bytes(bytes(range(256)))
		empty.write_bytes(b"")
		(nested / "alias").symlink_to(asset)
		leaf.write_bytes(br'''%Bytes = &type { data: ptr(i8), len: i64 }
@slice = internal constant %Bytes &embed "binary"
@pointer = internal constant ptr &embed z"alias"
@empty = internal constant %Bytes &embed s"empty"
; Raw instructions and direct returns use the same backing symbols.
define ptr @raw() { ret ptr &embed z"./binary" }
; The named slice type comes from the signature.
define %Bytes @get() { &ret &embed s"alias" }
; A later escaped global forces all asset names into a fresh namespace.
@".xllc\2Eembed.2" = private constant i8 1
''')
		root.write_bytes(br'''&include "nested/leaf.xlls"
; A managed call argument must preserve the complete binary slice.
define i64 @length(%Bytes %bytes) {
	&ret %bytes/len
}
; Compare addresses across functions, global initializers and local values.
define i32 @main() {
	~data: %Bytes = &embed "nested/binary"
	~ptr: ptr(i8) = &embed z"nested/alias"
	~empty: ptr(i8) = &embed z"nested/empty"
	%p = load ptr, ptr @pointer
	%a: %Bytes = load %Bytes, ptr @slice
	%b: %Bytes = call %Bytes @get()
	%e: %Bytes = load %Bytes, ptr @empty
	; A slice includes every payload byte, including the initial zero.
	&if icmp ne i64 ~data/len, 256 { &ret 1 }
	; Pointer and slice forms must share the same first byte.
	&if icmp ne ptr ~data/data, ~ptr { &ret 2 }
	; Both globals use the same snapshot.
	&if icmp ne ptr %a/data, %p { &ret 3 }
	; Check direct and raw returns across the include boundary.
	&if icmp ne ptr %b/data, &(call ptr @raw()) { &ret 4 }
	; The root and included function must agree.
	&if icmp ne ptr ~ptr, %b/data { &ret 5 }
	; The last non-ASCII byte must survive LLVM escaping.
	&if icmp ne i8 ~ptr[255], -1 { &ret 6 }
	; Termination occurs immediately after the physical payload.
	&if icmp ne i8 ~ptr[256], 0 { &ret 7 }
	; Empty assets have no logical payload.
	&if icmp ne i64 %e/len, 0 { &ret 8 }
	; The empty backing still has a readable terminator.
	&if icmp ne i8 ~empty[], 0 { &ret 9 }
	; Use the default slice as a contextual call argument.
	~len: i64 = @length(&embed "nested/binary")
	&if icmp ne i64 ~len, 256 { &ret 10 }
	&ret 0
}
; trailing comment''')
		ir = subprocess.check_output([driver, "expand", root], timeout=15)
		# Compute the expected LLVM payload independently over the full byte range.
		payload = b"".join(bytes([b]) if 32 <= b < 127 and b not in (34, 92)
			else f"\\{b:02X}".encode() for b in range(256))
		expected = [b'@.xllc_.embed.2 = private unnamed_addr constant [257 x i8] c"' + payload + b'\\00"',
			b'@.xllc_.embed.3 = private unnamed_addr constant [1 x i8] c"\\00"']
		if ([line for line in ir.splitlines() if b"private unnamed_addr constant" in line] != expected
				or ir != subprocess.check_output([driver, "expand", root], timeout=15)):
			# One deterministic backing per input must cover every representation.
			sys.exit(f"native_assets: unexpected backing arrays: {ir!r}")
		subprocess.run([driver, "build", root, "-o", output, "--depfile", deps], check=True, timeout=15)
		subprocess.run([llvm / "lli", output], check=True, timeout=15)
		if b"/binary" not in deps.read_bytes() or b"/alias" not in deps.read_bytes():
			# The native dependency writer must retain the replaceable symlink too.
			sys.exit(f"native_assets: incomplete depfile: {deps.read_bytes()!r}")

		asset.write_bytes(b"A\0B")
		root.write_bytes(b'@a = constant ptr &embed z"nested/binary"\n'
			b'@b = constant { ptr, i64 } &embed "nested/binary"\n'
			b'@unused = constant ptr &embed z"nested/empty"\n')
		helper = base / "assets.bc"
		subprocess.run([driver, "build", "tests/native/native_assets.xlls", "-o", helper], check=True)
		subprocess.run([llvm / "lli", helper, root], check=True, timeout=15)
		root.write_bytes(b'define ptr @bad() {\n ~p: ptr = &embed z"nested/binary"\n &ret ~unknown\n}\n')
		result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
		if result.returncode != 1 or result.stdout or b"unknown" not in result.stderr:
			# Failed workers cannot publish partial instructions or deferred arrays.
			sys.exit(f"native_assets: unexpected rollback: {result}")


def native_byte_lengths():
	"""Check decoded byte counts through discovery, extent resolution and storage-free lowering."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="byte lengths ") as folder:
		work = Path(folder).resolve()
		nested = work / "nested"
		nested.mkdir()
		main = work / "main.xlls"
		part = nested / "part.xlls"
		leaf = nested / "leaf.xlls"
		asset = nested / "data.bin"
		asset.write_bytes(b"A\0B\xff\0")
		empty = work / "empty.bin"
		empty.write_bytes(b"")
		report = work / "report.json"
		output = work / "app.bc"
		deps = work / "app.d"
		main.write_bytes(br'''%Packet = &type { data: [&Size x i8], tag: [&Tag.Size x i8] }
&const Empty = &len(&embed "empty.bin")
&const Size = &len(&File.Data)
&include "nested/part.xlls"
@counts = constant [8 x i64] [i64 &Size, i64 &Tag.Size, i64 &Empty, i64 &len(&Inline), i64 &len(&z""), i64 &len(&"\FF\00"), i64 &len(&s"a\\b"), i64 &len(&File.Data)]
define i32 @main() {
  %n = &len(&File.Data)
  ; Check a named SSA result against the extent consumed by the type parser.
  ~packet: %Packet
  &if icmp ne i64 %n, &len(~packet/data) { &ret 1 }
  ; The inline UTF-8 bytes and the authored trailing zero count independently.
  &if icmp ne i64 &len(&Inline), 3 { &ret 2 }
  &ret 0
}
''')
		part.write_bytes(br'''&const Tag.Size = &len(&s"\00\22\\\FF")
&const File.Size = &len(&embed z"data.bin")
&include "leaf.xlls"
@file = constant i64 &len(&embed s"./data.bin")
''')
		valid = '&const Inline = &z"é\\00"\n&const File.Data = &embed "data.bin"\n'.encode()
		leaf.write_bytes(valid)

		def run(command, *args, status=0):
			"""Require a fresh report without losing the source diagnostic on failure."""
			report.write_bytes(b"")
			result = subprocess.run([driver, command, "--report", report, main, *args], capture_output=True, timeout=20)
			if result.returncode != status:
				# Keep unexpected compiler diagnostics visible in CI.
				sys.exit(f"native_byte_lengths: unexpected result {result}")
			return result.stdout, json.loads(report.read_bytes(), object_pairs_hook=unique)

		raw, doc = run("inspect", "--json")
		view = json.loads(raw, object_pairs_hook=unique)
		items = {item["name"]: item for item in view["declarations"] if item["kind"] == "constant"}
		if (view["sources"] != list(map(str, [main, part, leaf])) or items["File.Data"]["source"] != 2
				or [entry["path"] for entry in doc["inputs"]] != list(map(str, [main, empty, part, asset, leaf]))):
			# Embedded inputs precede both included files without consuming source IDs.
			sys.exit(f"native_byte_lengths: unstable sources {view} {doc}")
		for name, value in (("Empty", "0"), ("Size", "5"), ("Tag.Size", "4"), ("File.Size", "5")):
			# Length constants must retain ordinary scalar inspection and extent semantics.
			if items[name]["value"] != value or "bytes" in items[name]:
				# A scalar spelling cannot expose the underlying payload.
				sys.exit(f"native_byte_lengths: bad scalar {items[name]}")
		ir, _ = run("expand")
		if (b"%Packet = type { [5 x i8], [4 x i8] }" not in ir or b"%n = add i64 0, 5" not in ir
				or b"[i64 5, i64 4, i64 0, i64 3, i64 0, i64 2, i64 3, i64 5]" not in ir
				or b"@file = constant i64 5" not in ir or b"private unnamed_addr" in ir or b"&len" in ir):
			# Neither direct nor named length-only references need backing arrays.
			sys.exit(f"native_byte_lengths: unexpected expansion {ir!r}")
		args = ("-o", output, "--depfile", deps)
		run("build", *args)
		subprocess.run([llvm / "lli", output], check=True, timeout=15)
		before = output.read_bytes(), deps.read_bytes()
		for expr, code, location in (
				(b"&len(&Unknown)", "unknown_symbolic_literal", "&Unknown"),
				(br'&len(&s"\q")', "invalid_string_escape", r'&s"\q"'),
				(b"&len(&Size)", "invalid_constant_length", None),
				(b"&len(&Bad)", "invalid_constant_length", None),
				(b"&len([3 x i8])", "invalid_constant_length", None),
				(b"&len(&Inline, &File.Data)", "invalid_constant_length", None),
				(b"&len(&Inline) extra", "invalid_constant_length", None)):
			# Even unused initializers must be validated before any output is published.
			leaf.write_bytes(valid + b"&const Bad = " + expr + b"\n")
			raw, failure = run("build", *args, status=1)
			error = failure["diagnostics"][0]
			if (raw or error["code"] != code or error["location"]["path"] != str(leaf)
					or selected(leaf.read_bytes(), error["location"]) != (location or expr.decode())
					or before != (output.read_bytes(), deps.read_bytes())):
				# Recovery preserves original offsets and the last successful output pair.
				sys.exit(f"native_byte_lengths: incorrect failure {expr} {error}")
		leaf.write_bytes(valid + br'''@backing = constant ptr &embed z"data.bin"
; Trigger a late error after an earlier operand requested backing storage.
define i64 @late() {
  &ret &len(&s"\q")
}
''')
		raw, failed = run("expand", status=1)
		error = failed["diagnostics"][0]
		if (raw or error["code"] != "invalid_string_escape" or error["location"]["path"] != str(leaf)
				or selected(leaf.read_bytes(), error["location"]) != r'&s"\q"'):
			# Failed emission must discard the requested global and all earlier functions.
			sys.exit(f"native_byte_lengths: leaked output or wrong location {raw} {error}")
		leaf.write_bytes(valid)
		asset.unlink()
		_, missing = run("build", *args, status=1)
		if (missing["sources_complete"] or missing["diagnostics"][0]["code"] != "unreadable_source"
				or before != (output.read_bytes(), deps.read_bytes()) or list(work.glob(".xllc-*"))):
			# Length-only requests still depend on readable files and clean failed workspaces.
			sys.exit(f"native_byte_lengths: missing input {missing}")


def native_named_bytes():
	"""Check named byte operands across files, declaration order and backing lifetimes."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="named bytes ") as folder:
		base = Path(folder).resolve()
		nested = base / "nested"
		nested.mkdir()
		root = base / "main.xlls"
		names = nested / "names.xlls"
		report = base / "report.json"
		output = base / "main.bc"
		(nested / "data").write_bytes(b"A\0B")
		(nested / "unused").write_bytes(b"SECRET_PAYLOAD")
		definitions = br'''&const File.Data = &embed  "data"
&const File.Alias = &embed s"./data"
&const File.Z = &embed z"data"
&const Inline = &s"I\00\22\\\FF"
&const Pointer = &"plain"
&const Empty = &z""
&const Unused = &embed "unused"
&const Ignored = &s"unused inline"
&const Size = 3
&const Char = 'A'
&enum Code { First = 4, Second }
'''
		names.write_bytes(definitions)
		root.write_bytes(br'''%Bytes = &type { data: ptr(i8), len: i64 }
@global = private constant %Bytes &File.Data
@inline = private constant %Bytes &Inline
@pointer = private constant ptr &Pointer
@empty = private constant ptr &Empty
@counts = private constant [&Size x i8] [i8 &Char, i8 &Code::First, i8 &Code::Second]
; The global, this function and the direct embed must agree.
define ptr @address() { &ret &File.Z }
; The slice is supplied in the named return type context.
define %Bytes @bytes() { ret %Bytes &File.Alias }
; Reuse a named inline literal in a separate worker.
define %Bytes @text() { &ret &Inline }
; Every symbolic use above precedes the nested include.
&include "nested/names.xlls"
; Compare the backing addresses and logical lengths at runtime.
define i32 @main() {
	~direct: ptr(i8) = &embed z"nested/data"
	~named: %Bytes = &File.Data
	%a: %Bytes = load %Bytes, ptr @global
	%b: %Bytes = call %Bytes @bytes()
	%i: %Bytes = load %Bytes, ptr @inline
	%j: %Bytes = call %Bytes @text()
	; Named and direct representations of the same input share one object.
	&if icmp ne ptr ~direct, &(call ptr @address()) { &ret 1 }
	; The file-backed global also uses the shared object.
	&if icmp ne ptr %a/data, ~direct { &ret 2 }
	; Dot aliases have no independent storage.
	&if icmp ne ptr %b/data, ~named/data { &ret 3 }
	; The internal zero counts toward the logical length.
	&if icmp ne i64 ~named/len, 3 { &ret 4 }
	; A named inline constant owns one backing across workers.
	&if icmp ne ptr %i/data, %j/data { &ret 5 }
	; Escaped quote, backslash and high byte each count once.
	&if icmp ne i64 %i/len, 5 { &ret 6 }
	&ret 0
}
''')

		def run(command, *args, status=0):
			"""Keep ordinary results independent of the versioned report."""
			result = subprocess.run([driver, command, root, *args, "--report", report],
				capture_output=True, timeout=15)
			if result.returncode != status:
				# Include the original diagnostic in any unexpected outcome.
				sys.exit(f"native_named_bytes: wrong status: {result}")
			return result.stdout, json.loads(report.read_bytes())

		raw, doc = run("inspect", "--json")
		view = json.loads(raw)
		constants = {item["name"]: item for item in view["declarations"] if item["kind"] == "constant"}
		text, _ = run("inspect")
		for name, length, form, embedded in (("File.Data", 3, "slice", True), ("File.Alias", 3, "slice", True),
				("File.Z", 3, "pointer", True), ("Inline", 5, "slice", False), ("Pointer", 5, "pointer", False),
				("Empty", 0, "pointer", False), ("Unused", 14, "slice", True)):
			# Select the original spelling by byte offsets, including authored whitespace.
			item = constants[name]
			start, end = item["value_range"]
			value = definitions[start:end]
			if (item["source"] != 1 or item["value"].encode() != value or item["bytes"] != length
					or item["representation"] != form or item["embedded"] != embedded
					or b"&const " + name.encode() + b" = " + value not in text):
				# Neither format should replace the RHS with decoded data or a generated name.
				sys.exit(f"native_named_bytes: changed spelling or metadata: {item}")
		if (b"SECRET_PAYLOAD" in raw + text or len(doc["inputs"]) != 4 or constants["Char"]["value"] != "65"
				or "bytes" in constants["Size"]):
			# Discovery includes unused inputs while scalar records retain the old shape.
			sys.exit(f"native_named_bytes: wrong inventory: {view}, {doc}")
		ir, _ = run("expand")
		arrays = [line.split(b" constant ")[1] for line in ir.splitlines() if b"private unnamed_addr constant" in line]
		if (arrays != [br'[4 x i8] c"A\00B\00"', br'[6 x i8] c"I\00\22\5C\FF\00"',
				br'[6 x i8] c"plain\00"', br'[1 x i8] c"\00"']
				or b"[3 x i8] [i8 65, i8 4, i8 5]" not in ir or b"&const" in ir or b"@File.Data" in ir):
			# No unused declarations, independent XLLC variables or duplicate backings.
			sys.exit(f"native_named_bytes: incorrect globals: {ir!r}")
		run("build", "-o", output)
		subprocess.run([llvm / "lli", output], check=True, timeout=15)
		old = output.read_bytes()
		(nested / "unused").rename(nested / "away")
		stdout, failure = run("build", "-o", output, status=1)
		error = failure["diagnostics"][0]
		start = definitions.index(b'&embed "unused"')
		if (stdout or output.read_bytes() != old or failure["failed_stage"] != "load" or failure["sources_complete"]
				or error["code"] != "unreadable_source" or error["location"]["path"] != str(names)
				or error["location"]["range"] != [start, start + len(b'&embed "unused"')]):
			# Unused asset errors precede all collection and preserve the old output.
			sys.exit(f"native_named_bytes: missing unused input: {failure}")
		vector = b'define void @f() {\n %a = alloca <vscale x &N x i32>\n ret void\n}\n&const N = '
		root.write_bytes(vector + b'4')
		ir, _ = run("expand")
		if b"alloca <vscale x 4 x i32>" not in ir:
			# A valid integer count must still expand in a raw scalable vector.
			sys.exit(f"native_named_bytes: wrong scalable count: {ir!r}")
		subprocess.run([llvm / "llvm-as", "-o", output], input=ir, check=True)
		for source, code in ((b'%A = &type { a: [&N x i8] }\n&const N = &s"12"', "invalid_symbolic_count"),
				(b'declare void @f([&N x i8])\n&const N = &embed "nested/data"', "invalid_symbolic_count"),
				(b'@a = global [&N x i8] zeroinitializer\n&const N = &"2"', "invalid_symbolic_count"),
				(vector + b'&"4"', "invalid_symbolic_count"),
				(vector + b'true', "invalid_symbolic_count"),
				(b'&const N = &s"\\q"', "invalid_string_escape"),
				(b'&const N = &embed "nested/data" extra', "invalid_constant"),
				(b'&const N = &s"x" extra', "invalid_constant"),
				(b'&const K.A = &z"x"\n&enum K { A }', "duplicate_symbolic_key")):
			# Reject invalid definitions and illegal uses even before LLVM assembly.
			root.write_bytes(source)
			stdout, failure = run("expand", status=1)
			if stdout or failure["diagnostics"][0]["code"] != code:
				# Failed emission must never publish a partially expanded module.
				sys.exit(f"native_named_bytes: expected {code} for {source!r}: {failure}")


def native_depfile():
	"""Use the generated rules in GNU Make and exercise two-file publication failures."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="dep #$ ") as folder:
		root = Path(folder).resolve()
		main = root / "main.xlls"
		entry = root / "entry.xlls"
		entry.symlink_to(main.name)
		output = root / "result #$.bc"
		deps = root / "graph.d"
		report = root / "report.json"
		sub = root / "nested"
		sub.mkdir()
		left = sub / "left.xlls"
		leaf = root / "leaf #$% file.ll"
		leaf.write_text("; leaf")
		alias = root / "alias"
		alias.symlink_to(leaf.name)
		# Walking through a directory symlink before .. must preserve its actual parent.
		(sub / "child").mkdir()
		(root / "jump").symlink_to("nested/child")
		other = {"darwin": "linux", "linux": "darwin"}[sys.platform]
		active = root / f"{sys.platform}.ll"
		active.write_text("; platform")
		inactive = root / f"{other}.ll"
		inactive.write_text("; inactive")
		body = 'define i32 @main() {\n &ret 42\n}\n'
		left.write_text(f'&include "../{leaf.name}"\n&include "../entry.xlls"\n')
		main.write_text(f'&cfg(os="{other}") &include "{inactive.name}"\n'
			'&include "jump/../left.xlls"\n&include "nested/left.xlls"\n'
			f'&include "./{leaf.name}"\n&include "alias"\n&include "alias"\n'
			f'&cfg(os="{sys.platform}") &include "{active.name}"\n' + body)

		def run(*args):
			"""Resolve all relative outputs and aliases in the isolated working directory."""
			return subprocess.run([driver, *args], cwd=root, capture_output=True, timeout=30)

		def word(path, target=False):
			"""Spell each tested GNU Make escape independently of the native writer."""
			name = str(path).replace("$", "$$").replace("#", "\\#").replace(" ", "\\ ")
			return name.replace("%", "\\%") if target else name

		def python_build(*args):
			"""Exercise the same working directory and relative spellings in Stage 1."""
			return subprocess.run([sys.executable, Path(bootstrap).resolve(), "build", *args],
				cwd=root, capture_output=True, timeout=30)

		def build_rule(requested=entry.name):
			"""Regenerate both outputs and a distinct JSON report in one invocation."""
			python_deps = root / "python.d"
			result = python_build("--depfile", python_deps.name, requested, "-o", output.name)
			if result.returncode or result.stderr or result.stdout or not output.read_bytes().startswith(b"BC"):
				# A native success cannot mask an invalid bootstrap invocation.
				sys.exit(f"native_depfile: unexpected Python result: {result}")
			result = run("build", "--depfile", deps.name, requested, "-o", output.name, "--report", report)
			if result.returncode or result.stderr or result.stdout or not output.read_bytes().startswith(b"BC"):
				# A successful pair must retain normal silent build behavior.
				sys.exit(f"native_depfile: unexpected build result: {result}")

			if python_deps.read_bytes() != deps.read_bytes():
				# Compare the entire escaped rule, including requested aliases and fallbacks.
				sys.exit(f"native_depfile: Python rule differs: {python_deps.read_bytes()!r}")

		def query(expected):
			"""Run the actual Make parser, distinguishing stale targets from syntax errors."""
			# Parent options such as -B must not force a current fixture to rebuild.
			env = dict(os.environ, MAKEFLAGS="", MFLAGS="", GNUMAKEFLAGS="", MAKEFILES="")
			result = subprocess.run(["make", "-q", "-f", "rules", output.name], cwd=root,
				env=env, capture_output=True, timeout=15)
			if result.returncode != expected:
				# Status two usually means a broken escape or missing fallback rule.
				sys.exit(f"native_depfile: expected make status {expected}: {result}, {deps.read_text()!r}")

		build_rule()
		paths = [entry.name, main, left, root / "jump/../left.xlls", leaf,
			sub / "../entry.xlls", alias, active]
		expected = word(output.name, True) + ": " + " ".join(map(word, paths)) + "\n"
		expected += "".join(word(path, True) + ":\n" for path in paths[1:])
		if deps.read_text() != expected:
			# Include the original requested root first and every distinct link at its visit.
			sys.exit(f"native_depfile: wrong order or escaping: {deps.read_text()!r} vs {expected!r}")
		if [item["path"] for item in json.loads(report.read_bytes())["inputs"]] != list(map(str, (main, left, leaf, active))):
			# Aliases do not introduce new snapshots or source IDs.
			sys.exit("native_depfile: changed canonical inventory")
		(root / "rules").write_text(f"include graph.d\n{word(output.name, True)}:\n\t@echo rebuild\n")
		query(0)
		future = output.stat().st_mtime + 10
		os.utime(inactive, (future, future))
		query(0)
		os.utime(leaf, (future, future))
		query(1)
		# A stale graph must allow Make to rebuild after removing an obsolete include.
		main.write_text(body)
		leaf.unlink()
		query(1)
		build_rule()
		query(0)
		if word(leaf) in deps.read_text() or word(active) in deps.read_text():
			# Regeneration replaces the entire inventory without carrying stale names.
			sys.exit("native_depfile: stale dependency survived regeneration")

		# Two hard links remain distinct prerequisites even though stat IDs match.
		first = root / "Original.ll"
		second = root / "Other.ll"
		first.write_text("; distinct names")
		os.link(first, second)
		main.write_text('&include "Original.ll"\n&include "Other.ll"\n' + body)
		build_rule()
		if any(word(path) not in deps.read_text() for path in (first, second)):
			# Deduplication is by resolved filename, never inode alone.
			sys.exit("native_depfile: lost hard-link spelling")
		if (root / "MAIN.XLLS").exists():
			# An actual definition detects duplicate expansion as well as duplicate rules.
			first.write_text(body)
			main.write_text('&include "ORIGINAL.LL"\n&include "Original.ll"\n')
			build_rule("MAIN.XLLS")
			if deps.read_text().splitlines()[0] != f"{word(output.name, True)}: {word(main)} {word(first)}":
				# Use the stored directory entries rather than the supplied case.
				sys.exit("native_depfile: case aliases changed the canonical graph")
		main.write_text(body)
		build_rule()

		def reject(code, target=output, dep=deps, *extra):
			"""Compare bytes and timestamps to detect replacement as well as truncation."""
			def snapshot():
				"""Include any leaked staging files in the tree comparison."""
				return {p: (p.read_bytes(), p.stat().st_mtime_ns) if p.is_file() else None
					for p in root.rglob("*")}
			before = snapshot()
			if not extra:
				# The JSON report option belongs to the native command alone.
				python = python_build(entry, "-o", target, "--depfile", dep)
				if not python.returncode or not python.stderr or python.stdout or snapshot() != before:
					# Python must preserve both public names and remove all temporary files.
					sys.exit(f"native_depfile: Python failed preservation for {code!r}: {python}")
			result = run("build", entry, "--emit=bc", "-o", target, "--depfile", dep, *extra)
			if result.returncode != 1 or code not in result.stderr or snapshot() != before:
				# Neither failure nor rollback can leave a newly published rule behind.
				sys.exit(f"native_depfile: expected preserved outputs for {code!r}: {result}")

		main.write_text('&include "missing"\n')
		reject(b"unreadable_source")
		main.write_text("invalid IR\n")
		reject(b"llvm_rejected_ir")
		main.write_text(body)
		# A final rename over a directory symlink would cut off the whole subtree.
		main.write_text('&include "jump/../left.xlls"\n' + body)
		left.write_text("; nested")
		reject(b"invalid_depfile_path", output, root / "jump")
		reject(b"invalid_depfile_path", root / "jump", deps)
		main.write_text(body)
		reject(b"invalid_depfile_path", output, entry)
		reject(b"invalid_depfile_path", output, "./" + output.name)
		reject(b"invalid_depfile_path", output, deps, "--report", deps)
		reject(b"depfile_write_failed", output, root / "absent/graph.d")
		reject(b"depfile_write_failed", output, sub)
		for name in ("bad\nname", "tab\tname", "trailing "):
			# Make cannot represent these names reliably in a target position.
			reject(b"invalid_depfile_name", name)
		for name in ("tab\tname", "trailing "):
			# The final prerequisite and its empty rule must agree on every byte.
			(root / name).write_text("; invalid Make name")
			main.write_text(f'&include "{name}"\n' + body)
			reject(b"invalid_depfile_name")
		main.write_text(body)
		# Renaming regular bitcode over a directory fails after publishing the rule.
		reject(b"output_publish_failed", sub, deps)
		reject(b"output_publish_failed", sub, root / "new.d")
		(root / "dangling").symlink_to("new.bc")
		reject(b"invalid_depfile_path", root / "new.bc", root / "dangling")
		for args in (["check", main, "--depfile", deps], ["build", main, "-o", output, "--depfile"],
				["build", main, "-o", output, "--depfile", deps, "--depfile", deps]):
			# Option errors precede all input and output activity.
			if run(*args).returncode != 2:
				# Only build with a single complete destination pair is supported.
				sys.exit(f"native_depfile: accepted invalid arguments: {args}")


def native_driver():
	"""Check output planning separately from actual verified bitcode publication."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="driver ") as folder:
		base = Path(folder).resolve()
		sub = base / "source.dir"
		sub.mkdir()
		source = sub / "answer.v1.xlls"
		good = b"define i32 @main() { ret i32 42 }\n"
		source.write_bytes(good)
		report = base / "report.json"
		missing = str(base / "missing clang")
		sdk = str(base / "host sdk")

		def run(*args, status=0, **env):
			"""Use a fresh report marker to distinguish usage errors from failed plans."""
			report.write_bytes(b"old")
			config = {**os.environ, "CLANG": missing, "SDKROOT": sdk, **env}
			result = subprocess.run([driver, "build", "--report", report, *args], cwd=base,
				env=config, capture_output=True, timeout=15)
			if result.returncode != status or result.stdout or bool(result.stderr) != bool(status):
				# Both usage and stage diagnostics belong exclusively on stderr.
				sys.exit(f"native_driver: unexpected outcome: {result}")
			if status == 2:
				# Invalid options cannot authorize sidecar publication.
				if report.read_bytes() != b"old":
					# A stale report is preferable to overwriting an unvalidated path.
					sys.exit(f"native_driver: usage touched report: {args}")
				return result.stderr
			doc = json.loads(report.read_bytes())
			if doc["source"] != str(source) or doc["success"] != (status == 0):
				# Option order must not leak into source identification.
				sys.exit(f"native_driver: wrong source or success: {doc}")
			return doc

		def verified(path, *args):
			"""Check real assembly under an unavailable Clang override."""
			doc = run(*args)
			tool, = doc["invocations"]
			if (doc["output"] != path or doc["emit"] != "bc" or doc["optimization"] != "O0"
					or tool["stage"] != "assemble" or tool["exit_code"] or Path(tool["argv"][0]).name != "llvm-as"
					or not (base / path).read_bytes().startswith(b"BC")):
				# The direct path must record only the actual assembler invocation.
				sys.exit(f"native_driver: wrong direct route: {doc}")

		verified("answer.v1.bc", "--emit=bc", source, "--depfile", "module.d")
		if not (base / "module.d").read_bytes().startswith(b"answer.v1.bc: ") or (sub / "answer.v1.bc").exists():
			# The derived basename belongs in the command directory and in the Make target.
			sys.exit("native_driver: derived output or dependency target is misplaced")
		verified("named.o", "-o", "named.o", "-O0", source, "--emit", "bc")
		verified("result.custom", source, "--emit=bc", "-o", "result.custom")
		verified("literal.bc", "-O0", source, "-o", "literal.bc")
		verified("--stats", source, "-o", "--stats", "--emit=bc")

		doc = run(source, status=1)
		if (doc["output"] != "answer.v1" or doc["emit"] != "exe" or doc["failed_stage"] != "codegen"
				or [t["stage"] for t in doc["invocations"]] != ["assemble", "codegen"]
				or doc["diagnostics"][0]["data"]["executable"] != missing or (base / "answer.v1").exists()):
			# Default executable planning must stop before linking if Clang cannot run.
			sys.exit(f"native_driver: wrong default build: {doc}")
		for args, code in ((["-o", "bad.bin"], b"unknown_output_suffix"),
				(["--link-input"], b"invalid_link_input"), (["--link-input", ""], b"invalid_link_input"),
				(["--link-input", "--report"], b"invalid_link_input"), (["--link-input", "@args"], b"invalid_link_input"),
				(["-L"], b"invalid_link_option"), (["-l"], b"invalid_link_option"),
				(["--emit=bc", "-lfoo"], b"unexpected_link_input"), (["--emit=so"], b"invalid_emit"),
				(["--emit="], b"invalid_emit"), (["--emit", "bc", "--emit=ll"], b"invalid_emit"),
				(["-O4"], b"invalid_optimization"), (["-Os", "-Oz"], b"invalid_optimization"),
				(["--target=other"], b"unknown_option"), (["-o", ""], b"invalid_output_path"),
				(["-o", "a.bc", "-o", "b.bc"], b"invalid_output_count")):
			# Invalid arguments take precedence over a nonexistent source.
			if code not in run("absent", *args, status=2):
				# Pin the correction to the rejected part of the command.
				sys.exit(f"native_driver: wrong usage error: {args}")

		(base / "answer.v1.bc").write_bytes(b"original")
		source.write_bytes(b"invalid IR\n")
		doc = run(source, "--emit=bc", status=1)
		tool, = doc["invocations"]
		if (tool["stage"] != "assemble" or not tool["exit_code"] or doc["failed_stage"] != "assemble"
				or (base / "answer.v1.bc").read_bytes() != b"original" or list(base.glob(".xllc-*"))):
			# A real failed tool must leave both the default output and directory intact.
			sys.exit(f"native_driver: failed publication: {doc}")
		source.write_bytes(good)
		(base / "link.bc").symlink_to(sub)
		doc = run(source, "-o", "link.bc", status=1)
		if doc["invocations"] or not (base / "link.bc").is_symlink():
			# Replacing a directory symlink could hide the input directory.
			sys.exit(f"native_driver: unsafe directory replacement: {doc}")
		source.write_text('&include "../answer.v1.bc"\n')
		(base / "answer.v1.bc").write_bytes(good)
		doc = run("--emit=bc", source, status=1)
		if (doc["diagnostics"][0]["code"] != "output_is_source" or doc["invocations"]
				or (base / "answer.v1.bc").read_bytes() != good):
			# Inference must not bypass the complete input inventory.
			sys.exit(f"native_driver: lost an included input: {doc}")


def native_workspace():
	"""Check private staging, concurrent retention, rollback and bounded cleanup."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="workspace ") as folder:
		base = Path(folder).resolve()
		src = base / "source.xlls"
		outdir = base / "output dir"
		outdir.mkdir()
		output = outdir / "same.bc"
		deps = base / "same.d"
		report = base / "report.json"
		src.write_bytes(b'define i32 @main() { &ret 42 }\n; exact tail')
		expanded = subprocess.check_output([driver, "expand", src])
		args = [driver, "build", src, "-o", output]
		prefix = b"xllc: saved temporaries in "
		seen = set()

		def retained(stderr):
			"""Resolve the single announced path and verify private sibling ownership."""
			paths = [line[len(prefix):] for line in stderr.splitlines() if line.startswith(prefix)]
			if len(paths) != 1:
				# Every saved operation must identify exactly one directory.
				sys.exit(f"native_workspace: missing or duplicate notice: {stderr!r}")
			path = base / os.fsdecode(paths[0])
			if (path.parent != outdir or path in seen or not path.is_dir() or path.is_symlink()
					or path.stat().st_mode & 0o077):
				# Distinct requests may target the same output but never share scratch state.
				sys.exit(f"native_workspace: unsafe or reused workspace: {path}")
			seen.add(path)
			return path

		# Concurrent saves publish complete identical modules to one destination.
		children = [subprocess.Popen([*args, "--save-temps"], cwd=base,
			stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(6)]
		for child in children:
			# Check each child's own notice and exact expansion independently.
			stdout, stderr = child.communicate(timeout=30)
			path = retained(stderr)
			if (child.returncode or stdout or set(path.iterdir()) != {path / "expanded.ll", path / "build.json", path / "assemble.stderr"}
					or (path / "expanded.ll").read_bytes() != expanded):
				# Each save keeps its own report and stderr without duplicating published bitcode.
				sys.exit(f"native_workspace: concurrent build failed: {stderr!r}")
		subprocess.run([llvm / "llvm-dis", output, "-o", os.devnull], check=True)

		def saved(*extra, status=0, target=output, **env):
			"""Compare explicit report paths with actual retained filesystem entries."""
			result = subprocess.run([driver, "build", "--save-temps", src, "-o", target, "--report", report, *extra],
				cwd=base, env={**os.environ, **env}, capture_output=True, timeout=20)
			if result.returncode != status or result.stdout:
				# Preserve both the tool diagnosis and workspace notice on failure.
				sys.exit(f"native_workspace: wrong outcome: {result}")
			path = retained(result.stderr)
			doc = json.loads(report.read_bytes())
			artifacts = {key: base / value for key, value in doc["artifacts"].items()}
			retained_files = {path / "build.json", *(base / item["stderr"] for item in doc["invocations"])}
			if (base / doc["workspace"] != path or doc["success"] != (status == 0)
					or (path / "build.json").read_bytes() != report.read_bytes()
					or any(not p.is_file() for p in artifacts.values())
					or set(path.iterdir()) != retained_files | {p for p in artifacts.values() if p.parent == path}):
				# Never advertise prospective files or consumed intermediate names.
				sys.exit(f"native_workspace: stale artifact paths: {doc}")
			return path, artifacts, doc

		path, artifacts, doc = saved("--depfile", deps)
		if (artifacts != {"expanded": path / "expanded.ll", "assembled": output}
				or any(p.stat().st_mode & 0o077 for p in artifacts.values())
				or artifacts["expanded"].read_bytes() != expanded or [t["stage"] for t in doc["invocations"]] != ["assemble"]
				or not deps.read_bytes() or b".xllc-" in deps.read_bytes()):
			# The final rename consumes assembled.bc and the Make rule names only public paths.
			sys.exit(f"native_workspace: wrong successful publication: {doc}")
		old = output.read_bytes()
		deps.write_bytes(b"old dependency rule")
		# An unwritable descriptor 2 must fail before either public name changes.
		output.write_bytes(b"prior bitcode")
		with src.open("rb") as stream:
			result = subprocess.run([*args, "--save-temps", "--report", report, "--depfile", deps],
				cwd=base, stdout=subprocess.PIPE, stderr=stream, timeout=20)
		doc = json.loads(report.read_bytes())
		path = base / doc["workspace"]
		if (result.returncode != 1 or result.stdout or doc["success"] or doc["failed_stage"] != "workspace"
				or doc["diagnostics"][0]["code"] != "workspace_notice_failed" or doc["invocations"]
				or doc["artifacts"] or path in seen or set(path.iterdir()) != {path / "build.json"} or output.read_bytes() != b"prior bitcode"
				or deps.read_bytes() != b"old dependency rule"):
			# The explicit report is the only available diagnostic channel.
			sys.exit(f"native_workspace: published despite failed notice: {doc}")
		seen.add(path)
		output.write_bytes(old)
		blocked = outdir / "blocked.bc"
		blocked.mkdir()
		path, artifacts, doc = saved("--depfile", deps, status=1, target=blocked)
		if (doc["failed_stage"] != "publish" or not blocked.is_dir() or deps.read_bytes() != b"old dependency rule"
				or artifacts["assembled"] != path / "assembled.bc" or artifacts["assembled"].read_bytes() != old):
			# Roll back the old rule and keep the verified bitcode for diagnosis.
			sys.exit(f"native_workspace: lost completed artifact: {doc}")

		tool = base / "llvm-as"
		tool.write_text("""#!/bin/sh
# Leave observable partial bytes before reporting the assembler failure.
cat >/dev/null
printf partial
printf 'staged then failed\\n' >&2
exit 1
""")
		tool.chmod(0o755)
		path, artifacts, doc = saved("--depfile", deps, status=1, LLVM_BIN=str(base))
		if (doc["failed_stage"] != "assemble" or artifacts["assembled"] != path / "assembled.bc.partial"
				or artifacts["assembled"].read_bytes() != b"partial" or artifacts["expanded"].read_bytes() != expanded
				or output.read_bytes() != old or deps.read_bytes() != b"old dependency rule"):
			# A tool error cannot promote partial output or disturb a prior pair.
			sys.exit(f"native_workspace: wrong partial state: {doc}")

		# Use an isolated output directory so the fake tool can identify its workspace.
		isolated = base / "isolated"
		isolated.mkdir()
		target = isolated / "answer.bc"
		target.write_bytes(b"prior")
		tool.write_text("""#!/bin/sh
set -eu
# Model an otherwise successful tool leaving an unowned nested entry.
cat >/dev/null
set -- "$OUTDIR"/.xllc-*
test "$#" = 1
mkdir "$1/extra"
printf sentinel >"$1/extra/unknown"
printf complete
""")
		result = subprocess.run([driver, "build", src, "-o", target, "--depfile", deps], cwd=base,
			env={**os.environ, "LLVM_BIN": str(base), "OUTDIR": str(isolated)}, capture_output=True, timeout=20)
		left, = isolated.glob(".xllc-*")
		if (result.returncode != 1 or b"output_cleanup_failed" not in result.stderr or os.fsencode(left) not in result.stderr
				or target.read_bytes() != b"prior" or deps.read_bytes() != b"old dependency rule"
				or set(left.iterdir()) != {left / "extra"} or (left / "extra/unknown").read_bytes() != b"sentinel"):
			# Never recurse into foreign names, and fail before publication.
			sys.exit(f"native_workspace: unsafe cleanup: {result}")

		occupied = base / "occupied"
		occupied.mkdir()
		target = occupied / "answer.bc"
		target.write_bytes(b"prior")
		tool.write_text("""#!/bin/sh
set -eu
# An untracked file already occupies the planned complete name.
set -- "$OUTDIR"/.xllc-*
test "$#" = 1
printf sentinel >"$1/assembled.bc"
exec "$REAL_AS" -o -
""")
		result = subprocess.run([driver, "build", src, "-o", target, "--depfile", deps], cwd=base,
			env={**os.environ, "LLVM_BIN": str(base), "OUTDIR": str(occupied),
				"REAL_AS": str(Path(shutil.which(str(llvm / "llvm-as"))).absolute())}, capture_output=True, timeout=20)
		left, = occupied.glob(".xllc-*")
		if (result.returncode != 1 or b"output_publish_failed" not in result.stderr or os.fsencode(left) not in result.stderr
				or target.read_bytes() != b"prior" or deps.read_bytes() != b"old dependency rule"
				or set(left.iterdir()) != {left / "assembled.bc"} or (left / "assembled.bc").read_bytes() != b"sentinel"):
			# Promotion may only claim an absent name, even if the spelling is predictable.
			sys.exit(f"native_workspace: replaced unexpected entry: {result}")

		src.write_bytes(b'define i32 @main() { &ret ~missing }\n')
		path, artifacts, doc = saved(status=1)
		if artifacts or doc["invocations"] or doc["failed_stage"] != "expand":
			# A partial module must never become expanded.ll.
			sys.exit(f"native_workspace: partial expansion escaped: {doc}")
		src.rename(base / "away")
		path, artifacts, doc = saved(status=1)
		if artifacts or doc["invocations"] or doc["failed_stage"] != "load" or output.read_bytes() != old:
			# A retained directory is useful even before the first tool runs.
			sys.exit(f"native_workspace: unexpected early failure: {doc}")
		for bad in ([*args, "--save-temps", "--save-temps"], [driver, "check", src, "--save-temps"]):
			# Neither invalid form may create another workspace.
			if subprocess.run(bad, capture_output=True).returncode != 2 or set(outdir.glob(".xllc-*")) != seen:
				# Usage validation must precede all filesystem activity.
				sys.exit(f"native_workspace: accepted invalid retention: {bad}")


def native_optimized():
	"""Verify target-aware LLVM emission and transactional failures at the Clang boundary."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="optimized ") as folder:
		base = Path(folder).resolve()
		src = base / "layout.xlls"
		src.write_text("""%Padded = &type { small: i8, big: i64 }
define i64 @size() {
	&ret &sizeof(%Padded)
}
define i32 @main() {
	%n = @size()
	&ret trunc i64 %n to i32
}
""")
		report = base / "report.json"
		missing = str(base / "missing clang")
		clang = base / "host clang"
		clang.symlink_to(Path(shutil.which(os.environ.get("CLANG") or str(llvm / "clang"))).absolute())
		sdk = subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip() if sys.platform == "darwin" else ""
		raw = subprocess.check_output([driver, "expand", src], cwd=base,
			env={**os.environ, "CLANG": missing, "LLVM_BIN": missing})
		if b"ptrtoint" not in raw or b"target datalayout" in raw:
			# Expansion must leave the padded size symbolic without consulting tools.
			sys.exit(f"native_optimized: target-specific expansion: {raw!r}")

		def emit(*args, tool=str(clang), status=0):
			"""Require a fresh, consistent report even for failed attempts."""
			report.write_bytes(b"")
			result = subprocess.run([driver, "build", src, "--report", report, *args], cwd=base,
				env={**os.environ, "CLANG": tool, "SDKROOT": sdk}, capture_output=True, timeout=20)
			if result.returncode != status or result.stdout or (status and not result.stderr):
				# Expose subprocess diagnostics on unexpected failures.
				sys.exit(f"native_optimized: unexpected result: {result}")
			doc = json.loads(report.read_bytes())
			if doc["success"] != (status == 0):
				# Report success follows publication, including all tool outcomes.
				sys.exit(f"native_optimized: incorrect status: {doc}")
			return doc

		direct = emit("-O0", "--emit=bc", tool=missing)
		verified = (base / "layout.bc").read_bytes()
		if [i["stage"] for i in direct["invocations"]] != ["assemble"]:
			# O0 bitcode must remain available without any Clang installation.
			sys.exit(f"native_optimized: indirect O0: {direct}")
		for suffix in ("ll", "bc"):
			# Reassemble text and disassemble binary to verify both output formats.
			for level in ("O0", "O1", "O2", "O3", "Os", "Oz"):
				# Direct bitcode was already tested with a missing host tool.
				if suffix == "bc" and level == "O0":
					# Only Clang-backed paths should have host layout.
					continue
				output = base / ("out." + suffix)
				doc = emit("-" + level, "-o", output)
				first, second = doc["invocations"]
				mode = "-S" if suffix == "ll" else "-c"
				argv = [str(clang), "-x", "ir", "-" + level, "-emit-llvm", mode, "-o", "-", "-"]
				if sdk:
					# Respect the Darwin SDK as one argument.
					argv.extend(["-isysroot", sdk])
				if (first["stage"] != "assemble" or second["stage"] != "optimize" or second["argv"] != argv
						or second["exit_code"] or second["stdin"] != "assembled_bitcode"
						or doc["optimization"] != level or doc["emit"] != suffix or list(base.glob(".xllc-*"))):
					# The final destination must never reach the host tool.
					sys.exit(f"native_optimized: wrong stages: {doc}")
				if suffix == "ll":
					# Execute the verified round trip through llvm-as.
					bc = base / "checked.bc"
					subprocess.run([llvm / "llvm-as", output, "-o", bc], check=True)
				else:
					# Clang emitted binary bitcode directly.
					bc = output
				ir = subprocess.check_output([llvm / "llvm-dis", bc, "-o", "-"])
				if (b"target datalayout" not in ir or b"target triple" not in ir
						or (level != "O0" and b"ret i64 16" not in ir)
						or subprocess.run([llvm / "lli", bc], timeout=15).returncode != 16):
					# Host padding puts the i64 at offset eight.
					sys.exit(f"native_optimized: wrong host layout: {ir!r}")

		doc = emit("--save-temps", "--emit=ll", "-o", "custom.bc", tool="")
		paths = {k: base / v for k, v in doc["artifacts"].items()}
		if (paths["expanded"].read_bytes() != raw or paths["assembled"].read_bytes() != verified
				or paths["optimized"] != base / "custom.bc" or b"target triple" not in paths["optimized"].read_bytes()
				or set(p.name for p in (base / doc["workspace"]).iterdir()) != {
					"expanded.ll", "assembled.bc", "build.json", "assemble.stderr", "optimize.stderr"}):
			# Publication consumes only the final artifact even with a misleading suffix.
			sys.exit(f"native_optimized: wrong intermediates: {doc}")

		output, deps = base / "old.bc", base / "old.d"
		output.write_bytes(b"original")
		deps.write_bytes(b"deps")
		args = ["-O2", "-o", output, "--depfile", deps]
		fake = base / "fake clang"
		for script, code in ((None, "clang_launch_failed"), ("kill -TERM $$", "clang_signaled"),
				("exit 0", "empty_clang_output"), ("printf partial; echo rejected >&2; exit 7", "clang_failed")):
			# Start with a missing executable, then exercise actual process failures.
			if script:
				# Consume the input before simulating an unsuccessful producer.
				fake.write_text("#!/bin/sh\ncat >/dev/null\n" + script + "\n")
				fake.chmod(0o700)
			doc = emit(*args, "--save-temps", tool=str(fake), status=1)
			paths = {k: base / v for k, v in doc["artifacts"].items()}
			if (doc["failed_stage"] != "optimize" or doc["diagnostics"][0]["code"] != code
					or [i["stage"] for i in doc["invocations"]] != ["assemble", "optimize"]
					or output.read_bytes() != b"original" or deps.read_bytes() != b"deps"
					or paths["assembled"].read_bytes() != verified or paths["optimized"].name != "optimized.bc.partial"):
				# Never publish failed tool output or its dependency rule.
				sys.exit(f"native_optimized: wrong failure state: {doc}")
			retained = base / doc["invocations"][1]["stderr"]
			if (retained != base / doc["workspace"] / "optimize.stderr"
					or retained.read_bytes() != (b"rejected\n" if code == "clang_failed" else b"")):
				# Empty captures still have a path. Launch metadata stays outside the stream.
				sys.exit(f"native_optimized: unexpected stderr bytes: {doc}")
			if code == "clang_failed":
				# Keep both partial bytes and the original tool message.
				if (paths["optimized"].read_bytes() != b"partial" or doc["invocations"][1]["exit_code"] != 7
						or "rejected" not in doc["diagnostics"][0]["message"]):
					# An ordinary rejection has an exit status, distinct from a signal.
					sys.exit(f"native_optimized: lost rejection: {doc}")
		before = set(base.glob(".xllc-*"))
		emit(*args, tool=str(fake), status=1)
		src.write_text("invalid IR\n")
		doc = emit(*args, tool=missing, status=1)
		if (doc["failed_stage"] != "assemble" or len(doc["invocations"]) != 1
				or set(base.glob(".xllc-*")) != before or output.read_bytes() != b"original" or deps.read_bytes() != b"deps"):
			# Failed assembly skips Clang and ordinary failures clean all private files.
			sys.exit(f"native_optimized: wrong short circuit or cleanup: {doc}")


def native_codegen():
	"""Link host assembly and objects externally and check the compiler's stage boundaries."""
	driver = (build / "xllc").resolve()
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	flags = shlex.split(os.environ.get("LDFLAGS", ""))
	with tempfile.TemporaryDirectory(dir=build, prefix="host code ") as folder:
		base = Path(folder).resolve()
		src = base / "layout.xlls"
		src.write_text("""; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0
%Padded = &type { small: i8, big: i64 }
; An internal helper should disappear when optimization folds the padded size.
define internal i64 @padded_size() {
	&ret &sizeof(%Padded)
}
; Expose the layout through the externally linked program's exit status.
define i32 @main() {
	%n = @padded_size()
	&ret trunc i64 %n to i32
}
""")
		raw = subprocess.check_output([driver, "expand", src])
		verified = base / "verified.bc"
		subprocess.run([driver, "build", src, "-o", verified], check=True)
		report = base / "report.json"
		deps = base / "layout.d"
		fake = base / "partial clang"
		fake.write_text("#!/bin/sh\ncat >/dev/null\nprintf partial\necho failed >&2\nexit 9\n")
		fake.chmod(0o700)

		def generate(*args, tool=clang[0], status=0):
			"""Compare measured codegen against the actual invocation on both outcomes."""
			report.write_bytes(b"")
			result = subprocess.run([driver, "build", src, "--stats", "--report", report, "--depfile", deps, *args],
				cwd=base, env={**os.environ, "CLANG": tool}, capture_output=True, timeout=20)
			if result.returncode != status or result.stdout:
				# Keep the entire tool diagnostic available for unexpected failures.
				sys.exit(f"native_codegen: unexpected result: {result}")
			doc = json.loads(report.read_bytes())
			times = doc["stats"]["timing_ns"]
			first, second = doc["invocations"]
			if (doc["success"] != (status == 0) or first["stage"] != "assemble" or first["exit_code"]
					or second["stage"] != "codegen" or second["stdin"] != "assembled_bitcode"
					or times["codegen"] != second["duration_ns"] or b"  codegen:" not in result.stderr
					or "optimize" in times or "link" in times or ("publish" in times) != (status == 0)):
				# Optimization belongs to the single compilation and linking is external.
				sys.exit(f"native_codegen: wrong timing or stages: {doc}")
			return doc, second

		for kind, suffix, key, mode in (("asm", "s", "assembly", "-S"), ("obj", "o", "object", "-c")):
			# Default names exercise explicit output selection at O0.
			target = base / ("layout." + suffix)
			existing = set(base.glob(".xllc-*"))
			doc, tool = generate("--emit=" + kind)
			if (base / doc["output"] != target or not target.stat().st_size or "-O0" not in tool["argv"]
					or set(base.glob(".xllc-*")) != existing):
				# Unsaved builds remove the verified intermediate before publication.
				sys.exit(f"native_codegen: default output: {doc}")
			if kind == "asm" and b"padded_size" not in target.read_bytes():
				# Establish that the helper really was emitted without optimization.
				sys.exit("native_codegen: missing unoptimized helper")
			doc, tool = generate("-O2", "-o", target, "--save-temps")
			paths = {k: base / v for k, v in doc["artifacts"].items()}
			if (doc["emit"] != kind or tool["argv"][:8] != [clang[0], "-x", "ir", "-O2", mode, "-o", "-", "-"]
					or tool["stdout"] != "staged_" + key or tool["exit_code"] or paths[key] != target
					or paths["expanded"].read_bytes() != raw or paths["assembled"].read_bytes() != verified.read_bytes()
					or set(p.name for p in (base / doc["workspace"]).iterdir()) != {
						"expanded.ll", "assembled.bc", "build.json", "assemble.stderr", "codegen.stderr"}):
				# Codegen retains verified inputs and publishes only the host artifact.
				sys.exit(f"native_codegen: wrong codegen route: {doc}")
			if kind == "asm" and b"padded_size" in target.read_bytes():
				# The internal constant helper should be folded away at O2.
				sys.exit("native_codegen: unoptimized assembly")
			app = base / ("program-" + suffix)
			subprocess.run([*clang, *flags, target, "-o", app], check=True, timeout=30)
			if subprocess.run([app], timeout=10).returncode != 16:
				# Both native formats must respect the alignment of the i64 field.
				sys.exit(f"native_codegen: wrong padded layout for {kind}")
			original = target.read_bytes()
			deps.write_bytes(b"old dependency")
			before = set(base.glob(".xllc-*"))
			doc, tool = generate("-Os", "-o", target, tool=str(base / "missing"), status=1)
			if (doc["diagnostics"][0]["code"] != "clang_launch_failed" or set(base.glob(".xllc-*")) != before
					or target.read_bytes() != original or deps.read_bytes() != b"old dependency"):
				# Failed launch cannot affect either public file or leak the private directory.
				sys.exit(f"native_codegen: unsafe launch failure: {doc}")
			doc, tool = generate("-Oz", "-o", target, "--save-temps", tool=str(fake), status=1)
			paths = {k: base / v for k, v in doc["artifacts"].items()}
			if (doc["failed_stage"] != "codegen" or doc["diagnostics"][0]["data"]["stage"] != "codegen"
					or tool["exit_code"] != 9 or paths[key].name != "compiled." + suffix + ".partial"
					or paths[key].read_bytes() != b"partial" or paths["assembled"].read_bytes() != verified.read_bytes()
					or target.read_bytes() != original or deps.read_bytes() != b"old dependency"):
				# Retention must expose the failed producer's bytes without publishing them.
				sys.exit(f"native_codegen: unsafe partial output: {doc}")


def native_catalogue_report():
	"""Compare catalogue snapshots, explicit link inputs and Make prerequisites across products."""
	driver = (build / "xllc").resolve()
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	env = dict(os.environ, CLANG=clang[0])
	if sys.platform == "darwin":
		# Use the same host SDK for the C helper and executable.
		env["SDKROOT"] = env.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
	with tempfile.TemporaryDirectory(dir=build, prefix="catalogue report ") as folder:
		root = Path(folder).resolve()
		parts = root / "parts"
		parts.mkdir()
		main = root / "main.xlls"
		idle = root / "idle.xlls"
		api = root / "api.xlls"
		part = parts / "api-part.xlls"
		leaf = parts / "function.ll"
		archive = parts / "lib example.a"
		report = root / "report.json"
		deps = root / "graph.d"
		output = root / "product"
		main.write_text('&include "parts/function.ll"\n&import "idle.xlls" as idle\n'
			'&import "api.xlls" as other\n&import "./api.xlls" as lib\n'
			'@cb = global ptr lib::@run\ndefine i32 @main() {\n  &ret lib::@run()\n}\n')
		idle.write_text('declare void @idle()\n')
		api.write_text('&include "parts/api-part.xlls"\n&export @external_value as @run\n')
		part.write_text('&include "function.ll"\n')
		leaf.write_text('declare i32 @external_value()\n')
		paths = [main, leaf, idle, api, part]

		def invoke(command, *args, status=0):
			"""Require a fresh machine report even when an input disappears."""
			report.write_bytes(b"")
			result = subprocess.run([driver, command, "--report", report, main, *args], cwd=root,
				env=env, capture_output=True, timeout=30)
			if result.returncode != status:
				# Surface the host tool diagnostic on unexpected build failures.
				sys.exit(f"native_catalogue_report: {result}")
			return json.loads(report.read_bytes(), object_pairs_hook=unique), result.stdout

		doc, raw = invoke("inspect", "--json")
		view = json.loads(raw, object_pairs_hook=unique)
		items = doc["inputs"]
		if (view["sources"] != list(map(str, paths)) or [item["path"] for item in items] != view["sources"]
				or [item["source"] for item in items] != list(range(len(paths)))
				or [item.get("catalogue", False) for item in items] != [False, True, True, True, True]
				or selected(main.read_bytes(), items[1]["include_site"]) != '&include "parts/function.ll"'):
			# Shared ordinary sources retain their original inclusion and acquire the catalogue role.
			sys.exit(f"native_catalogue_report: wrong inventory {items}")

		def inventory(data, linked=False):
			"""Distinguish canonical source snapshots from consumed link files."""
			if (not data["sources_complete"] or data["inputs"] != items or data["version"] != 2 or "link_requirements" in data
					or data.get("link_inputs") != ([str(archive)] if linked else None)):
				# The source inventory is independent of the executable link plan.
				sys.exit(f"native_catalogue_report: inconsistent product {data}")

		inventory(doc)
		for command in ("check", "expand"):
			# A front-end operation must work before the archive exists.
			inventory(invoke(command)[0])
		args = ("--depfile", deps, "-o", output.name, "--emit")
		explicit = ("--link-input", archive, "-lm", "--link-input", archive)
		for kind in ("bc", "obj", "exe"):
			# Only the executable needs a real implementation.
			if kind == "exe":
				# Create the explicit archive only when the executable needs it.
				obj = root / "value.o"
				subprocess.run([*clang, "-x", "c", "-c", "-", "-o", obj], input=b"int external_value(void) { return 42; }",
					env=env, check=True, timeout=20)
				subprocess.run([llvm / "llvm-ar", "rcs", archive, obj], check=True, timeout=15)
			options = explicit if kind == "exe" else ()
			inventory(invoke("build", *args, kind, *options)[0], kind == "exe")
			expected = [str(path).replace(" ", "\\ ") for path in paths + ([archive] if kind == "exe" else [])]
			if deps.read_text().splitlines()[0] != output.name + ": " + " ".join(expected):
				# Each canonical prerequisite appears once despite repeated arguments and aliases.
				sys.exit(f"native_catalogue_report: wrong {kind} rule {deps.read_text()}")
		before = output.read_bytes(), deps.read_bytes()
		leaf.write_text(leaf.read_text() + "; changed\n")
		# Force a distinct timestamp even on hosts with coarse filesystem clocks.
		future = output.stat().st_mtime + 10
		os.utime(leaf, (future, future))
		(root / "rules").write_text("include graph.d\nproduct:\n\t@echo rebuild\n")
		query = subprocess.run(["make", "-q", "-f", "rules", output.name], cwd=root,
			env=dict(env, MAKEFLAGS="", MFLAGS="", GNUMAKEFLAGS="", MAKEFILES=""), capture_output=True, timeout=15)
		if query.returncode != 1:
			# A fragment edit must invalidate the executable through the published rule.
			sys.exit(f"native_catalogue_report: expected stale product {query}")
		changed = invoke("check")[0]["inputs"][1]
		if changed["hash"] == items[1]["hash"] or changed["bytes"] != leaf.stat().st_size:
			# A shared fragment edit invalidates its single snapshot.
			sys.exit(f"native_catalogue_report: stale fragment {changed}")
		for missing in (idle, part, archive):
			# Failure at each phase must preserve both published files.
			saved = missing.read_bytes()
			missing.unlink()
			failed = invoke("build", *args, "exe", *explicit, status=1)[0]
			if missing == archive:
				# A diagnostic report must never create the missing implementation.
				result = subprocess.run([driver, "build", "--report", archive, main, *args, "exe", *explicit], cwd=root,
					env=env, capture_output=True, timeout=30)
				if result.returncode == 0 or archive.exists() or failed["diagnostics"][0]["code"] != "unreadable_link_input":
					# Resolution succeeded even though the archive was unavailable.
					sys.exit(f"native_catalogue_report: missing archive {result} {failed}")
			if (failed["sources_complete"] != (missing == archive) or (output.read_bytes(), deps.read_bytes()) != before
					or str(missing) in [item["path"] for item in failed["inputs"]]):
				# No unread path can appear as a successful snapshot.
				sys.exit(f"native_catalogue_report: failed publication {failed}")
			missing.write_bytes(saved)


def native_catalogue_link():
	"""Exercise explicit arguments and real archives through the executable driver."""
	driver = (build / "xllc").resolve()
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	env = dict(os.environ, CLANG=clang[0])
	if sys.platform == "darwin":
		# Use the host SDK selected by Make for both helper objects and executables.
		env["SDKROOT"] = env.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
	with tempfile.TemporaryDirectory(dir=build, prefix="catalogue link ") as folder:
		base = Path(folder).resolve()
		lib = base / "library dir"
		api = base / "bindings"
		nested = api / "parts"
		lib.mkdir()
		nested.mkdir(parents=True)
		main = base / "main.xlls"
		output = base / "app"
		report_path = base / "build.json"
		a = api / "a.xlls"
		b = api / "b.xlls"
		fragment = nested / "callback.xlls"
		archive = nested / "support code.a"
		shared = 'declare i32 @foo_open()\n&export @foo_open as @open\n'
		a.write_text(shared)
		b.write_text(shared)
		(api / "idle.xlls").write_text('declare void @idle()\n')
		for name, body in (("a1", "int foo_open(void) { return 42; }"), ("a2", "int tail(void) { return 41; }"),
				("b", "int extra(void) { return 0; }"), ("support", "int tail(void); int callback(void) { return tail() + 1; }")):
			# The support archive needs the named library to follow it in argv.
			obj = base / (name + ".o")
			subprocess.run([*clang, "-x", "c", "-c", "-", "-o", obj], input=body.encode(), env=env, check=True, timeout=20)
			# The explicit object is consumed directly by the link driver.
			if name == "b":
				continue
			dest = archive if name == "support" else lib / f"lib{name}.a"
			subprocess.run([llvm / "llvm-ar", "rcs", dest, obj], check=True, timeout=15)

		def invoke(*args, status=0):
			"""Parse a fresh report and verify publication agrees with process status."""
			report_path.write_bytes(b"")
			result = subprocess.run([driver, "build", "--report", report_path, main, *args], cwd=base,
				env=env, capture_output=True, timeout=30)
			if result.returncode != status or result.stdout:
				# Preserve host diagnostics when an executable cannot be produced.
				sys.exit(f"native_catalogue_link: unexpected build {result}")
			doc = json.loads(report_path.read_bytes())
			if doc["success"] != (status == 0):
				# The report must reflect the complete operation.
				sys.exit(f"native_catalogue_link: incorrect status {doc}")
			return doc

		def executable(*options):
			"""Compare literal driver arguments with the real link invocation."""
			doc = invoke("--emit", "exe", *options, "-o", output)
			compile_step, link_step = doc["invocations"][-2:]
			argv = link_step["argv"]
			expected = [arg for arg in options if arg != "--link-input"]
			# Provider order must never append or reorder explicit arguments.
			if (link_step["stage"] != "link" or argv[2:argv.index("-o")] != expected
					or any(arg in compile_step["argv"] for arg in expected)):
				sys.exit(f"native_catalogue_link: expected {expected} in {doc}")
			result = subprocess.run([output], capture_output=True, timeout=10)
			if result.returncode != 42 or result.stdout or result.stderr:
				# Verify the linked implementation through the indirect function pointer.
				sys.exit(f"native_catalogue_link: unexpected execution {result}")
			return doc

		callback = (
			'@cb = global ptr foo::@open\n@again = global ptr foo::@open\n'
			'define i32 @main() {\n  %fn = load ptr, ptr @cb\n  %n = call i32 %fn()\n  ret i32 %n\n}\n'
		)
		for order in ("aba", "ba"):
			# Repeated imports select one declaration regardless of registration order.
			registrations = "".join(f'&import "bindings/{key}.xlls" as foo\n' for key in order)
			main.write_text(callback + registrations + '&import "bindings/idle.xlls" as foo\n')
			ir = subprocess.run([driver, "expand", main], capture_output=True, check=True, timeout=15).stdout
			# Only the used physical declaration should appear.
			if ir.count(b"declare i32 @foo_open()") != 1 or b"@idle" in ir:
				sys.exit(f"native_catalogue_link: wrong activation {ir!r}")
			executable("-Llibrary dir", "-la1", "--link-input", "b.o", "-la1")

		a.write_text('&include "parts/callback.xlls"\n&export @callback as @open\n')
		fragment.write_text('declare i32 @callback()\n')
		main.write_text('&import "bindings/a.xlls" as foo\n' + callback)
		# Move the implementation without editing the catalogue or importing source.
		for path in (archive, lib / archive.name):
			# The second build consumes a working-directory-relative path with spaces.
			if path != archive:
				archive.rename(path)
			doc = executable("--link-input", str(path.relative_to(base)), "-Llibrary dir", "-la2", "-la2")
			# Only the explicit archive is a tracked file dependency.
			if doc["link_inputs"] != [str(path)]:
				sys.exit(f"native_catalogue_link: wrong dependency inventory {doc}")
		old = output.read_bytes()
		path.unlink()
		for command in ("inspect", "expand", "check"):
			# Non-linking commands never resolve implementation paths.
			subprocess.run([driver, command, main], cwd=base, env=env, capture_output=True, check=True, timeout=20)
		for product in ("bc", "obj"):
			# Neither an absent archive nor an unavailable library prevents compilation.
			doc = invoke("--emit", product, "-o", base / product)
			if "link_inputs" in doc or any(tool["stage"] == "link" for tool in doc["invocations"]):
				# Assembly and code generation stay independent of host linkage.
				sys.exit(f"native_catalogue_link: unexpected link {doc}")
		for directive in ('&link file "support code.a"', '&link "a2"'):
			# Both ordinary source and nested provider directives need migration help.
			for source in (fragment, main):
				original = source.read_text()
				source.write_text("; legacy build input\n" + directive + "\n" + original)
				doc = invoke("--emit", "exe", "-o", output, status=1)
				error, = doc["diagnostics"]
				# Reject before launching tools or overwriting the last executable.
				if (error["code"] != "retired_link" or error["location"]["path"] != str(source)
						or error["location"]["line"] != 2 or selected(source.read_bytes(), error["location"]) != directive
						or not all(flag in error["help"] for flag in ("-L", "-l", "--link-input"))
						or doc.get("invocations") or "link_requirements" in doc or output.read_bytes() != old):
					sys.exit(f"native_catalogue_link: incorrect migration diagnostic {doc}")
				source.write_text(original)


def native_link():
	"""Exercise ordered linking, executable publication and the explicit dependency inventory."""
	driver = (build / "xllc").resolve()
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	env = dict(os.environ, CLANG=clang[0])
	if sys.platform == "darwin":
		# Use the same host SDK as Make even when SDKROOT was not exported.
		env["SDKROOT"] = env.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
	with tempfile.TemporaryDirectory(dir=build, prefix="link ") as folder:
		base = Path(folder).resolve()
		lib = base / "library dir"
		lib.mkdir()
		src = base / "example.v1.xlls"
		src.write_text("""; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0
declare i32 @external_value()
; Call through an object, an explicit archive and a searched library in order.
define i32 @main() {
	&ret @external_value()
}
""")
		for name, body in (("entry", "int middle(void); int external_value(void) { return middle() + 1; }"),
				("middle", "int last(void); int middle(void) { return last() + 1; }"),
				("last", "int last(void) { return 40; }")):
			# Keep the C helpers independent of system headers.
			subprocess.run([*clang, "-x", "c", "-c", "-", "-o", base / (name + ".o")],
				input=body.encode(), env=env, check=True, timeout=20)
		for name, archive in (("middle", base / "middle.a"), ("last", lib / "libxllclast.a")):
			# A one-way symbol chain exercises both explicit and searched archives.
			subprocess.run([llvm / "llvm-ar", "rcs", archive, base / (name + ".o")], check=True, timeout=15)
		alias = base / "entry alias.o"
		alias.symlink_to("entry.o")
		report = base / "result.json"
		deps = base / "main.d"
		target = base / "example.v1"
		search = ["-Llibrary dir"] * 10
		options = ["--link-input", alias.name, "-L.", "--link-input", "middle.a", *search, "-lxllclast"]
		ordered = [alias.name, "-L.", "middle.a", *search, "-lxllclast"]

		def run(*args, status=0, **configuration):
			"""Require the report and process status to describe the same build."""
			report.write_bytes(b"")
			result = subprocess.run([driver, "build", "--report", report, "--stats", *args], cwd=base,
				env={**env, **configuration}, capture_output=True, timeout=30)
			if result.returncode != status or result.stdout:
				# Keep subprocess diagnostics for unexpected link failures.
				sys.exit(f"native_link: unexpected result: {result}")
			doc = json.loads(report.read_bytes())
			if doc["success"] != (status == 0):
				# Tool success alone does not establish publication.
				sys.exit(f"native_link: wrong status: {doc}")
			return doc

		def linked(doc):
			"""Check actual argv and disjoint timing for one complete tool pipeline."""
			tools = doc["invocations"]
			times = doc["stats"]["timing_ns"]
			if ([t["stage"] for t in tools] != ["assemble", "codegen", "link"] or "optimize" in times
					or any(times[t["stage"]] != t["duration_ns"] for t in tools)
					or tools[1]["stdout"] != "staged_object" or "-c" not in tools[1]["argv"]
					or any(a in tools[1]["argv"] for a in ordered)):
				# User libraries must never reach code generation.
				sys.exit(f"native_link: wrong process boundaries: {doc}")
			return tools[2]

		doc = run(*options[:2], src, "-O2", *options[2:], "--save-temps", "--depfile", deps)
		tool = linked(doc)
		paths = {k: base / v for k, v in doc["artifacts"].items()}
		workspace = base / doc["workspace"]
		argv = tool["argv"]
		if (doc["emit"] != "exe" or doc["output"] != target.name or tool["exit_code"]
				or base / argv[1] != paths["object"] or argv[2:2 + len(ordered)] != ordered
				or argv[2 + len(ordered)] != "-o" or base / argv[3 + len(ordered)] != workspace / "linked.partial"
				or paths["executable"] != target or not os.access(target, os.X_OK)
				or set(workspace.iterdir()) != {workspace / n for n in ("expanded.ll", "assembled.bc", "compiled.o",
					"build.json", "assemble.stderr", "codegen.stderr", "link.stderr")}
				or subprocess.run([target], timeout=10).returncode != 42):
			# Publication consumes only the linked artifact and keeps its executable mode.
			sys.exit(f"native_link: wrong saved pipeline: {doc}")
		rule = deps.read_text().splitlines()[0]
		if ([Path(item["path"]) for item in doc["inputs"]] != [src]
				or doc["link_inputs"] != [str(alias.resolve()), str(base / "middle.a")]
				or "entry.o" not in rule or "entry\\ alias.o" not in rule or "middle.a" not in rule or "xllclast" in rule):
			# Preserve explicit inputs and alias spellings without guessing library resolutions.
			sys.exit(f"native_link: wrong dependencies: {rule} {doc}")
		baseline = target.read_bytes(), deps.read_bytes()
		before = set(base.glob(".xllc-*"))
		doc = run(src, *options, "-lxllc_missing_177", "--depfile", deps, status=1)
		tool = linked(doc)
		if (doc["failed_stage"] != "link" or not tool["exit_code"] or "publish" in doc["stats"]["timing_ns"]
				or "xllc_missing_177" not in doc["diagnostics"][0]["message"] or set(base.glob(".xllc-*")) != before
				or (target.read_bytes(), deps.read_bytes()) != baseline or subprocess.run([target], timeout=10).returncode != 42):
			# A failed host link must leave the previous executable and dependency rule usable.
			sys.exit(f"native_link: unsafe missing library: {doc}")
		wrapper = base / "fake linker"
		wrapper.write_text("""#!/bin/sh
# Delegate code generation and simulate only the path-based link invocation.
if [ "$1" = "-x" ]; then exec "$REAL_CLANG" "$@"; fi
# With no user options the output path is the third linker argument.
printf partial > "$3"
exit "$LINK_STATUS"
""")
		wrapper.chmod(0o700)
		for code, expected in ((7, "clang_failed"), (0, "invalid_link_output")):
			# Even a successful process must leave a usable executable.
			doc = run(src, "--save-temps", "--depfile", deps, status=1,
				CLANG=str(wrapper), REAL_CLANG=clang[0], LINK_STATUS=str(code))
			partial = base / doc["artifacts"]["executable"]
			if (linked(doc)["exit_code"] != code or doc["diagnostics"][0]["code"] != expected
					or partial.name != "linked.partial" or partial.read_bytes() != b"partial"
					or not (base / doc["artifacts"]["object"]).is_file() or (target.read_bytes(), deps.read_bytes()) != baseline):
				# Saved partial output cannot replace the old program or dependency rule.
				sys.exit(f"native_link: unsafe incomplete executable: {doc}")
		before = set(base.glob(".xllc-*"))
		doc = run(src, "--link-input", "absent.o", status=1)
		if doc["invocations"] or doc["diagnostics"][0]["code"] != "unreadable_link_input":
			# Missing explicit inputs are detected before code generation.
			sys.exit(f"native_link: missing dependency: {doc}")
		original = alias.read_bytes()
		doc = run(src, *options, "--emit=exe", "-o", "entry.o", status=1)
		if doc["invocations"] or alias.read_bytes() != original or doc["diagnostics"][0]["code"] != "output_is_source":
			# A canonical alias of an explicit link input is protected.
			sys.exit(f"native_link: clobbered an input: {doc}")
		doc = run(src, *options, "--depfile", "entry.o", status=1)
		if doc["diagnostics"][0]["code"] != "invalid_depfile_path" or alias.read_bytes() != original:
			# Sidecars must protect path-only inputs even when linking succeeded.
			sys.exit(f"native_link: depfile overwrote link input: {doc}")
		doc = run(src, *options, "--emit=exe", "-o", "custom.bc")
		if (subprocess.run([base / "custom.bc"], timeout=10).returncode != 42 or set(base.glob(".xllc-*")) != before):
			# An explicit executable kind wins over a misleading suffix.
			sys.exit(f"native_link: failed explicit output: {doc}")
		doc = run(src, *options, "--save-temps", "-o", "blocked", "--depfile", "missing/dep", status=1)
		saved = base / doc["artifacts"]["executable"]
		if (linked(doc)["exit_code"] or saved.name != "linked" or not os.access(saved, os.X_OK)
				or (base / "blocked").exists() or subprocess.run([saved], timeout=10).returncode != 42):
			# A late dependency failure retains the completed executable privately.
			sys.exit(f"native_link: lost staged executable: {doc}")


def native_forward():
	"""Compare verbose stderr, reported argv and the arguments actually received by Clang."""
	driver = (build / "xllc").resolve()
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))[0]
	with tempfile.TemporaryDirectory(dir=build, prefix="forward ") as folder:
		base = Path(folder).resolve()
		src = base / "main.xlls"
		src.write_bytes(b"define i32 @main() { ret i32 42 }\n")
		out = base / "my program"
		report = base / "report.json"
		trace = base / "trace.jsonl"
		helper = base / "helper object.o"
		subprocess.run([clang, "-x", "c", "-c", "-", "-o", helper], input=b"int helper;", check=True)
		wrapper = base / 'record "clang"'
		wrapper.write_text("""#!/usr/bin/env python3
import json, os, sys
# Record each received argument before handing it to Clang unchanged.
with open(os.environ["TRACE"], "a") as log:
	print(json.dumps(sys.argv), file=log)
# Give tests a deterministic failure on the requested phase.
if "-DFAIL_COMPILE" in sys.argv or "-Lfail link" in sys.argv:
	print("forced failure", file=sys.stderr)
	sys.exit(8)
os.execvp(os.environ["REAL_CLANG"], [os.environ["REAL_CLANG"], *sys.argv[1:]])
""")
		wrapper.chmod(0o700)
		env = dict(os.environ, CLANG=str(wrapper), REAL_CLANG=clang, TRACE=str(trace))
		if sys.platform == "darwin":
			# The real driver still resolves the host startup files.
			env["SDKROOT"] = env.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()

		def invoke(*args, status=0):
			"""Demand one complete stderr record per attempted process before any diagnostics."""
			trace.write_text("")
			report.write_bytes(b"old")
			result = subprocess.run([driver, "build", "--verbose", "--report", report, *args], cwd=base,
				env=env, capture_output=True, timeout=30)
			if result.returncode != status or result.stdout:
				# Verbose output never occupies the command's stdout.
				sys.exit(f"native_forward: unexpected result: {result}")
			if status == 2:
				# Invalid argument vectors must stop before tool launch or report publication.
				if trace.read_bytes() or report.read_bytes() != b"old" or not result.stderr.startswith(b"xllc: error"):
					# No invocation line belongs to an unexecuted plan.
					sys.exit(f"native_forward: late rejection: {result}")
				return
			doc = json.loads(report.read_bytes())
			tools = doc["invocations"]
			lines = result.stderr.splitlines()
			seen = [json.loads(line) for line in trace.read_bytes().splitlines()]
			if ([json.loads(line) for line in lines[:len(tools)]] != [
					{"stage": t["stage"], "argv": t["argv"]} for t in tools]
					or seen != [t["argv"] for t in tools[1:]] or (not status and len(lines) != len(tools))):
				# A quoted value must round-trip with the same spelling and argv position.
				sys.exit(f"native_forward: argv mismatch: {seen!r} {tools!r} {lines!r}")
			return tools

		flags = ['-DNAME=one two', '-DQUOTE="a\\b"', '-DLINE=a\nb', '-DVALUE=$(touch injected)', '-DNAME=one two']
		compile_args = ["--clang-arg=" + value for value in flags]
		rpath = "-Wl,-rpath," + str(base / "runtime dir")
		link_args = ["-Lfirst dir", helper.name, "-Lsecond dir", rpath, "-Lfirst dir"]
		tools = invoke(compile_args[0], "--link-arg=" + link_args[0], "--link-input", helper.name, src, *compile_args[1:],
			"-Lsecond dir", "--link-arg=" + rpath, "--link-arg=" + link_args[0], "-o", out)
		if ([t["stage"] for t in tools] != ["assemble", "codegen", "link"] or tools[1]["argv"][-len(flags):] != flags
				or tools[2]["argv"][2:2 + len(link_args)] != link_args or any(a in tools[2]["argv"] for a in flags)
				or any(a in tools[1]["argv"] for a in link_args) or (base / "injected").exists()
				or subprocess.run([out], timeout=10).returncode != 42):
			# Interleaved options preserve phase-local order and never invoke a shell.
			sys.exit(f"native_forward: incorrect routing: {tools}")
		for suffix in ("ll", "bc"):
			# Both LLVM emission routes support compilation arguments.
			tools = invoke(src, "-O2", "-o", "optimized." + suffix, *compile_args)
			if len(tools) != 2 or tools[1]["stage"] != "optimize" or tools[1]["argv"][-len(flags):] != flags:
				# No link stage belongs to LLVM emission.
				sys.exit(f"native_forward: wrong LLVM arguments: {tools}")
		direct = invoke(src, "-o", "direct.bc")
		if len(direct) != 1 or direct[0]["stage"] != "assemble":
			# Verbosity alone cannot cause a Clang launch.
			sys.exit(f"native_forward: indirect O0: {direct}")
		original = out.read_bytes()
		for value, phase in (("--clang-arg=-DFAIL_COMPILE", "codegen"), ("--link-arg=-Lfail link", "link")):
			# The final invocation is precisely the one which failed.
			tools = invoke(src, value, "-o", out, status=1)
			if (tools[-1]["stage"] != phase or tools[-1]["exit_code"] != 8 or out.read_bytes() != original
					or list(base.glob(".xllc-*"))):
				# Preserve the old executable and remove incomplete output.
				sys.exit(f"native_forward: failed tool published output: {tools}")
		for prefix in ("--clang-arg=", "--link-arg="):
			# Reject both joined and separate driver-owned forms before any filesystem changes.
			for value in ("", "-", "--", "extra.o", "@opts", "-o", "-oescape", "--output=escape", "-c", "-S", "-E",
					"-x", "-xc", "-emit-llvm", "-O3", "-fsyntax-only", "-save-temps", "-Xclang", "-Xlinker",
					"-Wl,-o,escape", "-Wl,--output=escape", "-Wl,@opts", "-Wl,extra.o", "-Wl,-shared"):
				# Neither phase may redirect output, change the product or add untracked inputs.
				invoke(src, prefix + value, "-o", out, status=2)
		for args in (["--verbose"], ["--clang-arg", "-g"], ["--link-arg", "-s"],
				["--emit=bc", "--clang-arg=-g"], ["--emit=obj", "--link-arg=-s"]):
			# Missing equals signs, duplicate verbosity and unused phases are usage errors.
			invoke(src, *args, status=2)
		if out.read_bytes() != original or (base / "escape").exists():
			# Rejected output overrides cannot escape staging.
			sys.exit("native_forward: rejected arguments altered output")
		plain = subprocess.run([driver, "build", src, "--verbose", "-o", "plain.o"], cwd=base,
			env=env, capture_output=True, timeout=20)
		if (plain.returncode or plain.stdout
				or [json.loads(line)["stage"] for line in plain.stderr.splitlines()] != ["assemble", "codegen"]):
			# Rendering is independent of reports and timing.
			sys.exit(f"native_forward: no standalone verbose output: {plain}")
		with src.open("rb") as stream:
			unwritable = subprocess.run([driver, "build", src, "--verbose", "--report", report, "-o", out],
				cwd=base, env=env, stdout=subprocess.PIPE, stderr=stream, timeout=20)
		doc = json.loads(report.read_bytes())
		if (unwritable.returncode != 1 or unwritable.stdout or doc["invocations"] or out.read_bytes() != original
				or doc["diagnostics"][0]["code"] != "verbose_write_failed"):
			# A failed notice must stop before launch or publication.
			sys.exit(f"native_forward: unsafe verbose write failure: {doc}")
		quiet = subprocess.run([driver, "build", src, "--clang-arg=-g", "-o", "quiet.o"], cwd=base,
			env=env, capture_output=True, timeout=20)
		if quiet.returncode or quiet.stdout or quiet.stderr:
			# Forwarding without verbose keeps normal streams silent.
			sys.exit(f"native_forward: unexpected output: {quiet}")
		obj = base / "quiet.o"
		saved = obj.read_bytes()
		for value in ("--help", "-help", "--help-hidden", "-help-hidden", "--autocomplete=-O",
				"--version", "-dumpversion", "-print-target-triple", "-ccc-print-phases", "-module-file-info"):
			# Check both active phases. A non-linking build alone would reject all link options.
			invoke(src, "--clang-arg=" + value, "-o", obj, status=2)
			invoke(src, "--link-arg=" + value, "-o", out, status=2)
			if obj.read_bytes() != saved or out.read_bytes() != original:
				# A successful help action must never publish its text as an artifact.
				sys.exit(f"native_forward: informational action replaced output: {value}")


def native_saved_reports():
	"""Verify a single report snapshot and exact raw streams throughout the saved pipeline."""
	driver = (build / "xllc").resolve()
	clang = shutil.which(shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))[0])
	assembler = shutil.which(str(llvm / "llvm-as"))
	with tempfile.TemporaryDirectory(dir=build, prefix="saved reports ") as folder:
		base = Path(folder).resolve()
		src = base / "main.xlls"
		src.write_bytes(b"define i32 @main() { ret i32 42 }\n")
		env = dict(os.environ, LLVM_BIN=str(base), CLANG=str(base / "host clang"),
			REAL_AS=assembler, REAL_CLANG=clang)
		if sys.platform == "darwin":
			# The real host link still requires the installed SDK.
			env["SDKROOT"] = env.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
		wrapper = base / "llvm-as"
		wrapper.write_text(r"""#!/usr/bin/env python3
import os, subprocess, sys
from pathlib import Path
# Both wrappers emit a distinct raw marker even when their real tool is silent.
if Path(sys.argv[0]).name == "llvm-as":
	stage = "assemble"
elif "-emit-llvm" in sys.argv:
	# LLVM outputs share the optimize process.
	stage = "optimize"
elif "-x" in sys.argv:
	# The compilation consumes stdin while linking uses named files.
	stage = "codegen"
else:
	stage = "link"
os.write(2, stage.encode() + b"\x00\xff\r\n" + b"x" * 9000)
if stage == "assemble" and os.environ.get("OCCUPY"):
	# Simulate a tool creating an unexpected file in its own workspace.
	space, = Path("out").glob(".xllc-*")
	(space / os.environ["OCCUPY"]).write_bytes(b"untouched")
if stage == os.environ.get("FAIL_AT"):
	# A rejected link leaves its named partial file, other writers use stdout.
	if stage == "link":
		Path(sys.argv[sys.argv.index("-o") + 1]).write_bytes(b"partial")
	else:
		os.write(1, b"partial")
	sys.exit(9)
tool = os.environ["REAL_AS" if stage == "assemble" else "REAL_CLANG"]
# Suppress platform-specific driver warnings so the expected bytes are exact.
sys.exit(subprocess.run([tool, *sys.argv[1:]], stderr=subprocess.DEVNULL).returncode)
""")
		wrapper.chmod(0o700)
		(base / "host clang").symlink_to(wrapper)

		def run(label, suffix, *extra, status=0, **config):
			"""Use separate output directories and relative paths to expose ambiguous report bases."""
			cwd = base / label
			cwd.mkdir()
			(cwd / "out").mkdir()
			(cwd / "reports").mkdir()
			target = cwd / ("out/program" + suffix)
			target.write_bytes(b"old")
			(cwd / "out/dep").write_bytes(b"old rule")
			result = subprocess.run([driver, "build", "--save-temps", src, "-o", "out/" + target.name,
				"--depfile", "out/dep", *extra], cwd=cwd, env={**env, **config}, capture_output=True, timeout=30)
			if result.returncode != status or result.stdout:
				# Report failures must surface independently from the recorded build outcome.
				sys.exit(f"native_saved_reports: unexpected outcome: {result}")
			space, = (cwd / "out").glob(".xllc-*")
			saved = space / "build.json"
			external = cwd / "reports/result.json"
			if config.get("OCCUPY") == "build.json":
				# The explicit destination must still receive the complete report.
				if saved.read_bytes() != b"untouched":
					# Private publication must never replace a tool-created entry.
					sys.exit("native_saved_reports: replaced occupied build.json")
				raw = external.read_bytes()
			else:
				# Without an explicit path the workspace alone must hold the full report.
				raw = saved.read_bytes()
				if external.exists() and external.read_bytes() != raw:
					# Both destinations share byte-identical timings, diagnostics and paths.
					sys.exit("native_saved_reports: report bytes differ")
			doc = json.loads(raw)
			if (Path(doc["artifact_base"]) != cwd or cwd / doc["workspace"] != space
					or "total" not in doc["stats"]["timing_ns"] or (space / "stats.json").exists()
					or any(not (cwd / name).is_file() for name in doc["artifacts"].values())):
				# Even pre-launch failures identify all retained files and the common base.
				sys.exit(f"native_saved_reports: invalid inventory: {doc}")
			for tool in doc["invocations"]:
				# Stream contents must survive invalid UTF-8, NUL and capture-buffer boundaries.
				stage = tool["stage"]
				path = space / (stage + ".stderr")
				if config.get("OCCUPY") == path.name:
					# The tool's file is not a retained stream and must not be advertised.
					if tool["stderr"] != "captured" or path.read_bytes() != b"untouched":
						# Failed retention must preserve an unexpected entry.
						sys.exit(f"native_saved_reports: occupied stream: {doc}")
					continue
				if (cwd / tool["stderr"] != path or path.stat().st_mode & 0o077
						or path.read_bytes() != stage.encode() + b"\x00\xff\r\n" + b"x" * 9000):
					# JSON diagnostics can replace malformed bytes, raw files cannot.
					sys.exit(f"native_saved_reports: damaged {stage} stderr")
			if not doc["success"] and (target.read_bytes() != b"old" or (cwd / "out/dep").read_bytes() != b"old rule"):
				# A failed operation must preserve both previous public files.
				sys.exit(f"native_saved_reports: premature publication: {doc}")
			return doc, result.stderr, target, space

		doc, stderr, target, space = run("automatic", "")
		if (not doc["success"] or not doc["functions"] or not doc["sources_complete"] or b"xllc stats:" in stderr
				or [t["stage"] for t in doc["invocations"]] != ["assemble", "codegen", "link"]
				or subprocess.run([target], timeout=10).returncode != 42):
			# Saving alone must enable full statistics without human output or a duplicate sidecar.
			sys.exit(f"native_saved_reports: incomplete automatic report: {doc}")
		for stage, suffix, key in (("assemble", ".bc", "assembled"), ("optimize", ".ll", "optimized"),
				("codegen", ".o", "object"), ("link", "", "executable")):
			# Every attempted phase must retain raw stderr even on rejection.
			doc, _, _, space = run(stage, suffix, "--report", "reports/result.json", status=1, FAIL_AT=stage)
			partial = space.parent.parent / doc["artifacts"][key]
			if (doc["success"] or doc["failed_stage"] != stage or doc["invocations"][-1]["exit_code"] != 9
					or partial.suffix != ".partial" or partial.read_bytes() != b"partial"
					or not (space.parent.parent / "reports/result.json").is_file()):
				# A failed stage can never claim a completed or published output.
				sys.exit(f"native_saved_reports: wrong failed artifact: {doc}")
		doc, _, _, _ = run("occupied stream", ".bc", status=1, OCCUPY="assemble.stderr")
		if doc["success"] or doc["diagnostics"][0]["code"] != "stderr_write_failed" or doc["invocations"][0]["exit_code"]:
			# A driver I/O failure must preserve the successful child outcome.
			sys.exit(f"native_saved_reports: lost retention failure: {doc}")
		for label, dest, occupied in (("private", "reports/result.json", "build.json"), ("explicit", "reports", "")):
			# Either report writer may fail after a successful operation.
			doc, stderr, target, _ = run(label, ".bc", "--report", dest, status=1, OCCUPY=occupied)
			if not doc["success"] or b"report_write_failed" not in stderr or not target.read_bytes().startswith(b"BC"):
				# Report I/O cannot retroactively change the recorded build or undo publication.
				sys.exit(f"native_saved_reports: report failure changed operation: {doc}")
		src.unlink()
		doc, _, _, _ = run("load", ".bc", status=1)
		if doc["failed_stage"] != "load" or doc["invocations"] or doc["artifacts"] or doc["sources_complete"]:
			# An automatic report must also explain failure before expansion.
			sys.exit(f"native_saved_reports: missing load failure: {doc}")


def native_build():
	"""Check same-directory publication, preservation on failure and executable bitcode."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="native build ") as directory:
		root = Path(directory).resolve()
		source = root / "main.xlls"
		outputs = root / "output directory"
		outputs.mkdir()
		output = outputs / "answer module.bc"
		output.write_bytes(b"old output")
		valid = b"define i32 @main() {\n\t~answer: i32 = 42\n\t&ret ~answer\n}\n"

		def reject(code, *details, target=output, **env):
			"""A rejected build may neither alter existing files nor leave a sibling behind."""
			before = {p: p.read_bytes() if p.is_file() else None for p in root.rglob("*")}
			result = subprocess.run([driver, "build", source, "--emit=bc", "-o", target], cwd=root,
				env={**os.environ, **env}, capture_output=True, timeout=15)
			if result.returncode != 1 or result.stdout or not all(
					part in result.stderr for part in (b"error[" + code + b"]", *details)):
				# Tool stderr and mapped positions must survive pending-file cleanup.
				sys.exit(f"native_build: unexpected rejection: {result}")
			after = {p: p.read_bytes() if p.is_file() else None for p in root.rglob("*")}
			if before != after:
				# Compare the entire tree so staging in the wrong directory also fails.
				sys.exit(f"native_build: changed files after {code!r}: {before.keys()}, {after.keys()}")

		source.write_bytes(b"define i32 @main() {\n &ret ~missing\n}\n")
		reject(b"unknown_binding")
		source.write_bytes(b"; first\ninvalid IR\n")
		reject(b"llvm_rejected_ir", b"main.xlls:2:1:", b"invalid IR")
		source.write_bytes(valid)
		reject(b"output_open_failed", target=root / "missing" / "out.bc")
		reject(b"output_is_source", target=source)
		included = root / "included.xlls"
		included.write_bytes(valid)
		source.write_bytes(b'&include "included.xlls"\n')
		reject(b"output_is_source", target=included)
		source.write_bytes(valid)
		reject(b"llvm_launch_failed", LLVM_BIN=str(root))
		reject(b"llvm_launch_failed", target=outputs / "new.bc", LLVM_BIN=str(root))
		tool = root / "llvm-as"
		# Check the old entry while a partial write is visible only in its sibling.
		tool.write_text("""#!/bin/sh
set -eu
cat >/dev/null
printf partial
set -- "$OUTDIR"/.xllc-*/assembled.bc.partial
test "$#" = 1
test "$(cat "$1")" = partial
test "$(cat "$FINAL")" = 'old output'
printf 'staged then failed\\n' >&2
exit 1
""")
		tool.chmod(0o755)
		reject(b"llvm_rejected_ir", b"staged then failed", LLVM_BIN=str(root), OUTDIR=str(outputs), FINAL=str(output))
		# A directory containing the old artifact cannot be replaced by a file.
		reject(b"output_publish_failed", target=outputs)

		# The original open file must remain intact across a successful replacement.
		with output.open("rb") as old:
			result = subprocess.run([driver, "build", source, "-o", output], cwd=root, capture_output=True, timeout=15)
			if result.returncode or result.stdout or result.stderr or old.read() != b"old output" or set(outputs.iterdir()) != {output}:
				# Writing through the destination would also change the open descriptor.
				sys.exit(f"native_build: failed atomic replacement: {result}")
		ir = subprocess.run([llvm / "llvm-dis", output, "-o", "-"], capture_output=True, check=True).stdout
		if b"define i32 @main()" not in ir or b"alloca i32" not in ir:
			# Require verified expansion of the mutable declaration.
			sys.exit(f"native_build: unexpected module: {ir!r}")
		clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
		flags = shlex.split(os.environ.get("LDFLAGS", ""))
		program = root / "answer"
		subprocess.run([*clang, *flags, output, "-o", program], check=True)
		if subprocess.run([program], timeout=15).returncode != 42:
			# The linked executable must return the value stored by the initializer.
			sys.exit("native_build: wrong linked result")
		result = subprocess.run([driver, "build", source, "-o", "local.bc"], cwd=root, capture_output=True, timeout=15)
		if result.returncode or result.stdout or result.stderr or (root / "local.bc").read_bytes() != output.read_bytes():
			# A bare basename stages in the current directory and publishes identical bitcode.
			sys.exit(f"native_build: failed relative destination: {result}")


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


def native_header_inventory():
	"""Read every generated descriptor through the compiled slice in both stages."""
	headers = runpy.run_path("tools/bindings.py")["inventory"]()
	expected = b"".join(key.encode() + b"\0" + (build / path).read_bytes() + b"\0" for key, path in headers.items())
	for label, command in (("bootstrap", [sys.executable, bootstrap]), ("native", [build / "xllc"])):
		# Exercise the generated globals and actual embedded lengths, including empty headers.
		bc = build / f"header-inventory-{label}.bc"
		subprocess.run([*command, "build", "tests/native/header_inventory.xlls", "-o", bc], check=True, timeout=30)
		if subprocess.check_output([llvm / "lli", bc], timeout=15) != expected:
			# Truncation or a mismatched key must be visible even when the table assembled.
			sys.exit(f"native_header_inventory: {label} inventory differs from generated sources")


def binding_inventory():
	"""Exercise the Make generator without a prior compiler or generated files."""
	with tempfile.TemporaryDirectory(dir=build, prefix="headers ") as folder:
		root = Path(folder)
		args, env = source_build(root)
		output = root / "build"
		table = output / "bindings.xlls"
		skips = output / "bindings.skips"
		sources = root / "bindings"
		tool = [sys.executable, "-B", "tools/generate_bindings.py"]

		def generate(*options, status=0):
			"""Check Make query results separately from actual generation."""
			result = subprocess.run([*args, *options, "build/bindings.xlls"], cwd=root,
				env=env, capture_output=True, timeout=15)
			if result.returncode != status:
				# Keep generator diagnostics visible on a failed clean build.
				sys.exit(f"binding_inventory: {result}")

		generate()
		headers = runpy.run_path("tools/bindings.py")["inventory"](sources)
		select = runpy.run_path(bootstrap)["selected_ranges"]
		for host in ("linux", "darwin"):
			# Select both platforms from the same maintained inputs.
			subprocess.run([*tool, "--host", host], cwd=root, env=env, check=True)
			rows = re.findall(r'&s"([^"]+)", %Str &embed "([^"]+)"', table.read_text())
			if rows != [(key, path.relative_to(root).as_posix()) for key, path in headers.items()]:
				# Include nested keys and their actual paths in the ordering check.
				sys.exit(f"binding_inventory: unexpected entries {rows}")
			for key, path in headers.items():
				# Maintained headers use full-line comments and one declaration per line.
				data = path.read_bytes()
				active = b"".join(data[a:b] for a, b in select(data, path, host))
				expected = b"".join(line.strip() + b"\n" for line in active.splitlines()
					if line.strip() and not line.lstrip().startswith(b";"))
				if (output / path.relative_to(root)).read_bytes() != expected:
					# Compare the full payload, including final statement boundaries.
					sys.exit(f"binding_inventory: wrong {host} source for {key}")
			if ("F_GETPATH —" in skips.read_text()) != (host == "linux"):
				# Darwin defines the constant while Linux documents its replacement.
				sys.exit(f"binding_inventory: wrong skips for {host}")

		# Restore the host and verify a clean Make query and stable timestamps.
		generate()
		generate("-q")
		files = [table, skips, *(output / "bindings").rglob("*.xlls")]
		before = [path.stat().st_mtime_ns for path in files]
		subprocess.run(tool, cwd=root, env=env, check=True)
		if before != [path.stat().st_mtime_ns for path in files]:
			# Direct regeneration must also preserve every unchanged file.
			sys.exit("binding_inventory: unchanged inputs touched outputs")

		for old, new in (("stdio.xlls", "Stdio.xlls"), ("sys", "Sys")):
			# Case-insensitive lookups can hide missing or incorrectly cased directory entries.
			(sources / old).rename(sources / new)
			generate()
			expected = {file.relative_to(root) for file in sources.rglob("*.xlls")}
			actual = {file.relative_to(output) for file in (output / "bindings").rglob("*.xlls")}
			if actual != expected:
				# Check exact spellings immediately, before any second pass can repair the tree.
				sys.exit(f"binding_inventory: case-only rename lost {actual ^ expected}")
			for _ in range(2):
				# Queries must stay clean after just one generation.
				subprocess.run([*tool, "--check"], cwd=root, env=env, check=True)
			(sources / new).rename(sources / old)
			generate()
			generate("-q")

		extra = sources / "sys/quoted.xlls"
		payload = b'declare  void @"a;  \\22{;}"()\n@"multi  \n  line" = constant [2 x i8] c";}"\n'
		extra.write_bytes(b'\t; comment\r\n\n  ' + payload.replace(b'()\n', b'()  ; trailing\r\n\t') +
			'; @skip EXAMPLE — example reason\n'.encode())
		generate("-q", status=1)
		generate()
		asset = output / "bindings/sys/quoted.xlls"
		if asset.read_bytes() != payload or "sys/quoted.h: EXAMPLE — example reason" not in skips.read_text():
			# Embedded punctuation and multiline margins belong to the quoted token.
			sys.exit(f"binding_inventory: damaged literal or omission {asset.read_bytes()}")
		stamp = table.stat().st_mtime_ns
		extra.write_bytes(b"declare void @updated()")
		generate()
		if asset.read_bytes() != b"declare void @updated()\n" or table.stat().st_mtime_ns != stamp:
			# An edit to one payload does not change the globals.
			sys.exit("binding_inventory: unstable table or stale payload")
		moved = extra.rename(sources / "new.xlls")
		generate()
		if asset.exists() or '"new.h"' not in table.read_text() or '"sys/quoted.h"' in table.read_text():
			# A rename must retire the old path and its table row together.
			sys.exit("binding_inventory: stale renamed header")
		moved.unlink()
		generate()
		if (output / "bindings/new.xlls").exists() or '"new.h"' in table.read_text():
			# A deleted file cannot survive in the compiler's input graph.
			sys.exit("binding_inventory: stale deleted header")
		# Missing compacted output must be regenerated without touching the table.
		asset = output / "bindings/stdlib.xlls"
		asset.unlink()
		generate()
		generate("-q")
		# Change only the isolated generator to check Make's tool invalidation.
		script = root / "tools/generate_bindings.py"
		script.write_text(script.read_text().replace("Only the immutable slice", "Updated immutable slice"))
		generate("-q", status=1)
		generate()
		if "Updated immutable slice" not in table.read_text():
			# Source membership and mtimes alone cannot detect a generator change.
			sys.exit("binding_inventory: stale generator output")


def native_development():
	"""Verify the default source chain, incremental reuse and compiler selection."""
	with tempfile.TemporaryDirectory(dir=build, prefix="development ") as directory:
		root = Path(directory).resolve()
		args, env = source_build(root)
		# Use the actual runner and only the inputs needed for these filtered builds.
		(root / "tests/run").mkdir(parents=True)
		for path in ("tests/run.py", "tests/reproduction.py", "tests/run/plain.xlls"):
			# No prebuilt compiler or fixture output is copied.
			shutil.copyfile(path, root / path)
		# Keep the nested default independent of the outer test filter and compiler.
		for key in ("MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEOVERRIDES", "COMPILER", "TEST"):
			# The fixture supplies command-line settings explicitly below.
			env.pop(key, None)

		def make(*targets):
			"""Run from the isolated source tree and keep build failures actionable."""
			result = subprocess.run([*args, *targets], cwd=root, env=env, capture_output=True, timeout=120)
			if result.returncode:
				# Preserve Make and tool diagnostics in the enclosing harness.
				sys.exit(f"native_development: {result}")
			return result.stdout

		driver = root / "build/xllc"
		make("test", "TEST=plain", "COMPILER=bootstrap/xllc.py", "CLANG=false")
		if driver.exists():
			# An explicit bootstrap run must not require a linked compiler.
			sys.exit("native_development: bootstrap selection built the native driver")
		make("clean")
		(root / "tests/native").mkdir()
		for group in ("native_candidates", "native_visibility", "native_external_views"):
			# Each isolated filter must generate the loader inventory without linking xllc.
			path = Path("tests/native") / (group + ".xlls")
			shutil.copyfile(path, root / path)
			make("test", "TEST=" + group, "COMPILER=bootstrap/xllc.py", "CLANG=false")
			if driver.exists() or not (root / "build/bindings.xlls").is_file():
				# A prior filter must never supply a missing prerequisite.
				sys.exit(f"native_development: wrong bootstrap prerequisites for {group}")
			make("clean")
		# Both roots already exist before the first build, so only selection can invalidate it.
		alternate = root / "src/alternate root #1.xlls"
		shutil.copyfile(compiler_root, alternate)
		trace = root / "python.args"
		trace.write_text("")
		# Both native stages must select their provider independently of the caller.
		make("XLLC_BINDINGS_DIR=invalid")
		expected = ["bootstrap/xllc.py", "build", str(compiler_root), "-o", "build/stage-1/xllc.bc",
			"--depfile", "build/stage-1/xllc.d"]
		if trace.read_text().splitlines() != expected:
			# Only A may be built through Python.
			sys.exit("native_development: unexpected bootstrap translation")
		intermediate = root / "build/stage-1/xllc"
		stage2 = root / "build/stage-2/xllc"
		artifacts = (intermediate.with_suffix(".bc"), intermediate, stage2.with_suffix(".bc"),
			stage2, driver.with_suffix(".bc"), driver, root / "build/version.txt")
		make("verify")
		# A mismatch must fail verification without rebuilding the changed stage.
		stage2.with_suffix(".bc").write_bytes(b"mismatch")
		failed = subprocess.run([*args, "verify"], cwd=root, env=env, capture_output=True, timeout=15)
		if not failed.returncode or stage2.with_suffix(".bc").read_bytes() != b"mismatch":
			# Verification must leave the evidence available for inspection.
			sys.exit("native_development: verification hid a bitcode mismatch")
		stage2.with_suffix(".bc").unlink()
		make()
		make("verify")
		before = [path.stat().st_mtime_ns for path in artifacts]
		make()
		if before != [path.stat().st_mtime_ns for path in artifacts]:
			# Identical sources and settings must reuse all three generations.
			sys.exit("native_development: unchanged invocation rebuilt the compiler")
		# Query mode must see a clean build without touching a settings stamp.
		make("-q")
		make("test", "TEST=plain")
		if trace.read_text().splitlines() != expected + ["-B", "tests/run.py"]:
			# A shared fixture uses the final compiler, leaving only the runner itself to Python.
			sys.exit("native_development: shared test reran the translator")
		# Simulate a different cached host without overriding the running compiler.
		settings = root / "build/stage-1/settings"
		current = settings.read_text()
		settings.write_text(current.replace(os.uname().sysname + "|", "Other|", 1))
		probe = subprocess.run([*args, "-q"], cwd=root, env=env, timeout=15)
		if probe.returncode != 1:
			# A shared root path cannot establish that the saved platform still matches.
			sys.exit("native_development: stale host settings reused")
		# Preserve tool paths but simulate absolute graphs from a different checkout.
		settings.write_text(current.replace(f"|{root}|", "|/moved/source|", 1))
		probe = subprocess.run([*args, "-q"], cwd=root, env=env, timeout=15)
		if probe.returncode != 1:
			# Loading another checkout's graph could mask edits to local includes.
			sys.exit("native_development: foreign checkout graph reused")
		settings.write_text(current)
		# Removing either graph must invalidate its generation without a source edit.
		python_deps = intermediate.with_suffix(".d")
		native_deps = stage2.with_suffix(".d")

		def dependencies(graph):
			"""Check the real prerequisite list against its escaped fallback rules."""
			rule, *fallbacks = graph.read_bytes().splitlines()
			paths = [line.removesuffix(b":") for line in fallbacks]
			# The compiler root is the only dependency with no empty fallback.
			if not paths or not rule.endswith(b" " + b" ".join(paths)):
				# A missing real prerequisite would let header edits go unnoticed.
				sys.exit(f"native_development: inconsistent prerequisites in {graph}")
			return sorted(paths)

		for missing in (native_deps, python_deps):
			# The native sidecar alone can be recovered through the existing intermediate.
			trace.write_text("")
			missing.unlink()
			probe = subprocess.run([*args, "-q"], cwd=root, env=env, timeout=15)
			if probe.returncode != 1:
				# Query mode must see a missing rule without regenerating it.
				sys.exit(f"native_development: missing sidecar ignored: {missing}")
			make()
			if trace.read_text().splitlines() != (expected if missing == python_deps else []):
				# A missing B rule must not force another bootstrap translation.
				sys.exit(f"native_development: wrong generation regenerated: {missing}")
			# Discovery order differs for imports. Compare complete escaped fallback rules.
			python_files = dependencies(python_deps)
			native_files = dependencies(native_deps)
			if python_files != native_files:
				# Both disk translations must track the same files.
				sys.exit("native_development: compiler dependency inventories differ")
			for header in ("dirent", "errno", "fcntl", "stdio", "stdlib", "string", "sys/wait", "time", "unistd"):
				# A compacted asset under build/bindings cannot substitute for its maintained input.
				suffix = f"/bindings/{header}.xlls".encode()
				if not any(path.endswith(suffix) and b"/build/bindings/" not in path for path in python_files):
					sys.exit(f"native_development: missing disk dependency for {header}")
			make("-q")

		# Membership changes must invalidate both compilers and both dependency graphs.
		added = root / "bindings/new.xlls"
		added.write_text("declare void @added()\n")
		make()
		for graph in (python_deps, native_deps):
			# The generated asset is loaded through an ordinary embed in both stages.
			if b"/build/bindings/new.xlls" not in graph.read_bytes():
				sys.exit(f"native_development: missing generated asset in {graph}")
		added.unlink()
		make()
		make("-q")
		if b"/build/bindings/new.xlls" in python_deps.read_bytes() + native_deps.read_bytes():
			# Depfile fallback rules must allow retirement of the missing input.
			sys.exit("native_development: deleted header remained in dependency graph")

		# Adding and then removing unrelated files must leave both generations current.
		unrelated = root / "src/unrelated.xlls"
		unrelated.write_text("invalid IR\n")
		make("-q", "-W", str(unrelated))
		unrelated.unlink()
		# A maintained header edit must invalidate the build even without an asset change.
		probe = subprocess.run([*args, "-q", "-W", str(root / "bindings/errno.xlls")], cwd=root, env=env, timeout=15)
		if probe.returncode != 1:
			# Make must see the real prerequisite as well as its fallback rule.
			sys.exit("native_development: ignored maintained header edit")
		# Adding a real include outside src invalidates both graphs through the root.
		external = root / "external #$.ll"
		external.write_text("; dependency\n")
		selected = root / compiler_root
		original = selected.read_bytes()
		selected.write_bytes(original + b'\n&include "../external #$.ll"\n')
		make("-W", str(compiler_root))
		for graph in (python_deps, native_deps):
			# A matching escaped byte sequence alone cannot prove Make tracked the file.
			if b"external\\ \\#$$.ll" not in graph.read_bytes():
				# A directory scan would never observe this external file.
				sys.exit(f"native_development: missing external input in {graph}")
		trace.write_text("")
		external.write_text("; updated\n")
		make("-W", str(external))
		if trace.read_text().splitlines() != expected:
			# The external dependency must invalidate the Python translation too.
			sys.exit("native_development: ignored external edit")
		selected.write_bytes(original)
		external.unlink()
		make()
		make("-q")
		if b"external\\ \\#$$.ll" in python_deps.read_bytes() + native_deps.read_bytes():
			# Fallback rules permit rebuilding after a simultaneous include and file removal.
			sys.exit("native_development: retained deleted external input")
		# Replacing the actual translator must invalidate A without editing source files.
		probe = subprocess.run([*args, "-q", "-W", str(root / "python3")], cwd=root, env=env, timeout=15)
		if probe.returncode != 1:
			# The fixture puts its instrumented Python executable first on PATH.
			sys.exit("native_development: missing interpreter prerequisite")
		# Observe a real partial rebuild through A, with no second Python translation.
		intermediate.rename(intermediate.with_suffix(".real"))
		intermediate.write_text("""#!/bin/sh
# Record the native build and delegate to the source-built intermediate.
printf '%s\\n' "$@" > native.args
exec build/stage-1/xllc.real "$@"
""")
		intermediate.chmod(0o755)
		stage2.with_suffix(".bc").unlink()
		make()
		if (root / "native.args").read_text().splitlines() != ["build", str(compiler_root), "-o", "build/stage-2/xllc.bc",
				"--depfile", "build/stage-2/xllc.d"]:
			# B must use the same selected source root as A.
			sys.exit("native_development: wrong native translation")
		# A fresh source timestamp must invalidate both stages without relying on sleeps.
		prior = driver.stat().st_mtime_ns
		trace.write_text("")
		make("-W", str(root / "src/lib/str.xlls"))
		if trace.read_text().splitlines() != expected or driver.stat().st_mtime_ns == prior:
			# Rebuilding only A would leave the routine compiler stale.
			sys.exit("native_development: source change did not reach the final compiler")
		# An empty fallback lets the translator diagnose a still-required missing input.
		dependency = root / "src/lib/str.xlls"
		saved = root / "str.xlls"
		dependency.rename(saved)
		failed = subprocess.run(args, cwd=root, env=env, capture_output=True, timeout=120)
		if not failed.returncode or b"str.xlls" not in failed.stderr:
			# A stale executable cannot substitute for compiling the reduced source tree.
			sys.exit(f"native_development: missed removed include: {failed}")
		# Restore the original mtime and require recovery before changing the root.
		saved.rename(dependency)
		trace.write_text("")
		make()
		if trace.read_text().splitlines() != expected:
			# Invalidating settings before the failed translation guarantees a retry.
			sys.exit("native_development: skipped recovery after restoring an include")
		# Changing the selected root must also invalidate otherwise current artifacts.
		trace.write_text("")
		probe = subprocess.run([*args, "-q", "XLLC_ROOT=src/alternate root #1.xlls"], cwd=root, env=env, timeout=15)
		if probe.returncode != 1:
			# Configuration changes must be visible before any timestamp update.
			sys.exit("native_development: changed root should require a rebuild")
		make("XLLC_ROOT=src/alternate root #1.xlls")
		make("-q", "XLLC_ROOT=src/alternate root #1.xlls")
		if trace.read_text().splitlines() != [*expected[:2], "src/alternate root #1.xlls", *expected[3:]]:
			# Source discovery alone cannot track a root selection change.
			sys.exit("native_development: ignored the selected host root")

		# Refresh a clean build using only an archive metadata change.
		version = root / "build/version.txt"
		updated = "240229.2359-012abcd"
		make("build", "XLLC_ROOT=src/alternate root #1.xlls", "XLLC_BUILD_VERSION=" + updated)
		for binary in (intermediate, stage2, driver):
			# All three executables must carry the new line even outside the checkout.
			if subprocess.check_output([binary, "--version"]) != f"xllc 0.0.{updated}\n".encode():
				# Identify which generation missed the asset update.
				sys.exit(f"native_development: stale version in {binary}")
		for invalid in ("230229.1200-012abcd", "240229.2400-012abcd", "bad"):
			# Refuse invalid metadata without replacing the last good asset.
			result = subprocess.run([*args, "build/version.txt", "XLLC_BUILD_VERSION=" + invalid],
				cwd=root, env=env, capture_output=True, timeout=15)
			if not result.returncode or version.read_text() != updated + "\n":
				# Failed validation must leave the previous version intact.
				sys.exit(f"native_development: invalid override published: {invalid}")


def native_bootstrap():
	"""Run the Make bootstrap with only source inputs and no prior build directory."""
	with tempfile.TemporaryDirectory(dir=build, prefix="bootstrap ") as directory:
		root = Path(directory).resolve()
		args, env = source_build(root)
		args.extend(["bootstrap", "COMPILER=build/absent", "XLLC_BUILD_VERSION=" + env["XLLC_BUILD_VERSION"]])
		subprocess.run(args, cwd=root, env=env, check=True, timeout=120)
		if (root / "python.args").read_text().splitlines() != [
				"bootstrap/xllc.py", "build", str(compiler_root), "-o", "build/bootstrap/a.bc"]:
			# B must use A's native build command without a second Python translation.
			sys.exit("native_bootstrap: expected one Python translation for A")
		for name in ("a", "b"):
			# Both stages must leave linkable bitcode and a working executable.
			driver = root / "build/bootstrap" / name
			if not driver.with_suffix(".bc").stat().st_size:
				# A successful link must not mask an empty intermediate artifact.
				sys.exit(f"native_bootstrap: missing bitcode for {name}")
			result = subprocess.run([driver, "--version"], cwd=root, capture_output=True, timeout=15)
			if result.returncode or result.stderr or result.stdout != b"xllc 0.0.261219.1114-2e5445d\n":
				# Exercise the linked compiler without running the separate fixpoint comparison.
				sys.exit(f"native_bootstrap: invalid compiler {name}: {result}")

		# A failed first link never reaches the comparison harness.
		record = root / "build/bootstrap/record.json"
		record.write_text('{"previous": true}\n')
		failed = subprocess.run([*args, "CLANG=false"], cwd=root, env=env, capture_output=True, timeout=120)
		if not failed.returncode or record.exists():
			# A prior success must not describe a partially rebuilt generation.
			sys.exit(f"native_bootstrap: stale comparison after link failure: {failed}")


def benchmark_helpers():
	"""Check benchmark accounting without running performance workloads in CI."""
	from bench import fingerprint, instructions, inventory, medians

	ir = build / "benchmark-counts.ll"
	ir.write_bytes(b'''; Ignore these spellings: load i32, store i64 and alloca i1
declare ptr @memcpy(ptr, ptr, i64)
@text = constant [4 x i8] c"load"
%a = alloca i32, align 4
%b = alloca [3 x i32], i64 2
%c = alloca { i32, i64 }, i64 %count, align 8
%value = load volatile i32, ptr %a
store i32 %value, ptr %a
%copy = call ptr @memcpy(ptr %b, ptr %c, i64 4)
tail call void @llvm.memmove.p0.p0.i64(ptr %b, ptr %a, i64 4, i1 false)
''')
	if instructions(ir) != dict(fixed_allocas=2, dynamic_allocas=1, copies=2, loads=1, stores=1):
		# Delimiters in aggregate types and comments must not create spurious counts.
		sys.exit("benchmark_helpers: incorrect IR classification")
	if fingerprint(b"a") != "af63dc4c8601ec8c":
		# Cross-check the independent reader against a known FNV-1a value.
		sys.exit("benchmark_helpers: wrong fingerprint")
	if medians([{"phase": {"ns": n}} for n in (10, 0, 4, 2)]) != {"phase": {"ns": 3}}:
		# Zero is measured, and the even median averages both central observations.
		sys.exit("benchmark_helpers: wrong median")
	for action, args in ((medians, [{"load": 0}, {}]),
			(inventory, {"version": 2, "success": True, "sources_complete": False, "inputs": []})):
		# Missing phases and incomplete inputs both invalidate a comparison.
		try:
			action(args)
		except ValueError:
			# Only an explicit refusal prevents a misleading result record.
			continue
		sys.exit(f"benchmark_helpers: accepted incomplete {action.__name__}")


def native_machine_report():
	"""Check report structure independently of stdout, clocks and tool speed."""
	driver = (build / "xllc").resolve()

	with tempfile.TemporaryDirectory(dir=build, prefix="report ") as folder:
		root = Path(folder).resolve()
		source = root / "main.xlls"
		leaf = root / "leaf.ll"
		report = root / "details.json"
		output = root / "test.bc"
		other = {"linux": "darwin", "darwin": "linux"}[sys.platform]
		prefix = (f'&cfg(os="{other}") &include "ignored"\n&include "leaf.ll"\n'
			'&include "./leaf.ll"\n').encode()
		good = b'define i32 @main() {\n &ret 0\n}\n'
		leaf.write_bytes(b'; binary \x00\xff\r\n')
		source.write_bytes(prefix + good)

		def run(*args, **env):
			"""Execute from a directory containing spaces and retain both streams."""
			return subprocess.run([driver, *args], cwd=root, env={**os.environ, **env},
				capture_output=True, timeout=20)

		def compare(command, *args, status=0, **env):
			"""The sidecar alone must not change any ordinary command result."""
			plain = run(command, source, *args, **env)
			report.write_bytes(b"old report")
			result = run(command, "--report", report, source, *args, **env)
			if (plain.returncode != status or result.returncode != status or
					plain.stdout != result.stdout or plain.stderr != result.stderr):
				# Compare the entire streams even when LLVM or a source file failed.
				sys.exit(f"native_machine_report: output changed: {plain}, {result}")
			doc = json.loads(report.read_bytes(), object_pairs_hook=unique)
			if (doc["version"] != 2 or doc["command"] != command or doc["source"] != str(source)
					or doc["success"] != (status == 0) or ("failed_stage" in doc) != bool(status)
					or doc["stats"]["diagnostics"] != len(doc["diagnostics"])):
				# Envelope status belongs to the operation, before auxiliary publication.
				sys.exit(f"native_machine_report: wrong envelope: {doc}")
			if "--json" in args:
				# The command document must remain independent of report-only fields.
				stdout = json.loads(result.stdout, object_pairs_hook=unique)
				if stdout["diagnostics"] != doc["diagnostics"] or "stats" in stdout:
					# Both documents share diagnostics but have independent schemas.
					sys.exit(f"native_machine_report: inconsistent stdout: {stdout}")
			return doc

		doc = compare("inspect", "--json")
		files = doc["inputs"]
		if (doc["hash_algorithm"] != "fnv1a64" or not doc["sources_complete"] or
				[item["path"] for item in files] != [str(source), str(leaf)] or
				"functions" in doc or doc["invocations"] or "expansion" in doc["stats"]):
			# Inactive guards and repeated canonical paths cannot inflate the inventory.
			sys.exit(f"native_machine_report: wrong inventory: {doc}")
		for index, path in enumerate((source, leaf)):
			# A CRLF, embedded zero and invalid UTF-8 byte must all participate.
			raw = path.read_bytes()
			item = files[index]
			if (item["source"] != index or item["hash"] != fingerprint(raw) or
					item["bytes"] != len(raw) or item["lines"] != raw.count(b"\n") + 1):
				# Byte totals and source IDs refer to the unexpanded snapshot.
				sys.exit(f"native_machine_report: wrong fingerprint: {item}")
		site = files[1]["include_site"]
		if (site != files[1]["site"] or site["source"] != 0 or
				prefix[slice(*site["range"])] != b'&include "leaf.ll"' or
				doc["stats"]["sources"]["input_bytes"] != len(prefix + good) + leaf.stat().st_size):
			# The first inclusion owns the site even when an alias follows.
			sys.exit(f"native_machine_report: wrong first site: {files}")

		leaf.write_bytes(b"")
		doc = compare("expand")
		row, = doc["functions"]
		totals = doc["stats"]["expansion"]
		if (row["name"] != "@main" or row["location"]["path"] != str(source)
				or row["location"]["line"] != 4 or totals["functions"] != 1
				or doc["inputs"][1]["hash"] != fingerprint(b"") or doc["invocations"]):
			# A committed definition must retain its own name location.
			sys.exit(f"native_machine_report: wrong function: {row}")
		for key in ("header", "allocations", "prologue", "body", "temporaries", "labels"):
			# A single committed worker supplies the entire structural total.
			if row[key] != totals[key]:
				# Per-function clocks play no part in this comparison.
				sys.exit(f"native_machine_report: inconsistent {key}: {totals}")
		for command, args, sink in (("check", ["--json"], "/dev/null"), ("build", ["-o", output], "staged_bitcode")):
			# Both commands use the same assembler with different output redirections.
			doc = compare(command, *args)
			tool, = doc["invocations"]
			if (tool["stage"] != "assemble" or Path(tool["argv"][0]).name != "llvm-as"
					or tool["argv"][1:] != ["-o", "-"] or tool["cwd"] != str(root)
					or tool["stdout"] != sink or tool["exit_code"] != 0
					or tool["duration_ns"] != doc["stats"]["timing_ns"]["assemble"]):
				# Only compare a sample with itself, never a wall-clock threshold.
				sys.exit(f"native_machine_report: wrong invocation: {tool}")

		result = run("check", source, "--json", "--stats", "--report", report)
		if result.returncode or b"xllc stats:" not in result.stderr or not json.loads(result.stdout)["success"]:
			# Both views can be requested together in either option order.
			sys.exit(f"native_machine_report: combined options failed: {result}")
		doc = compare("check", "--json", status=1, LLVM_BIN=str(root / "absent tools"))
		tool, = doc["invocations"]
		if doc["failed_stage"] != "assemble" or not tool["errno"] or not tool["operation"] or "exit_code" in tool:
			# A failed exec cannot be reported as a child exit.
			sys.exit(f"native_machine_report: missing launch metadata: {doc}")
		tool_path = root / "llvm-as"
		for script, key, value in (("exit 7", "exit_code", 7), ("kill -TERM $$", "signal", 15)):
			# Distinguish tool exit and termination from launch failure.
			tool_path.write_text("#!/bin/sh\n" + script + "\n")
			tool_path.chmod(0o755)
			doc = compare("check", "--json", status=1, LLVM_BIN=str(root))
			if doc["invocations"][0].get(key) != value:
				# The original process result must outlive captured stderr.
				sys.exit(f"native_machine_report: lost process outcome: {doc}")
		source.write_bytes(prefix + good + b"define i32 @bad() {\n &ret ~missing\n}\n")
		doc = compare("expand", status=1)
		if doc["failed_stage"] != "expand" or [row["name"] for row in doc["functions"]] != ["@main"]:
			# Rollback must not publish the failing worker's record.
			sys.exit(f"native_machine_report: wrong rollback: {doc}")
		leaf.write_bytes(b'&include "missing.ll"\n')
		doc = compare("inspect", "--json", status=1)
		if (doc["sources_complete"] or len(doc["inputs"]) != 2 or doc["failed_stage"] != "load"
				or "collect" in doc["stats"]["timing_ns"] or doc["invocations"]
				or not doc["diagnostics"][0]["data"]["path"].endswith("/missing.ll")):
			# Keep the successful prefix and the attempted path in different places.
			sys.exit(f"native_machine_report: wrong partial graph: {doc}")
		result = run("inspect", source, "--report", "missing.ll")
		if result.returncode != 1 or (root / "missing.ll").exists():
			# Reporting a missing dependency must not supply it for a later invocation.
			sys.exit(f"native_machine_report: created missing input: {result}")
		# A missing target must stay missing through a chain of relative and absolute links.
		sub = root / "links"
		sub.mkdir()
		(sub / "broken").symlink_to("../middle")
		(root / "middle").symlink_to(root / "absent")
		leaf.write_bytes(b'&include "links/broken"\n')
		for args in (["inspect", source], ["build", "missing", "-o", "links/broken"], ["check", "links/broken"]):
			# Exercise the failed dependency, requested output and root separately.
			result = run(*args, "--report", "absent")
			if result.returncode != 1 or b"report_write_failed" not in result.stderr or (root / "absent").exists():
				# A successful report here would change the next command's input graph.
				sys.exit(f"native_machine_report: supplied dangling target: {result}")
		if (root / "MAIN.XLLS").exists():
			# Only a case-insensitive directory makes these spellings the same entry.
			leaf.write_bytes(b'&include "MISSING2"\n')
			result = run("inspect", source, "--report", "missing2")
			if b"report_write_failed" not in result.stderr or (root / "missing2").exists():
				# realpath cannot canonicalize the case of a nonexistent leaf.
				sys.exit(f"native_machine_report: supplied case alias: {result}")
		for protected, destination in (("CAFÉ.bc", "café.bc"), ("café.bc", "cafe\u0301.bc")):
			# Discover the actual filesystem rules without assuming a host-wide policy.
			first = root / protected
			second = root / destination
			first.touch()
			equivalent = second.exists()
			first.unlink()
			for command in ("build", "inspect"):
				# The same unresolved filename can be an output or a missing include.
				if command == "build":
					# A missing root stops before creation of the output.
					result = run("build", "missing", "-o", protected, "--report", destination)
				else:
					# Keep the requested dependency absent before the loader runs.
					leaf.write_text(f'&include "{protected}"\n')
					result = run("inspect", source, "--report", destination)
				if (result.returncode != 1 or first.exists() or second.exists() == equivalent
						or (b"report_write_failed" in result.stderr) != equivalent or list(root.glob(".xllc-*"))):
					# Equivalent names must remain absent. Distinct names still get a report.
					sys.exit(f"native_machine_report: wrong filesystem alias decision: {result}")
				if not equivalent:
					# Restore the missing destination before checking the other command.
					second.unlink()
		leaf.write_bytes(b"")
		source.write_bytes(prefix + good)
		with report.open("wb") as stream:
			# The shell can bind stdout to the requested report before launch.
			result = subprocess.run([driver, "inspect", source, "--json", "--report", report],
				stdout=stream, stderr=subprocess.PIPE, timeout=20)
		if (result.returncode != 1 or b"report_write_failed" not in result.stderr
				or "declarations" not in json.loads(report.read_bytes())):
			# Independent stdout remains visible under its original directory entry.
			sys.exit(f"native_machine_report: replaced stdout: {result}")
		with report.open("wb") as stream:
			# A redirected stderr must still receive the report failure diagnostic.
			result = subprocess.run([driver, "check", source, "--report", report],
				stdout=subprocess.PIPE, stderr=stream, timeout=20)
		if result.returncode != 1 or b"report_write_failed" not in report.read_bytes():
			# Auxiliary publication cannot replace the diagnostic stream.
			sys.exit(f"native_machine_report: replaced stderr: {result}")
		with source.open("rb") as stream:
			# Verification succeeds before the read-only stdout rejects JSON.
			result = subprocess.run([driver, "check", source, "--json", "--report", report],
				stdout=stream, stderr=subprocess.PIPE, timeout=20)
		doc = json.loads(report.read_bytes(), object_pairs_hook=unique)
		if (result.returncode != 1 or doc["failed_stage"] != "publish"
				or doc["invocations"][0]["exit_code"] or doc["diagnostics"][0]["code"] != "output_write_failed"):
			# Output failure must not invent an inspection phase after verification.
			sys.exit(f"native_machine_report: wrong stdout failure: {doc}")
		alias = root / "alias"
		alias.symlink_to(leaf)
		for path in (source, leaf, alias, root):
			# A collision or publication failure must leave the primary JSON intact.
			result = run("inspect", source, "--json", "--report", path)
			if (result.returncode != 1 or b"report_write_failed" not in result.stderr
					or not json.loads(result.stdout)["success"] or source.read_bytes() != prefix + good
					or leaf.read_bytes() or not alias.is_symlink()):
				# Refusing the report cannot corrupt a source or rewrite stdout.
				sys.exit(f"native_machine_report: unsafe report path: {result}")
		result = run("build", source, "-o", output, "--report", "./test.bc")
		if result.returncode != 1 or b"report_write_failed" not in result.stderr or not output.read_bytes().startswith(b"BC"):
			# A failed sidecar cannot undo or replace published bitcode.
			sys.exit(f"native_machine_report: lost output: {result}")
		for flags in (["--report"], ["--report", report, "--report", report]):
			# Missing and duplicate options are usage failures before report I/O.
			if run("inspect", source, *flags).returncode != 2:
				# Invalid options cannot be treated as another source path.
				sys.exit(f"native_machine_report: accepted {flags}")


def native_stats():
	"""Check phase presence, accounting and stream parity without speed thresholds."""
	driver = (build / "xllc").resolve()
	prepared = ["load", "collect", "resolve"]
	expanded = [*prepared, "expand"]
	verified = [*expanded, "assemble"]

	def rows(summary, phases):
		"""Check the exact integer partition before any human unit rounding."""
		lines = summary.splitlines()
		if not lines or lines[0] != b"xllc stats:":
			# The marker separates ordinary diagnostics from one timing block.
			sys.exit(f"native_stats: missing summary: {summary!r}")
		values = {}
		counts = {}
		for line in lines[1:]:
			# Aggregate rows follow the timing table and carry only unsigned integers.
			if b"=" in line:
				group, fields = line.decode().strip().split(": ")
				pairs = [field.split("=") for field in fields.split()]
				if group in counts or len(dict(pairs)) != len(pairs) or not all(value.isdecimal() for _, value in pairs):
					# Repeated or malformed values cannot be reconciled with module totals.
					sys.exit(f"native_stats: invalid counts: {line!r}")
				counts[group] = {key: int(value) for key, value in pairs}
				continue
			# A duration can be zero regardless of host clock precision.
			match = re.fullmatch(rb"  ([a-z]+): (\d+) ns \(\d+\.\d{3} ms, \d+\.\d{2}%\)", line)
			if not match or match[1].decode() in values:
				# Reject duplicate phases and extra diagnostics after the summary.
				sys.exit(f"native_stats: unexpected row: {line!r}")
			values[match[1].decode()] = int(match[2])
		if list(values) != [*phases, "unaccounted", "total"] or sum(values.values()) != 2 * values["total"]:
			# Each measured interval belongs to one stage or to the remainder.
			sys.exit(f"native_stats: expected {phases}, got {values}")
		for group in ("permanent", "messages"):
			# The synthetic timing-only fixture has no invocation snapshot.
			if group in counts:
				arena = counts[group]
				if arena["used"] + arena["slack"] != arena["reserved"]:
					# Headers and padding must not be added twice.
					sys.exit(f"native_stats: unbalanced arena: {arena}")
		return values, counts

	# Synthesize an all-zero clock reading independently of real command timings.
	fixture = build / "timing.bc"
	subprocess.run([driver, "build", "tests/native/native_timing.xlls", "-o", fixture], check=True)
	zero = subprocess.run([llvm / "lli", fixture], capture_output=True, check=True)
	if zero.stdout or any(rows(zero.stderr, ["load"])[0].values()):
		# A skipped collect and a measured zero load must remain distinct.
		sys.exit(f"native_stats: wrong zero summary: {zero}")

	with tempfile.TemporaryDirectory(dir=build, prefix="stats ") as directory:
		root = Path(directory).resolve()
		source = root / "input.xlls"
		output = root / "out.bc"

		def compare(args, phases, status=0, **env):
			"""Changing only --stats must preserve status, stdout and original stderr."""
			options = dict(cwd=root, env={**os.environ, **env}, capture_output=True, timeout=15)
			plain = subprocess.run([driver, *args], **options)
			timed = subprocess.run([driver, *args, "--stats"], **options)
			if (plain.returncode != status or timed.returncode != status or plain.stdout != timed.stdout
					or not timed.stderr.startswith(plain.stderr) or b"xllc stats:" in plain.stderr):
				# Compare the entire original output, including any LLVM excerpts.
				sys.exit(f"native_stats: changed command behavior: {plain}, {timed}")
			_, counts = rows(timed.stderr[len(plain.stderr):], phases)
			return timed.stdout, counts

		compare(["inspect", source], ["load"], 1)
		source.write_text("%Bad = &type { a: i32, a: i64 }\n")
		compare(["inspect", source, "--json"], prepared[:2], 1)
		source.write_text("%Bad = &type { a: %Missing }\n")
		compare(["inspect", source], prepared, 1)
		source.write_text("define i32 @bad() { &ret ~missing }\n")
		compare(["check", source], expanded, 1)
		source.write_text("invalid IR\n")
		compare(["build", source, "-o", output], verified, 1)
		source.write_text("define i32 @main() { ret i32 42 }\n")
		compare(["inspect", source], [*prepared, "inspect"])
		compare(["inspect", source, "--json"], [*prepared, "inspect"])
		compare(["expand", source], [*expanded, "publish"])
		compare(["expand", source, "-o", root], [*expanded, "publish"], 1)
		compare(["check", source, "--json"], verified)
		compare(["check", source, "--json"], verified, 1, LLVM_BIN=str(root))
		compare(["build", source, "-o", output], [*verified, "publish"])
		compare(["build", source, "--emit=bc", "-o", root], [*verified, "publish"], 1)
		compare(["check"], [], 2)
		# A literal output path remains a path even when another --stats enables timing.
		compare(["expand", source, "-o", "--stats"], [*expanded, "publish"])
		if (root / "--stats").read_bytes() != source.read_bytes():
			# The flag parser must not steal a destination from -o.
			sys.exit("native_stats: lost output argument")
		result = subprocess.run([driver, "check", "--stats", source, "--json"], capture_output=True, check=True)
		if json.loads(result.stdout) != {"success": True, "diagnostics": []}:
			# A format flag after the timing flag still requests one ordinary document.
			sys.exit(f"native_stats: invalid JSON: {result}")
		rows(result.stderr, verified)

		# A failed function allocates scratch, names and a literal before rollback.
		bad = (b'define ptr @bad(i32 ~n) {\n ~s: ptr = &"discard"\n'
			b' &if icmp eq i32 ~n, 0 { &ret ~s }\n &ret ~missing\n}\n')
		source.write_bytes(bad)
		_, failed = compare(["expand", source], expanded, 1)
		if (not all(failed["function_peaks"].values()) or any(failed["committed"].values())
				or any(failed["function_bytes"].values()) or failed["expansion"]["literals"]
				or failed["expansion"]["literal_bytes"] or not failed["messages"]["used"]
				or failed["sources"]["diagnostics"] != 1):
			# Peak memory is sampled before release even when nothing is committed.
			sys.exit(f"native_stats: incorrect rollback accounting: {failed}")

		child = root / "definitions.xlls"
		data = (b'&const Width = 4\n&enum Code { First, Last }\n'
			b'%Pair = &type { left: i32, right: i32 }\n@text = global ptr &"outside"\n'
			b'declare void @sink(ptr)\ndefine i32 @good(i32 ~n) {\n @sink(&"inside")\n'
			b' &if icmp eq i32 ~n, 0 { &ret 1 }\n &ret ~n\n}\n')
		child.write_bytes(data)
		include = b'&include "definitions.xlls"\n'
		source.write_bytes(include)
		_, inventory = compare(["inspect", source, "--json"], [*prepared, "inspect"])
		if (inventory["sources"] != {"files": 2, "bytes": len(data + include), "lines": data.count(b"\n") + 3,
				"fragments": 2, "diagnostics": 0} or "expansion" in inventory or inventory["declarations"] != {
				"total": 6, "raw": 0, "functions": 2, "types": 1, "globals": 1, "constants": 1, "enums": 1}):
			# Count original bytes and each source's final indexed line, even after LF.
			sys.exit(f"native_stats: wrong source inventory: {inventory}")
		info = inventory["interfaces"]
		if (info["definitions"], info["parameters"], info["symbols"]) != (1, 2, 3) or not 0 < info["index_entries"] <= info["index_slots"]:
			# A declaration contributes parameters but has no committed function body.
			sys.exit(f"native_stats: wrong interface totals: {info}")

		ir, good = compare(["expand", source], [*expanded, "publish"])
		module = good["expansion"]
		literals = [line for line in ir.splitlines(keepends=True) if line.startswith(b"@.xllc.str.")]
		if (module["bytes"] != len(ir) or module["capacity"] < len(ir) or not module["mappings"]
				or module["literals"] != len(literals) or len(literals) != 2
				or module["literal_bytes"] != sum(map(len, literals))):
			# The final IR already contains both deferred globals exactly once.
			sys.exit(f"native_stats: incorrect module output: {module}")
		sections = good["function_bytes"]
		size = ir.index(b"\n}") + 2 - ir.index(b"define i32 @good")
		if (sections["literals"] != len(literals[1]) or not all(sections.values())
				or sum(sections.values()) - sections["literals"] != size
				or good["committed"]["largest_function_bytes"] != size
				or good["committed"]["functions"] != 1 or not good["committed"]["temporaries"]
				or not good["committed"]["labels"]):
			# Function sections exclude global initializers and separate deferred literals.
			sys.exit(f"native_stats: incorrect function output: {good}")
		# Two equivalent workers have the same peaks but contribute twice the output.
		second = data[data.index(b"define i32"):].replace(b"@good", b"@also")
		source.write_bytes(include + second)
		_, pair = compare(["expand", source], [*expanded, "publish"])
		if (pair["function_peaks"] != good["function_peaks"] or pair["committed"]["largest_function_bytes"] != size
				or pair["committed"]["functions"] != 2 or pair["committed"]["temporaries"] != 2 * good["committed"]["temporaries"]
				or pair["committed"]["labels"] != 2 * good["committed"]["labels"]):
			# Counters restart per worker and peak memory must not accumulate.
			sys.exit(f"native_stats: incorrect multi-function totals: {pair}")
		source.write_bytes(bad + include)
		_, mixed = compare(["expand", source], expanded, 1)
		if (mixed["committed"] != good["committed"] or mixed["function_bytes"] != sections
				or mixed["expansion"]["literals"] != 2 or mixed["expansion"]["literal_bytes"] != module["literal_bytes"]
				or mixed["interfaces"]["definitions"] != 2):
			# Recovery commits the later definition without carrying over failed counters.
			sys.exit(f"native_stats: incorrect recovery totals: {mixed}")
		source.write_text("".join(f"declare void @f{i}(i32)\n" for i in range(100)))
		_, many = compare(["inspect", source], [*prepared, "inspect"])
		arena = many["permanent"]
		if arena["blocks"] < 2 or not 0 < arena["largest_block"] < arena["reserved"]:
			# Count the entire chain rather than just the current allocation block.
			sys.exit(f"native_stats: incomplete permanent arena: {arena}")


def native_cli():
	"""Check the native driver's exit status and keep both output streams distinct."""
	driver = build / "xllc"
	version = (build / "version.txt").read_bytes()
	if not re.fullmatch(rb"[0-9]{6}\.[0-9]{4}-[0-9a-f]{7}\n", version):
		# Reject a malformed asset even if the driver faithfully reproduces it.
		sys.exit(f"native_cli: malformed version: {version!r}")
	for option, expected in (("--help", (b"Usage: xllc", b"inspect input.xlls", b"expand input.xlls", b"check input.xlls [--json]", b"build input.xlls -o output.bc", b"--help", b"--version")),
			("--version", (b"xllc 0.0." + version,))):
		# Each standalone option must produce its own response on stdout alone.
		result = subprocess.run([driver, option], capture_output=True)
		matches = result.stdout == expected[0] if option == "--version" else all(part in result.stdout for part in expected)
		if result.returncode or result.stderr or not matches:
			# Include both streams so linker or runtime failures remain visible.
			sys.exit(f"native_cli: unexpected {option} response: {result}")
	for args, code in (
		([], "missing_command"),
		(["--unknown"], "unknown_option"),
		(["unknown"], "unknown_command"),
		(["--help", "--version"], "unexpected_arguments"),
		(["build"], "invalid_input_count"),
		(["build", "--emit=bc"], "invalid_input_count"),
		(["build", "input", "-o"], "invalid_output_count"),
		(["build", "input", "--json"], "unknown_option"),
		(["build", "input", "-o", "out", "extra"], "invalid_input_count"),
		(["build", "--unknown", "-o", "out"], "unknown_option"),
		(["check"], "invalid_input_count"),
		(["check", "--unknown"], "unknown_option"),
		(["check", "a", "b"], "invalid_input_count"),
		(["expand"], "invalid_input_count"),
		(["expand", "--json"], "unknown_option"),
		(["expand", "input", "--json"], "unexpected_arguments"),
		(["expand", "input", "-o"], "invalid_output_count"),
		(["expand", "input", "-o", "out", "extra"], "invalid_output_count"),
		(["inspect"], "invalid_input_count"),
		(["inspect", "a", "b"], "invalid_input_count"),
		(["inspect", "--unknown"], "unknown_option"),
	):
		# Cover missing, unknown and excess arguments before any successful dispatch.
		result = subprocess.run([driver, *args], capture_output=True)
		prefix = f"xllc: error[{code}]: ".encode()
		if result.returncode != 2 or result.stdout or b"Usage: xllc" not in result.stderr or not result.stderr.startswith(prefix):
			# A crash or silent failure cannot substitute for actionable guidance.
			sys.exit(f"native_cli: unexpected usage response: {result}")


def main():
	"""Select tests by name substring and keep all generated files together."""
	build.mkdir(exist_ok=True)
	selection = os.environ.get("TEST", "")
	count = 0
	for test in (benchmark_helpers, plain, assembly_error, scanner, scanner_lists, managed_types, bootstrap_imports, bootstrap_headers, bootstrap_record_order, generic, generic_allocation, generic_aliases,
		generic_reserve, bootstrap_fallible, bootstrap_defer, generic_locals, generic_receivers, generic_storage, erased_errors, generic_collections,
		generic_inference, generic_wrappers, generic_errors,
			headers, variables, storage, control, literals, sizeof, calls, skip, buffer, try_condition, include, include_missing,
			constants, constants_errors, native_cli, native_c_bindings, native_inspect_bindings, native_embedded_bindings, native_installed_bindings, native_package, native_catalogue, native_imports, native_opaque_types, native_import_calls, native_inspect_imports, native_stats, native_machine_report, native_standalone, native_check, native_depfile, bootstrap_embed, native_slice_inventory, native_embed, native_assets, native_named_bytes, native_byte_lengths, native_driver, native_workspace, native_optimized, native_codegen, native_link, native_catalogue_link, native_catalogue_report, native_provider, native_forward, native_saved_reports, native_build, native_str, native_storage, native_process, native_assembler, native_source,
			native_fmt, native_json, native_diagnostic, native_scanner, native_bitrows, native_index, native_edges, native_include, native_module,
			native_types, native_functions, native_candidates, native_visibility, native_managed_visibility, native_managed_access, native_operand_access, native_selective, native_mixed, native_mixed_headers, native_external_views, native_physical, native_resolve, native_inspect, native_inspect_usage, native_inspect_symbol, native_inspect_refs, native_inspect_type_refs, native_inspect_literal_refs, native_inspect_json, native_expand,
			native_expand_module, native_record_order, native_expand_sections, native_expand_bindings, native_expand_scalar, native_expand_operands, native_expand_paths, native_expand_fields, native_expand_calls, native_expand_conditionals, native_expand_loops, native_expand_literals, native_generic_abi, native_generic_calls, native_generic_evidence, native_generic_paths, native_generic_headers, native_aliases, native_slots, native_erased, native_result_producers, native_result_propagation, native_result_bindings, native_nested_propagation, native_defer, native_conditional_defer, native_owned_bindings, native_owner_contracts, native_owner_moves, native_owner_parameters, native_owner_slots, native_indirect, native_receivers, native_input_access, native_builtin_destroy, native_traits, native_witness_access, native_contexts, native_typed_operands, native_inferred_bindings, native_append_parity, native_nested_inference, native_local_queries, native_local_aliases, native_type_substitution, native_materialized_operands, native_allocation,
			binding_inventory, native_header_inventory, native_development, native_bootstrap, native_fixpoint, native_reproduction):
		# Skip unrelated cases so targeted runs need only their own tools.
		if selection not in test.__name__:
			continue
		test()
		print(f"PASS {test.__name__}")
		count += 1
	if not count:
		# A misspelled filter should never give a green build.
		sys.exit(f"No tests matched {selection!r}")


if __name__ == "__main__":
	# Only command-line invocation should create artifacts.
	main()
