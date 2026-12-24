# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check generic layout, erased storage and fallible calls with bootstrap expansion."""

from pathlib import Path
import re
import runpy
import subprocess
import sys

from checks.bootstrap_rejections import bootstrap_rejections
from checks.generic_locals import generic_locals
from runner.operations import bootstrap, compile_ir
from runner.plan import bootstrap_fixture, groups
from runner.profiles import snippets
from runner.rejections import named_rejections
from runner.support import build, llvm, run_example


def registered():
	"""Preserve the selected compiler and binding requirements of each example."""
	return (
		bootstrap_fixture("generic"),
		bootstrap_fixture("generic_allocation", shared=True),
		*groups(generic_aliases, shared=True),
		*groups(generic_reserve, shared=True, bindings=True),
		*groups(bootstrap_fallible, bootstrap_defer, generic_locals),
		*groups(generic_receivers, generic_storage, shared=True),
		*groups(erased_errors),
		*groups(generic_collections, shared=True),
		bootstrap_fixture("generic_inference", shared=True),
		bootstrap_fixture("generic_wrappers"),
		*groups(generic_errors),
	)


def _reject(group, expand, *, strip_separator=False):
	"""Require the supplied translator to reject each source for the intended reason."""
	for name, source, (reason,) in named_rejections(group):
		if strip_separator:
			# Preserve physical EOF for probes originally ending at a closing brace.
			source = source.removesuffix(b"\n")
		try:
			expand(source)
		except ValueError as error:
			# An unrelated translator failure must not mask a missing diagnostic.
			if reason not in str(error):
				raise ValueError(f"{group}: {name} expected {reason!r}, got {error}") from error
		else:
			sys.exit(f"{group}: accepted {name}")


def erased_errors():
	"""Fail before LLVM sees a bare SSA value or a mismatched erased assignment."""
	expand = runpy.run_path("bootstrap/xllc.py")["expand"]
	header = b"&generic T, U\ndefine void @probe(&ref T ~a, &ref U ~b) {\n"
	_reject("erased_errors", expand, strip_separator=True)
	if expand(header + b"ret void\n}").count(b"@llvm.memmove"):
		# Merely receiving references does not require the intrinsic.
		sys.exit("erased_errors: unused intrinsic")
	for name in (b"llvm.memmove.p0.p0.i64", b'"llvm.memmove.p0.p0.i64"', rb'"\6Clvm\2ememmove.p0.p0.i64"'):
		# A later native declaration owns the original spelling, including byte escapes.
		declaration = b"declare void @" + name + b"(ptr, ptr, i64, i1 immarg)\n"
		ir = expand(header + b"~a = ~a\nret void\n}\n" + declaration)
		if ir.count(b"declare void @") != 1 or declaration not in ir:
			# Counting only the original bytes would miss an added unquoted declaration.
			sys.exit(f"erased_errors: changed or duplicated {name!r}")


def check_append(ir):
	"""Prove snapshot order even when the host allocator grows in place."""
	body = ir.split(b"define internal i1 @array.append(", 1)[1].split(b"}", 1)[0]
	before, after = body.split(b"call i1 @array.grow(")
	copies = rb"call void @llvm\.memmove\.p0\.p0\.i64\(ptr (\S+), ptr (\S+), i64 %xllc\.size\.(?:T|0), i1 false\)"
	first = re.findall(copies, before)
	last = re.findall(copies, after)
	if len(first) != 1 or len(last) != 1 or first[0][1] != b"%xllc.arg.1" or last[0][1] != first[0][0]:
		# The post-growth copy must read the pre-growth snapshot, never the source.
		sys.exit("generic_reserve: missing independent append snapshot")
	fresh = re.search(rb"(%\S+) = load ptr,", after)
	if fresh is None:
		# Growth can invalidate every earlier pointer into the buffer.
		sys.exit("generic_reserve: missing data reload")
	load = fresh.start()
	slot = after.find(last[0][0] + b" = getelementptr i8, ptr " + fresh[1] + b",")
	copy = after.find(b"call void @llvm.memmove")
	if not 0 <= load < slot < copy < after.find(b"store i64 ") or b"store i64 " in before:
		# Reacquire the data address before copying and publish the length last.
		sys.exit("generic_reserve: append publication order")


