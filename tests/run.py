# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

import os
from pathlib import Path
import runpy
import subprocess
import sys


compiler = os.environ.get("COMPILER", "bootstrap/xllc.py")
llvm = Path(os.environ.get("LLVM_BIN", ""))
build = Path("build")


def plain():
	"""Run unoptimized bitcode to check the selected compiler's build interface."""
	output = build / "plain.bc"
	subprocess.run([compiler, "build", "tests/run/plain.xlls", "-o", output], check=True)
	status = subprocess.run([llvm / "lli", output]).returncode
	if status != 42:
		# A zero exit would also be incorrect for this fixture.
		sys.exit(f"plain: expected 42, got {status}")


def assembly_error():
	"""Check that the driver forwards a real assembler diagnostic unchanged."""
	source = build / "invalid.xlls"
	source.write_bytes(b"invalid IR\n")
	output = build / "invalid.bc"
	expected = subprocess.run([llvm / "llvm-as", "-o", output],
		input=source.read_bytes(), stderr=subprocess.PIPE)
	actual = subprocess.run([compiler, "build", source, "-o", output], stderr=subprocess.PIPE)
	if not actual.returncode or not expected.stderr or actual.stderr != expected.stderr:
		# An unrelated driver failure must not count as an assembler rejection.
		sys.exit(f"assembly_error: expected llvm-as failure, got {actual.returncode}, {actual.stderr!r}")


def scanner():
	"""Check byte offsets internally without adding a compiler inspection command."""
	driver = runpy.run_path("bootstrap/xllc.py")
	prefix = "; π }\r\n".encode()
	fields = b"{ a: i32, b: [2 x i8], }"
	typedef = b"%Pair = ; {\n &type " + fields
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
		(b"&type", typedef, fields),
		(b"global", global_var, None),
		(b"declare", prototype, None),
		(b"define", header + body, body),
	]
	if len(items) != len(expected):
		# Raw text and nested declarations must never enter the index.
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
	if driver["expand"](source) != source:
		# Include raw gaps, CRLF and a suffix without a terminating newline.
		sys.exit("scanner: module bytes changed")


def scanner_lists():
	"""Exercise continuation and list boundaries before shorthand lowering exists."""
	spans = runpy.run_path("bootstrap/xllc.py")["spans"]
	args = [b"@g(1, &(add i32 2, 3))", b"{ i32, [2 x <4 x i8>] }", b"','", b'&z",;"']
	params = b", ; )\n ".join(args) + b", ; trailing\n"
	call = b"@f(" + params + b")"
	actual = []
	for part in spans(call, 3, len(call) - 1, b","):
		# Bound the scan to the argument list, excluding both parentheses.
		actual.append(call[part])
	if actual != args:
		# A nested comma must not introduce another argument.
		sys.exit(f"scanner_lists: unexpected arguments {actual}")

	assignment = b"%x = ; }\n\n ; blank\n " + call
	add = b"%y = add i32 %x, ; more\n\n 1"
	source = assignment + b"\n" + add + b"\nret i32 %y"
	actual = []
	for part in spans(source, 0, len(source)):
		# Keep physical trivia within a continued statement.
		actual.append(source[part])
	if actual != [assignment, add, b"ret i32 %y"]:
		# End the final statement at EOF even without a newline.
		sys.exit(f"scanner_lists: unexpected statements {actual}")


def main():
	"""Select tests by name substring and keep all generated files together."""
	build.mkdir(exist_ok=True)
	selection = os.environ.get("TEST", "")
	count = 0
	for test in (plain, assembly_error, scanner, scanner_lists):
		# Skip unrelated cases so targeted runs need only their own tools.
		if selection not in test.__name__:
			continue
		test()
		print(f"PASS {test.__name__}")
		count += 1
	if not count:
		# A misspelled filter should never give a green build.
		sys.exit(f"No tests matched {selection!r}")


if __name__ == "__main__":
	# Only command-line invocation should create artifacts.
	main()
