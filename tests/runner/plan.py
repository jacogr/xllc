# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Select checks and prepare only their shared Make prerequisites."""

from dataclasses import dataclass, replace
from pathlib import Path
import subprocess
import sys
from typing import Callable, Optional

from .discovery import Legacy, Manifest, discover
from .profiles import Profile, profiles


VERSION = "build/version.txt"
NATIVE = "build/xllc"


@dataclass(frozen=True)
class Task:
	"""One serial unit, with all selected users of a shared program together."""

	kind: str
	profiles: tuple
	program: Optional[int] = None
	optimizer: Optional[Profile] = None
	steps: tuple = ()
	bootstrap: bool = False
	shared: bool = False


def tasks(spec, selected):
	"""Partition only after filtering, preserving the first use of each program."""
	if not spec.manifest:
		# Procedural owners retain their complete custom invocation.
		yield Task("python", ())
	elif spec.manifest.hybrid:
		# A validator owns one indivisible job, including all preparation steps.
		yield Task("hybrid", selected, steps=tuple(_case_tasks(selected, spec)))
	else:
		# Declarative jobs can fail independently without a shared validator.
		yield from _case_tasks(selected, spec)


def _case_tasks(selected, spec):
	"""Use the same preparation rules inside and outside a hybrid group."""
	units = {}
	for profile in selected:
		# A shared source can have different explicit provider selections.
		# Arguments, input bytes and requested execution modes are runtime choices.
		if profile.command == "program" and isinstance(profile.source, Path):
			# Alias paths resolve to a single input. Keep the original paths in profiles.
			key = profile.source.resolve(), profile.bindings
		else:
			# Every driver and every materialized snippet owns a distinct invocation.
			key = profile.name
		units.setdefault(key, []).append(profile)
	index = 0
	for members in units.values():
		# Number programs locally so driver jobs do not consume artifact indices.
		if members[0].command == "program":
			# One requesting member owns the union's optional optimization stage.
			owner = next((p for p in members if p.optimized is not None), None)
			yield Task("program", tuple(members), index, owner, bootstrap=bool(spec.bootstrap), shared=spec.shared)
			index += 1
		else:
			# Even repeated driver inputs must run separately.
			yield Task("driver", tuple(members))


@dataclass(frozen=True)
class Spec:
	"""One ordered check with its invocation convention and static requirements."""

	check: Optional[Callable]
	context: bool
	shared: bool
	targets: tuple
	tables: tuple = ()
	manifest: Optional[Manifest] = None
	members: tuple = ()
	requested: tuple = ()
	profiles: tuple = ()
	jobs: tuple = ()
	legacy: tuple = ()
	parallel: bool = False
	isolated: bool = False
	barrier: bool = False
	bindings: bool = False
	bootstrap: str = ""

	@property
	def name(self):
		"""Use the directory selector for manifests and the Python name otherwise."""
		if self.bootstrap:
			# The registration also has a name before its manifest is attached.
			return self.bootstrap
		return self.manifest.name if self.manifest else self.check.__name__


def bootstrap_fixture(name, *, shared=False):
	"""Check Python expansion, then build with Python or the selected shared compiler."""
	return Spec(None, True, shared, (), bootstrap=name)


def groups(*checks, native=False, shared=False, assets=(), context=False, parallel=False,
		isolated=False, barrier=False, bindings=False):
	"""Declare adjacent checks once, next to their shared build requirements."""
	if barrier and (parallel or isolated):
		# A process-wide change must never reach a worker.
		raise ValueError("a barrier cannot run in parallel")
	targets = (NATIVE,) if native else assets
	for check in checks:
		if isinstance(check, Legacy):
			# Keep the original callback, context flag and requirements together.
			tables, check = check.tables, check.check
		else:
			# Ordinary checks own no legacy tables.
			tables = ()
		yield Spec(check, context, shared, targets, tables, parallel=parallel or isolated,
			isolated=isolated, barrier=barrier, bindings=bindings)


def _native_fixture(manifest):
	"""Plan the same native jobs for independent and transferred tables."""
	return Spec(None, True, False, (NATIVE,), manifest=manifest, members=manifest.selectors, parallel=True)


