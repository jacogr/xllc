# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check corrective guidance and locations for rejected loops."""


def validate(ctx, results):
	"""Check the captured diagnostics from each plain expansion."""
	for name, stages in results.items():
		# Related locations depend on the diagnostic and the rejected construct.
		stderr = stages["expand"].process.stderr
		if b"help:" not in stderr:
			# Every loop rejection must give corrective guidance.
			raise AssertionError(f"{name}: missing help: {stderr!r}")
		if b"error[invalid_try_result]" in stderr and (b":3:2: error[" not in stderr or b":1:8: note:" not in stderr):
			# Cite both the propagation directive and the incompatible return type.
			raise AssertionError(f"{name}: missing guard locations: {stderr!r}")
