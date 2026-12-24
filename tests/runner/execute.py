# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Execute selected manifest profiles using the shared process recorder."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from subprocess import CompletedProcess

from .ir import scopes
from .legacy import owner
from .pointers import MISSING
from .operations import Operations, bootstrap, decode, project_bindings, stable_expansion
from .process import Failure, Job
from .profiles import SNIPPET_NAME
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


@dataclass(frozen=True)
class Result:
	"""The exact invocation and products available to a fixture's validator."""

	source: Path | None
	cwd: Path
	process: CompletedProcess
	document: object = MISSING
	ir: bytes | None = None
	program: Path | None = None


def _driver(ops, profile, source):
	"""Run one native command, keeping machine and raw driver contracts distinct."""
	command = profile.command
	io = profile.io
	io.prepare(ops.case.cwd)
	doc = MISSING
	if command in ("inspect", "check"):
		# Machine commands validate JSON framing and diagnostics even on success.
		result, doc = ops.machine(command, source, profile.args, profile.exit, stdin=io.stdin)
	else:
		# Raw vectors own all arguments. Presets place the source before flags.
		args = list(profile.args) if command == "driver" else [command, source, *ops.bindings, *profile.args]
		report = ops.case.work / "report.json"
		if profile.error:
			# Expansion and build failures publish their machine diagnostics to a file.
			args.extend(["--report", report])
		result = ops.run(command, [ops.config.native, *args], status=profile.exit,
			inputs=[source] if source else (), stdin=io.stdin, stdout=profile.stdout,
			stderr=None if profile.error or profile.stderr_error else io.stderr or b"")
		if profile.stderr_error and f"error[{profile.stderr_error}]".encode() not in result.stderr:
			# The plain command has only its captured diagnostic, with no sidecar.
			raise Failure(f"expected error[{profile.stderr_error}] on stderr")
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
		doc = profile.document.verify(ops.case.cwd, result.stdout, doc, source=source)
	return Result(source, ops.case.cwd, result, doc)


@dataclass(frozen=True)
class Outcome:
	"""One command result or blocked mode, ordered by the case's first TSV row."""

	line: int
	name: str
	stage: str
	state: str
	detail: str = ""
	result: Result | None = None


def _source(case, profile):
	"""Keep real paths and materialize each snippet only in its owning case."""
	if isinstance(profile.source, bytes):
		# Identical bytes from separate snippets still need distinct source identities.
		path = (case.cwd if profile.staged_snippet else case.work) / SNIPPET_NAME
		path.write_bytes(profile.source)
		return path
	return profile.source


def _runtime(ops, profile, source, ir, program, optimized, status, *, example=False):
	"""Apply one case's inputs and expectations in its own mode directory."""
	cwd = ops.case.optimized_cwd if optimized else ops.case.cwd
	io = profile.io
	io.prepare(cwd)
	# The original examples only constrained streams when explicitly requested.
	unchecked = example and io.stdout is None and io.stderr is None and not profile.document
	result = ops.execute(program, *profile.args, cwd=cwd, status=status, stdin=io.stdin,
		stdout=None if unchecked else profile.stdout, stderr=None if unchecked else io.stderr or b"")
	io.verify(cwd, f"line {profile.line} {cwd.name}")
	doc = MISSING
	if profile.document:
		# Assertions always consume this execution's stdout and files.
		doc = profile.document.verify(cwd, result.stdout, source=source)
	return Result(source, cwd, result, doc, ir, program)


def _failure(profile, stage, exc):
	"""Bound individual failures without dropping later selectors from the summary."""
	reason = str(exc) or type(exc).__name__
	prefix = f"{profile.name} line {profile.line} "
	return Outcome(profile.line, profile.name, stage, "FAIL", reason.removeprefix(prefix).removeprefix(stage + " ")[:1024])


def _program(job, task, cases):
	"""Prepare the selected union once, then isolate each dependent execution."""
	work = job.records
	first = task.profiles[0]
	# Replaying a shared report failure must select a member that requests IR.
	owner = next((p for p in task.profiles if p.ir), first)
	ops = Operations(job, cases[owner.name], line=owner.line)
	program = optimized = None
	# All selected modes share this preparation, including optional optimization.
	with job.measure("prepare", f"/programs/{task.program}"):
		try:
			source = _source(ops.case, owner)
			if task.bootstrap:
				# Inspect Python output even when COMPILER builds the executable bitcode.
				script = ops.config.root / bootstrap
				ir = stable_expansion(owner.name, source, script)
				(work / "program.ll").write_bytes(ir)
				index = {"*": (0, len(ir))}
				document = MISSING
				output = work / "program.bc"
				builder = ops.config.compiler if task.shared else script
				expansion = ops.run("build", [builder, "build", source, *ops.bindings, "-o", output],
					inputs=[source], cwd=work)
				program = output
			else:
				# Native programs share one expansion and its optional section report.
				report = work / "expansion.json"
				flags = ("--report", report) if owner.ir else ()
				expansion = ops.expansion(source, *flags, cwd=work)
				ir = expansion.stdout
				(work / "program.ll").write_bytes(ir)
				if flags:
					# Validate one complete report before publishing the shared program.
					document = decode(report.read_bytes())
					index = scopes(ir, document)
				program = ops.compile_ir(ir, work / "program.bc", cwd=work)
		except (SystemExit, Exception) as exc:
			# Every mode requires the same compiled program. Report the cause once.
			yield _failure(owner, f"programs/{task.program} preparation", exc)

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
		# Share the expansion and compiled products. Isolate writable runtime state.
		ops = Operations(job, cases[profile.name], line=profile.line)
		modes = [("run", profile.exit, program), ("run-o2", profile.optimized, optimized)]
		if profile.ir:
			# Check the expansion first, including for compile-only cases.
			modes.insert(0, ("ir", 0, program))
		for mode, status, path in modes:
			# Each mode can succeed, fail or be blocked independently.
			if status is None:
				# Do not run a mode merely because another member requested it.
				continue
			if path is None:
				# Keep blocked dependants distinct from additional failures.
				yield Outcome(profile.line, profile.name, mode, "BLOCKED", f"programs/{task.program}")
				continue
			try:
				with job.measure("case", f"/{profile.name} {mode}"):
					if mode == "ir":
						# Validate the unoptimized expansion once, independently of runtime modes.
						for assertion in profile.ir:
							# Preserve manifest order when reporting the first mismatch.
							assertion.verify(ir, index)
						result = Result(source, work, expansion, document, ir, program)
					else:
						# Only runtime modes need a private working directory and inputs.
						result = _runtime(ops, profile, source, ir, path, mode == "run-o2", status, example=task.bootstrap)
			except (SystemExit, Exception) as exc:
				# A failing execution cannot invalidate another mode or sibling.
				yield _failure(profile, mode, exc)
			else:
				# A later sibling failure must not erase a successful mode.
				yield Outcome(profile.line, profile.name, mode, "PASS", result=result)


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
				with job.measure("case", f"/{first.name} {first.command}"):
					result = _driver(Operations(job, case, line=first.line), first, _source(case, first))
					first.io.verify(case.cwd, f"line {first.line} {first.command}")
			except (SystemExit, Exception) as exc:
				yield _failure(first, first.command, exc)
			else:
				# Include driver successes in the ordered group summary.
				yield Outcome(first.line, first.name, first.command, "PASS", result=result)
	finally:
		# The coordinator retains exact command history even on interruption.
		parent.commands.extend(job.commands)
		parent.timings.extend(job.timings)


