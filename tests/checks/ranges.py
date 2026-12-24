# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check source provenance and marker completeness with controlled reports."""

from pathlib import Path
import tempfile
from unittest import TestCase

from runner.process import Failure
from runner.ranges import Sources, range_row


def runner_ranges():
	"""Verify byte selections independently of native compiler inventory and order."""
	check = TestCase()
	with tempfile.TemporaryDirectory(dir="build", prefix="ranges ") as scratch:
		folder = Path(scratch).resolve()
		main = folder / "main.xlls"
		helper = folder / "sub/child.ll"
		helper.parent.mkdir()
		data = (b'@"quoted; @mark ref" = constant [2 x i8] c";x"\n'
			b'@"two\nlines ; @mark ref"\n'
			b"' ; @mark ref'\n"
			b"  @x @x ; @mark ref 2\r\n"
			b"  @x ; @mark unused 9\n")
		main.write_bytes(data)
		helper.write_bytes(b"@x @x ; @mark ref\n")
		for directory in ("expected", "artifacts", "build", "example.files"):
			# Source-like expected artifacts must never add sites.
			ignored = folder / directory / "sub"
			ignored.mkdir(parents=True)
			(ignored / "fake.xlls").write_bytes(b"@x ; @mark ref\n")
		sources = Sources(folder)
		files = [str(main), str(helper)]
		start = data.index(b"@x ; @mark ref")
		first = {"source": 0, "range": [start, start + 2]}
		left = {"source": 1, "range": [0, 2]}
		right = {"source": 1, "range": [3, 5]}
		refs = range_row("range-all", ("/refs", "@ref", '"@x"'), sources)
		refs.verify({"sources": files, "refs": [right, first, left]}, main)
		with check.assertRaisesRegex(Failure, "missing .*unexpected"):
			# A duplicate at the correct count still loses one physical site.
			refs.verify({"sources": files, "refs": [first, left, left]}, main)
		with check.assertRaisesRegex(Failure, "missing .*child.ll"):
			# A missing dependency must not remove its marker expectations.
			refs.verify({"sources": files[:1], "refs": [first]}, main)
		unmarked = range_row("range-all", ("/refs", '"@x"'), sources)
		unmarked.verify({"sources": files, "refs": [first, right]}, main)
		with check.assertRaisesRegex(Failure, "nonempty"):
			refs.verify({"sources": files, "refs": []}, main)
		with check.assertRaisesRegex(Failure, "ambiguous"):
			range_row("range", ("/ref", "@ref", '"@x"'), sources).verify({"sources": files, "ref": first}, main)

		target = range_row("range", ("/ref/target_range", "sub/child.ll", '"@x"'), sources)
		row = {**first, "target_source": 1, "target_range": [0, 2]}
		target.verify({"sources": files, "ref": row}, main)
		with check.assertRaisesRegex(Failure, "expected source"):
			# The expected path cannot supply or override a reported origin.
			target.verify({"sources": files, "ref": {**row, "target_source": 0, "target_range": first["range"]}}, main)
		del row["target_source"]
		with check.assertRaisesRegex(Failure, "invalid source index"):
			target.verify({"sources": files, "ref": row}, main)

		item = range_row("range", ("/child/range", '"@x"'), sources)
		item.verify({"sources": files, "source": 0, "child": left}, main)
		item.verify({"sources": files, "source": 1, "child": {"range": [0, 2]}}, main)
		with check.assertRaisesRegex(Failure, "unknown range origin"):
			item.verify({"sources": files, "child": {"range": [0, 2]}}, main)
		for index in (-1, 2, False, "0"):
			# A malformed nearest origin cannot inherit a valid outer index.
			with check.assertRaisesRegex(Failure, "invalid source index"):
				item.verify({"sources": files, "source": 1, "child": {**left, "source": index}}, main)
		for pair in (None, {}, [0], [0, 1, 2], [-1, 2], [2, 1], [False, 2], [0, 2.0], [0, 1000]):
			# Reject invalid slices before Python can coerce or clamp endpoints.
			with check.assertRaisesRegex(Failure, "invalid range"):
				item.verify({"sources": files, "child": {**left, "range": pair}}, main)

		snippet = folder / "private/source.xlls"
		snippet.parent.mkdir()
		snippet.write_bytes(b"wrapper\r\n\xc3\xa9 @x ; @mark ref\n")
		location = {"path": str(snippet), "line": 2, "column": 4, "range": [12, 14]}
		marked = range_row("range", ("/location", "@ref", "[64,120]"), sources)
		marked.verify({"location": location}, snippet)
		with check.assertRaisesRegex(Failure, "invalid source path"):
			# Missing diagnostic paths must never inherit an unrelated outer source.
			broken = dict(location)
			del broken["path"]
			marked.verify({"sources": [str(snippet)], "source": 0, "location": broken}, snippet)
		for field, value in (("column", 3), ("line", 1), ("column", 4.0)):
			# Coordinates count bytes from LF, including the snippet wrapper.
			with check.assertRaisesRegex(Failure, "expected line"):
				marked.verify({"location": {**location, field: value}}, snippet)
		end = len(snippet.read_bytes())
		cursor = range_row("range", ("/location/range", '""'), sources)
		cursor.verify({"location": {**location, "range": [end, end], "line": 3, "column": 1}}, snippet)

		for number, annotation in enumerate((b"@x ; @mark ref 0", b"@x ; @mark ref 2", b"@y ; @mark ref")):
			# A good site must not mask a malformed or unmatched second annotation.
			path = folder / f"case{number}.xlls"
			path.write_bytes(b"@x ; @mark ref\n" + annotation)
			with check.assertRaisesRegex(Failure, "invalid occurrence|unmatched"):
				refs.verify({"sources": [str(path)], "refs": [{"source": 0, "range": [0, 2]}]}, path)
		with check.assertRaisesRegex(ValueError, "empty bytes"):
			range_row("range", ("/location", "@ref", '""'), sources)
