# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check scalar parameter setup in the IR assembled for execution."""


def validate(ctx, results):
	"""Require both local slots before the implicit entry block's parameter store."""
	ir = results["direct-store"]["run"].ir
	slots, _, _ = ir.partition(b"store i32")
	if slots.count(b"alloca i32") != 2:
		# Later locals still precede the parameter store in the implicit entry block.
		raise AssertionError(f"wrong parameter or operand setup: {ir!r}")
