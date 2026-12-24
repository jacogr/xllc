# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check selected builds against bootstrap expansion and explicit LLVM layouts."""

from pathlib import Path
import runpy
import subprocess
import sys

from runner.operations import bootstrap, bootstrap_api
from runner.plan import bootstrap_fixture, groups
from runner.support import build, compiler, llvm, run_example


def registered():
	"""Keep the shared compiler for execution and the original fixture order."""
	return (
		*groups(headers, variables, storage, control, literals, sizeof, calls, shared=True),
		bootstrap_fixture("skip", shared=True),
		bootstrap_fixture("buffer", shared=True),
		bootstrap_fixture("try_condition", shared=True),
	)


def headers():
	"""Check pass-one forward lookup and assemble the same module through the CLI."""
	path = Path("tests/pass/headers.xlls")
	source = path.read_bytes()
	driver = runpy.run_path("bootstrap/xllc.py")
	items, fields, calls = driver["collect"](source, driver["Types"]())
	if items[0]["name"] != b"@first" or calls[b"@later"]["result"].source != b"ptr(%Node)":
		# The first body needs the later result annotation before emission begins.
		sys.exit("headers: missing forward signature")
	node = fields[b"%Node"]
	if (node[b"next"]["index"], node[b"links"]["index"], node[b"tag"]["index"]) != (0, 1, 2):
		# Named lookup and LLVM extraction must agree on field order.
		sys.exit("headers: wrong field ordinals")
	if node[b"links"]["type"].element.source != b"ptr(ptr(%Node))":
		# Indexing must recover the full annotation after array erasure.
		sys.exit("headers: lost array element annotation")
	if not calls[b"@accept"]["eligible"] or calls[b"@external"]["abi"] != [b"ptr", b"%Node"]:
		# Ordinary direct signatures include unnamed external arguments.
		sys.exit("headers: missing fixed call interface")
	args = calls[b"@accept"]["args"]
	modes = []
	for arg in args:
		# Equal pointer ABIs must not collapse distinct entry bindings.
		modes.append(arg["mode"])
	if modes != [b"ssa", b"copy", b"&ref", b"&ref", b"ssa"]:
		# Later prologue generation depends on these source modes.
		sys.exit(f"headers: wrong modes {modes}")
	if args[2]["type"].element.source != b"ptr(%Node)" or args[2]["type"].llvm != b"[2 x ptr]":
		# The array reference preserves its full layout.
		sys.exit("headers: wrong reference array")
	if calls[b"@accept"]["abi"] != [b"%Node", b"i32", b"ptr", b"ptr", b"[2 x [3 x ptr]]"]:
		# Calls need erased types even when the source includes nested annotations.
		sys.exit("headers: wrong argument ABI")
	fixed = calls[b"@borrow"]["args"][0]["type"]
	if fixed.llvm != b"[2x i8]" or fixed.element.source != b"i8":
		# A compact count still requires indexing through the fixed array.
		sys.exit("headers: compact fixed array mistaken for a view")
	raw = b"declare fastcc i32 @native(i32 signext)\ndeclare void @var(ptr, ...)\n"
	_, _, native = driver["collect"](raw, driver["Types"]())
	if native[b"@native"]["eligible"] or native[b"@var"]["eligible"] or driver["expand"](raw) != raw:
		# Unsupported call conventions belong to LLVM and must survive unchanged.
		sys.exit("headers: native interface changed or marked eligible")
	ir = driver["expand"](source)
	for fragment in (b"%Node = type { ptr, [2 x ptr], i8 }", b"declare ptr @external(ptr, %Node)",
			b"declare void @fixed([2x i8])", b"declare void @borrow(ptr %xllc.arg.0)",
			b"define ptr @first(ptr %links)", b"[2 x [3 x ptr]] %table ; preserve this comment"):
		# Assembly alone would not reveal a reordered field or discarded comment.
		if fragment not in ir:
			# Report the specific missing ABI fragment.
			sys.exit(f"headers: missing {fragment!r}")
	subprocess.run([compiler, "build", path, "-o", build / "headers.bc"], check=True)


def _execute(name, *, timeout=None):
	"""Run the selected build before inspecting its source with the bootstrap."""
	path = Path("tests/run") / f"{name}.xlls"
	output = build / f"{name}.bc"
	subprocess.run([compiler, "build", path, "-o", output], check=True)
	status = subprocess.run([llvm / "lli", output], timeout=timeout).returncode
	if status != 42:
		# Each program reports its own failure through the return value.
		sys.exit(f"{name}: expected 42, got {status}")
	return path


def variables():
	"""Check entry layout and execute the snapshot and evaluation-order regression."""
	path = _execute("variables")
	driver = runpy.run_path("bootstrap/xllc.py")
	source = path.read_bytes()
	ir = driver["expand"](source)
	if ir != driver["expand"](source):
		# Function-local names must be stable across consecutive builds.
		sys.exit("variables: unstable generated names")
	body = ir.split(b"@compute(", 1)[1].split(b"}", 1)[0]
	if body.count(b"alloca i32") != 3 or body.count(b"call i32 @next()") != 2:
		# Each mutable binding owns one slot and each nested call executes once.
		sys.exit("variables: unexpected allocation or nested call count")
	position = 0
	for fragment in (b"start:", b"alloca", b"alloca", b"alloca", b"store i32 %xllc.arg.",
			b"%before = load", b"add i32", b"store", b"load", b"store", b"call i32 @next()"):
		# Only allocations and parameter setup belong ahead of the snapshot.
		position = body.find(fragment, position)
		if position < 0:
			# Identify the first missing or misplaced instruction.
			sys.exit(f"variables: out of order or missing {fragment!r}")
		position += len(fragment)


