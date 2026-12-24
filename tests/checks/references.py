# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Compare authored reference positions, declaration ownership and text renderings."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from runner.operations import Operations, report, unique
from runner.profiles import snippets
from runner.support import build, selected


def expected_sites(base, rows):
	"""Resolve each fixture-relative path and byte spelling in the current request."""
	return [(base / path, owner, line, column, spelling.encode())
		for path, owner, line, column, spelling in rows]


def reference_sites(doc, lines):
	"""Match each JSON occurrence to its physical source and the corresponding text line."""
	if len(lines) != len(doc["references"]) + 2:
		# Even an unused target has a heading and a summary.
		sys.exit(f"wrong reference listing for {doc['target']}: {lines}")
	previous = (-1, -1)
	for row, line in zip(doc["references"], lines[1:-1], strict=True):
		path = Path(doc["sources"][row["source"]])
		data = path.read_bytes()
		start, end = row["range"]
		owner = doc["declarations"][row["enclosing"]]
		number = data.count(b"\n", 0, start) + 1
		column = start - data.rfind(b"\n", 0, start)
		expected = f'{path}:{number}:{column}  {row["kind"]} in {owner["name"]}'.encode()
		if (line != expected or owner["source"] != row["source"] or (row["source"], start) <= previous
				or not 0 <= owner["range"][0] <= start < end <= owner["range"][1] <= len(data)):
			# Repeated spellings must still have distinct, ordered positions in their own declaration.
			sys.exit(f"wrong reference site for {doc['target']}: {row} {owner} {line!r}, expected {expected!r}")
		previous = row["source"], start
		yield row, (path, owner["name"], number, column, data[start:end])


def annotation_sites(name, doc, lines):
	"""Resolve the authored type, constant or enum member before comparing its uses."""
	target = doc["target"]
	decl = doc["declarations"][target["declaration"]]
	site = decl
	spelling = decl["name"]
	if "member" in target:
		# Member positions are relative to the owning declaration.
		site = decl["members"][target["member"]]
		spelling += "::" + site["name"]
	if (target["name"] != name.removeprefix("ns::") or target["name"].removeprefix("&") != spelling
			or target["target_source"] != decl["source"] or target["target_range"] != site["name_range"]):
		# Qualified names and aliases must navigate to their own physical declarations.
		sys.exit(f"wrong reference target for {name}: {target} {site}")
	sites = []
	for row, site in reference_sites(doc, lines):
		if row["kind"] != "reference":
			# An annotation never contributes a caller.
			sys.exit(f"unexpected annotation role: {row}")
		sites.append(site)
	return target.get("member"), sites


