# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Select checks and prepare only their shared Make prerequisites."""

from dataclasses import dataclass, replace
import subprocess
import sys
from typing import Callable, Optional

from .discovery import Legacy, Manifest, discover
from .profiles import profiles


VERSION = "build/version.txt"
BINDINGS = "build/bindings.xlls"
NATIVE = "build/xllc"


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

	@property
	def name(self):
		"""Use the directory selector for manifests and the Python name otherwise."""
		return self.manifest.name if self.manifest else self.check.__name__


def groups(*checks, native=False, shared=False, assets=(), context=False):
	"""Declare adjacent checks once, next to their shared build requirements."""
	targets = (NATIVE,) if native else assets
	for check in checks:
		if isinstance(check, Legacy):
			# Keep the original callback, context flag and requirements together.
			yield Spec(check.check, context, shared, targets, check.tables)
		else:
			yield Spec(check, context, shared, targets)


def plan(config, registered, selection):
	"""Resolve selected builds without probing or creating any generated inputs."""
	registered = tuple(registered)
	try:
		owned, manifests = discover(config.root / "tests/fixtures", registered)
	except (OSError, ValueError) as exc:
		# Invalid ownership must fail even when filtering would hide the conflict.
		sys.exit(f"fixture discovery failed: {exc}")
	items = [replace(spec, members=tuple(owned.get(spec.name, ()))) for spec in registered]
	for manifest in manifests:
		# Directory selectors are relative to the fixture root, independent of Python names.
		members = tuple(f"{manifest.name}/{name}" for name in manifest.members)
		items.append(Spec(None, True, False, (NATIVE,), manifest=manifest, members=members))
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
			# The native target owns both stages and all generated source inputs.
			spec = replace(spec, targets=(NATIVE,))
		selected.append(spec)
	if not selected:
		# Never start Make for a misspelled selector.
		sys.exit(f"No tests matched {selection!r}")
	return selected


def resolve(selected):
	"""Validate selected manifests after read-only listing and before Make."""
	for spec in selected:
		if not spec.manifest:
			yield spec
			continue
		if spec.manifest.hybrid:
			# Never skip the validator while the hybrid adapter is pending.
			sys.exit(f"{spec.name}: validate.py execution is not available yet")
		try:
			yield replace(spec, profiles=tuple(profiles(spec.manifest, spec.requested)))
		except (OSError, ValueError) as exc:
			sys.exit(f"invalid fixture: {exc}")


def prepare(config, selected):
	"""Run one synchronous Make without inheriting a closed parent jobserver."""
	targets = {target for spec in selected for target in spec.targets}
	if not targets:
		# Bootstrap and external builds may require no preparation at all.
		return
	env = dict(config.env)
	for key in ("MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEOVERRIDES"):
		# The runner is a normal recipe. Its children have no jobserver descriptors.
		env.pop(key, None)
	for setting in config.make_settings:
		# Make needs the original compiler and tool spellings for settings equality.
		key, value = setting.split("=", 1)
		env[key] = value
	args = [env.get("MAKE", "make")]
	for key in ("XLLC_ROOT", "LDFLAGS"):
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
