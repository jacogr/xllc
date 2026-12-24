# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check source callback contracts before LLVM pointer erasure."""

import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

from runner.discovery import legacy
from runner.operations import compile_ir, report
from runner.plan import groups
from runner.rejections import cases as rejection_cases, check_type_rejection, named_rejections, rejections
from runner.support import build, inspect_json, llvm, selected


def registered():
	"""Keep callback execution and rejection selectors in their existing order."""
	return (
		*groups(
			legacy(native_callable_types), native_callback_contracts, native_callback_calls_lowering,
			native_callback_inference_lowering, native_callback_paths, legacy(native_callback_pilot),
			native=True
		),
	)


def native_callable_types():
	"""Check structural signatures, native fallback and unsized function aliases."""
	driver = build / "xllc"
	path = Path("tests/native/callable_types.xlls")
	data = path.read_bytes()
	rows = {row["name"]: row for row in inspect_json(path)["declarations"]}
	visit = rows["%Visit"]["target"]["element"]
	callback, = visit["parameters"]
	nested = callback["type"]["element"]
	reader, writer = nested["parameters"]
	if (visit["kind"] != "function" or not visit["variadic"] or visit["return"]["element"]["spelling"] != "i8"
			or nested["variadic"] or nested["return"]["spelling"] != "i32" or reader["mode"] != "&const"
			or reader["abi"] != "ptr" or reader["type"]["name"] != "%Item" or writer["mode"] != "&ref"
			or not writer["type"]["readonly"] or selected(data, writer) != "&ref ptr(&const i32)" or "name" in writer):
		# The pointer, function and each anonymous argument own distinct ranges.
		sys.exit(f"native_callable_types: incorrect nested callback: {visit}")
	flush = rows["%Hooks"]["fields"][1]["type"]["element"]
	if flush["parameters"] or flush["return"]["spelling"] != "void":
		# An empty list has no implicit void parameter.
		sys.exit(f"native_callable_types: wrong nullary signature: {flush}")
	factory = rows["@factory"]["parameters"][0]["type"]["element"]
	if factory["return"]["element"]["spelling"] != "i8" or factory["parameters"][0]["type"]["spelling"] != "i32":
		# The result annotation and the argument group belong to one signature.
		sys.exit(f"native_callable_types: lost pointer result: {factory}")
	raw = rows["@native"]["parameters"][0]["type"]["element"]
	if raw["kind"] != "native" or selected(data, raw) != "i32 (ptr addrspace(1))":
		# Unsupported native conventions must not acquire an ordinary signature.
		sys.exit(f"native_callable_types: lost native syntax: {raw}")
	text = subprocess.check_output([driver, "inspect", path, "--symbol", "%Comparator"], timeout=15)
	if b"canonical ptr(i32 (ptr, ptr))" not in text:
		# The alias resolves through a bare function type.
		sys.exit(f"native_callable_types: missing canonical callback: {text!r}")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	if b"call i32 (ptr, ptr) %callback(ptr null, ptr null)" not in ir:
		# The signature annotation erases while native call syntax survives.
		sys.exit("native_callable_types: changed raw indirect call")
	program = build / "callable-types.bc"
	compile_ir(ir, program, timeout=15)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# Exercise the declaration and definition with equivalent spellings.
		sys.exit("native_callable_types: unexpected indirect result")

	source = build / "callable-type-error.xlls"
	header = "%Fn = &alias i32 (&const ptr(i8), ...)\ndeclare void @apply(ptr(%Fn))\n"
	# Vary one erased signature fact or use a bare variable without a fixed ABI.
	for name, data, (code,) in named_rejections("callable_signatures"):
		source.write_bytes(data)
		error, = inspect_json(source, 1)["diagnostics"]
		if error["code"] != code:
			# Require the specific signature or forwarding error before assembly.
			sys.exit(f"native_callable_types: expected {code} for {name}: {error}")
	# Select the attempted value use of %Fn after its alias and pointer declaration.
	positions = {"stored": (3, 26), "parameter": (3, 19)}
	inputs, expected = rejection_cases("native_callable_types", Path("tests/fixtures/callable_types"))
	for name, use in inputs.items():
		# Aliasing a function cannot create a size, stride or value representation.
		check_type_rejection(driver, source, name, header + use, *expected[name], position=positions.get(name))


