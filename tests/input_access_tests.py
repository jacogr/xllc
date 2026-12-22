# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Run the isolated rejection cases for native_input_access."""

import json
from pathlib import Path
import re
import subprocess
import sys

from runner_support import selected, unique


folder = Path("tests/fixtures/input_access")


def cases():
	"""Pair every standalone module or statement with one diagnostic expectation."""
	path = folder / "cases.xlls"
	template, *blocks = path.read_text().split("\n; case")
	if template.count("  ; body\n") != 1 or not blocks:
		# A missing insertion point could silently run the template for every case.
		sys.exit(f"native_input_access: {path} needs one body marker and named cases")
	sources = {}
	for block in blocks:
		header, _, source = block.partition("\n")
		match = re.fullmatch(r" (module|statement) ([a-z][a-z0-9-]*)", header)
		if not match or not source.strip() or match[2] in sources:
			# A later snippet must never shadow the first one.
			sys.exit(f"native_input_access: {path} malformed, empty or duplicate case {header!r}")
		kind, name = match.groups()
		if kind == "statement":
			# Preserve source indentation and multiline statements verbatim.
			source = template.replace("  ; body\n", source)
		sources[name] = source

	path = folder / "diagnostics.tsv"
	expected = {}
	for number, row in enumerate(path.read_text().splitlines(), 1):
		if row.startswith("#"):
			# The header records the column order and the location-only sentinel.
			continue
		match = re.fullmatch(r"([a-z][a-z0-9-]*)\t([a-z][a-z0-9_]*)\t([^\t]+)", row)
		if not match or not match[3].strip() or match[1] in expected:
			# Reject ambiguous expectations before invoking the compiler.
			sys.exit(f"native_input_access: {path}:{number} malformed or duplicate row {row!r}")
		name, code, selection = match.groups()
		expected[name] = (code, selection)
	if sources.keys() != expected.keys():
		# Either direction can leave a case untested after a rename.
		sys.exit(f"native_input_access: {folder} missing expectations {sorted(sources.keys() - expected.keys())}, "
			f"missing inputs {sorted(expected.keys() - sources.keys())}")
	return sources, expected


def check_rejections(driver, bad, report):
	"""Require a located source diagnostic without partial expansion for each input."""
	sources, expected = cases()
	for name, source in sources.items():
		code, selection = expected[name]
		context = f"native_input_access: {name} in {folder}/cases.xlls\n{source}expected {code} at {selection!r}"
		bad.write_text(source)
		report.write_bytes(b"")
		try:
			result = subprocess.run([driver, "expand", bad, "--report", report], capture_output=True, timeout=15)
			if result.returncode != 1 or result.stdout:
				# Crashes, successful expansion and partial IR all violate rejection.
				sys.exit(f"{context}, got {result}")
			doc = json.loads(report.read_bytes(), object_pairs_hook=unique)
			error, = doc["diagnostics"]
			location = error["location"]
			data = source.encode()
			actual = selected(data, location)
			# The reported coordinates and byte range must identify the same source position.
			start = location["range"][0]
			line = data.count(b"\n", 0, start) + 1
			column = start - data.rfind(b"\n", 0, start)
			path = location["path"]
			help_text = error["help"]
			message = error["message"]
		except (KeyError, IndexError, TypeError, ValueError, SystemExit, subprocess.TimeoutExpired) as exc:
			# Retain the case identity even for a missing or malformed report.
			sys.exit(f"{context}, got invalid expansion report: {exc}")
		if (doc.get("success") is not False or doc.get("command") != "expand"
				or error.get("code") != code or path != str(bad) or not actual
				or type(location.get("line")) is not int or location["line"] != line
				or type(location.get("column")) is not int or location["column"] != column
				or not isinstance(help_text, str) or not help_text.strip()
				or not isinstance(message, str) or not message.strip()
				or selection != "-" and actual != selection
				or code == "removed_input" and "&const" not in help_text
				or name == "nested-conversion" and "ptr(ptr(&const i32))" not in message):
			# Keep migration guidance and distinguish the nested opaque pointer types.
			sys.exit(f"{context}, got {error} selecting {actual!r}")
