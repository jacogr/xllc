# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""In-process bootstrap rejection checks for named source fixtures."""

import json
from pathlib import Path
import sys

from runner.operations import bootstrap_api, unique
from runner.rejections import case_sources


def bootstrap_rejections(group):
	"""Expand the group's probes on one translator and match each diagnostic fragment."""
	folder = Path("tests/fixtures") / group
	sources = case_sources(group, folder)
	expected = json.loads((folder / "expected.json").read_text(), object_pairs_hook=unique)
	if sources.keys() != expected.keys():
		# A renamed statement must retain its diagnostic.
		sys.exit(f"{group}: unmatched cases {sorted(sources.keys() ^ expected.keys())}")
	expand = bootstrap_api().expand
	for name, source in sources.items():
		# Check the bootstrap diagnostic before any assembly.
		reason = expected[name]
		if not isinstance(reason, str) or not reason.strip():
			# An empty substring would accept every error.
			sys.exit(f"{group}: invalid diagnostic for {name}")
		try:
			expand(source.encode())
		except ValueError as error:
			# Report the named probe when a different guard fires.
			if reason not in str(error):
				raise ValueError(f"{group}: {name} expected {reason!r}, got {error}") from error
		else:
			# Every fixture here must fail during expansion.
			sys.exit(f"{group}: accepted {name}")
