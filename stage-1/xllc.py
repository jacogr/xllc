#!/usr/bin/env python3
# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from typing import NamedTuple, Optional


# LLVM uses hex escapes for quote bytes, so only a literal matching quote ends text.
_atom = re.compile(rb""";[^\n]*|\n|(?:[@%]|&[sz]?)?"[^"]*"|'[^']*'|~\w+|[./]\w+|&[A-Z][\w.]*::\w+|[@%&]?[-\w.$]+|\S""")
_pairs = {b"(": b")", b"[": b"]", b"<": b">", b"{": b"}"}
_references = (b"&ref", b"&const")


def units(source, start, end, *, structural=False):
	"""Yield significant byte ranges at one depth, including physical newlines."""
	stack = []
	for match in _atom.finditer(source, start, end):
		# Only the outermost opener and matching closer belong to this depth.
		left, right = match.span()
		text = match[0]
		if not structural and text == b"&elif":
			# Reject a retired arm before treating its block as an operand.
			raise ValueError("removed &elif directive: use &else &if for another condition")
		if not structural and text == b"&generic":
			# Retired directives cannot carry a scope into a later declaration.
			raise ValueError("removed &generic directive: attach <T> to the declaration keyword")
		if not structural and text == b"&own":
			# Whole scanner units exclude comments, strings and longer identifiers.
			raise ValueError(f"removed &own at byte {left}, use &owned")
		if not structural and text == b"&take":
			# Name the native replacement even though bootstrap rejects transfers.
			raise ValueError(f"removed &take at byte {left}, use &owned(success)")
		if not structural and text == b"&" and source[right:right + 1] in (b"~", b"%"):
			# Quoted text and comments are already complete scanner units.
			raise ValueError(f"removed address shorthand at byte {left}, use &addr(path)")
		if text.startswith(b";"):
			# Leave the newline visible for logical statement boundaries.
			continue
		if text in (b'"', b"'"):
			# An unmatched quote must not expose its contents as syntax.
			raise ValueError(f"unfinished quote at byte {left}")
		if text.startswith((b"'", b'&"', b'&s"', b'&z"')) and b"\n" in text:
			# Only ordinary LLVM quotes may span physical lines.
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


def boundaries(source, start, end, separator, *, structural=False):
	"""Yield first and last units so the index can skip already balanced bodies."""
	first = None
	for left, right in units(source, start, end, structural=structural):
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


def write_equal(text, parts, start):
	"""Look ahead through just one field-first path, stopping at its terminator."""
	if not re.fullmatch(rb"[A-Za-z_]\w*", text[parts[start]]):
		return None
	for i in range(start + 1, len(parts)):
		part = parts[i]
		if text[part] == b"=":
			return None if text[part.stop:part.stop + 1] == b"=" else i
		if text[part.start:part.start + 1] != b"[" and not re.fullmatch(rb"/[A-Za-z_]\w*", text[part]):
			return None
	return None


def relative_writes(text, parts):
	"""Split a trailing block without claiming a type or an aggregate initializer."""
	if (len(parts) < 4 or text[parts[1]] != b":" or text[parts[-1].start] != ord("{")
			or text[parts[-2]] in (b"=", b",") or text[parts[2]] == b"="):
		return []
	group = parts[-1]
	body = pieces(text, group.start + 1, group.stop - 1)
	equal = write_equal(text, body, 0) if body else None
	if equal is None:
		return []
	entries = []
	start = 0
	while start < len(body):
		# The operand may itself contain top-level instruction commas.
		end = equal + 1
		next_equal = None
		while end < len(body):
			token = text[body[end]]
			if token == b"=":
				raise ValueError("missing comma between field assignments")
			if token == b",":
				if end + 1 == len(body):
					break
				next_equal = write_equal(text, body, end + 1)
				if next_equal is not None:
					break
				if end == equal + 1 or text[body[end + 1]] == b",":
					raise ValueError("unexpected comma in field assignment")
			end += 1
		if end == equal + 1:
			raise ValueError("missing field assignment value")
		path = text[body[start].start:body[equal - 1].stop]
		rhs = text[body[equal + 1].start:body[end - 1].stop]
		entries.append((path, rhs))
		start, equal = end + 1, next_equal
	return entries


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
				# Diagnose the retired record header before it can pass through as LLVM.
				if kind.startswith(b"%") and source[a:b] == b"&type" and source[last.start:last.start + 1] == b"{":
					# Type substitutions inside an alias follow its own directive.
					raise ValueError("use &struct for managed record declarations")
				# Aggregate return types are opaque until the function name and parameters.
				if kind.startswith(b"%") and source[a:b] in (b"&struct", b"&alias", b"type"):
					# The directive distinguishes managed declarations from LLVM types.
					kind = source[a:b]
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
					# Leave unrecognized native statements in the raw gap.
					continue
				# An incomplete definition cannot be expanded safely.
				raise ValueError(f"missing parameters at byte {first.start}")
			if kind not in (b"&alias", b"type"):
				# Native layouts and alias targets stay whole even when they end in braces.
				if source[last.start:last.start + 1] != b"{":
					# A managed definition needs a complete brace group.
					raise ValueError(f"missing body at byte {first.start}")
				header = slice(first.start, last.start)
				body = last
		elif kind == b"&export":
			# Retired mappings must fail before raw LLVM emission.
			raise ValueError("removed &export directive: write @local = &alias @physical")
		elif kind == b"&hook":
			# Cleanup is always an explicit operation.
			raise ValueError("removed &hook directive")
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


class Type(NamedTuple):
	"""Immutable syntax and ABI spelling, independent of declaration bindings."""
	source: bytes
	llvm: Optional[bytes]
	kind: str = "native"
	children: tuple = ()
	count: Optional[int] = None
	simple: bool = True
	partial: bool = False
	owner: Optional[bytes] = None

	def variables(self, inline=False):
		"""Find variable leaves, optionally following only layout-dependent edges."""
		if inline and self.kind in ("pointer", "application"):
			# Neither representation embeds the argument's storage.
			return
		if re.fullmatch(rb"[A-Z]\w*", self.source):
			# Uppercase leaves are reserved for declaration-local variables.
			yield self.source
		for child in self.children:
			# Nested arrays and aggregates inherit the same traversal policy.
			yield from child.variables(inline)

	@property
	def field_owner(self):
		"""Labelled aggregates use the source alias, never their shared literal layout."""
		return self.owner if self.kind == "struct" else self.llvm

	def pending_member(self):
		"""Even a pointer annotation must have a valid aggregate at each nested application."""
		if self.kind in ("struct", "array", "vector"):
			# Check each inline edge once, including nested array strides.
			if any(re.fullmatch(rb"[A-Z]\w*", child.source) for child in self.children):
				return True
		return any(child.pending_member() for child in self.children)

	@property
	def element(self):
		"""Only managed containers expose a child for storage traversal."""
		if self.kind in ("pointer", "array") and self.children:
			# One storage step consumes exactly one child.
			return self.children[0]
		# Native wrappers and opaque pointers cannot supply an index type.
		return None


class Types:
	"""Share parsed type spellings for one compilation, with a fixed set of named constructors."""

	def __init__(self):
		"""Keep the cache local to the module that owns these annotations."""
		self.cache = {}
		self.constructors = {}
		self.aliases = {}
		self.preparing = False

	def template(self, name):
		"""Resolve each alias definition once, stopping at named struct identity."""
		item = self.aliases[name]
		if "template" not in item:
			# Mark only the definition path, never a caller's nested argument list.
			item["template"] = None
			outer = self.preparing
			self.preparing = bool(item["layouts"])
			text = item["target"]
			if (text.startswith(b"{") and len(pieces(text, 0, len(text))) == 1
					and any(text[part] == b":" for part in pieces(text, 1, len(text) - 1))):
				# The alias owns only the labels. Its ABI is the literal field list.
				fields = collect_fields(text, slice(0, len(text)), item["layouts"], self)
				item["fields"] = fields
				children = tuple(field["type"] for field in fields.values())
				target = Type(name, literal_layout(children), "struct", children, owner=name)
			else:
				target = self.get(text)
			if set(target.variables()).difference(item["layouts"]):
				# A template cannot capture undeclared variables from its caller.
				raise ValueError(f"undeclared alias variable in {name!r}")
			self.preparing = outer
			item["template"] = target
		if item["template"] is None:
			# A repeated definition remains a cycle even through pointers.
			raise ValueError(f"alias cycle at {name!r}")
		return item["template"]

	def get(self, text):
		"""Cache resolved types independently of their passing mode."""
		if text not in self.cache:
			# Only syntax depends on the spelling, never the parameter mode.
			self.cache[text] = self.parse(text)
		info = self.cache[text]
		# A spelling cached inside a template can recur in an erased signature.
		if not self.preparing and info.children and info.pending_member():
			raise ValueError(f"member requires a fixed layout in {text!r}")
		return info

	def type_argument(self, text):
		"""Keep the element layout while native checking enforces its access."""
		if not text.startswith(b"&const"):
			# Ordinary arguments retain their cached spelling.
			return self.get(text)
		parts = pieces(text, 0, len(text))
		if text[parts[0]] != b"&const" or len(parts) == 1 or text[parts[1]] == b"&const":
			# Unlike ptr(&const), a qualified argument requires one element type.
			raise ValueError("expected type after &const")
		return self.get(text[parts[1].start:])

	def pointer(self, child):
		"""Create an address annotation directly from the selected storage type."""
		text = b"ptr(" + child.source + b")"
		# Substituted children carry their own field views, independent of spelling.
		return Type(text, b"ptr", "pointer", (child,))

	def field_type(self, receiver, field):
		"""Instantiate a field without changing the shared declaration or caller."""
		if receiver.kind == "struct":
			return receiver.children[field["index"]]
		names = self.constructors.get(receiver.llvm)
		if not names:
			# Ordinary records have no variable positions to resolve.
			return field["type"]
		bindings = dict.fromkeys(names)
		bindings.update(zip(names, receiver.children))
		return self.substitute(field["type"], bindings)

	def substitute(self, info, bindings, discover=False):
		"""Apply one simultaneous substitution to the managed field or result."""
		if info.source in bindings:
			# Captured subtrees belong to the caller, even when variable names overlap.
			return bindings[info.source]
		if not bindings or not info.children:
			# Native leaves and opaque pointers keep their spelling.
			return info
		if not discover and info.kind == "application" and any(bindings.get(v, True) is None for v in info.variables()):
			# A partially known application loses all arguments at an erased base.
			return self.get(info.llvm)
		children = []
		for child in info.children:
			# Visit every position that contributed evidence, including native wrappers.
			children.append(self.substitute(child, bindings, discover))
		if discover and any(child is None or child.partial for child in children):
			# Retain known siblings for matching only. Never cache or emit a partial type.
			return info._replace(children=tuple(children), partial=True)
		if tuple(children) == info.children:
			# Reuse unchanged syntax and its original formatting.
			return info
		if info.kind == "pointer":
			# Preserve each surrounding pointer layer for subsequent storage access.
			if children[0] is None:
				# The erased receiver cannot supply its field's pointee.
				return self.get(b"ptr")
			return self.pointer(children[0])
		if None in children:
			# An unknown inline layout under a pointer erases the pointee as a whole.
			return None
		# Build the physical layout bottom-up. Re-parsing source would lose
		# the field owner of a nested alias or treat fields as binder arguments.
		children = tuple(children)
		if info.kind == "application":
			source = info.llvm + b"(" + b", ".join(child.source for child in children) + b")"
			return info._replace(source=source, children=children)
		if info.kind == "struct":
			return info._replace(llvm=literal_layout(children), children=children)
		prefix = info.source[:1]
		if info.count is not None:
			prefix += str(info.count).encode() + b" x "
		return info._replace(llvm=prefix + children[0].llvm + info.source[-1:], children=children)

	def parse(self, text):
		"""Lower balanced wrappers once while retaining ordered source children."""
		parts = pieces(text, 0, len(text))
		if text == b"ptr":
			# Opaque pointers have no known pointee.
			return Type(text, text, "pointer")
		if text[parts[0]] == b"ptr" and len(parts) == 2 and text[parts[1]].startswith(b"("):
			# One dereference consumes exactly one annotation layer.
			group = parts[1]
			inner = pieces(text, group.start + 1, group.stop - 1)
			if inner and text[inner[0]] == b"&const":
				# Erase only the permission on this layer, keeping any nested pointer.
				inner.pop(0)
				if not inner:
					# An opaque protected address supplies no element evidence.
					return self.get(b"ptr")
			child = self.get(text[inner[0].start:inner[-1].stop])
			return self.pointer(child)
		base = text[parts[0]]
		applied = len(parts) == 2 and text[parts[1]].startswith(b"(")
		if base in self.aliases and len(parts) == 1:
			# Only ordinary aliases may omit the argument list.
			if self.constructors[base]:
				# Unlike a named header, a template has no erased base.
				raise ValueError(f"missing type arguments for {base!r}")
			return self.template(base)
		if base in self.constructors and applied:
			# Only registered managed constructors consume an argument group.
			group = parts[1]
			args = tuple(self.type_argument(text[a]) for a in spans(text, group.start + 1, group.stop - 1, b","))
			if not args or len(args) != len(self.constructors[base]):
				# A bare base omits the entire group, never individual arguments.
				raise ValueError(f"wrong type argument count for {base!r}")
			if base in self.aliases:
				# Resolve caller arguments before entering the definition.
				target = self.substitute(self.template(base), dict(zip(self.constructors[base], args)))
				# Keep the applied spelling separate from the shared field table.
				return target._replace(source=text) if target.owner == base else target
			return Type(text, base, "application", args)
		if len(parts) != 1 or text == b"...":
			# Native attributes and variadic tails remain unavailable for shorthand.
			return Type(text, text, simple=False)
		if text.startswith(b"{"):
			# Keep native field order, separators and trivia around lowered types.
			children = []
			output = []
			cursor = 0
			for field in spans(text, 1, len(text) - 1, b","):
				# Nested fields use the same syntax cache as top-level annotations.
				child = self.get(text[field])
				children.append(child)
				output.extend((text[cursor:field.start], child.llvm))
				cursor = field.stop
			return Type(text, b"".join(output) + text[cursor:], "struct", tuple(children))
		if not text.startswith((b"[", b"<")):
			# Named types and ordinary LLVM leaves stay symbolic.
			return Type(text, text)

		inner = pieces(text, 1, len(text) - 1)
		first = text[inner[0]]
		count = None
		prefix = 0
		if re.fullmatch(rb"[0-9]+x", first):
			# LLVM accepts the count and separator as one scanner unit.
			count, prefix = int(first[:-1]), 1
		elif first.isdigit() and len(inner) >= 3 and text[inner[1]] == b"x":
			# Whitespace or comments can separate the two units.
			count, prefix = int(first), 2
		start, end = inner[prefix].start, inner[-1].stop
		child = self.get(text[start:end])
		llvm = text[:start] + child.llvm + text[end:]
		if text.startswith(b"<"):
			# Preserve native vector and packed struct wrappers without array indexing.
			if count is not None:
				# Fixed vectors retain a lane count without array semantics.
				return Type(text, llvm, "vector", (child,), count)
			return Type(text, llvm, "wrapper", (child,))
		if count is None:
			# Every bracketed array requires an explicit element count.
			raise ValueError(f"array requires a count, use [N x T] or ptr(T): {text!r}")
		return Type(text, llvm, "array", (child,), count)


def collect_fields(source, body, layouts, types):
	"""Assign field ordinals in source order without chasing forward references."""
	fields = {}
	for span in spans(source, body.start + 1, body.stop - 1, b","):
		# The name and colon precede the entire balanced field type.
		parts = pieces(source, span.start, span.stop)
		name = source[parts[0]]
		if len(parts) < 3 or source[parts[1]] != b":" or any(source[p] == b":" for p in parts[2:]):
			raise ValueError("expected name: type for each field")
		if not re.fullmatch(rb"[A-Za-z_]\w*", name):
			raise ValueError(f"invalid field name {name!r}")
		if name in fields:
			raise ValueError(f"duplicate field name {name!r}")
		info = types.get(source[parts[2].start:span.stop])
		if set(info.variables()).difference(layouts):
			# An unknown variable is never an erased binding.
			raise ValueError(f"undeclared field variable in {info.source!r}")
		if not types.preparing and any(info.variables(inline=True)):
			# The header must have one LLVM layout for every application.
			raise ValueError(f"variable-size inline field {name!r}")
		fields[name] = dict(index=len(fields), type=info, span=span)
	return fields


def literal_layout(children):
	"""Use the declared ordinal order for both identified and literal layouts."""
	return b"{ " + b", ".join(child.llvm for child in children) + b" }"


