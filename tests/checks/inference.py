# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check inference, local type queries, aliases and substitution against explicit types."""

from pathlib import Path
import subprocess
import sys
import tempfile

from checks.bootstrap_generics import check_append
from runner.legacy import case_diagnostics
from runner.operations import binding_args, compile_ir, report
from runner.rejections import case_sources, cases as rejection_cases, check_type_rejection
from runner.support import build, inspect_json, llvm, selected


driver = build / "xllc"


def native_inferred_bindings():
	"""Check local scope, destination evidence and single evaluation against explicit calls."""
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
	compile_ir(ir, output, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# The runtime trace checks order, copy independence and active binding updates.
		sys.exit("native_inferred_bindings: incorrect result")

	pilot = Path("tests/fixtures/pilot")
	inferred = subprocess.check_output([driver, "expand", pilot / "collections.xlls", *binding_args()], timeout=15)
	if inferred != subprocess.check_output([driver, "expand", pilot / "receiver.xlls", *binding_args()], timeout=15):
		# Inferring an erased local must preserve the independent pre-growth snapshot.
		sys.exit("native_inferred_bindings: changed erased snapshot")
	check_append(inferred)

	sources, expected = rejection_cases("native_inferred_bindings", Path("tests/fixtures/inferred_bindings"))
	for case, body in sources.items():
		code, site = expected[case]
		source.write_text(body)
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Retain the problematic initializer or path alongside a concrete correction.
			sys.exit(f"native_inferred_bindings: {case} expected {code} at {site!r} for\n{body}got {error}")


def native_nested_inference():
	"""Compare nested decisions with explicit layouts and preserve original diagnostic spans."""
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
	compile_ir(ir, output, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# The runtime trace covers evaluation order, widths and sibling completion.
		sys.exit("native_nested_inference: wrong layout or repeated effect")

	folder = Path("tests/fixtures/nested_inference")
	inputs = case_sources(folder.name, folder)
	seed = inputs.pop("chain")

	def nested(depth):
		"""Generate both sides of the depth limit from the same probe."""
		return seed.replace("@id(42)", "@id(" * depth + "42" + ")" * depth)

	# A long chain must finish within one discovery and one completion per call.
	source.write_text(nested(63))
	chain = subprocess.check_output([driver, "expand", source], timeout=15)
	if chain.count(b"call void @id(") != 63:
		# Each nested result needs one independent output slot and invocation.
		sys.exit("native_nested_inference: incomplete or repeated call chain")
	check_type_rejection(driver, source, "chain", nested(65), "expression_depth", "@id(42)")
	# Distinguish callee and argument uses from their declarations in the shared signature.
	positions = {
		"opaque-select": (19, 40), "no-evidence": (19, 6), "later-binding": (19, 6), "hidden-result": (19, 12),
		"conflicting-arguments": (19, 26), "conflicting-result": (19, 32), "pointer-width": (19, 28),
	}
	origins = {
		"conflicting-arguments": ("%small", (19, 18)), "conflicting-result": ("@id(%small)", (19, 19)),
		"default-width": ("@id('*')", (19, 14)), "pointer-width": ("@pass(%short)", (19, 13)),
	}
	expected = case_diagnostics(folder.name, folder, inputs)
	for name, body in inputs.items():
		# The first constraint remains visible even if the second operand conflicts.
		check_type_rejection(driver, source, name, body, *expected[name], position=positions.get(name), origin=origins.get(name))


def native_local_queries():
	"""Check unevaluated local types, array counts and source-qualified layouts."""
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
	compile_ir(ir, output, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# A misplaced load through a null pointer also fails the runtime check.
		sys.exit("native_local_queries: incorrect query result")

	source = build / "local-query-cases.xlls"
	# Reject a shared name before testing its layout, even with identical types.
	for query in ("typeof", "sizeof", "alignof", "len"):
		expr = f"&{query}(%Same)"
		instruction = f"alloca {expr}" if query == "typeof" else f"add i64 {expr}, 0"
		body = ('%Same = &alias [2 x i16]\ndefine void @probe([2 x i16] %"Same") {\n'
			f" %result = {instruction}\n ret void\n}}\n")
		error = check_type_rejection(driver, source, query, body, "ambiguous_query_name", "%Same",
			position=(3, body.splitlines()[2].index("%Same") + 1), origin=("%Same", (1, 1)))
		value = error["secondary"]["location"]
		if (selected(body.encode(), value) != '%"Same"' or value["line"] != 2
				or "rename" not in error["help"] or "alias" not in error["help"]):
			# The value location must retain its authored quotes and a usable fix.
			sys.exit(f"native_local_queries: incomplete ambiguity diagnostic for {query}: {error}")
	# The text renderer should identify both declarations beside one error.
	text = subprocess.run([driver, "check", source], capture_output=True, timeout=15)
	if (text.returncode != 1 or b":1:1: note: type declared here" not in text.stderr
			or b"note: SSA value declared here" not in text.stderr):
		sys.exit(f"native_local_queries: missing declaration notes: {text}")
	# A dominating block can precede or follow the use in the source file.
	for annotation in ("", ": i32"):
		init = f'init:\n %"X"{annotation} = add i32 1, 2\n br label %use\n'
		for query in ("typeof", "sizeof", "alignof", "len"):
			expr = f"&{query}(%X)"
			instruction = f"alloca {expr}" if query == "typeof" else f"add i64 {expr}, 0"
			use = f"use:\n %out = {instruction}\n ret i32 %X\n"
			for blocks in (init + use, use + init):
				# Changing textual order leaves the control-flow edges intact.
				body = "%X = &alias [4 x i16]\ndefine i32 @f() {\nentry:\n br label %init\n" + blocks + "}\n"
				lines = body.splitlines()
				row = lines.index("use:") + 2
				error = check_type_rejection(driver, source, query, body, "ambiguous_query_name", "%X",
					position=(row, lines[row - 1].index("%X") + 1), origin=("%X", (1, 1)))
				value = error["secondary"]["location"]
				if (selected(body.encode(), value) != '%"X"' or value["line"] != lines.index("init:") + 2
						or value["column"] != 2):
					# Both block orders must identify the definition rather than its return use.
					sys.exit(f"native_local_queries: wrong SSA site in {body}: {error}")
	# An inaccessible type and an expired condition binding each leave one option.
	with tempfile.TemporaryDirectory(dir=build) as directory:
		root = Path(directory) / "scope.xlls"
		(root.parent / "hidden.xlls").write_text("private %Hidden = &alias i32\n")
		root.write_text('&include "hidden.xlls"\n%Value = &alias [4 x i16]\ndeclare ?i32 @opt()\n'
			'define i64 @scope([2 x i8] %Hidden) {\n &if %Value = @opt() {}\n'
			' %size = add i64 &len(%Hidden), &len(%Value)\n ~slot: %Value = zeroinitializer\n'
			' %copy: %Value = load %Value, ptr &addr(~slot)\n &ret %size\n}\n')
		if b"%size = add i64 2, 4" not in subprocess.check_output([driver, "expand", root], timeout=15):
			# The first length uses a value and the second uses a type.
			sys.exit("native_local_queries: incorrect query visibility")
	# A native type and a same-named SSA parameter stay independent outside queries.
	raw = b"%Raw = type { i32 }\ndefine i32 @raw(i32 %Raw) {\n %p = alloca %Raw\n ret i32 %Raw\n}\n"
	source.write_bytes(raw)
	if subprocess.check_output([driver, "expand", source], timeout=15) != raw:
		# Ordinary LLVM operands must never invoke the managed query resolver.
		sys.exit("native_local_queries: changed native namespaces")
	# These query operands also occur in the declarations above the probe body.
	positions = {
		"raw-typeof": (8, 13), "raw-ssa": (8, 14), "pointer-index": (8, 19), "index-width": (8, 23),
		"raw-index": (8, 22), "call-index": (8, 21), "call-size": (8, 14),
	}
	inputs, expected = rejection_cases("native_local_queries", Path("tests/fixtures/local_queries"))
	for name, body in inputs.items():
		# Check the authored operand and its guidance before LLVM verification.
		check_type_rejection(driver, source, name, body, *expected[name], position=positions.get(name))


def native_local_aliases():
	"""Check alias lifetime, canonical type identity and native name isolation."""
	path = Path("tests/native/local_aliases.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	if (b"&alias" in ir or b"%increment = add i16 %Shared, 1" not in ir or
			b"%Element = add i32 20, 22" not in ir or
			b"call i64 @width(i64 %xllc.size.1, i64 %xllc.align.1)" not in ir):
		# Local types are transparent and never rename a same-spelled SSA use.
		sys.exit("native_local_aliases: lost native spelling or binder identity")
	aliases = [item["name"] for item in inspect_json(path)["declarations"] if item["kind"] == "alias"]
	if aliases != ["%Word", "%Link"]:
		# Inspection owns the written module interface only.
		sys.exit(f"native_local_aliases: unexpected module aliases: {aliases}")
	output = build / "local-aliases.bc"
	compile_ir(ir, output, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# Both sibling arms, a nested scope and the post-loop use must agree.
		sys.exit("native_local_aliases: incorrect result")

	source = build / "local-alias-cases.xlls"
	# Force growth after capturing an outer type, then reuse the inner table slots.
	chain = "".join(f" %A{i} = &alias %A{i - 1}\n" for i in range(1, 96))
	source.write_text("define i64 @large() {\n %A0 = &alias i32\n &if true {\n" + chain +
		" %saved: %A95 = add i32 1, 2\n }\n %A1 = &alias i8\n &ret &sizeof(&typeof(%saved))\n}\n")
	grown = subprocess.check_output([driver, "expand", source], timeout=15)
	if b"getelementptr (i32, ptr null, i32 1)" not in grown:
		# The function-wide annotation outlives the arm that provided its alias.
		sys.exit("native_local_aliases: alias array growth changed a saved type")

	# The inner duplicate has three earlier matching spellings, only one is its declaration.
	positions = {
		"old-prefix": (13, 1), "alias-raw": (15, 25),
		"inner-duplicate": (16, 2), "duplicate": (14, 1), "quoted-duplicate": (14, 1), "after-label": (16, 1),
		"native-name": (13, 1), "alias-name": (13, 1), "generic-name": (13, 1), "generic-alias": (13, 1),
		"self-reference": (13, 13), "forward-reference": (13, 17), "raw-query": (13, 21),
		"local-parameter": (13, 3), "generic-binder": (13, 1), "dynamic-array": (14, 10),
		"sibling-arm": (13, 41), "loop-scope": (14, 5),
	}
	origins = {
		"inner-duplicate": ("%A", (15, 2)), "duplicate": ("%A", (13, 1)),
		"quoted-duplicate": ('%"A"', (13, 1)), "after-label": ("%A", (13, 1)),
		"native-name": ("%Native", (2, 1)), "alias-name": ("%Word", (3, 1)),
		"generic-name": ("%Box", (5, 1)), "generic-alias": ("%Link", (7, 1)),
		"alias-arguments": ("%A", (13, 1)),
	}
	inputs, expected = rejection_cases("native_local_aliases", Path("tests/fixtures/local_aliases"))
	for name, body in inputs.items():
		# Reject unresolved targets at the declaration even if nobody uses them.
		error = check_type_rejection(driver, source, name, body, *expected[name],
			position=positions.get(name), origin=origins.get(name))
		if name == "old-prefix" and "%Name = &alias Type" not in error["help"]:
			# Direct authors to the accepted form even when the target itself is valid.
			sys.exit(f"native_local_aliases: missing prefix correction: {error}")


def native_type_substitution():
	"""Verify pure native edits, inspected source ranges and erased layout errors."""
	path = Path("tests/native/type_substitution.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	for fragment in (
		b"%Data = type { i32, [2 x ptr] }", b"%Native = type { i32, ptr }",
		b"@list = constant [2 x i32] [ i32 41, i32 42 ]",
		b'@"&typeof(%Missing)" = constant [11 x i8] c"&typeof(%x)"',
		b"comment keep &typeof(%Missing) and &typeof(%missing).",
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
		if selected(path.read_bytes(), typ) != "&typeof(%Word)" or typ["llvm"] != "i32":
			sys.exit(f"native_type_substitution: lost signature range: {typ}")
	output = build / "type-substitution.bc"
	compile_ir(ir, output, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# The global, phi and explicitly typed native call must agree.
		sys.exit("native_type_substitution: incorrect result")

	source = build / "type-substitution-cases.xlls"
	# Import resolution selects the qualified name while each adjacent type has its own edit.
	folder = Path("tests/fixtures/type_substitution")
	inputs = case_sources(folder.name, folder)
	source.write_text(inputs.pop("qualified"))
	calls = subprocess.check_output([driver, "expand", source, *binding_args()], timeout=15)
	if b"@address = global ptr @strlen" not in calls or b"call i64 @strlen(ptr %" not in calls or calls.count(b"load ptr") != 1:
		# The call requires one load and the global needs only a constant address.
		sys.exit(f"native_type_substitution: qualified operand edits: {calls!r}")
	compile_ir(calls, output, timeout=15)

	expected = case_diagnostics(folder.name, folder, inputs)
	for name, body in inputs.items():
		# The array uses the local alias one line after its declaration.
		position = (4, 29) if name == "dynamic-array" else None
		error = check_type_rejection(driver, source, name, body, *expected[name], position=position)
		# Both declaration and instruction sites should suggest the same syntax.
		if error["code"] == "removed_type_marker" and "&typeof(Type)" not in error["help"]:
			sys.exit(f"native_type_substitution: missing migration hint: {error}")
