# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Trait conflicts, physical adapters and multi-file witness visibility."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

from rejection_tests import named_rejections
from runner.operations import compile_ir
from runner.profiles import snippets
from runner_support import build, llvm, report, selected, unique


driver = build / "xllc"
fixtures = Path("tests/fixtures")


def native_witness_access():
	"""Check concrete reachability independently of forwarded tables and name visibility."""
	fixture = fixtures / "witness_access"
	parts = snippets(fixture / "programs.xlls")
	diagnostics = json.loads((fixture / "diagnostics.json").read_bytes(), object_pairs_hook=unique)
	probes = json.loads((fixture / "warm.json").read_bytes(), object_pairs_hook=unique)
	with tempfile.TemporaryDirectory(dir=build) as folder:
		base = Path(folder).resolve()
		root, cell, box, client, warm, other = (base / (name + ".xlls") for name in
			("main", "cell", "box", "client", "warm", "other"))
		providers = {"cell": cell, "box": box}
		(base / "contracts.xlls").write_bytes(parts["contracts"])
		box.write_bytes(parts["box"])
		registered = parts["cell"] + parts["registration"]

		def reject(name, requester, provider):
			"""Check both physical sites during inspection and the same rejection on expansion."""
			code, spelling, origin, remedy = diagnostics.pop(name)
			result = subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True)
			error = report(result, 1)["diagnostics"][0]
			related = error.get("related", {}).get("location", {})
			data = requester.read_bytes()
			if (error["code"] != code or error["location"]["path"] != str(requester)
					or error["location"]["range"][0] != data.find(spelling.encode())
					or selected(data, error["location"]) != spelling
					or related.get("path") != str(provider) or selected(provider.read_bytes(), related) != origin
					or remedy not in error["help"]):
				# Require the first request even when the caller repeats it to exercise caching.
				sys.exit(f"native_witness_access: {name} expected {code} at {spelling!r} from {origin!r}: {error}")
			ir = subprocess.run([driver, "expand", root], capture_output=True)
			if ir.returncode != 1 or ir.stdout or code.encode() not in ir.stderr:
				# A cached association cannot grant access during ordinary emission.
				sys.exit(f"native_witness_access: {name} unexpected expansion: {ir}")

		# A sibling can load a binding without granting it to the registering client.
		root.write_bytes(parts["root"])
		cell.write_bytes(parts["binding"] + registered)
		warm.write_bytes(parts["header"])
		client.write_bytes(parts["common"] + parts["include-cell"] + parts["cell-caller"])
		reject("binding", client, cell)
		# Only the explicit import enables behavior. Keep the registration site in inspection.
		client.write_bytes(client.read_bytes() + parts["header"])
		doc = report(subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True), 0)
		files = list(map(Path, doc["sources"]))
		edges = [row["kind"] for row in doc["edges"]
			if files[row["source"]] == client and files[row["provider_source"]] == cell]
		if edges != ["include", "import"] or not any(files[row["source"]] == client
				and files[row["provider_source"]] == cell for row in doc["behavior"]):
			# Both edges must survive even though they select the same physical file.
			sys.exit(f"native_witness_access: missing registration or implementation dependency {doc}")
		subprocess.run([driver, "expand", root], capture_output=True, check=True)
		# Restore the ordinary quoted provider for the remaining visibility cases.
		cell.write_bytes(registered)
		if not probes:
			# Each warm request must be repeated by a distinct client.
			sys.exit("native_witness_access: no cache probes")
		for name, probe in probes.items():
			# Give the first requester every provider and the second only its declared imports.
			caller = parts[probe["caller"]]
			imports = b"".join(parts["import-" + key] for key in probe["imports"])
			warm.write_bytes(parts["common"] + parts["import-cell"] + parts["import-box"]
				+ caller.replace(b"@client(", b"@warm(", 1))
			client.write_bytes(parts["common"] + imports + caller)
			missing = probe["missing"]
			reject(name, client, providers[missing])
			client.write_bytes(client.read_bytes() + parts["import-" + missing])
			subprocess.run([driver, "check", root], check=True)
			doc = json.loads(subprocess.check_output([driver, "inspect", root, "--usage", "--json"]))
			files = list(map(Path, doc["sources"]))
			expected = {providers[key] for key in probe["providers"]}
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
					or ir.count(b"internal constant { ptr, i64, i64, ptr }") != probe["captures"]):
				# The two legal requesters still share one concrete adapter and capture.
				sys.exit(f"witness reuse changed: {ir}")
		client.write_bytes(parts["private-call"])
		reject("private-call", client, cell)

		# A generic forwarding body cannot see any provider. Its caller supplies the table.
		client.write_bytes(parts["forward"])
		ir = subprocess.check_output([driver, "expand", root])
		if ir.count(b"call void @use(ptr %xllc.arg.0, i64 %xllc.size.0, i64 %xllc.align.0, ptr %xllc.impl.0)") != 2:
			# Preserve layout order and the actual incoming context pointer.
			sys.exit(f"bound forwarding changed: {ir}")

		# A private method in another source is unavailable even to an unused implementation.
		root.write_bytes(parts["other-root"])
		cell.write_bytes(parts["cell"])
		for name in ("implicit", "explicit"):
			# Neither conventional lookup nor a named override can access the private method.
			other.write_bytes(parts[name])
			reject(name, other, cell)

		# Bind a selected override to its physical symbol even with a forward import.
		cell.write_bytes(parts["export"])
		other.write_bytes(parts["mapped"])
		ir = subprocess.check_output([driver, "expand", root])
		if b"call i64 @hash_cell(ptr %arg0)" not in ir:
			# The public spelling is absent from the adapter ABI.
			sys.exit(f"wrong physical method target: {ir}")

		# Canonical duplicates and overlapping applications conflict across separate providers.
		cell.write_bytes(registered)
		for name, first in (("alias", "cell"), ("overlap", "box")):
			# Neither sibling needs to import the other to participate in coherence.
			root.write_bytes(parts["import-" + first] + parts["import-other"])
			other.write_bytes(parts[name])
			reject(name, other, providers[first])
		if diagnostics:
			# A renamed or removed case must not strand a reviewed expectation.
			sys.exit(f"native_witness_access: unused diagnostics {list(diagnostics)}")


