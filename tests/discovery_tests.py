# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise read-only selection against isolated fixture trees."""

from pathlib import Path
import tempfile
from unittest import TestCase

from runner import Config
from runner.discovery import legacy, legacy_execution
from runner.legacy import case_diagnostics, owner as bind_tables
from runner.plan import bootstrap_fixture, groups, plan, resolve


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

		# The adapter consumes the original discovery snapshot, even after a disk edit.
		table = next(t for t in procedural.legacy if t.path == root / "extra/diagnostics.tsv")
		table.path.write_text("bad\tchanged\t-\n")
		with bind_tables((table,)):
			expected = case_diagnostics("extra", table.path.parent, {"bad": "source"})
			check.assertEqual(expected, {"bad": ("wrong_type", "-")})
			with check.assertRaisesRegex(ValueError, "repeated"):
				case_diagnostics("extra", table.path.parent, {})
		with check.assertRaisesRegex(ValueError, "unconsumed"):
			with bind_tables((table,)):
				# A claimed but skipped table cannot silently pass.
				pass

		# A pinned example keeps its registration order and needs no native tool.
		pinned = (bootstrap_fixture("zeta"), *registered)
		write("zeta/main.xlls", "module")
		write("zeta/cases.tsv", 'first\texit\t42\nsecond\tir-contains\t*\t"define"\n')
		check.assertEqual([s.name for s in plan(config, pinned, "")], ["zeta", "native_sample", "alpha/nested"])
		spec, = resolve(plan(config, pinned, "zeta"))
		check.assertEqual(spec.targets, ())
		check.assertFalse(spec.parallel)
		task, = spec.jobs
		check.assertTrue(task.bootstrap)
		check.assertFalse(task.shared)
		check.assertEqual([p.name for p in task.profiles], ["first", "second"])
		# A shared builder changes prerequisites without changing the source of the IR.
		shared = (bootstrap_fixture("zeta", shared=True), *registered)
		for settings, targets in ((config, ()), (Config(config.root, {}), ("build/xllc",))):
			# Only the default local builder needs the native Make target.
			example, = resolve(plan(settings, shared, "zeta/second"))
			check.assertEqual(example.targets, targets)
			check.assertTrue(example.jobs[0].bootstrap and example.jobs[0].shared)
		with check.assertRaisesRegex(SystemExit, "duplicate bootstrap fixture"):
			plan(config, (*pinned, bootstrap_fixture("zeta")), "")
		for rows in ('first\tir-contains\t@main\t"define"', 'first\tcheck\nfirst\texit\t0'):
			# The Python translator provides neither native sections nor driver presets.
			write("zeta/cases.tsv", rows + "\n")
			with check.assertRaisesRegex(SystemExit, "bootstrap requires"):
				tuple(resolve(plan(config, pinned, "zeta/first")))
		(root / "zeta/main.xlls").unlink()

		_check_profiles(config, registered, write, check)

		# Transfer only diagnostics. Keep execution and exceptional tables with Python.
		split = tuple(groups(legacy_execution(native_sample, "extra"), native=True))
		(root / "sample/diagnostics.tsv").unlink()
		with check.assertRaisesRegex(SystemExit, "missing registered fixture"):
			plan(config, split, "zeta")
		write("native_sample/rejections/cases.tsv", "bad\tstderr-error\twrong_arity\n")
		write("native_sample/rejections/bad.xlls", "invalid")
		rejected, retained = plan(config, split, "native_sample")
		check.assertCountEqual(rejected.members + retained.members, procedural.members)
		check.assertEqual([t.path.name for t in retained.legacy], ["diagnostics.tsv", "execute.tsv"])
		one, = resolve(plan(config, split, "native_sample/bad"))
		check.assertEqual([p.name for p in one.profiles], ["bad"])
		check.assertEqual(one.manifest.selector("bad"), "native_sample/bad")
		for selector in retained.members:
			# No execution selector may also schedule the rejection fixture.
			selected, = plan(config, split, selector)
			check.assertIs(selected.check, native_sample)
		write("native_sample/rejections/cases.tsv", "example\tstderr-error\twrong_arity\n")
		with check.assertRaisesRegex(SystemExit, "ambiguous selector"):
			plan(config, split, "zeta")


