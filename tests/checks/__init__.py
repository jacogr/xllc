# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Procedural checks that prepare or mutate inputs outside fixture validation."""


def registered():
	"""Compose domain declarations in public selector order before fixture discovery."""
	from runner.plan import groups
	from . import (
		assets, bindings, bootstrap_generics, bootstrap_modules, bootstrap_symbols, callbacks,
		control_flow, development, driver, expansion, field_lowering, host, inspection,
		inspection_json, language, modules, results, self_tests, targets, type_checks, verification,
	)
	from .bindings import native_binding_metadata
	from .catalogue import native_catalogue_link, native_catalogue_report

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