def native_callback_contracts():
	"""Check managed callback addresses before lowering to opaque LLVM pointers."""
	driver = build / "xllc"
	program = build / "callback-contracts.bc"
	source = Path("tests/native/callback_contracts.xlls")
	doc = report(subprocess.run([driver, "inspect", source, "--json"], capture_output=True, timeout=15), 0)
	data = source.read_bytes()
	spans = {item["name"]: selected(data, item) for item in doc["declarations"] if item["kind"] == "global"}
	if (not spans["@initial"].endswith("@read.pointer") or
			any(not spans[name].endswith("&typeof(%Read)") for name in ("@declaration", "@weak"))):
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
				f'@entry = constant &typeof(%CB)\n    {address}\ndefine %CB @select() {{ &ret {address} }}\n')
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
			'%CB = &alias ptr(i32 (ptr(i32)))\n@first = constant &typeof(%CB) a::@read\n'
			'@second = constant &typeof(%CB) b::@read\n')
		error, = mismatches(root)
		if selected(root.read_bytes(), error["location"]) != "b::@read" or "ptr(i64)" not in error["message"]:
			# Physical symbol reuse must not select the first provider's type.
			sys.exit(f"native_callback_contracts: lost provider signature: {error}")


def native_callback_calls_lowering():
	"""Check target capture and left-to-right argument effects independently of the ABI."""
	driver = build / "xllc"
	path = Path("tests/native/callback_calls.xlls")
	program = build / "callback-calls.bc"
	subprocess.run([driver, "build", path, "-o", program], check=True, timeout=30)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# The first argument replaces the target and mutates the second operand.
		sys.exit("native_callback_calls_lowering: wrong target or argument order")
	ir = subprocess.check_output([driver, "expand", path], timeout=15)
	main = ir.split(b"define i32 @main()", 1)[1]
	if main.count(b"load ptr,") != 2 or main.split(b"call i32 @replace(", 1)[0].count(b"load ptr,") != 1:
		# Discovery cannot emit a speculative load for the inferred result.
		sys.exit("native_callback_calls_lowering: expected one target load per local invocation")
	for name, operands in (("@main", ["~slot", "~slot"]), ("@apply", ["%combine"]),
			("@twice", ["%update", "~slot"]), ("@later", ["~action"])):
		# Dynamic sites have a spelling but never a fabricated direct target.
		doc = report(subprocess.run([driver, "inspect", path, "--symbol", name, "--json"],
			capture_output=True, timeout=15), 0)
		calls = doc["symbol"]["calls"]
		dynamic = [call for call in calls if call["kind"] == "indirect"]
		if [call["spelling"] for call in dynamic] != operands or any("target" in call for call in dynamic):
			sys.exit(f"native_callback_calls_lowering: unexpected indirect calls in {name}: {dynamic}")
		if name == "@later" and not dynamic[0]["deferred"]:
			# Inspection records the registration even before materialization.
			sys.exit("native_callback_calls_lowering: missing deferred target")
		if name == "@main" and {call["kind"] for call in calls} != {"direct", "receiver", "indirect"}:
			# A final operation suffix continues to select the receiver namespace.
			sys.exit(f"native_callback_calls_lowering: incorrect dispatch: {calls}")


