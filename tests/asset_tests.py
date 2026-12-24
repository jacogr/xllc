# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise embedded assets, slice inventories and byte queries."""

import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

from rejection_tests import cases as rejection_cases
from runner.operations import binding_args
from runner_support import bootstrap, build, llvm, report, selected, unique


def asset_paths(folder, entry):
	"""Create the shared nested directory and resolve paths outside the source tree."""
	base = Path(folder).resolve()
	nested = base / "nested"
	nested.mkdir()
	return base, nested, base / entry


def reported(args, path, status, *, timeout):
	"""Require a fresh, duplicate-free report independently of the ordinary command output."""
	path.write_bytes(b"")
	result = subprocess.run(args, capture_output=True, timeout=timeout)
	if result.returncode != status or ("--json" in args and result.stderr):
		# JSON diagnostics belong on stdout even when loading fails.
		sys.exit(f"unexpected asset command result: {result}")
	return result.stdout, json.loads(path.read_bytes(), object_pairs_hook=unique)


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


def check_byte_defaults(base, driver):
	"""Check managed byte arguments in both translators and query their layouts natively."""
	root = base / "bytes.xlls"
	asset = base / "input.bin"
	template = br'''%Bytes = &struct { data: ptr(i8), len: i64 }
@raw = constant [2 x i8] c"&\22"
; Check the logical length, any embedded zero and the backing terminator.
define i1 @slice(%Bytes %bytes, i64 %count) {
	; A slice counts authored zeroes but excludes the extra terminator.
	&if icmp ne i64 %bytes/len, %count { &ret false }
	; Even an empty literal has a readable backing zero.
	&if icmp ne i8 %bytes/data[%count], 0 { &ret false }
	; Nonempty inputs include an authored zero between two other bytes.
	&if icmp ne i64 %count, 0 { &ret icmp eq i8 %bytes/data[1], 0 }
	&ret true
}
; Only z passes a pointer directly.
define i1 @pointer(ptr(i8) %data, i64 %count) {
	&ret icmp eq i8 %data[%count], 0
}
; Compare inline and file representations in the same managed calls.
define i32 @main() {
'''
	for data, payload in ((b"", b""), (b"A\0B", br"A\00B")):
		# Rebuild the same module against both snapshots, including the empty file.
		asset.write_bytes(data)
		body = bytearray(template)
		queries = bytearray()
		for prefix in (b"", b"s", b"z"):
			# Only the explicit pointer spelling uses the scalar ABI.
			name, shape = (b"pointer", b"ptr") if prefix == b"z" else (b"slice", b"%Bytes")
			for operand in (b'&' + prefix + b'"' + payload + b'"', b'&embed ' + prefix + b'"input.bin"'):
				# Keep native-only layout and length queries outside the shared program.
				body.extend(b' ; Check the managed argument.\n &if !@%s(%s, %d) { &ret 1 }\n' % (name, operand, len(data)))
				queries.extend(b' ; Count the payload alone.\n &if icmp ne i64 &len(%s), %d { &ret 2 }\n' % (operand, len(data)))
				queries.extend(b' ; Compare the ABI size.\n &if icmp ne i64 &sizeof(%s), &sizeof(%s) { &ret 3 }\n' % (operand, shape))
		end = b' &ret 42\n}\n'
		root.write_bytes(body + end)
		check_embedded_program(root, [root, asset])
		root.write_bytes(body + queries + end)
		output = base / "queries.bc"
		subprocess.run([build / "xllc", "build", root, "-o", output], check=True, timeout=15)
		if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
			# Layout and payload length are independent of one another.
			sys.exit("bootstrap_embed: byte query mismatch")
	for statement, code in ((b'@take(&"x")', "argument"), (b'~p: ptr(i8) = &s"x"', "storage"),
			(b'@take(ptr(i8) &"x")', "storage"), (b'&ret &embed "input.bin"', "return")):
		# Require migration help without losing the native mismatch category.
		root.write_bytes(b'declare void @take(ptr(i8))\ndefine ptr(i8) @f() {\n ' + statement + b'\n}\n')
		result = subprocess.run([build / "xllc", "check", root, "--json"], capture_output=True, timeout=15)
		error = json.loads(result.stdout)["diagnostics"][0]
		if result.returncode != 1 or error["code"] != code + "_type_mismatch" or '&z"' not in error["help"]:
			# A destination cannot silently coerce a slice into a pointer.
			sys.exit(f"bootstrap_embed: missing pointer advice: {error}")
		try:
			driver["expand"](driver["read_module"](root))
		except ValueError as exc:
			# Require the bootstrap to diagnose the same representation conflict.
			if '&z"' not in str(exc):
				# Preserve unrelated failures for investigation.
				raise
		else:
			# LLVM assembly must not be needed to reject a managed mismatch.
			sys.exit(f"bootstrap_embed: bootstrap accepted {statement!r}")


