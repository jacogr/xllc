# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise the serial and concurrent plans against real compiler and LLVM subprocesses."""

import os
import shlex
from pathlib import Path
from threading import Barrier, Event, current_thread, main_thread
from unittest import TestCase

from runner import Config
from runner.operations import Operations, binding_args
from runner.plan import groups, plan, resolve
from runner.schedule import run_selected, workers


def runner_jobs(job):
	"""Count real stages and inject independent, shared and optimization failures."""
	check = TestCase()
	root = job.group.work / "sandbox"
	folder = root / "tests/fixtures/sample"
	folder.mkdir(parents=True)
	(root / "build").mkdir()
	base = job.group.config
	(root / "build/xllc").symlink_to(base.native)
	config = Config(root, {**base.env, "KEEP": "1", "XLLC_TEST_TIMING": "1"})
	table = folder / "cases.tsv"
	main = folder / "main.xlls"
	source = "define i32 @main() { ret i32 42 }\n"
	main.write_text(source)
	(folder / "alias.xlls").symlink_to(main.name)
	(folder / "other.xlls").write_text(source)
	table.write_text("first\texit\t42\ninspect\tinspect\ninspect\texit\t0\n"
		"both\tsource\talias.xlls\nboth\texit\t42\nboth\texit-o2\t42\n"
		"other\tsource\tother.xlls\nother\texit\t42\nlast\texit-o2\t42\ncheck\tcheck\ncheck\texit\t0\n")

	def selected(selector="sample"):
		"""Use the production discovery and filtering path before building jobs."""
		spec, = resolve(plan(config, (), selector))
		return spec

	def run(spec, settings=config, *, fails=False):
		"""Compare retained serial and concurrent evidence for each injected failure."""
		evidence = []
		for count in (1, 3):
			# Capture only the coordinator's output without redirecting global streams.
			lines = []
			passed = run_selected(settings, [spec], count, emit=lambda text, **kw: lines.extend(text.splitlines()))
			check.assertEqual(passed, not fails, lines)
			path, = [line.removeprefix("artifacts: ") for line in lines if line.startswith("artifacts: ")]
			work = Path(path)
			message = (work / "failure.txt").read_text()
			# Compare timed units with actual commands, including failures but no blocked modes.
			commands = stages(work)
			check.assertEqual(sum(line.startswith("Test timing ") for line in lines), 1)
			for kind, expected in (("prepare", commands.count("expand")),
					("case", sum(commands.count(stage) for stage in ("execute", "inspect", "check")))):
				# Shared setup must never be charged again for each dependent execution.
				counts = [int(line.split()[1]) for line in lines if line.startswith(f"  {kind}  ")]
				check.assertEqual(counts, [expected] if expected else [])
			# The fresh run directory is the only expected difference in the summary.
			evidence.append((commands, message.replace(str(work), "<group>")))
		check.assertEqual(*evidence)
		return work

	def stages(work):
		"""Use the recorded stage labels independently of configured executable paths."""
		return [line.split()[4] for line in (work / "commands.txt").read_text().splitlines() if line.startswith("# ")]

	spec = selected()
	check.assertEqual([(task.kind, [p.name for p in task.profiles]) for task in spec.jobs], [
		("program", ["first", "both", "last"]), ("driver", ["inspect"]),
		("program", ["other"]), ("driver", ["check"])])
	check.assertEqual(spec.jobs[0].optimizer.name, "both")
	check.assertIsNone(selected("sample/first").jobs[0].optimizer)
	work = run(spec)
	commands = stages(work)
	for stage, count in (("expand", 2), ("assemble", 2), ("optimize", 1), ("execute", 5),
			("inspect", 1), ("check", 1)):
		# Distinct source paths with equal bytes must not alias each other.
		check.assertEqual(commands.count(stage), count)
	for path in ("programs/0/program.ll", "programs/0/program.bc", "programs/0/optimized.bc",
			"programs/1/program.bc", "cases/both/run", "cases/both/run-o2"):
		# Prepared products and private run directories have different lifetimes.
		check.assertTrue((work / path).exists(), path)
	check.assertFalse((work / "cases/last/run").exists())
	check.assertFalse((work / "programs/1/optimized.bc").exists())
	check.assertEqual(stages(run(selected("sample/first"))), ["expand", "assemble", "execute"])
	check.assertEqual(stages(run(selected("sample/check"))), ["check"])

	# Keep both independent failures and report interleaved jobs in table order.
	table.write_text(table.read_text().replace("first\texit\t42", "first\texit\t1").replace(
		"inspect\texit\t0", "inspect\texit\t1"))
	work = run(selected(), fails=True)
	message = (work / "failure.txt").read_text()
	check.assertLess(message.index("FAIL sample/first"), message.index("FAIL sample/inspect"))
	check.assertLess(message.index("FAIL sample/inspect"), message.index("PASS sample/both"))
	check.assertIn("PASS sample/check", message)
	check.assertIn("TEST=sample/first", message)
	check.assertIn("TEST=sample/inspect", message)
	check.assertEqual(stages(work).count("execute"), 5)
	check.assertTrue((work / "programs/0/optimized.bc").is_file())

	# A broken input blocks its own modes once and leaves the other source usable.
	main.write_text("define void @broken { ret void }\n")
	table.write_text("first\texit\t42\nboth\texit\t42\nboth\texit-o2\t42\n"
		"other\tsource\tother.xlls\nother\texit\t42\n")
	work = run(selected(), fails=True)
	message = (work / "failure.txt").read_text()
	check.assertEqual(message.count("FAIL "), 1)
	check.assertEqual(message.count("BLOCKED "), 3)
	check.assertIn("PASS sample/other", message)
	check.assertEqual(stages(work), ["expand", "expand", "assemble", "execute"])
	check.assertTrue((work / "programs/0/command-1/input-0-main.xlls").is_file())

	# Fail only opt, keeping the real assembler, layout probe and JIT.
	main.write_text(source)
	tools = root / "tools"
	tools.mkdir()
	for name in ("lli", "llvm-as", "llvm-dis", "clang"):
		# Preserve the original absolute tool selection in this child only.
		(tools / name).symlink_to(base.tools[name])
	(tools / "opt").write_text("#!/bin/sh\nexit 13\n")
	(tools / "opt").chmod(0o755)
	bad_opt = Config(root, {**config.env, "LLVM_BIN": str(tools)})
	table.write_text("both\texit\t42\nboth\texit-o2\t42\nlast\texit-o2\t42\n")
	work = run(selected(), bad_opt, fails=True)
	message = (work / "failure.txt").read_text()
	check.assertEqual(message.count("FAIL "), 1)
	check.assertEqual(message.count("BLOCKED "), 2)
	check.assertIn("PASS sample/both line 1 run", message)
	check.assertIn("got 13", message)
	check.assertEqual(stages(work).count("execute"), 1)
	check.assertTrue((work / "programs/0/program.bc").is_file())

	# The same physical input requires separate preparations for different registrations.
	headers = root / "project headers"
	headers.mkdir()
	provider = headers / "api.xlls"
	provider.write_text("&binding c <probe.h>\ndeclare i32 @abs(i32)\n")
	settings = Config(root, {**config.env, "BINDINGS_DIR": headers.name})
	table.write_text("plain\texit\t42\nbound\tbindings\nbound\texit\t42\nagain\tbindings\nagain\texit\t42\n")
	work = run(selected(), settings)
	check.assertEqual(stages(work).count("expand"), 2)
	commands = (work / "commands.txt").read_text()
	check.assertEqual(commands.count(" -I "), 1)
	check.assertIn(f" -I {shlex.quote(str(headers))}", commands)
	check.assertIn("'BINDINGS_DIR=project headers'", (work / "failure.txt").read_text())

	# A unique header prevents an implicit provider from satisfying an omitted flag.
	main.write_text("&import <probe.h> { @abs }\ndefine i32 @main() {\n  &ret @abs(-42)\n}\n")
	table.write_text("app\tbindings\napp\texit\t42\nprobe\tbindings\nprobe\tinspect\nprobe\texit\t0\n")
	work = run(selected(), settings)
	check.assertIn(str(provider.resolve()), (work / "cases/probe/command-1/stdout").read_text())
	# The unregistered sibling must still fail and replay just its own preparation.
	table.write_text(table.read_text() + "unbound\texit\t42\n")
	work = run(selected(), settings, fails=True)
	failure = (work / "failure.txt").read_text()
	check.assertIn("PASS sample/app", failure)
	check.assertIn("TEST=sample/unbound", failure)
	check.assertIn("'BINDINGS_DIR=project headers'", failure)
	check.assertNotIn(" -I ", (run(selected("sample/unbound"), settings, fails=True) / "commands.txt").read_text())

	def project(child):
		"""Exercise the selected compiler and native-only operations on the same input."""
		ops = Operations(child, child.group.case("bound"))
		ops.compile_bc(main, Path("bound.bc"))
		check.assertIn(str(provider.resolve()), ops.inspect(main)["sources"])
		check.assertEqual(ops.check(main)["diagnostics"], [])

	def ordinary(child):
		"""The preceding group's registration must not reach a later default group."""
		check.assertEqual(binding_args(), ())
		check.assertEqual(Operations(child, child.group.case("plain")).bindings, ())

	for compiler in (base.native, base.root / "bootstrap/xllc.py"):
		# A native-only probe may use the local driver even with bootstrap selected.
		selection = Config(root, {**settings.env, "COMPILER": str(compiler)})
		specs = (*groups(project, shared=True, context=True, bindings=True), *groups(ordinary, context=True))
		lines = []
		check.assertTrue(run_selected(selection, resolve(specs), 1, emit=lambda text, **kw: lines.append(text)), lines)

	# Byte-identical snippets are distinct programs with independent origins.
	main.unlink()
	(folder / "cases.xlls").write_text(f"; case module one\n{source}; case module two\n{source}")
	table.write_text("one\texit\t42\ntwo\texit\t42\n")
	check.assertEqual(stages(run(selected())).count("expand"), 2)
	(folder / "validate.py").write_text("raise AssertionError('imported during planning')\n")
	hybrid, = selected("sample/one").jobs
	check.assertEqual((hybrid.kind, len(hybrid.profiles)), ("hybrid", 2))
	python, = resolve(groups(runner_jobs, context=True))
	check.assertEqual([task.kind for task in python.jobs], ["python"])

	# Selecting one member must validate every mode and driver exactly once.
	table.write_text("both\tsource\tother.xlls\nboth\texit\t42\nboth\texit-o2\t42\n"
		"probe\tsource\tother.xlls\nprobe\tinspect\nprobe\texit\t0\n")
	validator = folder / "validate.py"
	validator.write_text('''def validate(ctx, results):
	"""Require live shared products and the original parsed driver document."""
	assert list(results) == ["both", "probe"]
	plain = results["both"]["run"]
	fast = results["both"]["run-o2"]
	probe = results["probe"]["inspect"]
	assert plain.process.returncode == fast.process.returncode == 42
	assert plain.ir == fast.ir and b"@main" in plain.ir
	assert plain.program.is_file() and fast.program.is_file()
	assert plain.cwd != fast.cwd and plain.cwd.is_dir() and fast.cwd.is_dir()
	assert probe.source == ctx.fixture / "other.xlls"
	assert probe.document["success"] and probe.process.stdout and not probe.process.stderr
	# Exclusive creation detects a second validator invocation.
	(ctx.work / "validated").touch(exist_ok=False)
''')
	work = run(selected("sample/probe"))
	check.assertTrue((work / "validated").exists())
	check.assertEqual(stages(work).count("execute"), 2)
	check.assertEqual(stages(work).count("expand"), 1)
	check.assertEqual(stages(work).count("inspect"), 1)

	# Failure must keep all evidence and a group replay, without retrying commands.
	validator.write_text('''def validate(ctx, results):
	"""Inject an error after every case succeeds."""
	raise AssertionError("cross-case mismatch")
''')
	work = run(selected("sample/probe"), fails=True)
	message = (work / "failure.txt").read_text()
	check.assertIn("validate.py: cross-case mismatch", message)
	check.assertIn("TEST=sample ", message)
	check.assertTrue((work / "programs/0/optimized.bc").is_file())
	check.assertTrue((work / "cases/probe/command-1/stdout").is_file())
	check.assertEqual(stages(work).count("execute"), 2)
	table.write_text("broken\tsource\tother.xlls\nbroken\texit\t1\n")
	work = run(selected(), fails=True)
	check.assertNotIn("cross-case mismatch", (work / "failure.txt").read_text())


