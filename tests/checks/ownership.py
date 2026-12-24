# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Ownership transfers, cleanup ordering and physical slot lifetimes."""

import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

from runner.operations import binding_args, compile_ir, report, unique
from runner.profiles import snippets
from runner.rejections import cases as rejection_cases, check_type_rejection
from runner.support import build, llvm, optimize_host, selected


driver = build / "xllc"
fixtures = Path("tests/fixtures")


def run_cleanup(job, group, ir):
	"""Use the inspected expansion for both original and optimized cleanup traces."""
	stem = group.removeprefix("native_").replace("_", "-")
	program = build / f"{stem}.bc"
	optimized = build / f"{stem}-opt.bc"
	compile_ir(ir, program, timeout=15)
	optimize_host(job, program, optimized)
	for binary in (program, optimized):
		# Each violated acquisition or transfer invariant has a distinct exit code.
		result = subprocess.run([llvm / "lli", binary], timeout=15)
		if result.returncode != 42:
			# Identify which form changed the observable cleanup trace.
			sys.exit(f"{group}: {binary} returned {result.returncode}")
	return program


def check_transfers(group, source):
	"""Disambiguate a rejected use from its earlier borrow, move or provisional reservation."""
	folder = fixtures / group.removeprefix("native_")
	inputs, expected = rejection_cases(group, folder)
	locations = json.loads((folder / "locations.json").read_bytes(), object_pairs_hook=unique)
	if locations.keys() - inputs.keys():
		# A renamed case must not strand its related-location assertion.
		sys.exit(f"{group}: missing cases for {locations.keys() - inputs.keys()}")
	for name, body in inputs.items():
		sites = locations.get(name, {})
		if sites.keys() - {"position", "origin"}:
			# A misspelling must not silently skip a location check.
			sys.exit(f"{group}: unknown location field for {name}: {sites}")
		position = tuple(sites["position"]) if "position" in sites else None
		origin = None
		if "origin" in sites:
			# The shared validator compares one-based line and byte column pairs.
			spelling, point = sites["origin"]
			origin = spelling, tuple(point)
		check_type_rejection(driver, source, name, body, *expected[name], position=position, origin=origin)


def application(template, element):
	"""Vary only the element of the box under test."""
	if template.count(b"%Box(E)") != 1:
		# Neither a missing placeholder nor multiple substitutions isolates one application.
		sys.exit(f"native_owned_bindings: expected one %Box(E) in {template!r}")
	return template.replace(b"%Box(E)", b"%Box(" + element.encode() + b")")


def check_applications(source, program):
	"""Compare synthetic destruction with ordinary membership on the same applications."""
	folder = fixtures / "owned_bindings"
	parts = snippets(folder / "applications.xlls")
	expected = json.loads((folder / "applications.json").read_bytes(), object_pairs_hook=unique)
	base = parts["base"]

	# Two bound operations can share a slot number while using distinct contexts.
	source.write_bytes(base + parts["touch"])
	control = subprocess.check_output([driver, "expand", source], timeout=15)
	if re.findall(rb"call void %\S+\(ptr %\S+, ptr %xllc\.impl\.(\d+)\)", control) != [b"1", b"0"]:
		# The ordinary method runs first and automatic destruction follows it.
		sys.exit(f"native_owned_bindings: wrong dispatch contexts: {control!r}")
	source.write_bytes(base + parts["destroy"])
	result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
	error, = report(result, 1)["diagnostics"]
	code, site = expected["duplicate"]
	if error["code"] != code or selected(source.read_bytes(), error["location"]) != site:
		# Only the destroy role consumes this tracked generic receiver.
		sys.exit(f"native_owned_bindings: missing bound destruction conflict: {error}")

	if not expected["applications"] or not expected["link"]:
		# Keep both access checking and direct, unoptimized linking covered.
		sys.exit("native_owned_bindings: empty application or link cases")
	for name, (declarations, invalid, valid, code) in expected["applications"].items():
		# Use the same declarations for both the owner and the ordinary constraint.
		for mode in ("own", "constraint"):
			site = expected["sites"][mode]
			probe = base + b"".join(parts[key] for key in declarations) + parts[mode]
			source.write_bytes(application(probe, invalid))
			result = subprocess.run([driver, "check", source, "--json"], capture_output=True, timeout=15)
			error, = report(result, 1)["diagnostics"]
			if error["code"] != code or selected(source.read_bytes(), error["location"]) != site or not error.get("help"):
				# Synthetic destruction must preserve the same access and membership requirements.
				sys.exit(f"native_owned_bindings: {name}/{mode} expected {code} at {site!r}: {error}")
			source.write_bytes(application(probe, valid))
			control = subprocess.check_output([driver, "expand", source], timeout=15)
			compile_ir(control, program, timeout=15)
			if mode == "own" and b"call void @drop(ptr " not in control.split(b"define void @test()", 1)[1].split(b"\n}", 1)[0]:
				# Checking an association must preserve the direct destructor ABI.
				sys.exit(f"native_owned_bindings: missing direct destructor: {control!r}")

	# A bound on the association alone must not reference the declaration-only leaf.
	link = [os.environ.get("CLANG") or str(llvm / "clang"), *shlex.split(os.environ.get("LDFLAGS", ""))]
	executable = build / "owner-subset"
	for element in expected["link"]:
		# The nested form must validate recursively without constructing either table.
		source.write_bytes(base + parts["subset"] + application(parts["link"], element))
		control = subprocess.check_output([driver, "expand", source], timeout=15)
		if b"@.xllc.table." in control or b"@.xllc.adapter." in control or b"call void @leaf(" in control:
			# Check the emitted symbols even on targets whose linker discards unused functions.
			sys.exit(f"native_owned_bindings: unexpected witness for {element}: {control!r}")
		compile_ir(control, program, timeout=15)
		# Link without optimization so dead code removal cannot hide an unresolved symbol.
		subprocess.run([*link, "-O0", program, "-o", executable], check=True, timeout=30)
		subprocess.run([executable], check=True, timeout=15)


