# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check module composition, section filtering and publication."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from runner.discovery import legacy
from runner.operations import binding_args, compile_ir, report
from runner.plan import groups
from runner.profiles import snippets
from runner.rejections import cases as rejection_cases
from runner.support import build, compiler, inspect_json, llvm


def expansion_probes(group):
	"""Remove the snippet separator so each expansion ends at the original final byte."""
	items = snippets(Path("tests/fixtures") / group / "cases.xlls")
	if not items:
		# Keep file publication and IR checks from silently disappearing.
		sys.exit(f"{group}: missing expansion probes")
	for name, data in items.items():
		yield name, data.removesuffix(b"\n")


def registered():
	"""Preserve selector order and the requirements of each expansion check."""
	return (
		*groups(legacy(native_expand), native=True),
		*groups(native_expand_function, native=True, context=True),
		*groups(native_expand_module, native_record_order, native=True),
		*groups(native_expand_sections, native=True, bindings=True),
	)


def _expand(root, *args, stdout=subprocess.PIPE):
	"""Keep LLVM off the search path and retain failed writes to caller-owned streams."""
	env = {**os.environ, "PATH": str(build / "no-tools"), "LLVM_BIN": str(build / "no-tools")}
	return subprocess.run([build / "xllc", "expand", root, *args], env=env,
		stdout=stdout, stderr=subprocess.PIPE, timeout=15)


def native_expand():
	"""Check exact publication and staging failures without any LLVM tools on PATH."""
	root = build / "expand.xlls"
	output = build / "expanded.ll"

	plain = Path("tests/run/plain.xlls").read_bytes()
	# Exercise both direct copies and false positives from the body candidate scan.
	module = (
		b'; &include "ignored" \xff\r\nsource_filename = "&ret } ; ~x"\r\n'
		b'%"~;{}" = type { i32 }\r\n'
		b'@"&foo" = private constant [4 x i8] c"&x;}"\r\n'
		b'declare i32 @callee(i32)\r\ndeclare %"~;{}" @other(i32)\r\n'
		b'; gap &const Ignored = 3\r\n'
		b'define i32 @f(i32 %"~arg") {\r\n'
		b'  %n = call i32 (i32)\r\n    @callee(i32 %"~arg")\r\n'
		b'  %q = call %"~;{}" (i32)\r\n    @other(i32 %n)\r\n'
		b'  switch i32 %n, label %done[] ; &if [\r\n'
		b'done:\r\n  %p = phi %"~;{}" [ zeroinitializer, %0 ]\r\n'
		b'  ret i32 %n\r\n}\r\n'
		b'!0 = !{!"&Size ; ~ [ }"}\r\n; final comment without LF')
	# A type and an indirect callee can have exactly the same spelling.
	collision = (b"%fp = type {i32}\ndeclare void @target()\n"
		b"define void @f(ptr %fp) {\n  call void %fp()\n  @target()\n  ret void\n}")
	native = collision.replace(b"  @target()", b"  call void @target()")
	split = b"define void @split() ; ignored {\r\n\r\n  ; another line\r\n{\r\n  ret void\r\n}"
	for source in (plain, module, native, split, b"", b"; only trivia\r\n", plain.rstrip(b"\n")):
		# Cover both final newline states and zero-length file truncation.
		root.write_bytes(source)
		result = _expand(root)
		if result.returncode or result.stderr or result.stdout != source:
			# Byte equality includes leading gaps, quoted tokens and trailing comments.
			sys.exit(f"native_expand: changed stdout: {result}")
		output.write_bytes(b"old contents")
		result = _expand(root, "-o", output)
		if result.returncode or result.stderr or result.stdout or output.read_bytes() != source:
			# File mode must never duplicate the module on stdout.
			sys.exit(f"native_expand: wrong file output: {result}")
		# Assembly is an external check of the fixture, independent of expansion.
		compile_ir(output.read_bytes(), build / "expanded.bc")

	# A consumed direct call must release the next line even for unfamiliar native results.
	mmx = (b"declare x86_mmx @mm()\ndeclare void @target()\n"
		b"define void @f() {\n %v = call x86_mmx @mm()\n @target()\n ret void\n}")
	for data in (mmx, mmx.replace(b"x86_mmx", b"future_result"), collision,
			collision.replace(b"call void %fp()", b"%v = call x86_mmx %fp()"),
			collision.replace(b"call void %fp()", b"call void inttoptr (i64 32 to ptr)()")):
		# Preserve the preceding native call and lower only the standalone shorthand.
		root.write_bytes(data)
		result = _expand(root)
		expected = data.replace(b"\n  @target()", b"\n  call void @target()").replace(b"\n @target()", b"\n call void @target()")
		if result.returncode or result.stderr or result.stdout != expected:
			# A stale native-call state would swallow the following shorthand.
			sys.exit(f"native_expand: incorrect call boundary: {result}")
	output.write_bytes(b"keep")
	inputs, expected = rejection_cases("native_expand", Path("tests/fixtures/expand"))
	if not inputs.get("comment-only", "").endswith("\n"):
		# A coordinated fixture rename must not silently lose the newline-terminated failure.
		sys.exit("native_expand: missing newline-terminated comment-only case")
	for name, tail in inputs.items():
		code, site = expected[name]
		if site != "-":
			# Expansion reports these errors only on stderr.
			sys.exit(f"native_expand: {name} has an unexpected selection {site!r}")
		if name != "comment-only":
			# Only the missing body followed by a comment ends with a newline.
			tail = tail.removesuffix("\n")
		# A valid earlier definition must stay private on late failure.
		root.write_bytes(plain + tail.encode())
		for args in ((), ("-o", output)):
			# Both destinations share the same validation and staging boundary.
			result = _expand(root, *args)
			if (result.returncode != 1 or result.stdout or output.read_bytes() != b"keep" or
					f"error[{code}]".encode() not in result.stderr or b"expand.xlls:" not in result.stderr or b"help:" not in result.stderr):
				# Check the diagnostic to exclude crashes and unrelated failures.
				sys.exit(f"native_expand: {name} expected {code} for {tail!r}: {result}")

	root.write_bytes(plain)
	result = _expand(root, "-o", build)
	if result.returncode != 1 or result.stdout or b"error[output_open_failed]" not in result.stderr:
		# A directory cannot be opened as an output file.
		sys.exit(f"native_expand: missed open failure: {result}")
	with open(os.devnull, "rb") as readonly:
		# A read-only stdout descriptor fails without relying on pipe signals.
		result = _expand(root, stdout=readonly)
	if result.returncode != 1 or b"error[output_write_failed]" not in result.stderr:
		# A staged result alone cannot signal a successful write.
		sys.exit(f"native_expand: missed write failure: {result}")


