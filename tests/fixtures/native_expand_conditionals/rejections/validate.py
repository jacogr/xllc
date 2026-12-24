# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check corrective guidance and locations for rejected conditionals."""


def validate(ctx, results):
	"""Check the captured diagnostics from each plain expansion."""
	for name, stages in results.items():
		# Related locations depend on the diagnostic and the rejected construct.
		stderr = stages["expand"].process.stderr
		if b"help:" not in stderr:
			# Every conditional rejection must give corrective guidance.
			raise AssertionError(f"{name}: missing help: {stderr!r}")
		if b"error[native_region_mismatch]" in stderr and (b"note:" not in stderr or b"at line " not in stderr):
			# Retain the branch, conflicting target and region boundary together.
			raise AssertionError(f"{name}: incomplete jump diagnostic: {stderr!r}")
		if name == "closed-arms" and b":3:2: note:" not in stderr:
			# The whole conditional closed the block, not just its last return.
			raise AssertionError(f"{name}: wrong terminator origin: {stderr!r}")
