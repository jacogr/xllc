# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Bootstrap layout inference at local declarations."""

import json
from pathlib import Path
import re
import sys

from rejection_tests import case_sources
from runner_support import bootstrap, bootstrap_api, run_example, unique


def generic_locals():
	"""Check bounded result completion and require evidence at the declaration."""
	ir = run_example("generic_locals", 42, builder=bootstrap)
	for call in (b"call %Pair @pair(", b"call i64 @width("):
		# Both nested and enclosing calls must agree on both layouts for each sibling case.
		lines = [line for line in ir.splitlines() if call in line]
		if len(lines) != 2 or not all(re.search(rb"getelementptr \(i32,.*getelementptr \(i16,", line) for line in lines):
			# Checking only the returned first stride could miss a wrong second binding.
			sys.exit(f"generic_locals: inconsistent pair layouts for {call!r}")

	folder = Path("tests/fixtures/generic_locals")
	sources = case_sources("generic_locals", folder)
	expected = json.loads((folder / "expected.json").read_text(), object_pairs_hook=unique)
	if sources.keys() != expected.keys():
		# A renamed statement must retain its diagnostic.
		sys.exit(f"generic_locals: unmatched cases {sorted(sources.keys() ^ expected.keys())}")
	expand = bootstrap_api().expand
	for name, source in sources.items():
		# Require evidence at discovery, before assembly or later annotations.
		reason = expected[name]
		if not isinstance(reason, str) or not reason.strip():
			# An empty substring would accept every error.
			sys.exit(f"generic_locals: invalid diagnostic for {name}")
		try:
			expand(source.encode())
		except ValueError as error:
			# Report the named probe when a different guard fires.
			if reason not in str(error):
				raise ValueError(f"generic_locals: {name} expected {reason!r}, got {error}") from error
		else:
			# Successful expansion loses the declaration-time guard.
			sys.exit(f"generic_locals: accepted {name}")
