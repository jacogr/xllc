# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Enumerate maintained headers for generation and disk comparisons."""

from pathlib import Path
import re


def inventory(root=Path("bindings")):
	"""Map portable header keys to source files in deterministic key order."""
	headers = {}
	seen = set()
	for source in root.rglob("*.xlls"):
		# Match catalogue.header's component grammar, including nested directories.
		key = source.relative_to(root).with_suffix(".h").as_posix()
		if not re.fullmatch(r"[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*\.h", key) or not source.is_file():
			# Invalid names would make a maintained file unreachable.
			raise ValueError(f"invalid binding path: {source}")
		if key.lower() in seen:
			# A case-insensitive checkout must preserve every source.
			raise ValueError(f"binding collision: {key}")
		seen.add(key.lower())
		headers[key] = source
	if not headers:
		# A missing source tree must never yield an empty inventory.
		raise ValueError(f"no bindings under {root}")
	return dict(sorted(headers.items()))