def check_conflicts(source, path):
	"""Require an actionable primary and a distinct related declaration in the same file."""
	for name, data, (code, spelling, origin) in named_rejections("traits/conflicts"):
		source.write_bytes(data)
		# A missing report must never reuse the previous conflict.
		path.write_bytes(b"")
		result = subprocess.run([driver, "expand", source, "--report", path], capture_output=True, timeout=15)
		if result.returncode != 1 or result.stdout:
			# Reject a crash or a partial expansion even if a diagnostic exists.
			sys.exit(f"native_traits: {name} unexpected result {result}")
		error = json.loads(path.read_bytes(), object_pairs_hook=unique)["diagnostics"][0]
		site, related = error["location"], error["related"]["location"]
		if (error["code"] != code or not error.get("help") or site["path"] != str(source)
				or related["path"] != str(source) or site["range"] == related["range"]
				or (spelling == origin and site["range"][0] <= related["range"][0])
				or selected(data, site) != spelling or selected(data, related) != origin):
			# The override and its original declaration can have identical spellings.
			sys.exit(f"native_traits: {name} expected {code} at {spelling!r} related to {origin!r}: {error}")


def native_traits():
	"""Check ordered context arguments, adaptation, failures and explicit membership."""
	path = Path("tests/native/traits.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	inventory = subprocess.check_output([driver, "inspect", path, "--json"], timeout=15)
	rows = {row["name"]: row for row in json.loads(inventory, object_pairs_hook=unique)["declarations"]}
	folder = fixtures / "traits"
	expected = json.loads((folder / "expected.json").read_bytes(), object_pairs_hook=unique)
	programs = snippets(folder / "programs.xlls")
	if ([slot["name"] for slot in rows["%Key"]["methods"]] != expected["methods"]
			or rows["%Destroy"]["methods"][0]["builtin"] != expected["builtin"]
			or [bound["name"] for bound in rows["@probe"]["generics"][0]["constraints"]] != expected["constraints"]):
		# Inspection exposes authored slot order, role and bounds without generated operands.
		sys.exit(f"native_traits: unexpected inspection {rows}")
	if not expected["contains"] or not expected["counts"]:
		# Execution cannot substitute for the physical table and adapter checks.
		sys.exit("native_traits: empty ABI expectations")
	for fragment in expected["contains"]:
		# Both layouts precede the tables and the method receives its own table as context.
		if not fragment or fragment.encode() not in ir:
			# Report the missing operand sequence before attempting execution.
			sys.exit(f"native_traits: missing {fragment!r}")
	for fragment, count in expected["counts"].items():
		# Check exact adapter multiplicity and erasure of authored directives.
		if ir.count(fragment.encode()) != count:
			# Distinguish duplicate captures from a missing declaration.
			sys.exit(f"native_traits: expected {count} occurrences of {fragment!r}")
	with tempfile.TemporaryDirectory(dir=build, prefix="traits ") as folder:
		work = Path(folder).resolve()
		output = work / "app.bc"
		compile_ir(ir, output, timeout=15)
		subprocess.run([llvm / "lli", output], check=True, timeout=15)
		source = work / "probe.xlls"
		check_conflicts(source, work / "report.json")

		# Native scalar owners keep their full conventional prefix and share a single table.
		source.write_bytes(programs["scalar"])
		scalar = subprocess.check_output([driver, "expand", source], timeout=15)
		# Demand-driven emission should generate a single definition for both calls.
		if scalar.count(b"ptr %context) {") != 1 or scalar.count(b"internal constant [") != 1:
			sys.exit(f"native_traits: duplicated scalar table {scalar!r}")
		compile_ir(scalar, output, timeout=15)
		subprocess.run([llvm / "lli", output], check=True, timeout=15)

		# A forward association alone must not emit references to unused library symbols.
		source.write_bytes(programs["unused"])
		unused = subprocess.check_output([driver, "expand", source], timeout=15)
		# Only a constrained call requires an actual table.
		if b".table." in unused or b".adapter." in unused:
			sys.exit(f"native_traits: unused table {unused!r}")
