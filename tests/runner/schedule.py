# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Submit independent tasks between exclusive checks and collect in plan order."""

from collections import deque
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


def _dispatch(run, order, pool, count, exclusive):
	"""Keep one slot for inline work until the final serial check has run."""
	owners = {}
	pending = {}
	remaining = {}

	def submit(spec):
		"""Reserve every group on the coordinator before workers touch its paths."""
		job = _job(run, spec)
		futures, collect = _submit(pool, job, spec)
		pending[spec.name] = job, collect
		remaining[spec.name] = len(futures)
		owners.update((future, spec.name) for future in futures)

	def complete(future):
		"""Finish a group only when its last sibling has stopped writing."""
		name = owners.pop(future)
		remaining[name] -= 1
		if remaining[name] == 0:
			# Consume command records in plan order and release the finished work.
			job, collect = pending.pop(name)
			yield name, _complete(job, collect)

	def fill():
		"""Reserve a coordinator slot whenever inline work remains."""
		while early and len(pending) < count - 1:
			submit(early.popleft())

	early = deque(spec for spec in order if spec.isolated and pool is not None)
	ordinary = [spec for spec in order if pool is None or not spec.isolated]
	serial = sum(pool is None or not spec.parallel for spec in ordinary)
	for parallel, phase in groupby(ordinary, key=lambda spec: pool is not None and spec.parallel):
		if parallel:
			# Drain parallel-only work before returning to the coordinator. Isolated
			# jobs may continue across that boundary in the same bounded pool.
			fill()
			names = set()
			for spec in phase:
				# Keep every consecutive ordinary worker eligible together.
				names.add(spec.name)
				submit(spec)
			if not serial:
				# The final drain can use every slot for either kind of work.
				break
			for future in as_completed(owners):
				# Collect isolated jobs too, without waiting on them to resume.
				name = owners[future]
				yield from complete(future)
				if name not in pending:
					# All tasks belonging to this group have finished.
					names.discard(name)
				if not names:
					# Only isolated procedures remain in flight.
					break
			continue

		start = None
		for spec in phase:
			# At this point only isolated procedures can occupy worker slots.
			for future in tuple(owners):
				if future.done():
					# Reclaim finished work at each coordinator boundary.
					yield from complete(future)
			fill()
			if exclusive is not None and not owners and start is None:
				# The remaining serial suffix has no eligible overlap.
				start = monotonic()
			serial -= 1
			job = _job(run, spec)
			yield spec.name, _complete(job, partial(execute, job, spec, overlapping=bool(owners)))
		if start is not None:
			# Include failed checks in the exclusive interval.
			exclusive.append(monotonic() - start)

	for spec in early:
		# All slots are available once the coordinator has finished its checks.
		submit(spec)
	for future in as_completed(owners):
		# No future can cross a hard barrier or outlive the run directory.
		yield from complete(future)


def _announce(spec, emit):
	"""Announce cross-case checks before their ordered results."""
	if spec.requested and (not spec.manifest or spec.manifest.hybrid):
		# These checks run in full even for an individual member selection.
		emit(f"Running whole group {spec.name} for {', '.join(spec.requested)}")


def _phase(run, order, pool, count, emit, samples, exclusive):
	"""Report the longest completed prefix without delaying another group's cleanup."""
	waiting = deque(order)
	ready = {}
	_announce(waiting[0], emit)
	for name, result in _dispatch(run, order, pool, count, exclusive):
		ready[name] = result
		while waiting and waiting[0].name in ready:
			# Only the coordinator publishes messages, failures and timing samples.
			spec = waiting.popleft()
			error, messages, timings = ready.pop(spec.name)
			samples.extend(timings)
			if error is not None:
				# Independent groups continue after a reported failure.
				emit(error, file=sys.stderr)
			else:
				# Procedure messages and KEEP paths belong with their PASS line.
				for message in messages:
					emit(message)
				emit(f"PASS {spec.name}")
			yield error is None
			if waiting:
				# Preserve progress announcements for inline groups.
				_announce(waiting[0], emit)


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
	exclusive = [] if timed else None
	if timed:
		# Exclude discovery and the initial synchronous Make from worker capacity.
		start = monotonic()
	with ExitStack() as stack:
		for barrier, specs in groupby(selected, key=lambda spec: spec.barrier and count > 1):
			# Limit early submission to the selected span between hard barriers.
			order = tuple(specs)
			parallel = count > 1 and not barrier and any(spec.parallel for spec in order)
			if parallel and pool is None:
				# Initialize the lazy shared parent before any worker needs a directory.
				run.work
				pool = stack.enter_context(ThreadPoolExecutor(max_workers=count))
			for passed in _phase(run, order, pool if parallel else None, count, emit, samples, exclusive):
				# Do not short circuit after an earlier failure.
				success &= passed
	run.finish()
	if timed:
		# Reporting occurs after ordered results and before propagating failure.
		_summary(samples, monotonic() - start, sum(exclusive), count, emit)
	return success
