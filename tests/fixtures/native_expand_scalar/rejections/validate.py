# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check the scalar diagnostic beyond its error code."""


def validate(ctx, results):
	"""Target resolution must fail before lookup of the equally invalid RHS."""
	stderr = results["missing-target"]["expand"].process.stderr
	if b":2:1: error[" not in stderr:
		# Both names are invalid, so the error code alone cannot establish priority.
		raise AssertionError(f"missing-target: RHS visited before destination: {stderr!r}")
