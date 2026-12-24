# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Bootstrap layout inference at local declarations."""

import re
import sys

from checks.bootstrap_rejections import bootstrap_rejections
from runner.operations import bootstrap
from runner.support import run_example


def generic_locals():
	"""Check bounded result completion and require evidence at the declaration."""
	ir = run_example("generic_locals", 42, builder=bootstrap)
	for call in (b"call %Pair @pair(", b"call i64 @width("):
		# Both nested and enclosing calls must agree on both layouts for each sibling case.
		lines = [line for line in ir.splitlines() if call in line]
		if len(lines) != 2 or not all(re.search(rb"getelementptr \(i32,.*getelementptr \(i16,", line) for line in lines):
			# Checking only the returned first stride could miss a wrong second binding.
			sys.exit(f"generic_locals: inconsistent pair layouts for {call!r}")

	bootstrap_rejections("generic_locals")
