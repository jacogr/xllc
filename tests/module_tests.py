# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise physical module providers, imports and consumer diagnostics."""

import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile

from rejection_tests import cases
from runner.operations import binding_args
from runner_support import bootstrap, build, inspect_json, llvm, report, run_example, selected


def native_imports():
	"""Check file-local imports and pass-one discovery outside the repository cwd."""
	driver = (build / "xllc").resolve()
	# The fixture executable separately probes the legacy disk provider.
	headers = Path("bindings").resolve()
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	link = clang + shlex.split(os.environ.get("LDFLAGS", ""))
	env = dict(os.environ)
	env.pop("XLLC_BINDINGS_DIR", None)
	with tempfile.TemporaryDirectory(dir=build, prefix="imports ") as folder:
		work = Path(folder).resolve()
		sub = work / "child"
		sub.mkdir()
		root = work / "main.xlls"
		child = sub / "request.xlls"
		user = sub / "user api.xlls"
		user.write_text('declare void @"free"(ptr)\n')
		root.write_text('&include "child/request.xlls"\n')
		ordinary = (
			'; ignored::@comment\n@text = constant [11 x i8] c"ignored::@x"\n'
			'declare void @libc.free()\ndeclare void @"ignored::quoted"()\n'
		)
		source = (
			'@release = internal constant ptr libc::@free\n'
			'declare void @header() prefix ptr libc::@strlen\n'
			'define ptr @allocate() {\n  %p = call ptr mem::@malloc(i64 1)\n  ret ptr %p\n}\n'
			+ ordinary + '&import <stdlib.h> as libc\n&import <stdlib.h> as libc\n'
			'&import "user api.xlls" as libc\n&import <string.h> as libc\n&import <stdlib.h> as mem\n'
		)
		child.write_text(source)

		def inspect_file(status, environment=None):
			"""Run from a directory that contains neither the user nor shipped provider."""
			# Explicit environment probes exercise legacy fallback without registrations.
			flags = binding_args() if environment is None else ()
			return report(subprocess.run([driver, "inspect", root, *flags, "--json"], cwd=work,
				env=env if environment is None else environment,
				capture_output=True, timeout=15), status)

		doc = inspect_file(0)
		if [item["name"] for item in doc["declarations"]] != ["@release", "@header", "@allocate", "@text", "@libc.free", '@"ignored::quoted"', "@free", "@strlen", "@malloc"]:
			# Only selected physical names follow the ordinary declarations.
			sys.exit(f"native_imports: unexpected declarations {doc}")
		for label, compiler in (("bootstrap", [sys.executable, bootstrap]), ("native", [driver])):
			# Check resolved matches through internal records rather than extending inspect.
			bc = work / (label + ".bc")
			app = work / label
			subprocess.run([*compiler, "build", "tests/native/imports.xlls", *binding_args(), "-o", bc], check=True, timeout=30)
			subprocess.run([*link, bc, "-o", app], check=True, timeout=30)
			subprocess.run([app, root, str(headers) + "/"], check=True, cwd=work, env=env, timeout=15)
		result = subprocess.run([driver, "expand", root, *binding_args()], cwd=work, env=env,
			capture_output=True, check=True, timeout=15)
		if b"prefix ptr @strlen" not in result.stdout or ordinary.encode() not in result.stdout:
			# Header references change while quoted and dotted native spellings survive.
			sys.exit(f"native_imports: unexpected expansion {result}")
		for environment in (dict(env, XLLC_BINDINGS_DIR=""), dict(env, XLLC_BINDINGS_DIR="relative")):
			# Empty and cwd-relative overrides both need a located correction.
			error = inspect_file(1, environment)["diagnostics"][0]
			if error["code"] != "missing_bindings_directory" or "XLLC_BINDINGS_DIR" not in error["help"]:
				# The remedy must identify the development configuration.
				sys.exit(f"native_imports: provider configuration {error}")
		child.write_text(ordinary + '&import "user api.xlls" as local\n@p = constant ptr local::@free\n')
		inspect_file(0, env)
		inspect_file(0, dict(env, XLLC_BINDINGS_DIR="relative"))
		sources, expected = cases("native_imports", Path("tests/fixtures/imports"))
		for case, source in sources.items():
			code, token = expected[case]
			child.write_text(source)
			error = inspect_file(1)["diagnostics"][0]
			location = error["location"]
			if error["code"] != code or location["path"] != str(child) or selected(child.read_bytes(), location) != token:
				# Physical origins must survive inclusion and deferred lookup.
				sys.exit(f"native_imports: {case} expected {code} at {token!r} in {child}\n{source}got {error}")
		for declaration in ('declare void @other(ptr)\n&export @other as @free', 'declare i32 @free(ptr)'):
			# A different symbol or an incompatible prototype makes the use ambiguous.
			user.write_text(declaration + "\n")
			child.write_text('@p = constant ptr api::@free\n&import <stdlib.h> as api\n&import "user api.xlls" as api\n')
			errors = inspect_file(1)["diagnostics"]
			if ([item["related"]["location"]["line"] for item in errors] != [2, 3] or
					any(item["code"] != "ambiguous_import" or selected(child.read_bytes(), item["location"]) != "api::@free" for item in errors)):
				# Both registrations must be locatable from the conflicting use.
				sys.exit(f"native_imports: ambiguity {errors}")
		sibling = sub / "sibling.xlls"
		use = "@callback = constant ptr api::@free\n"
		registration = "&import <stdlib.h> as api\n"
		for owner, consumer in ((child, sibling), (root, child), (child, root)):
			# A namespace never crosses a sibling, child or parent boundary.
			root.write_text('&include "child/request.xlls"\n&include "child/sibling.xlls"\n')
			child.write_text("")
			sibling.write_text("")
			owner.write_text(owner.read_text() + registration)
			consumer.write_text(consumer.read_text() + use)
			error = inspect_file(1)["diagnostics"][0]
			if error["code"] != "unknown_import_namespace" or error["location"]["path"] != str(consumer):
				# The error belongs to the physical consumer.
				sys.exit(f"native_imports: namespace leaked {error}")


