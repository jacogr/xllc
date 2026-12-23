# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Execute selected manifest profiles using the shared process recorder."""

from pathlib import Path

from .documents import MISSING
from .operations import Operations, decode
from .process import Failure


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
	start, end = location.get("range", (None, None))
	# XLLC canonicalizes diagnostic origins even when argv names a fixture symlink.
	if (location.get("path") != str(source.resolve()) or type(start) is not int or type(end) is not int
			or not 0 <= start < end <= len(data)):
		# Reject empty or clipped ranges and locations in another file.
		raise Failure(f"invalid diagnostic location {location!r} in {source}")
	line = data.count(b"\n", 0, start) + 1
	column = start - data.rfind(b"\n", 0, start)
	if (type(location.get("line")) is not int or type(location.get("column")) is not int or
			location["line"] != line or location["column"] != column):
		# The human coordinates and byte range must agree.
		raise Failure(f"expected line {line}, byte column {column}, got {location!r}")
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
		profile.document.verify(ops.case.cwd, stdout, doc)


def _program(ops, profile, source):
	"""Prepare unoptimized bitcode and run only explicitly requested modes."""
	work = ops.case.work
	ir = ops.expand(source, cwd=work)
	program = ops.assemble(ir, Path("program.bc"), cwd=work)
	for optimized, status in ((False, profile.exit), (True, profile.optimized)):
		# Only the bitcode is shared between the two runs.
		if status is None:
			# An optimized-only expectation must not run the plain program.
			continue
		path = ops.optimize(program, Path("optimized.bc"), cwd=work) if optimized else program
		cwd = ops.case.optimized_cwd if optimized else ops.case.cwd
		io = profile.io
		io.prepare(cwd)
		result = ops.execute(path, *profile.args, cwd=cwd, status=status,
			stdin=io.stdin, stdout=profile.stdout, stderr=io.stderr or b"")
		io.verify(cwd, f"line {profile.line} {cwd.name}")
		if profile.document:
			# Each execution owns its stdout and generated files.
			profile.document.verify(cwd, result.stdout)


def execute(job, profiles):
	"""Materialize only selected snippets and retain the failing member's selector."""
	for profile in profiles:
		# Set the replay target before any case-specific work can fail.
		job.selector = f"{job.group.name}/{profile.name}"
		case = job.group.case(profile.name)
		ops = Operations(job, case, line=profile.line)
		source = profile.source
		if isinstance(source, bytes):
			# Never rewrite a checked-in file or share generated snippets.
			source = case.work / "source.xlls"
			source.write_bytes(profile.source)
		if profile.command == "program":
			# Program assertions apply to lli after expansion and assembly.
			_program(ops, profile, source)
		else:
			# Driver assertions apply directly to the single native invocation.
			_driver(ops, profile, source)
			profile.io.verify(case.cwd, f"line {profile.line} {profile.command}")
	if len(profiles) > 1:
		# A retained whole group should replay every successful member.
		job.selector = job.group.name
