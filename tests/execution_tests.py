# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Expand and run native fixtures, keeping their IR for group-specific checks."""

from pathlib import Path
import subprocess
import sys

from runner_support import build, llvm


def execute_fixture(group, source, program, expected):
	"""Expand once and ask the selected LLVM tools to assemble and run those bytes."""
	context = f"{group}: {source}"
	try:
		result = subprocess.run([build / "xllc", "expand", source], capture_output=True, timeout=15)
		if result.returncode or result.stderr:
			# Even a successful expansion must stay silent on stderr.
			sys.exit(f"{context} expansion exited {result.returncode}: {result.stderr!r}")
		subprocess.run([llvm / "llvm-as", "-o", program], input=result.stdout, check=True)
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
	table = Path("tests/fixtures") / group.removeprefix("native_") / "execute.tsv"
	results = {}
	for number, row in enumerate(table.read_text().splitlines(), 1):
		if row.startswith("#"):
			# The header describes the two columns.
			continue
		path, _, status = row.partition("\t")
		source = Path(path)
		if (source.suffix != ".xlls" or not source.is_file() or source.stem in results
				or not status.isascii() or not status.isdecimal() or len(status) > 3 or int(status) > 255):
			# Each IR assertion must identify one program and one process exit status.
			sys.exit(f"{group}: {table}:{number} invalid or duplicate fixture {row!r}")
		results[source.stem] = execute_fixture(group, source, program, int(status))
	if not results:
		# An empty table would silently skip execution-only coverage.
		sys.exit(f"{group}: no fixtures in {table}")
	return results
