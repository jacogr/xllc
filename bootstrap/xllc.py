#!/usr/bin/env python3
# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

import os
from pathlib import Path
import subprocess
import sys


def main(args):
	"""Assemble one in-memory module, leaving verification and diagnostics to LLVM."""
	if len(args) != 4 or args[0] != "build" or args[2] != "-o":
		# Reject other interfaces before opening either file.
		sys.exit("usage: xllc.py build input.xlls -o output.bc")

	assembler = Path(os.environ.get("LLVM_BIN", "")) / "llvm-as"
	try:
		# Plain LLVM needs no expansion. Inherit stderr and propagate the tool status.
		source = Path(args[1]).read_bytes()
		return subprocess.run([assembler, "-o", args[3]], input=source).returncode
	except OSError as error:
		# Keep file and tool launch failures concise while retaining the failing path.
		sys.exit(str(error))


if __name__ == "__main__":
	# Expose the assembler status to the calling build system.
	sys.exit(main(sys.argv[1:]))
