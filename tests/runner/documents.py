# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Partial JSON assertions on a single stdout or file document."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from .fixture_io import read_file, relative
from .operations import decode
from .process import Failure


ROWS = ("json", "json-has", "json-lacks", "json-count")
MISSING = object()


def tokens(pointer):
	"""Split before unescaping so a quoted slash remains inside its key."""
	if pointer == "":
		# The empty pointer selects the root, including a null document.
		return ()
	if not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
		# URI fragments and partially escaped tokens are outside JSON Pointer.
		raise ValueError(f"invalid JSON pointer {pointer!r}")
	return tuple(part.replace("~1", "/").replace("~0", "~") for part in pointer[1:].split("/"))


def lookup(root, pointer, *, allow_missing=False):
	"""Resolve each parent strictly, permitting only the last member to be absent."""
	value = root
	parts = tokens(pointer)
	for index, key in enumerate(parts):
		# Numeric object keys are ordinary strings. Only arrays require an index.
		if isinstance(value, dict):
			# A sentinel keeps explicit null distinct from a missing field.
			value = value.get(key, MISSING)
		elif isinstance(value, list):
			# Leading zeroes, signs and append syntax never identify array entries.
			if not re.fullmatch(r"0|[1-9][0-9]*", key):
				# A malformed token is never proof of absence.
				raise Failure(f"invalid array index {key!r} in {pointer!r}")
			# Bound conversion even for indices larger than Python's integer input limit.
			offset = int(key) if len(key) <= len(str(len(value))) else len(value)
			value = value[offset] if offset < len(value) else MISSING
		else:
			# A scalar cannot serve as the parent of an absent member.
			raise Failure(f"expected a container at token {index} of {pointer!r}")
		if value is MISSING and not (allow_missing and index == len(parts) - 1):
			# Negative existence requires every ancestor to exist.
			raise Failure(f"missing token {index} of {pointer!r}")
	return value


def _mismatch(actual, expected, pointer):
	"""Return the first mismatching pointer, or None for a recursive partial match."""
	if isinstance(expected, dict):
		# Object expectations constrain only the named keys.
		if not isinstance(actual, dict):
			# Even an empty object requires an object in the response.
			return pointer
		for key, child in expected.items():
			# Escape the diagnostic path so it can be reused as a selector.
			token = key.replace("~", "~0").replace("/", "~1")
			failed = _mismatch(actual.get(key, MISSING), child, f"{pointer}/{token}")
			if failed is not None:
				# The empty root pointer also identifies a mismatch.
				return failed
	elif isinstance(expected, list):
		# Arrays require the exact order and length, even when empty.
		if not isinstance(actual, list) or len(actual) != len(expected):
			# Zip alone would silently truncate either operand.
			return pointer
		for index, child in enumerate(expected):
			# Nested objects still use partial matching inside exact arrays.
			failed = _mismatch(actual[index], child, f"{pointer}/{index}")
			if failed is not None:
				# The empty root pointer also identifies a mismatch.
				return failed
	elif isinstance(actual, bool) != isinstance(expected, bool) or actual != expected:
		# Python otherwise equates true with 1 and false with 0.
		return pointer
	return None


@dataclass(frozen=True)
class Assertion:
	"""One validated row with an optional filter distinct from JSON null."""

	kind: str
	pointer: str
	expected: object = MISSING
	count: int | None = None

	def verify(self, root):
		"""Check one node, its presence or a filtered collection cardinality."""
		absence = self.kind == "json-lacks"
		presence = self.kind in ("json-has", "json-lacks") and self.expected is MISSING
		value = lookup(root, self.pointer, allow_missing=absence and presence)
		if self.kind == "json":
			# Report the exact nested mismatch even for a partial root assertion.
			failed = _mismatch(value, self.expected, self.pointer)
			if failed is not None:
				# The empty root pointer also identifies a mismatch.
				raise Failure(f"JSON mismatch at {failed!r}")
		elif presence:
			# Null, false, zero and empty containers are all present.
			if (value is MISSING) != absence:
				# Presence and absence differ only on a missing final token.
				raise Failure(f"{self.kind} failed at {self.pointer!r}")
		else:
			# Even a negative filter or zero count requires a real array.
			if not isinstance(value, list):
				# A scalar cannot represent an empty collection.
				raise Failure(f"expected array at {self.pointer!r}")
			matches = 0
			indices = []
			for index, item in enumerate(value):
				# Count all matches while retaining only a bounded sample.
				if self.expected is MISSING or _mismatch(item, self.expected, "") is None:
					# An unfiltered count includes all elements.
					matches += 1
					if len(indices) < 8:
						# Keep the first few indices in document order.
						indices.append(index)
			if self.count is not None:
				# Counts include zero and therefore need an explicit presence test.
				valid, wanted = matches == self.count, self.count
			else:
				# Filtered presence and absence are existential checks.
				valid, wanted = bool(matches) != absence, "none" if absence else "some"
			if not valid:
				# Report the cardinality without printing the whole collection.
				raise Failure(f"{self.kind} at {self.pointer!r} expected {wanted}, "
					f"got {matches} of {len(value)}, matching indices {indices}")