def integer_extension(typ, attribute):
	"""Recognize only explicit extension contracts on narrow integer slots."""
	return typ in (b"i1", b"i8", b"i16") and attribute in (b"zeroext", b"signext")


def parameter(source, span, ordinal, types, status):
	"""Separate the incoming ABI from the binding needed at function entry."""
	parts = pieces(source, span.start, span.stop)
	mode = b"ssa"
	owned = source[parts[0]] == b"&owned"
	provisional = False
	if owned:
		# A provisional external argument keeps its ordinary value ABI.
		parts.pop(0)
		if parts and source[parts[0]].startswith(b"("):
			group = parts[0]
			if [source[p] for p in pieces(source, group.start + 1, group.stop - 1)] == [b"success"]:
				parts.pop(0)
				provisional = True
		if not parts or source[parts[0]].startswith((b"(", b"&const", b"&init")):
			raise ValueError("unsupported owning parameter")
	if source[parts[0]] == b"&init":
		# The output contract now belongs to the writable reference.
		raise ValueError("removed &init parameter: use &ref(out) T ~dest")
	if source[parts[0]] == b"&unpack":
		# Keep the ordinary by-value aggregate and select fields at each use.
		raise ValueError("removed &unpack parameter: use %Type %name and %name/field")
	if source[parts[0]] in _references:
		# References alone change the incoming pointer ABI.
		mode = source[parts.pop(0)]
		if parts and source[parts[0]].startswith(b"("):
			# Erase backing effects without changing the writable reference ABI.
			group = parts.pop(0)
			effect = [source[p] for p in pieces(source, group.start + 1, group.stop - 1)]
			if owned or mode != b"&ref" or effect not in ([b"out"], [b"invalidate"], [b"invalidate", b"=", b"success"]):
				# Read-only and consuming parameters have separate contracts.
				raise ValueError("invalid reference effect")
			if parts and source[parts[0]].startswith(b"("):
				# A second selector must not reach LLVM as the object type.
				raise ValueError("multiple reference effects")
			if len(effect) == 3 and not status:
				# Require a success edge even though no runtime work is emitted.
				raise ValueError("reference effect requires a success result")
		if not parts:
			# A reference must identify its storage type.
			raise ValueError(f"missing {mode.decode()} type")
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
	extension = b""
	if mode == b"ssa" and len(parts) == 2 and integer_extension(source[parts[0]], source[parts[1]]):
		# Keep the attribute in the header, separate from the value type.
		extension = source[parts.pop()]
	spelling = source[parts[0].start:parts[-1].stop]
	info = types.get(spelling)
	abi = info.llvm
	if mode in _references:
		# The caller supplies the address even for scalar references.
		abi = b"ptr"
	return dict(owned=owned, provisional=provisional, mode=mode, name=name, incoming=incoming, type=info, abi=abi, extension=extension,
		spelling=spelling, span=span)


def failure_sentinel(parts, llvm):
	"""Check one literal against the physical result before emitting a comparison."""
	if len(parts) != 3 or parts[:2] != [b"failure", b"="]:
		raise ValueError("expected one failure sentinel")
	word = parts[2]
	if llvm == b"ptr" and word == b"null":
		return word
	if re.fullmatch(rb"i[0-9]+", llvm or b"") and re.fullmatch(rb"-?[0-9]+", word):
		# Match the native signed negative range and unsigned positive range.
		width = int(llvm[1:])
		value = int(word)
		required = value.bit_length() if value >= 0 else (~value).bit_length() + 1
		if 0 < width <= 8388608 and required <= width:
			return word
	raise ValueError("failure sentinel does not match the result")


def collect_signature(source, item, types, fields):
	"""Record a fixed direct interface and rewrite only managed header fragments."""
	header = item["header"]
	parts = item["parts"]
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
	first = i - 1
	if source[parts[i - 1]].startswith(b"(") and (
		source[parts[i - 2]] == b"ptr" or source[parts[i - 2]] in types.constructors
	):
		# Include the constructor name in the annotated result.
		first -= 1
	# Only literal integer spellings may carry an extension, even through aliases.
	spelling = source[parts[first].start:parts[i - 1].stop]
	result = types.get(spelling)
	marker = source[parts[first - 1]]
	outcome = marker if marker in (b"!", b"?") else None
	if outcome == b"?" and result.llvm == b"void":
		# Presence always carries a storable payload.
		raise ValueError("optional result requires a payload")
	if outcome:
		# Consume the marker with the result, keeping the payload type for callers.
		first -= 1
	sentinel = selectors = None
	if first >= 3 and source[parts[first - 1]].startswith(b"(") and source[parts[first - 2]] in (b"&owned", b"&borrowed"):
		# Borrow sources share the group with an optional final failure selector.
		group = parts[first - 1]
		selectors = []
		for span in spans(source, group.start + 1, group.stop - 1, b","):
			tokens = pieces(source, span.start, span.stop)
			# A path is contiguous. Only the failure selector has separate words.
			if tokens and source[tokens[0]] != b"failure" and any(
					left.stop != right.start for left, right in zip(tokens, tokens[1:])):
				raise ValueError("invalid borrowed source")
			selectors.append([source[p] for p in tokens])
		first -= 1
	owned = source[parts[first - 1]] == b"&owned"
	borrowed = source[parts[first - 1]] == b"&borrowed"
	if selectors is not None:
		# A sentinel keeps its native result and comparison after qualifier erasure.
		if selectors and selectors[-1][0] == b"failure":
			# A second status convention would require a different ABI.
			if item["kind"] != b"declare" or outcome or item["layouts"]:
				raise ValueError("failure sentinel requires a fixed external declaration")
			sentinel = failure_sentinel(selectors.pop(), result.llvm)
		if owned and (selectors or not sentinel):
			# Ownership permits no source list.
			raise ValueError("expected one failure sentinel")
	if owned or borrowed:
		# Neither qualifier adds a physical argument.
		first -= 1
	if borrowed and (result.llvm == b"void" or any(source[p] in (b"&owned", b"&borrowed") for p in parts[:first])):
		# A borrow qualifies exactly one value-producing result.
		raise ValueError("invalid borrowed result")
	if owned and outcome == b"?":
		# Optional acquisition would require conditional owner registration.
		raise ValueError("owning optional results are unsupported")
	if (item["layouts"] and owned) or any(source[part] == b"&owned" for part in parts[:first]):
		# A qualifier, repeated marker or generic producer is outside the subset.
		raise ValueError("unsupported owning result")
	start = parts[first].start
	if result.source in item["layouts"]:
		# An erased result needs an indirect ABI outside this storage subset.
		raise ValueError("cannot return an erased value")
	# Preserve native conventions and attributes without guessing their call ABI.
	first_type = 1
	if source[parts[1]] in (b"internal", b"private"):
		# Local linkage affects visibility without changing the calling convention.
		first_type += 1
	extension = b""
	if not outcome and first == first_type + 1 and integer_extension(spelling, marker):
		# The original prefix already emits this attribute at the declaration.
		extension = marker
		first_type += 1
	eligible = start == parts[first_type].start and i + 2 == len(parts)
	if outcome and (not eligible or result.llvm is None or any(result.variables(inline=True))):
		# Only concrete payload storage and plain managed signatures are supported.
		raise ValueError("unsupported result signature")
	prefix = source[header.start:start]
	if binder := item["binder"]:
		# A result starting with punctuation may lower to a bare LLVM word.
		gap = b" " if parts[1].start == binder.stop else b""
		prefix = source[header.start:binder.start] + gap + source[binder.stop:start]
	output = [prefix, b"i1" if outcome else result.llvm]
	cursor = parts[i - 1].stop
	payload = outcome and result.llvm != b"void"
	if payload:
		# A named output keeps source argument ordinals and numeric SSA slots intact.
		output.extend((source[cursor:params.start + 1], b"ptr %xllc.out.0"))
		cursor = params.start + 1
	args = []
	abi = []
	for span in spans(source, params.start + 1, params.stop - 1, b","):
		# The list splitter has already excluded any managed trailing comma.
		if payload and not args:
			# Only the first authored argument needs an inserted separator.
			output.append(b", ")
		# Only a status convention or ordinary predicate supplies a success edge.
		status = outcome or sentinel or (not owned and result.llvm == b"i1")
		arg = parameter(source, span, len(args), types, status)
		if arg["provisional"] and (not sentinel or arg["mode"] in _references):
			# Bootstrap only translates provisional values on sentinel declarations.
			raise ValueError("unsupported owning parameter")
		if arg["owned"]:
			# Definitions need a mutable name. Foreign declarations may omit it.
			if item["layouts"] or ((arg["name"] or item["kind"] == b"define") and
					not arg["name"].startswith(b"~")):
				raise ValueError("unsupported owning parameter")
		if arg["type"].source in item["layouts"] and arg["mode"] not in _references:
			# Only references can carry a bare variable across this ABI.
			raise ValueError("erased parameter requires &ref or &const")
		args.append(arg)
		abi.append(arg["abi"])
		eligible = eligible and arg["type"].simple
		if arg["owned"] or arg["mode"] != b"ssa" or arg["abi"] != arg["spelling"]:
			# Raw parameters keep their exact formatting and LLVM attributes.
			output.extend((source[cursor:span.start], arg["abi"]))
			if arg["incoming"]:
				# Unnamed declaration arguments must stay unnamed.
				output.append(b" " + arg["incoming"])
			cursor = span.stop
	if sentinel and args and args[-1]["spelling"] == b"...":
		# A variadic boundary cannot carry a checked external result.
		raise ValueError("failure sentinel requires a fixed external declaration")
	if borrowed:
		# Validate against fixed source names before erasing the borrow metadata.
		names = [arg["name"] for arg in args if arg["spelling"] != b"..."]
		if not names or selectors == []:
			# Only a bare qualifier defaults to the first fixed parameter.
			raise ValueError("missing borrowed source")
		paths = []
		for entry in selectors or ():
			# Select the declared object, before reference ABI lowering.
			if not entry or names.count(entry[0]) != 1:
				raise ValueError("invalid borrowed source")
			index = names.index(entry[0])
			info = args[index]["type"]
			path = (index, *entry[1:])
			if path in paths:
				# Distinct fields of one parameter are separate sources.
				raise ValueError("invalid borrowed source")
			paths.append(path)
			for depth, step in enumerate(entry[1:], 1):
				# A final projection contributes no runtime load or index.
				if step == b"[]" and depth == len(entry) - 1 and info.llvm == b"ptr":
					break
				field = fields.get(info.field_owner, {}).get(step[1:])
				if not step.startswith(b"/") or not field:
					raise ValueError("invalid borrowed source")
				info = types.field_type(info, field)
		item["borrowed"] = tuple(paths or [(0,)])
	if args:
		# Remove only the final separator, preserving surrounding comments.
		last = args[-1]["span"].stop
		tail = pieces(source, last, params.stop - 1)
		if tail:
			# A nonempty tail after the last argument can only be a comma.
			output.append(source[cursor:tail[0].start])
			cursor = tail[0].stop
	if item["layouts"]:
		# Hidden parameters follow every ordinary argument, even when unused.
		output.append(source[cursor:params.stop - 1])
		cursor = params.stop - 1
		separator = b""
		if args or payload:
			# A hidden result also precedes the first layout pair.
			separator = b", "
		for size, align in item["layouts"].values():
			# Keep declaration order and always emit both halves of each pair.
			output.append(separator + b"i64 " + size + b", i64 " + align)
			separator = b", "
	output.append(source[cursor:header.stop])
	extensions = (extension, *(arg["extension"] for arg in args))
	if any(extensions):
		# Hidden status and layout arguments require a different convention.
		eligible = eligible and not outcome and not item["layouts"]
	item.update(name=source[parts[i]], result=result, args=args, abi=abi, extensions=extensions,
		eligible=eligible, outcome=outcome, sentinel=sentinel, owned=owned, lowered=b"".join(output))


def generic_layouts(source, start, end):
	"""Give each binder an ordered size and alignment pair."""
	layouts = {}
	for span in spans(source, start, end, b","):
		# Bootstrap supports access preservation but does not build trait tables.
		name = source[span]
		parts = pieces(name, 0, len(name))
		if [name[p] for p in parts[1:]] == [b":", b"&const"]:
			# The access marker leaves the hidden ABI unchanged.
			name = name[parts[0]]
		if not re.fullmatch(rb"[A-Z]", name) or name in layouts:
			# Keep variable spelling separate from ordinary LLVM names.
			raise ValueError(f"invalid or duplicate generic variable {name!r}: use one ASCII capital letter A-Z")
		layouts[name] = (b"%xllc.size." + name, b"%xllc.align." + name)
	if not layouts:
		# A missing binder cannot silently turn a template into a plain declaration.
		raise ValueError("missing generic parameter")
	return layouts


def binder_group(source, group):
	"""Exclude native vectors and packed types even when tight against a keyword."""
	if source[group.start:group.start + 1] != b"<":
		# Only angle groups can bind variables.
		return False
	words = pieces(source, group.start + 1, group.stop - 1)
	return not words or not re.match(rb"(?:[0-9{]|vscale$)", source[words[0]])


def attached_binder(source, item, parts):
	"""Remove the single binder from the header units used for type lookup."""
	slot = 1 if item["kind"] in (b"declare", b"define") else 3
	if len(parts) <= slot or parts[slot - 1].stop != parts[slot].start or not binder_group(source, parts[slot]):
		# Ordinary declarations have no attached angle group.
		return None
	group = parts.pop(slot)
	if len(parts) > slot and binder_group(source, parts[slot]):
		# The result can be another angle group only when it is a native type.
		raise ValueError("duplicate generic binder")
	return group


def collect(source, types):
	"""Complete the module tables before any function can request a later interface."""
	items = index_module(source)
	fields, calls = {}, {}
	for item in items:
		# Globals stay raw until literal substitution is available.
		if item["kind"] in (b"&struct", b"&alias", b"declare", b"define"):
			# Register all constructors before parsing any forward applications.
			header = item["header"]
			parts = pieces(source, header.start, header.stop)
			binder = attached_binder(source, item, parts)
			# Parameter scope belongs to this declaration alone.
			layouts = generic_layouts(source, binder.start + 1, binder.stop - 1) if binder else {}
			item.update(layouts=layouts, parts=parts, binder=binder)
			if item["kind"] == b"&alias":
				# Controlled bootstrap inputs need only the integer representation.
				start = 4 if len(parts) > 3 and source[parts[3]] == b"(distinct)" else 3
				if len(parts) <= start:
					# A binder alone cannot supply the target of an alias.
					raise ValueError("missing alias target")
				# Keep the original target bytes until every constructor is visible.
				item.update(target=source[parts[start].start:header.stop], lowered=b"")
				types.aliases[item["name"]] = item
			if item["kind"] == b"&alias" or (item["kind"] == b"&struct" and layouts):
				# Only named headers support an erased application.
				types.constructors[item["name"]] = tuple(layouts)
	for item in items:
		# Resolve interfaces against the complete constructor table.
		if item["kind"] == b"&alias":
			# Reject cycles even in declarations that no function uses.
			types.template(item["name"])
		elif item["kind"] == b"&struct":
			# Keep field lookup independent of the order of named type definitions.
			item["fields"] = collect_fields(source, item["body"], item["layouts"], types)
			item["lowered"] = item["name"] + b" = type " + literal_layout(field["type"] for field in item["fields"].values())
		if "fields" in item:
			fields[item["name"]] = item["fields"]
	for item in items:
		# Field tables must include records declared after the selector.
		if item["kind"] in (b"declare", b"define"):
			collect_signature(source, item, types, fields)
			prior = calls.get(item["name"])
			# Parameter spelling is local but projection identity is shared.
			if prior and prior.get("borrowed") != item.get("borrowed"):
				raise ValueError("conflicting borrowed sources")
			# Ownership is part of the declaration even when the LLVM types agree.
			item["transfers"] = [(a["mode"] == b"&ref", a["provisional"], a["type"].source) if a["owned"] else None
				for a in item["args"]]
			if prior and (any(prior["transfers"]) or any(item["transfers"])) and (
					prior["transfers"] != item["transfers"]):
				raise ValueError(f"conflicting parameter ownership for {item['name']!r}")
			if prior and (prior["owned"] or item["owned"] or prior["sentinel"] or item["sentinel"]) and (
					prior["owned"] != item["owned"] or prior["outcome"] != item["outcome"] or
					prior["sentinel"] != item["sentinel"] or prior["result"].source != item["result"].source):
				# Declaration order must never determine whether a caller adopts.
				raise ValueError(f"conflicting result ownership for {item['name']!r}")
			if prior and (any(prior["extensions"]) or any(item["extensions"])) and (
					prior["extensions"] != item["extensions"] or prior["eligible"] != item["eligible"]):
				# A later declaration cannot silently change the ABI of an earlier one.
				raise ValueError(f"conflicting extension attributes for {item['name']!r}")
			calls[item["name"]] = item
	for item in items:
		# Ownership changes the source contract only, never the physical ABI.
		if item.get("owned") and not item["eligible"]:
			raise ValueError("owning result requires a supported concrete signature")
	return items, fields, calls


