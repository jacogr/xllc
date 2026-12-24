# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check the bootstrap build and module graph before invoking the selected compiler."""

import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

from checks import byte_diagnostics
from checks.bindings import bootstrap_bindings
from checks.bootstrap_clang import assembly_error, bootstrap_clang
from runner.operations import bootstrap, compile_ir
from runner.plan import groups
from runner.support import build, llvm


def registered():
	"""Run bootstrap-only checks without requesting a native compiler."""
	return (
		*groups(assembly_error, bootstrap_clang),
		*byte_diagnostics.bootstrap_checks(),
		*groups(bootstrap_imports, bootstrap_headers, bootstrap_bindings, bootstrap_record_order),
	)


def _invalid(name):
	"""Read literal spellings without normalizing separators or spaces."""
	rows = json.loads((Path("tests/fixtures/bootstrap") / f"{name}.json").read_bytes())
	if not isinstance(rows, list) or not rows or not all(isinstance(row, str) and row for row in rows):
		# Empty spellings could fail for an unrelated parse error.
		sys.exit(f"bootstrap: expected nonempty strings in {name}.json")
	return rows


def bootstrap_imports():
	"""Build a cyclic selective graph using only the Python bootstrap and LLVM."""
	driver = runpy.run_path(bootstrap)
	# Type-only sources need modifier handling even without a symbolic literal.
	types = b"private %Word = &alias i32\ninternal %Pair = &struct { value: %Word }\n"
	if driver["expand"](types).strip() != b"%Pair = type { i32 }":
		# The layout pass must see the alias and record after stripping modifiers.
		sys.exit("bootstrap_imports: type-only visibility")
	# Reject the retired spelling even after stripping a visibility modifier.
	try:
		driver["expand"](b"internal %Pair = &type { value: i32 }\n")
	except ValueError as error:
		# Point the author to the replacement directive.
		if "use &struct" not in str(error):
			raise
	else:
		# A legacy declaration must never reach LLVM as raw text.
		sys.exit("bootstrap_imports: accepted obsolete record syntax")
	with tempfile.TemporaryDirectory(dir=build) as directory:
		base = Path(directory).resolve()
		sub = base / "sub"
		sub.mkdir()
		root = base / "root.xlls"
		api = sub / "api.xlls"
		leaf = base / "shared.xlls"
		root.write_bytes(
			b'; &import "missing" {}\n'
			b'&import "sub/api.xlls" {\r\n  %Box, ; type\r\n  &Code::Answer, @box.read,\r\n}\r\n'
			b'&import "./sub/api.xlls" { &Code::Answer }\n'
			b'&include "shared.xlls"\n'
			b'define i32 @main() {\n  ~box: %Box = zeroinitializer\n  ~box/value = &Code::Answer\n'
			b'  &ret @box.read(&addr(~box))\n}\n')
		api.write_bytes(
			b'&import "../root.xlls" {}\n&import "../shared.xlls" {}\n'
			b'internal &enum Code { Base = 41, Answer }\n'
			b'private %Box = &struct { value: %Word, extra: [&Count x i8] }\n'
			b'define internal i32 @box.read(&ref %Box ~box) {\n  &ret ~box/value\n}\n')
		leaf.write_bytes(
			b'internal %Word = &alias i32\nprivate &const Count = 2\n'
			b'@"private %Box" = private constant i32 1 ; no final LF')
		deps = {}
		ir = driver["expand"](driver["read_module"](root, deps))
		if list(deps) != list(map(str, (root, api, leaf))):
			# The empty import reaches the shared leaf before its ordinary include.
			sys.exit(f"bootstrap_imports: wrong dependencies {deps}")
		for part in (b'; &import "missing" {}', b'@"private %Box" = private constant i32 1',
				b'%Box = type { i32, [2 x i8] }', b'define internal i32 @box.read', b'define i32 @main'):
			# Check exact linkage and single emission independently of assembly.
			if ir.count(part) != 1:
				# Show the actual translation for a misplaced modifier or duplicate.
				sys.exit(f"bootstrap_imports: missing or repeated {part!r}: {ir!r}")
		output = base / "module.bc"
		subprocess.run([bootstrap, "build", root, "-o", output], check=True, timeout=15)
		if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
			# Include-once composition must retain the enum and resolved field layout.
			sys.exit("bootstrap_imports: wrong value through the cyclic graph")
		for clause in _invalid("unsupported-imports"):
			# Never turn an unsupported directive into an unrestricted include.
			root.write_bytes(b"&import " + clause.encode())
			try:
				driver["read_module"](root)
			except ValueError:
				# Reject before an assembler can consume a partial translation.
				continue
			sys.exit(f"bootstrap_imports: accepted {clause!r}")


