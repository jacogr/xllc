# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check generic headers, transparent aliases, entry slots and erased storage."""

from pathlib import Path
import subprocess
import sys

from checks.bootstrap_generics import check_aliases, check_append, check_reserve, check_storage
from checks.generic_calls import check_execution
from runner.operations import binding_args, compile_ir, report
from runner.profiles import snippets
from runner.rejections import cases as rejection_cases
from runner.support import build, llvm, selected


driver = build / "xllc"
fixtures = Path("tests/fixtures")


def check_diagnostics(group, source):
	"""Check the authored use, diagnostic code and correction before LLVM assembly."""
	sources, expected = rejection_cases(group, fixtures / group.removeprefix("native_"))
	for case, body in sources.items():
		code, site = expected[case]
		source.write_text(body)
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Lowering must preserve the original source selection.
			sys.exit(f"{group}: {case} expected {code} at {site!r} for\n{body}got {error}")
		if (group == "native_aliases" and code == "alias_cycle"
				and error["related"]["location"]["range"] != [body.index("%A"), body.index("%A") + 2]):
			# Distinguish the back edge from the declaration that started the chain.
			sys.exit(f"{group}: {case} missing cycle origin: {error}")


def native_generic_headers():
	"""Check shared header layouts, substituted field annotations and direct erasure."""
	path = Path("tests/native/generic_headers.xlls")
	program = build / "generic-headers.bc"
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	for header in (b"%Pair = type { [2 x ptr], ptr, ptr }", b"%Map = type { %Pair, %Pair, %Pair }"):
		# Each declaration has a single fixed LLVM layout across all applications.
		if ir.count(header) != 1:
			# Include the affected header without dumping the whole module.
			sys.exit(f"native_generic_headers: unexpected layout for {header!r}")
	# The fixture exercises bare calls, recursive links and by-value field selection.
	check_execution(ir, program, "native_generic_headers: wrong instantiated field or stride")

	inventory = report(subprocess.run([driver, "inspect", path, "--json"], capture_output=True, timeout=15), 0)
	data = path.read_bytes()
	nested = inventory["declarations"][0]["fields"][1]["type"]
	inner, fixed = nested["arguments"]
	if (nested["name"] != "%Pair" or nested["llvm"] != "%Pair" or "element" in nested
			or selected(data, nested) != "%Pair(%Pair(K, V), i64)" or selected(data, fixed) != "i64"
			or [selected(data, arg) for arg in inner["arguments"]] != ["K", "V"]):
		# Each argument retains its own original range even after recursive erasure.
		sys.exit(f"native_generic_headers: lost application ranges: {nested}")

	source = build / "header-cases.xlls"
	check_diagnostics("native_generic_headers", source)

	raw = b"%Plain = type { i32 }\ndeclare void @native(ptr byval(%Plain))\n"
	source.write_bytes(raw + b"define void @use() {\n %Box = alloca %Plain\n ret void\n}\n")
	if subprocess.check_output([driver, "expand", source], timeout=15) != source.read_bytes():
		# Native attribute groups and local names must survive unchanged.
		sys.exit("native_generic_headers: rewrote native LLVM")


def native_aliases():
	"""Exercise transparent aliases across collection, inspection and emission."""
	path = Path("tests/run/generic_aliases.xlls")
	check_aliases(subprocess.check_output([driver, "expand", path], timeout=15))
	check_reserve(subprocess.check_output([driver, "expand", "tests/fixtures/pilot/reserve.xlls", *binding_args()], timeout=15))
	inventory = report(subprocess.run([driver, "inspect", path, "--json"], capture_output=True, timeout=15), 0)
	data = path.read_bytes()
	nodes = inventory["declarations"][0]
	target = nodes["target"]
	record, = target["arguments"]
	if (nodes["kind"] != "alias" or nodes["name"] != "%Nodes" or "fields" in nodes
			or target["name"] != "%Pointers" or selected(data, target) != "%Pointers(%Record)"
			or target["llvm"] != "%Array" or record["llvm"] != "%Node" or selected(data, record) != "%Record"
			or b"%Nodes = &alias %Pointers(%Record)" not in subprocess.check_output([driver, "inspect", path], timeout=15)):
		# Both renderers must retain written targets even after forward resolution.
		sys.exit(f"native_aliases: lost source identity: {nodes}")

	source = build / "alias-cases.xlls"
	# Assemble compact aliases in both signature replacements and generated slots.
	source.write_bytes(snippets(fixtures / "aliases/compact.xlls")["compact"])
	compact = subprocess.check_output([driver, "expand", source], timeout=15)
	compile_ir(compact, build / "alias-compact.bc", timeout=15)

	check_diagnostics("native_aliases", source)

	header = build / "alias-word.xlls"
	header.write_text("%Word = &alias i32\ndeclare void @take([2 x %Word])\n")
	source.write_text('&include "alias-word.xlls"\ndefine void @bad([2 x i16] %xs) {\n @take(%xs)\n ret void\n}\n')
	result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
	error, = report(result, 1)["diagnostics"]
	if (error["code"] != "argument_type_mismatch" or error["message"] != "expected [2 x i32], got [2 x i16]"
			or selected(source.read_bytes(), error["location"]) != "%xs"
			or selected(header.read_bytes(), error["related"]["location"]) != "[2 x %Word]"):
		# A substituted element can live in another source than its enclosing use.
		sys.exit(f"native_aliases: wrong cross-file mismatch: {error}")


