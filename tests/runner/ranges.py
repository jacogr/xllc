# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check half-open source ranges against original bytes and independent markers."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import islice
import os
from pathlib import Path
import re

from .discovery import input_directories
from .fixture_io import decode_bytes, relative
from .pointers import lookup, tokens
from .process import Failure


def bounds(data, pair, location=None):
	"""Validate endpoints before slicing, including an empty cursor at EOF."""
	if (not isinstance(pair, list) or len(pair) != 2 or any(type(n) is not int for n in pair)
			or not 0 <= pair[0] <= pair[1] <= len(data)):
		# Python slices would silently clamp invalid endpoints or accept bool.
		raise Failure(f"invalid range {pair!r} in {len(data)} bytes")
	start, end = pair
	if location is not None:
		# The compiler counts columns in bytes and starts a new line only on LF.
		line = data.count(b"\n", 0, start) + 1
		column = start - data.rfind(b"\n", 0, start)
		if (type(location.get("line")) is not int or type(location.get("column")) is not int
				or location["line"] != line or location["column"] != column):
			# A matching selection cannot excuse mismatched human coordinates.
			raise Failure(f"expected line {line}, byte column {column}, got {location!r}")
	return start, end


def _origin(root, parents):
	"""Resolve actual provenance without consulting a fixture's expected path."""
	for level in reversed(range(len(parents))):
		# Keep the enclosing field name even when the pointer ends at the raw pair.
		record, field = parents[level]
		if field == "target_range":
			# A reference and its target can be in different physical files.
			index = record.get("target_source")
		elif field == "range" and ("path" in record or (level and parents[level - 1][1] == "location")):
			# Diagnostic locations need their own path, even inside a source-indexed record.
			return record.get("path"), record
		elif "source" in record:
			# Nested types and parameters inherit the nearest declaration's index.
			index = record["source"]
		else:
			# Transparent containers do not establish an origin.
			continue
		files = root.get("sources") if isinstance(root, dict) else None
		if not isinstance(files, list) or type(index) is not int or not 0 <= index < len(files):
			# Never fall back to the submitted source on a broken index.
			raise Failure(f"invalid source index {index!r}")
		return files[index], None
	raise Failure("unknown range origin")


def _annotations(data):
	"""Skip quoted strings across lines and character literals within one line."""
	for token in re.finditer(rb'''"[^"]*(?:"|\Z)|'[^'\n]*'?|;[^\n]*''', data):
		# A semicolon inside quoted data never starts an annotation.
		match = re.fullmatch(rb";[ \t]*@mark[ \t]+([^\s]+)(.*)", token[0])
		if not match:
			# Consume the whole quoted token or ordinary comment first.
			continue
		start = data.rfind(b"\n", 0, token.start()) + 1
		code = data[start:token.start()]
		if code.strip():
			# Only a trailing comment can identify occurrences on its own line.
			yield match[1], match[2].strip(), start, code


class Sources:
	"""Cache immutable fixture bytes and lazy annotation data within one manifest."""

	def __init__(self, folder):
		"""Do not enumerate files until a marker assertion requests them."""
		self.folder = folder
		self.data = {}
		self.annotations = {}

	def read(self, path, source):
		"""Accept fixture inputs or the private source of this exact case."""
		if not isinstance(path, str) or not path or "\0" in path:
			# A malformed origin must never be treated as the current directory.
			raise Failure(f"invalid source path {path!r}")
		actual = (self.folder / path).resolve()
		if not actual.is_relative_to(self.folder.resolve()) and (not source or actual != source.resolve()):
			# A snippet may live outside the fixture, but only in its own workspace.
			raise Failure(f"unknown source {actual}")
		if actual not in self.data:
			# Read original bytes without newline or encoding conversion.
			if not actual.is_file():
				# Missing source bytes cannot be reconstructed from a report.
				raise Failure(f"missing source {actual}")
			self.data[actual] = actual.read_bytes()
		return actual, self.data[actual]

	def _inputs(self, source):
		"""Discover authored marker sites independently of the reported inventory."""
		if source is None:
			# A raw driver vector has no declared root to scan.
			raise Failure("markers require a declared source")
		if source != self.folder / "main.xlls":
			# Individual cases and generated snippets own only their submitted bytes.
			yield source
			return

		def unreadable(error):
			"""A skipped subtree could hide expected sites."""
			raise error

		for directory, children, names in os.walk(self.folder, onerror=unreadable):
			# Apply the same exclusions as manifest discovery at every depth.
			children[:] = input_directories(children)
			for name in sorted(names):
				# Only physical source files participate in shared-main annotations.
				if name.endswith((".xlls", ".ll")):
					# Include handwritten LLVM fragments alongside XLLC modules.
					yield Path(directory) / name

	def marked(self, source, marker, expected):
		"""Locate all requested occurrences, preserving multiplicity and offsets."""
		if source not in self.annotations:
			# Cache authored lines, never inferred sites from the compiler document.
			lines = []
			seen = set()
			for path in self._inputs(source):
				# A contained alias names the same physical set of annotations.
				actual, data = self.read(str(path), source)
				if actual not in seen:
					# Index a physical file only once even through a second name.
					seen.add(actual)
					lines.extend((actual, *item) for item in _annotations(data))
			self.annotations[source] = tuple(lines)
		sites = Counter()
		for path, name, ordinal, start, code in self.annotations[source]:
			# Unrelated markers can describe a different spelling or another case.
			if name != marker:
				continue
			offsets = [match.start() for match in re.finditer(b"(?=" + re.escape(expected) + b")", code)]
			if ordinal:
				# An explicit occurrence is one-based and local to this physical line.
				if (not re.fullmatch(rb"[1-9][0-9]*", ordinal)
						or len(ordinal) > len(str(len(offsets))) or int(ordinal) > len(offsets)):
					# Reject an out-of-range occurrence before indexing the line.
					raise Failure(f"invalid occurrence {ordinal!r} for @{marker.decode()} in {path} at {start}")
				offsets = [offsets[int(ordinal) - 1]]
			if not offsets:
				# One valid annotation cannot compensate for another unmatched line.
				raise Failure(f"unmatched @{marker.decode()} in {path} at {start}")
			for offset in offsets:
				# Retain the full byte span so equal spellings are not interchangeable.
				sites[path, start + offset, start + offset + len(expected)] += 1
		if not sites:
			# Never accept a typo as a marker with zero occurrences.
			raise Failure(f"no annotations for @{marker.decode()}")
		return sites


