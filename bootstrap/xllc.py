#!/usr/bin/env python3
# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

import os
from pathlib import Path
import re
import subprocess
import sys


# LLVM uses hex escapes for quote bytes, so only a literal matching quote ends text.
_atom = re.compile(rb""";[^\n]*|\n|[@%]?"[^"]*"|'[^']*'|[@%&~]?[-\w.$]+|\S""")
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
		items.append(dict(kind=kind, name=source[first], full=full, header=header, body=body))
	return items


def pieces(source, start, end):
	"""Keep just the top-level parts of one type, parameter or header."""
	parts = []
	for a, b in units(source, start, end):
		# Newlines inside a managed list are trivia, even after a comment.
		if source[a:a + 1] != b"\n":
			# Retain a slice so nested groups stay in the shared buffer.
			parts.append(slice(a, b))
	return parts


def type_info(text, reference=False):
	"""Keep source spelling and immediate element text without resolving named types."""
	parts = pieces(text, 0, len(text))
	# Extra native attributes and variadic tails are outside the shorthand ABI.
	info = dict(source=text, llvm=text, element=None, simple=len(parts) == 1 and text != b"...")
	if text[parts[0]] == b"ptr" and len(parts) == 2 and text[parts[1]].startswith(b"("):
		# Retain nested annotations for later dereferences through the opaque pointer.
		group = parts[1]
		inner = pieces(text, group.start + 1, group.stop - 1)
		info.update(llvm=b"ptr", element=text[inner[0].start:inner[-1].stop], simple=True)
	elif text.startswith(b"[") and len(parts) == 1:
		# Only a count followed by x makes this an owned array.
		inner = pieces(text, 1, len(text) - 1)
		count = text[inner[0]]
		prefix = 0
		if re.fullmatch(rb"[0-9]+x", count):
			# LLVM accepts the count and separator as one scanner unit.
			prefix = 1
		elif count.isdigit() and len(inner) >= 3 and text[inner[1]] == b"x":
			# Whitespace or comments can separate the two units.
			prefix = 2
		if prefix:
			# Preserve count and spacing while erasing annotations inside the array.
			start, end = inner[prefix].start, inner[-1].stop
			element = text[start:end]
			info.update(element=element, llvm=text[:start] + type_info(element)["llvm"] + text[end:])
		elif reference:
			# An unbounded view has no whole-value LLVM type.
			info.update(element=text[inner[0].start:inner[-1].stop], llvm=None)
		else:
			# A view cannot supply an allocation size or a by-value ABI.
			raise ValueError(f"unbounded array requires &ref: {text!r}")
	return info


def collect_fields(source, item):
	"""Assign field ordinals in source order without chasing forward references."""
	body = item["body"]
	fields = {}
	types = []
	for span in spans(source, body.start + 1, body.stop - 1, b","):
		# The name and colon precede the entire balanced field type.
		parts = pieces(source, span.start, span.stop)
		name = source[parts[0]]
		info = type_info(source[parts[2].start:span.stop])
		fields[name] = dict(index=len(types), type=info, span=span)
		types.append(info["llvm"])
	item.update(fields=fields, lowered=item["name"] + b" = type { " + b", ".join(types) + b" }")


def parameter(source, span, ordinal):
	"""Separate the incoming ABI from the binding needed at function entry."""
	parts = pieces(source, span.start, span.stop)
	mode = b"ssa"
	if source[parts[0]] in (b"&ref", b"&unpack"):
		# Both directives affect entry bindings, but only references change the ABI.
		mode = source[parts.pop(0)]
	name = incoming = b""
	if len(parts) > 1 and source[parts[-1]].startswith((b"%", b"~")):
		# A lone named type in a declaration is an unnamed argument.
		name = incoming = source[parts.pop()]
		if name.startswith(b"~"):
			# Keep incoming names distinct from user SSA names with the same spelling.
			incoming = b"%xllc.arg." + str(ordinal).encode()
			if mode == b"ssa":
				# Mutable by-value arguments will need a local copy.
				mode = b"copy"
	info = type_info(source[parts[0].start:parts[-1].stop], mode == b"&ref")
	abi = info["llvm"]
	if mode == b"&ref":
		# The caller supplies the address even for scalar references.
		abi = b"ptr"
	return dict(mode=mode, name=name, incoming=incoming, type=info, abi=abi, span=span)


