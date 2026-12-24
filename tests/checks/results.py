# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check result ABI, propagation and success-scoped bindings against raw callers."""

import json
from pathlib import Path
import re
import subprocess
import sys

from checks.defer import native_conditional_defer, native_defer
from checks.owner_contracts import native_owner_contracts
from checks.ownership import native_owned_bindings, native_owner_moves, native_owner_parameters, native_owner_slots
from runner.discovery import legacy
from runner.operations import compile_ir, report, unique
from runner.plan import groups
from runner.profiles import snippets
from runner.rejections import cases as rejection_cases
from runner.support import build, llvm, optimize_host, selected


fixtures = Path("tests/fixtures")
driver = build / "xllc"


def registered():
	"""Keep result propagation, deferred cleanup and ownership checks in selector order."""
	return (
		*groups(
			legacy(native_result_producers), legacy(native_result_propagation), legacy(native_result_bindings),
			native=True
		),
		*groups(
			legacy(native_nested_propagation), legacy(native_defer), legacy(native_conditional_defer),
			legacy(native_owned_bindings), native=True, context=True
		),
		*groups(native_owner_contracts, native=True),
		*groups(legacy(native_owner_moves), legacy(native_owner_parameters), native=True, context=True),
		*groups(legacy(native_owner_slots), native=True, context=True, bindings=True),
	)


def expectations(folder):
	"""Keep one unambiguous entry per signature, call target or source example."""
	return json.loads((folder / "expected.json").read_text(), object_pairs_hook=unique)


def check_result_rejections(group, source):
	"""Require the selected producer, call or binding and an actionable correction."""
	sources, expected = rejection_cases(group, fixtures / group.removeprefix("native_"))
	for case, body in sources.items():
		code, site = expected[case]
		source.write_text(body)
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Preserve the staged source alongside failures in shared diagnostic tables.
			sys.exit(f"{group}: {case} expected {code} at {site!r} for\n{body}got {error}")


def native_result_producers():
	"""Verify the physical result ABI with an independent raw LLVM caller."""
	path = Path("tests/native/result_producers.xlls")
	data = path.read_bytes()
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	expected = expectations(fixtures / "result_producers")
	if not expected["ir"] or not expected["signatures"]:
		# Never silently skip either side of the physical and source ABI comparison.
		sys.exit("native_result_producers: empty ABI expectations")
	if data[data.index(b"define i32 @main"):] not in ir:
		# Compare the independent raw caller directly with its original bytes.
		sys.exit("native_result_producers: changed raw caller")
	for fragment in expected["ir"]:
		# Require each literal independently of the executable's exit status.
		if not fragment or fragment.encode() not in ir:
			# Surface the first ABI change before executing the fixture.
			sys.exit(f"native_result_producers: missing {fragment!r}")
	output = build / "result-producers.bc"
	compile_ir(ir, output, timeout=15)
	if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
		# The caller checks status independently of sentinels and successful payloads.
		sys.exit("native_result_producers: wrong status or publication")

	inspection = subprocess.check_output([driver, "inspect", path], text=True, timeout=15)
	index = json.loads(subprocess.check_output([driver, "inspect", path, "--json"], timeout=15))
	decls = {item["name"]: item for item in index["declarations"]}
	for name, (spelling, count) in expected["signatures"].items():
		# Inspection exposes the source payload separately from its status marker.
		fn = decls[name]
		outcome = "fallible" if spelling.startswith("!") else "optional"
		if (f"{name} -> {spelling}" not in inspection or fn["outcome"] != outcome or
				selected(data, fn, "return_range") != spelling or selected(data, fn["return"]) != spelling[1:] or
				len(fn["parameters"]) != count):
			# Hidden outputs and layout pairs must never enter source parameter lists.
			sys.exit(f"native_result_producers: wrong source signature: {fn}")

	source = build / "result-producer-cases.xlls"
	check_result_rejections("native_result_producers", source)


