# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Usage inventory, cross-file navigation and guidance checks."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from runner.operations import report, unique
from runner.profiles import snippets
from runner.support import build, inspect_json, selected


def inspect_usage_guidance(driver, env, base, fixture, expected):
	"""Check advice against actual provider contracts in the requester's directory."""
	consumer = base / "application"
	consumer.mkdir()
	root = consumer / "main.xlls"
	api = base / "provider.xlls"
	leaf = base / "values.xlls"

	def audit(source):
		"""Collect only this requester's suggestions without any LLVM tools."""
		root.write_bytes(source)
		result = subprocess.run([driver, "inspect", root, "--usage", "--json"], env=env, capture_output=True, timeout=15)
		doc = report(result, 0)
		return doc, [group for group in doc["suggestions"] if group["source"] == 0]

	sources = snippets(fixture / "guidance.xlls")
	leaf.write_bytes(sources["values"])
	api.write_bytes(sources["provider"])
	source = sources["consumer"]
	doc, groups = audit(source)
	forms = {(row["kind"], row["path"]): row["names"] for row in groups}
	if (set(forms) != {("selective", "../values.xlls"), ("include", "../values.xlls")} or
			set(forms["selective", "../values.xlls"]) != set(expected["selective"]) or
			forms["include", "../values.xlls"] != expected["include"]):
		# A private function and a hidden physical spelling must not enter the list.
		sys.exit(f"invalid guidance: {groups}")
	mapped, = [row for row in doc["usage"] if row["name"] == "@physical"]
	if mapped["exposed"] != "@go" or mapped["guidance"] != "renamed_export":
		# Editing only the import would leave the wrong physical operand.
		sys.exit(f"wrong hidden name: {mapped}")
	names = ", ".join(forms["selective", "../values.xlls"])
	audit(f'&import "../values.xlls" {{ {names} }}\n'.encode() + source)

	# Select the same exported alias with and without a namespace.
	for kind, namespace in (("namespace", "api"), ("selective", "")):
		# Each form must resolve to the original provider.
		doc, groups = audit(sources[kind])
		rows = [row for row in doc["usage"] if row["source"] == 0]
		if (groups or len(rows) != 3 or {row["exposed"] for row in rows} != set(expected["exposed"]) or
				any(row["kind"] != kind or Path(doc["sources"][row["provider_source"]]) != api for row in rows) or
				any(row.get("namespace", "") != namespace for row in rows)):
			# One type occurs both before and after the selection table freezes.
			sys.exit(f"lost public registration: {rows}, {groups}")

	# Two providers can expose a shared operation through independent namespaces.
	other = base / "other.xlls"
	other.write_bytes(sources["other"])
	doc, groups = audit(sources["receivers"])
	reads = [(row["namespace"], Path(doc["sources"][row["provider_source"]]), "receiver_range" in row)
		for row in doc["usage"] if row["name"] == "@cell.read"]
	if groups or sorted(reads) != [("a", api, False), ("b", other, True)]:
		# An earlier address through a must never absorb the call through b.
		sys.exit(f"merged receiver bindings: {reads}, {groups}")

	# Keep both public names when two wrappers project one physical function.
	api.write_bytes(sources["first"])
	other.write_bytes(sources["second"])
	for binding in ("qualified", "unqualified"):
		# Repeated references coalesce independently for each public name.
		doc, groups = audit(sources[binding])
		names = [(row["exposed"], Path(doc["sources"][row["provider_source"]]))
			for row in doc["usage"] if row["name"] == "@public"]
		if groups or names != [("@first", api), ("@second", other)]:
			# Deduplicate repeated uses only within the original binding.
			sys.exit(f"merged export bindings: {names}, {groups}")

	# Incompatible views can coexist behind independent namespaces.
	leaf.write_bytes(sources["words"])
	api.write_bytes(sources["bytes"])
	doc, groups = audit(sources["incompatible"])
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
		fixture = Path("tests/fixtures/native_inspect_usage")
		sources = snippets(fixture / "inventory.xlls")
		expected = json.loads((fixture / "expected.json").read_text(), object_pairs_hook=unique)
		# Keep the UTF-8 comment followed by CRLF and all later lines terminated by LF.
		root.write_bytes(sources[root.name].replace(b"\n", b"\r\n", 1))
		for path in (mid, leaf, peer, api):
			# The initial graph deliberately lacks a peer dependency.
			path.write_bytes(sources[path.name])
		args = [driver, "inspect", root, "--usage"]
		# Raw references now fail before an incomplete usage inventory can escape.
		error = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 1)
		if [row["code"] for row in error["diagnostics"]] != expected["diagnostics"] or "usage" in error:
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
		uses = [(base / source, site, base / target, name, reason)
			for source, site, target, name, reason in expected["usage"]]
		if sorted(actual) != sorted(uses) or text.count(b"  use ") != len(uses) or b"use direct @hidden" not in text:
			# Exclude dotted SSA names, genuine locals, comment text and quoted bytes.
			sys.exit(f"native_inspect_usage: unexpected rows {actual} {text}")
		root.write_bytes(sources["invalid"])
		inspect_json(root)
		error = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 1)
		if set(error) != {"success", "diagnostics"} or error["diagnostics"][0]["code"] != "unknown_symbolic_literal":
			# Shallow inspection succeeds while body resolution suppresses every inventory.
			sys.exit(f"native_inspect_usage: incomplete body {error}")
		root.write_bytes(sources["local"])
		if json.loads(subprocess.check_output([*args, "--json"], env=env, timeout=15))["usage"]:
			# An empty observation set is still a complete usage report.
			sys.exit("native_inspect_usage: unexpected local usage")

		# Same-name declarations can precede their requester's own or included prototype.
		siblings = snippets(fixture / "siblings.xlls")
		for path in (base / "cell.xlls", peer, leaf, mid):
			# Replace the graph before varying include order.
			path.write_bytes(siblings[path.name])
		for order in ((peer, mid), (mid, peer)):
			# Keep both the selected site and the inaccessible fallback independent of traversal.
			root.write_text("".join(f'&include "{path.name}"\n' for path in order))
			before = siblings[mid.name]
			failure = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 1)
			if failure["diagnostics"][0]["code"] != "missing_import":
				# Sibling order cannot grant a missing declaration.
				sys.exit(f"native_inspect_usage: sibling leaked {failure}")
			inspected = before.replace(b"@outside = global ptr @only", b"")
			mid.write_bytes(inspected)
			graph = report(subprocess.run([*args, "--json"], env=env, capture_output=True, timeout=15), 0)
			mid.write_bytes(before)
			files = list(map(Path, graph["sources"]))
			# Use the inspected bytes because the restored file also spells peek at this offset.
			found = sorted((row["range"][0], selected(inspected, row), files[row["target_source"]], row["kind"])
				for row in graph["usage"] if files[row["source"]] == mid and row["name"] != "%Cell")
			if found != [(inspected.index(b"@chosen\n"), "@chosen", leaf, "direct"),
					(inspected.index(b"peek()"), "peek", leaf, "direct")]:
				# Local definitions, repeated local prototypes and provider-only names stay out.
				sys.exit(f"native_inspect_usage: wrong authored candidates for {order}: {found}")

		inspect_usage_guidance(driver, env, base, fixture, expected)
