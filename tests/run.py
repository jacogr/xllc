# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Select, prepare and dispatch the requested compiler checks."""

from pathlib import Path
import sys

from checks import registered
from runner import Config
from runner.plan import plan, prepare, resolve
from runner.schedule import run_selected, workers
from runner.support import build


def main():
	"""Plan once, then prepare the selected groups before any work starts."""
	config = Config(Path.cwd())
	selected = plan(config, registered(), config.env.get("TEST", ""))
	listing = config.env.get("LIST")
	show_targets = config.env.get("PLAN") == "1"
	if listing in ("1", "cases") or show_targets:
		# Keep group listings stable and expose individual selectors on request.
		for spec in selected:
			names = spec.requested or (spec.members if listing == "cases" else ())
			for name in names or (spec.name,):
				print(name, *(spec.targets if show_targets else ()), sep="\t")
		return
	selected = tuple(resolve(selected))
	count = workers(config)
	prepare(config, selected)
	build.mkdir(exist_ok=True)
	if not run_selected(config, selected, count):
		# Report every independent result before failing the invocation.
		sys.exit(1)


if __name__ == "__main__":
	# Only command-line invocation should create artifacts.
	main()
