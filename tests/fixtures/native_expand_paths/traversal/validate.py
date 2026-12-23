# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check lowering details that an exit status alone cannot distinguish."""


def validate(ctx, results):
	"""Inspect the exact expanded bytes used to assemble both executed programs."""
	ir = results["grouped"]["run"].ir
	if ir.count(b"call i64 @index(") != 4 or b"load %Cell," in ir or b"extractvalue %Array " not in ir:
		# Field selection must preserve storage and evaluate only runtime indices.
		raise AssertionError(f"incorrect grouped path expansion: {ir!r}")
	ir = results["opaque"]["run"].ir
	for fragment in (b"call i64 @index()", b"call i32 @next()", b"mul i64 2, %xllc.size.0",
			b"mul i64 1, %xllc.size.0", b"call void @llvm.memmove", b"store i32 42,"):
		# Repeated calls would evaluate an operand more than once.
		if ir.count(fragment) != 1:
			# Both sides of the erased copy need their own element-based offset.
			raise AssertionError(f"opaque element count for {fragment}: {ir!r}")
	start = ir.index(b"call i64 @index()")
	end = ir.index(b"call i32 @next()")
	if b"getelementptr i32, ptr %p, i64 %" not in ir[start:end] or b"getelementptr ptr, ptr %p," in ir:
		# Capture the destination first and never load a pointer to borrow a word.
		raise AssertionError(f"opaque element evaluation order or stride: {ir!r}")
