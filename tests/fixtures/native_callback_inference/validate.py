# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check evidence order and repair guidance in the callback reports."""

from runner_support import selected


def validate(ctx, results):
	"""Keep the first concrete argument as the origin in either call order."""
	for name, stages in results.items():
		result = stages["expand"]
		error, = result.document["diagnostics"]
		if error["code"] == "conflicting_type_arguments":
			# Reverse takes the callback first, while the other calls start with the base.
			first = "@wide" if name == "reverse" else "%base"
			if selected(result.source.read_bytes(), error["related"]["location"]) != first:
				raise AssertionError(f"{name}: wrong evidence origin: {error}")
		if name == "hidden" and "wrapper" not in error["help"]:
			# The generic function requires an adapter to supply its hidden layout arguments.
			raise AssertionError(f"{name}: missing concrete adapter guidance: {error}")