def _assertion(kind, fields):
	"""Decode the value after splitting literal TSV fields and validating arity."""
	if kind == "json" and len(fields) == 1:
		# A single value is shorthand for the root pointer.
		return Assertion(kind, "", decode(fields[0]))
	required = 2 if kind == "json-count" else 1
	if len(fields) not in (required, required + 1) or (kind == "json" and len(fields) != 2):
		# Never ignore an extra filter or accept an omitted expected value.
		raise ValueError(f"malformed {kind} row")
	pointer, *args = fields
	tokens(pointer)
	count = None
	if kind == "json-count":
		# Counts are decimal TSV fields, independent of JSON number syntax.
		number = args.pop(0)
		if not re.fullmatch("[0-9]+", number):
			# Signs, fractions and non-ASCII digits are invalid counts.
			raise ValueError(f"invalid json-count {number!r}")
		count = int(number)
	return Assertion(kind, pointer, decode(args[0]) if args else MISSING, count)


@dataclass(frozen=True)
class Document:
	"""A single parse location shared by every assertion in the case."""

	path: Path | None
	assertions: tuple

	def verify(self, cwd, stdout, parsed=MISSING):
		"""Reuse validated machine output or read the selected bytes exactly once."""
		if self.path is not None:
			# File assertions leave ordinary stdout checking intact.
			parsed = decode(read_file(cwd, cwd / self.path))
		elif parsed is MISSING:
			# Normal programs and raw CLI invocations return unparsed bytes.
			parsed = decode(stdout)
		for origin, assertion in self.assertions:
			# Preserve the assertion location even when several rows share a pointer.
			try:
				assertion.verify(parsed)
			except Failure as exc:
				# The first registration line can differ from the failing row.
				raise Failure(f"{origin}: {exc}") from exc


def resolve_document(folder, name, props, io):
	"""Reject contradictory raw byte checks before any compiler invocation."""
	path = relative(props["document"][0]) if "document" in props else None
	rows = []
	for key in ROWS:
		# Validate arity and JSON literals before running any tool.
		for line, fields in props.get(key, ()):
			# Keep the assertion's own line for replay diagnostics.
			try:
				rows.append((f"cases.tsv:{line}", _assertion(key, fields)))
			except ValueError as exc:
				# Attribute malformed fields to the row where they were authored.
				raise ValueError(f"cases.tsv:{line}: {exc}") from exc
	external = folder / f"{name}.json"
	if external.exists() or external.is_symlink():
		# External root expectations may coexist with more focused pointers.
		rows.append((external.name, Assertion("json", "", decode(read_file(folder, external)))))
	if not rows:
		# Merely selecting a document is not a meaningful assertion.
		if path is not None:
			# Reject a selector that would otherwise be ignored.
			raise ValueError("document requires a JSON assertion")
		return None
	if sum(row.kind == "json" and not row.pointer for _, row in rows) > 1:
		# Both inline root forms and the external file own the same assertion.
		raise ValueError("duplicate JSON root expectation")
	if path is None and io.stdout is not None:
		# A destination cannot simultaneously have structural and raw expectations.
		raise ValueError("JSON conflicts with raw stdout")
	for target, kind, _ in io.final:
		# A regular file existence check is compatible with JSON parsing.
		if path == target and kind != "exists":
			# Absence and byte assertions conflict with structural matching.
			raise ValueError(f"document conflicts with {kind} {path}")
	return Document(path, tuple(rows))