def _sites(counts):
	"""Show a bounded sample of exact spans with their missing or extra counts."""
	return ", ".join(f"{path}[{start}:{end}] x{count}"
		for (path, start, end), count in islice(counts.items(), 3)) or "none"


@dataclass(frozen=True)
class Range:
	"""One selection or a nonempty collection of byte selections."""

	pointer: str
	many: bool
	expected: bytes
	path: Path | None
	marker: bytes | None
	sources: Sources

	def _site(self, root, parents, value, source):
		"""Resolve a record's own range or an explicitly selected pair."""
		if isinstance(value, dict):
			# Each member of a collection can have its own source.
			parents = [*parents, (value, "range")]
			value = value.get("range")
		origin, location = _origin(root, parents)
		path, data = self.sources.read(origin, source)
		start, end = bounds(data, value, location)
		if self.path is not None and path != self.path.resolve():
			# Matching text in a different file is not the expected selection.
			raise Failure(f"expected source {self.path}, got {path}")
		if data[start:end] != self.expected:
			# Bound excerpts even when a bad pair spans the entire module.
			raise Failure(f"{path}[{start}:{end}] expected {self.expected[:80]!r}, got {data[start:end][:80]!r}")
		return path, start, end

	def verify(self, root, source):
		"""Compare unordered site counts, including duplicates at the same offset."""
		parents = []
		value = lookup(root, self.pointer, parents=parents)
		if self.many and (not isinstance(value, list) or not value):
			# Empty or missing references must never pass by vacuous matching.
			raise Failure(f"expected nonempty array at {self.pointer!r}")
		values = value if self.many else [value]
		actual = Counter(self._site(root, parents, item, source) for item in values)
		if self.marker is not None:
			# The fixture is the sole source of expected occurrences.
			expected = self.sources.marked(source, self.marker, self.expected)
			if not self.many and sum(expected.values()) != 1:
				# A singular marker must resolve uniquely across every input.
				raise Failure(f"ambiguous marker @{self.marker.decode()}")
			if actual != expected:
				# A duplicate can replace a legitimate site without changing the count.
				missing = _sites(expected - actual)
				extra = _sites(actual - expected)
				raise Failure(f"@{self.marker.decode()} missing {missing}, unexpected {extra}")


def range_row(kind, fields, sources):
	"""Validate the pointer, optional source or marker and exact JSON bytes."""
	if len(fields) not in (2, 3):
		# A selection always needs a pointer and a byte expectation.
		raise ValueError(f"malformed {kind} row")
	pointer, *selector, literal = fields
	tokens(pointer)
	expected = decode_bytes(literal)
	path = marker = None
	if selector:
		# Only singular ranges allow a literal expected source.
		name, = selector
		if name.startswith("@"):
			# Empty needles have no unique marked occurrence.
			if not expected or not re.fullmatch(r"@[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name):
				# Require a name and a searchable sequence of bytes.
				raise ValueError(f"invalid range marker {name!r} or empty bytes")
			marker = name[1:].encode()
		elif kind == "range":
			# Keep expected paths separate from the reported source resolver.
			path = sources.folder / relative(name)
		else:
			# Collections may span files. Markers capture each file independently.
			raise ValueError("range-all requires a marker or bytes alone")
	return Range(pointer, kind == "range-all", expected, path, marker, sources)
