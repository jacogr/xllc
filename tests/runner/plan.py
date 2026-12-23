# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Select checks and prepare only their shared Make prerequisites."""

from dataclasses import dataclass, replace
import subprocess
import sys
from typing import Callable


VERSION = "build/version.txt"
BINDINGS = "build/bindings.xlls"
NATIVE = "build/xllc"


@dataclass(frozen=True)
class Spec:
	"""One ordered check with its invocation convention and static requirements."""

	check: Callable
	context: bool
	shared: bool
	targets: tuple


def groups(*checks, native=False, shared=False, assets=(), context=False):
	"""Declare adjacent checks once, next to their shared build requirements."""
	targets = (NATIVE,) if native else assets
	return (Spec(check, context, shared, targets) for check in checks)


def plan(config, registered, selection):
	"""Resolve selected builds without probing or creating any generated inputs."""
	selected = []
	for spec in registered:
		if selection not in spec.check.__name__:
			# Unrelated groups need neither the selected compiler nor its tools.
			continue
		if spec.shared and config.local_compiler:
			# The native target owns both stages and all generated source inputs.
			spec = replace(spec, targets=(NATIVE,))
		selected.append(spec)
	if not selected:
		# Never start Make for a misspelled selector.
		sys.exit(f"No tests matched {selection!r}")
	return selected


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