def native_callback_inference_lowering():
	"""Check that callback slots use outer binders without changing their call ABI."""
	driver = build / "xllc"
	path = Path("tests/native/callback_inference.xlls")
	program = build / "callback-inference.bc"
	subprocess.run([driver, "build", path, "-o", program], check=True, timeout=30)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# Widths come from the supplied functions and concrete destination.
		sys.exit("native_callback_inference_lowering: incorrect inferred layouts")
	ir = subprocess.check_output([driver, "expand", path], timeout=15).decode()
	indirect, = [line for line in ir.splitlines() if "call i32 %cmp(" in line]
	if indirect.count("ptr ") != 2 or indirect.count(",") != 1:
		# The surrounding generic function alone receives the hidden pair.
		sys.exit(f"native_callback_inference_lowering: unexpected callback ABI: {indirect}")
	for alias, element in (("%Words", "i32"), ("%Bytes", "i8")):
		# Repeated applications of one template must not share substituted slots.
		doc = report(subprocess.run([driver, "inspect", path, "--symbol", alias, "--json"],
			capture_output=True, timeout=15), 0)
		if doc["symbol"]["canonical"] != f"ptr(i32 (&const {element}, &const {element}))":
			sys.exit(f"native_callback_inference_lowering: incorrect alias: {doc}")

	bad = build.resolve() / "callback-inference-bad.xlls"
	# Each signature edge must consume the enclosing substitution depth.
	chain = ["&generic T\n%C0 = &alias ptr(i32 (&const T))"]
	for index in range(1, 36):
		# Grow the resolved depth while keeping individual declarations short.
		chain.append(f"&generic T\n%C{index} = &alias ptr(i32 (%C{index - 1}(T)))")
	bad.write_text("\n".join(chain) + "\n%End = &alias %C35(i32)\n")
	doc = report(subprocess.run([driver, "check", bad, "--json"], capture_output=True, timeout=15), 1)
	if doc["diagnostics"][0]["code"] != "type_substitution_limit":
		# The bounded projection must fail before assembly.
		sys.exit(f"native_callback_inference_lowering: unbounded callback projection: {doc}")


def native_callback_paths():
	"""Check that the selected target survives index and argument side effects."""
	driver = build / "xllc"
	path = Path("tests/native/callback_paths.xlls")
	program = build / "callback-paths.bc"
	subprocess.run([driver, "build", path, "-o", program], check=True, timeout=30)
	if subprocess.run([llvm / "lli", program], timeout=15).returncode != 42:
		# The argument overwrites the slot and records the order of effects.
		sys.exit("native_callback_paths: target was late or an operand ran more than once")
	ir = subprocess.check_output([driver, "expand", path], timeout=15).decode()
	body = ir.split("define internal i32 @indexed(", 1)[1].split("}", 1)[0]
	steps = ["call i64 @next.index(", "load ptr,", "call i32 @create_event(", "call i32 %"]
	positions = [body.find(step) for step in steps]
	if any(body.count(step) != 1 for step in steps) or positions != sorted(positions):
		# A duplicate load of the same value might escape the runtime check.
		sys.exit(f"native_callback_paths: incorrect target capture: {body}")
	for name, spelling in (("@indexed", "%callbacks[@next.index()]"), ("@fromValue", "%table/initial/handle"),
			("@main", "~table/events[1]/handle")):
		# The reported range covers the entire selection, regardless of its storage.
		doc = report(subprocess.run([driver, "inspect", path, "--symbol", name, "--json"],
			capture_output=True, timeout=15), 0)
		calls = doc["symbol"]["calls"]
		dynamic, = [call for call in calls if call["kind"] == "indirect"]
		if dynamic["spelling"] != spelling or selected(path.read_bytes(), dynamic) != spelling or "target" in dynamic:
			sys.exit(f"native_callback_paths: incorrect dynamic target: {dynamic}")
		if name == "@indexed":
			# Both nested calls keep their own resolvable declaration identities.
			direct = [call["target"]["name"] for call in calls if call["kind"] == "direct"]
			if direct != ["@next.index", "@create_event"]:
				sys.exit(f"native_callback_paths: missing static references: {calls}")


