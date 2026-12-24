# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Native inspection, symbol navigation and authored references."""

import os
from pathlib import Path
import subprocess
import sys

from checks.references import native_inspect_literal_refs, native_inspect_refs, native_inspect_type_refs
from checks.symbols import native_inspect_symbol
from checks.usage import native_inspect_usage
from runner.operations import binding_args
from runner.plan import groups
from runner.profiles import snippets
from runner.reproduction import compiler_root
from runner.support import build, inspect_json, project_headers, selected


def registered():
	"""Preserve selector order and opt in only the two catalogue consumers."""
	return (
		*groups(native_inspect, native=True, bindings=True, context=True),
		*groups(native_inspect_usage, native=True),
		*groups(native_inspect_symbol, native=True, bindings=True),
		*groups(native_inspect_refs, native_inspect_type_refs, native=True),
		*groups(native_inspect_literal_refs, native=True, context=True),
	)


def native_inspect(job):
	"""Run only the native executable with no LLVM tools on the search path."""
	driver = build / "xllc"
	env = {**os.environ, "PATH": str(build / "no-tools"), "LLVM_BIN": str(build / "no-tools")}

	def inspect(path):
		"""Collect the inventory and diagnostics independently for each invocation."""
		return subprocess.run([driver, "inspect", path, *binding_args()], env=env, capture_output=True, timeout=15)

	result = inspect(compiler_root)
	if result.returncode or result.stderr:
		# Self-inspection should succeed without compiler or assembler diagnostics.
		sys.exit(f"native_inspect: compiler root failed: {result.stderr!r}")
	compiler_doc = inspect_json(compiler_root)
	# Match the selected provider without treating virtual paths as checkout files.
	headers = project_headers()
	if str(headers["errno.h"]) not in compiler_doc["sources"]:
		# The shared wrapper selects the host accessor through the errno header.
		sys.exit("native_inspect: missing errno binding")
	# The driver shares usage reporting without pulling in the CLI dispatcher.
	driver_sources = inspect_json(Path("src/commands/driver.xlls"))["sources"]
	if str(Path("src/cli.xlls").resolve()) in driver_sources:
		# Including the dispatcher would introduce a cycle and mask missing dependencies.
		sys.exit("native_inspect: command driver depends on the CLI dispatcher")
	# Match each text anchor to its original declaration in the JSON index.
	anchors = {(compiler_doc["sources"][item["source"]], item["name"]) for item in compiler_doc["declarations"]}
	for source, name, entry in (
		("lib/platform.xlls", "@system.errno", "define internal @system.errno -> i32"),
		(headers["string.h"], "@strcmp", "declare external @strcmp -> i32"),
		("lib/buffer.xlls", "%Buffer", "&struct %Buffer"),
		("lib/buffer.xlls", "@buffer.append", "define internal @buffer.append -> i1"),
		("module/type.xlls", "Type", "Type.Pointer = 2"),
		("commands/usage.xlls", "Status.Usage", "&const Status.Usage = 2"),
		("commands/usage.xlls", "@cli.usage", "define internal @cli.usage -> i32"),
		("xllc.xlls", "@main", "define external @main -> i32"),
	):
		# Check the originating file without pinning compiler line numbers.
		path = str(source if isinstance(source, Path) else (Path("src") / source).resolve()).encode() + b":"
		rows = [row for row in result.stdout.splitlines() if row.lstrip().startswith(path) and row.endswith(entry.encode())]
		if len(rows) != 1 or (path[:-1].decode(), name) not in anchors:
			# Shared includes must appear exactly once.
			sys.exit(f"native_inspect: expected one {entry!r} in {source}, got {rows!r}")

	folder = job.group.fixture / "fixtures/native_inspect"
	work = job.group.work
	root = work / "inspect.xlls"
	child = work / "inspect-child.xlls"
	# Materialize the two bodies without fixture headers so all byte ranges stay exact.
	sources = snippets(folder / "cases.xlls")
	root.write_bytes(sources[root.name])
	child.write_bytes(sources[child.name])
	# Expand the fixture-relative paths without normalizing actual driver output.
	expected = (folder / "inventory.stdout").read_bytes().replace(b"./", os.fsencode(work) + b"/")
	result = inspect(root)
	if result.returncode or result.stderr or result.stdout != expected:
		# Exact rows check locations, interleaved includes and skipped body expressions.
		sys.exit(f"native_inspect: unexpected inventory: {result}")
	doc = inspect_json(root)
	if doc["sources"] != [str(root), str(child)]:
		# Neither direction of the cycle should introduce another source identity.
		sys.exit(f"native_inspect: unexpected sources: {doc['sources']}")
	edges = doc["edges"]
	if [(e["source"], e["provider_source"], e["kind"]) for e in edges] != [(0, 1, "include"), (1, 0, "include")]:
		# Each file includes the other exactly once.
		sys.exit(f"native_inspect: unexpected includes: {edges}")
	for edge, source, target in zip(edges, (root, child), (child, root)):
		# Resolve each range against the declaring file's original bytes.
		if selected(sources[source.name], edge) != f'&include "{target.name}"':
			sys.exit(f"native_inspect: wrong include range: {edge}")
	items = doc["declarations"]
	# The two include edges precede declaration rows in the text inventory.
	rows = [line for line in expected.decode().splitlines()[len(edges):] if line.startswith((str(root), str(child)))]
	if len(rows) != len(items) or any(item["name"] not in row for item, row in zip(items, rows)):
		# Top-level rows exclude indented children and multiline layout continuations.
		sys.exit(f"inventory differs between renderers: {items}")
	members = items[1]["members"]
	if ([(m["name"], m["value"]) for m in members] != [("Base", "8"), ("Next", "9")] or
			selected(sources[child.name], members[0]) != "Base = 8" or selected(sources[child.name], members[1], "name_range") != "Next" or
			items[2]["rhs"] != "opaque" or [item["linkage"] for item in items[4:7]] != ["external", "internal", "private"] or
			[item["storage"] for item in items[10:13]] != ["global", "alias", "ifunc"] or
			[arg["mode"] for arg in items[-1]["parameters"]] != ["ordinary", "mutable", "&ref", "ordinary"] or
			not items[-1]["definition"] or items[-1]["linkage"] != "external"):
		# Structured values must preserve the same modes, storage and member order.
		sys.exit(f"unexpected JSON interfaces: {items}")
	# A read-only stdout descriptor forces a write error without a broken pipe.
	with open(os.devnull, "rb") as readonly:
		result = subprocess.run([driver, "inspect", root], env=env, stdout=readonly, stderr=subprocess.PIPE, timeout=15)
	if result.returncode != 1 or b"xllc: error[output_write_failed]: cannot write inspection output" not in result.stderr:
		# A complete inventory in memory cannot mask a stream failure.
		sys.exit(f"native_inspect: unexpected write failure: {result}")
	bad = work / "inspect-invalid.xlls"
	for header, message in (
		("declare void @f()\n@f = private\n  constant i8 1", b":3:1: error[conflicting_global_and_function]"),
		("declare @bad()", b":2:1: error[missing_return_type]: missing function name or return type"),
		("declare external @bad()", b":2:18: error[missing_return_type]: missing return type"),
		("private %Bad = &type { x: i32 }", b":2:16: error[removed_record_type]: use &struct"),
		("%Bad &struct { x: i32 }", b":2:6: error[missing_equals]: expected '=' before &struct"),
		("%Bad &struct", b":2:6: error[missing_equals]: expected '=' before &struct"),
		("define void @bad(&ref i8 %x) {}", b":2:26: error[invalid_reference_binding]: expected mutable reference binding"),
		("declare ptr(%Absent) @bad()", b":2:13: error[unknown_named_type]: unknown named type"),
	):
		# Neither collection nor resolution errors may leak an inventory prefix.
		bad.write_text("&const Before = 1\n" + header + "\n")
		result = inspect(bad)
		if result.returncode != 1 or result.stdout or message not in result.stderr or b"help:" not in result.stderr:
			# Require a source diagnostic on stderr and a failing exit status.
			sys.exit(f"native_inspect: unexpected failure for {header!r}: {result}")
