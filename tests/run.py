# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

import os
from pathlib import Path
import subprocess
import sys


compiler = os.environ.get("COMPILER", "bootstrap/xllc.py")
llvm = Path(os.environ.get("LLVM_BIN", ""))
build = Path("build")


def plain():
	"""Run unoptimized bitcode to check the selected compiler's build interface."""
	output = build / "plain.bc"
	subprocess.run([compiler, "build", "tests/run/plain.xlls", "-o", output], check=True)
	status = subprocess.run([llvm / "lli", output]).returncode
	if status != 42:
		# A zero exit would also be incorrect for this fixture.
		sys.exit(f"plain: expected 42, got {status}")


def assembly_error():
	"""Check that the driver forwards a real assembler diagnostic unchanged."""
	source = build / "invalid.xlls"
	source.write_bytes(b"invalid IR\n")
	output = build / "invalid.bc"
	expected = subprocess.run([llvm / "llvm-as", "-o", output],
		input=source.read_bytes(), stderr=subprocess.PIPE)
	actual = subprocess.run([compiler, "build", source, "-o", output], stderr=subprocess.PIPE)
	if not actual.returncode or not expected.stderr or actual.stderr != expected.stderr:
		# An unrelated driver failure must not count as an assembler rejection.
		sys.exit(f"assembly_error: expected llvm-as failure, got {actual.returncode}, {actual.stderr!r}")


def main():
	"""Select tests by name substring and keep all generated files together."""
	build.mkdir(exist_ok=True)
	selection = os.environ.get("TEST", "")
	count = 0
	for test in (plain, assembly_error):
		# Skip unrelated cases so targeted runs need only their own tools.
		if selection not in test.__name__:
			continue
		test()
		print(f"PASS {test.__name__}")
		count += 1
	if not count:
		# A misspelled filter should never give a green build.
		sys.exit(f"No tests matched {selection!r}")


if __name__ == "__main__":
	# Only command-line invocation should create artifacts.
	main()