def layout_type(group, types):
	"""Read a balanced type operand before layout or explicit ABI substitution."""
	parts = pieces(group, 1, len(group) - 1)
	if not group.startswith(b"(") or not parts:
		# A marker requires a nonempty parenthesized type.
		raise ValueError("expected parenthesized type")
	return types.get(group[parts[0].start:parts[-1].stop])


def layout_gep(info, query):
	"""Let LLVM compute allocation stride or the ABI offset after a single byte."""
	if query == b"&alignof":
		# The second field starts at the first offset satisfying its alignment.
		return b"{ i8, " + info.llvm + b" }, ptr null, i32 0, i32 1"
	# One element past null includes any trailing padding.
	return info.llvm + b", ptr null, i32 1"


def layout_value(info, query, layouts=None):
	"""Only a bare declared variable uses incoming layout operands."""
	if layouts and info.source in layouts:
		# The ABI places allocation size first and alignment second.
		size, alignment = layouts[info.source]
		if query == b"&alignof":
			# Select the second scalar without inspecting the erased pointee.
			return alignment
		return size
	if re.fullmatch(rb"[A-Z]\w*", info.source):
		# A missing binding cannot be passed to LLVM as a concrete type.
		raise ValueError(f"missing layout for {info.source!r}")
	return b"ptrtoint (ptr getelementptr (" + layout_gep(info, query) + b") to i64)"


def decode_escape(match):
	"""Decode a doubled backslash or two hexadecimal digits into a single byte."""
	if match[1] == b"\\":
		# A literal backslash consumes both bytes of the escape.
		return b"\\"
	return bytes([int(match[1], 16)])


def decode_bytes(raw):
	"""Decode LLVM byte escapes without interpreting the result as Unicode."""
	return re.sub(rb"\\(\\|[0-9a-fA-F]{2})", decode_escape, raw)


def byte_value(token):
	"""Decode a character to the same decimal operand in directives and instructions."""
	data = decode_bytes(token[1:-1])
	if len(data) != 1:
		# A multi-byte character cannot be represented by one byte constant.
		raise ValueError(f"expected a single byte: {token!r}")
	return str(data[0]).encode()


def substitute_symbols(source):
	"""Consume managed visibility and collect module symbols before replacing uses."""
	if not re.search(rb"&(?:const|enum|[A-Z])|(?:private|internal)\s+%", source):
		# Most modules need no extra scan for declarations or symbolic uses.
		return source
	symbols = {}
	enum_keys = set()
	output = []
	cursor = 0

	def register(name, value, member=False):
		"""Reserve declaration keys together and expose only the source spelling."""
		if not re.fullmatch(rb"[A-Z]\w*(?:\.[A-Z]\w*)*", name):
			# Lowercase spellings belong to language directives.
			raise ValueError(f"invalid constant name {name!r}")
		if name in symbols or name in enum_keys:
			# Equal values are legal only under distinct keys.
			raise ValueError(f"duplicate constant {name.decode()}")
		if member:
			# Keep the dotted key for collisions and targeted migration diagnostics.
			enum_keys.add(name)
			name = name.replace(b".", b"::")
		symbols[name] = value

	def erase(match):
		"""Remove definition tokens while preserving comments and physical lines."""
		if match[0].startswith((b";", b"\n")):
			# A quoted semicolon is a character token and cannot start a comment.
			return match[0]
		# Directive syntax has no runtime representation.
		return b""

	def replace(match):
		"""Substitute whole symbolic atoms once, leaving quotes and comments opaque."""
		token = match[0]
		if token.startswith(b"&") and token[1:2].isupper():
			# No prefix fallback is allowed for a longer dotted key.
			name = token[1:]
			if name in enum_keys:
				# Dotted declaration keys remain reserved for duplicate detection.
				raise ValueError(f"enum member requires &{name.decode().replace('.', '::')}")
			if name not in symbols:
				# Report the original spelling before LLVM sees an unknown directive.
				raise ValueError(f"unknown constant {name.decode()}")
			return symbols[name]
		# All other atoms, including address operators, retain their original bytes.
		return token

	for first, last in boundaries(source, 0, len(source), b"\n"):
		# Only complete module-level statements can define symbols.
		op = source[first]
		if op in (b"private", b"internal"):
			# Consume one leading modifier only on declarations this translator lowers.
			parts = pieces(source, first.stop, last.stop)
			if not parts:
				# Leave unrecognized raw text for the assembler.
				continue
			op = source[parts[0]]
			managed_type = (op.startswith(b"%") and len(parts) >= 3 and source[parts[1]] == b"="
				and source[parts[2]] in (b"&struct", b"&alias", b"&type"))
			if not managed_type and op not in (b"&const", b"&enum"):
				# Native types and unsupported declarations keep their original bytes.
				continue
			output.append(source[cursor:first.start])
			first = parts[0]
			cursor = first.start
		if op not in (b"&const", b"&enum"):
			# Keep raw gaps for the substitution pass.
			continue
		parts = pieces(source, first.stop, last.stop)
		name = source[parts[0]]
		if op == b"&const":
			# One literal is the complete value. Never expand aliases or expressions.
			if len(parts) != 3 or source[parts[1]] != b"=":
				# Reject extra operands before removing the definition.
				raise ValueError(f"expected a literal for {name!r}")
			value = source[last]
			if value.startswith(b"'"):
				# Character literals share the ordinary byte decoder.
				value = byte_value(value)
			elif not re.fullmatch(rb"-?[0-9]+|true|false", value):
				# Only untyped decimal and boolean literals remain.
				raise ValueError(f"invalid constant value {value!r}")
			register(name, value)
		else:
			# Each enum starts at zero and explicit values reset the sequence.
			number = 0
			for member in spans(source, last.start + 1, last.stop - 1, b","):
				# A member's integer can repeat an earlier value under a different key.
				entry = pieces(source, member.start, member.stop)
				if len(entry) > 1:
					# Resume implicit numbering from the explicit integer.
					if len(entry) != 3 or source[entry[1]] != b"=" or not re.fullmatch(rb"-?[0-9]+", source[entry[2]]):
						# Reject expressions instead of silently consuming just the first operand.
						raise ValueError(f"expected a decimal enum value: {source[member]!r}")
					number = int(source[entry[2]])
				# A standalone dotted constant cannot shadow the same declaration key.
				register(name + b"." + source[entry[0]], str(number).encode(), member=True)
				number += 1
		output.append(source[cursor:first.start])
		output.append(_atom.sub(erase, source[first.start:last.stop]))
		cursor = last.stop
	output.append(source[cursor:])
	return _atom.sub(replace, b"".join(output))


def constants(text, literals, types, layouts=None):
	"""Replace constant operands in source order without inspecting LLVM quotes or comments."""
	output = []
	cursor = 0
	for match in _atom.finditer(text):
		# Use the shared scanner so delimiters inside literals remain ordinary bytes.
		token = match[0]
		start, end = match.span()
		if start < cursor:
			# An earlier query already consumed this token inside its type.
			continue
		if token == b"&type":
			# The bootstrap accepts only closed type inputs for substitution.
			raise ValueError("use &typeof(Type) for type substitution")
		if token in (b"&sizeof", b"&alignof", b"&typeof"):
			# Only explicit markers consume a type, leaving LLVM function types intact.
			a, end = next(units(text, end, len(text)), (end, end))
			info = layout_type(text[a:end], types)
			if token == b"&typeof":
				# Aggregate constants cannot depend on a generic caller's bindings.
				if any(info.variables()) or not info.llvm:
					# Reject open types before erasing their arguments.
					raise ValueError(f"expected closed type in {token!r}")
				value = info.llvm
			else:
				# Layout queries keep their ordinary target-dependent representation.
				value = layout_value(info, token, layouts)
		elif token.startswith(b"'"):
			# Character literals are untyped integers, never addresses.
			value = byte_value(token)
		elif token.startswith((b'&"', b'&s"', b'&z"')):
			# Count decoded bytes but reuse the original LLVM spelling in the backing array.
			raw = token[token.index(b'"') + 1:-1]
			data = decode_bytes(raw)
			# Allocate one private constant per occurrence, including empty slices.
			value = b"@.xllc.str." + str(len(literals)).encode()
			count = str(len(data) + 1).encode()
			literals.append(value + b" = private unnamed_addr constant [" + count
				+ b' x i8] c"' + raw + b'\\00"\n')
			if not token.startswith(b"&z"):
				# Only the appended terminator is excluded from the length.
				value = b"{ ptr " + value + b", i64 " + str(len(data)).encode() + b" }"
		else:
			# Unrelated source, including raw LLVM strings, passes through verbatim.
			continue
		output.extend((text[cursor:start], value))
		cursor = end
	output.append(text[cursor:])
	return b"".join(output)


def ssa_path(text):
	"""Keep dotted LLVM names intact until an attached index or field."""
	if not text.startswith(b"%"):
		# Mutable paths are already recognizable by their sigil.
		return False
	return text[_atom.match(text).end():].startswith((b"[", b"/"))


def address_path(text):
	"""Recover one explicit storage path without evaluating indices."""
	parts = pieces(text, 0, len(text))
	if len(parts) != 2 or text[parts[0]] != b"&addr" or not text[parts[1]].startswith(b"("):
		# A complete group excludes trailing operands or a second argument list.
		raise ValueError("expected &addr(path)")
	path = text[parts[1]][1:-1]
	steps = pieces(path, 0, len(path))
	if not steps or not path[steps[0]].startswith((b"~", b"%")):
		# Only mutable bindings and paths into SSA pointers have storage.
		raise ValueError("expected a storage path in &addr")
	if len(steps) == 1 and path[steps[0]].startswith(b"%"):
		# A register itself has no address.
		raise ValueError("cannot address an SSA value")
	if any(not path[step].startswith((b"/", b"[")) for step in steps[1:]):
		# Reject a comma or call before entering the path resolver.
		raise ValueError("expected one storage path in &addr")
	return path[steps[0].start:steps[-1].stop]


def bare_call(text):
	"""Recognize a whole managed call without interpreting native instructions."""
	if not text.startswith((b"@", b"~", b"%")) or not text.endswith(b")"):
		# Raw calls include their LLVM opcode and explicit ABI.
		return None
	parts = pieces(text, 0, len(text))
	if len(parts) < 2 or not text[parts[-1]].startswith(b"("):
		# A lone identifier or path supplies an operand, not a call.
		return None
	group = text[parts.pop()]
	explicit = None
	if len(parts) > 1 and text[parts[-1]].startswith(b"<"):
		# Both direct and receiver calls accept the same explicit type list.
		explicit = text[parts.pop()]
	if text.startswith(b"@"):
		# Only a single global identifier can precede a direct call.
		if len(parts) == 1:
			# Preserve quoted symbols and dotted namespaces verbatim.
			return text[parts[0]], group, explicit
		return None
	for part in parts[1:]:
		# An operation follows the final storage or aggregate selection.
		if text[part].startswith(b"("):
			# A prior call has no addressable receiver path.
			raise ValueError("chained receiver calls are unsupported")
		if not text[part].startswith((b".", b"/", b"[")):
			# Exclude whole assignments and native instruction operands.
			return None
	if re.search(rb"\.\w+$", text[parts[-1]]):
		# A dotted SSA root can contain the final operation in the same token.
		return text[:parts[-1].stop], group, explicit
	return None


def try_site(text):
	"""Recognize propagation on one complete call operand."""
	if not text.startswith(b"&try"):
		# Ordinary calls and LLVM operands retain their existing handling.
		return None
	parts = pieces(text, 0, len(text))
	if text[parts[0]] != b"&try":
		# A longer symbolic name does not introduce propagation.
		return None
	site = bare_call(text[parts[0].stop:].strip())
	if not site:
		# Arbitrary expressions cannot own a success continuation.
		raise ValueError("expected a whole call after &try")
	return site


def common_fields(left, right):
	"""Intersect field owners on a pair of matching bootstrap types."""
	if left is right or left.kind != right.kind or len(left.children) != len(right.children):
		return left
	children = tuple(common_fields(a, b) for a, b in zip(left.children, right.children))
	owner = left.owner if left.owner == right.owner else None
	if owner == left.owner and children == left.children:
		return left
	return left._replace(owner=owner, children=children)


def match_type(formal, actual, bindings, fixed=()):
	"""Bind variables at matching positions in consistent bootstrap inputs."""
	if actual is None:
		# Unknown operands leave all variables available for later evidence.
		return
	if formal.source in bindings:
		# Capturing a whole subtree requires every component, even during discovery.
		if not actual.partial and formal.source not in fixed:
			# Equally strong inputs can remove field names but never restore them.
			prior = bindings[formal.source]
			bindings[formal.source] = actual if prior is None else common_fields(prior, actual)
		return
	if formal.kind == "application" and formal.llvm != actual.llvm:
		# Different named headers cannot supply one another's arguments.
		return
	if formal.kind == actual.kind and formal.count == actual.count:
		# An opaque pointer has no children, so it cannot reveal a pointee.
		for expected, supplied in zip(formal.children, actual.children):
			# Match corresponding children only, without searching unrelated subtrees.
			match_type(expected, supplied, bindings, fixed)


_memmove = b"@llvm.memmove.p0.p0.i64"


def is_memmove(name):
	"""Compare intrinsic identity without rewriting the native symbol spelling."""
	if name.startswith(b'@"'):
		# LLVM quotes and hex escapes can spell the same global identifier.
		return decode_bytes(name[2:-1]) == _memmove[1:]
	return name == _memmove


