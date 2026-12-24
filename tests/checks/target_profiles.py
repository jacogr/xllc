# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check profile layouts, root selection and guard evaluation."""

import json
from pathlib import Path
import platform
import re
import sys

from runner.operations import Operations, bootstrap_api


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
			(b'target triple = ""', "unsupported_target_directive"),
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


def native_target_guards(job):
	"""Compare exact triples without inferring unavailable profile properties."""
	ops = Operations(job, job.group.case("guards"))
	work = ops.case.cwd
	main = work / "main.xlls"
	report = work / "report.json"
	blocked = {"CLANG": str(work / "absent"), "LLVM_BIN": str(work), "PATH": str(work)}
	read_module = bootstrap_api().read_module
	wasm = "wasm32-unknown-unknown"
	musl = "x86_64-linux-musl"

	def run(command, *args, error=None):
		"""Assert the tool-free route and return the authored diagnostic on failure."""
		report.write_bytes(b"old")
		result = ops.run(command, [ops.config.native, command, main, *args, "--report", report],
			status=int(error is not None), env=blocked, inputs=[main])
		doc = json.loads(report.read_bytes())
		if doc["invocations"]:
			# Neither matching nor unknown properties need a backend.
			sys.exit(f"native_target_guards: unexpected tool {doc['invocations']}")
		if error:
			# Reject a secondary parse or missing-file error in place of the guard.
			diagnostic = doc["diagnostics"][0]
			if diagnostic["code"] != error:
				sys.exit(f"native_target_guards: expected {error}, got {diagnostic}")
			return diagnostic["location"]
		return result.stdout

	# Implicit native is not a triple, even when the OS and architecture agree.
	main.write_text(''.join(f'&cfg(target="{name}") &include "missing"\n' for name in (
		"x86_64-linux-gnu", "aarch64-linux-gnu", "arm64-apple-macosx14.0", wasm, "native",
	)) + '&cfg(target="custom-V1+foo") { @skip = constant i32 1 }\n@keep = constant i32 1\n')
	if b"@skip" in read_module(main) or b"@skip" in run("expand"):
		sys.exit("native_target_guards: implicit target matched")

	# Even an authored triple cannot switch the Python bootstrap away from native.
	main.write_text(f'target triple = "{wasm}"\n&cfg(target="{wasm}") {{ @skip = global i32 1 }}\n')
	if b"@skip" in read_module(main):
		sys.exit("native_target_guards: bootstrap selected a root triple")

	for selector in ('""', '"a b"', '"linux-*"', '"*"', '"a/b"', '"a\\33"', '123', '"a", os="linux"'):
		# Bootstrap and native must reject invalid syntax before touching the include.
		main.write_text(f'&cfg(target={selector}) &include "missing"\n')
		run("inspect", error="invalid_include_guard")
		try:
			read_module(main)
		except ValueError as exc:
			# A rejected include path alone would not demonstrate selector validation.
			if "invalid include guard" not in str(exc):
				raise
		else:
			sys.exit(f"native_target_guards: bootstrap accepted {selector}")

	for root, match, miss in (
		("x86_64-unknown-linux-gnu", "x86_64-linux-gnu", "x86_64-pc-linux-gnu"),
		("aarch64-apple-macos14.4", "arm64-apple-macosx14.4.0", "arm64-apple-macos14.5"),
		(musl, "x86_64-unknown-linux-musl", "x86_64-linux-gnu"),
		("custom-V1+foo", "custom-V1+foo", "custom-v1+foo"),
		("", wasm, musl),
	):
		# Select the binding declaration and include using one profile on both routes.
		args = ["-Iapi"]
		header = f'target triple = "{root}"\n' if root else ""
		if not root:
			# Only Wasm has a CLI selector.
			args.append("--target=" + wasm)
		(work / "api").write_text(f'&binding web <demo>\n&cfg(target="{match}") {{ declare i32 @foreign() }}\n')
		(work / "leaf").write_text('@found = constant i32 1\n')
		main.write_text(header + f'&cfg ( target = "{match}" ) &include "leaf"\n'
			f'&cfg(target="{miss}") {{\n&cfg(os="linux") &include "missing"\n@skip = global i32 0\n}}\n'
			'&import <demo> { @foreign }\n@fn = constant ptr @foreign\n')
		names = {item["name"] for item in json.loads(run("inspect", *args, "--json"))["declarations"]}
		ir = run("expand", *args)
		if names != {"@foreign", "@found", "@fn"} or b"@found" not in ir or b"@skip" in ir:
			sys.exit(f"native_target_guards: wrong selection for {root}: {names} {ir!r}")

	# Opaque targets retain authored layout bytes and defer size queries to LLVM.
	header = f'target triple = "{musl}"\n'
	layout = 'target datalayout = "e-p:16:16"\n'
	for authored in ("", layout):
		# An absent layout must not generate an empty assignment.
		main.write_text(header + authored + f'&cfg(target="{musl}") {{\n'
			'@size = constant i64 &sizeof(ptr)\n@align = constant i64 &alignof(ptr)\n}\n')
		ir = run("expand")
		if ir.count(b"getelementptr") != 2 or ir.count(b"target datalayout") != int(bool(authored)) or authored.encode() not in ir:
			sys.exit(f"native_target_guards: wrong opaque expansion {ir!r}")
	for predicate in ('os="linux"', 'arch="x86_64"', 'pointer_width="64"'):
		# The outer exact guard enters the nested block, so this query is evaluated.
		main.write_text(header + f'&cfg(target="{musl}") {{\n&cfg({predicate}) &include "missing"\n}}\n')
		for command in ("inspect", "expand"):
			# Both commands should point at the predicate, before any file access.
			location = run(command, error="unavailable_target_property")
			if location["path"] != str(main) or location["line"] != 3 or location["column"] != 1:
				sys.exit(f"native_target_guards: wrong guard location {location}")