def generic_receivers():
	"""Check conventional dispatch without implicit spills or pointer conversions."""
	ir = run_example("generic_receivers", 42)
	if b"%native.result = call i32 @data.cell.read(%Data.Cell %cell.value)" not in ir:
		# Native calls retain both their dotted symbols and explicit types.
		sys.exit("generic_receivers: changed native call")
	expand = runpy.run_path("bootstrap/xllc.py")["expand"]
	_reject("generic_receivers", expand, strip_separator=True)


def generic_storage():
	"""Verify entry-only allocation and runtime byte addressing in the loop."""
	check_storage(run_example("generic_storage", 42))


def check_storage(ir):
	"""Require the same erased storage invariants in both translators."""
	if ir.count(b"declare void @llvm.memmove.p0.p0.i64(") != 1:
		# All erased operations share one intrinsic declaration.
		sys.exit("generic_storage: missing or duplicate memmove")
	swap = ir.split(b"define i1 @swap(", 1)[1].split(b"}", 1)[0]
	entry, loop = swap.split(b"br label", 1)
	if entry.count(b"alloca i8, i64") != 1 or b" = alloca " in loop or b"ptrtoint" in loop:
		# Both storage and alignment arithmetic belong in entry.
		sys.exit("generic_storage: repeated allocation or alignment")
	if b"@llvm.memmove" in entry or loop.count(b"@llvm.memmove") != 4:
		# The initializer runs inside the loop and self-assignment is a legal copy.
		sys.exit("generic_storage: incorrect copy placement")
	for fragment in (b"@llvm.memmove.p0.p0.i64(ptr %xllc.arg.0, ptr %xllc.arg.0,",
			b"getelementptr i8, ptr %slot, i64 0", b"sext i32 %back to i64", b"trunc i128 1 to i64", b"sext i8 -1 to i64",
			b"%slot = getelementptr i8,", b"getelementptr ptr, ptr %table, i32 0"):
		# The signed byte path must coexist with ordinary typed pointer indexing.
		if fragment not in ir:
			# Identify the lost representation or width conversion.
			sys.exit(f"generic_storage: missing {fragment!r}")


def generic_aliases():
	"""Check transparent signatures, native SSA names and definition cycles."""
	ir = run_example("generic_aliases", 42)
	check_aliases(ir)
	# Resolve invalid definitions even when no body uses them.
	bootstrap_rejections("generic_aliases")


def check_aliases(ir):
	"""Keep aliases out of LLVM types and preserve identically named values."""
	if b"&alias" in ir or re.search(rb"%(Nodes|Record|Word|Pointers|Link|List|Identity) = type", ir):
		# Alias declarations must never create named LLVM layouts.
		sys.exit("generic_aliases: emitted an alias")
	if b"%Nodes = add i32 %Word, 1" not in ir or b"ret i32 %Nodes" not in ir:
		# A matching alias spelling in a native instruction still names a value.
		sys.exit("generic_aliases: rewrote native SSA names")


def generic_reserve():
	"""Compare concrete and shared reserve paths on real compiler records."""
	ir = run_example("collections", 0, "tests/fixtures/pilot", stderr=b"")
	check_reserve(run_example("reserve", 0, "tests/fixtures/pilot", stderr=b""))
	check_append(ir)
	check_reserve(ir)


def check_reserve(ir):
	"""Require one shared implementation with an inferred stride at each call."""
	if ir.count(b"define internal i1 @array.grow(") != 1 or ir.count(b"%Array = type { ptr, i64, i64 }") != 1:
		# Both element types must share one reserve body and one header.
		sys.exit("generic_reserve: unexpected specialization")
	calls = [line for line in ir.splitlines() if b"call i1 @array.grow(" in line]
	for record in (b"%Binding", b"%Definition"):
		# Initial allocation and forced growth both require the actual record stride.
		stride = b"getelementptr (" + record + b", ptr null, i32 1)"
		if sum(stride in line for line in calls) != 2:
			# Reading back a small field alone could miss a wrong stride.
			sys.exit(f"generic_reserve: wrong stride for {record!r}")


