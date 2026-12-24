# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check the operands diagnostic beyond its error code."""


def validate(ctx, results):
	"""Give the author a placement that does not alter the predecessor edges."""
	stderr = results["phi-expression"]["expand"].process.stderr
	if b"incoming path" not in stderr:
		# The placement advice must identify the edge where evaluation belongs.
		raise AssertionError(f"phi-expression: missing phi guidance: {stderr!r}")
