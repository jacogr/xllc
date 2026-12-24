# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Opaque handle composition, layout diagnostics and provider navigation."""

import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile

from runner.operations import bootstrap, compile_ir, report, unique
from runner.profiles import snippets
from runner.support import build, selected


def bootstrap_opaque_types(driver, work, sources):
	"""Assemble the same composed handles through Python and the native compiler."""
	script = work / bootstrap
	script.parent.mkdir()
	shutil.copyfile(bootstrap, script)
	python = runpy.run_path(str(script))
	headers = work / "bindings"
	headers.mkdir()
	env = os.environ.copy()
	root = work / "main.xlls"
	left, right = headers / "a.xlls", headers / "b.xlls"
	layout = b"%FILE = type opaque\n"
	comment = b"; %FILE = type opaque"
	string = b'@"%FILE = type opaque" = constant i8 0'
	left.write_bytes(sources["bootstrap-a"])
	right.write_bytes(sources["bootstrap-b"])
	body = sources["body"]
	for edges in (sources["includes"].splitlines(True), sources["imports"].splitlines(True)):
		# Keep ordinary includes unmarked and register only the angle-import variant.
		flags = []
		if edges[1].startswith(b"&import"):
			right.write_bytes(b"&binding c <b.h>\n" + right.read_bytes())
			flags = ["-I", right]
		for order in (1, -1):
			root.write_bytes(b"".join(edges[::order]) + body)
			deps = {}
			source = python["read_module"](root, deps, registrations=flags[1:])
			if list(deps) != list(dict.fromkeys(map(str, [root, *flags[1:]] + [left, right][::order]))) or b"; retain this comment" not in source:
				# Removing repeated tokens must preserve dependencies and intervening comments.
				sys.exit(f"bootstrap opaque: traversal or trivia lost {deps} {source!r}")
			native = subprocess.check_output([driver, "expand", root, *flags], env=env, timeout=15)
			for ir in (python["expand"](source), native):
				if comment not in ir or string not in ir or ir.count(b"opaque") != 3:
					# One declaration and two lookalikes must survive in either order.
					sys.exit(f"bootstrap opaque: wrong surviving text {ir!r}")
				compile_ir(ir, os.devnull, timeout=15)
	root.write_bytes(sources["includes"])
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
	for other in (b"%FILE = type { i8 }\n", b"%FILE = &struct { n: i8 }\n"):
		right.write_bytes(other)
		ir = python["expand"](python["read_module"](root))
		result = compile_ir(ir, os.devnull, check=False, timeout=15)
		if not result.returncode or b"redefinition" not in result.stderr:
			# Mixed layouts still reach LLVM as conflicting definitions.
			sys.exit(f"bootstrap opaque: lost layout conflict {ir!r}")
	raw = sources["nonpublic"]
	left.write_bytes(raw)
	right.write_bytes(raw)
	if python["read_module"](root).count(raw) != 2:
		# Numbered slots and nonpublic spellings remain untouched.
		sys.exit("bootstrap opaque: changed unrelated declarations")
	root.write_bytes(layout * 2)
	if python["read_module"](root) != layout * 2:
		# Standalone inputs still reach LLVM verbatim.
		sys.exit("bootstrap opaque: changed standalone input")


def opaque_layouts(driver, work, fixture, sources):
	"""Require managed layout errors at the operation with the opaque declaration attached."""
	root = work / "layout.xlls"
	cases = snippets(fixture / "layouts.xlls")
	expected = json.loads((fixture / "expected.json").read_text(), object_pairs_hook=unique)
	if not cases or cases.keys() != expected.keys():
		# A missing operation or expectation would lose a diagnostic range check.
		sys.exit(f"opaque_layouts: unmatched cases {sorted(cases.keys() ^ expected.keys())}")
	for name, source in cases.items():
		# Check expansion independently of LLVM and validate both JSON ranges.
		site, owner = expected[name]
		root.write_bytes(source)
		result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
		if result.returncode != 1 or result.stdout or b"error[unsized_type]" not in result.stderr:
			# No partial module should reach the assembler.
			sys.exit(f"opaque_layouts: accepted {source!r} or wrong error {result}")
		result = subprocess.run([driver, "check", root, "--json"], capture_output=True, timeout=15)
		error = report(result, 1)["diagnostics"][0]
		primary = error["location"]
		related = error["related"]["location"]
		if (error["code"] != "unsized_type" or Path(primary["path"]) != root or
				selected(source, primary) != site or Path(related["path"]) != work / owner or
				related["range"] != [0, 5] or "pointer" not in error["help"] or "handle" not in error["help"]):
			# The use and the actual declaration must be actionable even through aliases.
			sys.exit(f"opaque_layouts: {name} expected {site!r} and {owner}, got {error}")

	root.write_bytes(sources["pointers"])
	ir = subprocess.check_output([driver, "expand", root], timeout=15)
	compile_ir(ir, os.devnull, timeout=15)
	raw = sources["raw"]
	root.write_bytes(raw)
	if subprocess.check_output([driver, "expand", root], timeout=15) != raw:
		# Raw LLVM operations still pass through to LLVM's own verifier.
		sys.exit("opaque_layouts: changed raw load")