def native_mixed():
	"""Compose cyclic providers and check public spellings through assembly and inspection."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build, prefix="mixed providers ") as folder:
		work = Path(folder).resolve()
		root = work / "root.xlls"
		api = work / "api.xlls"
		leaf = work / "leaf.xlls"
		other = work / "other.xlls"
		api.write_text("""&include "leaf.xlls"
&export @memory.allocate as @go
&export @counter as @value
&import "other.xlls" {}
""")
		leaf.write_text("""&include "api.xlls"
%Token = &struct { n: i32 }
&const Size = 2
&enum Code { One, Two }
@counter = global i32 1
@hidden = internal global i32 0
@unused = external global i8
declare i32 @abs(i32)
declare void @idle()
declare void @callback()
@cb = global ptr @"callback"
; Keep a private implementation in the emitted module.
define private void @secret() { ret void }
; Retain the helper even without a direct import.
define i32 @memory.allocate(i32 %x) {
  &ret @abs(%x)
}
""")
		other.write_text('&import "api.xlls" {}\n@nested = global i32 1\n')
		root.write_text("""&import "api.xlls" { @go, %Token, &Code::Two, &Size }
&import "api.xlls" as ns
@x = global ptr @go
@a = global i32 &Size
@b = global i32 ns::&Code::Two
@t = global ns::%Token zeroinitializer
@p = global ptr ns::@value
; Read a selected type with a qualified count.
define i32 @read(%Token %x, [ns::&Size x i8] %b) {
  &ret %x/n
}
; Call through a namespace using the selected member.
define i32 @main() {
  &ret ns::@go(&Code::Two)
}
""")
		ir = subprocess.check_output([driver, "expand", root], timeout=15)
		subprocess.run([llvm / "llvm-as", "-o", work / "out.bc"], input=ir, check=True, timeout=15)
		# A second expansion must use the same physical spellings and activation order.
		if ir != subprocess.check_output([driver, "expand", root], timeout=15):
			sys.exit("native_mixed: unstable activation")
		for fragment in (b"@x = global ptr @memory.allocate", b"call i32 @memory.allocate(i32 1)",
				b"@p = global ptr @counter", b"@a = global i32 2", b"@b = global i32 1",
				b"@t = global %Token zeroinitializer", b"@read(%Token %x, [2 x i8] %b)",
				b'@cb = global ptr @"callback"', b"define private void @secret", b"@nested = global",
				b"declare void @callback()", b"declare i32 @abs(i32)", b"define i32 @memory.allocate"):
			# Shared leaves contribute one definition, even when reached through a cycle.
			if ir.count(fragment) != 1:
				sys.exit(f"native_mixed: expected one {fragment!r} in {ir!r}")
		# Ignore unselected storage and functions while retaining callback-only declarations.
		if any(word in ir for word in (b"@idle", b"@unused", b"ns::", b"@go", b"&export")):
			sys.exit(f"native_mixed: leaked spelling {ir!r}")
		doc = report(subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True, timeout=15), 0)
		choice, ns = doc["imports"][:2]
		names = ["@go", "%Token", "&Code::Two", "&Size"]
		# Explicit selections have no namespace bindings, including after actual use.
		if (choice["symbols"] or choice["bindings"] or [row["name"] for row in choice["selections"]] != names
				or ns["symbols"] != ["&Code::Two", "%Token", "value", "&Size", "go"]):
			sys.exit(f"native_mixed: wrong inventory {doc['imports']}")
		member, typ, _, _, call = ns["bindings"]
		text = subprocess.check_output([driver, "inspect", root, "--usage"], text=True, timeout=15)
		# Text uses the complete qualified spelling and the member's own location.
		if (f"{root}:5:17  used ns::&Code::Two -> &Code::Two  {leaf}:4:19" not in text
				or f"{root}:6:13  used ns::%Token -> %Token  {leaf}:2:1" not in text):
			sys.exit(f"native_mixed: wrong qualified navigation {text}")
		# Both endpoints must navigate to original source bytes across an included leaf.
		if (selected(leaf.read_bytes(), typ, "target_range") != "%Token"
				or selected(root.read_bytes(), typ, "first_use_range") != "ns::%Token"
				or selected(leaf.read_bytes(), member, "target_range") != "Two"
				or selected(root.read_bytes(), member, "first_use_range") != "ns::&Code::Two"
				or selected(api.read_bytes(), call, "export_range") != "@go"
				or selected(leaf.read_bytes(), call, "name_range") != "@memory.allocate"):
			sys.exit(f"native_mixed: wrong binding ranges {ns}")
		uses = {(row["kind"], selected(root.read_bytes(), row)) for row in doc["usage"] if row["source"] == 0}
		# A namespace use never consumes its selective counterpart.
		if not all(("selective", name) in uses for name in names) or ("namespace", "ns::%Token") not in uses:
			sys.exit(f"native_mixed: wrong usage {uses}")
		root.write_text('&import "api.xlls" {}\n')
		empty = subprocess.check_output([driver, "expand", root], timeout=15)
		# An empty registration retains definitions and their required prototypes.
		if b"declare i32 @abs" not in empty or b"declare void @callback" not in empty or b"@idle" in empty:
			sys.exit(f"native_mixed: wrong implicit activation {empty!r}")
		for word in ("@secret", "@hidden", "@nested", "@counter", "@memory.allocate", "%Absent", "&Code::Bad"):
			# Private, internal, transitive, renamed and absent targets are all unavailable.
			root.write_text('&import "api.xlls" as ns\n@bad = global ptr ns::' + word + "\n")
			error = inspect_json(root, 1)["diagnostics"][0]
			expected = {"@secret": "private_access", "@hidden": "internal_access"}.get(word, "missing_import_export")
			if error["code"] != expected or selected(root.read_bytes(), error["location"]) != "ns::" + word:
				sys.exit(f"native_mixed: wrong inaccessible target {error}")
		sources, expected = cases("native_mixed", Path("tests/fixtures/mixed"))
		for case, source in sources.items():
			code, token = expected[case]
			root.write_text(source)
			error = inspect_json(root, 1)["diagnostics"][0]
			if token != "-":
				# Provider conflicts can point outside the consumer. Only the primary code is fixed.
				sys.exit(f"native_mixed: {case} expected '-' for {code}, got {token!r}")
			if error["code"] != code:
				# Root mappings and unrelated physical definitions must also be validated.
				sys.exit(f"native_mixed: {case} expected {code} in {root}\n{source}got {error}")
		root.write_text('&import "api.xlls" as ns\n&import "other.xlls" as ns\n@p = global ptr ns::@go\n')
		other.write_text("declare i32 @different(i32)\n&export @different as @go\n")
		# Competing providers cannot silently redirect an explicit qualified use.
		if inspect_json(root, 1)["diagnostics"][0]["code"] != "ambiguous_import":
			sys.exit("native_mixed: conflicting namespace accepted")
		(work / "data").write_bytes(b"payload")
		api.write_text('&const File = &embed z"data"\n@b = private constant ptr &File\n')
		root.write_text('&const First = &z"1"\n&const Second = &z"2"\n'
			'@a = private constant ptr &Second\n&import "api.xlls" {}\n')
		backing = subprocess.check_output([driver, "expand", root], timeout=15)
		# A later input ID must never reuse an earlier inline literal's backing.
		if b'c"2\\00"' not in backing or b'c"payload\\00"' not in backing:
			sys.exit(f"native_mixed: collided backing slots {backing!r}")


def inspect_usage(root, status):
	"""Check the usage report for a consumer of the temporary providers."""
	result = subprocess.run([build / "xllc", "inspect", root, "--usage", "--json"], capture_output=True)
	return report(result, status)


def reject_access(root, owner, source, spelling, target, code, repair):
	"""Check both authored ranges and the remedy, then reject expansion without usage collection."""
	root.write_text(source)
	doc = inspect_usage(root, 1)
	error = doc["diagnostics"][0]
	related = error.get("related", {}).get("location", {})
	if ("usage" in doc or error["code"] != code or repair not in error["help"]
			or error["location"]["path"] != str(root) or selected(root.read_bytes(), error["location"]) != spelling
			or related.get("path") != str(owner) or selected(owner.read_bytes(), related) != target):
		# Never blame a lowered token or a declaration with similar text.
		sys.exit(f"wrong access diagnostic for {source!r}: {error}")
	result = subprocess.run([build / "xllc", "expand", root], capture_output=True)
	if result.returncode != 1 or result.stdout or code.encode() not in result.stderr:
		# Validation is independent of inspection and LLVM assembly.
		sys.exit(f"unexpected expansion for {source!r}: {result}")


def native_visibility():
	"""Compare sibling isolation and selection hooks across opposite discovery orders."""
	base = build / "visibility"
	base.mkdir(exist_ok=True)
	for order in ("ab", "ba"):
		# Change both source and candidate IDs while retaining the same graph.
		(base / f"{order}.xlls").write_text("".join(f'&include "{key}.xlls"\n' for key in order))
	(base / "a.xlls").write_text('&include "leaf.xlls"\ndeclare void @left()\n')
	(base / "leaf.xlls").write_text('&include "a.xlls"\n%Token = &struct { n: i32 }\n&enum Code { One, Two }\n&const Code.Other = 3\n'
		'define private void @secret() { ret void }\ndefine internal void @inside() { ret void }\n'
		'@local = private global i8 1\n@shared = internal global i8 2\n')
	(base / "b.xlls").write_text('; %Token &Code::One\n@right = global ptr api::@on\n&import "api.xlls" as api\n')
	(base / "api.xlls").write_text('&include "prototypes.ll"\n')
	(base / "prototypes.ll").write_text('declare void @on()\ndeclare void @off()\n')
	run_example("native_visibility", 0, "tests/native", stderr=b"")


def native_managed_visibility():
	"""Check managed linkage, inherited member visibility and inferred private layouts."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build, prefix="managed visibility ") as folder:
		leaf = Path(folder) / "leaf.xlls"
		root = Path(folder) / "main.xlls"
		forms = ("%Box = &struct { value: i32 }", "%Alias = &alias i32", '&const Label = &s"ok"',
			"&enum State { Ready, Done }", "%Key = &trait { i32 @hash(&const Self) }")
		for linkage in ("private", "internal", "public"):
			# Public declarations have no written prefix.
			prefix = "" if linkage == "public" else linkage + " "
			lines = [prefix + form for form in forms]
			leaf.write_text("\n".join(lines) + "\n")
			items = inspect_json(leaf)["declarations"]
			data = leaf.read_bytes()
			if ([item["linkage"] for item in items] != [linkage] * len(forms) or
					[selected(data, item) for item in items] != lines or
					any(selected(data, item, "name_range") != item["name"] for item in items)):
				# The modifier is part of the declaration but outside its name.
				sys.exit(f"incorrect managed linkage or spans: {items}")
			subprocess.run([driver, "check", leaf], check=True)

		leaf.write_text("&generic T\ninternal %Box\n = &struct { value: ptr(T) }\n")
		if b"internal &struct %Box" not in subprocess.check_output([driver, "inspect", leaf]):
			# Trivia before the equals must not discard the modifier or binder.
			sys.exit("lost visibility on split generic layout")
		leaf.write_text("private %Box &struct { value: i32 }\n")
		if inspect_json(leaf, 1)["diagnostics"][0]["code"] != "missing_equals":
			# Prefixes must preserve existing managed syntax diagnostics.
			sys.exit("missing separator after private type name")
		leaf.write_text("""private %Hidden = &struct { value: i32 }
internal %Alias = &alias i32
private &enum Secret { One, Two }
internal &enum State { Ready, Done }
%Raw = type opaque
@storage = internal global i32 1
define private void @helper() { ret void }
define %Hidden @make() { ret %Hidden { i32 42 } }
""")
		items = {item["name"]: item for item in inspect_json(leaf)["declarations"]}
		if ("linkage" in items["%Raw"] or not items["%Raw"]["native"] or
				[items[key]["linkage"] for key in ("@storage", "@helper", "@make")] != ["internal", "private", "external"]):
			# Native declarations continue to use LLVM linkage rules.
			sys.exit(f"unexpected native linkage: {items}")
		for statement in ("declare void @take(%Hidden)", "@a = global i32 &Secret::Two"):
			# Includes never expose private constructors or members.
			root.write_text('&include "leaf.xlls"\n' + statement + "\n")
			error = inspect_usage(root, 1)["diagnostics"][0]
			if error["code"] != "private_access" or "public operation" not in error["help"]:
				# Private names cannot be repaired by selecting the name.
				sys.exit(f"unexpected private diagnostic: {error}")
		root.write_text('&include "leaf.xlls"\ndeclare void @take(%Alias)\n@b = global i32 &State::Ready\n')
		usage = inspect_usage(root, 0)["usage"]
		if [(row["name"], row["kind"]) for row in usage] != [("%Alias", "direct"), ("&State::Ready", "direct")]:
			# Internal symbols are available throughout the include closure.
			sys.exit(f"unexpected managed visibility: {usage}")
		for name in ("%Hidden", "%Alias", "&Secret::Two", "&State::Ready"):
			# Neither private nor internal names are public provider exports.
			root.write_text(f'&import "leaf.xlls" {{ {name} }}\n')
			expected = "private_access" if name in ("%Hidden", "&Secret::Two") else "internal_access"
			if inspect_json(root, 1)["diagnostics"][0]["code"] != expected:
				# Reject explicit hidden names at the import site.
				sys.exit(f"wrong hidden selection diagnostic for {name}")
		root.write_text('&import "leaf.xlls" { @make }\ndefine i32 @main() {\n %v = @make()\n &ret %v/value\n}\n')
		expanded = subprocess.check_output([driver, "expand", root])
		if b"extractvalue %Hidden %v, 0" not in expanded:
			# A returned value retains its layout without exposing the source name.
			sys.exit(f"lost inferred layout: {expanded}")
		subprocess.run([driver, "check", root], check=True)


