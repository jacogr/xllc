# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check primary locations for generic argument diagnostics."""

import re


def validate(ctx, results):
	"""Require the primary error at the call on line six."""
	for name, stages in results.items():
		# A column or a related note on line six cannot establish the call's location.
		stderr = stages["expand"].process.stderr
		primary = stderr.partition(b"\n")[0]
		if not re.search(rb":6:[1-9]\d*: error\[", primary):
			# Include the complete diagnostic to distinguish primary and related locations.
			raise AssertionError(f"{name}: expected line 6, got {stderr!r}")
