# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Execute selected manifest profiles using the shared process recorder."""

from dataclasses import dataclass

from .pointers import MISSING
from .operations import Operations, decode
from .process import Failure, Job
from .ranges import bounds


def validate_diagnostic(profile, source, doc):
	"""Require a single actionable primary pointing into the submitted bytes."""
	code, *selection = profile.error
	errors = doc.get("diagnostics")
	if doc.get("success") is not False or not isinstance(errors, list) or len(errors) != 1:
		# The shorthand must never hide additional primaries.
		raise Failure(f"expected one primary {code}, got {errors!r}")
	error = errors[0]
	if error.get("code") != code or any(not isinstance(error.get(key), str) or not error[key].strip()
			for key in ("message", "help")):
		# A matching code alone cannot explain the failure to a user.
		raise Failure(f"expected actionable {code}, got {error!r}")
	location = error.get("location", {})
	data = source.read_bytes()
	start, end = bounds(data, location.get("range"), location)
	if location.get("path") != str(source.resolve()) or start == end:
		# Rejection shorthand requires a nonempty primary in the canonical input.
		raise Failure(f"invalid diagnostic location {location!r} in {source}")
	if selection and data[start:end] != selection[0].encode():
		# Compare the exact bytes before any newline conversion.
		raise Failure(f"expected {selection[0]!r}, got {data[start:end][:80]!r}")


def _driver(ops, profile, source):
	"""Run one native command, keeping machine and raw driver contracts distinct."""
	command = profile.command
	io = profile.io
	io.prepare(ops.case.cwd)
	doc = MISSING
	stdout = b""
	if command in ("inspect", "check"):
		# Machine commands validate JSON framing and diagnostics even on success.
		machine = ops.inspect if command == "inspect" else ops.check
		doc = machine(source, *profile.args, status=profile.exit, stdin=io.stdin)
	else:
		# Raw vectors own all arguments. Presets place the source before flags.
		args = list(profile.args) if command == "driver" else [command, source, *profile.args]
		report = ops.case.work / "report.json"
		if profile.error:
			# Expansion and build failures publish their machine diagnostics to a file.
			args.extend(["--report", report])
		result = ops.run(command, [ops.config.native, *args], status=profile.exit,
			inputs=[source] if source else (), stdin=io.stdin, stdout=profile.stdout,
			stderr=None if profile.error else io.stderr or b"")
		stdout = result.stdout
		if profile.error:
			# Read the runner-owned rejection report once for both kinds of checks.
			doc = decode(report.read_bytes())
			if doc.get("command") != command or f"error[{profile.error[0]}]".encode() not in result.stderr:
				# The machine report and the human diagnostic must agree.
				raise Failure(f"expected {command} rejection {profile.error[0]}")
	if profile.error:
		# Both report channels must identify the same source bytes.
		validate_diagnostic(profile, source, doc)
	if profile.document:
		# Machine and rejection reports have already passed their command contracts.
		profile.document.verify(ops.case.cwd, stdout, doc, source=source)


@dataclass(frozen=True)
class Outcome:
	"""One command result or blocked mode, ordered by the case's first TSV row."""

	line: int
	name: str
	stage: str
	state: str
	detail: str = ""


def _source(case, profile):
	"""Keep real paths and materialize each snippet only in its owning case."""
	if isinstance(profile.source, bytes):
		# Identical bytes from separate snippets still need distinct source identities.
		path = case.work / "source.xlls"
		path.write_bytes(profile.source)
		return path
	return profile.source


def _runtime(ops, profile, source, program, optimized, status):
	"""Apply one case's inputs and expectations in its own mode directory."""
	cwd = ops.case.optimized_cwd if optimized else ops.case.cwd
	io = profile.io
	io.prepare(cwd)
	result = ops.execute(program, *profile.args, cwd=cwd, status=status,
		stdin=io.stdin, stdout=profile.stdout, stderr=io.stderr or b"")
	io.verify(cwd, f"line {profile.line} {cwd.name}")
	if profile.document:
		# Assertions always consume this execution's stdout and files.
		profile.document.verify(cwd, result.stdout, source=source)


def _failure(profile, stage, exc):
	"""Bound individual failures without dropping later selectors from the summary."""
	reason = str(exc) or type(exc).__name__
	prefix = f"{profile.name} line {profile.line} "
	return Outcome(profile.line, profile.name, stage, "FAIL", reason.removeprefix(prefix).removeprefix(stage + " ")[:1024])


