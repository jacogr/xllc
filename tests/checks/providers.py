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
from runner.operations import binding_args, compile_ir
from runner_support import bootstrap, build, inspect_json, llvm, report, selected


def native_imports():
	"""Check file-local imports and pass-one discovery outside the repository cwd."""
	driver = (build / "xllc").resolve()
	# The fixture registers the same project directory before module preparation.
	headers = binding_args()[1]
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	link = clang + shlex.split(os.environ.get("LDFLAGS", ""))
	env = dict(os.environ)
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
			# The unregistered probes exercise quoted imports and unknown keys.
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
		# A missing registration must identify the requesting child, even for an installed key.
		error = inspect_file(1, env)["diagnostics"][0]
		if error["code"] != "unknown_header" or error["location"]["path"] != str(child):
			sys.exit(f"native_imports: missing provider {error}")
		child.write_text(ordinary + '&import "user api.xlls" as local\n@p = constant ptr local::@free\n')
		inspect_file(0, env)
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
		compile_ir(ir, work / "out.bc", timeout=15)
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


def native_mixed_headers():
	"""Check exact provider contracts, export scope and references in active headers."""
	driver = build / "xllc"
	with tempfile.TemporaryDirectory(dir=build, prefix="provider headers ") as folder:
		work = Path(folder).resolve()
		root = work / "root.xlls"
		api = work / "api"
		left = work / "a"
		right = work / "b"
		root.write_text('&import "api" as ns\n@cb = global ptr ns::@f\n')
		for first, second in (("fastcc", "coldcc"), ("coldcc", "fastcc")):
			# Unmodelled conventions cannot share a header even with identical operands.
			api.write_text(f"declare {first} void @f()\ndeclare {second} void @f()\n")
			error = inspect_json(root, 1)["diagnostics"][0]
			if error["code"] != "conflicting_import" or selected(api.read_bytes(), error["location"]) != "@f":
				sys.exit(f"native_mixed_headers: conflicting ABI accepted {error}")
		left.write_text("declare void @f()\n")
		right.write_text("declare extern_weak void @f()\n")
		for first, second in (("a", "b"), ("b", "a")):
			# Keep registration order fixed and vary only the activating operands.
			root.write_text('&import "a" as a\n&import "b" as b\n'
				f'@{first} = global ptr {first}::@f\n@{second} = global ptr {second}::@f\n')
			error = inspect_json(root, 1)["diagnostics"][0]
			result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
			if (error["code"] != "conflicting_import" or result.returncode != 1 or result.stdout
					or b"error[conflicting_import]" not in result.stderr):
				sys.exit(f"native_mixed_headers: inconsistent linkage rejection {error} {result}")
		root.write_text('&import "api" as ns\n@cb = global ptr ns::@go\n')
		for first, second in (("a", "b"), ("b", "a")):
			# Only b can supply the declaration for its own mapping in this graph.
			api.write_text(f'&include "{first}"\n&include "{second}"\n')
			right.write_text("declare void @f()\n&export @f as @go\n")
			doc = inspect_json(root)
			binding = doc["imports"][0]["bindings"][0]
			ir = subprocess.check_output([driver, "expand", root], timeout=15)
			if (doc["sources"][binding["source"]] != str(right) or ir.count(b"declare void @f()") != 1
					or b"@cb = global ptr @f" not in ir):
				sys.exit(f"native_mixed_headers: order-dependent override {binding} {ir!r}")
			right.write_text("&export @f as @go\n")
			# A sibling's declaration alone cannot authorize an override.
			if inspect_json(root, 1)["diagnostics"][0]["code"] != "unknown_export":
				sys.exit("native_mixed_headers: sibling export accepted")
		left.write_text("%T = &struct { n: i32 }\n&enum Len { Two = 2 }\n")
		headers = json.loads(Path("tests/fixtures/native_mixed_headers/headers.json").read_text())
		if not headers:
			# Each requester must exercise expansion, assembly and usage inspection.
			sys.exit("native_mixed_headers: no headers")
		for name, header, lowered, sites in headers:
			# Use separate requesters so earliest-site grouping cannot hide a missing header.
			root.write_text(f'&import "api" {{ {name} }}\n')
			api.write_text('&import "a" as ty\n&const Count = 2\n' + header + "\n")
			ir = subprocess.check_output([driver, "expand", root], timeout=15)
			compile_ir(ir, work / "out.bc", timeout=15)
			doc = report(subprocess.run([driver, "inspect", root, "--usage", "--json"], capture_output=True, timeout=15), 0)
			actual = [[selected(api.read_bytes(), row), selected(left.read_bytes(), row, "target_range")]
				for row in doc["usage"] if row["kind"] == "namespace" and doc["sources"][row["source"]] == str(api)
				and doc["sources"][row["target_source"]] == str(left)]
			if lowered.encode() not in ir or actual != sites or len(doc["usage"]) != len(sites):
				sys.exit(f"native_mixed_headers: incorrect header or provenance for {header!r} {ir!r} {doc['usage']}")
