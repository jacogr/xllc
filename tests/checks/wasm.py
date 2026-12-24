# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise the Wasm interface without a linker or runtime dependency."""

import json
from pathlib import Path
import sys

from runner.operations import Operations


def native_wasm_interface(job):
	"""Permit only exact interface attributes on otherwise callable Wasm signatures."""
	ops = Operations(job, job.group.case("interface"))
	main = ops.case.cwd / "app.xlls"
	api = ops.case.cwd / "api.xlls"
	flag = "--target=wasm32-unknown-unknown"
	module = '"wasm-import-module"="env"'
	name = '"wasm-import-name"="inc"'
	export = '"wasm-export-name"="result"'
	for attributes in (f"{module} {name}", f"{name} {module}"):
		# The public source name, physical symbol and browser name are independent.
		api.write_text('&binding web <probe>\n&export @physical as @increment\n'
			f'declare i32 @physical(i32) {attributes}\n')
		main.write_text('&import <probe> { @increment }\n'
			f'define i32 @answer() {export} {{ &ret @increment(41) }}\n'
			'define i32 @caller() { &ret @answer() }\n')
		ir = ops.expand(main, flag, "-I", str(api))
		for expected in (f"declare i32 @physical(i32) {attributes}", "call i32 @physical(i32 41)",
				f"define i32 @answer() {export}", "call i32 @answer()"):
			if expected.encode() not in ir:
				sys.exit(f"native_wasm_interface: lost {expected} in {ir!r}")
		ops.run("check", [ops.config.native, "check", main, flag, "-I", api], inputs=[main, api])

	pair = f"{module} {name}"
	for header, flags in (
		(f"declare i32 @f(i32) {pair}", []),
		(f"declare fastcc i32 @f(i32) {pair}", [flag]),
		(f"declare i32 @f(i32 signext) {pair}", [flag]),
		(f"declare i32 @f(i32, ...) {pair}", [flag]),
		(f"declare i32 @f(i32) {pair} nounwind", [flag]),
		(f"declare i32 @f(i32) {module} {module}", [flag]),
		(f"declare i32 @f(i32) {name}", [flag]),
		(f"declare i32 @f(i32) {export}", [flag]),
		(f'declare i32 @f(i32) {module} "wasm-import-name"=""', [flag]),
		(f"define i32 @f(i32 %x) {pair} {{ ret i32 %x }}", [flag]),
	):
		# Rejection must come from the call site, independently of LLVM validation.
		main.write_text(header + "\ndefine i32 @caller() { &ret @f(41) }\n")
		result = ops.expansion(main, *flags, status=1, stderr=None)
		if b"error[ineligible_call]" not in result.stderr:
			sys.exit(f"native_wasm_interface: unexpected rejection for {header}: {result.stderr!r}")

	# A matching operand ABI cannot erase a second host identity.
	other = ops.case.cwd / "other.xlls"
	other.write_text('&binding web <other>\n&export @physical as @decrement\n'
		f'declare i32 @physical(i32) {module} "wasm-import-name"="dec"\n')
	main.write_text('&import <probe> { @increment }\n&import <other> { @decrement }\n')
	result = ops.expansion(main, flag, "-I", str(api), "-I", str(other), status=1, stderr=None)
	if b"error[conflicting_import]" not in result.stderr:
		sys.exit(f"native_wasm_interface: expected conflicting imports: {result.stderr!r}")


