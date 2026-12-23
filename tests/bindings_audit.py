# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Run the optional Clang type recovery tests outside the compiler suite."""

import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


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

		reasons = []
		draft, abi = AUDIT["candidate"]("@example", tree, reasons)
		self.assertEqual(draft, "declare i32 @example(ptr(ptr(&const i8)), ptr(&const ptr(i8)), ptr, i64, ptr, ptr, ...)")
		self.assertEqual(abi, "i32(ptr, ptr, ptr, i64, ptr, ptr, ...)")
		self.assertIn("opaque callback", reasons)
		self.assertIn("opaque record", reasons)

	def test_floating_slots(self):
		"""Distinguish floating results and fixed arguments from same-width integers."""
		macros = {"__CHAR_BIT__": "8", "__SIZEOF_FLOAT__": "4", "__SIZEOF_DOUBLE__": "8",
			"__SIZEOF_LONG_DOUBLE__": "8"}
		for spelling, integer in (("float", "i32"), ("double", "i64")):
			# Source recovery and the ABI comparison must agree on the register class.
			node = AUDIT["type_tree"](dict(kind="BuiltinType", type={"qualType": spelling}), macros)
			self.assertEqual(AUDIT["render_type"](node, []), (spelling, spelling))
			self.assertTrue(AUDIT["source_matches"](node, dict(spelling=spelling)))
			self.assertFalse(AUDIT["source_matches"](node, dict(spelling=integer)))
			self.assertEqual(AUDIT["render_type"](node, [], parameter=True), (spelling, spelling))
			pointer = dict(kind="PointerType", inner=node)
			self.assertEqual(AUDIT["render_type"](pointer, [], parameter=True), (f"ptr({spelling})", "ptr"))
			wrong = dict(kind="pointer", element=dict(spelling=integer))
			self.assertFalse(AUDIT["source_matches"](pointer, wrong))
			fixed = f"declare {spelling} @pair({spelling}, {spelling})"
			self.assertEqual(AUDIT["signatures"](fixed, extended=True), {"@pair": f"{spelling}({spelling}, {spelling})"})
			changed = fixed.replace(f", {spelling})", f", {integer})")
			self.assertNotEqual(AUDIT["abi_declaration"](fixed, "@pair"), AUDIT["abi_declaration"](changed, "@pair"))
			line = f"declare {spelling} @parse(ptr)"
			names = {AUDIT["linker_name"]("@parse")}
			for result, status in ((spelling, "matched"), (integer, "mismatch"), ("fp128", "unverified")):
				# Unknown physical types must not compare equal to a supported result.
				changed = f"declare {result} @parse(ptr)"
				self.assertEqual(AUDIT["compare_evidence"](line, changed, "@parse", "@parse", names, names)["status"], status)
		for spelling, profile in (("long double", macros), ("double", {}), ("float", dict(macros, __SIZEOF_FLOAT__="8"))):
			# Storage size alone cannot prove a long double ABI or replace missing evidence.
			node = AUDIT["type_tree"](dict(kind="BuiltinType", type={"qualType": spelling}), profile)
			self.assertIn("review", node)
			self.assertEqual(AUDIT["render_type"](node, []), (None, None))
			self.assertFalse(AUDIT["source_matches"](node, dict(spelling="i64")))

	def test_unsupported(self):
		"""Reject unrepresentable values without inferring an ABI from the display text."""
		reasons = []
		tree = dict(kind="FunctionProtoType", result=dict(kind="RecordType", spelling="struct Object"),
			parameters=[], variadic=False)
		self.assertEqual(AUDIT["candidate"]("@unsupported", tree, reasons), (None, None))
		self.assertIn("unrepresentable type: struct Object", reasons)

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


	def test_handles(self):
		"""Retain slot const and public handle identities without adopting private layouts."""
		def compile_c(text, *args):
			"""Use the same SDK for the public handles and unknown record."""
			return subprocess.run([CLANG, *self.profile["flags"], *args, "-x", "c", "-"],
				input=text, capture_output=True, text=True, check=True)

		source = """#include <stdio.h>
#include <dirent.h>
typedef struct Hidden Other;
int sample(const FILE **, FILE *const *, DIR **, const DIR *);
int unknown(Other *);
"""
		pre = compile_c(source, "-E", "-dM")
		macros = dict(re.findall(r"^#define (\w+) (.*)$", pre.stdout, re.M))
		trees = AUDIT["recover_types"](compile_c, source, ["sample", "unknown"], macros)
		reasons = []
		draft, _ = AUDIT["candidate"]("@sample", trees["sample"], reasons)
		self.assertEqual(reasons, [])
		self.assertEqual(draft, "declare i32 @sample(ptr(ptr(&const %FILE)), ptr(&const ptr(%FILE)), ptr(ptr(%DIR)), ptr(&const %DIR))")
		rows = dict(sample=dict(declaration=draft, category="missing"))
		definitions = AUDIT["opaque_declarations"](rows)
		self.assertEqual(definitions, "%FILE = type opaque\n%DIR = type opaque\n")
		path = AUDIT["WORK"] / "handles.xlls"
		path.write_text(definitions + draft + "\n")
		doc = json.loads(subprocess.check_output([AUDIT["ROOT"] / "build/xllc", "inspect", path, "--json"]))
		item = next(item for item in doc["declarations"] if item["name"] == "@sample")
		self.assertTrue(AUDIT["prototype_matches"](trees["sample"], item))
		item["parameters"][3]["type"]["element"]["name"] = "%FILE"
		self.assertFalse(AUDIT["prototype_matches"](trees["sample"], item))
		self.assertEqual(AUDIT["candidate"]("@unknown", trees["unknown"], reasons)[0], "declare i32 @unknown(ptr)")
		self.assertIn("opaque record", reasons)

	def test_assembly(self):
		"""Verify a wrong pointer depth and a wrong return against real independent objects."""
		rows = {
			"strlen": dict(declaration="declare i64 @strlen(ptr(ptr(&const i8)))", category="annotation"),
			"strcmp": dict(declaration="declare i64 @strcmp(ptr(&const i8), ptr(&const i8))", category="annotation"),
			"memmove": dict(declaration="declare ptr @memmove(ptr, ptr(&const), i64)", category="missing"),
		}
		for name, row in rows.items():
			# Feed the verifier altered declarations without changing Clang's evidence.
			row.update(type=self.types[name], clang_symbol=self.addresses[name], reasons=[])
		report = dict(host=self.profile, suggestions=rows, bound={}, missing=["memmove", "strchr"])
		AUDIT["verify_suggestions"](report, CLANG, self.ir)
		self.assertEqual(rows["strlen"]["verification"], "source mismatch")
		self.assertEqual(rows["strlen"]["evidence"]["status"], "matched")
		self.assertEqual(rows["strcmp"]["verification"], "mismatch")
		self.assertEqual(rows["memmove"]["verification"], "verified")
		self.assertEqual(report["verification"]["verified_missing"], 1)
		self.assertEqual(report["verification"]["missing"], 2)
		self.assertEqual(report["verification"]["verified_annotations"], 0)

		with patch.dict(os.environ, PATH=""):
			# Missing tools must invalidate prior successful object evidence.
			self.assertIsNone(AUDIT["object_symbols"]("clang", [], "", "c", "reference"))

	def test_variadic_signatures(self):
		"""Retain the C ellipsis only after a supported fixed prefix."""
		signatures = AUDIT["signatures"]
		line = "declare i32 @format(ptr noundef, i64, ptr, ...)"
		self.assertEqual(signatures(line, extended=True), {"@format": "i32(ptr, i64, ptr, ...)"})
		self.assertEqual(signatures(line), {})
		for args in ("...", "ptr, ..., i32", "ptr, ..., ...", "ptr, fp128, ...", "ptr inreg, ..."):
			# Unsupported or malformed prefixes cannot verify a declaration.
			self.assertEqual(signatures(f"declare i32 @format({args})", extended=True), {})

	def test_allocation_size(self):
		"""Accept a size index while retaining ABI differences and unknown group facts."""
		symbol = "@allocate"
		names = {AUDIT["linker_name"](symbol)}
		line = "declare ptr @allocate(i64, i64)"
		probe = line + " #0\nattributes #0 = { allocsize(1) nounwind }"
		compare = AUDIT["compare_evidence"]
		self.assertEqual(compare(probe, line, symbol, symbol, names, names)["status"], "matched")
		changed = line.replace("i64)", "i64 inreg)")
		self.assertEqual(compare(probe, changed, symbol, symbol, names, names)["status"], "mismatch")
		for fact in ("allocsize(x)", "allocsize(1) unknown", "allocsize(1, 0)"):
			# Keep unreviewed attribute forms out of the verified count.
			unknown = probe.replace("allocsize(1)", fact)
			self.assertEqual(compare(unknown, line, symbol, symbol, names, names)["status"], "unverified")

	def test_abi(self):
		"""Keep unsupported conventions, symbol redirects and missing evidence distinct."""
		compare = AUDIT["compare_evidence"]
		link = AUDIT["linker_name"]
		symbol = "@scan"
		names = {link(symbol)}
		line = "declare i32 @scan(ptr, ...)"
		for changed in ("declare i32 @scan(ptr)", "declare i32 @scan(i32, ...)",
				"declare signext i32 @scan(ptr, ...)", "declare i32 @scan(ptr inreg, ...)"):
			# ABI-significant differences must survive the simple attribute filter.
			self.assertEqual(compare(line, changed, symbol, symbol, names, names)["status"], "mismatch")
		for unknown in ("declare fastcc i32 @scan(ptr, ...)", "declare i32 @scan(ptr sret(i32), ...)",
				line + " #0\nattributes #0 = { unknown }"):
			# Never infer equality just because the two unsupported spellings agree.
			self.assertEqual(compare(unknown, unknown, symbol, symbol, names, names)["status"], "unverified")
		self.assertEqual(compare(line, line, symbol, symbol, None, names)["status"], "unverified")
		self.assertEqual(compare(line, line, symbol, symbol, names, set())["status"], "unverified")
		alias = "@__isoc99_sscanf"
		redirect = compare(line.replace(symbol, alias), line, alias, symbol, {link(alias)}, names)
		self.assertEqual(redirect["status"], "redirect")
		self.assertEqual(redirect["clang_abi"], redirect["xllc_abi"])


