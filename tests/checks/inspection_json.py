# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check source navigation and diagnostic facts across text and JSON rendering."""

from pathlib import Path
import subprocess
import sys

from runner.discovery import legacy
from runner.legacy import case_diagnostics
from runner.operations import binding_args, report
from runner.plan import groups
from runner.rejections import case_sources
from runner.support import build, compiler, inspect_json, llvm, selected


def registered():
	"""Retain the generic diagnostic table and bindings for the report fixture."""
	return groups(legacy(native_inspect_json, "inspect_generics"), native=True, bindings=True)


def inspect_generics(path):
	"""Bind only the next declaration and compare its interface before erasure."""
	folder = Path("tests/fixtures/inspect_generics")
	inputs = case_sources(folder.name, folder)
	path.write_text(inputs.pop("interface"))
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
	# Duplicate binders, escaped variables and conflicting signatures cite the later occurrence.
	positions = {
		"duplicate": (1, 13), "escaped": (3, 21), "dynamic-member": (2, 29), "reference-mode": (4, 14),
		"binder-order": (4, 11), "pointer-depth": (4, 11), "binder-count": (4, 11),
	}
	expected = case_diagnostics(folder.name, folder, inputs)
	for name, source in inputs.items():
		# Exercise invalid binders and mismatches with identical erased pointers.
		code, site = expected[name]
		path.write_text(source)
		error, = inspect_json(path, 1)["diagnostics"]
		data = source.encode()
		location = error["location"]
		start = location["range"][0]
		point = data.count(b"\n", 0, start) + 1, start - data.rfind(b"\n", 0, start)
		if (error["code"] != code or not error.get("help") or selected(data, location) != site
				or point != (location["line"], location["column"])
				or data.count(site.encode()) > 1 and point != positions.get(name)):
			# The selected bytes and reported coordinates must identify the same authored token.
			sys.exit(f"inspect_generics: {name} expected {code} at {site!r} in\n{source}got {error}")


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
	child.write_bytes(('; 雪\r\n%Node = &struct { next: ptr(%Node) }\r\n'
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
	if (width["value"] != "3" or selected(data, node) != "%Node = &struct { next: ptr(%Node) }" or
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
	root.write_text("%Bad = &struct { a: i8, b: i8, b: i32 }\n")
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
	subprocess.run([compiler, "build", "tests/native/native_report.xlls", *binding_args(), "-o", output], check=True)
	error, = report(subprocess.run([llvm / "lli", output], capture_output=True, timeout=10), 1)["diagnostics"]
	if error["data"] != {"original": '"\\\0\n', "offset": -42} or error.get("data_truncated") is not True:
		# The first value survives rejection of the duplicate integer key.
		sys.exit(f"incorrect incomplete facts: {error}")
