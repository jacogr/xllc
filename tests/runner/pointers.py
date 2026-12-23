# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Resolve JSON pointers while retaining optional source context."""

import re

from .process import Failure


MISSING = object()


def tokens(pointer):
	"""Split before unescaping so a quoted slash remains inside its key."""
	if pointer == "":
		# The empty pointer selects the root, including a null document.
		return ()
	if not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
		# URI fragments and partially escaped tokens are outside JSON Pointer.
		raise ValueError(f"invalid JSON pointer {pointer!r}")
	return tuple(part.replace("~1", "/").replace("~0", "~") for part in pointer[1:].split("/"))


def lookup(root, pointer, *, allow_missing=False, parents=None):
	"""Resolve each parent strictly, permitting only the last member to be absent."""
	value = root
	parts = tokens(pointer)
	for index, key in enumerate(parts):
		# Numeric object keys are ordinary strings. Only arrays require an index.
		if isinstance(value, dict):
			# A sentinel keeps explicit null distinct from a missing field.
			if parents is not None:
				# Range checks need enclosing records and the field used to reach a pair.
				parents.append((value, key))
			value = value.get(key, MISSING)
		elif isinstance(value, list):
			# Leading zeroes, signs and append syntax never identify array entries.
			if not re.fullmatch(r"0|[1-9][0-9]*", key):
				# A malformed token is never proof of absence.
				raise Failure(f"invalid array index {key!r} in {pointer!r}")
			# Bound conversion even for indices larger than Python's integer input limit.
			offset = int(key) if len(key) <= len(str(len(value))) else len(value)
			value = value[offset] if offset < len(value) else MISSING
		else:
			# A scalar cannot serve as the parent of an absent member.
			raise Failure(f"expected a container at token {index} of {pointer!r}")
		if value is MISSING and not (allow_missing and index == len(parts) - 1):
			# Negative existence requires every ancestor to exist.
			raise Failure(f"missing token {index} of {pointer!r}")
	return value