def bootstrap_embed():
	"""Assemble nested slice constants and compare both stages' dependency records."""
	fixtures = Path("tests/fixtures/bootstrap/embed")
	driver = runpy.run_path(bootstrap)
	with tempfile.TemporaryDirectory(dir=build, prefix="bootstrap-embed-") as folder:
		base, nested, root = asset_paths(folder, "main.xlls")
		data = nested / "data.xlls"
		shutil.copyfile(fixtures / root.name, root)
		shutil.copyfile(fixtures / "nested" / data.name, data)
		binary = nested / "binary"
		empty = nested / "empty"
		binary.write_bytes(b'\x00\xff"\\')
		empty.write_bytes(b"")
		check_embedded_program(root, [root, data, binary, empty])
		check_byte_defaults(base, driver)
		# Terminated embeds must stay pointers regardless of the inline default.
		module = driver["read_module"](root)
		if b'ptr &z"' not in module:
			# Catch an incorrect substitution before assembling the aggregate.
			sys.exit("bootstrap_embed: missing explicit pointer prefix")
		ir = driver["expand"](module)
		if b"call %Span (i8) @empty" not in ir or b'; &embed "missing" and &typeof(%Missing)' not in ir:
			# Raw function types and commented markers must survive unchanged.
			sys.exit("bootstrap_embed: rewrote unmarked syntax")
		# A retired substitution requires a correction before LLVM assembly.
		try:
			driver["expand"](b"@bad = constant &type(i32) 42\n")
		except ValueError as error:
			# Preserve unrelated bootstrap failures.
			if "&typeof(Type)" not in str(error):
				raise
		else:
			sys.exit("bootstrap_embed: accepted retired type substitution")
		try:
			driver["expand"](data.read_bytes().split(b"@entries")[0] + b"@bad = constant &typeof(%Span(T)) zeroinitializer\n")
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
		base, sub, root = asset_paths(folder, "root.xlls")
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
			raw, doc = reported([driver, "inspect", root, "--json", "--report", report], report, status, timeout=10)
			return json.loads(raw, object_pairs_hook=unique), doc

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
		base, nested, root = asset_paths(folder, "main.xlls")
		leaf = nested / "leaf.xlls"
		asset = nested / "binary"
		empty = nested / "empty"
		output = base / "program.bc"
		deps = base / "program.d"
		asset.write_bytes(bytes(range(256)))
		empty.write_bytes(b"")
		(nested / "alias").symlink_to(asset)
		leaf.write_bytes(br'''%Bytes = &struct { data: ptr(i8), len: i64 }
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
		subprocess.run([driver, "build", "tests/native/native_assets.xlls", *binding_args(), "-o", helper], check=True)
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
		work, nested, main = asset_paths(folder, "main.xlls")
		part = nested / "part.xlls"
		leaf = nested / "leaf.xlls"
		asset = nested / "data.bin"
		asset.write_bytes(b"A\0B\xff\0")
		empty = work / "empty.bin"
		empty.write_bytes(b"")
		report = work / "report.json"
		output = work / "app.bc"
		deps = work / "app.d"
		main.write_bytes(br'''%Packet = &struct { data: [&Size x i8], tag: [&Tag.Size x i8] }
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
			return reported([driver, command, "--report", report, main, *args], report, status, timeout=20)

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
		base, nested, root = asset_paths(folder, "main.xlls")
		names = nested / "names.xlls"
		report = base / "report.json"
		output = base / "main.bc"
		(nested / "data").write_bytes(b"A\0B")
		(nested / "unused").write_bytes(b"SECRET_PAYLOAD")
		definitions = br'''&const File.Data = &embed  "data"
&const File.Alias = &embed s"./data"
&const File.Z = &embed z"data"
&const Inline = &"I\00\22\\\FF"
&const Pointer = &z"plain"
&const Empty = &z""
&const Unused = &embed "unused"
&const Ignored = &s"unused inline"
&const Size = 3
&const Char = 'A'
&enum Code { First = 4, Second }
'''
		names.write_bytes(definitions)
		root.write_bytes(br'''%Bytes = &struct { data: ptr(i8), len: i64 }
@global = private constant %Bytes &File.Data
@inline = private constant %Bytes &Inline
@pointer = private constant ptr &Pointer
@empty = private constant ptr &Empty
@counts = private constant [&Size x i8] [i8 &Char, i8 &Code::First, i8 &Code::Second]
; The global, this function and the direct embed must agree.
define ptr @address() { &ret &File.Z }
; The slice is supplied in the named return type context.
define %Bytes @bytes() { ret %Bytes &File.Alias }
; A named record supplies the parameter context for a byte constant.
define i64 @count(%Bytes %bytes) { &ret %bytes/len }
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
	; The unprefixed inline constant also works as a managed argument.
	%n = @count(&Inline)
	; The managed call observes the same length as the global.
	&if icmp ne i64 %n, 5 { &ret 7 }
	; A named inline constant owns one backing across workers.
	&if icmp ne ptr %i/data, %j/data { &ret 5 }
	; Escaped quote, backslash and high byte each count once.
	&if icmp ne i64 %i/len, 5 { &ret 6 }
	&ret 0
}
''')

		def run(command, *args, status=0):
			"""Keep ordinary results independent of the versioned report."""
			return reported([driver, command, root, *args, "--report", report], report, status, timeout=15)

		raw, doc = run("inspect", "--json")
		view = json.loads(raw, object_pairs_hook=unique)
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
		sources, expected = rejection_cases("native_named_bytes", Path("tests/fixtures/named_bytes"))
		for case, source in sources.items():
			code, site = expected[case]
			if site != "-":
				# This table checks the primary code without a source selection.
				sys.exit(f"native_named_bytes: {case} expected '-' for {code}, got {site!r}")
			# Preserve the original EOF immediately after the last token.
			root.write_bytes(source.removesuffix("\n").encode())
			stdout, failure = run("expand", status=1)
			if stdout or failure["diagnostics"][0]["code"] != code:
				# Failed emission must never publish a partially expanded module.
				sys.exit(f"native_named_bytes: {case} expected {code} for {source!r}: {failure}")