def native_target_driver(job):
	"""Check actual target artifacts, host linkage and failed publication."""
	ops = Operations(job, job.group.case("driver"))
	work = ops.case.cwd
	main = work / "main.xlls"
	report = work / "report.json"
	output = work / "result"
	deps = work / "result.d"
	body = 'define i32 @main() { ret i32 0 }\n'
	darwin = sys.platform == "darwin"
	cpu = {"arm64": "aarch64"}.get(platform.machine(), platform.machine())
	host = "aarch64-apple-macos14.4" if darwin else f"{cpu}-linux-gnu"
	native = "arm64-apple-macosx14.4.0" if darwin else f"{cpu}-unknown-linux-gnu"
	foreign = "x86_64" if darwin or cpu == "aarch64" else "aarch64"
	env = {"CLANG": str(ops.config.tools["clang"]), "SDKROOT": "/missing host sdk"}
	if darwin:
		# Deliberately request another version in the inherited environment.
		env["SDKROOT"] = ops.run("sdk", ["xcrun", "--show-sdk-path"]).stdout.decode().strip()
		env["MACOSX_DEPLOYMENT_TARGET"] = "13.0"

	def run(emit, *options, error=None, tool=None):
		"""Collect the exact arguments even for failed backend requests."""
		args = [emit] if emit in ("inspect", "expand", "check") else ["build", "--emit=" + emit, "-o", output, "--depfile", deps]
		report.write_bytes(b"old")
		ops.run(emit, [ops.config.native, *args, main, *options, "--report", report],
			status=int(error is not None), env={**env, "CLANG": str(tool or env["CLANG"])}, inputs=[main])
		doc = json.loads(report.read_bytes())
		if error and doc["diagnostics"][0]["code"] != error:
			# Check the failure category independently of the exit status.
			sys.exit(f"native_target_driver: expected {error}, got {doc['diagnostics']}")
		return doc

	def arguments(doc, name, count):
		"""Exclude probes, duplicate triples and leaked platform switches."""
		tools = doc["invocations"]
		if len(tools) != count or doc["target"]["triple"] != name:
			sys.exit(f"native_target_driver: wrong profile or tool count {doc}")
		for tool in tools:
			# The compile and link stages must agree on both target and SDK.
			argv = tool["argv"]
			if [arg for arg in argv if arg.startswith("--target=")] != ["--target=" + name]:
				sys.exit(f"native_target_driver: wrong triple {argv}")
			sdk = darwin and name == native
			if ("-isysroot" in argv) != sdk or (sdk and argv[argv.index("-isysroot") + 1] != env["SDKROOT"]):
				sys.exit(f"native_target_driver: wrong SDK {argv}")
			if [arg for arg in argv if arg.startswith("--sysroot=")] != (
					["--sysroot=" + env["SDKROOT"]] if sdk and tool["stage"] == "link" else []):
				sys.exit(f"native_target_driver: wrong linker SDK {argv}")

	# Author an alias and require the canonical spelling in both IR and argv.
	main.write_text(f'target triple = "{host}"\n' + body)
	arguments(run("check", "--target=" + native), native, 1)
	for kind in ("bc", "ll", "asm", "obj", "exe"):
		# Inspect each generated artifact before the next build replaces it.
		arguments(run(kind), native, 2 if kind == "exe" else 1)
		if kind in ("bc", "ll"):
			ir = ops.run("read", [ops.config.tools["opt"], "-S", "-passes=verify", output, "-o", "-"]).stdout
			if f'target triple = "{native}"'.encode() not in ir:
				sys.exit(f"native_target_driver: incorrect IR target {ir!r}")
		if darwin and kind in ("obj", "exe"):
			# Read the deployment version from both Mach-O products.
			loads = ops.run("deployment", ["otool", "-l", output]).stdout
			if not re.search(rb"\bminos 14\.4(?:\.0)?\s", loads):
				sys.exit(f"native_target_driver: missing macOS 14.4 in {kind} {loads!r}")
	ops.run("execute", [output])
	main.write_text(body)
	arguments(run("exe", "--target=" + host), native, 2)

	# GNU vendor names remain distinct. Musl can compile without an authored layout.
	for vendor, abi in (("pc", "gnu"), ("unknown", "musl")):
		name = f"{foreign}-{vendor}-linux-{abi}"
		option = name if vendor == "pc" else f"{foreign}-linux-musl"
		arguments(run("obj", "--target=" + option, "-O2"), name, 1)
		obj = output.read_bytes()
		if obj[:4] != b"\x7fELF" or int.from_bytes(obj[18:20], "little") != {"x86_64": 62, "aarch64": 183}[foreign]:
			sys.exit(f"native_target_driver: wrong foreign object for {name}")

	output.write_bytes(b"keep")
	deps.write_bytes(b"keep")
	# Clang can silently raise a 10.15 ARM64 deployment to 11. Preserve the
	# selected profile on tool-free routes, but never let a product drift.
	old = "aarch64-apple-macos10.15"
	header = f'target triple = "{old}"\n'
	main.write_text(header + body)
	arguments(run("inspect"), "arm64-apple-macosx10.15.0", 0)
	arguments(run("expand", "--target=arm64-apple-macos10.15"), "arm64-apple-macosx10.15.0", 0)
	for kind in ("obj", "exe"):
		# A root error is located at the triple. CLI errors precede reporting.
		doc = run(kind, error="unsupported_target")
		if doc["invocations"] or doc["diagnostics"][0]["location"]["line"] != 1:
			sys.exit(f"native_target_driver: unsupported deployment reached Clang {doc}")
		report.write_bytes(b"keep")
		ops.run("deployment-option", [ops.config.native, "build", main, "--target=arm64-apple-macos10.15",
			"--emit=" + kind, "-o", output, "--depfile", deps, "--report", report], status=2, inputs=[main])
		if report.read_bytes() != b"keep" or output.read_bytes() != b"keep" or deps.read_bytes() != b"keep":
			sys.exit("native_target_driver: rejected deployment replaced output")
	for name in (f"{foreign}-linux-gnu", f"{cpu}-linux-musl", "unknown-backend"):
		# A root-selected incompatible executable must fail before compilation.
		main.write_text(f'target triple = "{name}"\n' + body)
		if run("exe", error="unsupported_target_command")["invocations"]:
			sys.exit(f"native_target_driver: tried to link {name}")
	main.write_text('&include "leaf.ll"\n')
	(work / "leaf.ll").write_text('target datalayout = "e-p:16:16"\n')
	if run("obj", "--target=x86_64-linux-musl", error="unsupported_target_directive")["invocations"]:
		sys.exit("native_target_driver: compiled unverified included layout")
	main.write_text(body)
	if run("obj", "--target=" + host, "--clang-arg=-w", error="invalid_clang_arg")["invocations"]:
		sys.exit("native_target_driver: allowed blanket suppression of override diagnostics")
	for kind in ("check", "obj"):
		# A missing backend must not be reported as a parse error or a bad frontend.
		doc = run(kind, "--target=unknown-backend", error="clang_failed")
		arguments(doc, "unknown-backend", 1)
		if "unknown" not in doc["diagnostics"][0]["message"].lower():
			sys.exit(f"native_target_driver: lost backend message {doc}")
	fake = work / "override"
	fake.write_text('#!/bin/sh\ncat >/dev/null\nprintf partial\n'
		'echo "clang -cc1 version 22.0.0 based upon LLVM 22.0.0 default target test" >&2\n'
		'echo "warning: overriding the module target triple with another-target [-Woverride-module]" >&2\n')
	fake.chmod(0o755)
	arguments(run("obj", "--target=" + host, tool=fake, error="target_mismatch"), native, 1)
	if output.read_bytes() != b"keep" or deps.read_bytes() != b"keep":
		sys.exit("native_target_driver: failed request replaced output or dependencies")