def _validate(group, outcomes):
	"""Load only this successful fixture's validator while all artifacts still exist."""
	path = group.fixture / "validate.py"
	module = spec_from_file_location("fixture_validator", path)
	validator = module_from_spec(module)
	module.loader.exec_module(validator)
	results = {}
	for outcome in outcomes:
		# Keep both execution modes and preserve manifest order across shared programs.
		results.setdefault(outcome.name, {})[outcome.stage] = outcome.result
	if validator.validate(group, results) is not None:
		# A returned boolean cannot silently dismiss a failed comparison.
		raise Failure("validate(ctx, results) must raise on failure and return None")


def reserve(group, spec):
	"""Reserve every case and initialize shared parents before sibling submissions."""
	cases = {profile.name: group.case(profile.name) for profile in spec.profiles}
	# Individual work directories remain lazy and belong to just one task.
	group.cases
	if any(task.kind == "program" for task in spec.jobs):
		# Multiple program tasks may start simultaneously on Python 3.12 and later.
		group.programs
	return cases


def run_task(job, task, cases):
	"""Consume the whole task in one worker, including every shared execution."""
	# All profiles sharing a preparation have the same provider selection.
	with project_bindings(job.group.config, task.profiles[0].bindings):
		return tuple(_task(job, task, cases))


def execute(job, spec, *, overlapping=False):
	"""Dispatch the resolved plan serially and report outcomes in discovery order."""
	if not spec.jobs:
		# An unresolved selection must never look like a successful empty group.
		raise Failure("missing execution plan")
	if spec.jobs[0].kind == "python":
		# Keep every registered Python group indivisible, including legacy owners.
		kind = "serial" if overlapping else "exclusive"
		with owner(spec.legacy), project_bindings(job.group.config, spec.bindings), job.measure(
				"parallel" if spec.parallel else kind):
			if spec.context:
				# Migrated checks use the same job for execution and validation.
				spec.check(job)
			else:
				# Unmigrated procedures still own all of their subprocess calls.
				spec.check()
		return
	hybrid = spec.jobs[0].kind == "hybrid"
	steps = spec.jobs[0].steps if hybrid else spec.jobs
	cases = reserve(job.group, spec)
	outcomes = []
	for task in steps:
		# Task order follows first use. Reports restore interleaved case order.
		outcomes.extend(run_task(job, task, cases))
	return summarize(job, spec, outcomes)


def summarize(job, spec, outcomes):
	"""Restore manifest order across independent jobs before reporting failures."""
	hybrid = spec.jobs[0].kind == "hybrid"
	outcomes.sort(key=lambda result: result.line)
	failures = [result for result in outcomes if result.state == "FAIL"]
	if not hybrid and (len(spec.profiles) == 1 or len(failures) == 1):
		# A single failing member replays the stages it alone needs.
		name = failures[0].name if failures else spec.profiles[0].name
		job.selector = spec.manifest.selector(name)
	for result in outcomes:
		# Preserve successes alongside blocked members when retaining the group.
		selector = spec.manifest.selector(result.name)
		job.details.append(f"{result.state} {selector} line {result.line} {result.stage} {result.detail}".rstrip())
		if result.state == "FAIL" and selector != job.selector:
			# Multiple failures also get individually copyable focused retries.
			job.details.append(job.replay(selector))
	if failures:
		# Only the coordinator retains or removes the shared group tree.
		raise Failure("1 stage failed" if len(failures) == 1 else f"{len(failures)} stages failed")
	if hybrid:
		# Never re-run cases for validation or pass incomplete results after a failure.
		try:
			with job.measure("validate"):
				_validate(job.group, outcomes)
		except (SystemExit, Exception) as exc:
			# Retain the entire group and its replay even for an import error.
			raise Failure(f"validate.py: {str(exc) or type(exc).__name__}") from exc
	return tuple(outcomes)