def _overlap(config):
	"""Force early execution, two independent failures and a drained hard barrier."""
	check = TestCase()
	for count in (1, 2):
		# With one worker every procedure must run inline in the original order.
		started, drained, released, crossed = Event(), Event(), Event(), Event()
		lines = []

		def inline(child):
			"""A single isolated worker can run alongside this failing coordinator."""
			check.assertIs(current_thread(), main_thread())
			if count > 1:
				# The later ordinary worker and second isolated job must still be queued.
				check.assertTrue(started.wait(10))
				check.assertEqual(child.group.run._groups, {"inline", "early"})
			raise SystemExit("inline failure")

		def ordinary(child):
			"""Parallel-only work starts after the serial failure is finalized."""
			check.assertEqual(current_thread() is main_thread(), count == 1)
			check.assertTrue((child.group.run.work / "inline/failure.txt").is_file())
			(child.group.work / "temporary").touch()
			drained.set()

		def following(child):
			"""The coordinator resumes after parallel-only work has drained."""
			check.assertIs(current_thread(), main_thread())
			check.assertTrue(drained.is_set())
			check.assertFalse((child.group.run.work / "ordinary").exists())
			released.set()

		def early(child):
			"""An isolated failure may finish before its slot in the report."""
			check.assertEqual(current_thread() is main_thread(), count == 1)
			started.set()
			check.assertTrue(released.wait(10))
			raise RuntimeError("isolated failure")

		def sibling(child):
			"""The second isolated job must fit in the remaining budget."""
			check.assertTrue(released.is_set())
			(child.group.work / "temporary").touch()

		def boundary(child):
			"""The next span cannot start until retention and cleanup finish."""
			check.assertIs(current_thread(), main_thread())
			parent = child.group.run.work
			check.assertFalse((parent / "sibling").exists())
			for name in ("inline", "early"):
				# Each failure retains its own selector for independent replay.
				check.assertIn(f"TEST={name}", (parent / name / "failure.txt").read_text())
			check.assertNotIn("after", child.group.run._groups)
			crossed.set()

		def after(child):
			"""Even an eligible job cannot move ahead of the barrier."""
			check.assertTrue(crossed.is_set())

		specs = (*groups(inline, context=True), *groups(ordinary, parallel=True, context=True),
			*groups(following, context=True), *groups(early, sibling, isolated=True, context=True),
			*groups(boundary, barrier=True, context=True), *groups(after, isolated=True, context=True))
		check.assertFalse(run_selected(config, resolve(specs), count,
			emit=lambda text, **kw: lines.append(text.splitlines()[0])))
		check.assertEqual(lines, ["inline: inline failure", "PASS ordinary", "PASS following",
			"early: isolated failure", "PASS sibling", "PASS boundary", "PASS after"])

	# Filtering away all serial checks must release the coordinator's slot.
	together = Barrier(2, timeout=10)

	def left():
		"""The first isolated procedure requires its sibling to start."""
		together.wait()

	def right():
		"""The second isolated procedure occupies the last available slot."""
		together.wait()

	lines = []
	check.assertTrue(run_selected(config, resolve(groups(left, right, isolated=True)), 2,
		emit=lambda text, **kw: lines.append(text)), lines)
	check.assertEqual(lines, ["PASS left", "PASS right"])
	with check.assertRaisesRegex(ValueError, "barrier"):
		tuple(groups(left, isolated=True, barrier=True))


