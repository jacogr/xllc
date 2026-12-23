# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise read-only selection against isolated fixture trees."""

from pathlib import Path
import tempfile
from unittest import TestCase

from runner import Config
from runner.discovery import legacy
from runner.plan import groups, plan, resolve


def runner_discovery():
	"""Check ownership, order and member selection without executing any fixture."""
	check = TestCase()

	def native_sample():
		"""Fail if selection ever invokes a procedural owner."""
		raise AssertionError("discovery ran an owner")

	with tempfile.TemporaryDirectory(dir="build", prefix="fixture tree ") as folder:
		config = Config(Path(folder), {"MAKE": "absent", "COMPILER": "absent"})
		root = config.root / "tests/fixtures"

		def write(path, text):
			"""Create only the input files needed by this discovery scenario."""
			target = root / path
			target.parent.mkdir(parents=True, exist_ok=True)
			target.write_text(text)
			return target

		owner = legacy(native_sample, "sample", "extra", execute=True)
		registered = tuple(groups(owner, context=True, native=True))
		write("sample/diagnostics.tsv", "bad\twrong_arity\t-\n")
		write("sample/execute.tsv", "tests/run/example.xlls\t42\n")
		write("extra/diagnostics.tsv", "bad\twrong_type\t-\n")
		write("zeta/cases.tsv", "tail\n")
		write("alpha/nested/cases.tsv", "# header\n\nsecond\texit\t1\nfirst\nsecond\targs\t[]\nfirst-more\n")
		write("alpha/nested/validate.py", "raise AssertionError('loaded validator')\n")
		write("alpha/nested/first.files/deep/cases.tsv", "ignored\n")
		write("support/validate.py", "raise AssertionError('not a group')\n")
		write("build/broken.tsv", "")
		write("artifacts/diagnostics.tsv", "")
		before = sorted(root.rglob("*"))
		procedural, hybrid, ordinary = plan(config, registered, "")
		check.assertEqual([procedural.name, hybrid.name, ordinary.name], ["native_sample", "alpha/nested", "zeta"])
		check.assertTrue(procedural.context)
		check.assertEqual(procedural.targets, ("build/xllc",))
		check.assertEqual(procedural.members, ("native_sample/extra/bad", "native_sample/bad", "native_sample/example"))
		check.assertTrue(hybrid.manifest.hybrid)
		check.assertEqual(hybrid.manifest.members, ("second", "first", "first-more"))
		check.assertFalse(ordinary.manifest.hybrid)
		for selector in ("native_sample/extra/bad", "alpha/nested/first", "zeta/tail"):
			# Exact member selection must never pick another case sharing its prefix.
			item, = plan(config, registered, selector)
			check.assertEqual(item.requested, (selector,))
		check.assertEqual(plan(config, registered, "ample"), [procedural])
		with check.assertRaisesRegex(SystemExit, "No tests matched"):
			plan(config, registered, "alpha/nested/missing")
		check.assertEqual(sorted(root.rglob("*")), before)
		check.assertFalse((config.root / "build").exists())

		for path, message in (
			("unknown/data.tsv", "unknown fixture table"),
			("unknown/execute.tsv", "unclaimed"),
			("sample/cases.tsv", "mixed"),
			("sample/validate.py", "legacy"),
			("zeta/child/cases.tsv", "nested"),
			("native_sample/cases.tsv", "ambiguous selector"),
			("native_sample/bad/cases.tsv", "ambiguous selector"),
		):
			# Ownership errors anywhere must precede filtering or Make.
			invalid = write(path, "example\n")
			with check.assertRaisesRegex(SystemExit, message):
				plan(config, registered, "zeta")
			invalid.unlink()
		for text in ("", "case\ncase\n", "../escape\n", "a\nA\n"):
			# Repeated property rows are valid, duplicate standalone names are not.
			invalid = write("invalid/cases.tsv", text)
			with check.assertRaises(SystemExit):
				plan(config, registered, "")
			invalid.unlink()
		with check.assertRaisesRegex(SystemExit, "duplicate owners"):
			plan(config, (*registered, *groups(legacy(runner_discovery, "extra"))), "")
		with check.assertRaisesRegex(SystemExit, "ambiguous selector"):
			plan(config, registered * 2, "")

		_check_profiles(config, registered, write, check)


def _check_profiles(config, registered, write, check):
	"""Resolve properties without preparing tools or interpreting source bytes."""
	def selected():
		"""Exercise the same post-discovery validation as a filtered run."""
		spec, = resolve(plan(config, registered, "zeta"))
		return spec.profiles

	for rows, message in (
		("a", "no expectation"),
		("a\targs\t[]", "no expectation"),
		("a\texit\t0", "missing or unsafe source"),
		("a\tsource\t../bad\na\texit\t0", "unsafe source"),
		("a\texit\t0\na\texit\t1", "duplicate exit"),
		("a\texit\t256", "invalid exit"),
		("a\texit\t0\textra", "malformed property"),
		("a\tinspect\na\tcheck", "multiple driver"),
		("a\tbuild\na\texit-o2\t0", "require a program"),
		("a\tcheck\na\targs\t[]", "require a program"),
		("a\tinspect\t[\"--json\"]", "append --json"),
		("a\tdriver\na\terror\tbad", "raw driver"),
		("a\terror\tbad\na\texit\t0", "requires exit 1"),
		("a\targs\t[true]", "array of strings"),
		('a\targs\t["\\u0000"]', "without NUL"),
		("a\tdriver\t[", "invalid fixture"),
	):
		# Each combination must fail before an absent compiler could hide the error.
		write("zeta/cases.tsv", rows + "\n")
		with check.assertRaisesRegex(SystemExit, message):
			selected()

	write("zeta/cases.tsv", 'b\texit-o2\t2\na\terror\tbad\nb\targs\t["", "$x *", "a\\tb"]\n')
	write("zeta/cases.xlls", "").write_bytes(
		b"; template\r\nstart\r\n  ; body\r\nend\r\n; case statement a\r\n  \xff\r\n; case module b\r\nraw\x00")
	first, second = selected()
	check.assertEqual((first.name, first.source, first.exit, first.optimized), ("b", b"raw\x00", None, 2))
	check.assertEqual(first.args, ("", "$x *", "a\tb"))
	check.assertEqual(second.source, b"start\r\n  \xff\r\nend\r\n")
	write("zeta/a.xlls", "ambiguous")
	with check.assertRaisesRegex(SystemExit, "ambiguous file"):
		selected()
	check.assertFalse((config.root / "build").exists())