def plan(config, registered, selection):
	"""Resolve selected builds without probing or creating any generated inputs."""
	registered = tuple(registered)
	try:
		root = config.root / "tests/fixtures"
		owned, manifests = discover(root, (spec for spec in registered if not spec.bootstrap))
	except (OSError, ValueError) as exc:
		# Invalid ownership must fail even when filtering would hide the conflict.
		sys.exit(f"fixture discovery failed: {exc}")
	available = {manifest.name: manifest for manifest in manifests if not manifest.parent}
	rejections = {manifest.parent: manifest for manifest in manifests if manifest.parent}
	items = []
	for spec in registered:
		# A bootstrap fixture is discovered normally but owns its original selector position.
		if spec.bootstrap:
			manifest = available.pop(spec.bootstrap, None)
			if not manifest:
				# Source-only builds omit the entire fixtures tree.
				if root.exists():
					# A duplicate registration consumes the same manifest twice.
					sys.exit(f"missing or duplicate bootstrap fixture: {spec.bootstrap}")
				continue
			items.append(replace(spec, manifest=manifest, members=manifest.selectors))
			continue
		if spec.name in rejections:
			# List the original diagnostic selectors before the retained execution rows.
			items.append(_native_fixture(rejections[spec.name]))
		# Keep discovery order across multiple tables belonging to one Python owner.
		tables = tuple(owned.get(spec.name, ()))
		names = tuple(name for table in tables for name in table.selectors)
		items.append(replace(spec, members=names, legacy=tables))
	items.extend(_native_fixture(manifest) for manifest in available.values())
	qualified = "/" in selection
	exact = qualified and any(selection == spec.name or selection in spec.members for spec in items)

	def matches(name):
		"""A fully qualified selector takes precedence over longer partial matches."""
		return selection == name if exact else selection in name

	selected = []
	for spec in items:
		if not matches(spec.name):
			if not qualified:
				# Preserve unqualified substring filtering on original group names.
				continue
			requested = tuple(name for name in spec.members if matches(name))
			if not requested:
				continue
			spec = replace(spec, requested=requested)
		if spec.tables and not spec.members:
			# Reduced source trees may list unrelated Python checks without legacy fixtures.
			sys.exit(f"{spec.name}: missing registered fixture tables")
		if spec.shared and config.local_compiler:
			# The native target owns both stages and the version asset.
			spec = replace(spec, targets=(NATIVE,))
		selected.append(spec)
	if not selected:
		# Never start Make for a misspelled selector.
		sys.exit(f"No tests matched {selection!r}")
	return selected


def resolve(selected):
	"""Validate selected manifests after read-only listing and before Make."""
	for spec in selected:
		# A hybrid validator always sees the full manifest, even on a member selection.
		members = ()
		if spec.manifest:
			# Resolve just the selected declarative members before grouping sources.
			requested = () if spec.manifest.hybrid else spec.requested
			try:
				members = tuple(profiles(spec.manifest, requested))
				if spec.bootstrap:
					# Stage 1 exposes module bytes without native function reports.
					for profile in members:
						# Reject unsupported requests before preparing any tools.
						if profile.command != "program" or any(row.scope != "*" for row in profile.ir):
							raise ValueError(f"{spec.name}/{profile.name}: bootstrap requires a program with module IR")
			except (OSError, ValueError) as exc:
				# Reject invalid inputs before any build or job can start.
				sys.exit(f"invalid fixture: {exc}")
		yield replace(spec, profiles=members, jobs=tuple(tasks(spec, members)))


def prepare(config, selected):
	"""Run one synchronous Make without inheriting a closed parent jobserver."""
	targets = {target for spec in selected for target in spec.targets}
	if not targets:
		# Bootstrap and external builds may require no preparation at all.
		return
	env = dict(config.env)
	for key in ("MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEOVERRIDES", "JOBS"):
		# The runner is a normal recipe. Its children have no jobserver descriptors.
		env.pop(key, None)
	for setting in config.make_settings:
		# Make needs the original compiler and tool spellings for settings equality.
		key, value = setting.split("=", 1)
		env[key] = value
	args = [env.get("MAKE", "make")]
	for key in ("XLLC_ROOT", "BINDINGS_DIR", "LDFLAGS"):
		if key in env:
			# The outer Make already selected the root and appended platform flags.
			args.append(f"{key}={env[key]}")
	# Build the native unit once even if other groups requested its inputs.
	args.extend([NATIVE] if NATIVE in targets else sorted(targets))
	try:
		subprocess.run(args, cwd=config.root, env=env, check=True)
	except (OSError, subprocess.CalledProcessError) as exc:
		# No group may start against a partially refreshed toolchain.
		sys.exit(f"test preparation failed: {exc}")