def native_slots():
	"""Check entry-only allocation and per-visit initialization independently."""
	path = Path("tests/native/generic_slots.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	probe = ir.split(b"define internal i1 @probe(", 1)[1].split(b"\n}", 1)[0]
	slots = ir.split(b"define internal i1 @slots(", 1)[1].split(b"\n}", 1)[0]
	entry, store, body = slots.partition(b"store i32 %xllc.arg.0, ptr ")
	if (not store or b"entry:" not in entry or b" = alloca " in probe or b" = alloca " in body
			or entry.count(b"alloca i32") != 3 or entry.count(b"alloca ptr") != 1
			or entry.count(b"alloca i8, i64 ") != 2 or entry.count(b"getelementptr i8, ptr ") != 2
			or entry.count(b"add i64 %xllc.size.1, %xllc.align.1") != 2):
		# Both dynamic slots must use the second layout pair before any parameter store.
		sys.exit(f"native_slots: unexpected entry storage: {slots!r}")
	if (b"call i32 @tick(" in entry or body.count(b"call i32 @tick(") != 1
			or b"call i32 @tick(" not in body.partition(b"br label ")[2]):
		# Hoisting the initializer would lose the counter update on later visits.
		sys.exit(f"native_slots: misplaced loop initializer: {body!r}")
	output = build / "generic-slots.bc"
	compile_ir(ir, output, timeout=15)
	subprocess.run([llvm / "lli", output], check=True, timeout=15)

	source = build / "slots-invalid.xlls"
	source.write_text("&generic T\ndefine void @bad() {\n ~local: T = zeroinitializer\n ret void\n}\n")
	result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
	error, = report(result, 1)["diagnostics"]
	if (error["code"] != "erased_value" or selected(source.read_bytes(), error["location"]) != "zeroinitializer"
			or "address" not in error.get("help", "")):
		# Point to the invalid direct value while leaving the slot declaration legal.
		sys.exit(f"native_slots: wrong initializer diagnostic: {error}")


def native_erased():
	"""Check runtime strides, overlap-safe copies and reference append publication."""
	for path, expected, verify in (
		(Path("tests/run/generic_storage.xlls"), 42, check_storage),
		(fixtures / "pilot/append.xlls", 0, check_append),
	):
		# Execute the same native IR whose instruction order was checked.
		ir = subprocess.check_output([driver, "expand", path, *binding_args()], timeout=15)
		verify(ir)
		output = build / f"native-{path.stem}.bc"
		compile_ir(ir, output, timeout=15)
		if subprocess.run([llvm / "lli", output], timeout=15).returncode != expected:
			# Identify the failing fixture without dumping its included compiler modules.
			sys.exit(f"native_erased: wrong result for {path}")

	source = build / "erased-cases.xlls"
	check_diagnostics("native_erased", source)

	header = "&generic T, U\ndefine void @probe(&ref T ~a, &ref U ~b, ptr(T) %p, i32 ~fixed, &ref [1 x i32] ~view) {\n"
	source.write_text(header + "%address = &addr(%p[])\nret void\n}\n")
	ir = subprocess.check_output([driver, "expand", source], timeout=15)
	if b"@llvm.memmove" in ir or b"%address = getelementptr i8, ptr %p, i64 0" not in ir:
		# Naming the pointee requires neither a copy nor a dynamic stride.
		sys.exit(f"native_erased: unexpected address lowering: {ir!r}")
	for name in ("llvm.memmove.p0.p0.i64", '"llvm.memmove.p0.p0.i64"', r'"\6Clvm\2ememmove.p0.p0.i64"'):
		# An equivalent native declaration may appear after the first use.
		declaration = f"declare void @{name}(ptr, ptr, i64, i1 immarg)\n"
		source.write_text(header + "~a = ~a\nret void\n}\n" + declaration)
		ir = subprocess.check_output([driver, "expand", source], timeout=15)
		if declaration.encode() not in ir or ir.count(b"declare void @") != 1:
			# Preserve quoted original bytes and avoid duplicate intrinsic symbols.
			sys.exit(f"native_erased: changed declaration: {ir!r}")
		compile_ir(ir, build / "erased-decl.bc", timeout=15)
