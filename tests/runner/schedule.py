# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Submit independent tasks between exclusive checks and collect in plan order."""

from concurrent.futures import ThreadPoolExecutor, wait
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
	"""Return a coordinator action, never a worker waiting for another worker."""
	if pool is None:
		# Exclusive procedures and local serial runs use the calling thread.
		return partial(execute, job, spec)
	if not spec.manifest or spec.manifest.hybrid:
		# A hybrid keeps its cases and its validator together on one worker.
		return pool.submit(execute, job, spec).result

	cases = reserve(job.group, spec)
	pending = []
	for task in spec.jobs:
		# A single task owns its record list even when the group has many drivers.
		child = Job(job.group)
		pending.append((child, pool.submit(run_task, child, task, cases)))

	def collect():
		"""Join every sibling before a failure can trigger retention or cleanup."""
		wait([future for _, future in pending])
		for child, _ in pending:
			# Record commands in plan order even when a worker raised unexpectedly.
			job.commands.extend(child.commands)
			job.timings.extend(child.timings)
		outcomes = [item for _, future in pending for item in future.result()]
		summarize(job, spec, outcomes)

	return collect


def _phase(run, specs, pool, emit, samples):
	"""Dispatch a complete independent interval, or one exclusive check inline."""
	pending = []
	for spec in specs:
		# Only the coordinator reserves names and initializes the shared run tree.
		folder = spec.manifest.folder if spec.manifest else "tests"
		group = run.group(spec.name, folder, hierarchical=bool(spec.manifest))
		job = Job(group)
		pending.append((spec, job, _submit(pool, job, spec)))
	for spec, job, collect in pending:
		# The next exclusive boundary cannot open until all earlier jobs have joined.
		if spec.requested and (not spec.manifest or spec.manifest.hybrid):
			# These owners must run their cross-case checks for any member selection.
			emit(f"Running whole group {spec.name} for {', '.join(spec.requested)}")
		try:
			with run_group(job.group, job=job):
				collect()
		except Failure as exc:
			# Retain the failed group and continue with every independent result.
			emit(str(exc), file=sys.stderr)
			yield False
			continue
		finally:
			# Only the coordinator aggregates completed workers, in submission order.
			samples.extend(job.timings)
		for message in job.messages:
			# Reviewed procedures defer their progress lines until discovery order.
			emit(message)
		if run.config.env.get("KEEP") == "1":
			# Successful retained jobs have the same artifact marker as serial runs.
			emit(f"artifacts: {job.group.work}")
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