def native_inspect_literal_refs(job):
	"""Check exact constant and member identities without invoking LLVM."""
	case = job.group.case("literals")
	ops = Operations(job, case)
	base = case.cwd
	env = {"PATH": str(base / "no-tools"), "LLVM_BIN": str(base / "no-tools")}
	root, leaf = base / "root.xlls", base / "leaf.xlls"
	fixture = job.group.fixture / "fixtures/native_inspect_literal_refs"
	sources = snippets(fixture / "cases.xlls")
	leaf.write_bytes(sources["leaf.xlls"])
	root.write_bytes(sources["root.xlls"])

	def query(name, status=0):
		"""Compare each selected operand and declaration with its text location."""
		doc = ops.inspect(root, "--refs", name, status=status, env=env)
		if status:
			# A missing member or invalid operand must not yield a successful empty array.
			if doc["diagnostics"][0]["code"] != "unknown_reference_target" or "references" in doc:
				# Reject a coincidental match on the enum or the declaration-only key.
				sys.exit(f"native_inspect_literal_refs: wrong diagnostic {doc}")
			return
		args = [job.group.config.native, "inspect", root, "--refs", name]
		lines = job.run("inspect", args, cwd=base, case=case, env=env, timeout=15).stdout.splitlines()
		return annotation_sites(name, doc, lines)

	cases = json.loads((fixture / "expected.json").read_text(), object_pairs_hook=unique)
	if not cases["targets"] or not cases["invalid"]:
		# Neither successful navigation nor rejection coverage may disappear.
		sys.exit("native_inspect_literal_refs: empty target set")
	for prefix in ("", "ns::"):
		# Selective and namespace imports expose the same physical symbols.
		for name, (member, rows) in cases["targets"].items():
			# Preserve occurrence order, including repeated uses on one line.
			expected = (member, expected_sites(base, rows))
			actual = query(prefix + name)
			if actual != expected:
				# Siblings, strings, registrations and address markers cannot create extra sites.
				sys.exit(f"native_inspect_literal_refs: {name} produced {actual}")
	for invalid in cases["invalid"]:
		# Keep declaration keys and directives outside the operand namespace.
		query(invalid, 1)

	# Keep the original root available for replaying the earlier references.
	root = base / "provider.xlls"
	api = base / "api.xlls"
	root.write_bytes(sources["provider.xlls"])
	api.write_bytes(sources["api.xlls"])
	doc = ops.inspect(root, "--refs", "&Status.Success", env=env)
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
		fixture = Path("tests/fixtures/native_inspect_type_refs")
		sources = snippets(fixture / "cases.xlls")
		leaf.write_bytes(sources["leaf.xlls"])
		root.write_bytes(sources["root.xlls"])

		def check(name, expected):
			"""Compare both projections to exact byte offsets in the original files."""
			args = [driver, "inspect", root, "--refs", name]
			result = subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15)
			doc = report(result, 0)
			text = subprocess.check_output(args, env=env, timeout=15).splitlines()
			if result.stdout != subprocess.check_output([*args, "--json"], env=env, timeout=15):
				# Forward and repeated resolution must not affect observation order.
				sys.exit(f"native_inspect_type_refs: unstable report for {name}")
			member, actual = annotation_sites(name, doc, text)
			if member is not None or actual != expected:
				# Neither the repeated SSA token nor an expanded alias target is a type use.
				sys.exit(f"native_inspect_type_refs: unexpected sites for {name}: {actual}")

		cases = json.loads((fixture / "expected.json").read_text(), object_pairs_hook=unique)
		if not cases["local"] or not cases["imported"]:
			# An unused type has an empty list but must still be queried.
			sys.exit("native_inspect_type_refs: empty target set")
		for name, rows in cases["local"].items():
			# Resolve paths in this private graph before comparing the two renderers.
			check(name, expected_sites(base, rows))
		leaf.write_bytes(sources["node"])
		root.write_bytes(sources["imports"])
		expected = expected_sites(base, cases["imported"])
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
		root.write_bytes(sources["provider.xlls"])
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
			files = set()
			for row, (path, owner, *_) in reference_sites(doc, text.stdout.splitlines()):
				if path != root:
					# Even an imported function is used in the consumer in these fixtures.
					sys.exit(f"native_inspect_refs: unexpected consumer {path} for {row}")
				files.add(row["source"])
				actual.append((owner, row["kind"], *row["range"]))
			callers = {owner for owner, kind, _, _ in actual if kind == "call"}
			summary = ", ".join(f"{n} {label}{'s' if n != 1 else ''}" for n, label in
				((len(actual), "site"), (len(callers), "caller"), (len(files), "file")))
			if not text.stdout.endswith((summary + "\n").encode()):
				# Repetition and callbacks affect site totals independently of callers.
				sys.exit(f"native_inspect_refs: wrong summary {text.stdout}")
			return actual

		sources = snippets(Path("tests/fixtures/native_inspect_refs/cases.xlls"))
		# The first line ends in CRLF after a UTF-8 comment.
		source = sources["calls"].replace(b"\n", b"\r\n", 1)
		root.write_bytes(source)
		positions = [m.start() for m in re.finditer(b"@visit", source)]
		expected = [(owner, "address" if owner == "@callback" else "call", pos, pos + 6) for owner, pos in zip(
			["@callback", "@visit", "@one", "@one", "@one", "@two"], [positions[1], *positions[4:]], strict=True)]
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
		root.write_bytes(sources["ambiguous"])
		if refs("@many", 1) != "ambiguous_reference_target":
			# A physical symbol cannot choose between authored prototypes.
			sys.exit("native_inspect_refs: ambiguous target accepted")
		(base / "api.ll").write_bytes(sources["api.ll"])
		source = sources["aliases"]
		root.write_bytes(source)
		ns, alias = source.index(b"api::@go"), source.index(b"@go()")
		actual = refs("@physical")
		if refs("@go") != actual or refs("api::@go") != actual:
			# Querying the root alias and its qualified export selects the same authored target.
			sys.exit("native_inspect_refs: mismatched root aliases")
		if actual != [("@addr", "address", ns, ns + 8), ("@run", "call", alias, alias + 3)]:
			# Import clauses register spellings and must not appear as uses.
			sys.exit(f"native_inspect_refs: wrong imported sites {actual}")
		root.write_bytes(sources["unused"])
		if refs("api::@go") != []:
			# Resolving the query alone must not activate a provider or invent a use.
			sys.exit("native_inspect_refs: unused provider generated a site")

		source = sources["native"]
		root.write_bytes(source)
		first, second, callback = [m.start() for m in re.finditer(b"@visit", source)][1:]
		actual = refs("@visit")
		if actual != [("@run", "call", first, first + 6), ("@run", "call", second, second + 6),
				("@register", "address", callback, callback + 6)]:
			# Native argument groups can follow trivia, while passing a callback is an address use.
			sys.exit(f"native_inspect_refs: wrong native roles {actual}")

		for fixture, target, spelling, count in (
			("fixtures/native_generic_calls/arguments/nested", "@pass", b"@pass", 2),
			("fixtures/native_generic_calls/arguments/nested", "@increment", b"@increment", 1),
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
