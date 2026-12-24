# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check lowering details that an exit status alone cannot distinguish."""


def validate(ctx, results):
	"""Check that the destination address is captured before the source call."""
	ir = results["opaque"]["ir"].ir
	start = ir.index(b"call i64 @index()")
	end = ir.index(b"call i32 @next()")
	if b"getelementptr i32, ptr %p, i64 %" not in ir[start:end]:
		# The address calculation must fall between the two side effects.
		raise AssertionError(f"opaque element evaluation order: {ir!r}")
