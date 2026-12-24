# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Selected-compiler checks for include order and module-wide constants."""

import subprocess
import sys

from runner.plan import bootstrap_fixture, groups
from runner.rejections import named_rejections
from runner.support import build, compiler, run_example


def registered():
	"""Keep the shared compiler prerequisite and bootstrap expansion in selector order."""
	return (
		*groups(include, include_missing, shared=True),
		bootstrap_fixture("constants", shared=True),
		*groups(constants_errors, shared=True),
	)


def include():
	"""Check layout placement, depth-first value order and module-wide numbering."""
	ir = run_example("include", 42)
	if not (ir.index(b"%Box =") < ir.index(b"define i32 @base()")
			< ir.index(b"define i32 @left()") < ir.index(b"define i32 @right")):
		# The record moves ahead of the shared leaf. The leaf still precedes both arms.
		sys.exit("include: wrong depth-first order")
	if (b"@left_msg = private constant ptr @.xllc.str.0" not in ir or
			b"@right_msg = private constant ptr @.xllc.str.1" not in ir):
		# Both arms must draw names from the same module counter.
		sys.exit("include: literal numbering restarted across dependencies")


def _reject(group, source, output, *, reject_traceback=False):
	"""Require the selected builder to identify the missing path or offending key."""
	path = build / source
	for name, data, (spelling,) in named_rejections(group):
		# The fixture separator is not part of the original unterminated input.
		path.write_bytes(data.removesuffix(b"\n"))
		result = subprocess.run([compiler, "build", path, "-o", build / output], stderr=subprocess.PIPE)
		if (not result.returncode or spelling.encode() not in result.stderr
				or reject_traceback and b"Traceback" in result.stderr):
			# A later assembly failure cannot stand in for the expected source diagnostic.
			sys.exit(f"{group}: {name} expected {spelling!r}, got {result.returncode}, {result.stderr!r}")


def include_missing():
	"""Require the missing dependency's requested filename."""
	_reject("include_missing", "include-missing.xlls", "missing.bc")


def constants_errors():
	"""Reject unknown or duplicate qualified keys before assembly."""
	_reject("constants_errors", "constant-error.xlls", "constant-error.bc", reject_traceback=True)