def native_wasm_link(job):
	"""Use the real object compiler and a controlled link step without requiring LLD."""
	ops = Operations(job, job.group.case("link"))
	work = ops.case.cwd
	main = work / "module.xlls"
	report = work / "report.json"
	output = work / "module.wasm"
	deps = work / "module.d"
	flag = "--target=wasm32-unknown-unknown"
	source = 'define void @start() { ret void }\n'
	main.write_text(source)
	tool = work / "test driver"
	tool.write_text(r"""#!/bin/sh
set -eu
if [ "$1" = -x ]; then exec "$REAL_CLANG" "$@"; fi
while [ "$1" != -o ]; do shift; done
case "$MODE" in
	ok) printf '\000asm\001\000\000\000' > "$2"; chmod 600 "$2";;
	short) printf '\000asm' > "$2";;
	version) printf '\000asm\002\000\000\000' > "$2";;
	native) printf 'not wasm' > "$2"; chmod 700 "$2";;
	missing) echo 'wasm-ld not found' >&2; exit 1;;
esac
""")
	tool.chmod(0o755)
	required = "-Wl,--export=start"
	optional = "-Wl,--export-if-defined=web_complete"
	obj = work / "extra input.o"
	archive = work / "lib.a"
	for path in (obj, archive):
		path.touch()
	ordered = [obj.name, required, archive.name, optional, obj.name]
	options = ["--link-input", obj.name, "--link-arg=" + required, "--link-input", archive.name,
		"--link-arg=" + optional, "--link-input", obj.name]

	def run(*args, mode="ok", status=0):
		"""Retain command boundaries and artifacts for both success and failure."""
		report.write_text("unchanged")
		env = {"CLANG": str(tool), "REAL_CLANG": str(ops.config.tools["clang"]), "MODE": mode}
		result = ops.run("build", [ops.config.native, "build", main.name, *args, "--depfile", deps.name,
			"--report", report.name], status=status, env=env, inputs=[main])
		if status == 2:
			if report.read_text() != "unchanged" or b"error[" not in result.stderr:
				sys.exit(f"native_wasm_link: failed preflight {result}")
			return
		return json.loads(report.read_bytes())

	doc = run(flag, "--emit=wasm", *options, "--save-temps")
	compile_step, link = doc["invocations"]
	artifacts = doc["artifacts"]
	expected = [str(tool), artifacts["object"], *ordered, "-o", str(Path(doc["workspace"]) / "linked.partial"),
		flag, "-nostdlib", "-Wl,--no-entry", "-Wl,--export-memory"]
	if (doc["emit"] != "wasm" or artifacts["wasm"] != output.name or link["argv"] != expected
			or compile_step["stage"] != "compile" or link["stage"] != "link"
			or compile_step["argv"].count(flag) != 1 or "-c" not in compile_step["argv"]
			or not (work / artifacts["object"]).read_bytes().startswith(b"\0asm")
			or output.read_bytes() != b"\0asm\1\0\0\0" or doc["link_inputs"] != [str(obj), str(archive)]
			or "extra\\ input.o" not in deps.read_text() or archive.name not in deps.read_text()):
		sys.exit(f"native_wasm_link: wrong artifacts, dependencies or arguments {doc}")

	# Infer the format from the filename and the target from the root independently.
	main.write_text('target triple = "wasm32-unknown-unknown"\n' + source)
	run("-o", output.name)
	output.write_bytes(b"keep")
	deps.write_bytes(b"keep")
	for mode in ("native", "short", "version", "missing"):
		doc = run("-o", output.name, mode=mode, status=1)
		error = doc["diagnostics"][0]
		code = "clang_failed" if mode == "missing" else "invalid_link_output"
		if doc["failed_stage"] != "link" or error["code"] != code or len(doc["invocations"]) != 2:
			sys.exit(f"native_wasm_link: wrong link failure {doc}")
		if mode == "missing" and "wasm-ld" not in error["help"]:
			sys.exit(f"native_wasm_link: missing linker guidance {error}")

	for args in (["-lc"], ["-L."], ["--link-input", "input.ll"], ["--link-arg=-Wl,--import-undefined"],
			["--link-arg=-Wl,--allow-undefined"], ["--link-arg=-Wl,--export="],
			["--link-arg=" + optional + ",--allow-undefined"], ["--link-arg=" + required + ",--export=other"],
			["--target=x86_64-unknown-linux-gnu"]):
		run("--emit=wasm", *args, status=2)
	for prefix in ("", 'target triple = "x86_64-unknown-linux-gnu"\n'):
		main.write_text(prefix + source)
		doc = run("-o", output.name, status=1)
		if doc["invocations"] or doc["diagnostics"][0]["code"] != "unsupported_target_command":
			sys.exit(f"native_wasm_link: unexpected target acceptance {doc}")
	if output.read_bytes() != b"keep" or deps.read_bytes() != b"keep":
		sys.exit("native_wasm_link: replaced destination on failure")
