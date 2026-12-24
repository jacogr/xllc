# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Byte boundaries in the bootstrap scanner and selected compiler's native fixtures."""

import json
from pathlib import Path
import runpy
import subprocess
import sys

from runner.operations import binding_args, bootstrap_api, unique
from runner.plan import groups
from runner.support import build, compiler, llvm, run_example


def bootstrap_checks():
	"""Run index, list and type probes directly against the Python implementation."""
	return groups(scanner, scanner_lists, managed_types)


def selected_checks():
	"""Keep the native byte probes on the selected compiler with shared bindings."""
	return groups(native_json, native_diagnostic, native_scanner, shared=True, bindings=True)


def scanner():
	"""Check byte offsets internally without adding a compiler inspection command."""
	driver = runpy.run_path("bootstrap/xllc.py")
	prefix = "; π }\r\n".encode()
	fields = b"{ a: i32, b: [2 x i8], }"
	typedef = b"%Pair = ; {\n &struct " + fields
	gap = b'\n%Raw = type { i32 }\nmodule asm "a;{\nb}"\n'
	global_var = b'@msg = constant [2 x i8] c"}{"'
	prototype = b"declare void @put(\n i8, ptr,\n)"
	# The function passes its aggregate through while exercising quoted delimiters.
	header = b'define { i32, i8 } @"f;}"(\n { i32, i8 } %p, ; }\n) '
	# The body stays opaque even with nested braces and literal punctuation.
	body = b"""{ ; } ignored
	; Return the aggregate unchanged on either path.
	&if true {
		; Exercise a quoted delimiter inside a nested scope.
		@put('}', &z";{")
		&ret %p
	}
	; The fallthrough returns the same argument.
	&ret %p
}"""
	source = prefix + typedef + gap + global_var + b"\n" + prototype + b"\n" + header + body + b" ; tail"
	items = driver["index_module"](source)
	expected = [
		(b"&struct", typedef, fields),
		(b"type", b"%Raw = type { i32 }", None),
		(b"global", global_var, None),
		(b"declare", prototype, None),
		(b"define", header + body, body),
	]
	if len(items) != len(expected):
		# Only top-level interfaces and named type definitions enter the index.
		sys.exit(f"scanner: unexpected index {items}")
	for item, (kind, text, block) in zip(items, expected):
		# Unique fixture fragments give independent absolute byte positions.
		start = source.index(text)
		end = start + len(text)
		header_end = end
		body_span = None
		if block is not None:
			# Both braces belong to the body, even for an aggregate return type.
			header_end -= len(block)
			body_span = slice(header_end, end)
		if (item["kind"], item["full"], item["header"], item["body"]) != (
			kind, slice(start, end), slice(start, header_end), body_span
		):
			# Matching text alone could conceal a misplaced boundary.
			sys.exit(f"scanner: wrong offsets for {kind}: {item}")
	# Use a raw body for byte preservation now that structured arms are lowered.
	source = source.replace(body, b"{ ret { i32, i8 } %p }")
	# Only the managed type and trailing parameter commas should change.
	expected_ir = source.replace(typedef, b"%Pair = type { i32, [2 x i8] }")
	expected_ir = expected_ir.replace(b"ptr,\n)", b"ptr\n)").replace(b"%p, ;", b"%p ;")
	if driver["expand"](source) != expected_ir:
		# Include raw gaps, CRLF and a suffix without a terminating newline.
		sys.exit("scanner: module bytes changed")


def scanner_lists():
	"""Check nested argument delimiters and continued statements through EOF."""
	spans = bootstrap_api().spans
	folder = Path("tests/fixtures/scanner_lists")
	expected = json.loads((folder / "expected.json").read_bytes())
	call = (folder / "arguments.stdin").read_bytes()
	source = (folder / "statements.stdin").read_bytes()
	if source.endswith(b"\n"):
		# The final statement must end at EOF without a newline.
		sys.exit("scanner_lists: unexpected final newline")
	# Skip the outer @f( and ) while preserving all interior trivia.
	actual = {
		"arguments": [call[part] for part in spans(call, 3, len(call) - 1, b",")],
		"statements": [source[part] for part in spans(source, 0, len(source))],
	}
	for name, parts in actual.items():
		# Expected slices are authored independently of the scanned input.
		if parts != [text.encode() for text in expected[name]]:
			sys.exit(f"scanner_lists: unexpected {name} {parts!r}")


