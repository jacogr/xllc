# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Compare fixed integer extension contracts across both translators and C."""

import platform
from pathlib import Path
import shlex
import sys

from runner.discovery import _rows
from runner.operations import Operations, bootstrap_api


def native_extensions(job):
	"""Check exact IR even on hosts where the C ABI ignores upper bits."""
	group = job.group
	ops = Operations(job, group.case(group.name))
	base = group.fixture / "fixtures" / group.name
	root, api = base / "main.xlls", base / "api.xlls"
	driver = bootstrap_api()
	translations = {
		"native": ops.expand(root, "-I", api),
		"bootstrap": driver.expand(driver.read_module(root, registrations=[api])),
	}
	clang = ops.config.tools["clang"]
	# Linux AArch64 uses unextended C short and char slots. Verify IR there
	# without linking it to an object with a different calling convention.
	link = sys.platform == "darwin" or platform.machine() == "x86_64"
	if link:
		# Compile the C side separately so the optimizer cannot erase the boundary.
		ops.run("object", [clang, "-std=c11", "-O2", "-c", base / "probe.c", "-o", "probe.o"])
	# Use each translation independently against the same physical symbol.
	for stage, ir in translations.items():
		# Execution alone cannot distinguish every missing extension.
		for expected in (
			b"declare zeroext i16 @probe(i16 zeroext, i8 signext)",
			b"define signext i8 @delta(i8 signext %x)", b"ret i8 %x",
			b"define zeroext i1 @enabled(i1 zeroext %x)", b"ret i1 %x",
			b"call zeroext i1 @enabled(i1 zeroext true)",
			b"call signext i8 @delta(i8 signext -7)",
			b"call zeroext i16 @probe(i16 zeroext 65535, i8 signext %step)",
		):
			if ir.count(expected) != 1:
				# Duplicate calls and missing attributes both change the contract.
				sys.exit(f"{stage}: expected one {expected!r} in {ir!r}")
		bc = ops.compile_ir(ir, stage + ".bc")
		if link:
			# Match the linker settings used for other host executables.
			flags = shlex.split(ops.config.env.get("LDFLAGS", ""))
			ops.run("link", [clang, *flags, "-O2", bc, "probe.o", "-o", stage])
			ops.run("execute", [ops.case.cwd / stage], stdout=b"", stderr=b"")

	source = ops.case.cwd / "bad.xlls"
	rows = _rows(Path(__file__).with_name("native_extensions.tsv"))
	if not rows:
		# A missing table would silently disable every negative ABI check.
		sys.exit("missing extension rejection cases")
	for line, code, header in rows:
		# Keep the failing command tied to its source row for replay.
		ops.line = line
		if code == "conflicting_import":
			# Force activation against the existing physical declaration.
			body = root.read_bytes()
			reason = "conflicting extension attributes"
		else:
			# Force a direct call, with the same alias available for either slot.
			header = "%Small = &alias i16\n" + header
			body = b"define void @caller() {\n @bad(0)\n ret void\n}\n"
			reason = "unavailable shorthand signature"
		source.write_bytes(header.encode() + b"\n" + body)
		result = ops.expansion(source, "-I", api, status=1, stderr=None)
		if f"error[{code}]".encode() not in result.stderr:
			# An unrelated parse failure cannot prove the ABI guard ran.
			sys.exit(f"{header!r}: {result.stderr!r}")
		try:
			driver.expand(driver.read_module(source, registrations=[api]))
		except ValueError as error:
			# Both translators must reject the same contract before LLVM sees it.
			if reason not in str(error):
				# Preserve unexpected failures with their original traceback.
				raise
		else:
			# Success here would allow a call with a different ABI.
			sys.exit(f"bootstrap accepted {header!r}")

	ops.line = None
	# A plain function pointer cannot preserve declaration-only attributes.
	source.write_bytes(b"declare zeroext i16 @f(i16 signext)\ndeclare void @take(ptr(i16 (i16)))\n"
		b"define void @caller() {\n @take(@f)\n ret void\n}\n")
	result = ops.expansion(source, status=1, stderr=None)
	if b"error[incompatible_callback]" not in result.stderr or b"got zeroext i16 (i16 signext)" not in result.stderr:
		# The message must distinguish contracts even when the widths match.
		sys.exit(f"unexpected callback diagnostic: {result.stderr!r}")
