# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Selection provenance and requester isolation across mutated providers."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

from runner.operations import compile_ir, report, unique
from runner.profiles import snippets
from runner.support import build, inspect_json, selected


def native_selective():
	"""Resolve public selections after discovery and keep each requester isolated."""
	driver = build / "xllc"
	fixture = Path("tests/fixtures/native_selective")
	sources = snippets(fixture / "sources.xlls")
	ambiguous = snippets(fixture / "ambiguous.xlls")
	expected = json.loads((fixture / "expected.json").read_text(), object_pairs_hook=unique)
	if any(not expected[key].strip() for key in ("remedy", "swapped", "local", "outside", "isolated")):
		# Empty substrings would match any help, expansion or diagnostic.
		sys.exit("native_selective: empty expected fragment")
	if not ambiguous:
		# Missing conflict inputs must not disable the entire diagnostic check.
		sys.exit("native_selective: no ambiguous selections")
	with tempfile.TemporaryDirectory(dir=build, prefix="selections ") as folder:
		work = Path(folder).resolve()
		root = work / "root.xlls"
		other = work / "other.ll"
		child = work / "child.xlls"
		for name in ("leaf.ll", "middle.ll", "api.xlls", "other.ll"):
			# Keep both provider paths and the two-level include chain intact.
			(work / name).write_bytes(sources[name])
		choice = sources["choice"]
		body = sources["body"]
		root.write_bytes(body + choice + sources["duplicate"] + sources["empty"])
		ir = subprocess.check_output([driver, "expand", root], timeout=15)
		compile_ir(ir, work / "out.bc", timeout=15)
		# Repeated imports select once and an unused explicit selection still emits.
		if (ir.count(b"call ptr @physical(") != 2 or b"constant ptr @physical" not in ir
				or ir.count(b"declare ptr @physical(ptr)") != 1 or ir.count(b"declare void @idle()") != 1
				or b"@use" in ir or b"@hidden" in ir):
			sys.exit(f"native_selective: unexpected expansion {ir!r}")
		empty = inspect_json(root)["imports"][-1]
		# The last registration remains an independent empty row.
		if empty["selections"] or empty["bindings"] or empty["symbols"]:
			sys.exit(f"native_selective: nonempty dependency {empty}")
		root.write_bytes(sources["empty"])
		# No candidate is active merely because the provider is reachable.
		if subprocess.check_output([driver, "expand", root], timeout=15).strip():
			sys.exit("native_selective: empty registration activated a prototype")
		root.write_bytes(choice + sources["usage"])
		usage = report(subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True, timeout=15), 0)["usage"]
		# Registration entries and the unused @idle selection supply no operand sites.
		if ([[row["kind"], selected(root.read_bytes(), row)] for row in usage] != expected["usage"]
				or usage[0]["candidate"] != usage[1]["candidate"] or usage[1]["range"][0] != root.read_bytes().rindex(b"@use")):
			sys.exit(f"native_selective: wrong selection provenance {usage}")
		root.write_bytes(sources["hidden"])
		# An override must hide the original physical spelling.
		if inspect_json(root, 1)["diagnostics"][0]["code"] != expected["hidden"]:
			sys.exit("native_selective: selected hidden export")
		other.write_bytes(sources["conflict"])
		# A common lowered prototype does not resolve an unqualified ambiguity.
		for name, source in ambiguous.items():
			# The conflict must retain a related location regardless of declaration order.
			root.write_bytes(source)
			error = inspect_json(root, 1)["diagnostics"][0]
			# Include the original declaration and a remedy for the selection.
			if error["code"] != expected["ambiguous"] or not error["related"] or expected["remedy"] not in error["help"]:
				sys.exit(f"native_selective: ambiguous selection {name}: {error}")
		root.write_bytes(choice + sources["qualified"] + body)
		subprocess.run([driver, "check", root], check=True, timeout=15)
		# Selecting one alias must not make its physical name compete with another.
		other.write_bytes(sources["swapped"])
		root.write_bytes(sources["references"])
		swapped = subprocess.check_output([driver, "expand", root], timeout=15)
		# Both references must be substituted once using the final exposed keys.
		if expected["swapped"].encode() not in swapped:
			sys.exit(f"native_selective: swapped aliases {swapped!r}")
		# Neither an including parent, an included child nor a sibling inherits @use.
		include = sources["include"]
		(work / "sibling.xlls").write_bytes(body)
		child.write_bytes(choice + sources["local"])
		root.write_bytes(include + sources["outside"])
		unmapped = subprocess.check_output([driver, "expand", root], timeout=15)
		# The alias is unknown outside the child. Leave unknown native names to LLVM.
		if expected["local"].encode() not in unmapped or expected["outside"].encode() not in unmapped:
			sys.exit(f"native_selective: inherited alias {unmapped!r}")
		for parent, nested in ((include + body, choice), (choice + include, body),
				(include + sources["sibling"], choice)):
			root.write_bytes(parent)
			child.write_bytes(nested)
			result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
			# Native operands cannot implicitly grant shorthand access.
			if result.returncode != 1 or expected["isolated"].encode() not in result.stderr or result.stdout:
				sys.exit(f"native_selective: leaked registration {result}")
