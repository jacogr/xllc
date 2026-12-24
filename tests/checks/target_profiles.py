# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Compare the internal static registry with independent Clang layouts."""

from pathlib import Path
import platform
import re
import sys

from runner.operations import Operations


def native_profiles(job):
	"""Check target identity separately from ABI equivalence and host defaults."""
	ops = Operations(job, job.group.case("profiles"))
	program = ops.compile_bc("native/native_profiles.xlls", Path("profiles.bc"))
	clang = ops.config.tools["clang"]

	def layout(triple):
		"""Ask the test toolchain for one ABI without headers, linking or execution."""
		ir = ops.run("layout", [clang, "-target", triple, "-x", "c", "-", "-S", "-emit-llvm", "-o", "-"]).stdout
		match = re.search(rb'^target datalayout = "([^"]+)"$', ir, re.M)
		if not match:
			# Missing evidence cannot validate a registered ABI.
			sys.exit(f"native_profiles: no layout for {triple} from {clang}")
		return match[1].decode("ascii")

	arch = {"arm64": "aarch64"}.get(platform.machine(), platform.machine())
	wasm = "wasm32-unknown-unknown"
	darwin = layout("arm64-apple-macosx14.0.0")
	cases = {
		"": ("", sys.platform, arch, "64", ""),
		wasm: (wasm, "unknown", "wasm32", "32", layout(wasm)),
	}
	for cpu in ("aarch64", "x86_64"):
		# The vendors share a layout but must still conflict when selecting a triple.
		gnu = layout(f"{cpu}-unknown-linux-gnu")
		for vendor in ("", "unknown-", "pc-"):
			# Only an omitted vendor is filled in.
			prefix = f"{cpu}-{vendor}linux"
			canonical = f"{cpu}-{vendor or 'unknown-'}linux"
			cases[prefix + "-gnu"] = (canonical + "-gnu", "linux", cpu, "64", gnu)
			cases[prefix + "-musl"] = (canonical + "-musl", "", "", "", "")
			cases[prefix] = (prefix, "", "", "", "")
	for cpu in ("arm64", "aarch64"):
		# Preserve distinct deployment versions even when aliases and padding agree.
		for os_name in ("macos", "macosx"):
			for version, padded in (("14", "14.0.0"), ("14.4", "14.4.0"), ("14.4.1", "14.4.1")):
				cases[f"{cpu}-apple-{os_name}{version}"] = (
					"arm64-apple-macosx" + padded, "darwin", "aarch64", "64", darwin)
	for opaque in ("native", "arm64-apple-darwin23", "arm64-apple-macos", "aarch64-apple-macosx",
			"arm64-apple-macosx.1", "arm64-apple-macos14.", "arm64-apple-macos14..1",
			"arm64-apple-macos14.1.2.3", "arm64-apple-macos14beta", "x86_64-apple-macos14",
			"aarch64-vendor-linux-gnu", "arm64-linux-gnu", "x86_64-linux-gnux32", "riscv64-linux-gnu"):
		# Unsupported spellings must survive without any host-derived properties.
		cases[opaque] = (opaque, "", "", "", "")
	expected = "".join("\t".join(row) + "\n" for row in cases.values())
	ops.execute(program, *cases, stdout=expected.encode(), stderr=b"")
