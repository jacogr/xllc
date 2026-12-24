# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Register module checks and exercise source composition and module interfaces."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile

from checks.access import native_managed_access, native_managed_visibility, native_operand_access, native_visibility
from checks.providers import native_mixed, native_mixed_headers
from checks.selective import native_selective
from runner.discovery import legacy
from runner.operations import Operations, binding_args, bootstrap_api, report, stable_expansion
from runner.plan import VERSION, groups
from runner.reproduction import compiler_root
from runner.support import build, compiler, inspect_json, llvm, run_example


def registered():
	"""Keep shared paths serial and run independent module graphs in private jobs."""
	return (
		*groups(native_edges, native=True, bindings=True),
		# The include walker, collector and interface checks own separate generated inputs.
		*groups(native_include, native=True, context=True, parallel=True, bindings=True),
		*groups(native_module, shared=True, assets=(VERSION,), context=True, parallel=True, bindings=True),
		*groups(native_types, native_functions, shared=True, context=True, parallel=True, bindings=True),
		*groups(native_candidates, native_visibility, shared=True, bindings=True),
		*groups(
			native_managed_visibility, native_managed_access, native_operand_access, native_selective,
			legacy(native_mixed), native_mixed_headers, native=True
		),
		# Private provider and resolver roots allow these adjacent checks to overlap.
		*groups(native_external_views, shared=True, context=True, parallel=True, bindings=True),
		*groups(native_physical, native=True, context=True, parallel=True),
		*groups(
			native_resolve, shared=True, assets=(VERSION,), context=True, parallel=True,
			bindings=True
		),
	)


def _fixture(job, *, example=False):
	"""Read the original source and keep bitcode and execution in the private job."""
	name = job.group.name
	ops = Operations(job, job.group.case(name))
	source = job.group.fixture / "native" / (name + ".xlls")
	if example:
		# Preserve run_example's bootstrap determinism check before the selected build.
		stable_expansion(name, source)
	program = ops.compile_bc(source, Path(name + ".bc"), timeout=120)
	return ops, program


def native_include(job):
	"""Compose a cyclic diamond from another directory and verify failure ancestry."""
	ops, output = _fixture(job)
	base = ops.case.cwd.resolve()
	sub = base / "nested"
	sub.mkdir()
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

	def compose(path="../root.xlls", *preload, status=0):
		"""Invoke the native fixture outside the root's directory."""
		# The inaccessible-root probe deliberately has no readable input to copy.
		source = sub / path
		inputs = [source, *preload] if source.is_file() else []
		return ops.execute(output, path, *preload, cwd=sub, status=status, inputs=inputs)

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
	result = compose("../root.xlls", leaf, status=1)
	expected = (f"{leaf}:1:1: error[unreadable_source]: cannot read '{base / 'missing.ll'}'\n"
		'  | &include "missing.ll"\n'
		'  | ^^^^^^^^^^^^^^^^^^^^^\n'
		f"{left}:2:1: note: included from here\n"
		f"{root}:2:1: note: included from here\n"
		"help: check the path and read permissions\n")
	if result.returncode != 1 or result.stdout or result.stderr != expected.encode():
		# A failed descendant needs one error and both original parent locations.
		sys.exit(f"native_include: unexpected failure: {result}")

	result = compose("../root.xlls/not-a-file", status=1)
	if result.returncode != 1 or result.stdout or b"xllc: error[unreadable_source]: cannot read '../root.xlls/not-a-file'" not in result.stderr:
		# An inaccessible root has no source descriptor or parent location.
		sys.exit(f"native_include: unexpected root failure: {result}")

	for invalid in (b'""', b'"/absolute"', b'"a" "b"', b'"bad\x00path"', b'"\xed\xa0\x80"', b'"\xf0\x90"'):
		# Reject invalid paths before libc can normalize or truncate the request.
		root.write_bytes(b"&include " + invalid)
		result = compose(status=1)
		if result.returncode != 1 or result.stdout or b"error[invalid_include_path]: invalid include path" not in result.stderr:
			# Only a directive error establishes that the path was never opened.
			sys.exit(f"native_include: accepted invalid path {invalid!r}: {result}")

	# Compare the standalone native walker with the exact bytes Python assembles.
	read_module = bootstrap_api().read_module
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
	doc = ops.inspect(root)
	actual = [(d["source"], d["name"], d["range"][0]) for d in doc["declarations"]]
	if actual != [(0, "@before", 0), (1, "@child", 0), (0, "@inside", body.index(inside)), (0, "@after", body.index(after))] or len(doc["edges"]) != 1:
		# Native declarations and edges keep the original file and physical ranges.
		sys.exit(f"native_include: guard changed source locations: {doc}")

	for prefix in (active + b' {\n' + hidden, active + b' {\n' + hidden + b'}\n'):
		# Check the same failing request inside and after the selected range.
		root.write_bytes(prefix + b'  &include "missing.ll"\n' + (b'}' if prefix.endswith(hidden) else b''))
		result = compose(status=1)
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
		result = compose(status=1)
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


