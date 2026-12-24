# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check module visibility and authored access diagnostics."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

from runner.operations import report
from runner.support import build, inspect_json, run_example, selected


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


def _private_access(root, owner, include, group):
	"""Check private references in managed contracts and direct LLVM operands."""
	rows = json.loads((Path("tests/fixtures") / group / "private.json").read_text())
	if not rows:
		# Never silently skip an entire family of access diagnostics.
		sys.exit(f"{group}: no private references")
	for source, spelling, target in rows:
		# Escaped operands can differ from their declaration spelling.
		reject_access(root, owner, include + source + "\n", spelling, target, "private_access", "public operation")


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
		_private_access(root, api, include, "native_managed_access")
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

		_private_access(root, leaf, include, "native_operand_access")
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
