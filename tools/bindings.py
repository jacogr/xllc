# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Enumerate maintained headers for generation and disk comparisons."""

from pathlib import Path
import runpy


# Share the bootstrap grammar without requiring a previously built compiler.
BOOTSTRAP = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bootstrap/xllc.py"))


def inventory(root=Path("bindings")):
	"""Index declared C identities, then verify bootstrap and disk reachability."""
	headers = {}
	seen = {}
	for source in sorted(root.rglob("*.xlls")):
		# A directory or an unreachable filename cannot supply a maintained header.
		path_key = source.relative_to(root).with_suffix(".h").as_posix()
		if not source.is_file() or not BOOTSTRAP["_header"].fullmatch(path_key.encode()):
			raise ValueError(f"invalid binding path: {source}")
		identity = BOOTSTRAP["binding_identity"](source.read_bytes(), source)
		if identity is None:
			# External disk overrides bypass this maintained-tree requirement.
			raise ValueError(f"{source}: missing &binding declaration")
		key = identity[1].decode("ascii")
		folded = key.casefold()
		if folded in seen:
			# Diagnose both providers even when one path also disagrees with its key.
			raise ValueError(f"binding collision for {key}: {seen[folded]} and {source}")
		seen[folded] = source
		headers[key] = source
	if not headers:
		# A missing source tree must never yield an empty inventory.
		raise ValueError(f"no bindings under {root}")
	for key, source in headers.items():
		# Bootstrap and native disk lookup still derive the path from the import.
		expected = source.relative_to(root).with_suffix(".h").as_posix()
		if key != expected:
			raise ValueError(f"{source}: declared <{key}>, expected <{expected}>")
	return dict(sorted(headers.items()))