class Function:
	"""Buffer one definition while tracking SSA annotations separately from storage."""

	def __init__(self, item, fields, calls, literals, types):
		"""Collect incoming bindings before expanding the first source statement."""
		self.types = types
		self.layouts = item["layouts"]
		self.fields = fields
		self.calls = calls
		self.literals = literals
		self.result = item["result"]
		self.outcome = item["outcome"]
		self.owned = item["owned"]
		self.blocks = []
		self.deferred = []
		self.native_edge = False
		self.open = True
		self.counter = 0
		self.ssa = {}
		self.storage = {}
		# Native checking proves availability. Python only needs lexical owner names.
		self.owners = set()
		self.needs_memmove = False
		self.allocations = []
		self.initializers = []
		self.body = []
		for arg in item["args"]:
			# Retain the source annotation even when LLVM sees only an opaque pointer.
			name, info = arg["name"], arg["type"]
			if arg["owned"]:
				# Release and forwarding use the same lexical names as local owners.
				self.owners.add(name)
			if arg["mode"] == b"copy":
				# Copy by-value parameters after all entry slots have been allocated.
				slot = self.allocate(info)
				self.storage[name] = slot
				self.initializers.append(self.store(slot, arg["incoming"]))
			elif arg["mode"] in _references:
				# Reference parameters alias the caller's storage directly.
				self.storage[name] = info, arg["incoming"]
			elif name.startswith(b"%"):
				# By-value parameters retain their SSA annotation for field selection.
				self.ssa[name] = info

	def fresh(self):
		"""Reserve a per-function name without consuming any numeric SSA identifiers."""
		self.counter += 1
		return b"%xllc." + str(self.counter).encode()

	def allocate(self, info):
		"""Hoist only the slot, leaving its binding and initializer to the caller."""
		address = self.fresh()
		if info.source in self.layouts:
			# The caller guarantees a power-of-two alignment and a stack-sized padded extent.
			size, align = self.layouts[info.source]
			total, raw, mask, bits, neg, pad = (self.fresh() for _ in range(6))
			self.allocations.extend((
				total + b" = add i64 " + size + b", " + align,
				raw + b" = alloca i8, i64 " + total,
				mask + b" = sub i64 " + align + b", 1",
				bits + b" = ptrtoint ptr " + raw + b" to i64",
				neg + b" = sub i64 0, " + bits,
				pad + b" = and i64 " + neg + b", " + mask,
				address + b" = getelementptr i8, ptr " + raw + b", i64 " + pad,
			))
		else:
			# LLVM supplies the ABI alignment of every fixed representation.
			self.allocations.append(address + b" = alloca " + info.llvm)
		return info, address

	def emit(self, instruction, dest=None, info=None):
		"""Use the requested SSA destination or place a temporary before its consumer."""
		name = dest or self.fresh()
		if info:
			# Preserve known types without inferring results from LLVM opcodes.
			self.ssa[name] = info
		self.body.append(name + b" = " + instruction)
		if not dest:
			# A generated temporary precedes a consumer on a separate line.
			self.body.append(b"\n\t")
		return name

	def load(self, slot, dest=None):
		"""Read one object, retaining its annotation for further path operations."""
		info, address = slot
		if info.source in self.layouts:
			# A bare variable has storage but no LLVM register representation.
			raise ValueError("cannot load an erased value")
		return self.emit(b"load " + info.llvm + b", ptr " + address, dest, info)

	def index(self, group, stride=None):
		"""Evaluate an index once, preferring explicit width over known integer type."""
		parts = pieces(group, 1, len(group) - 1)
		if not parts:
			# Empty brackets select the pointee at offset zero.
			return b"i64 0"
		width = None
		if re.fullmatch(rb"i[0-9]+", group[parts[0]]):
			# An explicit width overrides the inferred operand width.
			width = group[parts.pop(0)]
		value = self.materialize(group[parts[0].start:parts[-1].stop])
		if not width:
			# Untyped literals and unannotated LLVM results default to i64.
			width = self.ssa.get(value, self.types.get(b"i64")).llvm
		if stride is not None:
			# Match signed GEP index semantics before computing the byte displacement.
			if width != b"i64":
				# Narrow indices sign-extend and wider indices retain the low 64 bits.
				op = b"sext" if int(width[1:]) < 64 else b"trunc"
				value = self.emit(op + b" " + width + b" " + value + b" to i64")
			return b"i64 " + self.emit(b"mul i64 " + value + b", " + stride)
		return width + b" " + value

	def field(self, info, name):
		"""Only a declared or agreed alias supplies names for a literal."""
		if info.kind == "struct" and info.owner is None:
			raise ValueError("aggregate has no shared field names, use an explicit labelled type argument or binding")
		return self.fields[info.field_owner][name]

	def resolve(self, path, dest=None, inspect=False, read=False, *, relative_root=None):
		"""Resolve a typed path to an address or read its value without spilling SSA roots."""
		parts = pieces(path, 0, len(path))
		root = relative_root or path[parts[0]]
		steps = parts if relative_root else parts[1:]
		if root.startswith(b"~"):
			# A mutable name already denotes an address, including a reference base.
			if root not in self.storage:
				# An unresolved path cannot safely produce a value or destination.
				raise ValueError(f"unknown storage {root!r}")
			info, address = self.storage[root]
		else:
			# Collapse the value prefix before entering the addressable part of the path.
			info, address = self.ssa[root], root
			ordinals = []
			for part in steps:
				# The first index must consume a pointer, never the address of a register.
				if not path[part].startswith(b"/"):
					# Leave this step and the remaining suffix to ordinary storage lowering.
					break
				field = self.field(info, path[part][1:])
				ordinals.append(str(field["index"]).encode())
				info = self.types.field_type(info, field)
			if ordinals:
				# The suffix starts at an already materialized pointer, just like %p[].
				steps = steps[len(ordinals):]
				complete = not steps
				if complete and not read:
					# An SSA projection has no writable storage or implicit address.
					raise ValueError("cannot address an SSA field")
				if not complete and path[steps[0]].startswith(b"."):
					# A receiver suffix would have been split before projection.
					raise ValueError("use / before each field in an SSA path")
				if not complete and info.kind != "pointer":
					# Array values would require a spill for dynamic indexing.
					raise ValueError("expected a pointer field before indexing")
				if not inspect:
					# One extraction covers the entire prefix and each use gets its own result.
					line = b"extractvalue " + self.ssa[root].llvm + b" " + root + b", " + b", ".join(ordinals)
					address = self.emit(line, dest if complete else None, info)
				if complete:
					# A scalar or aggregate projection already is the requested value.
					return info, address
		for i, part in enumerate(steps, 1):
			# Each step selects the next object using LLVM's own layout.
			step = path[part]
			base = info.llvm
			if step.startswith(b"."):
				# A receiver operation has already been separated from its storage path.
				raise ValueError("use / before each field in a storage path")
			bare = relative_root is not None and i == 1
			if bare or step.startswith(b"/"):
				# Field selection requires a struct address and a constant ordinal.
				if info.source in self.layouts:
					# Runtime layout pairs do not describe fields.
					raise ValueError("cannot select a field of an erased value")
				field = self.field(info, step if bare else step[1:])
				indices = b"i32 0, i32 " + str(field["index"]).encode()
				info = self.types.field_type(info, field)
			else:
				# Arrays require the leading object index. Views and pointers do not.
				if not info.element:
					# LLVM's opaque pointers carry no usable GEP element type.
					raise ValueError(f"missing element annotation for {path!r}")
				element = info.element
				if inspect:
					# The index value cannot affect the selected element type.
					info = element
					continue
				if info.kind == "pointer" and (i > 1 or root.startswith(b"~")):
					# Read the current pointer before evaluating the index expression.
					address = self.load((info, address))
				layout = self.layouts.get(element.source)
				indices = self.index(step, layout[0] if layout else None)
				if layout:
					# Erased pointers start at the first byte.
					base = b"i8"
				elif info.kind == "array":
					# Index into an owned array without decaying it to its first element.
					indices = b"i32 0, " + indices
				else:
					# The pointer already points at element zero.
					base = element.llvm
				info = element
			if inspect:
				# Field lookup needs no address computation during discovery.
				continue
			target = None
			if not read and i == len(steps):
				# A named address can use the last GEP directly.
				target = dest
			address = self.emit(b"getelementptr " + base + b", ptr " + address + b", " + indices, target)
		if read and not inspect:
			# Only the final load can take an explicit value destination.
			return info, self.load((info, address), dest)
		return info, address

	def address(self, path, dest):
		"""Take the final address without loading, naming a bare slot via identity GEP."""
		info, address = self.resolve(path, dest)
		if dest:
			# Discovery and emission use the same normalized reference shape.
			self.ssa[dest] = self.types.pointer(info)
			info = self.ssa[dest].element
			if address != dest:
				# LLVM has no bare SSA alias instruction.
				base = b"i8" if info.source in self.layouts else info.llvm
				address = self.emit(b"getelementptr " + base + b", ptr " + address + b", i64 0", dest)
		return address

	def array_initializer(self, slot, rhs):
		"""Leave consistently typed LLVM aggregates intact and lower bare elements in order."""
		info, address = slot
		values = [rhs[span] for span in spans(rhs, 1, len(rhs) - 1, b",")]
		typed = 0
		for value in values:
			# A lone SSA value, path or call has no leading element type.
			parts = pieces(value, 0, len(value))
			first = value[parts[0]]
			if len(parts) == 1:
				# A type would need a following value.
				continue
			if first.startswith(b"%"):
				# Paths and receiver calls consume the leading SSA name.
				if ssa_path(value) or bare_call(value):
					# A named struct constant instead has a separate value.
					continue
				typed += 1
			elif first == b"&typeof" and len(parts) > 2:
				# A closed type substitution owns its group before the constant.
				typed += 1
			elif first.startswith((b"[", b"{", b"<")) or re.fullmatch(rb"i[0-9]+|ptr|half|bfloat|float|double|x86_fp80|fp128|ppc_fp128", first):
				# Native aggregate and primitive types precede an LLVM constant.
				typed += 1
		if typed:
			# Never choose semantics from the order of mixed elements.
			if typed != len(values):
				# Managed values receive their type from the array.
				raise ValueError("omit element types in an array initializer")
			return self.assign(slot, rhs, None)
		if len(values) != info.count:
			# Reject a partial list before emitting any prerequisites.
			raise ValueError(f"array initializer expected {info.count}, got {len(values)}")
		line = b""
		for index, value in enumerate(values):
			# Emit the previous store before evaluating the next element.
			if line:
				# The surrounding statement supplies the final newline.
				self.body.extend((line, b"\n\t"))
			# A generated index uses the same width as a literal storage index.
			target = self.emit(b"getelementptr " + info.llvm + b", ptr " + address + b", i32 0, i64 " + str(index).encode())
			line = self.assign((info.element, target), value, None)
		return line

	def assign(self, slot, rhs, attempt):
		"""Copy erased storage only after the destination address has been captured."""
		info, address = slot
		if attempt:
			# A failed producer must leave the already resolved destination untouched.
			return self.store(slot, self.call(attempt, expected=info, propagate=True))
		if info.source not in self.layouts:
			# Fixed values still materialize the RHS before an ordinary store.
			return self.store(slot, self.materialize(rhs, expected=info))
		if not (rhs.startswith(b"~") or ssa_path(rhs)):
			# An erased initializer needs existing typed storage.
			raise ValueError("expected an erased storage source")
		source, origin = self.resolve(rhs)
		if source.source != info.source:
			# Equal sizes alone do not make two unrelated variables compatible.
			raise ValueError("incompatible erased copy")
		self.needs_memmove = True
		size, _ = self.layouts[info.source]
		return (b"call void " + _memmove + b"(ptr " + address + b", ptr " + origin
			+ b", i64 " + size + b", i1 false)")

	def store(self, slot, value):
		"""Use the destination type even when LLVM alone knows the RHS result type."""
		info, address = slot
		return b"store " + info.llvm + b" " + value + b", ptr " + address

	def literal_type(self, text):
		"""Default only literals with a standalone representation."""
		if text in (b"true", b"false"):
			# Boolean literals have a one-bit representation.
			return self.types.get(b"i1")
		if text.startswith(b"'"):
			# A character defaults to a single byte outside a typed context.
			return self.types.get(b"i8")
		if text.startswith(b'&z"'):
			# The trailing zero belongs to the byte backing storage.
			return self.types.get(b"ptr(i8)")
		if text.startswith((b'&"', b'&s"')):
			# Named string records still require an explicit annotation.
			return self.types.get(b"{ ptr(i8), i64 }")
		return None

	def pointer_operand(self, text):
		"""Split a managed pointer interpretation without evaluating its path."""
		if not text.startswith(b"ptr"):
			# Native opcodes and untyped operands retain ordinary dispatch.
			return None
		parts = pieces(text, 0, len(text))
		if len(parts) < 2 or text[parts[0]] != b"ptr":
			# In particular, ptrtoint remains a native instruction.
			return None
		index = 2 if text[parts[1]].startswith(b"(") else 1
		if index == len(parts):
			# A complete interpretation always has an operand.
			raise ValueError("missing pointer operand")
		return self.types.get(text[:parts[index - 1].stop]), text[parts[index].start:]

	def evidence(self, text, discover=False):
		"""Return independent evidence and a fallback for any defaulted components."""
		typed = self.pointer_operand(text)
		if typed:
			# The surrounding generic call sees only this use's interpreted type.
			return typed[0], None
		site = bare_call(text)
		if site:
			# Nested calls have independent bindings and a substituted return type.
			return self.call_info(site, discover=discover)[-2:]
		if text.startswith(b"&("):
			# A wrapped call supplies evidence just like a direct call.
			inner = pieces(text, 2, len(text) - 1)
			return self.evidence(text[inner[0].start:inner[-1].stop], discover)
		if text.startswith(b"&addr"):
			# An address preserves the selected object's entire pointer depth.
			info, _ = self.resolve(address_path(text), inspect=True)
			return self.types.pointer(info), None
		if text.startswith(b"~") or ssa_path(text):
			# Discover the selected type without emitting a load or extraction.
			info, _ = self.resolve(text, inspect=True, read=True)
			return info, None
		if text.startswith((b"&sizeof", b"&alignof")):
			# Both forwarded and concrete layout queries produce i64.
			return self.types.get(b"i64"), None
		if text in self.ssa:
			# Source annotations and earlier snapshots take precedence over defaults.
			return self.ssa[text], None
		default = self.literal_type(text)
		if discover:
			# Delay literal choices until the enclosing call has its strong evidence.
			return None, default
		return default, None

	def borrow(self, text):
		"""Select storage without evaluating the path until materialization."""
		typed = self.pointer_operand(text)
		value = typed[1] if typed else text
		storage = value.startswith(b"~")
		if ssa_path(value):
			# Only an actual index steps from an SSA field into storage.
			steps = pieces(value, 0, len(value))[1:]
			storage = any(value[step].startswith(b"[") for step in steps)
		if not storage or bare_call(value):
			# Plain SSA pointers, results, extracted fields and explicit addresses pass directly.
			return text
		if typed and self.evidence(value)[0] != typed[0]:
			# A changed pointer interpretation reads the slot as a value.
			return text
		return b"&addr(" + value + b")"

	def receiver(self, path):
		"""Discover a canonical owner and adapt the first operand without effects."""
		value, _, operation = path.rpartition(b".")
		actual, _ = self.evidence(value)
		owner = actual
		if actual and actual.kind == "pointer":
			# One typed pointer may already denote the referenced object.
			owner = actual.element
		if not owner or not owner.llvm or not owner.llvm.startswith(b"%"):
			# Opaque pointers and deeper indirection require an explicit interpretation.
			raise ValueError(f"unknown receiver owner for {value!r}")
		name = b"@" + owner.llvm[1:].lower() + b"." + operation
		signature = self.calls.get(name)
		if not signature or not signature["args"]:
			# Look up exactly one conventional function with a receiver parameter.
			raise ValueError(f"missing receiver signature for {name!r}")
		first = signature["args"][0]
		formal = first["type"]
		if first["mode"] in _references:
			# Borrow a slot as a whole, including when it contains a pointer.
			selected = self.borrow(value)
			if selected != value:
				# A pointer slot can only match a reference to the pointer itself.
				if actual.kind == "pointer":
					if formal.kind != "pointer":
						# Select the pointee explicitly with [] instead.
						raise ValueError(f"incompatible receiver for {name!r}")
					formal = formal.element
				value = selected
				actual = self.types.pointer(actual)
			elif actual.kind != "pointer":
				# Never spill a register to satisfy a reference.
				raise ValueError(f"receiver requires storage for {name!r}")
		else:
			# Value parameters never take an implicit address or dereference a pointer.
			if (formal.kind == "pointer") != (actual.kind == "pointer"):
				# Pointer-to-value conversion needs an explicit storage step.
				raise ValueError(f"incompatible receiver for {name!r}")
			if formal.kind == "pointer":
				# A typed pointer formal must identify the same immediate owner.
				formal = formal.element
		if not formal or formal.llvm != owner.llvm:
			# A matching namespace alone does not establish receiver compatibility.
			raise ValueError(f"incompatible receiver for {name!r}")
		return name, value, actual

	def argument_type(self, param):
		"""Normalize reference parameters to the address supplied by a caller."""
		if param["mode"] in _references:
			# Views decay to element pointers while pointer slots add one level.
			return self.types.pointer(param["type"])
		return param["type"]

	def call_info(self, site, expected=None, discover=False):
		"""Resolve all call-local bindings before emitting the first argument."""
		name, group, explicit = site
		args = [group[arg] for arg in spans(group, 1, len(group) - 1, b",")]
		receiver_type = None
		if not name.startswith(b"@"):
			# The receiver participates in ordinary inference and left-to-right emission.
			name, receiver, receiver_type = self.receiver(name)
			args.insert(0, receiver)
		signature = self.calls.get(name)
		if not signature or not signature["eligible"]:
			# Native calls retain their own calling convention and ABI attributes.
			raise ValueError(f"unavailable shorthand signature for {name!r}")
		if len(args) != len(signature["abi"]):
			# Never silently truncate extra arguments and their side effects.
			raise ValueError(f"wrong argument count for {name!r}")
		for i, (arg, param) in enumerate(zip(args, signature["args"])):
			# An explicit transfer asserts an existing whole owner before borrowing.
			if arg.startswith(b"&move"):
				parts = pieces(arg, 0, len(arg))
				if not param["owned"] or len(parts) != 2 or arg[parts[1]] not in self.owners:
					raise ValueError("expected &move of a whole owner into an owning parameter")
				args[i] = arg[parts[1]]
		# Normalize references before evidence collection and actual evaluation.
		args = [self.borrow(arg) if param["mode"] in _references else arg
			for arg, param in zip(args, signature["args"])]
		bindings = dict.fromkeys(signature["layouts"])
		if explicit is not None:
			# An explicit list must still supply every variable in declaration order.
			type_args = list(spans(explicit, 1, len(explicit) - 1, b","))
			if len(type_args) != len(bindings):
				# Partial explicit lists cannot fall back to inference.
				raise ValueError(f"wrong type argument count for {name!r}")
			for variable, span in zip(bindings, type_args):
				# Interpret the entire supplied type in the caller's context.
				bindings[variable] = self.types.type_argument(explicit[span])
		elif bindings:
			# Discover independent evidence before completing nested calls.
			defaults = []
			for i, (arg, param) in enumerate(zip(args, signature["args"])):
				# Receiver lookup has already discovered its normalized type.
				formal = self.argument_type(param)
				if i == 0 and receiver_type:
					# A receiver always denotes an already typed object.
					actual, fallback = receiver_type, None
				else:
					# Inspect nested calls without demanding unresolved layouts yet.
					actual, fallback = self.evidence(arg, discover=True)
				match_type(formal, actual, bindings)
				if fallback is not None:
					# A nested default must yield to later arguments and destinations.
					defaults.append((formal, fallback))
			# The destination only supplies evidence missing from the arguments.
			fixed = {v for v, typ in bindings.items() if typ is not None}
			match_type(signature["result"], expected, bindings, fixed)
			if discover:
				# Project independent evidence before defaults fill any remaining holes.
				strong = self.types.substitute(signature["result"], bindings, discover=True)
			fixed.update(v for v, typ in bindings.items() if typ is not None)
			for formal, default in defaults:
				# Fill only the still-missing components of the caller's bindings.
				match_type(formal, default, bindings, fixed)
			if discover:
				# Partial trees stop here. Emission requires a complete layout for each variable.
				fallback = None
				if defaults:
					# A parent may need a default from just one component of the result.
					fallback = self.types.substitute(signature["result"], bindings, discover=True)
				return signature, args, bindings, strong, fallback
		for variable, actual in bindings.items():
			# Layouts are mandatory even for variables unused in the callee body.
			if actual is None:
				# Fail before caller state changes or an incomplete LLVM call is emitted.
				raise ValueError(f"missing layout for {variable!r} in {name!r}")
		result = self.types.substitute(signature["result"], bindings)
		return signature, args, bindings, result, None

	def call(self, site, dest=None, standalone=False, expected=None, *, guard=False, bind=None, propagate=False, returning=False, acquiring=False):
		"""Materialize ordinary arguments once in source order, then forward layouts."""
		signature, args, bindings, info, _ = self.call_info(site, expected)
		name = signature["name"]
		sentinel = signature["sentinel"]
		direct = sentinel and bind and bind.startswith(b"%")
		if signature["owned"] and not (acquiring or direct):
			# Outside a guarded register, acquisition needs a fresh mutable slot.
			raise ValueError("owning result requires a fresh mutable local")
		values = []
		outcome = signature["outcome"]
		if sentinel:
			# A fresh mutable binding is published only on the present edge.
			# An owned i1 is a handle and cannot signal rejection.
			predicate = not self.owned and not self.outcome and self.result.llvm == b"i1"
			if not direct and (not propagate or not (predicate or self.outcome == b"?")):
				raise ValueError("sentinel acquisition requires &try in an unowned i1 or optional function")
		elif outcome:
			# Binding handles absence locally. Propagation must preserve the channel.
			expected_outcome = b"?" if bind else self.outcome
			if not expected_outcome and returning and propagate and self.result.llvm == b"i1":
				# A marked fallible argument may still reject an ordinary boolean return.
				expected_outcome = b"!"
			if not (guard or propagate or bind) or outcome != expected_outcome:
				# Neither failure nor an unhandled result can stand in for absence.
				raise ValueError(f"unhandled or incompatible result: {name!r}")
			if propagate and (info.llvm == b"void") != standalone:
				# Only void forwarding omits the payload. LLVM checks concrete value types.
				raise ValueError(f"incompatible &try payload: {name!r}")
			if info.llvm != b"void":
				# Reserve private backing even for discarded or zero-sized payloads.
				address = self.fresh()
				self.allocations.append(address + b" = alloca { " + info.llvm + b", i8 }")
				values.append(b"ptr " + address)
		elif propagate or bind or (guard and self.outcome == b"?"):
			# Boolean guards have no value-producing status convention.
			raise ValueError(f"ordinary call used as a status result: {name!r}")
		for arg, param in zip(args, signature["args"]):
			# The immediate parameter is now known, including any later evidence.
			target = self.types.substitute(self.argument_type(param), bindings)
			attempt = try_site(arg) if returning else None
			if attempt:
				# A rejected argument skips all remaining arguments and the parent.
				value = self.call(attempt, expected=target, propagate=True, returning=True)
			else:
				# Keep ordinary operands and deferred calls on their existing path.
				value = self.materialize(arg, expected=target)
			# Only the call operand carries the extension after its type.
			attribute = param["extension"]
			values.append(param["abi"] + (b" " + attribute if attribute else b"") + b" " + value)
		for actual in bindings.values():
			# Only bare caller variables forward runtime pairs. Pointers use LLVM layout.
			values.append(b"i64 " + layout_value(actual, b"&sizeof", self.layouts))
			values.append(b"i64 " + layout_value(actual, b"&alignof", self.layouts))
		result = b"i1" if outcome else info.llvm
		if signature["extensions"][0]:
			# Return attributes belong before the type on calls, never on ret.
			result = signature["extensions"][0] + b" " + result
		line = b"call " + result + b" " + name + b"(" + b", ".join(values) + b")"
		if sentinel:
			# Both a guard and an SSA &try compare the register visible on success.
			value = self.emit(line, bind or dest, info)
			if bind or dest:
				# Explicit destinations normally end a statement.
				self.body.append(b"\n\t")
			status = self.emit(b"icmp ne " + info.llvm + b" " + value + b", " + sentinel)
			if direct:
				# The surrounding conditional owns both edges. There is no payload slot.
				return status, None, signature["owned"]
			resume, failure = self.label(), self.label()
			self.terminate(b"br i1 " + status + b", label %" + resume + b", label %" + failure)
			self.continue_try(resume, failure)
			return value
		if outcome:
			# Standalone guards discard payloads without ever reading their storage.
			status = self.emit(line)
			if bind:
				# Delay access to the private slot until the present edge.
				return status, (info, address), False
			if guard:
				# The surrounding guard owns both edges.
				return status
			resume, failure = self.label(), self.label()
			self.terminate(b"br i1 " + status + b", label %" + resume + b", label %" + failure)
			self.continue_try(resume, failure)
			if info.llvm != b"void":
				# Only the success block can name or consume the private payload.
				return self.load((info, address), dest)
			return None
		if info.llvm == b"void":
			# Only a standalone call can consume a void result.
			if not standalone:
				# LLVM cannot assign a name to a void instruction.
				raise ValueError(f"void call used as a value: {name!r}")
			self.body.append(line)
			return
		if standalone:
			# Even a discarded result must leave the user's numeric SSA IDs untouched.
			dest = self.fresh()
		return self.emit(line, dest, info)

	def materialize(self, text, dest=None, expected=None, *, returning=False):
		"""Emit one value before its consumer, using a requested SSA name for snapshots."""
		typed = self.pointer_operand(text)
		# Check explicit interpretations and contextual pointers before erasure.
		target, source = typed or (expected, text)
		if target and target.kind == "pointer" and source.startswith((b'&"', b'&s"')):
			# Embedded slices also reach this path after file substitution.
			raise ValueError('byte slice cannot supply a pointer, use &z"..." or &embed z"..."')
		if typed:
			# Apply the annotation only to the materialized pointer value.
			info, operand = typed
			actual = self.evidence(operand)[0]
			if actual and actual.kind != "pointer":
				# A storage read cannot relabel a scalar as a pointer.
				raise ValueError("expected a pointer operand")
			value = self.materialize(operand, dest, info)
			if dest:
				# A final load may have recorded the original slot type.
				self.ssa[dest] = info
			return value
		if dest and expected and expected.kind == "pointer" and text.startswith(b"%") and len(pieces(text, 0, len(text))) == 1:
			# An SSA snapshot must exist even for subsequent native uses.
			return self.emit(b"getelementptr i8, ptr " + text + b", i64 0", dest, expected)
		if text.startswith(b"&try") and try_site(text):
			# Only a whole binding, assignment or status return owns propagation.
			raise ValueError("unexpected &try in value expression")
		site = bare_call(text)
		if site:
			# Resolve shorthand before treating a global name as a constant address.
			return self.call(site, dest, expected=expected, returning=returning)
		if dest and text.startswith((b"&sizeof", b"&alignof")):
			# Named queries need an instruction even when the layout is already an SSA value.
			query = _atom.match(text)[0]
			info = layout_type(text[len(query):].strip(), self.types)
			if info.source in self.layouts:
				# An identity add names the incoming scalar without a second layout calculation.
				line = b"add i64 " + layout_value(info, query, self.layouts) + b", 0"
			else:
				# Use the same target-dependent GEP as the constant expression.
				ptr = self.emit(b"getelementptr " + layout_gep(info, query))
				line = b"ptrtoint ptr " + ptr + b" to i64"
			return self.emit(line, dest, self.types.get(b"i64"))
		if text.startswith((b"'", b'&"', b'&s"', b'&z"', b"&sizeof", b"&alignof")):
			# Initializers and returns can use constants directly.
			return constants(text, self.literals, self.types, self.layouts)
		if text.startswith(b"~") or ssa_path(text):
			# Use the requested name for the final load or SSA extraction.
			return self.resolve(text, dest, read=True)[1]
		if text.startswith(b"&addr"):
			# Address operands stop before the final read.
			return self.address(address_path(text), dest)
		elif text.startswith(b"&("):
			# Trim comments around the nested call or instruction before dispatch.
			inner = pieces(text, 2, len(text) - 1)
			return self.materialize(text[inner[0].start:inner[-1].stop], dest, expected)
		elif text[:1] in b"%@-+0123456789[{<" or text.startswith(b'c"') or text in (
			b"true", b"false", b"null", b"undef", b"poison", b"zeroinitializer", b"none"
		):
			# Direct aggregate operands may contain literal fields.
			return constants(text, self.literals, self.types, self.layouts)
		else:
			# LLVM determines the opcode semantics and result type.
			instruction = self.operands(text)
		return self.emit(instruction, dest)

	def operands(self, text):
		"""Rewrite operand sites left to right, skipping quoted and commented text."""
		output = []
		cursor = 0
		parts = pieces(text, 0, len(text))
		for i, span in enumerate(parts):
			# A path or nested instruction consumes its whole range in one operation.
			if span.start < cursor:
				# The preceding operand already emitted this suffix.
				continue
			part = text[span]
			if part == b"&move":
				# Calls and returns cannot transfer ownership in the bootstrap.
				raise ValueError("&move requires a fresh local initializer")
			end = span.stop
			following = text[end:end + 1]
			if part.startswith((b"'", b'&"', b'&s"', b'&z"')):
				# Decode only the current site so an index can materialize its own literals.
				value = constants(part, self.literals, self.types, self.layouts)
			elif part in (b"&sizeof", b"&alignof", b"&typeof", b"&type"):
				# A marked operand consumes the balanced type immediately after it.
				if i + 1 == len(parts):
					# Reject a trailing marker without indexing past the statement.
					raise ValueError("expected parenthesized type")
				end = parts[i + 1].stop
				value = constants(text[span.start:end], self.literals, self.types, self.layouts)
			elif part == b"&addr":
				# Replace the entire argument, including any nested operand groups.
				if i + 1 == len(parts):
					# Never read past a trailing marker.
					raise ValueError("expected &addr(path)")
				end = parts[i + 1].stop
				value = self.materialize(text[span.start:end])
			elif part == b"&" and following == b"(":
				# Nested instructions materialize immediately before their consumer.
				end = parts[i + 1].stop
				value = self.materialize(text[span.start:end])
			elif part.startswith(b"~") or (part.startswith(b"%") and following in (b"[", b"/")):
				# Only attached suffixes extend a path inside raw LLVM.
				while i + 1 < len(parts) and parts[i + 1].start == end and text[end:end + 1] in (b"[", b".", b"/"):
					# Defer all index evaluation to the shared resolver.
					i += 1
					end = parts[i].stop
				value = self.materialize(text[span.start:end])
			elif part[:1] in _pairs:
				# Native call arguments may contain extended operands at deeper levels.
				value = part[:1] + self.operands(part[1:-1]) + part[-1:]
			else:
				# Preserve raw text between substitutions, including its original trivia.
				continue
			output.extend((text[cursor:span.start], value))
			cursor = end
		output.append(text[cursor:])
		return b"".join(output)

	def statement(self, text, parts, *, explicit=False):
		"""Resolve each destination before materializing its RHS exactly once."""
		name = text[parts[0]]
		site = bare_call(text)
		if site:
			# Standalone shorthand can discard either a void or a named value result.
			self.call(site, standalone=True)
			return b""
		if name == b"&unpack":
			# Never reinterpret an existing dotted LLVM identifier as a field read.
			raise ValueError("removed &unpack statement: use %name/field")
		reference = name in _references
		if reference:
			# Bind the computed address once, with the supplied local interpretation.
			name = text[parts[1]]
			parts = parts[1:]
		elif not name.startswith((b"~", b"%")) or len(parts) < 2:
			# Native stores, returns and calls still need operand expansion.
			return self.operands(text)
		equal = len(parts)
		for i, part in enumerate(parts):
			# Ignore equals signs inside balanced groups or quoted names.
			if text[part] == b"=":
				# The first assignment separates the destination from the entire RHS.
				equal = i
				break
		rhs = b""
		if equal < len(parts):
			# Skip continuation trivia after the assignment.
			rhs = text[parts[equal + 1].start:]
		attempt = try_site(rhs)
		if name.startswith(b"~"):
			# Only whole calls into fresh locals can acquire a returned obligation.
			call = attempt or bare_call(rhs)
			if call:
				# Receiver discovery, like type inference, does not evaluate arguments.
				target = call[0] if call[0].startswith(b"@") else self.receiver(call[0])[0]
				signature = self.calls.get(target)
				if signature and signature["owned"]:
					# The result contract supplies ownership even without a marker.
					info = signature["result"]
					self.owner_destination(text, parts, equal, info, "owning result")
					value = self.call(call, propagate=attempt is not None, acquiring=True)
					self.bind_owner(name, info, value)
					return b""
			if explicit:
				# Only an explicitly owned result can transfer ownership.
				raise ValueError("expected &owned ~name: %Type = zeroinitializer or an owning call")
		if rhs and text[parts[equal + 1]] == b"&move":
			# Consume the complete initializer before ordinary value inference.
			self.move_local(text, parts, equal)
			return b""
		if name in self.owners and (equal == 1 or text[parts[1]] == b":"):
			# Field writes are ordinary updates, but a whole slot cannot be replaced.
			raise ValueError("cannot replace an owning local")
		info = None
		if reference and rhs:
			# A local reference snapshots the selected address immediately.
			rhs = self.borrow(rhs)
		if reference and attempt:
			# Propagation produces a value, not a reference declaration.
			raise ValueError("unsupported &try reference binding")
		if text[parts[1]] == b":":
			# Both SSA annotations and storage declarations use the source type.
			info = self.types.get(text[parts[2].start:parts[equal - 1].stop])
			if name.startswith(b"%") and info.source in self.layouts:
				# Even an explicit SSA annotation cannot name an erased object.
				raise ValueError("cannot bind an erased SSA value")
		elif equal == 1 and name.startswith(b"~") and name not in self.storage:
			# Only a new bare root may infer storage from its initializer.
			if attempt:
				# Infer from the declared payload without evaluating any argument.
				info = self.call_info(attempt)[3]
			else:
				# All other locals follow ordinary evidence discovery.
				info, _ = self.evidence(rhs)
			if reference:
				# An inferred reference selects one object from a typed address.
				if not info or info.kind != "pointer" or not info.element:
					# Opaque addresses require an explicit interpretation.
					raise ValueError(f"missing reference type for {name!r}")
				info = info.element
			if not info or info.llvm == b"void":
				# Unknown instructions and ambiguous literals need annotations.
				raise ValueError(f"missing initializer type for {name!r}")
		if reference:
			# Publish a single evaluated address only after completing the RHS.
			if not info or name in self.storage:
				# A reference declaration cannot replace an existing binding.
				raise ValueError(f"invalid reference binding {name!r}")
			self.storage[name] = info, self.materialize(rhs, expected=self.types.pointer(info))
			return b""
		if name.startswith(b"~") and info:
			# Keep a new slot invisible until its initializer has been evaluated.
			slot = self.allocate(info)
			line = b""
			if info.kind == "array" and text[parts[1]] == b":" and equal + 2 == len(parts) and rhs.startswith(b"["):
				# Only a declared array can supply both the extent and element type.
				line = self.array_initializer(slot, rhs)
			elif rhs:
				# Only the allocation moves to the entry block.
				line = self.assign(slot, rhs, attempt)
			self.storage[name] = slot
			return line
		if not rhs:
			# Leave unrecognized native statements for the assembler.
			return self.operands(text)
		if name.startswith(b"~") or text[parts[1]].startswith((b"[", b"/")):
			# Resolve the complete destination before evaluating source indices.
			slot = self.resolve(text[:parts[equal - 1].stop])
			return self.assign(slot, rhs, attempt)
		if attempt:
			# Either the direct call or a successful load defines the SSA name.
			self.call(attempt, name, expected=info, propagate=True)
			return b""
		if info and rhs in self.ssa and info.kind == "pointer":
			# A checked destination can refine an opaque pointer only.
			actual = self.ssa[rhs]
			if actual.kind != "pointer" or (info.children and actual.children and actual != info):
				raise ValueError("incompatible pointer destination")
		snapshot = info and info.kind == "pointer" and rhs.startswith(b"%")
		if snapshot or self.pointer_operand(rhs) or rhs.startswith((b"~", b"&(", b"&addr", b"&sizeof", b"&alignof")) or ssa_path(rhs) or bare_call(rhs):
			# Use the requested name directly, retaining any inferred call annotation.
			self.materialize(rhs, name, info)
			line = b""
		elif info:
			# Erase only the source annotation on an ordinary instruction.
			line = name + b" = " + self.operands(rhs)
		else:
			# Preserve the original spacing of raw SSA definitions.
			return self.operands(text)
		if info:
			# An explicit annotation takes precedence over an inherited one.
			self.ssa[name] = info
		return line

	def label(self):
		"""Reserve a deterministic branch target in the function's local namespace."""
		return self.fresh()[1:]

	def begin(self, label):
		"""Only a label can reopen a block after its terminator."""
		self.body.append(b"\n" + label + b":\n\t")
		self.open = True

	def terminate(self, instruction):
		"""Close the current block exactly once, including for native terminators."""
		if not self.open:
			# A second terminator would start an unintended anonymous LLVM block.
			raise ValueError("terminator after closed block")
		self.body.append(instruction)
		self.open = False

	def branch(self, label):
		"""Emit an unconditional edge to an already reserved target."""
		# A compact body can end immediately after the final operand.
		self.terminate(b"\n\tbr label %" + label)

	def owner_destination(self, text, parts, equal, info, origin):
		"""Accept an inferred or matching typed fresh local for a transfer."""
		name = text[parts[0]]
		typed = equal == 3 and text[parts[1]] == b":"
		if (not re.fullmatch(rb"~\w+", name) or name in self.storage or
				text.startswith(_references) or not (equal == 1 or typed)):
			# A transfer cannot publish into an alias, SSA value or existing destination.
			raise ValueError(f"{origin} requires a fresh mutable local")
		if typed and self.types.get(text[parts[2]]).source != info.source:
			# Resolve aliases but keep distinct named records separate.
			raise ValueError(f"incompatible {origin} destination type")

	def bind_owner(self, name, info, value):
		"""Initialize and register only after the producer has succeeded."""
		slot = self.allocate(info)
		self.body.append(self.store(slot, value))
		self.storage[name] = slot
		self.owners.add(name)

	def move_local(self, text, parts, equal):
		"""Transfer a whole concrete owner without requiring an inert representation."""
		source = text[parts[-1]]
		if len(parts) != equal + 3 or source not in self.owners:
			# A reference to the same object does not own its cleanup.
			raise ValueError("&move requires a whole owning local")
		info = self.storage[source][0]
		self.owner_destination(text, parts, equal, info, "&move")
		self.bind_owner(text[parts[0]], info, self.load(self.storage[source]))

	def return_owner(self, text, parts):
		"""Permit only a whole local move into the declared result type."""
		source = text[parts[-1]]
		if (len(parts) != 3 or text[parts[1]] != b"&move" or source not in self.owners or
				self.storage[source][0].source != self.result.source):
			# A copy cannot satisfy the result contract.
			raise ValueError("owning return requires &move of a matching owner")
		return self.load(self.storage[source])

	def defer(self, site, when=None):
		"""Capture the current slots and SSA types for a reached cleanup."""
		if self.native_edge:
			# A preceding branch could skip the registration.
			raise ValueError("native branch across &defer")
		self.deferred.append((when, site, self.storage.copy(), self.ssa.copy()))

	def cleanup(self, mark=0, outcome=b"success"):
		"""Replay a suffix without consuming registrations needed by sibling paths."""
		if len(self.deferred) == mark:
			# Most exits have no cleanup work.
			return
		storage, ssa = self.storage, self.ssa
		for when, site, bindings, types in reversed(self.deferred[mark:]):
			# Skip the entire call, including any receiver and argument effects.
			if when and when != outcome:
				# Sibling exits can still select this registration.
				continue
			# Restore addresses and annotations, leaving loads and index effects until now.
			self.storage, self.ssa = bindings, types.copy()
			self.body.append(b"\n\t")
			self.call(site, standalone=True)
			self.body.append(b"\n\t")
		self.storage, self.ssa = storage, ssa

	def boolean_return(self, value):
		"""Select cleanup on the saved bit, before a deferred call can mutate its source."""
		if value in (b"true", b"1", b"-1", b"false", b"0", b"zeroinitializer"):
			# Known outcomes need no control-flow split.
			self.cleanup(outcome=b"success" if value in (b"true", b"1", b"-1") else b"failure")
			self.terminate(b"ret i1 " + value)
			return
		yes, no = self.label(), self.label()
		self.terminate(b"br i1 " + value + b", label %" + yes + b", label %" + no)
		self.continue_try(yes, no)
		self.cleanup()
		self.terminate(b"ret i1 true")

	def continue_try(self, resume, failure):
		"""Terminate the failure edge before resuming the original lexical scope."""
		self.begin(failure)
		self.cleanup(outcome=b"failure")
		self.terminate(b"ret i1 false")
		self.begin(resume)

	def condition(self, text, yes, no, guard=False):
		"""Evaluate the complete condition in its block, swapping edges for negation."""
		if not guard and text.startswith((b"%", b"~")) and b"=" in text:
			# An optional binding consumes a whole call, including its receiver.
			parts = pieces(text, 0, len(text))
			if len(parts) > 2 and text[parts[1]] == b"=":
				# Neither an ordinary predicate nor a payload can stand in for status.
				site = bare_call(text[parts[2].start:])
				if not site:
					raise ValueError("expected an optional call")
				status, slot, owned = self.call(site, bind=text[parts[0]])
				self.terminate(b"br i1 " + status + b", label %" + yes + b", label %" + no)
				if slot is None and not owned:
					# A direct borrowed register needs neither a load nor an owner.
					return None
				return text[parts[0]], slot
		site = bare_call(text) if guard else None
		if guard and self.outcome == b"?" and not site:
			# A false boolean cannot be propagated as absence.
			raise ValueError("expected an optional call")
		if text.startswith(b"!"):
			# Negation changes control flow without computing an extra SSA value.
			yes, no = no, yes
			text = text[1:].lstrip()
		value = self.call(site, guard=True) if site else self.materialize(text)
		self.terminate(b"br i1 " + value + b", label %" + yes + b", label %" + no)

	def scope(self, text, group, loop=None, binding=None):
		"""Expand one lexical body with its own mutable binding lifetime."""
		mark = len(self.storage)
		if binding:
			# Publish only inside the present arm, after taking the lexical mark.
			name, slot = binding
			if slot is None:
				# Only the present arm can discharge the direct handle.
				self.owners.add(name)
			elif name.startswith(b"%"):
				# An SSA binding snapshots the payload exactly once.
				self.load(slot, name)
				self.body.append(b"\n\t")
			elif name in self.storage:
				# Reusing a live name would hide its original storage.
				raise ValueError(f"duplicate local {name!r}")
			else:
				# The call already supplied independent writable storage.
				self.storage[name] = slot
		pending = len(self.deferred)
		self.blocks.append((loop, pending))
		cursor = group.start + 1
		for span in spans(text, cursor, group.stop - 1):
			# Preserve comments between nested statements, even after a terminator.
			self.body.append(text[cursor:span.start])
			self.lower(text[span])
			cursor = span.stop
		self.body.append(text[cursor:group.stop - 1])
		self.blocks.pop()
		if self.open:
			# Explicit exits have already unwound through their destination.
			self.cleanup(pending)
		del self.deferred[pending:]
		if binding and binding[1] is None:
			# A register has no storage entry to pop below.
			self.owners.discard(binding[0])
		while len(self.storage) > mark:
			# Active names are unique, so later insertions belong to this scope.
			name, _ = self.storage.popitem()
			self.owners.discard(name)

	def conditional(self, text, parts):
		"""Route falling arms to one end, keeping pending false edges separate."""
		if not text[parts[-1]].startswith(b"{"):
			# A trailing test without a body must not silently lose its false edge.
			raise ValueError("missing conditional body")
		end = self.label()
		needs_end = False
		start = 0
		for i, part in enumerate(parts):
			# A structural brace group ends the statement or precedes the next arm.
			last = i == len(parts) - 1
			if text[part.start:part.start + 1] != b"{" or (
					not last and text[parts[i + 1]] != b"&else"):
				# Aggregate operands can also contain braces at condition depth.
				continue
			binding = None
			if text[parts[start]] == b"&else" and text[parts[start + 1]] == b"&if":
				# Keep the next test on the pending false edge of this chain.
				start += 1
			if text[parts[start]] == b"&else":
				# Bootstrap supports only a final, unconditional alternate.
				if not last or i != start + 1:
					raise ValueError("expected a final &else block or &else &if condition")
			else:
				# Never use the opener as the first operand of a missing test.
				if i == start + 1:
					raise ValueError("missing conditional test")
				# Only a final test without an else can branch directly to the end.
				yes = self.label()
				if last:
					# Even a terminating true arm leaves this false continuation.
					no = end
					needs_end = True
				else:
					# A failed test enters the next condition or final else.
					no = self.label()
				binding = self.condition(text[parts[start + 1].start:parts[i - 1].stop], yes, no)
				self.begin(yes)
			self.scope(text, part, binding=binding)
			if self.open:
				# Only an arm with fallthrough contributes a merge edge.
				self.branch(end)
				needs_end = True
			if not last:
				# Reopen the prior test's false target before evaluating another arm.
				self.begin(no)
				start = i + 1
		if needs_end:
			# Omit the merge entirely when every arm terminates.
			self.begin(end)

	def lower(self, text):
		"""Dispatch structural statements while leaving ordinary LLVM to the operand pass."""
		parts = pieces(text, 0, len(text))
		op = text[parts[0]]
		if len(parts) > 1 and text[parts[1]] == b":" and not op.startswith((b"%", b"~")):
			# A native label may introduce an incoming edge from outside this scope.
			if self.deferred:
				# Structured continuations use begin() and keep their cleanup marks.
				raise ValueError("native label with pending &defer")
			self.open = True
		if not self.open:
			# No source statement may follow a closed region without a continuation.
			raise ValueError(f"statement after terminator: {text!r}")
		# An invoke or callbr may have a named result before the opcode.
		edge = text[parts[2]] if len(parts) > 2 and text[parts[1]] == b"=" else op
		if edge in (b"br", b"switch", b"indirectbr", b"invoke", b"callbr", b"catchswitch", b"catchret", b"cleanupret"):
			# Leave cross-region validation to the native compiler.
			self.native_edge = True
		if self.deferred and (self.native_edge or op in (b"ret", b"resume", b"unreachable")):
			# Native exits cannot silently bypass a reached cleanup.
			raise ValueError("native transfer with pending &defer")
		# Other parenthesized values remain ordinary success operands.
		selector = None
		if op == b"&ret" and len(parts) > 1 and text[parts[1]].startswith(b"("):
			# Only the first balanced group can select the return outcome.
			inner = pieces(text, parts[1].start + 1, parts[1].stop - 1)
			if len(inner) == 1:
				# Comments and newlines around the sole keyword are trivia.
				selector = text[inner[0]]
		if op == b"&defer":
			# Retain the call syntax without materializing any operand.
			when = None
			start = parts[0].stop
			if len(parts) > 1 and text[parts[1]].startswith(b"("):
				# Keep the selector separate from the direct or receiver call.
				when = text[parts[1]][1:-1].strip()
				if when not in (b"success", b"failure"):
					# A typo must never become an unconditional action.
					raise ValueError("invalid &defer filter")
				if not self.outcome and self.result.llvm != b"i1":
					# Ordinary nonboolean functions provide no outcome bit.
					raise ValueError("conditional &defer requires i1 or a status result")
				start = parts[1].stop
			site = bare_call(text[start:].strip())
			if not site:
				# Blocks and control transfers cannot be replayed as ordinary calls.
				raise ValueError("expected a direct or receiver call after &defer")
			self.defer(site, when)
		elif op == b"&fail":
			# Retired returns must not reach LLVM as raw instructions.
			raise ValueError("removed &fail directive: use &ret(failure)")
		elif op == b"&none":
			# Absence now uses the same return operation as failure.
			raise ValueError("removed &none directive: use &ret(none)")
		elif op == b"&release":
			# Diagnose the retired spelling before raw instruction emission.
			raise ValueError("removed &release directive: use &disown after manual cleanup or publication")
		elif op == b"&disown":
			# Native checking proves availability and validates the control-flow join.
			if len(parts) < 2 or text[parts[1]] not in self.owners:
				raise ValueError("expected a whole owner after &disown")
			if len(parts) > 2:
				# Translate the last store with ordinary assignment rules.
				if len(parts) < 4 or text[parts[2]] != b"=":
					raise ValueError("expected &disown ~owner = value")
				rhs = text[parts[3].start:]
				self.body.append(self.assign(self.storage[text[parts[1]]], rhs, try_site(rhs)))
		elif op == b"&owned":
			# A marked call goes through the same single acquisition as an inferred one.
			words = [text[part] for part in parts]
			if len(words) >= 4 and words[1].startswith(b"~") and words[-1].startswith(b"(") and b"=" in words:
				self.body.append(self.statement(text, parts[1:], explicit=True))
				return
			# Leave the entire annotation, including grouped pointer elements, to statement().
			if (len(words) < 6 or not re.fullmatch(rb"~\w+", words[1]) or words[2] != b":" or
					words[-2:] != [b"=", b"zeroinitializer"] or b"=" in words[3:-2]):
				raise ValueError("expected &owned ~name: %Type = zeroinitializer")
			name = words[1]
			if name in self.storage:
				# Rebinding could overwrite a pending cleanup's receiver.
				raise ValueError(f"duplicate local {name!r}")
			self.body.append(self.statement(text, parts[1:]))
			self.owners.add(name)
		elif op == b"&scope":
			# A lexical body has no condition or alternative.
			if len(parts) != 2 or not text[parts[1]].startswith(b"{"):
				raise ValueError("expected &scope { ... }")
			# Leave loop exits targeting the enclosing loop's cleanup mark.
			self.scope(text, parts[1])
		elif op == b"&if":
			# All arms share the same logical statement.
			self.conditional(text, parts)
		elif op == b"&try":
			# Test once and preserve the surrounding scope and loop targets on success.
			resume, failure = self.label(), self.label()
			if len(parts) < 2 or not (self.outcome or self.result.llvm == b"i1"):
				# Failure must have a valid physical status result.
				raise ValueError("invalid &try guard")
			self.condition(text[parts[1].start:], resume, failure, guard=True)
			self.continue_try(resume, failure)
		elif op == b"&while":
			# The back edge must rerun every load and nested instruction of the test.
			header, body, exit_label = self.label(), self.label(), self.label()
			self.branch(header)
			self.begin(header)
			binding = self.condition(text[parts[1].start:parts[-2].stop], body, exit_label)
			self.begin(body)
			self.scope(text, parts[-1], {b"&continue": header, b"&break": exit_label}, binding)
			if self.open:
				# A break, continue or return already closed this path.
				self.branch(header)
			self.begin(exit_label)
		elif op in (b"&break", b"&continue"):
			# Conditional arms do not hide the nearest enclosing loop.
			for loop, pending in reversed(self.blocks):
				# Only loop frames own break and continue targets.
				if loop:
					# Stop at the innermost matching frame.
					self.cleanup(pending)
					self.branch(loop[op])
					break
			else:
				# A loop transfer must never disappear outside a loop.
				raise ValueError(f"{op!r} outside loop")
		elif selector in (b"failure", b"none"):
			# Failure never writes into the caller's payload storage.
			if self.outcome != (b"?" if selector == b"none" else b"!") or len(parts) != 2:
				# Ordinary functions and payload operands cannot use this exit.
				raise ValueError(f"invalid &ret({selector.decode()})")
			self.cleanup(outcome=b"failure")
			self.terminate(b"ret i1 false")
		elif op == b"&ret" and self.outcome:
			# Return propagation always stages its own payload before committing.
			rhs = text[parts[1].start:] if len(parts) > 1 else b""
			attempt = try_site(rhs)
			if self.owned:
				# Move before cleanup and commit through the usual hidden output.
				value = self.return_owner(text, parts)
			elif attempt:
				# Both void and value producers check status before this return.
				value = self.call(attempt, expected=self.result, standalone=self.result.llvm == b"void", propagate=True, returning=True)
			elif bool(rhs) != (self.result.llvm != b"void"):
				# A successful value must be initialized and void has no payload.
				raise ValueError("invalid result operand")
			elif rhs:
				# Ordinary payloads have no additional status to unwrap.
				value = self.materialize(rhs, expected=self.result, returning=True)
			self.cleanup()
			if self.result.llvm != b"void":
				# Successful false is stored as data before returning true status.
				self.body.append(self.store((self.result, b"%xllc.out.0"), value) + b"\n\t")
			self.terminate(b"ret i1 true")
		elif op == b"&ret":
			# Use the declared return type, including erased pointer annotations.
			line = b"ret " + self.result.llvm
			if self.owned:
				# Capture the same physical value as an ordinary by-value return.
				line += b" " + self.return_owner(text, parts)
			elif len(parts) > 1:
				# A void return needs no operand or temporary.
				boolean = self.result.llvm == b"i1"
				value = self.materialize(text[parts[1].start:], expected=self.result, returning=boolean)
				if boolean and any(entry[0] for entry in self.deferred):
					# Split only while a conditional registration is active.
					return self.boolean_return(value)
				line += b" " + value
			self.cleanup()
			self.terminate(line)
		elif op in (b"ret", b"unreachable", b"br"):
			# Native terminators close their block after operand expansion.
			if self.owned and op == b"ret":
				# A raw return cannot prove the transfer of an owner.
				raise ValueError("raw return in owning function")
			if self.outcome and op == b"ret":
				# Raw returns would bypass payload publication.
				raise ValueError("raw return in status function")
			self.terminate(self.operands(text))
		elif op.startswith(b"~") and (writes := relative_writes(text, parts)):
			# Publish the base only after its ordinary initializer has completed.
			self.body.append(self.statement(text[:parts[-2].stop], parts[:-1]))
			for path, rhs in writes:
				# Finish this store before resolving the next destination.
				self.body.append(b"\n\t")
				slot = self.resolve(path, relative_root=op)
				self.body.append(self.assign(slot, rhs, try_site(rhs)))
		else:
			# Ordinary statements can emit temporaries before the final line.
			self.body.append(self.statement(text, parts))

	def expand(self, source, body):
		"""Insert entry code after leading trivia and an optional explicit label."""
		start, end = body.start + 1, body.stop - 1
		first = next(spans(source, start, end), None)
		if first is not None:
			# Only entry can own a label before the prologue, possibly on the same line.
			parts = pieces(source, first.start, first.stop)
			if len(parts) > 1 and source[parts[1]] == b":" and not source[parts[0]].startswith((b"%", b"~")):
				# A colon after a local name instead belongs to its type annotation.
				start = parts[1].stop
		cursor = None
		for span in spans(source, start, end):
			# Keep the entire opening region ahead of the generated entry instructions.
			if cursor is None:
				# Leading comments belong to the header, even without an explicit label.
				header = source[body.start:span.start]
			else:
				# Preserve comments and whitespace between source statements.
				self.body.append(source[cursor:span.start])
			self.lower(source[span])
			cursor = span.stop
		if cursor is None:
			# Preserve empty bodies for LLVM to diagnose.
			return source[body]
		if self.open and self.deferred:
			# The function body needs an explicit structured exit.
			raise ValueError("missing &ret with pending &defer")
		entry = self.allocations + self.initializers
		entry.append(b"".join(self.body))
		return header + b"\n\t".join(entry) + source[cursor:body.stop]