def managed_types():
	"""Check shared syntax without conflating pointer and fixed array values."""
	types = runpy.run_path("bootstrap/xllc.py")["Types"]()
	fixed = types.get(b"[0x ptr(ptr(%Node))]")
	if fixed.count != 0 or fixed.llvm != b"[0x ptr]":
		# A zero-length array still has an LLVM value type.
		sys.exit("managed_types: lost array extent")
	pointer = fixed.element
	if pointer is not types.get(b"ptr(ptr(%Node))") or pointer.element.element is not types.get(b"%Node"):
		# The same nested syntax must be shared across different declaration contexts.
		sys.exit("managed_types: nested pointer layers were rebuilt or lost")
	if types.pointer(pointer.element) is not pointer or types.get(b"ptr").element is not None:
		# Taking an address restores one layer while opaque pointers have no pointee.
		sys.exit("managed_types: inconsistent pointer construction")
	try:
		# Count-free arrays were retired even at reference boundaries.
		types.get(b"[ptr(ptr(%Node))]")
	except ValueError as error:
		# The diagnostic must identify both supported replacements.
		if "[N x T] or ptr(T)" not in str(error):
			raise
	else:
		# Never cache a partial layout.
		sys.exit("managed_types: accepted a count-free array")
	wrapper = types.get(b"<{ i8, <2 x ptr(%Node)> }>")
	if wrapper.llvm != b"<{ i8, <2 x ptr> }>" or wrapper.element is not None:
		# Packed aggregates and vectors retain LLVM syntax without array indexing.
		sys.exit("managed_types: incorrect native wrapper lowering")


def native_json():
	"""Parse a compact native document with strict byte and key checks."""
	output = build / "native_json.bc"
	subprocess.run([compiler, "build", "tests/native/native_json.xlls", *binding_args(), "-o", output], check=True)
	data = (bytes(range(32)) + b'"\\' + "café雪🪴".encode() + b"x" * 512
		+ b"\x80\xc0\xaf|\xed\xa0\x80|\xf4\x90\x80\x80|\xe2\x82Z\xf0\x9f")
	(build / "json-input.bin").write_bytes(data)
	result = subprocess.run([llvm / "lli", output], capture_output=True, timeout=10)
	if result.returncode or result.stderr:
		# The native fixture checks cleanup and propagation before publishing.
		sys.exit(f"native_json: writer failed: {result}")
	raw = result.stdout
	if not raw.endswith(b"\n") or any(byte in raw[:-1] for byte in b" \t\r\n"):
		# This fixture has no literal spaces in strings, so any whitespace is extra.
		sys.exit("native_json: expected compact output and exactly one final newline")
	if "café雪🪴".encode() not in raw:
		# Valid multi-byte runs should pass through unchanged.
		sys.exit("native_json: UTF-8 run was rewritten")
	obj = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
	text = data.decode("utf-8", errors="replace")
	expected = {
		text: text,
		"nested": [{}, [], None, True, "", 0, 2**63 - 1],
		"numbers": {"min": -(2**63), "max": 2**64 - 1},
		"flag": False,
		"nothing": None,
	}
	if obj != expected or obj["flag"] is not False or obj["nested"][3] is not True:
		# Compare decoded values rather than choosing an escape spelling.
		sys.exit(f"native_json: unexpected decoded document: {obj!r}")


def _vectors(group):
	"""Keep each byte-sensitive input and its independent display expectations together."""
	rows = json.loads((Path("tests/fixtures") / group / "cases.json").read_bytes())
	if not isinstance(rows, list) or not rows:
		# An empty fixture would silently skip every compilation and diagnostic.
		sys.exit(f"{group}: expected diagnostic vectors")
	return rows


def native_diagnostic():
	"""Require one actionable error after the worker's temporary storage is gone."""
	(build / "decl.xlls").write_bytes(b"i32 %value\n")
	for prefix, token, location, line, marker in _vectors("native_diagnostic"):
		# The same [8, 12) byte range can have different marker offsets and widths.
		(build / "use.xlls").write_bytes(f"{prefix}{token}\r\n".encode())
		run_example("native_diagnostic", 1, "tests/native", stderr=(
			f"build/use.xlls:{location}: error[type_mismatch]: expected 'i32', found '{token}'\n"
			f"  | {line}\n"
			f"  | {marker}\n"
			"build/decl.xlls:1:1: note: parameter declared here\n"
			"help: use i32\n"
		).encode())


def native_scanner():
	"""Check nested lexical traversal and exact original spans on structural errors."""
	prefix = (
		b'{ "x\\2E]": (%"a,;" &(%nested.name)) ";\n'
		b'}" &s"," \';\' ; }\n'
		b'} lexer::&Token::Identifier lexer::@token.read lexer::%"a::b" %default[]\n'
		b'%x = ; a\n\nadd i32 1,\n; b\n2 ; end\n'
		b'( <{ i32, [2 x i8] }>,\n @"a,b", )\n'
	)
	for tail, column, code, message, help_text, opener in _vectors("native_scanner"):
		# The final range ends at physical EOF, even after a comment.
		(build / "scan.xlls").write_bytes(prefix + tail.encode())
		report = (f"build/scan.xlls:11:{column}: error[{code}]: {message}\n"
			f"  | {tail}\n  | {' ' * (column - 1)}^\n")
		if opener is not None:
			# The related location must identify the innermost unmatched delimiter.
			report += f"build/scan.xlls:11:{opener}: note: group opened here\n"
		report += f"help: {help_text}\n"
		run_example("native_scanner", 1, "tests/native", stderr=report.encode())