def native_expand_module():
	"""Assemble the composed output and verify source order, edits and diagnostics."""
	base = build / "expand-module"
	base.mkdir(exist_ok=True)
	root = base / "root.xlls"
	child = base / "child.xlls"
	leaf = base / "leaf.xlls"
	output = base / "module.ll"

	# Revisit the parent and a metadata-only leaf without duplicating either one.
	leaf.write_bytes(b'&include "root.xlls"\r\n!0 = !{i32 &Code::Next, i8 &Char.Semi, i1 &On, !"&Unknown"}\r\n; leaf')
	child.write_bytes(
		b'%Node = &struct { next: ptr(%Node), links: [&Width x ptr(i8)], ; &Unknown\r\n}\r\n'
		b'&include "leaf.xlls"\r\n'
		b'declare fastcc ptr(%Node) @external(ptr(i8) align &Align %xllc.arg.1, &ref [2 x i8] ~data, ; keep\r\n)\r\n'
		b'declare void @other(%Node %node, i8 ~b, &ref i32, ...)\r\n'
		b'declare void @consume(ptr align &Align)\r\n'
		b'declare void @adjacent(ptr(i8)nonnull %p, &ref [2 x i8]nonnull ~q, ptr(i8)align &Align %r)\r\n'
		b'declare void @compact([2xptr(i8)] %xs)\r\n'
		b'declare void @nested({ ptr(i8), target("custom", &Width) })\r\n'
		b'&enum Code { Base = 41, ; &Code.Next\r\nNext, }\r\n'
		b'@last = constant i32 &Negative')
	root.write_bytes(
		b'@"&Code.Next" = constant i32 &Code::Next ; &Unknown\r\n'
		b'&include "child.xlls"\r\n&include "leaf.xlls"\r\n'
		b'&const Width = 2\r\n&const Align = 8\r\n&const On = true\r\n'
		b"&const Char.Semi = ';'\r\n&const Negative = -1\r\n"
		b'@text = constant [6 x i8] c"&Width"\r\n'
		b'define void @count([&Width x i8] %v) { ret void }\r\n'
		b'define void @caller(ptr %p) { call void @consume(ptr align &Align %p) ret void }\r\n'
		b'define i32 @main() { ret i32 &Code::Next }\r\n; tail')
	expected = (
		b'@"&Code.Next" = constant i32 42 ; &Unknown\r\n'
		b'%Node = type { ptr, [2 x ptr] ; &Unknown\r\n}\r\n'
		b'\r\n!0 = !{i32 42, i8 59, i1 true, !"&Unknown"}\r\n; leaf\r\n'
		b'declare fastcc ptr @external(ptr align 8 %xllc.arg.1, ptr %xllc_.arg.1 ; keep\r\n)\r\n'
		b'declare void @other(%Node %node, i8 %xllc.arg.1, ptr, ...)\r\n'
		b'declare void @consume(ptr align 8)\r\n'
		b'declare void @adjacent(ptr nonnull %p, ptr nonnull %xllc.arg.1, ptr align 8 %r)\r\n'
		b'declare void @compact([2x ptr] %xs)\r\n'
		b'declare void @nested({ ptr, target("custom", 2) })\r\n'
		b' ; &Code.Next\r\n\r\n'
		b'@last = constant i32 -1' + b"\r\n" * 7 +
		b'@text = constant [6 x i8] c"&Width"\r\n'
		b'define void @count([2 x i8] %v) { ret void }\r\n'
		b'define void @caller(ptr %p) { call void @consume(ptr align 8 %p) ret void }\r\n'
		b'define i32 @main() { ret i32 42 }\r\n; tail')
	result = _expand(root)
	if result.returncode or result.stderr or result.stdout != expected:
		# Compare the entire module, including fragment boundaries and protected text.
		sys.exit(f"native_expand_module: unexpected composition: {result}")
	result = _expand(root, "-o", output)
	if result.returncode or result.stdout or result.stderr or output.read_bytes() != expected:
		# A second expansion to a different destination must be deterministic.
		sys.exit(f"native_expand_module: unexpected file output: {result}")
	compile_ir(output.read_bytes(), base / "module.bc")

	for name, use in expansion_probes("expand_module_prefix"):
		# The longer key must never resolve by matching a declared prefix.
		leaf.write_bytes(b'&include "root.xlls"\n' + use)
		result = _expand(root, "-o", output)
		where = f"leaf.xlls:2:{use.index(b'&') + 1}: error[unknown_symbolic_literal]".encode()
		if (result.returncode != 1 or result.stdout or where not in result.stderr or b"&Code::NextExtra" not in result.stderr
				or b"help:" not in result.stderr or output.read_bytes() != expected):
			# Original file coordinates must survive substitution and nested inclusion.
			sys.exit(f"native_expand_module: bad symbolic diagnostic for {name}: {result}")


