# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Compare collection receivers, generic append calls and allocation layouts across stages."""

import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys

from checks.bootstrap_generics import check_append, check_reserve
from runner.operations import binding_args, bootstrap, compile_ir, report, unique
from runner.rejections import cases as rejection_cases
from runner.support import build, llvm, run_example, selected


driver = build / "xllc"


def native_receivers():
	"""Compare direct and borrowed collection calls and locate rejected receivers."""
	pilot = Path("tests/fixtures/pilot")
	ir = subprocess.check_output([driver, "expand", pilot / "receiver.xlls", *binding_args()], timeout=15)
	if ir != subprocess.check_output([driver, "expand", pilot / "append.xlls", *binding_args()], timeout=15):
		# Receiver selection must preserve hidden layout operands and reference identity.
		sys.exit("native_receivers: receiver and direct append IR differ")
	check_append(ir)
	run_example("receiver", 0, pilot)

	source = build / "receiver-cases.xlls"
	sources, expected = rejection_cases("native_receivers", Path("tests/fixtures/receivers"))
	for case, body in sources.items():
		code, site = expected[case]
		source.write_text(body)
		result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
		error, = report(result, 1)["diagnostics"]
		if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
			# Each failure must identify the offending receiver or operation and a correction.
			sys.exit(f"native_receivers: {case} expected {code} at {site!r} for\n{body}got {error}")


def append_shape(ir, name, *, native):
	"""Compare generated names and equivalent failure edges in one pilot helper."""
	body = re.search(rb"^define [^\n]*@" + re.escape(name) + rb"\(.*?^\}", ir, re.M | re.S)
	if not body:
		# Require a definition even if both compilers dropped the same helper.
		sys.exit(f"native_append_parity: missing {name!r}")
	names = {}

	def rename(match):
		"""Retain each generated name's identity across definitions and uses."""
		return b"xllc." + str(names.setdefault(match[0], len(names))).encode()

	# Layout names use the binder in Python and its ordinal in native output.
	text = body[0].replace(b"%xllc.size.T", b"%xllc.size.0").replace(b"%xllc.align.T", b"%xllc.align.0")
	if name == b"array.reserve_typed":
		# Only this helper has two cleanup-free guards. Python emits both returns.
		exits = list(re.finditer(rb"^(xllc\.(?:if\.)?\d+):\n\tret i1 false\n", text, re.M))
		if len(exits) != (1 if native else 2):
			# Check the actual return blocks before comparing their predecessors.
			sys.exit("native_append_parity: unexpected reserve failure blocks")
		for block in exits:
			# Each guard must still send its negative edge to a false return.
			if text.count(b", label %" + block[1] + b"\n") != (2 if native else 1):
				# An unused return cannot stand in for a missing failure edge.
				sys.exit("native_append_parity: incorrect reserve failure target")
		if not native:
			# Redirect only the second negative edge and remove its identical return.
			first, second = exits
			text = text[:second.start()] + text[second.end():]
			text = text.replace(b", label %" + second[1] + b"\n", b", label %" + first[1] + b"\n")
	return re.sub(rb"xllc\.(?:if\.)?\d+\b", rename, text)