class CallbackSuggestions(unittest.TestCase):
	"""Check both sides of callback erasure with real Clang and XLLC probes."""

	@patch.dict(AUDIT["PILOTS"], {"stdlib.h": AUDIT["ABI"]["CALLBACKS"]})
	def test_comparators(self):
		"""Verify the erased functions even when a wrong comparator survives lowering."""
		work = AUDIT["WORK"]
		work.mkdir(parents=True, exist_ok=True)
		with tempfile.TemporaryDirectory(dir=work) as directory:
			# Use an empty catalogue so later binding adoption cannot change these cases.
			path = Path(directory) / "empty.xlls"
			path.write_text("")
			report = AUDIT["audit"](CLANG, path, suggest=True, header="stdlib.h")
			self.assertEqual(path.read_text(), "")
		rows = report["suggestions"]
		compare = "ptr(i32 (ptr(&const), ptr(&const)))"
		self.assertEqual(rows["qsort"]["declaration"], f"declare void @qsort(ptr, i64, i64, {compare})")
		self.assertEqual(rows["bsearch"]["declaration"],
			f"declare ptr @bsearch(ptr(&const), ptr(&const), i64, i64, {compare})")
		for row in rows.values():
			# Neither the object symbol nor an opaque LLVM pointer proves the comparator type.
			self.assertEqual(row["verification"], "verified")
			self.assertTrue(row["evidence"]["source_matches"])
			self.assertEqual(row["evidence"]["clang_abi"], row["evidence"]["xllc_abi"])
			self.assertEqual(row["evidence"]["clang_abi"]["arguments"][-1], "ptr")
		self.assertEqual(rows["bsearch"]["category"], "review")
		self.assertIn("result may alias protected input", rows["bsearch"]["reasons"])
		self.assertEqual(report["verification"]["verified_missing"], 1)
		self.assertIn("@qsort(", AUDIT["review_text"](report))
		self.assertNotIn("@bsearch(", AUDIT["review_text"](report))

		row = rows["qsort"]
		draft = row["declaration"]
		for wrong in ("i64 (ptr(&const), ptr(&const))", "i32 (ptr(&const))",
				"i32 (ptr, ptr(&const))", "i32 (ptr(&const i32), ptr(&const))"):
			# Corrupt only the source signature. The outer call still has its original ABI.
			with self.subTest(wrong=wrong):
				row.update(category="missing", declaration=draft.replace(compare, f"ptr({wrong})"), reasons=[])
				AUDIT["verify_suggestions"](report, CLANG, (work / "probe.ll").read_text())
				self.assertEqual(row["evidence"]["status"], "matched")
				self.assertEqual(row["verification"], "source mismatch")
				self.assertEqual(row["category"], "review")

	def test_callback_limits(self):
		"""Keep unsupported prototypes opaque and preserve qualifiers on nested slots."""
		def compile_c(text, *args):
			"""Use a standalone C11 input without SDK dependencies."""
			return subprocess.run([CLANG, "-std=c11", *args, "-x", "c", "-"], input=text,
				capture_output=True, text=True, check=True)

		source = """typedef int (*Read)(const char **, char *const *);
void visit(Read);
void typed(int *(*)(int));
void bare(void *(*)(int));
void empty(void *(*)(void));
void log_event(int (*)(int, ...));
void narrow(char (*)(int));
void special(int (* __attribute__((preserve_most)))(int));
void restricted(int (*)(volatile int *));
"""
		pre = compile_c(source, "-E", "-dM")
		macros = dict(re.findall(r"^#define (\w+) (.*)$", pre.stdout, re.M))
		names = ["visit", "typed", "bare", "empty", "log_event", "narrow", "special", "restricted"]
		trees = AUDIT["recover_types"](compile_c, source, names, macros)
		reasons = []
		self.assertEqual(AUDIT["candidate"]("@visit", trees["visit"], reasons),
			("declare void @visit(ptr(i32 (ptr(ptr(&const i8)), ptr(&const ptr(i8)))))", "void(ptr)"))
		self.assertEqual(reasons, [])
		# An annotated result leaves a distinct group for the parameter list.
		draft, abi = AUDIT["candidate"]("@typed", trees["typed"], reasons)
		self.assertEqual((draft, abi), ("declare void @typed(ptr(ptr(i32) (i32)))", "void(ptr)"))
		self.assertEqual(reasons, [])
		AUDIT["WORK"].mkdir(parents=True, exist_ok=True)
		path = AUDIT["WORK"] / "typed-result.xlls"
		path.write_text(draft + "\n")
		doc = json.loads(subprocess.check_output([AUDIT["ROOT"] / "build/xllc", "inspect", path, "--json"]))
		self.assertTrue(AUDIT["prototype_matches"](trees["typed"], doc["declarations"][0]))
		for name in names[2:]:
			# Never promote a partial callback shape to a structural declaration.
			with self.subTest(name=name):
				reasons = []
				self.assertEqual(AUDIT["candidate"]("@" + name, trees[name], reasons),
					(f"declare void @{name}(ptr)", "void(ptr)"))
				self.assertIn("opaque callback", reasons)
				if name in ("bare", "empty"):
					# Neither an empty group nor a single argument disambiguates ptr.
					self.assertIn("ambiguous unannotated pointer result", reasons)