def native_managed_access():
	"""Check authored names, inferred private layouts and receiver provenance."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build) as folder:
		base = Path(folder).resolve()
		root, api, ext = [base / name for name in ("main.xlls", "api.xlls", "ext.xlls")]
		api.write_text("""private %Hidden = &struct { value: i32 }
internal %Inside = &alias i32
private %Key = &trait { i32 @hash(&const Self) }
private &const Width = 2
&enum Code { One, Two }
define private i32 @secret() { ret i32 1 }
define %Hidden @make() { ret %Hidden { i32 42 } }
define i32 @hidden.get(%Hidden %x) { &ret %x/value }
%Box = &struct { field: i32 }
%Alias = &alias %Box
declare i32 @box.read(%Box)
""")
		ext.write_text('&import "api.xlls" { %Box }\ndefine i32 @box.extra(%Box %x) { &ret %x/field }\n')

		include = '&include "api.xlls"\n'
		for code, word, target in (
				("%Bad = &alias %Hidden", "%Hidden", "%Hidden"),
				("declare void @take(ptr(%Hidden))", "%Hidden", "%Hidden"),
				("&generic T: %Key\ndefine void @use(ptr(T) %x) { ret void }", "%Key", "%Key"),
				("%Bad = &struct { bytes: [&Width x i8] }", "&Width", "Width"),
				("define i32 @use() { &ret @secret() }", "@secret", "@secret"),
				("define ptr @use() { &ret @secret }", "@secret", "@secret")):
			# Includes cannot repair private access, even in unused contracts.
			reject_access(root, api, include + code + "\n", word, target, "private_access", "public operation")
		ns = '&import "api.xlls" as ns\n'
		reject_access(root, api, ns + "%Bad = &alias %Inside\n", "%Inside", "%Inside", "internal_access", "&include")
		reject_access(root, api, '&import "api.xlls" { &Code::One }\n@bad = global i32 &Code::Two\n',
			"&Code::Two", "Two", "missing_import", "&import")
		body = "define i32 @run(%Box %box) { &ret %box.read() }\n"
		reject_access(root, api, '&import "api.xlls" { %Box }\n' + body, "read", "@box.read", "missing_import", "&import")
		alias = "%Local = &alias ns::%Alias\n" + body.replace("%Box", "%Local")
		extra = body.replace("%Box", "ns::%Box").replace("read()", "extra()")
		reject_access(root, ext, ns + '&import "ext.xlls" as other\n' + extra, "extra", "@box.extra", "missing_import", "&import")
		for source, operation, kind in (
				(ns + alias, "@box.read", "namespace"),
				('&import "api.xlls" { %Box, @box.read }\n' + body, "@box.read", "selective"),
				(ns + '&import "ext.xlls" { @box.extra }\n' + extra, "@box.extra", "selective"),
				(ns + "define i32 @run() {\n %v = ns::@make()\n %Local = &alias &typeof(%v)\n"
					" ~copy: %Local = %v\n &ret ~copy.get()\n}\n", "@hidden.get", "namespace")):
			# Verify actual prototype activation as well as the selected source identity.
			root.write_text(source)
			subprocess.run([driver, "check", root], check=True)
			usage = json.loads(subprocess.check_output([driver, "inspect", root, "--usage", "--json"]))["usage"]
			if [(row["name"], row["kind"]) for row in usage if row["name"] == operation] != [(operation, kind)]:
				# Neither inference nor a transparent alias may change the provider.
				sys.exit(f"wrong receiver origin: {usage}")

		# Focused inspection must enforce access only in the selected body.
		root.write_text(ns + alias + "define i32 @bad() { &ret @secret() }\n")
		subprocess.run([driver, "inspect", root, "--symbol", "@run"], stdout=subprocess.PIPE, check=True)
		error = report(subprocess.run([driver, "inspect", root, "--symbol", "@bad", "--json"], capture_output=True), 1)
		if error["diagnostics"][0]["code"] != "private_access":
			# Resolving the sibling's signature alone cannot authorize its body.
			sys.exit(f"unexpected focused access result: {error}")


def native_operand_access():
	"""Verify original LLVM spans without turning validation into an IR rewrite."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build) as folder:
		base = Path(folder).resolve()
		root, leaf = base / "root.xlls", base / "leaf.xlls"
		leaf.write_text("""private %Hidden = &struct { n: i32 }
%Remote = type { i32 }
@count = internal global i32 1
define private void @secret() { ret void }
define void @visible() { ret void }
declare void @idle()
""")
		include = '&include "leaf.xlls"\n'
		namespace = '&import "leaf.xlls" as api\n'

		for source, name in (
				('define void @run() {\n call void @"se\\63ret"()\n ret void\n}', '@"se\\63ret"'),
				("declare void @use(ptr)\ndefine void @run() {\n call void @use(ptr @secret)\n ret void\n}", "@secret"),
				("@table = constant [1 x ptr] [ptr @secret]", "@secret"),
				("!0 = !{ptr @secret}", "@secret"),
				("declare void @run() prefix ptr @secret", "@secret")):
			# Native calls, callbacks, initializers, metadata and attributes use one rule.
			reject_access(root, leaf, include + source + "\n", name, "@secret", "private_access", "public operation")
		for source, name in (
				("define void @run() {\n %v = freeze %Hidden zeroinitializer\n ret void\n}", "%Hidden"),
				('define void @run() {\n %v = freeze %"Hid\\64en" zeroinitializer\n ret void\n}', '%"Hid\\64en"'),
				("define void @run() {\nblockaddress:\n %v = freeze %Hidden zeroinitializer\n ret void\n}", "%Hidden"),
				("%Outer = type { %Hidden }", "%Hidden"),
				("@value = global %Hidden zeroinitializer", "%Hidden"),
				("declare void @run(ptr byval(%Hidden) %Hidden)", "%Hidden"),
				("define void @run(i32 %Hidden) {\n ~x: %Hidden = zeroinitializer\n ret void\n}", "%Hidden")):
			# A direct-copy body must be checked, and managed annotations remain strict.
			reject_access(root, leaf, include + source + "\n", name, "%Hidden", "private_access", "public operation")
		reject_access(root, leaf, namespace + "@p = global ptr @count\n", "@count", "@count", "internal_access", "&include")
		reject_access(root, leaf, namespace + "@p = global ptr @visible\n", "@visible", "@visible", "missing_import", "&import")
		reject_access(root, leaf, namespace + "@p = global ptr @idle\n", "@idle", "@idle", "missing_import", "&import")
		reject_access(root, leaf, namespace + "@x = global %Remote zeroinitializer\n", "%Remote", "%Remote", "missing_import", "&import")

		native = r"""define i32 @param(i32 %"Hid\64en") {
  %sum = add i32 %Hidden, %Hidden
  ret i32 %sum
}
define i32 @forward() {
entry:
  br label %loop
loop:
  %i = phi i32 [ 0, %entry ], [ %Hidden, %loop ]
  %Hidden = add i32 %i, 1
  %again = icmp ult i32 %Hidden, 2
  br i1 %again, label %loop, label %exit
exit:
  ret i32 %Hidden
}
define void @jump() {
  br label %Hidden
"Hid\64en":
  ret void
}
@address = global ptr blockaddress(@jump, %Hidden)
define ptr @other() {
  ret ptr blockaddress(@jump, %Hidden)
}
define void @opaque() {
  call void asm sideeffect "; @secret %Hidden", ""()
  ret void
}
@text = constant [7 x i8] c"@secret" ; %Hidden and @secret
"""
		root.write_text(include + native)
		ir = subprocess.check_output([driver, "expand", root])
		if native.encode() not in ir:
			# A visibility scan must preserve every byte of already native functions.
			sys.exit(f"native bytes changed: {ir}")
		subprocess.run([driver, "check", root], check=True)
		root.write_text(include + "define i32 @annotated() {\n %Hidden: i32 = add i32 1, 2\n &ret %Hidden\n}\n")
		subprocess.run([driver, "check", root], check=True)
		root.write_text(namespace + '&import "leaf.xlls" { @visible, %Remote }\n'
			'@p = global ptr @visible\n@x = global %Remote zeroinitializer\n@qualified = global ptr api::@idle\n')
		subprocess.run([driver, "check", root], check=True)
		unknown = "@p = global ptr @not_collected\ndefine void @raw() {\n %v = freeze %Unknown poison\n ret void\n}\n"
		root.write_text(include + unknown)
		if unknown.encode() not in subprocess.check_output([driver, "expand", root]):
			# Unknown operands and types still belong to LLVM.
			sys.exit("native_operand_access: unknown operands changed")
