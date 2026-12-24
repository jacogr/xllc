# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Adapt discovered legacy rows without changing the owning procedure's commands."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import sys

from .operations import compile_ir
from .support import build, llvm


@dataclass(frozen=True)
class Table:
	"""The same ordered rows supply both qualified selectors and execution."""

	path: Path
	rows: tuple
	selectors: tuple


# Legacy checks call helpers at different depths and retain their original signatures.
_pending = ContextVar("legacy_tables")


@contextmanager
def owner(tables):
	"""Bind only this job's tables and require exactly one consumer per table."""
	pending = {table.path.absolute(): table.rows for table in tables}
	token = _pending.set(pending)
	try:
		yield
		if pending:
			# A successful procedure must never drop an entire manifest.
			raise ValueError(f"unconsumed legacy tables: {list(pending)}")
	finally:
		# Failed or nested invocations must not leak ownership into later jobs.
		_pending.reset(token)


def _take(path):
	"""Use the discovery snapshot, rejecting duplicate or cross-owner reads."""
	rows = _pending.get({}).pop(path.absolute(), None)
	if rows is None:
		# A missing claim cannot authorize a second filesystem scan.
		raise ValueError(f"unowned or repeated legacy table: {path}")
	return rows


def executions(group):
	"""Yield source paths in table order, leaving inherited LLVM streams untouched."""
	table = Path("tests/fixtures") / group.removeprefix("native_") / "execute.tsv"
	for number, path, *fields in _take(table):
		# Discovery already requires a nonempty table with distinct file stems.
		source = Path(path)
		if (len(fields) != 1 or not re.fullmatch("[0-9]{1,3}", fields[0]) or int(fields[0]) > 255
				or source.suffix != ".xlls" or not source.is_file()):
			# Only literal source paths and process exit bytes belong in this adapter.
			raise ValueError(f"{group}: {table}:{number} invalid fixture {path!r}")
		yield source, int(fields[0])


def case_diagnostics(group, folder, sources):
	"""Pair every rejection with its legacy code and literal selection or sentinel."""
	path = folder / "diagnostics.tsv"
	expected = {}
	for number, name, *fields in _take(path):
		# Some owners consume successful snippets before checking the rejection set.
		if (len(fields) != 2 or not re.fullmatch("[a-z][a-z0-9-]*", name)
				or not re.fullmatch("[a-z][a-z0-9_]*", fields[0]) or not fields[1].strip()):
			# Reject malformed rows before matching diagnostics by name.
			raise ValueError(f"{group}: {path}:{number} malformed diagnostic {name!r}")
		expected[name] = tuple(fields)
	if sources.keys() != expected.keys():
		# Both directions matter when a snippet is renamed.
		raise ValueError(f"{group}: {folder} missing expectations {sorted(sources.keys() - expected.keys())}, "
			f"missing inputs {sorted(expected.keys() - sources.keys())}")
	return expected


def execute_fixture(group, source, program, expected):
	"""Expand once and ask the selected LLVM tools to compile and run those bytes."""
	context = f"{group}: {source}"
	try:
		result = subprocess.run([build / "xllc", "expand", source], capture_output=True, timeout=15)
		if result.returncode or result.stderr:
			# Even a successful expansion must stay silent on stderr.
			sys.exit(f"{context} expansion exited {result.returncode}: {result.stderr!r}")
		compile_ir(result.stdout, program)
		status = subprocess.run([llvm / "lli", program], timeout=10).returncode
	except (OSError, subprocess.SubprocessError) as exc:
		# Include the original fixture when LLVM only sees the intermediate file.
		sys.exit(f"{context} failed: {exc}")
	if status != expected:
		# A negative status indicates termination by a signal.
		sys.exit(f"{context} expected exit {expected}, got {status}")
	return result.stdout


def execute_fixtures(group, program):
	"""Run the group's source paths in table order, keyed by their file stems."""
	return {source.stem: execute_fixture(group, source, program, status)
		for source, status in executions(group)}
