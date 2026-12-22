# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Enumerate and stage the same header tree used by the disk provider."""

from pathlib import Path
import re
import shutil
import sys


def inventory(root=Path("bindings")):
	"""Map portable header keys to source files in deterministic key order."""
	headers = {}
	seen = set()
	for source in root.rglob("*.xlls"):
		# Match catalogue.header's component grammar, including nested directories.
		key = source.relative_to(root).with_suffix(".h").as_posix()
		if not re.fullmatch(r"[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*\.h", key) or not source.is_file():
			# Invalid names would make an installed file unreachable.
			raise ValueError(f"invalid binding path: {source}")
		if key.lower() in seen:
			# A case-insensitive installation must preserve every source.
			raise ValueError(f"binding collision: {key}")
		seen.add(key.lower())
		headers[key] = source
	if not headers:
		# A missing source tree must never yield a compiler-only package.
		raise ValueError(f"no bindings under {root}")
	return dict(sorted(headers.items()))


if __name__ == "__main__":
	# Stage only validated sources, preserving directories beneath the prefix.
	for source in inventory().values():
		target = Path(sys.argv[1]) / source.relative_to("bindings")
		target.parent.mkdir(parents=True, exist_ok=True)
		shutil.copyfile(source, target)
		target.chmod(0o644)
