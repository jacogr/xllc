#!/usr/bin/env python3
# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

import os
from pathlib import Path
import re
import subprocess
import sys


# LLVM uses hex escapes for quote bytes, so only a literal matching quote ends text.
_atom = re.compile(rb""";[^\n]*|\n|[@%]?"[^"]*"|'[^']*'|[@%&]?[-\w.$]+|\S""")
_pairs = {b"(": b")", b"[": b"]", b"<": b">", b"{": b"}"}


def units(source, start, end):
	"""Yield significant byte ranges at one depth, including physical newlines."""
	stack = []
	for match in _atom.finditer(source, start, end):
		# Only the outermost opener and matching closer belong to this depth.
		left, right = match.span()
		text = match[0]
		if text.startswith(b";"):
			# Leave the newline visible for logical statement boundaries.
			continue
		if text in (b'"', b"'"):
			# An unmatched quote must not expose its contents as syntax.
			raise ValueError(f"unfinished quote at byte {left}")
		if text in _pairs:
			# Retain each opener for matching and error locations.
			stack.append((text, left))
			continue
		if text in _pairs.values():
			# A closing delimiter belongs to the most recent opener only.
			if not stack or _pairs[stack[-1][0]] != text:
				# Stop before a mismatched closer can change the enclosing span.
				raise ValueError(f"unexpected delimiter at byte {left}")
			_, left = stack.pop()
		if not stack:
			# Collapse each balanced group into one opaque range.
			yield left, right
	if stack:
		# Never silently drop a partial group at the scan boundary.
		raise ValueError(f"unclosed delimiter at byte {stack[-1][1]}")


def boundaries(source, start, end, separator):
	"""Yield first and last units so the index can skip already balanced bodies."""
	first = None
	for left, right in units(source, start, end):
		# Inspect only the first byte so even a large body stays in the source.
		char = source[left:left + 1]
		if char == b"\n" and (separator != char or first is None or continued):
			# Lists span lines and unfinished statements survive blank/comment lines.
			continue
		if char == separator:
			# Only the final list comma can be followed by an empty element.
			if first is None:
				# A second separator would silently discard a missing operand.
				raise ValueError(f"empty element at byte {left}")
			yield first, last
			first = None
			continue
		if first is None:
			# Exclude leading trivia without changing offsets inside the item.
			first = slice(left, right)
		last = slice(left, right)
		continued = char in (b",", b"=")
	if first is not None:
		# EOF terminates the last statement even without a newline.
		yield first, last


def spans(source, start, end, separator=b"\n"):
	"""Trim outer trivia while retaining physical offsets within statements or lists."""
	for first, last in boundaries(source, start, end, separator):
		# Interior whitespace and comments still belong to this item.
		yield slice(first.start, last.stop)


def index_module(source):
	"""Keep ordered interfaces with brace-inclusive bodies and untouched raw gaps."""
	items = []
	for first, last in boundaries(source, 0, len(source), b"\n"):
		# The final balanced group is a body only after a managed header.
		kind = source[first]
		full = header = slice(first.start, last.stop)
		body = None
		if kind.startswith(b"@"):
			# Global initializers may need literal substitutions later.
			kind = b"global"
		elif kind.startswith(b"%") or kind == b"define":
			# Inspect only the prefix before the candidate body, never its contents.
			named = False
			for a, b in units(source, first.stop, last.start):
				# Aggregate return types are opaque until the function name and parameters.
				if kind.startswith(b"%") and source[a:b] == b"&type":
					# Managed fields start after the type keyword.
					kind = b"&type"
					break
				if kind == b"define" and source[a:a + 1] == b"@":
					# Ignore parentheses in the return type before this name.
					named = True
				elif named and source[a:a + 1] == b"(":
					# The entire parameter list precedes the structural brace.
					break
			else:
				# No managed keyword or function parameter list was found.
				if kind.startswith(b"%"):
					# Ordinary LLVM types require no field index.
					continue
				# An incomplete definition cannot be expanded safely.
				raise ValueError(f"missing parameters at byte {first.start}")
			if source[last.start:last.start + 1] != b"{":
				# A managed definition needs a complete brace group.
				raise ValueError(f"missing body at byte {first.start}")
			header = slice(first.start, last.start)
			body = last
		elif kind != b"declare":
			# Metadata, attributes and directives pass through verbatim.
			continue
		items.append(dict(kind=kind, full=full, header=header, body=body))
	return items


def expand(source):
	"""Copy each gap and indexed region once until lowering replaces individual spans."""
	output = []
	cursor = 0
	for item in index_module(source):
		# Leave trivia and unrelated module text in the gap before each header.
		output.append(source[cursor:item["full"].start])
		output.append(source[item["header"]])
		if item["body"] is not None:
			# Body braces belong to the body, never to the next gap.
			output.append(source[item["body"]])
		cursor = item["full"].stop
	output.append(source[cursor:])
	return b"".join(output)


def main(args):
	"""Assemble one in-memory module, leaving verification and diagnostics to LLVM."""
	if len(args) != 4 or args[0] != "build" or args[2] != "-o":
		# Reject other interfaces before opening either file.
		sys.exit("usage: xllc.py build input.xlls -o output.bc")

	assembler = Path(os.environ.get("LLVM_BIN", "")) / "llvm-as"
	try:
		# Preserve raw bytes throughout both passes and inherit assembler stderr.
		source = expand(Path(args[1]).read_bytes())
		return subprocess.run([assembler, "-o", args[3]], input=source).returncode
	except (OSError, ValueError) as error:
		# Report scanner offsets and I/O failures without a Python traceback.
		sys.exit(str(error))


if __name__ == "__main__":
	# Expose the assembler status to the calling build system.
	sys.exit(main(sys.argv[1:]))