def native_module(job):
	"""Index the compiler and a cross-file module, then reject a broken header."""
	ops, output = _fixture(job)
	base = ops.case.cwd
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
		"%Pair = &struct { bytes: [&Code::Answer x i8] }\n"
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
	for args in ([ops.config.root / compiler_root], [root, "check"]):
		# The compiler exercises real headers while the synthetic module checks IDs.
		result = ops.execute(output, *args, timeout=15)
		if result.returncode or result.stdout or result.stderr:
			# Indexing must stay quiet, even with deferred conflicts and invalid bodies.
			sys.exit(f"native_module: unexpected collection result: {result}")
	root = base / "broken.xlls"
	root.write_text("define void @broken { ret void }\n")
	result = ops.execute(output, root, status=1, inputs=[root])
	if result.returncode != 1 or b"broken.xlls:1:13: error[missing_parameter_list]: missing parameter list" not in result.stderr:
		# A structural header error needs the original function name location.
		sys.exit(f"native_module: unexpected header diagnostic: {result}")


def native_functions(job):
	"""Check stable call interfaces, lexical facts and native fallback."""
	ops, program = _fixture(job, example=True)
	work = ops.case.cwd
	(work / "functions.xlls").write_text(
		"declare { ptr(i8), i32 } @ext(%Pair, ptr(i8), { i8, ptr(i32) },)\n"
		"define void @refs(&ref ptr(i8) ~p, &ref [2 x i8] ~bytes) { ret void }\n"
		"define void @plain(i8 %xllc_.1) { ret void }\n"
		"define void @annotated(ptr(i8) %p) { ret void }\n"
		"define internal void @copy(i32 ~n) { ret void }\n"
		"define private void @fields(%Pair %xllc__.pair) { ret void }\n"
		"define void @body() { %xllc___.left = %xllc___/left\n bogus &(invalid) }\n"
		"declare i32 @var(ptr, ...)\n"
		"declare fastcc void @fast(i32)\n"
		"declare void @attr(i8 noundef signext %x)\n"
		"declare void @nested_attr(ptr noundef byval(%Pair) align 8 %x)\n"
		"%Pair = &struct { left: i32, right: i32 }\n"
		# Force declaration growth after publishing inline parameter addresses.
		+ "".join(f"declare {{ ptr(i32), i8 }} @later{i}()\n" for i in range(64))
	)
	ops.execute(program, stdout=b"", stderr=b"")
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
		(work / "functions-invalid.xlls").write_text(f"define void @bad({parameter}) {{ ret void }}\n")
		result = ops.execute(program, "invalid", status=1, inputs=[work / "functions-invalid.xlls"])
		if result.returncode != 1 or error not in result.stderr:
			# Check the production diagnostic as well as clean failure.
			sys.exit(f"native_functions: unexpected result for {parameter!r}: {result}")


def native_types(job):
	"""Check stored type occurrences after scratch reuse and reject invalid fields."""
	ops, program = _fixture(job, example=True)
	work = ops.case.cwd
	path = work / "types.xlls"
	(work / "array.xlls").write_text("[0 x ptr(%Later)]")
	path.write_text(
		"%Node = &struct { raw: ptr, links: [2x ptr(ptr(%Node))],\n"
		"  packed: <{ i32, [4 x ptr(i8)] }>, vector: <2 x ptr(i8)>,\n"
		"  pending: [&Size.Count x %Later], comment: [3 x ; item\n ptr(i8)],\n"
		"  native: i32, pair: { i8, <vscale x 4 x ptr(i8)> }, }\n"
		"%Raw = type { i32 }\n%Later = &struct {}\n&const Size.Count = 4\n"
		# Only top-level colons separate names from types in managed fields.
		'%Punctuation = &struct { quoted: %"a:b", nested: opaque(a:b), next: i8 }\n'
	)
	ops.execute(program, stdout=b"", stderr=b"")
	for fields, errors in (
		("a: i32,\n  a: i64", (b":2:3: error[duplicate_field]: duplicate field name", b":1:18: note: first field declared here")),
		("a: i32 a: i64", (b":1:26: error[missing_field_separator]: unexpected ':'", b"insert a comma between fields")),
		("a: ptr(i8) b: [i8]", (b":1:30: error[missing_field_separator]: unexpected ':'", b"insert a comma between fields")),
		("a: ptr addrspace(1) b: i64", (b":1:39: error[missing_field_separator]: unexpected ':'", b"insert a comma between fields")),
		("a: [i8]", (b"array requires a count",)),
		("a: ptr([i8])", (b"array requires a count",)),
	):
		# Each failure must come from the production collector with its own source span.
		(work / "types-invalid.xlls").write_text(f"%Bad = &struct {{ {fields} }}\n")
		result = ops.execute(program, "invalid", status=1, inputs=[work / "types-invalid.xlls"])
		if result.returncode != 1 or result.stdout or not all(error in result.stderr for error in errors):
			# A crash or unrelated parser error cannot stand in for the expected diagnostic.
			sys.exit(f"native_types: unexpected result for {fields!r}: {result}")