def expand(source):
	"""Emit layouts before use while preserving raw gaps and value order."""
	output = []
	cursor = 0
	literals = []
	source = substitute_symbols(source)
	types = Types()
	items, fields, calls = collect(source, types)
	needs_memmove = False
	layouts = []
	anchor = None
	for item in items:
		# Leave trivia and unrelated module text in the gap before each header.
		output.append(source[cursor:item["full"].start])
		kind = item["kind"]
		if fields and anchor is None and kind in (b"global", b"define", b"declare"):
			# Leave the LLVM preamble and any earlier layouts in place.
			anchor = len(output)
		if kind == b"global":
			# Global initializers allow only constant substitutions.
			output.append(constants(source[item["full"]], literals, types))
		else:
			# Native type definitions keep their exact spelling.
			text = source[item["full"]] if kind == b"type" else item["lowered"]
			if anchor is not None and kind in (b"type", b"&struct"):
				# Keep native aliases ahead of the managed records that use them.
				layouts.append(text)
			else:
				# All other declarations retain their original order.
				output.append(text)
		if kind == b"define":
			# Function-local bindings and name counters reset for each body.
			function = Function(item, fields, calls, literals, types)
			output.append(function.expand(source, item["body"]))
			needs_memmove |= function.needs_memmove
		cursor = item["full"].stop
	output.append(source[cursor:])
	if layouts:
		# Insert once before the first potential layout use, preserving type order.
		output.insert(anchor, b"\n".join(layouts) + b"\n")
	if needs_memmove and not any(map(is_memmove, calls)):
		# Share one overlap-safe intrinsic declaration across all generic bodies.
		output.append(b"\ndeclare void " + _memmove + b"(ptr, ptr, i64, i1 immarg)\n")
	if literals:
		# Separate appended globals even when a final source comment has no newline.
		output.append(b"\n")
		output.extend(literals)
	return b"".join(output)