def native_result_propagation():
	"""Check independent outputs, early exits and single evaluation across whole calls."""
	path = Path("tests/native/result_propagation.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	caller = ir.split(b"define internal i1 @run(", 1)[1].split(b"\n}", 1)[0]
	slots = re.findall(rb"call i1 @produce\(ptr (%[^,]+),", caller)
	if len(set(slots)) != 2 or not all(slot + b" = alloca i32" in caller for slot in slots):
		# Neither the existing field nor the enclosing output is a private call slot.
		sys.exit(f"native_result_propagation: shared output: {slots}")
	if path.read_bytes().split(b"define i32 @main()", 1)[1] not in ir:
		# The native caller is independent of the managed propagation machinery.
		sys.exit("native_result_propagation: changed raw caller")

	partial = ir
	for name in (b"produce", b"copy"):
		# Simulate a foreign callee leaving partial bytes in its hidden result on failure.
		start = partial.index(b"define internal i1 @" + name + b"(")
		stop = partial.index(b"\n}", start)
		failure = partial.index(b"ret i1 false", start, stop)
		partial = partial[:failure] + b"store i8 -1, ptr %xllc.out.0\n\t" + partial[failure:]
	output = build / "result-propagation.bc"
	for program in (ir, partial):
		# The same sentinels must survive either implementation of the physical ABI.
		compile_ir(program, output, timeout=15)
		if subprocess.run([llvm / "lli", output], timeout=15).returncode != 42:
			# The fixture also distinguishes successful false, void forwarding and erased copies.
			sys.exit("native_result_propagation: incorrect publication or call count")

	source = build / "result-propagation-cases.xlls"
	check_result_rejections("native_result_propagation", source)


def native_result_bindings():
	"""Verify local outcome control flow, lexical visibility and function-wide SSA identity."""
	path = Path("tests/native/result_bindings.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	folder = fixtures / "result_bindings"
	expected = expectations(folder)
	if not expected["loads"]:
		# Execution alone cannot establish that the generated load is conditional.
		sys.exit("native_result_bindings: no expected loads")
	for target, (binding, payload) in expected["loads"].items():
		callee, name, typ = (re.escape(text.encode()) for text in (target, binding, payload))
		# The output can only be loaded in the true successor of its own call.
		pattern = (rb"(%\S+) = call i1 @" + callee + rb"\(ptr (%[^,]+),[^\n]*\n\s*"
			rb"br i1 \1, label %([^,]+), label %\S+\n\3:\s*%" + name + rb" = load " + typ + rb", ptr \2\b")
		if not re.search(pattern, ir):
			# Check the actual branch edge and slot independently of runtime values.
			sys.exit(f"native_result_bindings: premature or missing load for {binding!r}")
	program = build / "result-bindings.bc"
	compile_ir(ir, program, timeout=15)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# The scanner must recognize EOF and reject malformed input after a good prefix.
		sys.exit("native_result_bindings: wrong iteration, binding or scanner result")

	source = build / "result-binding-cases.xlls"
	check_result_rejections("native_result_bindings", source)
	check_namespaces(folder, expected["namespaces"], source, program)


def check_namespaces(folder, expected, source, program):
	"""A type can share the binding name without making the value visible outside success."""
	cases = snippets(folder / "namespaces.xlls")
	record = cases.pop("record")
	if not cases or cases.keys() != expected.keys():
		# A missing expectation must not convert an escaped value into a success case.
		sys.exit(f"native_result_bindings: namespace cases differ: {cases.keys() ^ expected.keys()}")
	for name, body in cases.items():
		case = expected[name]
		data = record + body if case["record"] else body
		source.write_bytes(data)
		if "error" not in case:
			# Type declarations and operands must survive expansion and IR compilation.
			expanded = subprocess.check_output([driver, "expand", source], timeout=15)
			compile_ir(expanded, program, timeout=15)
			continue
		code, spelling = case["error"]
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		location = error["location"]
		if (error["code"] != code or Path(location["path"]) != source.resolve() or
				location["range"][0] != data.rindex(spelling.encode()) or selected(data, location) != spelling):
			# Only the final use escapes. The earlier type and binding share its spelling.
			sys.exit(f"native_result_bindings: {name} expected {code} at final {spelling!r}: {error}")


def native_nested_propagation(job):
	"""Check nested call continuations, snapshots and placement restrictions."""
	path = Path("tests/native/nested_propagation.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	if path.read_bytes().split(b"define i32 @main()", 1)[1] not in ir:
		# The raw ABI observer must stay independent of managed argument lowering.
		sys.exit("native_nested_propagation: raw observer changed")
	for name in (b"early", b"change", b"pick"):
		# Each marked producer needs exactly one call followed by its own status test.
		pattern = rb"(%\S+) = call i1 @" + name + rb"\([^\n]*\)\n\s*br i1 \1, label %"
		if len(re.findall(pattern, ir)) != 1:
			# A payload or surrounding condition must never drive this branch.
			sys.exit(f"native_nested_propagation: missing status edge for {name!r}")
	program = build / "nested-propagation.bc"
	optimized = build / "nested-propagation-opt.bc"
	compile_ir(ir, program, timeout=15)
	optimize_host(job, program, optimized)
	for binary in (program, optimized):
		# Failure produces trace 12, success produces 1234 and returns the earlier snapshot.
		if subprocess.run([llvm / "lli", binary], timeout=15).returncode != 42:
			# The fixture also tests inference, local handling and staged native operands.
			sys.exit(f"native_nested_propagation: wrong evaluation order or publication in {binary}")

	source = build / "nested-propagation-cases.xlls"
	header = ("declare !i32 @f()\ndeclare !void @g()\ndeclare ?i32 @opt()\ndeclare i32 @regular()\n"
		"declare !i32 @outer(i32)\ndeclare i32 @consume(i32)\ndeclare i1 @cond(i32)\ndeclare void @sink(i32)\n")
	split = "%m = add i32 &(&try @f()), 1\n"
	join = "br label %done\ndone:\n%n = phi i32 [ %m, %entry ]\n&ret %n"
	fixed = "entry:\n" + split + "br label %incoming\nincoming:\n" + join.replace("%entry", "%incoming")
	for body in (fixed, "entry:\n%m = add i32 41, 1\n" + join):
		# An explicit bridge and an unsplit source block both retain their native edges.
		source.write_text(header + "define !i32 @test() {\n" + body + "\n}\n")
		output = subprocess.check_output([driver, "expand", source], timeout=15)
		if body.split("done:\n")[1].split("\n")[0].encode() not in output:
			# No generated continuation may replace the user's incoming label.
			sys.exit("native_nested_propagation: rewrote a native phi")
		compile_ir(output, program, timeout=15)
	backedge = ("entry:\nbr label %loop\nloop:\n%n = phi i32 [ 0, %entry ], [ %m, %later ]\n"
		"br label %later\nlater:\n" + split + "br label %loop")
	for body, label in (
		("entry:\n" + split + join, "%entry"),
		(split + join.replace("%entry", "%0"), "%0"),
		('"entry":\n' + split + join.replace("i32 [", "i32\n["), "%entry"),
		(backedge, "%later"),
	):
		# The incoming edge can precede its split and use a different label spelling.
		source.write_text(header + "define !i32 @test() {\n" + body + "\n}\n")
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if (error["code"] != "split_phi_predecessor" or selected(source.read_bytes(), error["location"]) != label
			or selected(source.read_bytes(), error["related"]["location"]) != "&(&try @f())" or "fresh explicit label" not in error["help"]):
			# Point to both the stale predecessor and the propagation requiring a bridge.
			sys.exit(f"native_nested_propagation: stale predecessor: {error}")

	sources, expected = rejection_cases("native_nested_propagation", fixtures / "nested_propagation")
	for case, body in sources.items():
		code, site = expected[case]
		source.write_text(body)
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Diagnostics identify the original child or the protected operand boundary.
			sys.exit(f"native_nested_propagation: {case} expected {code} at {site!r} for\n{body}got {error}")