def _program(job, task, cases):
	"""Prepare the selected union once, then isolate each dependent execution."""
	work = job.records
	first = task.profiles[0]
	ops = Operations(job, cases[first.name], line=first.line)
	program = optimized = None
	try:
		source = _source(ops.case, first)
		ir = ops.expand(source, cwd=work)
		(work / "program.ll").write_bytes(ir)
		program = ops.assemble(ir, work / "program.bc", cwd=work)
	except (SystemExit, Exception) as exc:
		# Every mode requires the same assembled program. Report the cause once.
		yield _failure(first, f"programs/{task.program} preparation", exc)

	owner = task.optimizer
	if program is not None and owner is not None:
		# Attribute optional preparation to a case that actually requests O2.
		try:
			optimizer = Operations(job, cases[owner.name], line=owner.line)
			optimized = optimizer.optimize(program, work / "optimized.bc", cwd=work)
		except (SystemExit, Exception) as exc:
			# Ordinary bitcode remains valid when an optimized build fails.
			yield _failure(owner, f"programs/{task.program} optimization", exc)

	for profile in task.profiles:
		# Only executable products are shared. Writable state belongs to this case.
		ops = Operations(job, cases[profile.name], line=profile.line)
		for mode, status, path in (("run", profile.exit, program), ("run-o2", profile.optimized, optimized)):
			# Each mode can succeed, fail or be blocked independently.
			if status is None:
				# Do not run a mode merely because another member requested it.
				continue
			if path is None:
				# Keep blocked dependants distinct from additional failures.
				yield Outcome(profile.line, profile.name, mode, "BLOCKED", f"programs/{task.program}")
				continue
			try:
				_runtime(ops, profile, source, path, mode == "run-o2", status)
			except (SystemExit, Exception) as exc:
				# A failing execution cannot invalidate another mode or sibling.
				yield _failure(profile, mode, exc)
			else:
				# A later sibling failure must not erase a successful mode.
				yield Outcome(profile.line, profile.name, mode, "PASS")


def _task(parent, task, cases):
	"""Run one independent task with private command records under its artifacts."""
	first = task.profiles[0]
	if task.kind == "program":
		# Preparation output is separate from all writable execution directories.
		records = parent.group.programs / str(task.program)
		records.mkdir()
	else:
		# Each native driver invocation owns exactly one case.
		records = cases[first.name].work
	job = Job(parent.group, records=records)
	try:
		if task.kind == "program":
			# Members of one program always run serially.
			yield from _program(job, task, cases)
		else:
			# Driver failures are local to this invocation.
			case = cases[first.name]
			try:
				_driver(Operations(job, case, line=first.line), first, _source(case, first))
				first.io.verify(case.cwd, f"line {first.line} {first.command}")
			except (SystemExit, Exception) as exc:
				yield _failure(first, first.command, exc)
			else:
				# Include driver successes in the ordered group summary.
				yield Outcome(first.line, first.name, first.command, "PASS")
	finally:
		# The coordinator retains exact command history even on interruption.
		parent.commands.extend(job.commands)


def execute(job, spec):
	"""Dispatch the resolved plan serially and report outcomes in discovery order."""
	if not spec.jobs:
		# An unresolved selection must never look like a successful empty group.
		raise Failure("missing execution plan")
	if spec.jobs[0].kind == "python":
		# Keep every registered Python group indivisible, including legacy owners.
		if spec.context:
			# Migrated checks use the same job for execution and validation.
			spec.check(job)
		else:
			# Unmigrated procedures still own all of their subprocess calls.
			spec.check()
		return
	if spec.jobs[0].kind == "hybrid":
		# Never run a manifest without its required validator.
		raise Failure("validate.py execution is not available yet")

	cases = {profile.name: job.group.case(profile.name) for profile in spec.profiles}
	outcomes = []
	for task in spec.jobs:
		# Task order follows first use. Reports restore interleaved case order.
		outcomes.extend(_task(job, task, cases))
	outcomes.sort(key=lambda result: result.line)
	failures = [result for result in outcomes if result.state == "FAIL"]
	if len(spec.profiles) == 1 or len(failures) == 1:
		# A single failing member replays the stages it alone needs.
		name = failures[0].name if failures else spec.profiles[0].name
		job.selector = f"{spec.name}/{name}"
	for result in outcomes:
		# Preserve successes alongside blocked members when retaining the group.
		selector = f"{spec.name}/{result.name}"
		job.details.append(f"{result.state} {selector} line {result.line} {result.stage} {result.detail}".rstrip())
		if result.state == "FAIL" and selector != job.selector:
			# Multiple failures also get individually copyable focused retries.
			job.details.append(job.replay(selector))
	if failures:
		# Only the coordinator retains or removes the shared group tree.
		raise Failure("1 stage failed" if len(failures) == 1 else f"{len(failures)} stages failed")
	return tuple(outcomes)