def check_callback_abi(clang, expanded):
	"""Check the two erased callbacks against the host without a catalogue checkout."""
	flags = [*clang, "-std=c11", "-O0", "-fno-builtin", "-S", "-emit-llvm", "-x", "c", "-", "-o", "-"]
	if sys.platform == "darwin":
		# Use the same SDK as the executable link.
		sdk = os.environ.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
		flags.extend(["-isysroot", sdk])
	names = ("qsort", "bsearch")
	probe = "#include <stdlib.h>\n" + "".join(f"__typeof__(&{n}) probe_{n} = &{n};\n" for n in names)
	ir = subprocess.check_output(flags, input=probe, text=True, timeout=30)
	symbols = dict(re.findall(r"^@probe_(\w+) = .*?ptr (@[^, ]+)", ir, re.M))

	def signature(text, symbol):
		"""Retain the return type and each ABI slot after stripping pointer attributes."""
		text = re.sub(r"\s+(?:noundef|nocapture|readonly|writeonly|noalias|nonnull)\b", "", text)
		match = re.search(rf"^declare (ptr|void) {re.escape(symbol)}\(((?:ptr|i64)(?:,\s*(?:ptr|i64))*)\)(?: #\d+)?$", text, re.M)
		if not match:
			# Unsupported attributes must fail even when both declarations have them.
			sys.exit(f"native_callback_pilot: unsupported or missing declaration {symbol}")
		return match[1], tuple(re.split(r",\s*", match[2]))

	for name in names:
		# Darwin can suppress the usual object symbol prefix explicitly.
		target = symbols[name]
		physical = target[1:].strip('"')
		if physical.startswith(r"\01"):
			physical = physical[3:]
		elif sys.platform == "darwin":
			physical = "_" + physical
		expected = "_" + name if sys.platform == "darwin" else name
		if physical != expected or signature(ir, target) != signature(expanded, "@" + name):
			sys.exit(f"native_callback_pilot: unexpected symbol or signature for {name} ({target})")


def native_callback_pilot():
	"""Check the typed wrapper against actual libc symbols and independent host prototypes."""
	driver = build / "xllc"
	path = Path("tests/native/callback_pilot.xlls")
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	expanded = subprocess.check_output([driver, "expand", path], text=True, timeout=15)
	check_callback_abi(clang, expanded)

	# LLVM erases the comparator prototype and access on the key and search base.
	library = path.with_name("callback_library.xlls")
	data = library.read_bytes()
	doc = report(subprocess.run([driver, "inspect", library, "--json"],
		capture_output=True, timeout=15), 0)
	items = {item["name"]: item for item in doc["declarations"]}
	if items["%RawCompare"]["target"]["spelling"] != "ptr(i32 (ptr(&const), ptr(&const)))":
		sys.exit("native_callback_pilot: expected two erased read-only comparator operands")
	for name, types in (("@qsort", ["ptr", "i64", "i64", "%RawCompare"]),
			("@bsearch", ["ptr(&const)", "ptr(&const)", "i64", "i64", "%RawCompare"])):
		# Neither C declaration may assume a typed object or introduce a borrow.
		parameters = items[name]["parameters"]
		if [selected(data, p["type"]) for p in parameters] != types or any(p["mode"] != "ordinary" for p in parameters):
			sys.exit(f"native_callback_pilot: unexpected C contract for {name}: {parameters}")

	# Link natively so both C calls cross the platform ABI with real comparator addresses.
	bc = build / "callback-pilot.bc"
	app = build / "callback-pilot"
	subprocess.run([driver, "build", path, "-o", bc], check=True, timeout=30)
	subprocess.run([*clang, *shlex.split(os.environ.get("LDFLAGS", "")), "-O2", bc, "-o", app],
		check=True, timeout=30)
	if subprocess.run([app], timeout=15).returncode != 42:
		# The record payload detects a wrong stride even when the keys appear sorted.
		sys.exit("native_callback_pilot: incorrect integer or record sort/search")
	for _ in rejections("native_callback_pilot", driver, build.resolve() / "pilot-bad.xlls", build / "pilot-bad.json"):
		# Check the rejected comparator or protected write at its exact source range.
		pass
