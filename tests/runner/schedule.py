# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Submit independent tasks between exclusive checks and collect in plan order."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from functools import partial
from itertools import groupby
import re
import sys
from time import monotonic

from . import Run
from .execute import execute, reserve, run_task, summarize
from .process import Failure, Job, run_group


def workers(config):
	"""Validate the explicit worker limit before Make can start preparation."""
	value = config.env.get("JOBS", "1")
	if not re.fullmatch("[0-9]+", value) or not value.strip("0"):
		# Reject a typo instead of silently choosing a platform-dependent default.
		sys.exit("JOBS must be a positive integer")
	return int(value)


def _submit(pool, job, spec):
	"""Return the futures owned by one group and its coordinator action."""
	if not spec.manifest or spec.manifest.hybrid:
		# A hybrid keeps its cases and its validator together on one worker.
		future = pool.submit(execute, job, spec)
		return (future,), future.result

	cases = reserve(job.group, spec)
	pending = []
	for task in spec.jobs:
		# A single task owns its record list even when the group has many drivers.
		child = Job(job.group)
		pending.append((child, pool.submit(run_task, child, task, cases)))

	def collect():
		"""All siblings are done, even if an earlier worker raised."""
		for child, _ in pending:
			# Record commands in plan order even when a worker raised unexpectedly.
			job.commands.extend(child.commands)
			job.timings.extend(child.timings)
		outcomes = [item for _, future in pending for item in future.result()]
		summarize(job, spec, outcomes)

	return tuple(future for _, future in pending), collect


def _job(run, spec):
	"""Reserve group paths on the coordinator before dispatch."""
	folder = spec.manifest.folder if spec.manifest else "tests"
	return Job(run.group(spec.name, folder, hierarchical=bool(spec.manifest)))


def _complete(job, collect):
	"""Finalize the group immediately and keep only data needed for reporting."""
	try:
		with run_group(job.group, job=job):
			collect()
	except Failure as exc:
		# The failure report and retained files are complete before publication.
		return str(exc), (), job.timings
	if job.group.config.env.get("KEEP") == "1":
		# Include retained successes at their original position in the output.
		job.messages.append(f"artifacts: {job.group.work}")
	return None, job.messages, job.timings


def _parallel(run, specs, pool):
	"""Finish each group on the coordinator when its last future completes."""
	owners = {}
	pending = {}
	remaining = {}
	for spec in specs:
		# A program, driver or whole hybrid contributes one completion.
		job = _job(run, spec)
		futures, collect = _submit(pool, job, spec)
		pending[spec.name] = job, collect
		remaining[spec.name] = len(futures)
		owners.update((future, spec.name) for future in futures)
	for future in as_completed(owners):
		# Never clean shared parents while another task can still write to them.
		name = owners.pop(future)
		remaining[name] -= 1
		if remaining[name] == 0:
			# Consume command records in plan order and release the finished work.
			job, collect = pending.pop(name)
			yield name, _complete(job, collect)


def _phase(run, specs, pool, emit, samples):
	"""Report the longest completed prefix without delaying another group's cleanup."""
	order = tuple(specs)
	completions = _parallel(run, order, pool) if pool is not None else None
	ready = {}
	for spec in order:
		# Announce a whole-group selection before its ordered results.
		if spec.requested and (not spec.manifest or spec.manifest.hybrid):
			# Cross-case checks still run for any individual member selection.
			emit(f"Running whole group {spec.name} for {', '.join(spec.requested)}")
		if completions is None:
			# Exclusive and local serial checks still run inline in discovery order.
			job = _job(run, spec)
			result = _complete(job, partial(execute, job, spec))
		else:
			# Finish later groups while an earlier one is still running.
			while spec.name not in ready:
				name, result = next(completions)
				ready[name] = result
			result = ready.pop(spec.name)
		error, messages, timings = result
		samples.extend(timings)
		if error is not None:
			# Independent groups continue after a reported failure.
			emit(error, file=sys.stderr)
			yield False
			continue
		for message in messages:
			# Procedure messages and KEEP paths belong with their PASS line.
			emit(message)
		emit(f"PASS {spec.name}")
		yield True


def _summary(samples, wall, exclusive, count, emit):
	"""Count each busy interval once, with one occupied slot during serial work."""
	busy = sum(seconds for seconds, _, _ in samples)
	capacity = wall * count
	idle = max(0, capacity - busy)
	emit(f"Test timing  scheduled {wall:.2f}s  exclusive phases {exclusive:.2f}s  "
		f"workers {count}  busy {busy:.2f}  idle {idle:.2f} worker-seconds")
	for kind in ("prepare", "case", "validate"):
		# Keep short fixture work visible even when procedures dominate the ranking.
		values = [seconds for seconds, category, _ in samples if category == kind]
		if values:
			# An unselected category contributes neither work nor a misleading row.
			emit(f"  {kind}  {len(values)} units  {sum(values):.2f} worker-seconds")
	for seconds, kind, name in sorted(samples, key=lambda row: -row[0])[:10]:
		# Stable sorting keeps equally long units in discovery order.
		emit(f"  {seconds:8.2f}s  {kind}  {name}")


def run_selected(config, selected, count, *, emit=print):
	"""Use one bounded pool and drain each phase before crossing a barrier."""
	run = Run(config)
	success = True
	pool = None
	samples = []
	timed = config.env.get("XLLC_TEST_TIMING") == "1"
	exclusive = 0
	if timed:
		# Exclude discovery and the initial synchronous Make from worker capacity.
		start = monotonic()
	with ExitStack() as stack:
		for parallel, specs in groupby(selected, key=lambda spec: spec.parallel and count > 1):
			if parallel:
				# Initialize the lazy shared parent before any worker needs a directory.
				run.work
				if pool is None:
					# A purely exclusive selection needs no worker threads.
					pool = stack.enter_context(ThreadPoolExecutor(max_workers=count))
			elif timed:
				# Include the entire barrier interval, even for failed procedures.
				phase = monotonic()
			for passed in _phase(run, specs, pool if parallel else None, emit, samples):
				# Do not short circuit after an earlier failure.
				success &= passed
			if timed and not parallel:
				# The coordinator has drained this exclusive sequence.
				exclusive += monotonic() - phase
	run.finish()
	if timed:
		# Reporting occurs after ordered results and before propagating failure.
		_summary(samples, monotonic() - start, exclusive, count, emit)
	return success