def _check_profiles(config, registered, write, check):
	"""Resolve properties without preparing tools or interpreting source bytes."""
	def selected():
		"""Exercise the same post-discovery validation as a filtered run."""
		spec, = resolve(plan(config, registered, "zeta"))
		return spec.profiles

	for rows, message in (
		("a", "no expectation"),
		("a\targs\t[]", "no expectation"),
		('a\tcheck\na\tir-absent\t*\t"x"', "require a program"),
		('a\tir-contains\t@f/unknown\t"x"', "invalid IR scope"),
		('a\tir-count\t@f\t-1\t"x"', "invalid IR count"),
		('a\tir-count\t*\t"x"', "wrong field count"),
		('a\tir-absent\t*\t[]', "empty IR literal"),
		('a\tir-contains\t*\t[true]', "array of bytes"),
		('a\tir-contains\t*\t"x"\na\targs\t["unused"]', "runtime inputs"),
		("a\texit\t0", "missing or unsafe source"),
		("a\tsource\t../bad\na\texit\t0", "unsafe fixture path"),
		("a\texit\t0\na\texit\t1", "duplicate exit"),
		("a\texit\t256", "invalid exit"),
		("a\texit\t0\textra", "malformed property"),
		("a\tinspect\na\tcheck", "multiple driver"),
		("a\tbuild\na\texit-o2\t0", "require a program"),
		("a\tcheck\na\targs\t[]", "require a program"),
		("a\tinspect\t[\"--json\"]", "append --json"),
		("a\tdriver\na\terror\tbad", "raw driver"),
		("a\tdriver\na\tbindings\na\texit\t0", "raw driver"),
		("a\tbindings\na\tbindings", "duplicate bindings"),
		("a\tbindings\textra", "malformed property"),
		("a\terror\tbad\na\texit\t0", "requires exit 1"),
		("a\tstderr-error\tbad\tselection", "malformed property"),
		("a\tstderr-error\tbad-code", "standalone error code"),
		("a\tstderr-error\tbad\na\tcheck", "standalone error code"),
		("a\tstderr-error\tbad\na\terror\tbad", "standalone error code"),
		("a\tstderr-error\tbad\na\texit\t2", "standalone error code"),
		("a\tstderr-error\tbad\na\tstderr\t[]", "standalone error code"),
		("a\tstderr-error\tbad\na\tjson\t{}", "standalone error code"),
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
	# Staged driver inputs must never replace or nest under the generated source.
	for path in ("source.xlls", "SOURCE.xlls/child"):
		write("zeta/cases.tsv", f'a\terror\tbad\na\tinitial\t{path}\t[]\n')
		with check.assertRaisesRegex(SystemExit, "conflicts with generated"):
			selected()
	# Programs stage files only after compilation in their separate runtime directory.
	write("zeta/cases.tsv", "a\texit\t0\na\tinitial\tsource.xlls\t[]\n")
	program, = selected()
	check.assertFalse(program.staged_snippet)
	# A runtime output still requests execution alongside a literal assertion.
	write("zeta/cases.tsv", 'a\tir-contains\t@"name/with slash"/header\t"define"\na\tstdout\t""\n')
	profile, = selected()
	check.assertEqual((profile.exit, profile.ir[0].scope), (0, '@"name/with slash"/header'))
	write("zeta/a.xlls", "ambiguous")
	with check.assertRaisesRegex(SystemExit, "ambiguous file"):
		selected()
	check.assertFalse((config.root / "build").exists())
	_check_io(write, selected, check)


def _check_io(write, selected, check):
	"""Exercise invalid byte definitions and filesystem expectations before Make."""
	from runner.process import Failure

	folder = write("zeta/main.xlls", "shared").parent
	for value in ("true", "42", "[true]", "[1.0]", "[-1]", "[256]", '["x"]', '"\\ud800"'):
		# No numeric coercion or replacement of invalid UTF-8 is permitted.
		write("zeta/cases.tsv", f"a\tstdout\t{value}\n")
		with check.assertRaisesRegex(SystemExit, "invalid fixture"):
			selected()
	for rows, message in (
		("stdin\t[]", "no expectation"),
		("initial\tx\t[]", "no expectation"),
		("initial\tx\t[]\na\tinitial\tx\t[]", "duplicate initial"),
		("unchanged\tx", "requires initial"),
		("file\tx\t[]\na\texists\tx", "conflicting"),
		("absent\tx\na\tabsent\tx", "conflicting"),
		("absent\tx\na\tfile\tx/y\t[]", "conflicting"),
		("exists\t/absolute", "unsafe"),
		("absent\t../escape", "unsafe"),
		("file\tx/../y\t[]", "unsafe"),
		("initial\tC:/escape\t[]", "unsafe"),
		('args\t["{fixtures}/../escape"]', "unsafe"),
	):
		# Validate path and input conflicts independently of command selection.
		write("zeta/cases.tsv", "a\t" + rows + "\n")
		with check.assertRaisesRegex(SystemExit, message):
			selected()
	for key in ("stdin", "stdout", "stderr"):
		# Empty external files still own a stream.
		external = write("zeta/a." + key, "")
		write("zeta/cases.tsv", f"a\t{key}\t[]\na\texit\t0\n")
		with check.assertRaisesRegex(SystemExit, "duplicate"):
			selected()
		external.unlink()
	for suffix in ("stdin", "stdout", "stderr", "files"):
		# An external fixture cannot implicitly register an unknown member.
		orphan = write("zeta/orphan." + suffix, "")
		with check.assertRaisesRegex(SystemExit, "orphaned"):
			selected()
		orphan.unlink()

	write("zeta/a.files/sub/result", "abc")
	write("zeta/cases.tsv", "a\tfile\tsub/result\t\"abc\"\n")
	with check.assertRaisesRegex(SystemExit, "conflicting"):
		selected()
	write("zeta/cases.tsv", "a\na\tabsent\tmissing\n")
	profile, = selected()
	cwd = folder.parent / "output"
	cwd.mkdir()
	(cwd / "sub").symlink_to(folder)
	with check.assertRaisesRegex(ValueError, "unsafe"):
		profile.io.verify(cwd, "test")
	(cwd / "sub").unlink()
	(cwd / "sub").mkdir()
	output = cwd / "sub/result"
	output.write_bytes(b"ab\x00")
	with check.assertRaisesRegex(Failure, "sub/result differs at byte 2"):
		profile.io.verify(cwd, "test")
	output.write_bytes(b"abc")
	(cwd / "missing").symlink_to("dangling")
	with check.assertRaisesRegex(Failure, "expected absent"):
		profile.io.verify(cwd, "test")
	(folder / "a.stdin").symlink_to(output)
	with check.assertRaisesRegex(SystemExit, "unsafe"):
		selected()