def native_opaque_types():
	"""Share public opaque identities without sharing access between files."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build) as folder:
		work = Path(folder).resolve()
		fixture = Path("tests/fixtures/native_opaque_types")
		sources = snippets(fixture / "sources.xlls")
		bootstrap_opaque_types(driver, work, sources)
		env = os.environ.copy()
		flags = []
		root = work / "main.xlls"
		left, right = work / "a.xlls", work / "b.xlls"
		layout = "%FILE = type opaque\n"
		maker = sources["a.xlls"].decode()
		taker = sources["b.xlls"].decode()
		left.write_text(maker)
		right.write_text(taker)
		opaque_layouts(driver, work, fixture, sources)
		body = sources["body"].decode()
		raw = sources["global"].decode()
		qualified_body = sources["qualified"].decode()

		def accept(source):
			"""Require a single layout in valid LLVM output."""
			root.write_text(source)
			ir = subprocess.check_output([driver, "expand", root, *flags], env=env, timeout=15)
			if ir.count(b"type opaque") != 1:
				# LLVM acceptance alone would miss a dropped, unused layout.
				sys.exit(f"native_opaque_types: wrong layout count {ir!r}")
			compile_ir(ir, os.devnull, timeout=15)

		def reject(source, code, path=root):
			"""Check the first diagnostic at the offending physical source."""
			root.write_text(source)
			result = subprocess.run([driver, "check", root, *flags, "--json"], env=env, capture_output=True, timeout=15)
			error = report(result, 1)["diagnostics"][0]
			if error["code"] != code or Path(error["location"]["path"]) != path:
				# A provider failure could otherwise mask an invalid consumer.
				sys.exit(f"native_opaque_types: expected {code} at {path}, got {error}")
			return error

		def inspect(*args, status=0):
			"""Collect one complete inspection report from the current root."""
			result = subprocess.run([driver, "inspect", root, *flags, *args, "--json"], env=env, capture_output=True, timeout=15)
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
			uses = sources["typed"].decode()
			navigation("".join(imports[::order]) + uses, [(root, "selective", right)], [("%FILE", right)])
			namespaces = ['&import "a.xlls" as a\n', '&import "b.xlls" as b\n']
			uses = qualified_body
			navigation("".join(namespaces[::order]) + uses, [(root, "namespace", right), (root, "namespace", left)],
				[("%FILE", None), ("a::%FILE", left), ("b::%FILE", right)])
			shared = ("".join(namespaces[::order]) + uses).replace("as a", "as c").replace("as b", "as c")
			root.write_text(shared.replace("a::", "c::").replace("b::", "c::"))
			if len(inspect("--refs", "c::%FILE")["references"]) != 4:
				# Compatible contributors in one namespace denote one type.
				sys.exit("native_opaque_types: missing shared namespace references")
		doc = navigation(sources["direct"].decode(),
			[(root, "direct", right)], [("%FILE", right)])
		if [(s["path"], s["names"]) for s in doc["suggestions"]] != [("b.xlls", ["%FILE"])]:
			# Suggestions must name the included provider.
			sys.exit(f"native_opaque_types: wrong suggestion {doc['suggestions']}")

		accept('&include "a.xlls"\n&include "b.xlls"\n' + raw + body)
		# Mirror the two physical interfaces as independently registered headers.
		a_header, b_header = work / "left", work / "right"
		a_header.write_text("&binding c <a.h>\n" + maker)
		b_header.write_text("&binding c <b.h>\n" + taker)
		flags = ["-I", a_header, "-I", b_header]
		for a, b in (('"a.xlls"', '"b.xlls"'), ("<a.h>", "<b.h>"), ('"a.xlls"', "<b.h>")):
			for order in (1, -1):
				imports = [f"&import {a} {{ @make }}\n", f"&import {b} {{ @take }}\n"]
				functions = "".join(imports[::order])
				accept(functions + body)
				reject(functions + sources["hidden"].decode(), "missing_import")
				reject(functions + raw, "missing_import")
				for selected in ((0,), (1,), (0, 1)):
					lines = imports.copy()
					for index in selected:
						lines[index] = lines[index].replace(" }", ", %FILE }")
					accept("".join(lines[::order]) + raw + body.replace("%v =", "%v: ptr(%FILE) ="))
				qualified = "".join([f"&import {a} as a\n", f"&import {b} as b\n"][::order])
				accept(qualified + qualified_body)
				reject(qualified + raw, "missing_import")

		flags = []
		both = '&import "a.xlls" { @make }\n&import "b.xlls" { @take }\n'
		child = work / "child.xlls"
		child.write_text(both + raw)
		reject(sources["parent"].decode(), "missing_import", child)
		error = inspect("--usage", status=1)["diagnostics"][0]
		if error["code"] != "missing_import" or Path(error["location"]["path"]) != child:
			# A type selection in the root cannot repair an unqualified child use.
			sys.exit(f"native_opaque_types: wrong requester {error}")
		right.write_text(taker.replace("%FILE", "%DIR"))
		reject(both + body, "argument_type_mismatch")
		for concrete in ("type { i8 }", "&struct { n: i8 }"):
			right.write_text(taker.replace("type opaque", concrete))
			reject(both, "duplicate_type_definition", right)
		right.write_text(taker + layout)
		error = reject(both, "duplicate_type_definition", right)
		related = error["related"]["location"]
		if Path(related["path"]) != right or related["line"] != 1 or error["location"]["line"] != 3:
			# The first provider must never mask a duplicate in the second.
			sys.exit(f"native_opaque_types: wrong duplicate spans {error}")
		root.write_text(layout * 2)
		if subprocess.check_output([driver, "expand", root, *flags], env=env, timeout=15) != root.read_bytes():
			# Standalone raw IR retains LLVM's own validation.
			sys.exit("native_opaque_types: standalone IR changed")