def native_record_order():
	"""Verify cyclic GEP layout dependencies without changing authored positions."""
	root = Path("tests/native/record_order/root.xlls")
	driver = build / "xllc"
	decls = inspect_json(root)["declarations"]
	expected = [(1, "%Peer"), (1, "@read"), (0, "%Word"), (0, "%Node"), (0, "@main")]
	# Physical source IDs and declaration order belong to inspection.
	if [(d["source"], d["name"]) for d in decls] != expected:
		sys.exit(f"native_record_order: unexpected inventory {decls}")
	sources = [root.read_bytes(), root.with_name("peer.xlls").read_bytes()]
	# Each name must still point into its original physical file.
	for decl in decls:
		start, end = decl["name_range"]
		# A relocated layout must retain its authored coordinates.
		if sources[decl["source"]][start:end] != decl["name"].encode():
			sys.exit(f"native_record_order: misplaced name {decl}")

	standalone = build / "record-native.xlls"
	standalone.write_bytes(
		b'source_filename = "native"\r\n'
		b'define void @before() { ret void }\r\n'
		b'%Handle = type opaque\r\n'
		b'%Word = type i32\r\n'
		b'@count = global %Word 0')
	native = subprocess.check_output([driver, "expand", standalone], timeout=15)
	# Untouched LLVM keeps its line endings and unterminated last line.
	if native != standalone.read_bytes():
		sys.exit(f"native_record_order: changed standalone input {native!r}")
	output = build / "record-order.bc"
	compile_ir(native, output)

	ir = subprocess.check_output([driver, "expand", root], timeout=15)
	order = (b'source_filename = "record_order"', b"%Peer = type", b"%Word = type i32",
		b"%Node = type", b"define internal i32 @read", b"define i32 @main")
	# The native alias must precede the managed record that embeds it.
	if any(ir.count(key) != 1 for key in order) or sorted(order, key=ir.index) != list(order):
		sys.exit(f"native_record_order: incorrect layout order {ir!r}")
	compile_ir(ir, output)
	# The field selected through the cyclic include must retain its index.
	if subprocess.run([llvm / "lli", output], timeout=10).returncode != 42:
		sys.exit("native_record_order: incorrect field value")

	# An early managed record still needs a later native field layout by value.
	with tempfile.TemporaryDirectory(dir=build) as temp:
		entry = Path(temp) / "root.xlls"
		peer = Path(temp) / "peer.xlls"
		entry.write_text('%Box = &struct { embedded: %Native, value: i32 }\n'
			'&include "peer.xlls"\n%Native = type { i32 }\n')
		peer.write_text('&include "root.xlls"\n'
			'; Select a field after the embedded native record.\n'
			'define i32 @read(&ref %Box ~box) { &ret ~box/value }\n')
		subprocess.run([driver, "check", entry], check=True, timeout=15)

		# The same include cycle without managed records must preserve native order.
		entry.write_text('&include "peer.xlls"\n%Native = type { i32 }\n')
		peer.write_text('&include "root.xlls"\n; No layout required.\ndefine void @early() { ret void }\n')
		raw = subprocess.check_output([driver, "expand", entry], timeout=15)
		# Only include directives should disappear from these files.
		if raw != b"\n; No layout required.\ndefine void @early() { ret void }\n\n%Native = type { i32 }\n":
			sys.exit(f"native_record_order: reordered native composition {raw!r}")

	# A constant GEP can precede every function. Check the relocated field's
	# diagnostic against its own source even after the output lines shift.
	with tempfile.TemporaryDirectory(dir=build) as temp:
		entry = Path(temp) / "global.xlls"
		record = Path(temp) / "layout.xlls"
		entry.write_text('@field = global ptr getelementptr (%Row, ptr null, i32 0, i32 0)\n&include "layout.xlls"\n')
		record.write_text("%Row = &struct { value: i32 }\n")
		subprocess.run([driver, "check", entry], check=True, timeout=15)
		record.write_text("%Row = &struct { value: i0 }\n")
		result = subprocess.run([driver, "check", entry, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		# LLVM reports the invalid width in the reordered output.
		if (error["code"] != "llvm_rejected_ir" or error["location"]["path"] != str(record.resolve())
				or error["location"]["range"][0] != record.read_bytes().index(b"i0")):
			sys.exit(f"native_record_order: incorrect layout origin {error}")


def native_expand_sections():
	"""Check implicit slots, explicit entries and recovery through the native emitter."""
	source = build / "sections.xlls"
	output = build / "sections.ll"
	source.write_bytes(
		b'define ptr(i8) @implicit(ptr(i8) %0,) { ; implicit\r\n'
		b'  %2 = getelementptr i8, ptr %0, i64 1\r\n  ret ptr %2 }\r\n'
		b'define void @explicit(ptr(i8) %0) { 1: ret void }\r\n')
	expected = source.read_bytes().replace(b"ptr(i8)", b"ptr").replace(b",)", b")")
	result = subprocess.run([build / "xllc", "expand", source, "-o", output], capture_output=True, timeout=15)
	if result.returncode or result.stdout or result.stderr or output.read_bytes() != expected:
		# A header-only edit must leave both bodies and their numeric slots intact.
		sys.exit(f"native_expand_sections: unexpected header edits: {result}")
	compile_ir(output.read_bytes(), build / "sections.bc")

	source.write_bytes(
		b'define i32 @bad() { store ptr &z"discard", ptr null\n ret i32 &Missing }\n'
		b'define void @other() { &ret void }\n'
		b'define ptr(i8) @good(ptr(i8) %"xllc\\2E1",) { ; entry\n'
		b'"start": ret ptr %"xllc\\2E1" }\n'
		b'@.xllc.str.1 = global i8 0\n')
	for args in ([], ["-o", output]):
		# A later valid definition cannot authorize either publication path.
		result = subprocess.run([build / "xllc", "expand", source, *args], capture_output=True, timeout=15)
		first = result.stderr.find(b"sections.xlls:2:10: error[unknown_symbolic_literal]")
		second = result.stderr.find(b"sections.xlls:3:24: error[unexpected_return_value]")
		if result.returncode != 1 or result.stdout or not 0 <= first < second or output.read_bytes() != expected:
			# Source errors must survive cleanup in traversal order.
			sys.exit(f"native_expand_sections: unexpected recovery: {result}")

	helper = build / "native_sections.bc"
	subprocess.run([compiler, "build", "tests/native/native_sections.xlls", *binding_args(), "-o", helper], check=True)
	result = subprocess.run([llvm / "lli", helper], capture_output=True, timeout=15)
	if result.returncode or result.stderr or b'"start": %xllc_.1 = alloca i8\nbr label %xllc_.if.1' not in result.stdout:
		# The helper checks private state and exposes its generated entry for assembly.
		sys.exit(f"native_expand_sections: failed staged emission: {result}")
	compile_ir(result.stdout, build / "sections-private.bc")


def native_expand_function(job):
	"""Select one definition after pass one without publishing unrelated sections."""
	case = job.group.case("function")
	root = case.cwd / "expand function"
	root.mkdir()
	source = root / "input.xlls"
	output = root / "result.ll"
	report = root / "report.json"
	env = {"PATH": str(root), "LLVM_BIN": str(root)}
	native = b"define i32 @native() { ret i32 77 }"
	module = (b"@value = global i32 1\ndeclare void @many()\ndeclare void @many()\ndeclare void @other()\n"
		b"define i32 @bad() { &ret &Missing }\ndefine ptr @lit() { &ret &z\"hello\" }\n" + native + b"\n")
	source.write_bytes(module)

	def expand(*args, **expected):
		"""Exercise publication and capture both streams without LLVM tools."""
		return job.run("expand", [job.group.config.native, "expand", source, *args],
			case=case, cwd=case.cwd, env=env, inputs=[source], timeout=15, **expected)

	# Preserve native spelling while excluding gaps and the broken sibling.
	expand("--function", "@native", stdout=native, stderr=b"")
	expand("-o", output, "--function", "@lit", "--report", report, stdout=b"", stderr=b"")
	if (not re.fullmatch(rb"define ptr @lit\(\) \{ ret ptr @\.xllc\.str\.\d+ \}", output.read_bytes()) or
			[item["name"] for item in json.loads(report.read_bytes())["functions"]] != ["@lit"]):
		# The referenced literal belongs to a deferred section outside this fragment.
		sys.exit("native_expand_function: unexpected literal output or report")
	output.write_bytes(b"keep")
	for name, code in (("@bad", "unknown_symbolic_literal"), ("@many", "ambiguous_reference_target"),
			("@absent", "unknown_reference_target"), ("@other", "missing_function_body"),
			("@value", "expected_function")):
		# Lookup and worker failures must preserve both publication destinations.
		for options in ((), ("-o", output)):
			result = expand("--function", name, *options, status=1, stdout=b"")
			if f"error[{code}]".encode() not in result.stderr or output.read_bytes() != b"keep":
				sys.exit(f"native_expand_function: wrong failure for {name}: {result}")
	result = expand("--function", "@native", "-o", source, status=1)
	if b"output_is_source" not in result.stderr or source.read_bytes() != module:
		# A fragment cannot replace the original module.
		sys.exit(f"native_expand_function: unsafe source output: {result}")
	result = expand("--function", "@native", "-o", output, "--report", output, status=1)
	if b"invalid_report_path" not in result.stderr or output.read_bytes() != b"keep":
		# Refuse a report collision before publishing either artifact.
		sys.exit(f"native_expand_function: overwrote shared output: {result}")
	alias = root / "alias.ll"
	os.link(source, alias)
	result = expand("--function", "@native", "-o", alias)
	if alias.read_bytes() != native or source.read_bytes() != module:
		# Publish by replacing the output entry without truncating another link.
		sys.exit(f"native_expand_function: truncated linked input: {result}")
	# Keep the valid input intact for replay of the preceding driver commands.
	source = root / "unfinished.xlls"
	source.write_bytes(module + b"define void @unfinished()\n")
	result = expand("--function", "@native", "-o", output, status=1, stdout=b"")
	if b"missing_function_body" not in result.stderr or output.read_bytes() != b"keep":
		# Pass-one structural errors still reject the entire source.
		sys.exit(f"native_expand_function: ignored invalid interface: {result}")
