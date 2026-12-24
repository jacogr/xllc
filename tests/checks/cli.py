# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check native command-line responses against the build asset and usage vectors."""

from pathlib import Path
import re
import subprocess
import sys

from runner.discovery import _rows
from runner.profiles import _arguments
from runner_support import build


def usage_vectors(group):
	"""Read ordered CLI expectations and preserve empty command-line arguments."""
	# The source-only development test copies checks without the discovery tree.
	table = Path(__file__).with_name(f"{group}.tsv")
	rows = _rows(table)
	if not rows:
		# An empty table must not silently drop all usage checks.
		sys.exit(f"{group}: no usage vectors in {table}")
	for line, code, vector in rows:
		if not code.strip():
			# Empty expectations would match any diagnostic or omit the required path.
			sys.exit(f"{group}: {table}:{line}: missing CLI expectation")
		# Keep the raw argument boundaries, including the empty command.
		yield line, code, _arguments((vector,), table.parent)


def native_cli():
	"""Check the native driver's exit status and keep both output streams distinct."""
	driver = build / "xllc"
	version = (build / "version.txt").read_bytes()
	if not re.fullmatch(rb"[0-9]{6}\.[0-9]{4}-[0-9a-f]{7}\n", version):
		# Reject a malformed asset even if the driver faithfully reproduces it.
		sys.exit(f"native_cli: malformed version: {version!r}")
	help_parts = (b"Usage: xllc", b"inspect input.xlls", b"expand input.xlls", b"check input.xlls [--json]",
		b"build input.xlls -o output.bc", b"no default headers", b"--help", b"--version",
		b"--target=TRIPLE", b"--emit=wasm with wasm32-unknown-unknown", b"exe with a compatible host",
		b"--link-arg=-Wl,--export=NAME", b"--export-if-defined=NAME",
		b"Verify LLVM IR through Clang", b"CLANG, then LLVM_BIN/clang, then clang on PATH")
	for option in ("--help", "--version"):
		# Each standalone option must produce its own response on stdout alone.
		result = subprocess.run([driver, option], capture_output=True)
		matches = (result.stdout == b"xllc 0.0." + version if option == "--version"
			else all(part in result.stdout for part in help_parts))
		if result.returncode or result.stderr or not matches:
			# Include both streams so linker or runtime failures remain visible.
			sys.exit(f"native_cli: unexpected {option} response: {result}")

	for line, code, args in usage_vectors("native_cli"):
		# Each usage failure must identify the expected diagnostic before the help text.
		result = subprocess.run([driver, *args], capture_output=True)
		prefix = f"xllc: error[{code}]: ".encode()
		if result.returncode != 2 or result.stdout or b"Usage: xllc" not in result.stderr or not result.stderr.startswith(prefix):
			# A crash or silent failure cannot substitute for actionable guidance.
			sys.exit(f"native_cli: native_cli.tsv:{line}: unexpected usage response: {result}")
