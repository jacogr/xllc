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

from checks.discovery import runner_discovery
from checks.documents import runner_documents
from checks.jobs import runner_jobs, runner_schedule
from checks.ranges import runner_ranges
from runner import Config, Run
from runner.operations import Operations
from runner.plan import groups
from runner_support import build, development_paths


def registered():
	"""Schedule runner and benchmark checks before the selected compiler smoke test."""
	return (
		*groups(runner_context, runner_discovery, runner_documents, runner_ranges),
		*groups(runner_process, context=True),
		# Scheduler self-tests start their own pools and need the entire worker budget.
		*groups(runner_schedule, context=True, barrier=True),
		*groups(runner_operations, native=True, context=True),
		*groups(runner_jobs, native=True, context=True, barrier=True),
		*groups(benchmark_helpers),
		*groups(plain, shared=True, context=True),
	)


def plain(job):
	"""Build with the selected compiler and run the unoptimized bitcode."""
	ops = Operations(job, job.group.case("plain"))
	program = ops.compile_bc("run/plain.xlls", Path("plain.bc"))
	ops.execute(program, status=42)


def benchmark_helpers():
	"""Check benchmark accounting without running performance workloads in CI."""
	from bench import fingerprint, instructions, inventory, medians

	ir = build / "benchmark-counts.ll"
	ir.write_bytes(b'''; Ignore these spellings: load i32, store i64 and alloca i1
declare ptr @memcpy(ptr, ptr, i64)
@text = constant [4 x i8] c"load"
%a = alloca i32, align 4
%b = alloca [3 x i32], i64 2
%c = alloca { i32, i64 }, i64 %count, align 8
%value = load volatile i32, ptr %a
store i32 %value, ptr %a
%copy = call ptr @memcpy(ptr %b, ptr %c, i64 4)
tail call void @llvm.memmove.p0.p0.i64(ptr %b, ptr %a, i64 4, i1 false)
''')
	if instructions(ir) != dict(fixed_allocas=2, dynamic_allocas=1, copies=2, loads=1, stores=1):
		# Delimiters in aggregate types and comments must not create spurious counts.
		sys.exit("benchmark_helpers: incorrect IR classification")
	if fingerprint(b"a") != "af63dc4c8601ec8c":
		# Cross-check the independent reader against a known FNV-1a value.
		sys.exit("benchmark_helpers: wrong fingerprint")
	if medians([{"phase": {"ns": n}} for n in (10, 0, 4, 2)]) != {"phase": {"ns": 3}}:
		# Zero is measured, and the even median averages both central observations.
		sys.exit("benchmark_helpers: wrong median")
	for action, args in ((medians, [{"load": 0}, {}]),
			(inventory, {"version": 2, "success": True, "sources_complete": False, "inputs": []})):
		# Missing phases and incomplete inputs both invalidate a comparison.
		try:
			action(args)
		except ValueError:
			# Only an explicit refusal prevents a misleading result record.
			continue
		sys.exit(f"benchmark_helpers: accepted incomplete {action.__name__}")


def runner_context():
	"""Run identical output names with distinct settings and one shared input."""
	check = TestCase()
	cwd, env = Path.cwd(), dict(os.environ)
	with tempfile.TemporaryDirectory(dir="build", prefix="runner context ") as directory:
		root = Path(directory).absolute()
		# Development checks must never edit an absolute checkout path or an escaped copy.
		(root / "src").mkdir()
		relative = Path("src/main.xlls")
		(root / relative).touch()
		(root / "src/link").symlink_to("../outside")
		for source in (relative, root / relative, "src/../src/main.xlls"):
			# The nested build and all edits must use the same private spelling.
			settings = Config(root, {"XLLC_ROOT": str(source)})
			check.assertEqual(development_paths(settings), (relative, Path("src/alternate root #1.xlls"), "../alias.ll"))
			check.assertIn(f"XLLC_ROOT={source}", settings.make_settings)
		# A nested wrapper keeps its sibling includes and reaches the tree-level alias.
		nested = Path("src/sub/main.xlls")
		(root / nested.parent).mkdir()
		(root / nested).write_text('&include "../main.xlls"\n')
		(root / "src/sub/alternate root #1.xlls").touch()
		check.assertEqual(development_paths(Config(root, {"XLLC_ROOT": str(root / nested)})),
			(nested, Path("src/sub/alternate root #2.xlls"), "../../alias.ll"))
		for source in ("src/../outside", root / "outside", "src/link"):
			# Reject paths outside the copied source tree before running Make.
			with check.assertRaisesRegex(ValueError, "XLLC_ROOT"):
				development_paths(Config(root, {"XLLC_ROOT": str(source)}))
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
		# Only an enabled operation asks for the project path, independently of discovery.
		check.assertEqual(Config(root, {}).binding_args, ("-I", str(root / "vendor/ll-libc/bindings")))
		with check.assertRaisesRegex(ValueError, "BINDINGS_DIR"):
			_ = Config(root, {"BINDINGS_DIR": ""}).binding_args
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
		check.assertIn("CLANG=tool chain/clang", config.make_settings)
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


