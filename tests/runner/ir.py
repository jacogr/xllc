# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Match literal bytes within validated ranges of one full module expansion."""

from __future__ import annotations

from dataclasses import dataclass
import re

from .fixture_io import decode_bytes
from .process import Failure
from .ranges import bounds


ROWS = ("ir-count", "ir-contains", "ir-absent")
SECTIONS = ("header", "allocations", "prologue", "body")
NAME = r'@(?:"[^"]*"|[^"/\s]+)'
SCOPE = re.compile(NAME + r"(?:/(?:" + "|".join(SECTIONS) + r"))?")


@dataclass(frozen=True)
class Literal:
	"""A count of None requires at least one match, zero requires absence."""

	line: int
	scope: str
	needle: bytes
	count: int | None

	def verify(self, ir, scopes):
		"""Check the requested range even when the expected count is zero."""
		label = f"cases.tsv:{self.line} {self.scope}"
		if self.scope not in scopes:
			# A missing definition cannot prove absence.
			raise Failure(f"{label}: missing IR scope")
		span = scopes[self.scope]
		if span is None:
			# Require a unique definition before selecting any of its sections.
			raise Failure(f"{label}: ambiguous IR scope")
		actual = ir.count(self.needle, *span)
		matches = actual > 0 if self.count is None else actual == self.count
		if not matches:
			# Bound the excerpt independently of the size of the expanded module.
			expected = self.count if self.count is not None else "at least one"
			raise Failure(f"{label}: expected {expected} occurrences of {self.needle[:80]!r}, got {actual}")


def literals(props):
	"""Resolve repeated TSV rows before scheduling compiler work."""
	for key in ROWS:
		# Preserve the assertion line even when a different row registered the case.
		for line, fields in props.get(key, ()):
			# An explicit count is a decimal field before the JSON byte value.
			try:
				if len(fields) != (3 if key == "ir-count" else 2):
					# Reject surplus columns before selecting a scope.
					raise ValueError(f"wrong field count for {key}")
				scope = fields[0]
				if scope != "*" and not SCOPE.fullmatch(scope):
					# A slash inside a quoted LLVM identifier belongs to its name.
					raise ValueError(f"invalid IR scope {scope!r}")
				count = 0 if key == "ir-absent" else None
				if key == "ir-count":
					# Signs and non-decimal spellings are not counts.
					if not re.fullmatch("[0-9]+", fields[1]):
						# Avoid coercing floats or accepting negative values.
						raise ValueError(f"invalid IR count {fields[1]!r}")
					count = int(fields[1])
				needle = decode_bytes(fields[-1])
				if not needle:
					# An empty literal would count every byte boundary.
					raise ValueError("empty IR literal")
				yield Literal(line, scope, needle, count)
			except ValueError as exc:
				# Report the offending property rather than only the registration line.
				raise ValueError(f"cases.tsv:{line}: {exc}") from exc


def scopes(ir, report):
	"""Index ordered, non-overlapping definitions and their emission sections."""
	if (not isinstance(report, dict) or report.get("version") != 2 or report.get("command") != "expand"
			or report.get("success") is not True or report.get("diagnostics") != []
			or not isinstance(report.get("functions"), list)):
		# Never infer function boundaries by scanning LLVM text.
		raise Failure("invalid expansion report")
	stats = report.get("stats")
	expansion = stats.get("expansion") if isinstance(stats, dict) else None
	if (not isinstance(expansion, dict) or type(expansion.get("output")) is not int
			or type(expansion.get("functions")) is not int or expansion["output"] != len(ir)
			or expansion["functions"] != len(report["functions"])):
		# The report must describe this complete unoptimized expansion.
		raise Failure("inconsistent expansion totals")
	index = {"*": (0, len(ir))}
	previous = 0
	for row in report["functions"]:
		# Exclude literal_bytes, which counts data emitted outside the definition.
		if not isinstance(row, dict):
			# A malformed entry cannot be ignored even for a module assertion.
			raise Failure("invalid function report")
		name = row.get("name")
		start, end = bounds(ir, row.get("output_range"))
		if not isinstance(name, str) or not re.fullmatch(NAME, name) or start < previous or start == end:
			# A valid definition owns a nonempty interval after earlier functions.
			raise Failure(f"invalid IR definition {name!r} at {start}:{end}")
		duplicate = name in index
		index[name] = None if duplicate else (start, end)
		cursor = start
		for section in SECTIONS:
			# Empty allocations and prologues have valid zero-width spans.
			size = row.get(section)
			if type(size) is not int or size < 0:
				# JSON booleans are not byte lengths.
				raise Failure(f"invalid {name}/{section} size {size!r}")
			index[f"{name}/{section}"] = None if duplicate else (cursor, cursor + size)
			cursor += size
		if cursor != end:
			# Nonnegative lengths and an exact sum bound all intermediate slices.
			raise Failure(f"invalid section total for {name}: expected end {end}, got {cursor}")
		previous = end
	return index
