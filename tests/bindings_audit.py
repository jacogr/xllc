# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Run the optional Clang type recovery tests outside the compiler suite."""

import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import unittest


AUDIT = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/bindings-audit.py"))
CLANG = os.environ.get("CLANG", "clang")
FIXTURE = """#include <stddef.h>
struct Handle;
typedef int (*Callback)(char *const *, unsigned long, ...);
int example(const char **, char *const *, void *, size_t, struct Handle *, Callback, ...);
int example(const char **, char *const *, void *, size_t, struct Handle *, Callback, ...);
"""


def unwrap(node):
	"""Look through spelling wrappers without erasing any pointer or qualifier."""
	while node["kind"] in ("ElaboratedType", "ParenType", "TypedefType"):
		# Clang versions differ in whether an elaborated type surrounds a typedef.
		node = node["inner"]
	return node


def simple_ir(node):
	"""Lower only the small integer and pointer subset compared by the original audit."""
	node = unwrap(node)
	if node["kind"] == "QualType":
		# An outer parameter qualifier does not change the LLVM argument type.
		return simple_ir(node["inner"])
	if node["kind"] == "PointerType":
		# These targets use opaque pointers throughout the simple signatures.
		return "ptr"
	if node["kind"] == "BuiltinType":
		# The tested scalar results and arguments are all integers.
		return "i" + str(node["bits"])
	raise AssertionError(node)


class TypeRecovery(unittest.TestCase):
	"""Check real compiler evidence alongside intentionally incomplete AST fragments."""

	@classmethod
	def setUpClass(cls):
		"""Collect the reviewed batch once and reuse the audited target flags."""
		AUDIT["WORK"].mkdir(parents=True, exist_ok=True)
		cls.types = {}
		cls.profile, _, cls.addresses, cls.ir = AUDIT["probe"](CLANG, types=cls.types)

	def test_pilot(self):
		"""Recover only reviewed names and independently check the three bound prototypes."""
		self.assertEqual(list(self.types), AUDIT["REVIEWED"])
		for tree in self.types.values():
			# No declaration-only expression node can substitute for a function prototype.
			self.assertEqual(tree["kind"], "FunctionProtoType")
			self.assertEqual(tree["cc"], "cdecl")
			self.assertFalse(tree["variadic"])
		signatures = AUDIT["signatures"](self.ir)
		for name in ("strlen", "strcmp", "memcpy"):
			# Use the physical name from the separate address probe.
			tree = self.types[name]
			args = ", ".join(map(simple_ir, tree["parameters"]))
			self.assertEqual(f'{simple_ir(tree["result"])}({args})', signatures[self.addresses[name]])

	def test_recursive(self):
		"""Keep pointer and pointee const distinct through records, aliases and callbacks."""
		def compile_c(text, *args):
			"""Use the same language, SDK and target as the audit."""
			return subprocess.run([CLANG, *self.profile["flags"], *args, "-x", "c", "-"],
				input=text, capture_output=True, text=True, check=True)

		def chain(node):
			"""Read qualifier evidence without consulting the complete display spelling."""
			result = []
			while "inner" in node:
				# Only pointer and qualifier nodes occur along these two paths.
				result.append(node.get("qualifiers", node["kind"]))
				node = node["inner"]
			self.assertEqual((node["spelling"], node["bits"]), ("char", 8))
			return result

		pre = compile_c(FIXTURE, "-E", "-dM")
		macros = dict(re.findall(r"^#define (\w+) (.*)$", pre.stdout, re.M))
		types = AUDIT["recover_types"](compile_c, FIXTURE, ["example", "example"], macros)
		self.assertEqual(list(types), ["example"])
		tree = types["example"]
		self.assertTrue(tree["variadic"])
		left, right, erased, size, record, callback = tree["parameters"]
		self.assertEqual(chain(left), ["PointerType", "PointerType", ["const"]])
		self.assertEqual(chain(right), ["PointerType", ["const"], "PointerType"])
		self.assertEqual((erased["bits"], erased["inner"]["spelling"]), (64, "void"))
		self.assertEqual(size["spelling"], "size_t")
		self.assertEqual((unwrap(size)["bits"], unwrap(size)["signed"]), (64, False))
		tag = unwrap(record["inner"])
		self.assertEqual((tag["kind"], tag["name"]), ("RecordType", "Handle"))
		self.assertIn("review", tag)
		self.assertEqual(callback["spelling"], "Callback")
		proto = unwrap(unwrap(callback)["inner"])
		self.assertEqual((proto["kind"], proto["cc"], proto["variadic"]), ("FunctionProtoType", "cdecl", True))
		self.assertEqual(chain(proto["parameters"][0]), chain(right))
		self.assertEqual((proto["result"]["bits"], proto["result"]["signed"]), (32, True))

	def test_roots(self):
		"""Ignore unrelated matches, deduplicate equivalent roots and retain gaps explicitly."""
		name = AUDIT["TYPE_PREFIX"] + "example"
		root = dict(kind="TypedefDecl", name=name, inner=[dict(kind="TypeOfExprType", inner=[
			dict(kind="ParenExpr"), dict(kind="FunctionProtoType", cc="cdecl", type={"qualType": "void (void)"},
				inner=[dict(kind="BuiltinType", type={"qualType": "void"})])])])
		roots = [dict(kind="FunctionDecl", name=name), root, dict(root, id="another"),
			dict(kind="TypedefDecl", name=AUDIT["TYPE_PREFIX"] + "partial")]
		text = "\n".join(map(json.dumps, roots))
		result = AUDIT["probe_types"](text, ["example", "missing", "partial"], {})
		self.assertEqual(result["example"]["parameters"], [])
		self.assertIn("review", result["missing"])
		self.assertIn("review", result["partial"])
		bad = json.dumps(dict(root, inner=None))
		self.assertIn("conflicting", AUDIT["probe_types"](text + bad, ["example"], {})["example"]["review"])

	def test_incomplete(self):
		"""A display spelling cannot replace missing evidence or a target macro."""
		recover = AUDIT["type_tree"]
		for kind in ("BuiltinType", "PointerType", "QualType", "TypedefType", "FunctionProtoType", "UnsupportedType"):
			# No underlying AST node or target width is provided.
			self.assertIn("review", recover(dict(kind=kind, type={"qualType": "int"}), {}))
		char = dict(kind="BuiltinType", type={"qualType": "char"})
		self.assertFalse(recover(char, {"__CHAR_BIT__": "8", "__CHAR_UNSIGNED__": "1"})["signed"])
		self.assertTrue(recover(char, {"__CHAR_BIT__": "8"})["signed"])

		self.assertIn("review", recover(dict(kind="PointerType", type=None, inner=None), {}))

	def test_review(self):
		"""Retain the nested evidence when a convention or qualifier needs review."""
		char = dict(kind="BuiltinType", type={"qualType": "char"})
		qualified = dict(kind="QualType", qualifiers="volatile", type={"qualType": "volatile char"}, inner=[char])
		proto = dict(kind="FunctionProtoType", type={"qualType": "void (volatile char)"},
			inner=[dict(kind="BuiltinType", type={"qualType": "void"}), qualified])
		tree = AUDIT["type_tree"](proto, {"__CHAR_BIT__": "8"})
		self.assertIn("review", tree)
		param = tree["parameters"][0]
		self.assertIn("review", param)
		self.assertEqual(param["qualifiers"], ["volatile"])
		self.assertEqual(param["inner"]["bits"], 8)


if __name__ == "__main__":
	# Explicit developer invocation only, independent of make test.
	unittest.main()