class Suggestions(unittest.TestCase):
	"""Check the development CLI against controlled binding inputs."""

	def setUp(self):
		"""Keep the expected suggestion categories independent of maintained coverage."""
		AUDIT["WORK"].mkdir(parents=True, exist_ok=True)
		directory = tempfile.TemporaryDirectory(dir=AUDIT["WORK"])
		self.addCleanup(directory.cleanup)
		self.strings = Path(directory.name) / "string.xlls"
		self.strings.write_text("declare i64 @strlen(ptr)\ndeclare ptr @memcpy(ptr, ptr, i64)\n"
			"declare ptr @memmove(ptr, ptr(&const), i64)\n; @skip memset — fixture omission\n")
		self.streams = Path(directory.name) / "stdio.xlls"
		self.streams.write_text("%FILE = type opaque\ndeclare ptr(%FILE) @tmpfile()\ndeclare i32 @fclose(ptr(%FILE))\n")

	def test_mismatch(self):
		"""Reject an incorrect lowered signature even when its public name matches."""
		self.strings.write_text("declare i32 @strlen(ptr)\n")
		with self.assertRaises(subprocess.CalledProcessError) as error:
			self.command("--binding", self.strings)
		self.assertEqual(error.exception.returncode, 1)
		self.assertEqual(json.loads(error.exception.output)["bound"]["strlen"]["status"], "mismatch")

	def command(self, *args):
		"""Collect stdout exactly as a developer or JSON consumer would receive it."""
		return subprocess.check_output([sys.executable, AUDIT["__file__"], "--clang", CLANG, *args], text=True)

	def test_draft(self):
		"""Keep the baseline intact and split review-only cases from printable declarations."""
		path = self.strings
		before = path.read_bytes()
		default = self.command("--binding", path)
		draft = self.command("--suggest", "--binding", path)
		evidence = self.command("--suggest", "--json", "--binding", path)
		self.assertEqual(self.command("--suggest", "--binding", path), draft)
		self.assertEqual(self.command("--suggest", "--json", "--binding", path), evidence)
		self.assertEqual(path.read_bytes(), before)
		self.assertEqual((AUDIT["WORK"] / "report.json").read_text(), default)
		report = json.loads(evidence)
		rows = report.pop("suggestions")
		stats = report.pop("verification")
		self.assertEqual(stats["missing"], len(AUDIT["REVIEWED"]) - 4)
		self.assertEqual(stats["verified_missing"], sum(row["category"] == "missing" for row in rows.values()))
		self.assertGreater(stats["verified_missing"], 0)
		if sys.platform == "darwin":
			# Darwin may select a distinct realpath entry point for the active SDK.
			case = stats["platform_reviews"]["realpath"]
			self.assertEqual(case["xllc_object"], "_realpath")
			self.assertIn(case["status"], ("redirect", "matched"))
		else:
			# glibc selects a scanner according to its language and feature profile.
			case = stats["platform_reviews"]["sscanf"]
			self.assertEqual(case["xllc_object"], "__isoc99_sscanf")
			self.assertTrue(case["clang_abi"]["variadic"])
			self.assertIn(case["status"], ("redirect", "matched"))
		self.assertEqual(report, json.loads(default))
		self.assertEqual(set(report["bound"]), {"strlen", "memcpy", "memmove"})
		self.assertEqual(report["skipped"], {"memset": "fixture omission"})
		self.assertEqual(set(report["missing"]), set(AUDIT["REVIEWED"]) - report["bound"].keys() - report["skipped"].keys())
		self.assertEqual(report["counts"]["verified"], len(report["bound"]))
		self.assertEqual(set(rows), set(AUDIT["REVIEWED"]))
		missing, annotations = draft.split("; Existing annotation improvements")
		self.assertEqual(rows["memmove"]["category"], "unchanged")
		self.assertEqual(rows["memset"]["category"], "skipped")
		self.assertIn("declare i32 @memcmp(ptr(&const), ptr(&const), i64)", missing)
		self.assertIn("declare i64 @strlen(ptr(&const i8))", annotations)
		self.assertEqual(rows["strlen"]["current"], "declare i64 @strlen(ptr)")
		self.assertEqual(rows["strlen"]["category"], "annotation")
		self.assertEqual(rows["strlen"]["predicted_signature"], rows["strlen"]["clang_signature"])
		self.assertEqual(rows["strlen"]["verification"], "verified")
		self.assertEqual(rows["strchr"]["verification"], "unverified")
		self.assertEqual(rows["memcpy"]["declaration"], "declare ptr @memcpy(ptr, ptr(&const), i64)")
		self.assertEqual(rows["strchr"]["category"], "review")
		self.assertNotIn("@strchr(", draft)
		self.assertIn("alias protected input", draft)

	def test_streams(self):
		"""Combine a generated stream provider with a separate opaque FILE identity."""
		report = json.loads(self.command("--suggest", "--header", "stdio.h", "--json", "--binding", self.streams))
		self.assertEqual(set(report["bound"]), {"tmpfile", "fclose"})
		rows = report["suggestions"]
		self.assertEqual(rows["tmpfile"]["category"], "unchanged")
		self.assertEqual(rows["fclose"]["current"], "declare i32 @fclose(ptr(%FILE))")
		self.assertEqual(rows["fgetc"]["verification"], "verified")
		draft = AUDIT["review_text"](report)
		self.assertEqual(draft.count("%FILE = type opaque"), 1)
		with tempfile.TemporaryDirectory(dir=AUDIT["WORK"]) as directory:
			root = Path(directory)
			(root / "streams.xlls").write_text(draft)
			(root / "maintained.xlls").write_bytes(self.streams.read_bytes())
			path = root / "both.xlls"
			path.write_text("""&import "maintained.xlls" { @tmpfile }
&import "streams.xlls" { @fgetc }
; Exercise the generated consumer with a stream from another provider.
define i32 @example() {
	%file = @tmpfile()
	%value = @fgetc(%file)
	ret i32 %value
}
""")
			expanded = subprocess.check_output([AUDIT["ROOT"] / "build/xllc", "expand", path], text=True)
			self.assertEqual(expanded.count("%FILE = type opaque"), 1)
			subprocess.run([CLANG, "-x", "ir", "-c", "-", "-o", root / "both.o"], input=expanded,
				capture_output=True, text=True, check=True)

	def test_handle_conflict(self):
		"""A concrete FILE declaration prevents sharing the proposed opaque identity."""
		AUDIT["WORK"].mkdir(parents=True, exist_ok=True)
		with tempfile.TemporaryDirectory(dir=AUDIT["WORK"]) as directory:
			path = Path(directory) / "provider.xlls"
			for identity in ("%FILE", '%"FILE"', r'%"F\49LE"'):
				# A quoted spelling must not bypass a conflicting concrete layout.
				with self.subTest(identity=identity):
					path.write_text(identity + " = type { i32 }\n")
					report = json.loads(self.command("--suggest", "--header", "stdio.h", "--json", "--binding", path))
					self.assertEqual(report["verification"]["verified_missing"], 0)
					self.assertIn("non-opaque", " ".join(report["suggestions"]["fgetc"]["reasons"]))
					# Matching public opaque providers remain shareable under every spelling.
					path.write_text(identity + " = type opaque\n")
					report = json.loads(self.command("--suggest", "--header", "stdio.h", "--json", "--binding", path))
					self.assertEqual(report["suggestions"]["fgetc"]["verification"], "verified")

	def test_comparison(self):
		"""Use synthetic profiles to test intersection without claiming native host coverage."""
		report = json.loads(self.command("--header", "stdio.h", "--suggest", "--json", "--binding", self.streams))
		compare = AUDIT["compare_pilots"]
		self.assertIsNone(compare([report])["common_verified"])
		with self.assertRaises(ValueError):
			compare([report, report])
		profiles = []
		for triple in ("arm64-apple-macosx27.0.0", "aarch64-unknown-linux-gnu", "x86_64-unknown-linux-gnu"):
			# Isolate the fixture from the real report and from sibling target data.
			copy = json.loads(json.dumps(report))
			copy["host"].update(target=triple, sdk_or_libc="glibc fixture" if "linux" in triple else "macOS SDK fixture")
			profiles.append(copy)
		profiles[-1]["suggestions"]["fgetc"]["declaration"] = "declare i32 @fgetc(ptr)"
		summary = compare(profiles)
		self.assertEqual(summary["missing_targets"], [])
		self.assertNotIn("fgetc", summary["common_declarations"])
		self.assertEqual(summary["common_verified"], report["verification"]["verified_missing"] - 1)

	def test_conflict(self):
		"""Surface contradictory and stale skips while preserving the audit failure."""
		AUDIT["WORK"].mkdir(parents=True, exist_ok=True)
		with tempfile.TemporaryDirectory(dir=AUDIT["WORK"]) as directory:
			path = Path(directory) / "conflict.xlls"
			path.write_text("declare i64 @strlen(ptr)\n; @skip strlen — conflict\n; @skip old_name — removed\n")
			with self.assertRaises(subprocess.CalledProcessError) as error:
				self.command("--suggest", "--binding", path)
			self.assertEqual(error.exception.returncode, 1)
			self.assertIn("binding conflicts with skip", error.exception.output)
			self.assertIn("stale skip old_name", error.exception.output)
			self.assertNotIn("@strlen(", error.exception.output)

	def test_export_collision(self):
		"""Do not redeclare a physical function already exported under another public name."""
		AUDIT["WORK"].mkdir(parents=True, exist_ok=True)
		with tempfile.TemporaryDirectory(dir=AUDIT["WORK"]) as directory:
			path = Path(directory) / "alias.xlls"
			current = "declare i64 @strlen(ptr(i8))"
			path.write_text(current + "\n&export @strlen as @length\n")
			report = json.loads(self.command("--suggest", "--json", "--binding", path))
			self.assertIn("strlen", report["missing"])
			row = report["suggestions"]["strlen"]
			self.assertEqual(row["category"], "review")
			self.assertEqual(row["current"], current)
			self.assertIn("already exported", " ".join(row["reasons"]))
			draft = self.command("--suggest", "--binding", path)
			self.assertNotIn("@strlen(", draft)
			self.assertIn("already exported", draft)

	def test_selected_binding(self):
		"""Leave explicit skips, matching declarations and stronger contracts alone."""
		AUDIT["WORK"].mkdir(parents=True, exist_ok=True)
		directory = tempfile.TemporaryDirectory(dir=AUDIT["WORK"])
		self.addCleanup(directory.cleanup)
		path = Path(directory.name) / "selected.xlls"
		source = """; @skip memmove — manually omitted
declare i64 @strlen(ptr(&const i8))
declare i32 @strcmp(ptr(i8), ptr)
"""
		path.write_text(source)
		report = json.loads(self.command("--suggest", "--json", "--binding", path))
		self.assertEqual(path.read_text(), source)
		rows = report["suggestions"]
		self.assertEqual(rows["memmove"]["category"], "skipped")
		self.assertIsNone(rows["memmove"]["declaration"])
		self.assertEqual(rows["strlen"]["category"], "unchanged")
		self.assertEqual(rows["strcmp"]["category"], "review")
		draft = AUDIT["review_text"](report)
		self.assertIn("manually omitted", draft)
		for name in ("memmove", "strlen", "strcmp"):
			# No suppressed declaration may appear among the printable candidates.
			self.assertNotIn("@" + name + "(", draft)


if __name__ == "__main__":
	# Explicit developer invocation only, independent of make test.
	unittest.main()
