# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

from pathlib import Path
import sys

from checks import assets, bootstrap_generics, bootstrap_modules, bootstrap_symbols, inspection, language, results, self_tests
from checks import bindings, callbacks, control_flow, development, driver, expansion, field_lowering, host, inspection_json, modules, targets, type_checks, verification
from checks.bindings import native_binding_metadata
from checks.catalogue import native_catalogue_link, native_catalogue_report
from runner_support import build
from runner import Config
from runner.schedule import run_selected, workers
from runner.plan import groups, plan, prepare, resolve


def registered():
	"""Keep selector order and build requirements together during migration."""
	return (
		*self_tests.registered(),
		*bootstrap_modules.registered(),
		*bootstrap_generics.registered(),
		*language.registered(),
		*bootstrap_symbols.registered(),
		*bindings.registered(),
		*targets.registered(),
		*verification.registered(),
		*assets.registered(),
		*driver.compilation(),
		*groups(native_catalogue_link, native_catalogue_report, native=True),
		*driver.publication(),
		*host.registered(),
		*modules.registered(),
		*inspection.registered(),
		*callbacks.registered(),
		*inspection_json.registered(),
		*expansion.registered(),
		*field_lowering.registered(),
		*control_flow.registered(),
		*results.registered(),
		*type_checks.registered(),
		*groups(native_binding_metadata, native=True),
		*development.registered(),
	)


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