def collect_signature(source, item):
	"""Record a fixed direct interface and rewrite only managed header fragments."""
	header = item["header"]
	parts = pieces(source, header.start, header.stop)
	for i, part in enumerate(parts):
		# Return annotations may themselves contain parentheses before the name.
		if source[part].startswith(b"@"):
			# Only the group immediately after the global name holds parameters.
			break
	else:
		# An incomplete declaration cannot provide a call signature.
		raise ValueError(f"missing function name at byte {header.start}")
	if i < 2 or i + 1 == len(parts) or not source[parts[i + 1]].startswith(b"("):
		# Avoid interpreting unrelated groups as parameter lists.
		raise ValueError(f"incomplete signature at byte {header.start}")
	params = parts[i + 1]
	start = parts[i - 1].start
	if source[parts[i - 1]].startswith(b"(") and source[parts[i - 2]] == b"ptr":
		# Include the pointer keyword in the annotated result.
		start = parts[i - 2].start
	result = type_info(source[start:parts[i - 1].stop])
	# Preserve native conventions and attributes without guessing their call ABI.
	eligible = start == parts[1].start and i + 2 == len(parts)
	output = [source[header.start:start], result["llvm"]]
	cursor = parts[i - 1].stop
	args = []
	abi = []
	for span in spans(source, params.start + 1, params.stop - 1, b","):
		# The list splitter has already excluded any managed trailing comma.
		arg = parameter(source, span, len(args))
		args.append(arg)
		abi.append(arg["abi"])
		eligible = eligible and arg["type"]["simple"]
		if arg["mode"] != b"ssa" or arg["abi"] != arg["type"]["source"]:
			# Raw parameters keep their exact formatting and LLVM attributes.
			output.extend((source[cursor:span.start], arg["abi"]))
			if arg["incoming"]:
				# Unnamed declaration arguments must stay unnamed.
				output.append(b" " + arg["incoming"])
			cursor = span.stop
	if args:
		# Remove only the final separator, preserving surrounding comments.
		last = args[-1]["span"].stop
		tail = pieces(source, last, params.stop - 1)
		if tail:
			# A nonempty tail after the last argument can only be a comma.
			output.append(source[cursor:tail[0].start])
			cursor = tail[0].stop
	output.append(source[cursor:header.stop])
	item.update(name=source[parts[i]], result=result, args=args, abi=abi,
		eligible=eligible, lowered=b"".join(output))


def collect(source):
	"""Complete the module tables before any function can request a later interface."""
	items = index_module(source)
	fields, calls = {}, {}
	for item in items:
		# Globals stay raw until literal substitution is available.
		if item["kind"] == b"&type":
			# Keep field lookup independent of the order of named type definitions.
			collect_fields(source, item)
			fields[item["name"]] = item["fields"]
		elif item["kind"] in (b"declare", b"define"):
			# Definitions and external declarations share the same call lookup.
			collect_signature(source, item)
			calls[item["name"]] = item
	return items, fields, calls


def expand(source):
	"""Emit collected interfaces in source order, preserving gaps and function bodies."""
	output = []
	cursor = 0
	items, fields, calls = collect(source)
	for item in items:
		# Leave trivia and unrelated module text in the gap before each header.
		output.append(source[cursor:item["full"].start])
		if item["kind"] == b"global":
			# Global initializers still pass through unchanged.
			output.append(source[item["full"]])
		else:
			# Use the field layout or function header prepared in pass one.
			output.append(item["lowered"])
		if item["kind"] == b"define":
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
