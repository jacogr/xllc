# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check source callback contracts before LLVM pointer erasure."""

from pathlib import Path
import subprocess
import sys
import tempfile

from runner_support import build, llvm, report, selected


def native_callback_contracts():
	"""Check managed callback addresses before lowering to opaque LLVM pointers."""
	driver = build / "xllc"
	program = build / "callback-contracts.bc"
	source = Path("tests/native/callback_contracts.xlls")
	doc = report(subprocess.run([driver, "inspect", source, "--json"], capture_output=True, timeout=15), 0)
	data = source.read_bytes()
	spans = {item["name"]: selected(data, item) for item in doc["declarations"] if item["kind"] == "global"}
	if (not spans["@initial"].endswith("@read.pointer") or
			any(not spans[name].endswith("&type(%Read)") for name in ("@declaration", "@weak"))):
		# Only the definition owns the address on the next physical line.
		sys.exit(f"native_callback_contracts: unexpected global boundaries: {spans}")
	subprocess.run([driver, "build", source, "-o", program], check=True, timeout=30)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# Run the accepted pointer implementation through an explicit indirect call.
		sys.exit("native_callback_contracts: unexpected callback result")

	def mismatches(path):
		"""Require source diagnostics at the address and its original declaration."""
		result = subprocess.run([driver, "check", path, "--json"], capture_output=True, timeout=15)
		errors = report(result, 1)["diagnostics"]
		data = path.read_bytes()
		for error in errors:
			# Check the declaration even when the operand used a namespace.
			site = selected(data, error["location"])
			origin = error["related"]["location"]
			name = selected(Path(origin["path"]).read_bytes(), origin)
			if (error["code"] != "incompatible_callback" or not error.get("help") or not site.endswith(name)
					or "expected callback " not in error["message"] or ", got " not in error["message"]):
				# The erased LLVM pointer alone cannot explain either signature.
				sys.exit(f"native_callback_contracts: {site} vs {name}: {error}")
		return errors

	path = Path("tests/native/callback_mismatches.xlls")
	errors = mismatches(path)
	# Each failing body and each marked global contributes one address diagnostic.
	cases = [line for line in path.read_bytes().splitlines() if line.startswith((b"define ", b"@invalid"))]
	if len(errors) != len(cases) or len({e["location"]["line"] for e in errors}) != len(cases):
		# An earlier failure cannot mask another independent mismatch.
		sys.exit(f"native_callback_contracts: {len(errors)} diagnostics for {len(cases)} cases")
	if not any("i32 (&const i32), got i32 (&ref i32)" in error["message"] for error in errors):
		# The two borrow modes have identical physical operands.
		sys.exit(f"native_callback_contracts: missing permission detail: {errors}")

	with tempfile.TemporaryDirectory(dir=build, prefix="callback-import-") as folder:
		root = Path(folder) / "root.xlls"
		provider = root.with_name("provider.xlls")
		provider.write_text("declare i32 @read(ptr(&const i32))\n")
		for directive, address in (("as ns", "ns::@read"), ("{ @read }", "@read")):
			# The imported function must use its authored signature at both sites.
			source = (f'&import "provider.xlls" {directive}\n%CB = &alias ptr(i32 (ptr(&const)))\n'
				f'@entry = constant &type(%CB)\n    {address}\ndefine %CB @select() {{ &ret {address} }}\n')
			root.write_text(source)
			global_error, return_error = mismatches(root)
			for error in (global_error, return_error):
				# Both references must point back to the provider.
				if Path(error["related"]["location"]["path"]) != provider.resolve():
					sys.exit(f"native_callback_contracts: wrong provider: {error}")
			root.write_text(source.replace("ptr(&const)", "&const i32"))
			subprocess.run([driver, "check", root], check=True, timeout=15)

		# Distinct source views can share one physical LLVM declaration.
		other = root.with_name("other.xlls")
		provider.write_text("declare i32 @read(ptr(i32))\n")
		other.write_text("declare i32 @read(ptr(i64))\n")
		root.write_text('&import "provider.xlls" as a\n&import "other.xlls" as b\n'
			'%CB = &alias ptr(i32 (ptr(i32)))\n@first = constant &type(%CB) a::@read\n'
			'@second = constant &type(%CB) b::@read\n')
		error, = mismatches(root)
		if selected(root.read_bytes(), error["location"]) != "b::@read" or "ptr(i64)" not in error["message"]:
			# Physical symbol reuse must not select the first provider's type.
			sys.exit(f"native_callback_contracts: lost provider signature: {error}")
