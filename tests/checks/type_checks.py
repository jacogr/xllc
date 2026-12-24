# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Native call lowering, input access and destruction contracts."""

import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from checks.collection_calls import native_allocation, native_append_parity, native_receivers
from checks.inference import (
	native_inferred_bindings, native_local_aliases, native_local_queries, native_nested_inference,
	native_type_substitution,
)
from checks.operands import native_materialized_operands, native_typed_operands
from checks.traits import native_contexts, native_traits, native_witness_access
from runner.discovery import legacy
from runner.operations import compile_ir, report, unique
from runner.plan import groups
from runner.rejections import cases as rejection_cases
from runner.support import build, inspect_json, llvm, optimize_host, selected


driver = build / "xllc"


def registered():
	"""Preserve selector order and the two rejection tables owned by typed operands."""
	return (
		*groups(legacy(native_indirect), native=True, context=True),
		*groups(legacy(native_receivers), native=True, bindings=True),
		*groups(
			native_input_access_lowering, native_builtin_destroy, native_traits, native_witness_access,
			native_contexts, legacy(native_typed_operands, "typed_operands", "pointer_operands"),
			native=True
		),
		*groups(legacy(native_inferred_bindings), native_append_parity, native=True, bindings=True),
		*groups(
			legacy(native_nested_inference), legacy(native_local_queries), legacy(native_local_aliases),
			native=True
		),
		*groups(legacy(native_type_substitution), native=True, bindings=True),
		*groups(legacy(native_materialized_operands), native=True),
		*groups(native_allocation, native=True, bindings=True),
	)