def bootstrap_headers():
	"""Select physical symbols from an isolated checkout on both supported hosts."""
	with tempfile.TemporaryDirectory(dir=build, prefix="headers-") as directory:
		base = Path(directory).resolve()
		repo = base / "checkout"
		shutil.copytree("tests/fixtures/bootstrap/headers", repo)
		script = repo / bootstrap
		script.parent.mkdir()
		shutil.copyfile(bootstrap, script)
		driver = runpy.run_path(str(script))
		root = repo / "main.xlls"
		api = repo / "bindings/sys/test-api_2.xlls"
		expected = list(map(str, (root, api, repo / "sibling.xlls")))
		output = base / "module.bc"
		for host, other in (("darwin", "linux"), ("linux", "darwin")):
			# Select the source OS independently of the filesystem's real platform.
			deps = {}
			source = driver["read_module"](root, deps, host=host, registrations=[api])
			if list(deps) != expected or b"; Leave @read here" not in source or b"&export" in source:
				# Repeated imports share the physical file but keep separate local selections.
				sys.exit(f"bootstrap_headers: {host} traversal or comment mismatch: {deps}, {source!r}")
			ir = driver["expand"](source)
			compile_ir(ir, output, timeout=15)
			actual = subprocess.check_output([llvm / "llvm-dis", output, "-o", "-"], timeout=15)
			physical = b"@" + host.encode() + b".read"
			if actual.count(b"call i32 " + physical + b"()") != 2 or b"@" + other.encode() + b".read" in actual:
				# Both the native and shorthand forward calls use the active mapping.
				sys.exit(f"bootstrap_headers: wrong host calls for {host}: {actual!r}")
			for fragment in (b"declare i32 " + physical + b"()",
					b"@addresses = constant [2 x ptr] [ptr " + physical + b", ptr @ordinary]",
					b"select i1 true, ptr " + physical + b", ptr @ordinary",
					b"@sibling.local = constant ptr @read", b"@sibling.imported = constant ptr @physical.other",
					b"@unselected = constant ptr @other", b"@longer = constant ptr @read.more",
					b'@"@read" = constant [5 x i8] c"@read"', b'c"@read\\00"', b"add i32 %result, 42"):
				# Inspect assembled addresses, isolated mappings and opaque tokens independently.
				if actual.count(fragment) != 1:
					# Distinguish an incorrect rewrite from an omitted or duplicated declaration.
					sys.exit(f"bootstrap_headers: {host} expected {fragment!r}: {actual!r}")

		def reject(source, message):
			"""Require the intended failure before translation or assembler invocation."""
			root.write_text(source)
			try:
				driver["read_module"](root, registrations=[api, other])
			except ValueError as error:
				# A missing file error would still mean the key reached the filesystem.
				if message not in str(error):
					# Keep unrelated validation errors visible.
					raise
			else:
				# A successful composition would hide an invalid key or ambiguous alias.
				sys.exit(f"bootstrap_headers: expected {message} for {source!r}")

		other = repo / "bindings/other.xlls"
		other.write_text("&binding c <other.h>\n&export @one as @read\n&export @two as @read\n")
		reject("&import <other.h> { @read }", "conflicting export")
		other.write_text("&binding c <other.h>\n&export @different as @read\n")
		reject("&import <sys/test-api_2.h> { @read }\n&import <other.h> { @read }", "conflicting imports")
		for key in _invalid("invalid-headers"):
			# Reject malformed keys before any provider path is opened.
			reject(f"&import <{key}> {{ @read }}\n", "invalid header key")


def bootstrap_record_order():
	"""Assemble an early field address across a cycle without disturbing native IR."""
	driver = runpy.run_path(bootstrap)
	root = Path("tests/fixtures/bootstrap/record_order/root.xlls")
	ir = driver["expand"](driver["read_module"](root))
	parts = (b'source_filename = "record_order.xlls"', b"%Peer = type", b"%Word = type i32",
		b"%Node = type", b"define internal i32 @read", b"define i32 @main")
	cursor = 0
	for part in parts:
		# Each declaration must appear once despite the back edge to the root.
		if ir.count(part) != 1 or part not in ir[cursor:]:
			# Check the order independently of LLVM's forward-reference rules.
			sys.exit(f"bootstrap_record_order: misplaced or repeated {part!r}: {ir!r}")
		cursor = ir.index(part, cursor) + len(part)
	output = build / "bootstrap-record-order.bc"
	subprocess.run([bootstrap, "build", root, "-o", output], check=True, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# The reader and writer must agree on the second field's address.
		sys.exit("bootstrap_record_order: incorrect value through the cyclic include")

	preamble = b'source_filename = "raw"\ntarget datalayout = "e-p:64:64"\n'
	native = preamble + b'@g = global ptr null\n%"late.type" = type opaque\n'
	if driver["expand"](native) != native:
		# A native-only module must keep its late opaque declaration verbatim.
		sys.exit("bootstrap_record_order: reordered native types")
	mixed = driver["expand"](native + b"%Box = &struct { value: i32 }\n")
	if not mixed.startswith(preamble + b'%"late.type" = type opaque\n%Box = type { i32 }\n@g ='):
		# A global can be the first layout user even without a function body.
		sys.exit(f"bootstrap_record_order: lost preamble or global order: {mixed!r}")
