# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Run isolated expansion rejections from named XLLC snippets and diagnostic rows."""

import json
from pathlib import Path
import re
import subprocess
import sys

from .legacy import case_diagnostics
from .profiles import snippets
from .operations import report, unique
from .support import selected


def named_rejections(group):
	"""Pair byte-preserving snippets with diagnostic expectations for procedural checks."""
	folder = Path("tests/fixtures") / group
	sources = snippets(folder / "cases.xlls")
	expected = json.loads((folder / "expected.json").read_text(), object_pairs_hook=unique)
	if not sources or not isinstance(expected, dict) or sources.keys() != expected.keys():
		# Never silently skip a renamed probe or an orphaned expectation.
		sys.exit(f"{group}: missing or mismatched rejection cases")
	for name, source in sources.items():
		# The owner unpacks its specific code, guidance or selection fields.
		fields = expected[name]
		if not isinstance(fields, list) or not fields or not all(isinstance(v, str) and v.strip() for v in fields):
			# Empty substrings would accept every diagnostic.
			sys.exit(f"{group}: invalid diagnostic for {name}")
		yield name, source, fields


def case_sources(group, folder):
	"""Expand the shared template for statements and retain standalone modules verbatim."""
	path = folder / "cases.xlls"
	template, *blocks = path.read_text().split("\n; case")
	_, marker, template = template.partition("; template\n")
	if not marker or template.count("  ; body\n") != 1 or not blocks:
		# A missing insertion point could silently run the template for every case.
		sys.exit(f"{group}: {path} needs one body marker and named cases")
	sources = {}
	for block in blocks:
		header, _, source = block.partition("\n")
		match = re.fullmatch(r" (module|statement) ([a-z][a-z0-9-]*)", header)
		if not match or not source.strip() or match[2] in sources:
			# A later snippet must never shadow the first one.
			sys.exit(f"{group}: {path} malformed, empty or duplicate case {header!r}")
		kind, name = match.groups()
		if kind == "statement":
			# Preserve source indentation and multiline statements verbatim.
			source = template.replace("  ; body\n", source)
		sources[name] = source

	return sources


def cases(group, folder):
	"""Pair every standalone module or statement with one diagnostic expectation."""
	sources = case_sources(group, folder)
	return sources, case_diagnostics(group, folder, sources)


def rejections(group, driver, bad, report=None, *, timeout=15):
	"""Check stderr and optional report, yielding each result for group-specific checks."""
	folder = Path("tests/fixtures") / group.removeprefix("native_")
	sources, expected = cases(group, folder)
	for name, source in sources.items():
		code, selection = expected[name]
		context = f"{group}: {name} in {folder}/cases.xlls\n{source.rstrip()}\nexpected {code} at {selection!r}"
		bad.write_text(source)
		command = [driver, "expand", bad]
		if report:
			# Never read a previous case's report if the compiler omits this one.
			report.write_bytes(b"")
			command.extend(["--report", report])
		elif selection != "-":
			# A stderr-only group cannot verify a machine source range.
			sys.exit(f"{context}, selection requires a report")
		try:
			result = subprocess.run(command, capture_output=True, timeout=timeout)
		except subprocess.TimeoutExpired as exc:
			# Identify the input that stalled expansion.
			sys.exit(f"{context}, got timeout: {exc}")
		if result.returncode != 1 or result.stdout or f"error[{code}]".encode() not in result.stderr:
			# Crashes, successful expansion and partial IR all violate rejection.
			sys.exit(f"{context}, got {result}")
		if not report:
			# Preserve the plain expand command for stderr-only checks.
			yield name, context, result, None
			continue
		try:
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
		except (KeyError, IndexError, TypeError, ValueError, SystemExit) as exc:
			# Retain the case identity even for a missing or malformed report.
			sys.exit(f"{context}, got invalid expansion report: {exc}")
		if (doc.get("success") is not False or doc.get("command") != "expand"
				or error.get("code") != code or path != str(bad) or not actual
				or type(location.get("line")) is not int or location["line"] != line
				or type(location.get("column")) is not int or location["column"] != column
				or not isinstance(help_text, str) or not help_text.strip()
				or not isinstance(message, str) or not message.strip()
				or selection != "-" and actual != selection):
			# The primary error must point into the submitted source.
			sys.exit(f"{context}, got {error} selecting {actual!r}")
		yield name, context, result, error


def check_rejections(group, driver, source, *, timeout=15):
	"""Run every case when the group needs no additional checks."""
	for _ in rejections(group, driver, source, timeout=timeout):
		# The iterator validates each diagnostic before yielding it.
		pass


def check_type_rejection(driver, source, case, body, code, site, *, position=None, origin=None):
	"""Check the written type or operand and any earlier constraint that explains the failure."""
	source.write_text(body)
	result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
	error, = report(result, 1)["diagnostics"]
	data = source.read_bytes()

	def matches(location, spelling, point):
		"""Disambiguate repeated spellings independently of the reported range."""
		if point is None and data.count(spelling.encode()) > 1:
			# New repeated uses need an explicit location in the owning test.
			sys.exit(f"{source}: {case}: specify the occurrence of {spelling!r} in\n{body}")
		start = location["range"][0]
		actual = data.count(b"\n", 0, start) + 1, start - data.rfind(b"\n", 0, start)
		return (selected(data, location) == spelling and actual == (location["line"], location["column"])
			and (point is None or actual == point))

	if error["code"] != code or not error.get("help") or not matches(error["location"], site, position):
		# Guidance must identify the original operand even after substitution.
		sys.exit(f"{source}: {case}: expected {code} at {site!r} {position} in\n{body}got {error}")
	if origin and not matches(error["related"]["location"], *origin):
		# A later declaration or conflicting argument must not replace the first origin.
		sys.exit(f"{source}: {case}: expected earlier {origin} in\n{body}got {error}")
	return error