def runner_schedule(job):
	"""Force overlapping procedures, an exclusive barrier and a second phase."""
	check = TestCase()
	cwd, env = Path.cwd(), dict(os.environ)
	root = job.group.work
	config = Config(root, {})
	check.assertEqual(workers(config), 1)
	_overlap(config)
	for value in ("0", "-1", "two", "", "1.5"):
		# Invalid values must fail before any preparation or submission.
		with check.assertRaisesRegex(SystemExit, "positive integer"):
			workers(Config(root, {"JOBS": value}))
	check.assertEqual(workers(Config(root, {"JOBS": "4"})), 4)
	together = Barrier(2, timeout=10)
	retained = Event()
	crossed = Event()
	lines = []

	def first(child):
		"""Keep the first worker active until its later sibling has been retained."""
		path = child.group.work / "same"
		path.write_text("first")
		together.wait()
		check.assertTrue(retained.wait(10))
		check.assertTrue((child.group.run.work / "second/failure.txt").is_file())
		check.assertEqual(lines, [])
		check.assertEqual(path.read_text(), "first")
		check.assertFalse(crossed.is_set())
		child.messages.append("first completed")

	def second(child):
		"""A legacy exit must retain just this group and allow later work."""
		(child.group.work / "same").write_text("second")
		together.wait()
		original = child.retain

		def observe(reason):
			"""Signal only after the coordinator has written both replay files."""
			check.assertIs(current_thread(), main_thread())
			message = original(reason)
			retained.set()
			return message

		child.retain = observe
		raise SystemExit("deliberate parallel failure")

	def exclusive(child):
		"""The coordinator must finish cleanup and retention before entering."""
		check.assertIs(current_thread(), main_thread())
		parent = child.group.run.work
		check.assertFalse((parent / "first").exists())
		check.assertEqual((parent / "second/same").read_text(), "second")
		check.assertTrue((parent / "second/failure.txt").is_file())
		crossed.set()

	def last(child):
		"""No work from the next parallel phase can precede the barrier."""
		check.assertTrue(crossed.is_set())
		check.assertIsNot(current_thread(), main_thread())

	def record(text, **options):
		"""Check that workers never publish status directly."""
		check.assertIs(current_thread(), main_thread())
		lines.append(text.splitlines()[0])

	specs = (*groups(first, second, context=True, parallel=True), *groups(exclusive, context=True),
		*groups(last, context=True, parallel=True))
	check.assertFalse(run_selected(config, resolve(specs), 2, emit=record))
	check.assertEqual(lines, ["first completed", "PASS first", "second: deliberate parallel failure",
		"PASS exclusive", "PASS last"])
	check.assertEqual((Path.cwd(), dict(os.environ)), (cwd, env))

	# Neither raw driver can finish without its sibling running at the same time.
	drivers = root / "tests/fixtures/drivers"
	drivers.mkdir(parents=True)
	(drivers / "cases.tsv").write_text('read\tdriver\t["read"]\nread\texit\t0\n'
		'write\tdriver\t["write"]\nwrite\texit\t0\n')
	pipe = root / "ready"
	os.mkfifo(pipe)
	tool = root / "build/xllc"
	tool.write_text("""#!/bin/sh
set -e
# Raw commands must not receive implicit binding flags or source arguments.
test "$#" = 1
# Exclusive creation detects shared working directories.
set -C
echo "$1" > same
if [ "$1" = read ]; then
	# Wait for the independent writer without relying on process launch timing.
	read word < "$PIPE"
	test "$word" = write
else
	# Both children must see the same invocation-local environment override.
	echo "$1" > "$PIPE"
fi
""")
	tool.chmod(0o755)
	settings = Config(root, {"PIPE": str(pipe)}, compile_timeout=5)
	lines.clear()
	selected = resolve(plan(settings, (), "drivers"))
	try:
		check.assertTrue(run_selected(settings, selected, 2, emit=record), lines)
	finally:
		# Retained artifacts must never include a blocking FIFO.
		pipe.unlink()
	check.assertEqual(lines, ["PASS drivers"])
	check.assertEqual((Path.cwd(), dict(os.environ)), (cwd, env))