def runner_process(current):
	"""Replay a failed byte comparison and check retention across group outcomes."""
	import shlex
	import signal

	from runner.process import Failure, run_group

	check = TestCase()
	# Exercise the actual CLI group's artifact lifecycle, including external KEEP=1.
	probe = current.group.case("echo")
	current.run("echo", [sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"],
		cwd=probe.cwd, case=probe, timeout=10, stdin=b"hello\x00", stdout=b"hello\x00", stderr=b"")
	with tempfile.TemporaryDirectory(dir="build", prefix="runner's evidence ") as directory:
		root = Path(directory).absolute()
		env = {**os.environ, "KEEP": "0", "COMPILER": "tool chain/xllc", "PRIVATE": "never-record-this"}
		run = Run(Config(root, env))
		group = run.group("example", ".")
		case = group.case("binary")
		source = root / "input file"
		source.write_bytes(b"fixture")
		data = b"\x00\xff" * 4096
		# An absolute parent executable can still depend on PATH for a child.
		tools = root / "child tools"
		tools.mkdir()
		(tools / "runner-echo").symlink_to(sys.executable)
		script = """import os, pathlib, subprocess, sys
assert os.environ['BINDINGS_DIR'] == sys.argv[1]
pathlib.Path('product').write_bytes(pathlib.Path(sys.argv[2]).read_bytes())
subprocess.run(["runner-echo", "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"], check=True)
sys.stderr.buffer.write(b'notice')
sys.exit(3)
"""
		value = "a path with ' quotes"
		with check.assertRaises(Failure) as failure:
			with run_group(group) as job:
				job.run("execute", [sys.executable, "-c", script, value, source], cwd=case.cwd,
					case=case, line=7, timeout=10, stdin=data, inputs=[source], status=3,
					env={"PATH": str(tools), "BINDINGS_DIR": value, "OTHER": "private-override"},
					stdout=data[:5000] + b"!", stderr=b"notice")
		record = group.work / "command-1"
		check.assertEqual((record / "input-0-input file").read_bytes(), b"fixture")
		check.assertEqual((case.cwd / "product").read_bytes(), b"fixture")
		check.assertEqual((record / "stdout").read_bytes(), data)
		check.assertEqual((record / "stderr").read_bytes(), b"notice")
		message = (group.work / "failure.txt").read_text()
		check.assertEqual(message.strip(), str(failure.exception))
		check.assertIn("example: binary line 7 execute stdout differs at byte 5000", message)
		check.assertLess(len(message), 2048)
		retry = shlex.split(message.splitlines()[1])
		check.assertEqual(retry[:3], ["make", "test", "TEST=example"])
		check.assertIn("COMPILER=tool chain/xllc", retry)
		check.assertNotIn("PATH=", message)
		commands = (group.work / "commands.txt").read_text()
		for secret in ("never-record-this", "private-override"):
			# Neither inherited settings nor arbitrary per-call overrides are evidence.
			check.assertNotIn(secret, commands + message)
		# Replay the recorded vector without invoking a shell or parsing child code.
		words = shlex.split(commands.split("\n", 1)[1].strip()[1:-1])
		check.assertEqual(words[:3], ["cd", str(case.cwd), "&&"])
		check.assertEqual(words[-2], "<")
		replay = subprocess.run(words[3:-2], cwd=words[1], input=Path(words[-1]).read_bytes(),
			capture_output=True, timeout=10)
		check.assertEqual((replay.returncode, replay.stdout, replay.stderr), (3, data, b"notice"))

		for name, code, reason in (
			("timeout", "import time; print('started', flush=True); time.sleep(60)", "timed out"),
			("signal", "import os, signal; os.kill(os.getpid(), signal.SIGTERM)", f"signal {int(signal.SIGTERM)}"),
			("status", "raise SystemExit(4)", "expected exit 0, got 4"),
		):
			# A timed-out process, a signal and an unexpected exit require distinct reports.
			failed = run.group(name, ".")
			with check.assertRaisesRegex(Failure, reason):
				with run_group(failed) as job:
					job.run("run", [sys.executable, "-c", code], cwd=failed.case("child").cwd,
						timeout=2 if name == "timeout" else 10)
			if name == "timeout":
				# Partial streams survive forced termination.
				check.assertEqual((failed.work / "command-1/stdout").read_bytes(), b"started\n")
		# A later assertion must retain all completed stages, including prefix differences.
		multi = run.group("multi", ".")
		with check.assertRaisesRegex(Failure, "stderr differs at byte 0"):
			with run_group(multi) as job:
				child = multi.case("child")
				job.run("first", [sys.executable, "-c", "print(1)"], cwd=child.cwd, timeout=10)
				job.run("second", [sys.executable, "-c", "pass"], cwd=child.cwd, timeout=10, stderr=b"x")
		check.assertEqual((multi.work / "command-1/stdout").read_bytes(), b"1\n")
		check.assertEqual((multi.work / "command-2/expected-stderr").read_bytes(), b"x")
		with check.assertRaisesRegex(Failure, "legacy exit"):
			with run_group(run.group("legacy", ".")):
				sys.exit("legacy exit")
		interrupted = run.group("interrupted", ".")
		with check.assertRaises(KeyboardInterrupt):
			with run_group(interrupted):
				# Cancellation retains work and still reaches the coordinator.
				(interrupted.work / "partial").write_bytes(data)
				raise KeyboardInterrupt
		check.assertEqual((interrupted.work / "partial").read_bytes(), data)
		run.finish()
		check.assertTrue(record.exists())

		for keep in ("0", "1"):
			# Successful artifacts must remain available until the validator returns.
			success = Run(Config(root, {**env, "KEEP": keep}))
			group = success.group("success", ".")
			with run_group(group) as job:
				result = job.run("validate", [sys.executable, "-c", "print(42)"],
					cwd=group.case("child").cwd, timeout=10, stdout=b"42\n", stderr=b"")
				check.assertEqual(result.stdout, (group.work / "command-1/stdout").read_bytes())
			success.finish()
			check.assertEqual(success.work.exists(), keep == "1")
			if keep == "1":
				# Explicit retention also records the command for successful tests.
				check.assertIn("KEEP=1", (group.work / "failure.txt").read_text())
				commands = (group.work / "commands.txt").read_text()
				check.assertIn("print(42)", commands)
				check.assertNotIn("PATH=", commands)

		check_plain_rejections(root, check)


def check_plain_rejections(root, check):
	"""Exercise exact argv, diagnostic matching and process failures without LLVM."""
	from runner.plan import plan, resolve
	from runner.schedule import run_selected

	folder = root / "tests/fixtures/plain"
	folder.mkdir(parents=True)
	names = ("valid", "wrong", "partial", "status", "crash")
	(folder / "cases.tsv").write_text("".join(f"{name}\tstderr-error\tbad\n" for name in names))
	(folder / "cases.xlls").write_text("".join(f"; case module {name}\n{name}\n" for name in names))
	tool = root / "build/xllc"
	tool.write_text("""#!/bin/sh
# A report or binding flag would exercise a different command.
test "$#" = 2 && test "$1" = expand || exit 2
case "$(cat "$2")" in
	wrong) echo 'error[bad_name]' >&2; exit 1 ;;
	partial) echo 'partial IR' ;;
	status) echo 'error[bad]' >&2; exit 2 ;;
	crash) echo 'error[bad]' >&2; kill -TERM $$ ;;
esac
echo 'probe: error[bad]: detail' >&2
exit 1
""")
	tool.chmod(0o755)
	config = Config(root, {**os.environ, "KEEP": "1"})
	specs = resolve(plan(config, (), "plain"))
	lines = []
	check.assertFalse(run_selected(config, specs, 1, emit=lambda text, **kw: lines.extend(text.splitlines())))
	work, = [Path(line.removeprefix("artifacts: ")) for line in lines if line.startswith("artifacts: ")]
	message = (work / "failure.txt").read_text()
	check.assertIn("PASS plain/valid", message)
	check.assertIn("expected error[bad] on stderr", message)
	check.assertIn("stdout differs", message)
	check.assertIn("expected exit 1, got 2", message)
	check.assertIn("killed by signal", message)
	check.assertEqual((work / "commands.txt").read_text().count("expand (timeout 15s)"), len(names))
	check.assertEqual((work / "cases/valid/source.xlls").read_bytes(), b"valid")


def check_host_layout(job):
	"""Compare fixed and dynamic strides and preserve non-host layout choices."""
	case = job.group.case("layout")
	ops = Operations(job, case)
	ir = (job.group.fixture / "fixtures/runner/host_layout.ll").read_bytes()
	program = ops.compile_ir(ir, Path("raw.bc"))
	ops.execute(program, status=42, stdout=b"", stderr=b"")
	optimized = ops.optimize(program, Path("host.bc"))
	ops.execute(optimized, optimized=True, status=42, stdout=b"", stderr=b"")
	# Do not execute a deliberately different ABI on the host JIT.
	layout = b'target datalayout = "e-i64:32"'
	explicit = case.work / "explicit.bc"
	ops.run("explicit-layout", [job.group.config.tools["opt"], "-passes=verify", "-o", explicit],
		stdin=layout + b"\n" + ir)
	preserved = ops.optimize(explicit, Path("preserved.bc"))
	config = job.group.config
	result = job.run("verify-layout", [config.tools["llvm-dis"], preserved, "-o", "-"],
		case=case, cwd=case.cwd, timeout=config.compile_timeout)
	TestCase().assertIn(layout, result.stdout.splitlines())


def runner_operations(job):
	"""Exercise shared builds and local native commands on the same plain fixture."""
	check = TestCase()
	case = job.group.case("plain")
	ops = Operations(job, case)
	source = Path("tests/run/plain.xlls")
	first = ops.compile_bc(source, case.work / "selected.bc")
	ops.execute(first, status=42, stdout=b"", stderr=b"")
	ir = ops.expand("run/plain.xlls")
	program = ops.compile_ir(ir, case.work / "plain.bc")
	ops.execute(program, status=42, stdout=b"", stderr=b"")
	optimized = ops.optimize(program, Path("optimized.bc"))
	check.assertEqual(optimized, case.work / "optimized.bc")
	ops.execute(optimized, optimized=True, status=42, stdout=b"", stderr=b"")
	check_host_layout(job)
	check.assertEqual(ops.check(source)["diagnostics"], [])
	check.assertEqual(ops.inspect("run/plain.xlls")["declarations"][0]["name"], "@main")
	# Negative machine reports must agree with the process status in both modes.
	broken = case.work / "broken.xlls"
	broken.write_text("define void @broken { ret void }\n")
	for command in (ops.check, ops.inspect):
		# Both commands must preserve the stable primary code and input path.
		diagnostic = command(broken, status=1)["diagnostics"][0]
		check.assertEqual(diagnostic["code"], "missing_parameter_list")
		check.assertEqual(diagnostic["location"]["path"], str(broken))
	check_diagnostic_origin(ops)


def check_diagnostic_origin(ops):
	"""Keep the fixture alias in argv but require the compiler's canonical origin."""
	from runner.discovery import discover
	from runner.execute import validate_diagnostic
	from runner.process import Failure
	from runner.profiles import profiles

	root = ops.case.work / "fixtures"
	folder = root / "links"
	folder.mkdir(parents=True)
	target = folder / "bad.xlls"
	target.write_text("define void @broken { ret void }\n")
	alias = folder / "alias.xlls"
	alias.symlink_to(target.name)
	(folder / "cases.tsv").write_text(
		"one\tcheck\none\tsource\talias.xlls\none\terror\tmissing_parameter_list\t@broken\n")
	_, (manifest,) = discover(root, ())
	profile, = profiles(manifest, ())
	check = TestCase()
	check.assertEqual(profile.source, alias)
	doc = ops.check(profile.source, status=1)
	check.assertIn(str(alias), ops.job.commands[-1])
	validate_diagnostic(profile, profile.source, doc)

	# Matching bytes and coordinates in another file must never satisfy this case.
	other = folder / "other.xlls"
	other.write_bytes(target.read_bytes())
	with check.assertRaisesRegex(Failure, "invalid diagnostic location"):
		validate_diagnostic(profile, profile.source, ops.check(other, status=1))
