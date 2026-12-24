# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise the Wasm interface without a linker or runtime dependency."""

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