def native_external_views(job):
	"""Check independent external views through the native activation hook."""
	ops, program = _fixture(job, example=True)
	work = ops.case.cwd
	base = work / "external-views"
	base.mkdir()
	(base / "bytes.ll").write_text("declare ptr(ptr(i8)) @convert(ptr(ptr(i8)), i32)\ndeclare void @idle()\n")
	(base / "words.ll").write_text("declare ptr(ptr(i32)) @convert(ptr(ptr(i32)), i32)\n")
	(base / "root.xlls").write_text("""&import "bytes.ll" as bytes
&import "words.ll" as words
%R = &struct { n: i32 }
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
	ops.execute(program, stdout=b"", stderr=b"")


def native_physical(job):
	"""Assemble independent views, reused definitions and address-only imports."""
	ops = Operations(job, job.group.case("physical"))

	def exercise(work):
		"""Keep the path with spaces and all providers under the job root."""
		work.mkdir()
		root = work / "root.xlls"
		first = work / "first.ll"
		second = work / "second.ll"
		idle = work / "idle.ll"
		first.write_text("declare ptr(ptr(i8)) @convert(ptr(ptr(i8)))\n")
		second.write_text('declare ptr(ptr(i32)) @"convert"(ptr(ptr(i32)))\n')
		idle.write_text("declare i64 @convert(i64)\n")
		imports = '&import "first.ll" as a\n&import "second.ll" as b\n&import "idle.ll" as idle\n'

		def prepare(source):
			"""Check the exact expansion that LLVM receives before inspecting its bytes."""
			root.write_text(source)
			ir = ops.expand(root)
			ops.compile_ir(ir, work / "out.bc")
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
			ir = prepare(imports + callback + body)
			# The third provider has an incompatible but unused prototype.
			if (ir.count(b"declare ") != 1 or f"declare ptr {symbol}(ptr)".encode() not in ir
					or f"@cb = global ptr {symbol}".encode() not in ir or ir.count(f"call ptr {symbol}(".encode()) != 2
					or b"load i8," not in ir or b"load i32," not in ir):
				sys.exit(f"native_physical: lost owner or selected type {ir!r}")
		# Activating the competitor from an initializer must identify all three sites.
		root.write_text(imports + "@cb = global ptr a::@convert\n@bad = constant ptr idle::@convert\n")
		doc = inspect_json(root, 1, ops=ops)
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
		if inspect_json(root, 1, ops=ops)["diagnostics"][0]["code"] != "ambiguous_import":
			# Physical compatibility cannot resolve a source ambiguity.
			sys.exit("native_physical: ambiguous typed namespace accepted")
		# Root-included declarations participate even without qualified operands.
		raw_decl = "declare ptr @convert(ptr)\n"
		ir = prepare(imports + raw_decl + raw_decl + body)
		# Both typed calls must reuse the one opaque prototype in source order.
		if ir.count(b"declare ") != 1 or raw_decl.encode() not in ir:
			sys.exit(f"native_physical: duplicate ordinary prototype {ir!r}")
		# Both included prototypes must yield to the exact definition, preserving trivia.
		prototype = 'declare ptr(ptr(i8)) @"convert"(ptr(ptr(i8))) ; keep\n'
		(work / "included.ll").write_text(prototype)
		definition = "define ptr(ptr(i8)) @convert(ptr(ptr(i8)) %x) { ret ptr %x }\n"
		source = imports + '&include "included.ll"\n' + prototype + "@cb = global ptr a::@convert\n" + definition
		ir = prepare(source)
		# One body supplies every callback and neither prototype survives.
		if b"declare " in ir or ir.count(b"; keep") != 2 or ir.count(b"define ptr @convert(") != 1:
			sys.exit(f"native_physical: definition reuse {ir!r}")
		# Even an ABI-compatible definition must agree before erasing annotations.
		root.write_text(source.replace("a::@convert", "b::@convert"))
		if inspect_json(root, 1, ops=ops)["diagnostics"][0]["code"] != "conflicting_import":
			# A matching declaration cannot mask a conflicting definition.
			sys.exit("native_physical: accepted mismatched implementation")
		# Opaque attributes and native operands must survive unchanged.
		raw = "declare fastcc i32 @native(i32 signext)\n@hook = constant ptr @native\n"
		if prepare(raw) != raw.encode():
			# A native-only module needs no generated suffix.
			sys.exit("native_physical: changed raw LLVM")

	exercise(ops.case.cwd.resolve() / "physical views")


def native_resolve(job):
	"""Resolve complete module interfaces while leaving body expressions opaque."""
	ops, program = _fixture(job, example=True)
	work = ops.case.cwd
	(work / "resolve.xlls").write_text(
		# LLVM preserves incomplete escapes in names, including a final backslash.
		'%"a\\q" = type { i32 }\n%"b\\5C1z" = type { i32 }\n%"c\\5C" = type { i32 }\n'
		'declare void @slashes(%"a\\5Cq", %"a\\\\q", %"b\\1z", %"c\\")\n'
		"%Node = &struct { next: ptr(%Link), bytes: [&Size::Count x ptr(%Raw)] }\n"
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
	(work / "resolve-child.xlls").write_text(
		'%Pair = type { i32 }\n%"Qu\\6Fted" = &struct {}\n'
		'%0 = &struct {}\n%"0" = &struct {}\n'
		"%Link = &struct { back: ptr(%Node) }\n%Raw = type opaque\n"
		"%A = &struct { n: i8 }\n%B = &struct { n: i8 }\n"
		"&enum Size { Base = 3, Count }\n&const Length = 5\n"
		"define {[4x ptr(%Node)],ptr} @forward([4 x ptr(%Link)] ~copy,\n"
		"  &ref [5 x i8] ~array, &ref [5 x i8] ~other) { invalid &Missing }\n"
	)
	ops.execute(program, stdout=b"", stderr=b"")
	# Self-inspection exercises the compiler's complete real include graph.
	ops.execute(program, ops.config.root / compiler_root, ops.bindings[1], timeout=20)
	path = work / "resolve-invalid.xlls"
	child = work / "resolve-first.xlls"
	for source, diagnostic in (
		("&const Bad = '\\q'", b":1:14: error[invalid_constant_value]: invalid constant value"),
		("declare ptr(%Missing) @f()", b":1:13: error[unknown_named_type]: unknown named type"),
		("%A = &struct { a: [&Absent x i8] }", b":1:20: error[unknown_symbolic_count]: unknown symbolic count"),
		("&const Bad = -1\ndeclare void @f([&Bad x i8])", b":2:18: error[invalid_symbolic_count]: invalid symbolic count"),
	):
		# Check use-site locations even inside erased return annotations.
		path.write_text(source + "\n")
		result = ops.execute(program, path, status=1, inputs=[path])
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
		('%Pair = &struct { a: i32 }', '%"Pair" = &struct { b: i8 }', "duplicate_type_definition", "duplicate type definition", 1, 1),
		('%"P\\61ir" = &struct {}', '%Pair = &struct {}', "duplicate_type_definition", "duplicate type definition", 1, 1),
		('declare ptr(i32) @f()', 'declare ptr(i8) @"f"()', "conflicting_function_signatures", "conflicting function signatures", 18, 17),
		('declare ptr(i32) @"\\66"()', 'declare ptr(i8) @f()', "conflicting_function_signatures", "conflicting function signatures", 18, 17),
		("%A = &struct {}", "%A = &struct {}", "duplicate_type_definition", "duplicate type definition", 1, 1),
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
		result = ops.execute(program, path, status=1, inputs=[path, child])
		error = f"resolve-invalid.xlls:2:{later}: error[{code}]: {message}".encode()
		note = f"resolve-first.xlls:1:{original}: note: first declaration here".encode()
		if result.returncode != 1 or error not in result.stderr or note not in result.stderr:
			# Both source sites must survive inclusion and index growth.
			sys.exit(f"native_resolve: unexpected conflict for {second!r}: {result}")


def native_edges():
	"""Compare physical directive ranges in discovery and both inspection formats."""
	helper = build / "native_edges.bc"
	subprocess.run([compiler, "build", "tests/native/native_edges.xlls", *binding_args(), "-o", helper], check=True)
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
		files[5].write_text('&binding c <stdlib.h>\n&include "./sub/common.ll"\n')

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
		env = os.environ.copy()
		trace = subprocess.check_output([llvm / "lli", helper, files[0], files[5]], env=env, timeout=15)
		actual = [tuple(map(int, row.split())) for row in trace.splitlines()]
		# A second provider may replay common.ll without duplicating its nested edge.
		if actual != expected:
			sys.exit(f"native_edges: expected {expected}, got {actual}")

		# Compare the two projections against independently located physical sites.
		args = [build / "xllc", "inspect", files[0], "-I", files[5]]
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
