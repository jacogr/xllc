# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Enumerate maintained headers for ABI checks and source audits."""

import os
from pathlib import Path
import runpy


# Share the bootstrap grammar without requiring a previously built compiler.
BOOTSTRAP = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bootstrap/xllc.py"))


def selected_headers():
	"""Compare maintained layout at the default path and follow markers in a selected tree."""
	default = Path(__file__).resolve().parents[1] / "bindings"
	root = Path(os.environ.get("BINDINGS_DIR", default))
	if root.resolve() == default.resolve():
		# Keep strict layout and collision checks for the maintained sources.
		return inventory(default)
	registry = BOOTSTRAP["BindingRegistry"](None)
	registry.discover(str(root))
	# Ignore helpers and web keys in a mixed application directory.
	return {key.decode("ascii"): path for key, path in sorted(registry.headers.items())
		if registry.files[path][0] == b"c"}


def inventory(root):
	"""Index declared C identities, then verify maintained path conventions."""
	headers = {}
	seen = {}
	for source in sorted(root.rglob("*.xlls")):
		# A directory or an unreachable filename cannot supply a maintained header.
		path_key = source.relative_to(root).with_suffix(".h").as_posix()
		if not source.is_file() or not BOOTSTRAP["_header"].fullmatch(path_key.encode()):
			raise ValueError(f"invalid binding path: {source}")
		identity = BOOTSTRAP["binding_identity"](source.read_bytes(), source)
		if identity is None:
			# Every maintained source must declare its identity.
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
		# The maintained catalogue follows a stricter layout than external registrations.
		expected = source.relative_to(root).with_suffix(".h").as_posix()
		if key != expected:
			raise ValueError(f"{source}: declared <{key}>, expected <{expected}>")
	return dict(sorted(headers.items()))
