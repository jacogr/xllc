# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Compare the internal static registry with independent Clang layouts."""

import json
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


def native_target_header(job):
	"""Select once before descent and leave standalone LLVM headers in place."""
	ops = Operations(job, job.group.case("header"))
	work = ops.case.cwd
	main = work / "main.xlls"
	leaf = work / "leaf.ll"
	report = work / "report.json"
	output = work / "result.bc"
	wasm = "wasm32-unknown-unknown"
	flag = "--target=" + wasm
	triple = b'target triple = "wasm32-unknown-unknown"'
	layout = b'target datalayout = "e-m:e-p:32:32-p10:8:8-p20:8:8-i64:64-i128:128-n32:64-S128-ni:1:10:20"'
	opaque = b'target triple = "x86_64-linux-musl"'
	foreign = b'target datalayout = "e-p:16:16"'
	trace = work / "unexpected-launch"
	tool = work / "clang"
	tool.write_text('#!/bin/sh\necho called > "$TRACE"\nexit 1\n')
	tool.chmod(0o755)
	blocked = {"CLANG": str(tool), "LLVM_BIN": str(work), "PATH": str(work), "TRACE": str(trace)}

	def run(command, *args, error=None, compile_ir=False):
		"""Require a fresh report and exactly the expected process boundary."""
		report.write_bytes(b"old")
		result = ops.run(command, [ops.config.native, command, main, *args, "--report", report],
			status=int(error is not None), env=None if compile_ir else blocked, inputs=[main])
		doc = json.loads(report.read_bytes())
		if error and doc["diagnostics"][0]["code"] != error:
			# A missing tool cannot substitute for a preflight diagnostic.
			sys.exit(f"native_target_header: expected {error}, got {doc['diagnostics']}")
		if trace.exists() or len(doc["invocations"]) != int(compile_ir):
			# Discovery, raw expansion and invalid compilation must remain tool-free.
			sys.exit(f"native_target_header: unexpected launch {doc['invocations']}")
		if compile_ir and doc["invocations"][0]["argv"].count(flag) != 1:
			# A source-selected target must reach the same backend as an explicit one.
			sys.exit(f"native_target_header: wrong arguments {doc['invocations']}")
		return result.stdout, doc

	# A filename, comments and adjacent assignments cannot hide the effective values.
	raw = (b'; target triple = "ignored"\r\n' + opaque + foreign +
		b'source_filename="target triple"target ; comment\rtriple\x00=\r\n"wasm32-unknown-unknown"' +
		layout + b' ; final comment')
	for source, selected, options in (
		(raw, wasm, ()), (raw, wasm, (flag,)),
		(foreign + b"\n" + foreign, "", ()),
		(foreign + b"\n" + opaque, "x86_64-unknown-linux-musl", ()),
		(b'target triple = "aarch64-apple-macos14.4"\n', "arm64-apple-macosx14.4.0", ()),
	):
		# Compare the whole stream, including mixed line endings and the final byte.
		main.write_bytes(source)
		ir, doc = run("expand", *options)
		if ir != source or doc["target"]["triple"] != selected:
			sys.exit(f"native_target_header: changed header {ir!r} or selection {doc['target']}")

	# LLVM decodes hex escapes before target comparison. Emission keeps the spelling.
	escaped = triple.replace(b"wasm32", br"wasm\33\32")
	escaped_layout = layout.replace(b"e-m:", br"\65\2Dm\3a")
	header = escaped + b"\n" + escaped_layout + b"\n"
	main.write_bytes(header)
	for options in ((), (flag,)):
		# CLI agreement and raw passthrough must use the same effective profile.
		ir, doc = run("expand", *options)
		if ir != header or doc["target"]["triple"] != wasm:
			sys.exit(f"native_target_header: escaped target changed {ir!r} {doc['target']}")
	run("check", compile_ir=True)
	main.write_bytes(escaped + b'\n&cfg(arch="wasm32") { @x = global i32 1 }\n&include "leaf.ll"\n')
	leaf.write_bytes(escaped_layout)
	ir = run("expand")[0]
	if not ir.startswith(escaped_layout + b"\n" + escaped + b"\n") or b"@x = global i32 1" not in ir:
		sys.exit(f"native_target_header: escaped composition lost bytes or guard {ir!r}")
	main.write_bytes(b'&include "leaf.ll"\n')
	leaf.write_bytes(header)
	if not run("expand", flag)[0].startswith(escaped_layout + b"\n" + escaped + b"\n"):
		sys.exit("native_target_header: escaped dependency changed")

	# Source selection must govern both the binding body and the include closure.
	api = work / "api"
	api.write_bytes(b'&binding web <demo>\n&cfg(os="unknown") { declare i32 @foreign() }\n')
	main.write_bytes(triple + b'\n&cfg(pointer_width="32") &include "leaf.ll"\n'
		b'&cfg(pointer_width="64") { target triple = "ignored" }\n'
		b'&import <demo> { @foreign }\n@fn = constant ptr @foreign\n')
	leaf.write_bytes(layout + b'\n@small = global i8 1\n')
	info = json.loads(run("inspect", "-Iapi", "--json")[0])
	if {item["name"] for item in info["declarations"]} != {"@small", "@foreign", "@fn"}:
		sys.exit(f"native_target_header: wrong active inputs {info}")
	if not run("expand", "-Iapi")[0].startswith(layout + b"\n" + triple + b"\n"):
		sys.exit("native_target_header: missing composed Wasm preamble")
	leaf.write_bytes(triple)
	error = run("inspect", "-Iapi", error="duplicate_target_directive")[1]["diagnostics"][0]
	if error["location"]["path"] != str(leaf) or error["related"]["location"]["path"] != str(main):
		sys.exit(f"native_target_header: missing duplicate sites {error}")

	# A quoted import can contribute metadata even when the root was never split.
	main.write_bytes(triple + b'\n&import "leaf.ll" { @foreign }\n@fn = constant ptr @foreign\n')
	leaf.write_bytes(layout + b'\ndeclare i32 @foreign()\n')
	if not run("expand")[0].startswith(layout + b"\n" + triple + b"\n"):
		sys.exit("native_target_header: dropped imported layout")
	leaf.write_bytes(foreign + b'\ndeclare i32 @foreign()\n')
	run("inspect", error="target_mismatch")
	main.write_bytes(triple + b"\n" + triple + b'\n&import "leaf.ll" { @foreign }\n')
	run("inspect", error="duplicate_target_directive")

	# Normalize for agreement only. A matching dependency cannot select its own ABI.
	main.write_bytes(b'target triple = "x86_64-linux-gnu"\n&include "leaf.ll"\n')
	leaf.write_bytes(b'target datalayout = "wrong"\n')
	run("expand", error="target_mismatch")
	main.write_bytes(opaque + b'\n&include "leaf.ll"\n')
	leaf.write_bytes(foreign)
	ir, doc = run("expand")
	if not ir.startswith(foreign + b"\n" + opaque) or any(doc["target"][key] for key in ("os", "arch", "layout", "pointer_width")):
		sys.exit(f"native_target_header: opaque layout changed {ir!r} {doc['target']}")
	leaf.write_bytes(b"")
	if b"target datalayout" in run("expand")[0]:
		sys.exit("native_target_header: synthesized an opaque layout")
	main.write_bytes(b'&include "leaf.ll"\n')
	leaf.write_bytes(triple)
	run("inspect", error="target_mismatch")
	main.write_bytes(b'&const Before = 1\n' + triple)
	run("expand", error="target_mismatch")

	# A CLI conflict must be diagnosed before attempting registry discovery.
	main.write_bytes(opaque)
	run("inspect", flag, "-Imissing", error="target_mismatch")
	output.write_bytes(b"keep")
	for source, code in ((opaque + b"\n" + foreign, "unsupported_target_directive"),
			(b'target triple = "x86_64-linux-gnu"', "unsupported_target_directive"),
			(triple + b"\n" + foreign, "target_mismatch")):
		# Neither an unsafe layout nor an unsupported profile may reach Clang.
		main.write_bytes(source)
		run("check", error=code)
		run("build", "-o", output, error=code)
	main.write_bytes(triple + b"\n@data = global i32 1\n")
	run("build", error="unsupported_target_command")
	if output.read_bytes() != b"keep":
		sys.exit("native_target_header: failed compilation replaced output")
	run("check", compile_ir=True)
	run("build", "-o", output, compile_ir=True)
	ir = ops.run("verify", [ops.config.tools["opt"], "-S", "-passes=verify", output, "-o", "-"]).stdout
	if triple not in ir or layout not in ir:
		sys.exit(f"native_target_header: wrong compiled target {ir!r}")
	main.write_bytes(triple + b"\r\ninvalid IR\r\n")
	error = run("check", error="llvm_rejected_ir", compile_ir=True)[1]["diagnostics"][0]
	if error["location"]["line"] != 2 or error["location"]["path"] != str(main):
		sys.exit(f"native_target_header: lost original mapping {error}")