if sys.platform == "darwin":
	# pathlib retains the requested case here. Use the same allocating realpath
	# as the native walker so case aliases collapse and hard links stay distinct.
	import ctypes

	_libc = ctypes.CDLL(None, use_errno=True)
	_libc.realpath.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
	_libc.realpath.restype = ctypes.c_void_p
	_libc.free.argtypes = [ctypes.c_void_p]
	_libc.free.restype = None


def canonical_path(requested):
	"""Resolve each active spelling before include-once lookup and path publication."""
	if sys.platform != "darwin":
		# Linux uses ordinary case-sensitive realpath resolution.
		try:
			return Path(requested).resolve(strict=True)
		except RuntimeError as error:
			# Python before 3.13 reports symlink loops outside the OSError hierarchy.
			raise OSError(f"cannot resolve {requested}: {error}") from error
	address = _libc.realpath(os.fsencode(requested), None)
	if not address:
		# Preserve the failed path and errno for the enclosing directive.
		error = ctypes.get_errno()
		raise OSError(error, os.strerror(error), requested)
	try:
		# Copy the spelling into Python storage before releasing libc's allocation.
		return Path(os.fsdecode(ctypes.string_at(address)))
	finally:
		# Even decoding failures must release the result of realpath.
		_libc.free(address)