def native_append_parity():
	"""Run the same direct, receiver and inferred append checks through both front ends."""
	pilot = Path("tests/fixtures/pilot")
	python = runpy.run_path(bootstrap)

	def compare(*args):
		"""Python lacks inspect. Compare its compiler A and native rebuild B on the same path."""
		a = subprocess.check_output([build / "stage-1/xllc", *args, *binding_args()], timeout=15)
		b = subprocess.check_output([build / "stage-2/xllc", *args, *binding_args()], timeout=15)
		if a != b:
			# Identify the failing command without dumping the included modules.
			sys.exit(f"native_append_parity: A/B mismatch for {args}")
		return b

	baseline = {}
	for stem, snapshot, grow, push in (
		("append", "~snapshot: T", "@array.grow(&addr(~items), 1)", "@array.append(&addr(~items), &addr(~source))"),
		("receiver", "~snapshot: T", "~items.grow(1)", "~items.append(&addr(~source))"),
		("collections", "~snapshot", "~items.grow(1)", "~items.append(&addr(~source))"),
	):
		# Compare the interface across variants after accounting for the root path.
		path = pilot / (stem + ".xlls")
		root = str(path.resolve())
		text = compare("inspect", path).replace(os.fsencode(root), b"<pilot>")
		if text != baseline.setdefault("inspection", text):
			# The body spelling should have no effect on the published interface.
			sys.exit(f"native_append_parity: changed interface for {stem}")
		doc = json.loads(compare("inspect", path, "--json"), object_pairs_hook=unique)
		source = path.read_bytes()
		bodies = {d["name"]: selected(source, d, "body_range") for d in doc["declarations"]
			if doc["sources"][d["source"]] == root and "body_range" in d}
		append = bodies["@array.append"]
		if snapshot + " = ~source" not in append or grow not in append or push not in bodies["@pilot.push"]:
			# Accidentally comparing the same spelling three times would hide a regression.
			sys.exit(f"native_append_parity: wrong inspected body for {stem}")

		# Execute the exact IR being compared, including the shared failure and retry checks.
		bootstrap_ir = python["expand"](python["read_module"](path, registrations=binding_args()[1:]))
		for label, ir in (("bootstrap", bootstrap_ir), ("native", compare("expand", path))):
			# Receiver selection and local inference must add no instructions.
			if ir != baseline.setdefault(label, ir):
				sys.exit(f"native_append_parity: {label} IR changed for {stem}")
			check_append(ir)
			check_reserve(ir)
			output = build / f"append-{stem}-{label}.bc"
			compile_ir(ir, output, timeout=15)
			result = subprocess.run([llvm / "lli", output], capture_output=True, timeout=15)
			if result.returncode or result.stdout or result.stderr:
				# Exit three identifies append failure, other errors include reserve checks.
				sys.exit(f"native_append_parity: {label} {stem}: {result}")

	for name in (b"array.append", b"pilot.push", b"array.grow", b"array.reserve_typed"):
		# Preserve control flow, call arguments, layout forwarding and copy order.
		expected = append_shape(baseline["bootstrap"], name, native=False)
		if expected != append_shape(baseline["native"], name, native=True):
			# Only equivalent false returns can differ between these implementations.
			sys.exit(f"native_append_parity: bootstrap/native mismatch in {name!r}")


def native_allocation():
	"""Compare the pilot layout operands and reject mismatched output annotations."""
	path = Path("tests/fixtures/generic_allocation/allocation.xlls")
	stage1 = runpy.run_path(bootstrap)
	baseline = stage1["expand"](stage1["read_module"](path, registrations=binding_args()[1:]))
	native = subprocess.check_output([driver, "expand", path, *binding_args()], timeout=15)

	def layouts(ir, name):
		"""Collect only computed layout pairs, excluding injected raw overflow probes."""
		calls = [line for line in ir.splitlines() if b"call i1 @" + name + b"(" in line]
		return [line[line.index(b"i64 ptrtoint"):] for line in calls if b"i64 ptrtoint" in line]

	for name, record, count in ((b"arena.create", b"%Type", 1), (b"array.reserve_typed", b"%Binding", 4)):
		# Compare both operands independently of temporary names and instruction selection.
		pairs = layouts(native, name)
		if pairs != layouts(baseline, name) or sum(b"getelementptr (" + record + b"," in pair for pair in pairs) != count:
			# The two translators must agree on every inferred layout including rejected ones.
			sys.exit(f"native_allocation: incorrect layout pairs for {name!r}: {pairs!r}")

	source = build / "allocation-mismatch.xlls"
	source.write_text('&include "../tests/fixtures/pilot/typed.xlls"\n'
		'; Explicit type arguments cannot reinterpret the writable pointer slot.\n'
		'define i1 @bad(&ref %Arena ~arena, &ref ptr(i32) ~out) {\n'
		' &ret @arena.create<i8>(&addr(~arena), &addr(~out))\n}\n')
	output = build / "allocation-mismatch.ll"
	output.write_bytes(b"previous output\n")
	result = subprocess.run([driver, "expand", source, *binding_args(), "-o", output], capture_output=True, timeout=15)
	if result.returncode != 1 or result.stdout or output.read_bytes() != b"previous output\n":
		# A rejected call may not replace an earlier successful expansion.
		sys.exit(f"native_allocation: failed output preservation: {result}")
	result = subprocess.run([driver, "check", source, *binding_args(), "--json"], capture_output=True, timeout=15)
	error, = report(result, 1)["diagnostics"]
	if (error["code"] != "invalid_reference_argument" or not error.get("help")
			or selected(source.read_bytes(), error["location"]) != "&addr(~out)"):
		# Point to the actual output operand before erasing the incompatible pointees.
		sys.exit(f"native_allocation: incorrect slot diagnostic: {error}")
