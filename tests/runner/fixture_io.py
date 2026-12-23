# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Resolve exact fixture bytes once and apply the same checks to each execution."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path, PureWindowsPath

from .process import Failure, difference


STREAMS = ("stdin", "stdout", "stderr")
FILE_FIELDS = {"initial": 2, "file": 2, "exists": 1, "absent": 1, "unchanged": 1}


def decode_bytes(text):
	"""Decode only JSON text and literal octets, including empty values."""
	value = json.loads(text)
	if isinstance(value, str):
		# Strict encoding also rejects lone JSON surrogate escapes.
		return value.encode("utf-8")
	if isinstance(value, list) and all(type(n) is int and 0 <= n <= 255 for n in value):
		# Booleans compare equal to integers but do not describe byte values.
		return bytes(value)
	raise ValueError("expected a JSON string or array of bytes")


def relative(text):
	"""Require a nonempty portable filename relative to the execution directory."""
	if ("\0" in text or "\\" in text or PureWindowsPath(text).drive
			or any(part in ("", ".", "..") for part in text.split("/"))):
		# Reject traversal and aliases before Path normalizes components.
		raise ValueError(f"unsafe fixture path {text!r}")
	return Path(text)


def _contained(root, path):
	"""Check for escaping links, even when the last component does not exist."""
	if not path.resolve().is_relative_to(root.resolve()):
		# Follow parents before consuming any bytes outside the selected tree.
		raise ValueError(f"unsafe fixture path {path}")
	return path


def read_file(folder, path):
	"""Never treat a dangling link, directory or special file as a byte sample."""
	if not _contained(folder, path).is_file():
		# Refuse to block on devices or pipes in place of byte fixtures.
		raise ValueError(f"expected regular fixture file {path}")
	return path.read_bytes()


def _stream(folder, name, key, props):
	"""Distinguish omitted expectations from explicitly empty byte strings."""
	path = folder / f"{name}.{key}"
	if path.exists() or path.is_symlink():
		# An external and inline value at case scope are mutually exclusive.
		if key in props:
			# Equal bytes are still two definitions.
			raise ValueError(f"duplicate {key} for {name}")
		return read_file(folder, path)
	if key in props:
		# Even an empty override replaces shared stdin.
		return decode_bytes(props[key][0])
	if key == "stdin":
		# Only input can be shared across the group.
		shared = folder / "stdin"
		return read_file(folder, shared) if shared.exists() or shared.is_symlink() else b""
	return None


@dataclass(frozen=True)
class CaseIO:
	"""Immutable initial contents and final assertions for one or both modes."""

	stdin: bytes
	stdout: bytes | None
	stderr: bytes | None
	initial: tuple
	final: tuple

	def prepare(self, cwd):
		"""Seed a fresh private cwd before this invocation only."""
		for path, data in self.initial:
			# Never silently reuse an earlier run's files.
			target = _contained(cwd, cwd / path)
			target.parent.mkdir(parents=True, exist_ok=True)
			with target.open("xb") as stream:
				stream.write(data)

	def verify(self, cwd, label):
		"""Check only named outputs, retaining the actual files on failure."""
		for path, kind, expected in self.final:
			# Recheck containment after the command may have changed parents.
			target = _contained(cwd, cwd / path)
			if kind == "absent":
				# A broken link is still a directory entry.
				if target.exists() or target.is_symlink():
					# Directories and non-regular files also violate absence.
					raise Failure(f"{label} expected absent {path}")
				continue
			if not target.is_file():
				# Existence and byte checks both require a regular output.
				raise Failure(f"{label} expected regular file {path}")
			if expected is not None:
				# Empty expectations must compare bytes too.
				actual = target.read_bytes()
				if actual != expected:
					# Use the same bounded first mismatch as process streams.
					raise Failure(f"{label} {difference(str(path), expected, actual)}")


def _tree(folder, name):
	"""Walk a case's expected files without silently skipping linked directories."""
	root = folder / f"{name}.files"
	if not root.exists() and not root.is_symlink():
		# Inline assertions do not require an external tree.
		return
	if root.is_symlink() or not root.is_dir():
		# A linked root would change the boundary of the expected tree.
		raise ValueError(f"invalid expected directory {root}")
	for path in sorted(root.rglob("*")):
		# Directory names are structural, only leaves carry expectations.
		if path.is_dir() and not path.is_symlink():
			continue
		yield relative(path.relative_to(root).as_posix()), read_file(root, path)


def _check_paths(entries, absent=()):
	"""A regular file cannot also contain another required file."""
	for path in entries:
		# An absent descendant does not require its parent to exist.
		if path not in absent and any(parent in entries for parent in path.parents):
			# An absent ancestor also rules out a required descendant.
			raise ValueError(f"conflicting fixture paths for {path}")


def resolve_io(folder, name, props, *, document=None):
	"""Resolve all inputs before matching unchanged rows, regardless of row order."""
	initial = {}
	for text, value in props.get("initial", ()):
		# Seeding a file is independent of its final state.
		path = relative(text)
		if path in initial:
			# A path may be initialized just once per run.
			raise ValueError(f"duplicate initial {path}")
		initial[path] = decode_bytes(value)
	_check_paths(initial)

	final = {}
	for path, data in _tree(folder, name):
		# An external file has exactly the same semantics as an inline file.
		final[path] = ("file", data)
	for kind in ("file", "exists", "absent", "unchanged"):
		# Repeated rows may name distinct paths.
		for text, *values in props.get(kind, ()):
			# External and inline rules share one namespace.
			path = relative(text)
			if path in final:
				# Duplicate definitions conflict even when their bytes agree.
				raise ValueError(f"duplicate or conflicting expectation for {path}")
			data = decode_bytes(values[0]) if values else None
			if kind == "unchanged":
				# Compare the original bytes even when execution replaced the file.
				if path not in initial:
					# There is no implicit initial content.
					raise ValueError(f"unchanged requires initial {path}")
				data = initial[path]
			final[path] = (kind, data)
	if document is not None:
		# A document is a required regular file, including for ancestor conflicts.
		kind, _ = final.setdefault(document, ("exists", None))
		if kind != "exists":
			# Only an explicit existence check can share the document path.
			raise ValueError(f"document conflicts with {kind} {document}")
	_check_paths(final, {path for path, (kind, _) in final.items() if kind == "absent"})
	streams = tuple(_stream(folder, name, key, props) for key in STREAMS)
	return CaseIO(*streams, tuple(initial.items()), tuple((path, *rule) for path, rule in final.items()))