# Match literal slice and zero-terminated requests outside comments and quoted tokens.
_embed = re.compile(rb'&embed[ \t]+([sz]?)"([^"\r\n\x00]+)"|' + _atom.pattern)


def embed_bytes(source, parent, dependencies):
	"""Lower bootstrap file operands to ordinary escaped slice or pointer literals."""
	def replace(match):
		"""Retain every unrelated token and load relative to the containing file."""
		if match[1] is None:
			# The shared scanner consumes quoted text and comments as whole tokens.
			return match[0]
		child = match[2].decode("utf-8")
		if os.path.isabs(child):
			# Absolute paths cannot be relocated with the source tree.
			raise ValueError(f"{parent}: expected relative embed path: {child}")
		requested = os.path.join(parent.parent, child)
		path = canonical_path(requested)
		if dependencies is not None:
			# Record binary assets without adding them to the include-once set.
			remember(dependencies, requested, str(path), False)
		# Spell both representations explicitly so file requests ignore inline defaults.
		prefix = b'&z"' if match[1] == b"z" else b'&s"'
		return prefix + b"".join(b"\\%02X" % byte for byte in path.read_bytes()) + b'"'

	return _embed.sub(replace, source) if b"&embed" in source else source


# Match complete selection tokens before retaining any global spellings.
_selection = re.compile(rb'[@%](?:"[^"]*"|[-a-zA-Z_.$][-\w.$]*|[0-9]+)|&[A-Z]\w*(?:::[A-Z]\w*|(?:\.[A-Z]\w*)*)')


_root_name = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")


class ModuleRoots:
	"""Separate named and unnamed directories from the successful request cache."""

	def __init__(self, arguments, dependencies):
		"""Keep the first spelling of each canonical mapping for Make."""
		self.dependencies = dependencies
		self.cache = {}
		self.roots = {}
		for item in arguments:
			# Only a simple ASCII prefix reserves '=' for a mapping.
			item = os.fspath(item)
			name, separator, directory = item.partition("=")
			if not separator or not _root_name.fullmatch(name):
				# Explicit paths such as ./a=b are ordinary unnamed directories.
				name, directory = "", item
			if not directory:
				# Do not implicitly select the working directory.
				raise ValueError(f"expected directory for -I {item}")
			path = canonical_path(directory)
			if not path.is_dir():
				# Single-file registrations no longer exist.
				raise ValueError(f"expected directory for -I {item}")
			group = self.roots.setdefault(name, {})
			if name and group and path not in group:
				# Named requests must have exactly one base.
				raise ValueError(f"conflicting source root {name}: {next(iter(group))} and {path}")
			group.setdefault(path, directory)

	def miss(self, requested, site):
		"""Only ordinary missing components can be tracked by watching their parent."""
		current = requested
		while True:
			# A dangling target can appear without changing the link's directory.
			if os.path.islink(current):
				raise ValueError(f"{site}: dangling module symlink at {current}")
			current = os.path.dirname(current)
			try:
				path = canonical_path(current)
			except FileNotFoundError:
				# Check the next missing component before moving further up.
				continue
			if self.dependencies is not None:
				# Creating the next component will change this directory's mtime.
				remember(self.dependencies, current, str(path), False)
			return

	def resolve(self, key, path, offset, active=True):
		"""Probe every eligible directory and cache only a unique physical result."""
		if key in self.cache:
			# Validated names borrow the first successful snapshot.
			return self.cache[key] if active else None
		word = key.decode("utf-8")
		name, separator, child = word.partition(":")
		if not separator:
			# Only an absent colon selects the unnamed roots.
			name, child = "", word
		site = f"{path} at byte {offset}: <{word}>"
		if ((separator and not _root_name.fullmatch(name)) or not child
				or os.path.isabs(child) or any(c in child for c in '\x00\r\n"')):
			# An absolute suffix would discard the requested base.
			raise ValueError(f"{site}: expected a relative module path")
		if not active:
			# Inactive inline includes check syntax without requiring a root.
			return None
		if name not in self.roots:
			# A named request never falls back to unnamed paths.
			option = f"{name}=" if name else ""
			raise ValueError(f"{site}: unknown module root: use -I {option}directory")
		found = None
		attempts = []
		for directory in self.roots[name].values():
			# Append exactly once even when the authored name already has a suffix.
			requested = os.path.join(directory, child + ".xlls")
			attempts.append(requested)
			try:
				candidate = canonical_path(requested)
			except FileNotFoundError:
				# Only absence allows another root to satisfy this request.
				self.miss(requested, site)
				continue
			except OSError as error:
				# Report inaccessible paths separately from missing modules.
				raise ValueError(f"{site}: cannot access {requested}: {error}") from error
			if not stat.S_ISREG(candidate.stat().st_mode):
				# Never open a device, stream or directory as a module.
				raise ValueError(f"{site}: expected regular file: {requested}")
			if found is not None and found != candidate:
				# Distinct symlink spellings of one provider agree.
				raise ValueError(f"{site}: ambiguous module: {found} and {candidate}")
			found = candidate
			if self.dependencies is not None:
				# Keep aliases before suppressing repeated physical inputs.
				remember(self.dependencies, requested, str(candidate), False)
		if found is None:
			# Preserve the original expression and all attempted paths.
			raise ValueError(f"{site}: missing module: {', '.join(attempts)}")
		self.cache[key] = found
		return found


def import_file(source, first, last, path, roots):
	"""Resolve a brace import and retain selected globals for header substitution."""
	match = re.fullmatch(rb'&import[ \t]+(?:"([^"\r\n\x00]+)"|<([^>]+)>)[ \t]+', source[first.start:last.start])
	if not match or source[last.start:last.start + 1] != b"{":
		# Namespace imports remain outside the bootstrap subset.
		raise ValueError(f'{path}: expected an import with explicit braces at byte {first.start}: '
				'use &import <web/dom> { @name } or &import "file.xlls" { @name }')
	names = []
	for entry in spans(source, last.start + 1, last.stop - 1, b","):
		# Validate syntax even for names that require no rewriting.
		name = source[entry]
		if not _selection.fullmatch(name):
			# A rename or wildcard must never silently become include-once composition.
			raise ValueError(f"{path}: invalid import selection at byte {entry.start}")
		if name.startswith(b"@"):
			# Only global symbols can have a physical provider name.
			names.append(name)
	if match[1] is not None:
		# Quoted sources retain ordinary relative include-once composition.
		child = match[1].decode("utf-8")
		if os.path.isabs(child):
			# Joining an absolute child would discard the containing directory.
			raise ValueError(f"{path}: expected relative import path: {child}")
		return os.path.join(path.parent, child), names
	return roots.resolve(match[2], path, first.start), names


def apply_exports(text, aliases):
	"""Rewrite whole selected global tokens once, preserving sibling source boundaries."""
	if not aliases:
		# Most files require no second token scan.
		return text

	def replace(match):
		"""The shared scanner keeps quoted strings and comments opaque."""
		return aliases.get(match[0], match[0])

	return _atom.sub(replace, text)


# Only horizontal whitespace may separate a selector from its operand.
_guard = re.compile(rb'&cfg[ \t]*\([ \t]*(?:test|(os|arch|pointer_width|target)[ \t]*=[ \t]*"([a-zA-Z0-9_][a-zA-Z0-9_.+-]*)")[ \t]*\)[ \t]*')
_selectors = {"os": ("darwin", "linux", "unknown"), "arch": ("aarch64", "x86_64", "wasm32"),
	"pointer_width": ("32", "64")}
_machine = os.uname().machine
_native_arch = "aarch64" if _machine == "arm64" else _machine


def guard_active(match, host):
	"""Bootstrap builds only the native compiler, including its profile constants."""
	if match[1] is None:
		# Bootstrap never selects a test root.
		return False
	key, value = (part.decode() for part in match.groups())
	if key == "target":
		# Implicit native has no explicit triple, even on a matching host.
		return False
	return value == {"os": host, "arch": _native_arch, "pointer_width": "64"}[key]


def module_ranges(source, path, host):
	"""Select active statements before resolving any source requests."""
	if b"&cfg" in source or b"&test" in source:
		return selected_ranges(source, path, host)
	return [(0, len(source))]


def selected_ranges(source, path, host, start=0, end=None, depth=0):
	"""Yield original module ranges, retaining active trivia for inventory generation."""
	if end is None:
		# The initial call covers the complete physical source.
		end = len(source)
	cursor = start
	for first, last in boundaries(source, start, end, b"\n", structural=True):
		if source[first] == b"&test":
			# The structural pass has already checked delimiters in the body.
			if source[last.start] != ord("{") or not re.fullmatch(rb'[ \t]*"[^"]*"[ \t]*', source[first.stop:last.start]):
				raise ValueError(f"{path}: invalid test at byte {first.start}")
			yield cursor, first.start
			cursor = last.stop
			continue
		# Inline includes retain their separate path validation in the loader.
		if source[first] != b"&cfg":
			# Ordinary statements remain part of the current contiguous range.
			continue
		match = _guard.match(source, first.start, last.stop)
		if (not match or host not in ("darwin", "linux")
				or (match[1] not in (None, b"target") and match[2].decode() not in _selectors[match[1].decode()])):
			# Reject unknown values even when the selector would be inactive.
			raise ValueError(f"{path}: invalid include guard at byte {first.start}")
		if source.startswith(b"&include", match.end()):
			# Preserve the complete inline directive, including its selector.
			continue
		if match.end() != last.start or source[last.start] != ord("{"):
			# Exactly one balanced block must follow the selector.
			raise ValueError(f"{path}: invalid include guard at byte {first.start}")
		if depth >= 64:
			# Bound recursive selection independently of the iterative delimiter stack.
			raise ValueError(f"{path}: guard nesting limit at byte {first.start}")
		yield cursor, first.start
		if guard_active(match, host):
			# The outer scan already balanced even the bytes we skip.
			yield from selected_ranges(source, path, host, last.start + 1, last.stop - 1, depth + 1)
		cursor = last.stop
	yield cursor, end


