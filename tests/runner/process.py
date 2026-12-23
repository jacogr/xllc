# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Run byte-oriented commands and retain evidence through group validation."""

from contextlib import contextmanager
import math
import os
import shlex
import shutil
import signal
import subprocess
from time import monotonic

from . import tool_settings


class Failure(Exception):
	"""An unsuccessful test that the coordinator can report without exiting."""


def difference(label, expected, actual):
	"""Show the first differing byte or the shorter stream's end, even for binary data."""
	for offset, (left, right) in enumerate(zip(expected, actual)):
		if left != right:
			# Preserve the first difference rather than the last line of a long stream.
			break
	else:
		# One stream is a proper prefix of the other.
		offset = min(len(expected), len(actual))
	return (f"{label} differs at byte {offset}: expected {expected[offset:offset+32]!r} "
		f"({len(expected)} bytes), got {actual[offset:offset+32]!r} ({len(actual)} bytes)")


class Job:
	"""Record one group's serial commands, including setup and validation."""

	def __init__(self, group, *, records=None):
		"""Keep legacy groups lazy until they need evidence."""
		self.group = group
		self.selector = group.name
		self.commands = []
		self.records = records
		self.details = []
		self.messages = []
		self.timings = []

	@contextmanager
	def measure(self, kind, name=""):
		"""Time disjoint work on its owning thread, including unsuccessful attempts."""
		if self.group.config.env.get("XLLC_TEST_TIMING") != "1":
			# Ordinary runs keep their original output without reading the clock.
			yield
			return
		start = monotonic()
		try:
			yield
		finally:
			# Do not charge a blocked case or another worker's queue delay.
			self.timings.append((monotonic() - start, kind, self.group.name + name))

	def run(self, stage, argv, *, cwd, timeout, env=None, stdin=b"", status=0,
			stdout=None, stderr=None, case=None, line=None, inputs=()):
		"""Execute one argument vector with private overrides and byte expectations."""
		if isinstance(argv, (str, bytes)) or not argv or timeout is None or not 0 < timeout < math.inf:
			# A command string or unbounded wait is never a runner operation.
			raise ValueError("expected an argument vector and positive timeout")
		args = [os.fsdecode(arg) for arg in argv]
		config = self.group.config
		cwd = config.root / cwd
		child_env = {**config.env, **(env or {})}
		label = case.name if case is not None else ""
		if line is not None:
			# Line numbers refer to the unfiltered source table.
			label += f" line {line}"
		label = (label + f" {stage}").strip()
		record = (self.records or self.group.work) / f"command-{len(self.commands) + 1}"
		record.mkdir()
		infile = record / "stdin"
		infile.write_bytes(stdin)
		settings = list(tool_settings(child_env))
		if env is not None and "PATH" in env:
			# Preserve child lookups for this invocation without logging inherited PATH.
			settings.append(f"PATH={env['PATH']}")
		command = shlex.join(["env", *settings, *args])
		self.commands.append(f"# {label} (timeout {timeout}s)\n"
			f"(cd {shlex.quote(str(cwd))} && {command} < {shlex.quote(str(infile))})")
		out, err = record / "stdout", record / "stderr"
		try:
			for index, source in enumerate(inputs):
				# Snapshot mutable inputs before the driver can replace them.
				path = cwd / source
				shutil.copyfile(path, record / f"input-{index}-{path.name}")
			# Keep partial output even on timeout or interruption.
			with infile.open("rb") as src, out.open("wb") as dst, err.open("wb") as diag:
				result = subprocess.run(args, cwd=cwd, env=child_env,
					stdin=src, stdout=dst, stderr=diag, timeout=timeout)
		except subprocess.TimeoutExpired:
			# The original exception includes an unbounded argument vector.
			raise Failure(f"{label} timed out after {timeout}s") from None
		except OSError as exc:
			# A launch error is distinct from a child's nonzero exit.
			raise Failure(f"{label} could not start: {exc}") from None
		result.stdout, result.stderr = out.read_bytes(), err.read_bytes()
		if result.returncode < 0:
			# Signals never satisfy an expected diagnostic status.
			number = -result.returncode
			raise Failure(f"{label} killed by signal {number} ({signal.strsignal(number)})")
		if result.returncode != status:
			# Keep the raw diagnostic in the record and bound the console excerpt.
			raise Failure(f"{label} expected exit {status}, got {result.returncode}: {result.stderr[:128]!r}")
		for stream, expected in (("stdout", stdout), ("stderr", stderr)):
			# None leaves validation to the caller. Empty bytes require silence.
			actual = getattr(result, stream)
			if expected is not None and actual != expected:
				(record / f"expected-{stream}").write_bytes(expected)
				raise Failure(f"{label} {difference(stream, expected, actual)}")
		return result

	def replay(self, selector):
		"""Keep the same tool settings for a group or a qualified member retry."""
		return shlex.join(["make", "test", f"TEST={selector}", *self.group.config.make_settings])

	def retain(self, reason):
		"""Publish a fresh selector replay alongside the exact individual invocations."""
		group = self.group
		replay = self.replay(self.selector)
		message = f"{self.selector}: {reason[:1024]}\n{replay}\nartifacts: {group.work}"
		if self.details:
			# Bound each outcome separately so later independent failures remain visible.
			message += "\n" + "\n".join(self.details)
		(group.work / "commands.txt").write_text("\n".join(self.commands) + "\n")
		(group.work / "failure.txt").write_text(message + "\n")
		return message


@contextmanager
def run_group(group, *, job=None):
	"""Keep legacy exits local and defer cleanup until all assertions finish."""
	if job is None:
		# Direct callers have no previously dispatched command records.
		job = Job(group)
	try:
		yield job
	except KeyboardInterrupt:
		# Preserve the interrupt so command-line cancellation still works.
		job.retain("interrupted")
		raise
	except (SystemExit, Exception) as exc:
		# Legacy checks use sys.exit(message), including inside validators.
		raise Failure(job.retain(str(exc) or type(exc).__name__)) from exc
	else:
		if group.config.env.get("KEEP") == "1":
			# Include a replay command even when preserving a successful job.
			job.retain("passed (KEEP=1)")
		elif "work" in vars(group):
			# Only remove this group's own tree after validation.
			shutil.rmtree(group.work)
