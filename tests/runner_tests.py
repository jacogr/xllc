# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise runner contracts independently of the installed LLVM toolchain."""

from dataclasses import FrozenInstanceError
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase

from runner import Config, Run


def runner_context():
	"""Run identical output names with distinct settings and one shared input."""
	check = TestCase()
	cwd, env = Path.cwd(), dict(os.environ)
	with tempfile.TemporaryDirectory(dir="build", prefix="runner context ") as directory:
		root = Path(directory).absolute()
		fixture = root / "shared input"
		fixture.mkdir()
		source = fixture / "write.py"
		source.write_text("import os, pathlib\npathlib.Path('out').write_text(os.environ['CASE'])\n")
		# Use an actual executable under a spaced path without requiring a native build.
		(root / "custom compiler").symlink_to(sys.executable)
		(root / "tool chain").mkdir()
		(root / "tool chain/clang").symlink_to(sys.executable)
		settings = {**env, "COMPILER": "./custom compiler", "LLVM_BIN": "tool chain",
			"CLANG": "tool chain/clang", "CASE": "default"}
		fallback = Config(root, {**settings, "CLANG": ""})
		config = Config(root, settings)
		settings.clear()
		check.assertEqual(config.compiler, root / "custom compiler")
		check.assertEqual(config.native, root / "build/xllc")
		check.assertEqual(config.tools["lli"], root / "tool chain/lli")
		check.assertEqual(config.env["LLVM_BIN"], str(root / "tool chain"))
		check.assertEqual(Config(root, {"COMPILER": "bootstrap/xllc.py"}).compiler, root / "bootstrap/xllc.py")
		# Bare commands follow the original search path even after entering a case.
		bare = Config(root, {"PATH": ".", "COMPILER": "custom compiler"})
		check.assertEqual(bare.compiler, config.compiler)
		check.assertEqual(bare.env["PATH"], str(root))
		missing = Config(root, {"PATH": "empty", "COMPILER": "custom compiler"})
		check.assertEqual(missing.native, config.native)
		with check.assertRaises(FileNotFoundError):
			missing.compiler
		with check.assertRaises(TypeError):
			config.env["CASE"] = "changed"
		with check.assertRaises(TypeError):
			config.tools["lli"] = source
		with check.assertRaises(FrozenInstanceError):
			config.execute_timeout = 1

		run = Run(config)
		group = run.group("sample", "shared input")
		cases = [group.case(name) for name in ("first", "second")]
		for name in ("", ".", "..", "../escape", "/absolute", "sub/path", r"sub\path", "a\x00b"):
			# Check both public reservation paths before any work is materialized.
			check.assertRaises(ValueError, run.group, name, fixture)
			check.assertRaises(ValueError, group.case, name)
		check.assertRaises(ValueError, run.group, "sample", fixture)
		check.assertRaises(ValueError, group.case, "FIRST")
		check.assertFalse((root / "build").exists())

		# The native driver executes a nonempty CLANG verbatim from the case cwd.
		check.assertEqual(config.tools["clang"], root / "tool chain/clang")
		check.assertEqual(config.env["CLANG"], str(config.tools["clang"]))
		check.assertEqual(fallback.env["CLANG"], "")
		check.assertEqual(fallback.tools["clang"], config.tools["clang"])
		for selection in (config, fallback):
			# Exercise the override and LLVM_BIN fallback as single executable paths.
			clang = selection.env["CLANG"] or selection.tools["clang"]
			subprocess.run([clang, "-B", "-c", "pass"], cwd=cases[0].cwd, env=selection.env,
				timeout=selection.compile_timeout, check=True)

		for case in cases:
			# Defer all reads until both writers finish so an overwrite is observable.
			subprocess.run([config.compiler, "-B", case.group.fixture / source.name],
				cwd=case.cwd, env={**config.env, "CASE": case.name}, timeout=config.execute_timeout, check=True)
		for case in cases:
			# The optimized execution must also see an empty directory.
			check.assertEqual(case.cwd, run.work / "sample/cases" / case.name / "run")
			check.assertEqual((case.cwd / "out").read_text(), case.name)
			check.assertFalse((case.optimized_cwd / "out").exists())
		check.assertEqual(run.work.parent, root / "build/tests")
		check.assertNotEqual(run.work, Run(config).work)
		check.assertEqual(config.env["CASE"], "default")
		check.assertEqual(list(fixture.iterdir()), [source])
		# Even an unexpected existing directory cannot silently become a work area.
		(group.cases / "stale").mkdir()
		with check.assertRaises(FileExistsError):
			group.case("stale").work
	check.assertEqual(Path.cwd(), cwd)
	check.assertEqual(dict(os.environ), env)
