# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check symbolic references, ordered literal storage and target-dependent layouts."""

from pathlib import Path
import subprocess
import sys

from execution_tests import execute_fixtures
from rejection_tests import named_rejections
from runner.profiles import snippets
from runner_support import build, inspect_json, llvm, selected


driver = build / "xllc"
fixtures = Path("tests/fixtures")


def native_expand_literals():
	"""Check byte storage, declaration order, failure handling and target layouts."""
	root = build / "literal-native.xlls"
	output = build / "literal-native.bc"

	def prepare_ir(path):
		"""Verify the native output before execution or target-specific folding."""
		result = subprocess.run([driver, "expand", path], capture_output=True, timeout=15)
		if result.returncode or result.stderr:
			# Surface the source diagnostic before asking LLVM to parse the result.
			sys.exit(f"native_expand_literals: {path}: {result}")
		# Preserve deliberately non-host layouts for subsequent constant folding.
		subprocess.run([llvm / "opt", "-passes=verify", "-o", output], input=result.stdout, check=True)
		return result.stdout

	# Resolve both spellings through the same declaration, including forward uses.
	members = Path("tests/native/enum_members.xlls")
	ir = prepare_ir(members)
	subprocess.run([llvm / "lli", output], check=True, timeout=10)
	for fragment in (b"%Packet = type { [2 x i8] }", b'@"&Token::Identifier" = constant i32 42',
			b"@Token.Identifier = constant i32 42", b'c"&Token::Missing"', b"; &Token::Missing stays",
			b"icmp eq i32 %token.kind, 42", b"call i32 @token.identity(i32 42)"):
		# Quoted text, comments and LLVM identifiers must survive expansion verbatim.
		if fragment not in ir:
			# Report the precise spelling lost during operand substitution.
			sys.exit(f"native_expand_literals: missing enum fragment {fragment!r}")
	data = members.read_bytes()
	decls = inspect_json(members)["declarations"]
	owner, = [item for item in decls if item["kind"] == "enum"]
	if (selected(data, owner, "name_range") != "Token" or owner["name"] != "Token" or
			[(m["name"], selected(data, m, "name_range"), m["value"]) for m in owner["members"]] !=
			[("Width", "Width", "2"), ("Base", "Base", "41"), ("Identifier", "Identifier", "42")]):
		# A second lookup key cannot introduce another member or change its identity.
		sys.exit(f"native_expand_literals: changed enum identity {owner}")
	for name, token, (code,) in named_rejections("enum_references"):
		# Keep the operand's newline before the shared enum declarations.
		root.write_bytes(b"@bad = constant i32 " + token + data)
		result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
		marker = b"^" * len(token.removesuffix(b"\n"))
		if (not result.returncode or result.stdout or f":1:21: error[{code}]".encode() not in result.stderr or
				marker not in [line.split(b"|")[-1].strip() for line in result.stderr.splitlines()]):
			# Require the complete original token as the highlighted source range.
			sys.exit(f"native_expand_literals: {name}: {result}")

	# Check untyped arguments and byte initializers, then inspect the literal fixture's IR.
	ir = execute_fixtures("native_expand_literals", output)["literals"]
	for fragment in (b"@message = private constant %Str { ptr @.xllc.str.1, i64 6 }",
			b'@.xllc.str.2 = private unnamed_addr constant [1 x i8] c"\\00"',
			b'c"&sizeof(i8); { &if }\\00"', b"@byte = private constant i8 42",
			b"ptrtoint (ptr getelementptr ([2 x ptr], ptr null, i32 1) to i64)"):
		# Verify unreferenced globals too, before LLVM can discard them.
		if fragment not in ir:
			# Pin the exact constant expression or decoded length that diverged.
			sys.exit(f"native_expand_literals: missing {fragment!r}")

	programs = snippets(fixtures / "expand_literals/programs.xlls")
	(build / "literal-leaf.xlls").write_bytes(programs["leaf"])
	# The original final comment ends at EOF, before the fixture separator.
	root.write_bytes(programs["ordering"].removesuffix(b"\n"))
	ir = prepare_ir(root)
	# Each occurrence owns one terminated array in source order across files.
	expected = [f'@.xllc_.str.{i} = private unnamed_addr constant [{len(word)+1} x i8] c"{word}\\00"'.encode()
		for i, word in enumerate(("one", "two", "three", "four", "last"), 1)]
	if ir.split(b'; &s"ignored"\n')[-1].splitlines() != expected or prepare_ir(root) != ir:
		# A later included collision must affect even the first reference.
		sys.exit(f"native_expand_literals: unstable or reordered globals: {ir!r}")

	for bits, stride in ((32, 12), (64, 24)):
		# Set the intended pointer width before any optimization takes place.
		root.write_bytes(f'target datalayout = "e-p:{bits}:{bits}"\n'.encode() + programs["layout"])
		ir = prepare_ir(root)
		if b"%size = ptrtoint ptr " not in ir or b"getelementptr inbounds" in ir or b"[2 x %Node]" not in ir:
			# Constant and named queries require distinct LLVM syntax.
			sys.exit(f"native_expand_literals: incorrect size lowering: {ir!r}")
		folded = subprocess.check_output([llvm / "opt", "-S", "-passes=instcombine", output, "-o", "-"])
		if (folded.count(f"ret i64 {stride}\n".encode()) != 2 or folded.count(f"ret i64 {bits//8}\n".encode()) != 3 or
				b"ret i64 1\n" not in folded or b"@node_align = constant i64 ptrtoint (ptr getelementptr ({ i8, %Node }" not in ir):
			# The named and constant forms must agree on padding and pointer width.
			sys.exit(f"native_expand_literals: wrong {bits}-bit layout: {folded!r}")

	root.write_bytes(programs["address-space"])
	ir = prepare_ir(root)
	if b"getelementptr (ptr addrspace(1), ptr null" not in ir or b"getelementptr [4 x ptr addrspace(1)], ptr null" not in ir:
		# The null base stays in the default space while the element keeps its own.
		sys.exit(f"native_expand_literals: lost address space: {ir!r}")
	folded = subprocess.check_output([llvm / "opt", "-S", "-passes=instcombine", output, "-o", "-"])
	if b"ret i64 4\n" not in folded or b"ret i64 16\n" not in folded:
		# Applying the default pointer layout would produce 8 and 32 instead.
		sys.exit(f"native_expand_literals: wrong address-space layout: {folded!r}")

	root.write_bytes(programs["unsized"])
	result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
	if result.returncode != 1 or result.stdout or result.stderr.count(b"error[unsized_type]") != 2:
		# Pointer layout is independent of the two invalid by-value layouts.
		sys.exit(f"native_expand_literals: wrong managed layout diagnostics: {result}")