def storage():
	"""Execute the pointer table under both interpretations and check index widths."""
	path = _execute("storage")
	driver = runpy.run_path("bootstrap/xllc.py")
	ir = driver["expand"](path.read_bytes())
	for fragment in (b"%boxptr = getelementptr %Box,", b"getelementptr ptr, ptr %base, i32 1",
			b"%xllc.1 = extractvalue %Box %box, 0", b"getelementptr i32, ptr %xllc.1, i32 %i"):
		# Equal small indices produce the same result even with the wrong LLVM width.
		if fragment not in ir:
			# Identify the lost named address or index annotation.
			sys.exit(f"storage: missing {fragment!r}")


def control():
	"""Run nested control flow and check the placement of loads and terminators."""
	path = _execute("control", timeout=10)
	driver = runpy.run_path("bootstrap/xllc.py")
	ir = driver["expand"](path.read_bytes())
	finish = ir.split(b"@finish(", 1)[1].split(b"}", 1)[0]
	if not finish.rstrip().endswith(b"ret i32 1"):
		# The final else terminates without an extra branch or empty merge block.
		sys.exit("control: unexpected continuation after both returns")
	main = ir.split(b"@main()", 1)[1]
	header = main.split(b"br label %", 1)[1].splitlines()[0]
	test = main.split(header + b":", 1)[1].split(b"br i1", 1)[0]
	if b"load i1" not in test or b"store i32 1," in test:
		# Reload the condition in the header and initialize the local only in the body.
		sys.exit("control: wrong loop condition or initializer placement")


def literals():
	"""Run decoded byte checks and verify module-wide backing storage order."""
	path = _execute("literals")
	driver = runpy.run_path("bootstrap/xllc.py")
	source = path.read_bytes() + b'; &s"ignored"'
	ir = driver["expand"](source)
	if ir != driver["expand"](source) or ir.count(b"private unnamed_addr constant") != 5:
		# Ordering is per module and comments cannot create additional literals.
		sys.exit("literals: unexpected backing constants")
	for fragment in (b"@empty = private constant %Str { ptr @.xllc.str.1, i64 0 }",
			b'@.xllc.str.1 = private unnamed_addr constant [1 x i8] c"\\00"',
			b'c"&sizeof(i8); { &if }\\00"', b"@byte = private constant i8 42",
			b"ptrtoint (ptr getelementptr ([2 x ptr], ptr null, i32 1) to i64)",
			b'; &s"ignored"\n@.xllc.str.0'):
		# Check only the relevant constant or raw boundary, independent of temporary names.
		if fragment not in ir:
			# Identify the specific substitution that failed.
			sys.exit(f"literals: missing {fragment!r}")


def sizeof():
	"""Let LLVM fold both forms of the padded struct stride under explicit layouts."""
	path = build / "sizeof.xlls"
	python = Path(compiler).resolve() == Path(bootstrap).resolve()
	for bits, stride in ((32, 12), (64, 24)):
		# Only the pointer size and alignment vary between these two modules.
		path.write_text(f'target datalayout = "e-p:{bits}:{bits}"\n' + """
; Packed fields and fixed vector elements both require nested annotation erasure.
@packed = constant i64 &sizeof(<{i8,ptr(i8)}>)
@vector = constant i64 &sizeof(<2 x ptr(i8)>)

; Return the allocation stride as a constant expression.
define i64 @direct() {
	&ret &sizeof({ i8, ptr, i8 })
}

; Force the same size through a named instruction result.
define i64 @named() {
	%size = &sizeof({ i8, ptr(i8), i8 })
	ret i64 %size
}
""")
		# Fold the authored layout directly. Host compilation would replace it.
		if python:
			# The build-only bootstrap exposes raw expansion through its Python API.
			module = bootstrap_api().expand(path.read_bytes())
		else:
			# Keep the selected native translator responsible for every type substitution.
			module = subprocess.check_output([compiler, "expand", path], timeout=15)
		ir = subprocess.check_output([llvm / "opt", "-S", "-passes=instcombine", "-o", "-"], input=module)
		if ir.count(f"ret i64 {stride}\n".encode()) != 2:
			# Both paths must agree with LLVM's padded allocation size.
			sys.exit(f"sizeof: expected two {stride}-byte strides for {bits}-bit pointers")


def calls():
	"""Check argument effects and protect user numbering after a discarded result."""
	ir = run_example("calls", 42)
	before = ir.split(b"%0 =", 1)[0]
	if before.count(b" = call i32 @next(") != 2 or b"call void @write(" not in ir:
		# Both the discarded and nested results need names, while void has none.
		sys.exit("calls: missing named results or standalone void call")
