# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check JSON contracts through discovery and the same parser as real commands."""

from pathlib import Path
from subprocess import CompletedProcess
import tempfile
from unittest import TestCase

from runner import Config
from runner.operations import report
from runner.plan import plan, resolve
from runner.process import Failure


def runner_documents():
	"""Exercise presence, recursive matching, invalid documents and output ownership."""
	check = TestCase()
	with tempfile.TemporaryDirectory(dir="build", prefix="json ") as scratch:
		config = Config(Path(scratch))
		folder = config.root / "tests/fixtures/example"
		folder.mkdir(parents=True)
		(folder / "main.xlls").touch()

		def case(*rows):
			"""Resolve actual TSV fields without starting Make or a compiler."""
			(folder / "cases.tsv").write_text("".join(f"a\t{row}\n" for row in rows))
			spec, = resolve(plan(config, (), "example"))
			profile, = spec.profiles
			return profile

		data = b'{"a/b":{"~1":[{"k":true,"x":1},{"k":1.0},null]},"":[],"01":null}'
		profile = case('json\t{"":[], "01":null}', "json-has\t/01", "json-lacks\t/missing",
			"json-count\t/\t0", "json-count\t/a~1b/~01\t1\t{\"k\":1}",
			"json-has\t/a~1b/~01/2", "json-lacks\t/a~1b/~01/3")
		check.assertIsNone(profile.stdout)
		check.assertEqual(profile.exit, 0)
		profile.document.verify(folder, data)

		for row, message in (
			("json-lacks\t/unknown/child", "missing token"),
			("json-lacks\t/01/child", "expected a container"),
			("json-lacks\t/01", "json-lacks failed"),
			("json-count\t/missing\t0", "missing token"),
			("json-count\t/01\t0", "expected array"),
			("json-lacks\t/a~1b\t{}", "expected array"),
			("json-has\t/\tnull", "got 0 of 0"),
			("json-has\t/a~1b/~01/01", "invalid array index"),
			("json-lacks\t/a~1b/~01/-", "invalid array index"),
			('json\t{"a/b":{"~1":[{"k":1},{},null]}}', "/a~1b/~01/0/k"),
			("json\t/a~1b/~01\t[]", "mismatch"),
			("json\t/a~1b/~01\t[null,{},{\"k\":true}]", "mismatch"),
		):
			# Missing parents and wrong types must never pass a negative filter.
			with check.assertRaisesRegex(Failure, message):
				case(row).document.verify(folder, data)
		with check.assertRaisesRegex(Failure, "got 100 of 100") as failure:
			# A long array must not flood the replay message.
			case("json-has\t/items", "json-count\t/items\t0\ttrue").document.verify(folder, b'{"items":[' + b"true," * 99 + b"true]}")
		check.assertIn("cases.tsv:2", str(failure.exception))
		check.assertIn("/items", str(failure.exception))
		check.assertIn("[0, 1, 2, 3, 4, 5, 6, 7]", str(failure.exception))

		for row in ("json-has\tbad", "json-lacks\t/~2", "json\t/a~\t0", "json-count\t/\t-1",
				"json-count\t/\t1.0", "json-count\t/", "json\tNaN", 'json\t{"k":{"x":1,"x":2}}',
				"document\t../bad", "document\tout", "json-has\t/\t1\t2"):
			# Malformed declarations must fail before preparing prerequisites.
			with check.assertRaisesRegex(SystemExit, "invalid fixture"):
				case(row)
		for raw in (b"", b"null true", b"Infinity", b"\xff", b'{"x":[{"k":1,"k":2}]}'):
			# Strict decoding applies to the entire actual document, even unselected fields.
			with check.assertRaises(ValueError):
				case("json-has\t").document.verify(folder, raw)

		(folder / "a.json").write_text('{"ok":true}')
		with check.assertRaisesRegex(SystemExit, "duplicate JSON root"):
			case("json\t{}")
		with check.assertRaisesRegex(SystemExit, "raw stdout"):
			case("stdout\t[]")
		with check.assertRaisesRegex(SystemExit, "document conflicts"):
			case("document\tout", "file\tout\t[]")
		for row in ("absent\tout", "exists\tout", "file\tout\t[]", "exists\tout/report.json/nested"):
			# The report requires all its ancestors to be directories and cannot contain files.
			with check.assertRaisesRegex(SystemExit, "conflicting fixture paths"):
				case("document\tout/report.json", row)
		# Explicit existence and absent descendants are consistent with a regular report.
		case("document\tout/report.json", "exists\tout/report.json", "absent\tout/report.json/nested")
		profile = case("document\tout", 'stdout\t"keep"', "json-has\t/ok")
		check.assertEqual(profile.stdout, b"keep")
		(folder / "out").write_text('{"ok":true}')
		profile.document.verify(folder, b"keep")
		(folder / "unknown.json").write_text("null")
		with check.assertRaisesRegex(SystemExit, "orphaned"):
			case("exit\t0")

	for stdout in (b'{"success":true,"diagnostics":[]}\n\n', b'{"success":false,"diagnostics":[]}\n',
			b'{"success":true,"diagnostics":{}}\n'):
		# Partial assertions cannot weaken command framing or status checks.
		with check.assertRaises(SystemExit):
			report(CompletedProcess([], 0, stdout, b""), 0)