def native_owned_bindings(job):
	"""Verify acquisition, lexical ordering and physical destructor calls."""
	path = Path("tests/native/owned_bindings.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	local = ir.split(b"define internal i32 @local(", 1)[1].split(b"\n}", 1)[0]
	if (local.count(b"alloca i1") != 3 or local.count(b"load i1, ptr") != 3
			or local.count(b"store i1 true") != 3 or local.count(b"store i1 false") != 3
			or local.count(b'call void @"release resource"') != 2 or local.count(b"call void @release_box(") != 1):
		# Each explicit or inferred owner has one private flag, never the ordinary copy.
		sys.exit(f"native_owned_bindings: unexpected local cleanup: {local!r}")
	loop = ir.split(b"define internal void @loop(", 1)[1].split(b"\n}", 1)[0]
	if (loop.count(b"alloca i1") != 1 or loop.count(b"store i1 true") != 1
			or loop.find(b"alloca i1") > loop.find(b"call i1 @next(")
			or loop.find(b"store i1 true") < loop.find(b"br i1")):
		# Allocation belongs to entry while activation belongs to the present edge.
		sys.exit(f"native_owned_bindings: unexpected loop activation: {loop!r}")
	generic = ir.split(b"define internal void @generic(", 1)[1].split(b"\n}", 1)[0]
	if not re.search(rb"call void %\S+\(ptr %\S+, ptr %xllc.impl.0\)", generic):
		# Erased destruction borrows the bound slot and its original context.
		sys.exit(f"native_owned_bindings: missing destroy context: {generic!r}")

	program = run_cleanup(job, "native_owned_bindings", ir)
	source = build / "owner-cases.xlls"
	check_applications(source, program)
	check_transfers("native_owned_bindings", source)


def native_owner_moves(job):
	"""Verify whole transfers, reachable joins and registration reuse."""
	path = Path("tests/native/owner_moves.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	restore = ir.split(b"define internal i1 @restore(", 1)[1].split(b"\n}", 1)[0]
	if restore.count(b"alloca i1") != 2 or restore.count(b"store i1 true") != 3:
		# Three acquisitions share two registrations and two active flags.
		sys.exit(f"native_owner_moves: unexpected flags: {restore!r}")

	run_cleanup(job, "native_owner_moves", ir)
	check_transfers("native_owner_moves", build / "move-cases.xlls")


def native_owner_parameters(job):
	"""Verify entry commitments, grouped acceptance and retry cleanup."""
	path = Path("tests/native/owner_parameters.xlls")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	forward = ir.split(b"define internal i1 @forward(", 1)[1].split(b"\n}", 1)[0]
	if forward.count(b"%Resource %xllc.arg.") < 2 or b"alloca i1" in forward or b'@"release resource"' in forward:
		# Provisional forwarding uses ordinary payloads without competing cleanup.
		sys.exit(f"native_owner_parameters: unexpected provisional ABI: {forward!r}")

	run_cleanup(job, "native_owner_parameters", ir)
	check_transfers("native_owner_parameters", build / "transfer-cases.xlls")


def native_owner_slots(job):
	"""Verify external slot lifetimes, overlapping relocation and return preservation."""
	path = Path("tests/native/owner_slots.xlls")
	ir = subprocess.check_output([driver, "expand", path, *binding_args()], timeout=15)
	install = ir.split(b"define internal i1 @install(", 1)[1].split(b"\n}", 1)[0]
	dst = re.search(rb"(%\S+) = getelementptr %Resource, ptr %dst,", install)
	tmp = re.search(rb"call i1 @acquire\(ptr (%\S+),", install)
	if not dst or not tmp or dst[1] == tmp[1] or install.count(b"call i64 @index(") != 1:
		# The fallible producer must have private storage and a single captured target.
		sys.exit(f"native_owner_slots: unsafe result publication: {install!r}")
	remove = ir.split(b"define internal i1 @slots.remove(", 1)[1].split(b"\n}", 1)[0]
	if remove.count(b"call void @llvm.memmove.") != 2 or b"alloca i1" in remove:
		# Erased relocation and return each copy once without an intermediate owner.
		sys.exit(f"native_owner_slots: unexpected erased transfer: {remove!r}")

	run_cleanup(job, "native_owner_slots", ir)
	check_transfers("native_owner_slots", build / "slot-cases.xlls")