def native_indirect(job):
	"""Check independent snapshots and hidden outputs for fixed and erased callers."""
	path = Path("tests/native/generic_indirect.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	output = build / "generic-indirect.bc"
	compile_ir(ir, output, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# Each failing mutation or raw ABI check returns a different small integer.
		sys.exit("native_indirect: wrong snapshot or result")

	optimized = build / "generic-indirect-opt.bc"
	optimize_host(job, output, optimized)
	if subprocess.run([llvm / "lli", optimized], timeout=15).returncode != 42:
		# Optimization may fold distinct zero-byte allocas to identical addresses.
		sys.exit("native_indirect: optimized snapshots lost their identity")
	empty = ir.split(b"define internal i1 @empty_slots()", 1)[1].split(b"\n}", 1)[0]
	backing = set(re.findall(rb"(%\S+) = alloca \{ %Empty, i8 \}", empty))
	pair, = re.findall(rb"call void @identity\(ptr (%\S+), ptr (%\S+), i64 ptrtoint", empty)
	if len(backing) != 4 or pair[0] == pair[1] or not set(pair) <= backing:
		# The hidden result and all three snapshots need nonempty aligned storage.
		sys.exit(f"native_indirect: missing empty-record backing: {empty!r}")

	relay = ir.split(b"define internal void @relay(", 1)[1].split(b"\n}", 1)[0]
	pairs = re.findall(rb"call void @identity\(ptr (%\S+), ptr (%\S+), i64 %xllc.size.0, i64 %xllc.align.0\)", relay)
	addresses = {address for pair in pairs for address in pair}
	if (len(pairs) != 4 or len(addresses) != 8 or relay.count(b"alloca i8, i64 ") != 9
			or b"%xllc.out.0" in addresses or b"%xllc.arg.0" in addresses
			or b"ptr %xllc.out.0, ptr " + pairs[-1][0] + b"," not in relay):
		# Four erased calls need eight independent slots in addition to the local.
		sys.exit(f"native_indirect: reused or forwarded a slot: {pairs}")
	main = ir.split(b"define i32 @main()", 1)[1]
	concrete = re.findall(rb"call void @identity\(ptr (%\S+), ptr (%\S+), i64 ptrtoint", main)
	fixed = {address for pair in concrete for address in pair}
	if (len(concrete) != 4 or len(fixed) != 8 or any(name + b" = alloca i32" not in main for name in fixed)
			or b"load i32, ptr " + concrete[1][0] + b"\n" in main):
		# The discarded concrete result still needs storage, but no subsequent load.
		sys.exit(f"native_indirect: wrong concrete call storage: {concrete}")
	identity = inspect_json(path)["declarations"][0]
	param, = identity["parameters"]
	if (identity["return"]["kind"] != "variable" or param["name"] != "~value"
			or param["type"]["kind"] != "variable" or param["abi"] != "ptr"):
		# Hidden pointers and layout pairs do not enter the source signature.
		sys.exit(f"native_indirect: changed source interface: {identity}")

	source = build / "indirect-cases.xlls"
	prefix = "&generic T\ndeclare T @id(T)\n&generic T\ndeclare T @produce()\n"
	source.write_text(prefix + "define i32 @use() {\n &ret @id(@produce<i32>())\n}\n")
	nested = subprocess.check_output([driver, "expand", source], timeout=15)
	if not re.search(rb"call void @produce\(ptr %\S+, i64 ptrtoint", nested):
		# Nullary producers put their result immediately before the first layout pair.
		sys.exit(f"native_indirect: wrong nullary hidden argument: {nested!r}")
	compile_ir(nested, build / "indirect-nullary.bc", timeout=15)
	sources, expected = rejection_cases("native_indirect", Path("tests/fixtures/indirect"))
	for case, body in sources.items():
		code, site = expected[case]
		source.write_text(body)
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Check the actual operand, including the complete nested call site.
			sys.exit(f"native_indirect: {case} expected {code} at {site!r} for\n{body}got {error}")


def native_input_access_lowering():
	"""Check shallow input aliases, exact source permissions and opaque LLVM lowering."""
	path = Path("tests/native/input_access.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	if (b"define internal i32 @both(ptr %p)" not in ir or b"%byte = load i8, ptr %p" not in ir
			or b"&const" in ir or b"readonly" in ir or b"noalias" in ir):
		# Access qualifiers are source checks and cannot promise LLVM aliasing properties.
		sys.exit(f"native_input_access_lowering: incorrect lowering {ir!r}")
	text = subprocess.check_output([driver, "inspect", path], timeout=15)
	raw = subprocess.check_output([driver, "inspect", path, "--json"], timeout=15)
	rows = {row["name"]: row for row in json.loads(raw, object_pairs_hook=unique)["declarations"]}
	arg = rows["@get"]["parameters"][0]
	outer = rows["@both"]["parameters"][0]["type"]
	opaque = rows["@first"]["parameters"][0]["type"]
	if (arg["mode"] != "&const" or arg["abi"] != "ptr" or b"param &const [2 x i32] ~a" not in text
			or not outer["readonly"] or not outer["element"]["readonly"] or not opaque["readonly"]
			or "element" in opaque or selected(path.read_bytes(), outer["element"]) != "ptr(&const i32)"):
		# Inspection must retain each qualifier and the original inner type span.
		sys.exit(f"native_input_access_lowering: wrong inspection {arg} {outer} {opaque}")
	with tempfile.TemporaryDirectory(dir=build, prefix="input access ") as folder:
		work = Path(folder).resolve()
		output = work / "app.bc"
		compile_ir(ir, output, timeout=15)
		subprocess.run([llvm / "lli", output], check=True, timeout=15)
		bad = work / "bad.xlls"
		raw = b'; &const ~n = &in\n@text = constant [10 x i8] c"&in &const"\n'
		bad.write_bytes(raw)
		if subprocess.check_output([driver, "expand", bad], timeout=15) != raw:
			# Comments and native strings retain both spellings as data.
			sys.exit("native_input_access_lowering: rewrote qualifier lookalikes")


def native_builtin_destroy():
	"""Verify explicit role selection, generic evidence and diagnostics without a prelude."""
	path = Path("tests/native/builtin_destroy.xlls")
	lib = path.with_name("destroy_library.xlls").read_bytes()
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	# Prefix erasure must leave intervening comments and the physical call ABI.
	if b"&builtin" in ir or b"Preserve comments" not in ir or b"call void @release(ptr " not in ir:
		sys.exit(f"native_builtin_destroy: unexpected expansion {ir!r}")
	raw = subprocess.check_output([driver, "inspect", path, "--json"], timeout=15)
	rows = {row["name"]: row for row in json.loads(raw, object_pairs_hook=unique)["declarations"]}
	# Convention alone cannot grant membership.
	if "builtin" in rows["@box.destroy"] or rows["@release"]["builtin"] != "destroy" or selected(lib, rows["@release"], "builtin_range") != "&builtin destroy":
		sys.exit(f"native_builtin_destroy: incorrect role metadata {rows}")
	with tempfile.TemporaryDirectory(dir=build, prefix="builtin ") as folder:
		work = Path(folder).resolve()
		output = work / "app.bc"
		compile_ir(ir, output, timeout=15)
		subprocess.run([llvm / "lli", output], check=True, timeout=15)
		source = work / "probe.xlls"
		report = work / "report.json"
		head = "%Box = &struct { n: i32 }\n%Alias = &alias %Box\n"
		role = "&builtin destroy\n"
		drop = "declare void @drop(&ref %Box)\n"
		pair = "&generic A, B\n%Pair = &struct { a: ptr(A), b: ptr(B) }\n"

		def duplicate(body):
			"""Identify both destroy registrations even through aliases."""
			source.write_text(head + body)
			result = subprocess.run([driver, "expand", source, "--report", report], capture_output=True, timeout=15)
			# Distinguish ordinary errors from crashes and silent acceptance.
			if result.returncode != 1 or result.stdout:
				sys.exit(f"native_builtin_destroy: unexpected result {body} {result}")
			error = json.loads(report.read_bytes(), object_pairs_hook=unique)["diagnostics"][0]
			# The role or operand must be actionable in its own file.
			if error["code"] != "duplicate_builtin" or error["location"]["path"] != str(source) or not error.get("help"):
				sys.exit(f"native_builtin_destroy: expected duplicate_builtin for {body}, got {error}")
			sites = [error["location"], error["related"]["location"]]
			# Distinguish the primary marker from its earlier counterpart.
			if sites[0]["range"][0] <= sites[1]["range"][0] or any(selected(source.read_bytes(), site) != role.strip() for site in sites):
				sys.exit(f"native_builtin_destroy: incorrect markers {error}")

		duplicate(role + role + drop)
		duplicate(role + drop + role + "declare void @other(&ref %Alias)\n")
		duplicate(pair + "&generic T\n" + role + "declare void @first(&ref %Pair(T, i32))\n"
			+ role + "&generic U\ndeclare void @second(&ref %Pair(i64, U))\n")

		# Repeated variables constrain siblings. Disjoint applications can still use convention.
		source.write_text(pair + "&generic A\n%Twice = &alias %Pair(A, A)\n"
			+ "&generic T\n" + role + "declare void @same(&ref %Twice(T))\n"
			# Overlap with Twice would require the impossible finite type U = ptr(U).
			+ role + "&generic U\ndeclare void @linked(&ref %Pair(U, ptr(U)))\n"
			+ role + "declare void @mixed(&ref %Pair(i32, i64))\n"
			+ "declare void @pair.destroy(&ref %Pair(i64, i32))\n"
			+ "define void @test(&ref %Pair(i32, i32) ~a, &ref %Pair(i32, i64) ~b, &ref %Pair(i64, i32) ~c, &ref %Pair(i32, ptr(i32)) ~d) {\n"
			+ " ~a.destroy()\n ~b.destroy()\n ~c.destroy()\n ~d.destroy()\n &ret\n}\n")
		ir = subprocess.check_output([driver, "expand", source], timeout=15)
		# Each receiver selects exactly one target.
		if any(ir.count(b"call void @" + name + b"(") != 1 for name in (b"same", b"mixed", b"linked", b"pair.destroy")):
			sys.exit(f"native_builtin_destroy: wrong receiver selection {ir!r}")