def share_opaque(source, path, providers):
	"""Suppress only repeated public native opaque layouts in composed source gaps."""
	if b"opaque" not in source:
		# Most fragments contain no potential declarations.
		return source
	output = []
	cursor = 0
	pending = None
	for first, last in boundaries(source, 0, len(source), b"\n"):
		if pending is not None and source[first] in (b"=", b"type", b"opaque"):
			# A native type prefix may continue across blank lines and comments.
			first = pending
		pending = None
		name = source[first]
		if not name.startswith(b"%"):
			# Directives, linkage modifiers and balanced bodies cannot introduce a public handle.
			continue
		if first == last or source[last] in (b"=", b"type"):
			# Recheck the entire prefix before accepting a later opaque token.
			pending = first
			continue
		if source[last] != b"opaque":
			# Concrete layouts stay in the stream for normal LLVM validation.
			continue
		parts = pieces(source, first.start, last.stop)
		if [source[part] for part in parts[1:]] != [b"=", b"type", b"opaque"]:
			# Do not infer identity from a suffix or a managed type.
			continue
		if name.startswith(b'%"'):
			# Quoted LLVM names share the decoded key, including quoted digits.
			key = decode_bytes(name[2:-1])
		elif re.fullmatch(rb"%[-a-zA-Z$._][-a-zA-Z$._0-9]*", name):
			# Unquoted numeric slots belong to LLVM's numbering.
			key = name[1:]
		else:
			# Leave malformed spellings to the assembler.
			continue
		if not key:
			# An anonymous type has no public identity.
			continue
		files = providers.setdefault(key, set())
		if path in files:
			# A prior provider must not hide a second declaration in this physical file.
			raise ValueError(f"{path}: duplicate opaque type {name!r}")
		if files:
			# Keep comments and line boundaries, including trivia after the equals sign.
			for part in parts:
				output.append(source[cursor:part.start])
				cursor = part.stop
		files.add(path)
	return b"".join(output) + source[cursor:]


def include_file(source, first, last, path, host, roots):
	"""Validate a physical include line and return only active relative requests."""
	line = source[first.start:last.stop]
	active = True
	if source[first] == b"&cfg":
		# Block selection already checked this inline selector and host.
		guard = _guard.match(line)
		active = guard_active(guard, host)
		line = line[guard.end():]
	match = re.fullmatch(rb'&include[ \t]*(?:"([^"\r\n\x00]+)"|<([^>\r\n]+)>)', line)
	if not match:
		# Reject trailing text instead of silently consuming it.
		raise ValueError(f"{path}: invalid include at byte {first.start}")
	if match[2] is not None:
		# The same module cache serves imports and includes.
		return roots.resolve(match[2], path, first.start, active)
	child = match[1].decode("utf-8")
	if os.path.isabs(child):
		# Includes remain relative to the containing file.
		raise ValueError(f"{path}: expected relative include path: {child}")
	return os.path.join(path.parent, child) if active else None


def read_module(root, dependencies=None, *, host=sys.platform, directories=()):
	"""Compose each file once and defer local substitutions until all imports are known."""
	seen = {}
	output = []

	roots = ModuleRoots(directories, dependencies)

	def visit(requested):
		"""Compose a resolved module or an ordinary physical request once."""
		path = requested
		if not isinstance(requested, Path):
			# Angle lookup already recorded every matching and missing spelling.
			path = canonical_path(requested)
			if dependencies is not None:
				remember(dependencies, requested, str(path), False)
		if path in seen:
			# Marking before descent makes cycles equivalent to duplicate imports.
			return seen[path]
		exports = seen[path] = {}
		aliases = {}
		source = path.read_bytes()
		if not any(token in source for token in (b"&include", b"&cfg", b"&test", b"&import", b"&alias")):
			# Ordinary modules need no extra scanner pass.
			output.append((embed_bytes(source, path, dependencies), aliases, path))
			return exports
		ranges = module_ranges(source, path, host)
		for start, end in ranges:
			# Only selected bytes can contribute paths or symbols.
			expand(source, path, start, end, aliases, exports)
		return exports

	def expand(source, path, start, end, aliases, exports):
		"""Process a contiguous module range with absolute directive offsets."""
		cursor = start
		for first, last in boundaries(source, start, end, b"\n"):
			# Balanced function bodies, comments and quoted text stay opaque.
			if source[first].startswith(b"@") and b"&alias" in source[first.stop:last.stop]:
				# LLVM aliases and initializer strings retain their ordinary meaning.
				parts = [source[p] for p in pieces(source, first.stop, last.stop)]
				# Only the managed assignment consumes this whole statement.
				if parts[:2] == [b"=", b"&alias"]:
					# Keep both names available in the defining source and to importers.
					public = source[first]
					if len(parts) != 3 or not parts[2].startswith(b"@") or not _selection.fullmatch(parts[2]):
						# Controlled aliases have exactly one global target.
						raise ValueError(f"{path}: invalid function alias at byte {first.start}")
					if exports.setdefault(public, parts[2]) != parts[2] or aliases.setdefault(public, parts[2]) != parts[2]:
						# An additional spelling cannot redirect an earlier binding.
						raise ValueError(f"{path}: conflicting function alias for {public!r}")
					output.append((embed_bytes(source[cursor:first.start], path, dependencies), aliases, path))
					cursor = last.stop
					continue
			if source[first] not in (b"&include", b"&cfg", b"&import"):
				# Keep unrelated module text in the gap before the next directive.
				continue
			output.append((embed_bytes(source[cursor:first.start], path, dependencies), aliases, path))
			cursor = last.stop
			directive = "import" if source[first] == b"&import" else "include"
			if directive == "import":
				# Keep selections local even if a sibling visited this header first.
				requested, names = import_file(source, first, last, path, roots)
			else:
				# An inactive inline include contributes no path.
				requested = include_file(source, first, last, path, host, roots)
				if requested is None:
					continue
				names = ()
			# Compose the selected source once across repeated requests.
			try:
				provider = visit(requested)
			except OSError as error:
				# Attribute the first unreadable dependency to its parent directive.
				raise ValueError(f"{path}: {directive} at byte {first.start}: {error}") from error
			if directive == "include":
				# Included aliases are public, while selected imports stay file-local.
				for name, physical in provider.items():
					# Never silently override an alias from a previous include.
					if exports.setdefault(name, physical) != physical:
						# Two included sources must agree on every common alias.
						raise ValueError(f"{path}: conflicting function alias for {name!r}")
				names = provider
			for name in names:
				# Unmapped selections already use their physical spelling.
				physical = provider.get(name, name)
				if aliases.setdefault(name, physical) != physical:
					# Two headers cannot give one caller contradictory rewrites.
					raise ValueError(f"{path}: conflicting imports for {name!r}")
		# Retain the directive's newline even if the child ends in a comment.
		output.append((embed_bytes(source[cursor:end], path, dependencies), aliases, path))

	requested = os.fspath(root)
	path = canonical_path(requested)
	if dependencies is not None:
		# The root remains mandatory before the ordered source dependencies.
		remember(dependencies, requested, str(path), True)
	visit(requested)
	providers = {}
	result = []
	for text, aliases, path in output:
		if len(seen) > 1:
			# A canonical path can contribute several fragments around nested imports.
			text = share_opaque(text, path, providers)
		result.append(apply_exports(text, aliases))
	return b"".join(result)


def remember(paths, requested, canonical, root):
	"""Mirror native visit order, retaining distinct symlink spellings before deduplication."""
	path = Path(requested)
	# Inspect the actual path prefixes. Collapsing .. after a link can change its parent.
	link = requested != canonical and any(part.is_symlink() for part in (path, *path.parents))
	if root and link:
		# The requested root stays mandatory even after its original referent disappears.
		paths[requested] = None
	paths[canonical] = None
	if link and not root:
		# Repeated imports may still contribute a new link spelling.
		paths[requested] = None


def make_word(word, target=False):
	"""Encode the GNU Make 3.81 subset shared with the native depfile writer."""
	if (not word or word.startswith("~") or word.endswith((" ", "&"))
			or re.search(r"[\x00-\x1f\\:;|=*?\[\]()]", word)):
		# Ambiguous syntax must not replace an earlier valid dependency graph.
		raise ValueError(f"invalid_depfile_name: cannot encode Make filename {word!r}")
	escaped = word.replace("$", "$$").replace(" ", "\\ ").replace("#", "\\#")
	return escaped.replace("%", "\\%") if target else escaped


def make_rule(output, paths):
	"""Keep the first prerequisite mandatory and allow stale later dependencies to vanish."""
	words = list(paths)
	rule = make_word(output, True) + ": " + " ".join(map(make_word, words)) + "\n"
	return os.fsencode(rule + "".join(make_word(path, True) + ":\n" for path in words[1:]))


def entries(name):
	"""Resolve actual parents but retain every link in a possibly dangling leaf chain."""
	if os.path.basename(name) in ("", ".", ".."):
		# Path construction would erase an empty basename or trailing slash.
		raise ValueError(f"invalid destination: {name!r}")
	current = Path(name)
	seen = set()
	while True:
		# Resolve directory links before comparing entry names on the destination volume.
		current = current.parent.resolve(strict=True) / current.name
		if current in seen:
			# Do not follow a loop or replace one of its members.
			raise ValueError(f"cyclic destination: {name!r}")
		seen.add(current)
		if not current.is_symlink():
			# Keep the missing final referent for comparisons with the other destination.
			return seen
		current = current.parent / os.readlink(current)


def check_destinations(output, depfile, paths):
	"""Protect input snapshots, redirected streams and both sides of dangling aliases."""
	left = entries(output)
	right = entries(depfile) if depfile is not None else ()
	for path in (Path(name) for name in (output, depfile) if name is not None):
		# A final rename can replace a directory link used by the source tree.
		if path.is_symlink() and path.is_dir():
			raise ValueError(f"directory symlink destination: {path}")
		if path.exists():
			# Compare existing files by device and inode, including hard link aliases.
			info = path.stat()
			if (not stat.S_ISREG(info.st_mode) and not stat.S_ISDIR(info.st_mode)
					or any(os.path.samestat(info, os.stat(source)) for source in paths)):
				# Refuse to replace a device, stream or input even after successful assembly.
				raise ValueError(f"protected destination: {path}")
			for fd in (1, 2):
				# A closed standard descriptor has no directory entry to protect.
				try:
					stream = os.fstat(fd)
				except OSError:
					continue
				if os.path.samestat(info, stream):
					# Keep redirected compiler output and diagnostics reachable.
					raise ValueError(f"redirected stream destination: {path}")
	for a in left:
		# A rename over any link can redirect the other output.
		for b in right:
			# Only entries under the same directory can share a missing basename.
			if not a.parent.samefile(b.parent):
				continue
			if a == b or (a.exists() and b.exists() and a.samefile(b)):
				# Existing paths can be checked directly.
				raise ValueError("bitcode and dependency destinations collide")
			if not a.exists() and not b.exists():
				# Delegate case and Unicode comparison to the filesystem without publishing.
				with tempfile.TemporaryDirectory(dir=a.parent, prefix=".xllc-") as directory:
					(Path(directory) / a.name).touch(exist_ok=False)
					if (Path(directory) / b.name).exists():
						# The two spellings name the same missing entry on this volume.
						raise ValueError("bitcode and dependency destinations collide")


def compile_bitcode(source):
	"""Compile native IR once and check the frontend identity before exposing its output."""
	# Clang would silently replace a foreign triple or layout with host defaults.
	# LLVM accepts NUL as whitespace. Skip comments, quoted names and literal bytes.
	for token in re.finditer(rb';[^\r\n]*|"[^"]*"|\btarget(?:[\s\x00]|;[^\r\n]*)+(?:triple|datalayout)\b', source):
		if token[0].startswith(b"target"):
			# Python has no target selection or layout override.
			raise ValueError("bootstrap build does not accept authored target directives")
	clang = os.environ.get("CLANG") or os.path.join(os.environ.get("LLVM_BIN", ""), "clang")
	result = subprocess.run([clang, "-x", "ir", "-", "-Xclang", "-v", "-O0", "-c", "-emit-llvm",
		"-Xclang", "-disable-llvm-passes", "-o", "-"], input=source, capture_output=True)
	# SDK warnings can precede the banner. Apple build numbers are independent of LLVM majors.
	banners = re.findall(rb"(?m)^clang -cc1 version (.*)$", result.stderr)
	banner = banners[0] if len(banners) == 1 else b""
	upstream = re.fullmatch(rb"(\d+)\.\d+\.\d+ based upon LLVM \1\.\d+\.\d+ default target \S+", banner)
	apple = re.fullmatch(rb"21\.0\.0 \(clang-2100\.4\.1\.1\) default target \S+", banner)
	if result.returncode:
		# Keep located parse failures and unlocated verifier diagnostics byte-for-byte.
		sys.stderr.buffer.write(result.stderr)
		sys.exit(result.returncode)
	if not (apple or upstream and int(upstream[1]) >= 21):
		# Never retry an unsupported tool or trust its partial output.
		sys.stderr.buffer.write(result.stderr)
		raise ValueError(f"unsupported or unidentified Clang: {clang} (need upstream 21+ or a verified Apple build)")
	if not result.stdout.startswith((b"BC\xc0\xde", b"\xde\xc0\x17\x0b")):
		# Accept raw bitcode and the Darwin wrapper, never an empty success.
		sys.stderr.buffer.write(result.stderr)
		raise ValueError(f"invalid bitcode from Clang: {clang}")
	return result.stdout


def publish(source, output, depfile, paths):
	"""Stage bitcode beside its destination and publish it after any dependency rule."""
	if output == "-" and depfile is None:
		# Wait for tool exit and validation before writing even the first byte.
		sys.stdout.buffer.write(compile_bitcode(source))
		sys.stdout.buffer.flush()
		return 0
	rule = make_rule(output, paths) if depfile is not None else None
	check_destinations(output, depfile, paths)
	bitcode = Path(output)
	with tempfile.TemporaryDirectory(dir=bitcode.parent.resolve(strict=True), prefix=".xllc-") as primary:
		pending = Path(primary) / "pending.bc"
		pending.write_bytes(compile_bitcode(source))
		if depfile is None:
			# Close the complete product before replacing an earlier direct build.
			pending.replace(bitcode)
		else:
			# A failed primary rename must restore the prior rule.
			publish_pair(pending, bitcode, Path(depfile), rule)
	return 0


def publish_pair(pending, bitcode, deps, rule):
	"""Commit the dependency rule first and roll it back if bitcode publication fails."""
	with tempfile.TemporaryDirectory(dir=deps.parent.resolve(strict=True), prefix=".xllc-") as auxiliary:
		staged = Path(auxiliary) / "pending.d"
		with staged.open("xb") as stream:
			# Flush before moving either prior entry.
			stream.write(rule)
			stream.flush()
			os.fsync(stream.fileno())
		backup = Path(auxiliary) / "previous"
		# A regular placeholder prevents accidentally moving an entire directory.
		backup.touch(exist_ok=False)
		try:
			deps.replace(backup)
		except FileNotFoundError:
			# The first build has no prior rule to restore.
			saved = False
		else:
			# Renaming preserves the previous rule's timestamp and contents.
			saved = True
		try:
			staged.replace(deps)
			pending.replace(bitcode)
		except OSError:
			# A failed primary rename must not leave newer dependencies beside stale output.
			if saved:
				# Invalidate the sidecar if restoration fails so Make cannot trust it.
				try:
					backup.replace(deps)
				except OSError:
					deps.unlink(missing_ok=True)
					raise
			else:
				# No rule was present before this invocation.
				deps.unlink(missing_ok=True)
			raise


def main(args):
	"""Compile one native module, leaving IR verification and diagnostics to Clang."""
	usage = "usage: xllc.py build input.xlls [-I [name=]directory]... -o output.bc [--depfile PATH]"
	depfile = None
	roots = []
	arguments = []
	i = 0
	while i < len(args):
		# A literal output filename may itself be --depfile.
		if args[i] == "-o":
			arguments.extend(args[i:i + 2])
			i += 2
		elif i and args[i].startswith("-I"):
			# Preserve encounter order for both joined and separate path arguments.
			path = args[i][2:]
			if not path:
				# A bare option needs one nonempty argument.
				i += 1
				if i == len(args) or not args[i]:
					sys.exit(usage)
				path = args[i]
			roots.append(path)
			i += 1
		elif args[i] == "--depfile" and i:
			# Accept exactly one sidecar path anywhere after the command.
			if depfile is not None or i + 1 == len(args):
				# Reject ambiguous or incomplete options before any file access.
				sys.exit(usage)
			depfile = args[i + 1]
			i += 2
		else:
			# Preserve the existing command and positional argument order.
			arguments.append(args[i])
			i += 1
	args = arguments
	if len(args) != 4 or args[0] != "build" or args[2] != "-o":
		# Reject other interfaces before opening either file.
		sys.exit(usage)

	try:
		# Protect every resolved source even without a depfile.
		paths = {}
		source = expand(read_module(args[1], paths, directories=roots))
		return publish(source, args[3], depfile, paths)
	except KeyError as error:
		# A missing field or SSA annotation prevents storage expansion.
		sys.exit(f"unknown field or annotation: {error}")
	except (OSError, ValueError) as error:
		# Report scanner offsets and I/O failures without a Python traceback.
		sys.exit(str(error))


if __name__ == "__main__":
	# Expose the compiler status to the calling build system.
	sys.exit(main(sys.argv[1:]))