def generic_collections():
	"""Check shared header layouts and a bare reference call without layout pairs."""
	ir = run_example("generic_collections", 42)
	for header in (b"%Array = type { ptr, i64 }", b"%Map = type { %Array, %Array, %Array }"):
		# A specialized or repeated definition would break the shared ABI.
		if ir.count(header) != 1:
			# Identify the missing or duplicated layout.
			sys.exit(f"generic_collections: expected one {header!r}")
	if not re.search(rb"call void @clear\(ptr %[^,\s)]+\)", ir):
		# An erased operation receives only the direct address.
		sys.exit("generic_collections: unexpected erased ABI")
	expand = runpy.run_path("bootstrap/xllc.py")["expand"]
	_reject("generic_collections", expand, strip_separator=True)


def generic_errors():
	"""Reject ambiguous declarations and incomplete or surplus explicit type lists."""
	path = build / "generic-error.xlls"
	for name, source, (reason,) in named_rejections("generic_errors"):
		# An opaque pointer alone cannot supply its missing pointee layout.
		path.write_bytes(source)
		result = subprocess.run([bootstrap, "build", path, "-o", build / "generic-error.bc"], stderr=subprocess.PIPE)
		if not result.returncode or reason.encode() not in result.stderr:
			# An assembler error would leave the ABI mismatch undiagnosed.
			sys.exit(f"generic_errors: unexpected result for {name}: {result.stderr!r}")


def bootstrap_defer():
	"""Check observable cleanup effects using only Python and LLVM."""
	run_example("defer", 42, "tests/fixtures/bootstrap", builder=bootstrap)

	expand = runpy.run_path(bootstrap)["expand"]
	_reject("bootstrap_defer", expand)


def bootstrap_fallible():
	"""Check status separation, private results, successful publication and loop exits."""
	ir = run_example("fallible", 42, builder=bootstrap)
	forward = ir.split(b"define internal i1 @forward(", 1)[1].split(b"\n}", 1)[0]
	slot, = re.findall(rb"call i1 @read_token\(ptr (%[^,]+),", forward)
	if slot + b" = alloca " not in forward or slot == b"%xllc.out.0":
		# The forwarding callee may overwrite its output before reporting failure.
		sys.exit("bootstrap_fallible: missing independent result")
	failure = forward.index(b"ret i1 false")
	load = forward.index(b"load %Token, ptr " + slot)
	if not failure < load < forward.index(b"store %Token") < forward.index(b"ret i1 true"):
		# Never read or commit the payload on the negative edge.
		sys.exit("bootstrap_fallible: publication outside success")
	run = ir.split(b"define internal i1 @run(", 1)[1].split(b"\n}", 1)[0]
	flags = re.findall(rb"call i1 @flag\(ptr (%[^)]+)\)", run)
	if len(set(flags)) != 3 or b"load i1, ptr " + flags[-1] + b"\n" in run:
		# A guard branches on status alone, even for a successful false payload.
		sys.exit("bootstrap_fallible: shared or loaded discarded result")
	start = ir.index(b"define internal i1 @read_token(")
	fail = ir.index(b"ret i1 false", start, ir.index(b"\n}", start))
	dirty = ir[:fail] + b"store i32 -1, ptr %xllc.out.0\n\t" + ir[fail:]
	output = build / "fallible-dirty.bc"
	compile_ir(dirty, output)
	if subprocess.run([llvm / "lli", output], timeout=10).returncode != 42:
		# The old field and the caller's result must both survive a partial write.
		sys.exit("bootstrap_fallible: failed producer published partial bytes")

	expand = runpy.run_path("bootstrap/xllc.py")["expand"]
	for producer, consumer in (
		(b"[2 x i32]", b"[2 x  i32]"),
		(b"{ i32, i1 }", b"{i32,i1}"),
		(b"ptr(i32)", b"ptr( i32 )"),
	):
		# Equivalent payloads need no spelling comparison at the status boundary.
		source = (b"declare !" + producer + b" @read()\n"
			+ b"define !" + consumer + b" @forward() { &ret &try @read() }\n")
		compile_ir(expand(source), output)

	# These cases require rejection during translation, without prescribing the reason.
	sources = snippets(Path("tests/fixtures/bootstrap_fallible/cases.xlls"))
	if not sources:
		# Never silently drop the negative status checks.
		sys.exit("bootstrap_fallible: missing rejection cases")
	for name, source in sources.items():
		try:
			expand(source)
		except ValueError:
			# An unsupported status use cannot reach the assembler.
			continue
		sys.exit(f"bootstrap_fallible: accepted {name}")
