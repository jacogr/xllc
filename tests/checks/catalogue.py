# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check physical exports, host ABI calls, installed consumers and link inputs."""

import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile

from runner.operations import binding_args
from runner_support import bootstrap, build, clang_args, inspect_json, llvm, project_headers, report, selected, unique


def _vectors(path):
	"""Read each set of declarations only when its check runs."""
	rows = json.loads((Path("tests/fixtures") / path).read_text())
	if not rows:
		# Each file protects a different declaration or diagnostic contract.
		sys.exit(f"{path}: missing catalogue cases")
	return rows


def _host_environment(**settings):
	"""Use the selected SDK for both helper objects and linked consumers."""
	env = dict(os.environ, **settings)
	if sys.platform == "darwin":
		# Make may have supplied the SDK only in LDFLAGS.
		env["SDKROOT"] = env.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
	return env


def native_catalogue():
	"""Verify isolated disk catalogues with both bootstrap and native collection."""
	# Map declared keys to the paths used by the standalone loader probe.
	headers = project_headers()
	link = clang_args() + shlex.split(os.environ.get("LDFLAGS", ""))
	with tempfile.TemporaryDirectory(dir=build, prefix="catalogue ") as folder:
		work = Path(folder).resolve()
		src = work / "sub"
		src.mkdir()
		for name in ("stdlib", "string", "stdio"):
			# The probe resolves all aliases relative to the same requester.
			(src / f"{name}.xlls").symlink_to(headers[f"{name}.h"])
		(src / "allocator.ll").symlink_to(headers["stdlib.h"])
		(src / "strings.ll").symlink_to(headers["string.h"])
		root = work / "root.xlls"
		root.write_text('&include "sub/request.xlls"\n')
		(src / "request.xlls").write_text('declare void @request()\n&include "../shared.ll"\n')
		(work / "shared.ll").write_text("declare void @shared()\n")
		(src / "b.xlls").write_text('&include "../shared.ll"\ndeclare i32 @factory()\n')
		catalogue = src / "a.xlls"
		valid = (
			'&export @factory as @create\n&export @factory as @create\n'
			'&include "b.xlls"\n&include "../shared.ll"\n&include "./a.xlls"\n'
			'declare void @"a.b"()\n&export @a.b as @safe\n'
			'declare void @"simple"()\ndeclare void @"\\65scaped"()\n'
			'declare void @"0"()\n&export @"0" as @zero\n'
			'declare void @left()\ndeclare void @right()\n'
			'&export @left as @right\n&export @right as @left\n'
		)
		rejections = _vectors("native_catalogue/rejections.json")
		for label, compiler in (("bootstrap", [sys.executable, bootstrap]), ("native", [build / "xllc"])):
			# Both front ends must preserve the catalogue implementation's source subset.
			bc = work / (label + ".bc")
			app = work / label
			subprocess.run([*compiler, "build", "tests/native/catalogue.xlls", *binding_args(), "-o", bc], check=True, timeout=30)
			subprocess.run([*link, bc, "-o", app], check=True, timeout=30)
			catalogue.write_text(valid)
			subprocess.run([app, root], check=True, timeout=10)
			for source, code, location, related in rejections:
				# Use fresh processes so each failure sees a new immutable snapshot.
				catalogue.write_text(source + "\n")
				result = subprocess.run([app, root], capture_output=True, text=True, timeout=10)
				primary = f"{catalogue}:{location}" if location else f"{work / 'shared.ll'}:1:14"
				expected = [primary, f"error[{code}]"]
				if related:
					# Both competing spellings must remain locatable across files.
					expected.append(f"{catalogue}:{related}")
				if result.returncode != 1 or any(part not in result.stderr for part in expected):
					# A crash or incidental lookup failure must never satisfy a rejection.
					sys.exit(f"native_catalogue: {label} expected {expected} for {source!r}, got {result}")


def native_import_calls():
	"""Verify selected declarations, mapped operands and execution through the host ABI."""
	driver = build / "xllc"
	probe = Path("tests/native/import_calls.xlls")
	env = dict(os.environ)
	link = clang_args() + shlex.split(os.environ.get("LDFLAGS", ""))
	with tempfile.TemporaryDirectory(dir=build, prefix="import calls ") as folder:
		work = Path(folder).resolve()

		def expand(path):
			"""Return exact expanded bytes so every untouched source gap is testable."""
			return subprocess.run([driver, "expand", path, *binding_args()], env=env, capture_output=True, check=True, timeout=15).stdout

		ir = expand(probe)
		expected = [b"declare ptr @malloc(i64)", b"declare i64 @strlen(ptr)", b"declare void @free(ptr)", b"declare i32 @printf(ptr, ...)"]
		if [line for line in ir.splitlines() if line.startswith(b"declare ")] != expected or b"::" in ir or b"&import" in ir:
			# One declaration per used physical name, in use order including the child.
			sys.exit(f"native_import_calls: unexpected activation {ir!r}")
		for operand in (b"@length = global ptr @strlen", b"@callback = global ptr @malloc", b"call ptr %fn(i64 8)",
				b"call i32 (ptr, ...) @printf(ptr @format, i32 42)"):
			# A generated wrapper or rewritten call argument would change the native operand.
			if operand not in ir:
				# Report the precise identity that failed to survive lowering.
				sys.exit(f"native_import_calls: missing {operand!r}")
		bc = work / "host.bc"
		app = work / "host"
		subprocess.run([driver, "build", probe, *binding_args(), "-o", bc], env=env, check=True, timeout=30)
		subprocess.run([*link, bc, "-o", app], check=True, timeout=30)
		run = subprocess.run([app], capture_output=True, timeout=10)
		if run.returncode or run.stdout != b"42\n" or run.stderr:
			# Both direct and indirect allocations must succeed before printf runs.
			sys.exit(f"native_import_calls: host execution {run}")

		api = work / "api.xlls"
		api.write_text("declare i32 @test(i32)\ndeclare void @unused()\n")
		root = work / "main.xlls"
		registration = '&import "api.xlls" as api'
		callback = "@cb = global ptr api::@test\n"
		raw = '; api::@test\n@"api::test" = global i32 1\n@api.test = global i32 2\n@"api::@test" = global i32 3\n'
		for existing in _vectors("native_import_calls/compatible.json"):
			# A compatible explicit symbol can appear after its qualified reference.
			root.write_text(registration + " ; keep\n" + raw + callback + existing + "\n")
			name = '@"test"' if '"' in existing else "@test"
			expected_ir = " ; keep\n" + raw + callback.replace("api::@test", name) + existing + "\n"
			if expand(root) != expected_ir.encode():
				# Only the registered directive and the qualified operand may change.
				sys.exit(f"native_import_calls: changed native bytes for {existing}")
			subprocess.run([driver, "check", root], check=True, timeout=15)
		root.write_text(registration + "\n@test = global i32 1\n")
		if expand(root) != b"\n@test = global i32 1\n":
			# An unused provider cannot reserve a physical name or emit declarations.
			sys.exit("native_import_calls: unused provider activated")
		for invalid in _vectors("native_import_calls/qualified.json"):
			# A qualified declaration must fail even when the requested export exists.
			root.write_text(registration + "\n" + invalid + "\n" + callback)
			error = inspect_json(root, 1)["diagnostics"][0]
			if error["code"] != "qualified_declaration" or selected(root.read_bytes(), error["location"]) != "api::@test" or error["location"]["line"] != 2:
				# The valid callback is a separate occurrence on the next line.
				sys.exit(f"native_import_calls: declaration position {error}")
		for conflict in _vectors("native_import_calls/conflicts.json"):
			# Occupied symbols and uncertain ABI compatibility need both physical origins.
			root.write_text(registration + "\n" + conflict + "\n" + callback)
			error = inspect_json(root, 1)["diagnostics"][0]
			if error["code"] != "conflicting_import" or error["location"]["path"] != str(api) or error["related"]["location"]["path"] != str(root):
				# A later LLVM error would lose one of the declarations.
				sys.exit(f"native_import_calls: conflict {conflict} gave {error}")
		root.write_text(registration + "\n" + callback + "define i32 @use() {\n  &ret @test(1)\n}\n")
		result = subprocess.run([driver, "expand", root], capture_output=True, timeout=15)
		if result.returncode != 1 or b"error[missing_import]" not in result.stderr:
			# Activation cannot authorize an unqualified shorthand call.
			sys.exit(f"native_import_calls: implicit lookup {result}")
		second = work / "second.xlls"
		child = work / "child.xlls"
		second.write_text("declare i32 @other(i32)\n&export @other as @test\n")
		child.write_text('&import "second.xlls" as api\n@child = global ptr api::@test\n')
		root.write_text(registration + '\n&include "child.xlls"\n' + callback)
		independent = expand(root)
		if b"@child = global ptr @other" not in independent or b"@cb = global ptr @test" not in independent:
			# A spelling alone cannot select a physical function across source files.
			sys.exit(f"native_import_calls: wrong source binding {independent}")
		second.write_text("declare i32 @test(i64)\n")
		error = inspect_json(root, 1)["diagnostics"][0]
		if error["code"] != "conflicting_import" or error["related"]["location"]["path"] != str(second):
			# Separate namespaces still share one physical LLVM module.
			sys.exit(f"native_import_calls: cross-provider mismatch {error}")
		root.write_text(registration + "\n@cb = global i32 api::@test\n")
		error = report(subprocess.run([driver, "check", root, "--json"], capture_output=True, timeout=20), 1)["diagnostics"][0]
		if error["code"] != "llvm_rejected_ir" or selected(root.read_bytes(), error["location"]) != "api::@test":
			# LLVM sees the shorter physical identifier, while the user sees the full use.
			sys.exit(f"native_import_calls: mapped LLVM diagnostic {error}")
		api.write_text('declare i32 @"name.with.dot"(i32)\n&export @name.with.dot as @test\n')
		root.write_text(registration + "\ndefine i32 @use() {\n  &ret api::@test(3)\n}\n")
		if b'call i32 @"name.with.dot"(i32 3)' not in expand(root):
			# An exposed alias can select a quoted physical callee without mangling.
			sys.exit("native_import_calls: quoted physical name lost")
		subprocess.run([driver, "check", root], check=True, timeout=15)


def check_installed_registrations(driver, cwd, env):
	"""Use the relocated compiler with a local archive and two application-owned headers."""
	project = cwd.parent / "project"
	project.mkdir()
	api = project / "acme"
	api.write_text("&binding c <funky.h>\n&const INPUT = 8\ndeclare i32 @funky(i32)\n")
	replacement = project / "output.xlls"
	replacement.write_text("&binding c <stdio.h>\ndeclare i32 @finish(i32)\n")
	obj = project / "local.o"
	archive = project / "liblocal.a"
	clang = clang_args()
	subprocess.run([*clang, "-x", "c", "-c", "-", "-o", obj], check=True, env=env, timeout=20,
		input=b"int funky(int x) { return x * 5; }\nint finish(int x) { return x + 2; }\n")
	subprocess.run([llvm / "llvm-ar", "rcs", archive, obj], check=True, timeout=15)
	body = ("&import <funky.h> { @funky, &INPUT }\n&import <stdio.h> { @finish }\n"
		"define i32 @main() {\n %value = @funky(&INPUT)\n %code = @finish(%value)\n &ret %code\n}\n")
	includes = '&include "acme"\n&include "output.xlls"\n'
	for mode, prefix, flags in (("cli", "", ["-I", api, f"-I{replacement}"]), ("include", includes, [])):
		# Each method must select the same physical providers from an unrelated working directory.
		source = project / f"{mode}.xlls"
		source.write_text(prefix + body)
		inspect = [driver, "inspect", source, *flags, "--json"]
		doc = report(subprocess.run(inspect, cwd=cwd, env=env, capture_output=True, timeout=15), 0)
		origins = [doc["sources"][row["provider_source"]] for row in doc["imports"]]
		if origins != [str(api), str(replacement)]:
			# Both registrations must select the application files.
			sys.exit(f"native_installed_bindings: wrong {mode} providers {origins}")
		app = project / mode
		build_app = [driver, "build", source, *flags, "--emit=exe", "-o", app]
		record = project / f"{mode}.json"
		failed = subprocess.run([*build_app, "--report", record], cwd=cwd, env=env, capture_output=True, timeout=30)
		if failed.returncode != 1 or json.loads(record.read_bytes()).get("failed_stage") != "link" or app.exists():
			# Discovering the declarations must not link the adjacent archive.
			sys.exit(f"native_installed_bindings: expected {mode} link failure {failed}")
		subprocess.run([*build_app, "--link-input", archive], cwd=cwd, env=env, check=True, timeout=30)
		result = subprocess.run([app], cwd=cwd, env=env, capture_output=True, timeout=15)
		if result.returncode != 42 or result.stdout or result.stderr:
			# Both calls and the application constant contribute to the exit status.
			sys.exit(f"native_installed_bindings: unexpected {mode} result {result}")
		source.write_text(prefix + "&import <stdio.h> { @puts }\n")
		error = report(subprocess.run(inspect, cwd=cwd, env=env, capture_output=True, timeout=15), 1)["diagnostics"][0]
		if error["code"] != "missing_import_export" or not all(
				part in error["message"] for part in ("stdio.h", "@puts", str(replacement))):
			# Only the registered file can supply stdio declarations.
			sys.exit(f"native_installed_bindings: wrong {mode} replacement error {error}")


def native_installed_bindings():
	"""Relocate a staged compiler and link a consumer outside the source tree."""
	env = _host_environment()
	with tempfile.TemporaryDirectory(prefix="xllc external ") as folder:
		work = Path(folder).resolve()
		if Path.cwd().resolve() in work.parents:
			# A checkout-local temporary directory cannot establish relocation.
			sys.exit("native_installed_bindings: choose a temporary directory outside the checkout")
		stage = work / "staging"
		# Reuse the driver under test without rebuilding a parallel Make target.
		subprocess.run(["make", "-o", "build/xllc", "install", f"DESTDIR={stage}", "PREFIX=/opt/xllc"],
			check=True, capture_output=True, timeout=30)
		installed = stage / "opt/xllc/bin/xllc"
		files = [path for path in stage.rglob("*") if path.is_file() or path.is_symlink()]
		if files != [installed] or installed.is_symlink():
			# Installation must honor both prefix settings and stage a single real file.
			sys.exit(f"unexpected installed files: {files}")
		# Exercise the exact package and download consumer with only the staged binary.
		smoke = runpy.run_path("tools/verify_package.py")["smoke"]
		driver = smoke(installed.parent.parent, "0.0." + (build / "version.txt").read_text().strip(), work)
		cwd = work / "unrelated"
		cwd.mkdir()
		# No project or catalogue needs to accompany the installed compiler.
		inventory = subprocess.check_output([driver, "inspect", "--bindings", "--json"], cwd=cwd, env=env, timeout=15)
		if json.loads(inventory) != {"success": True, "diagnostics": [], "bindings": []}:
			sys.exit(f"native_installed_bindings: unexpected initial inventory {inventory}")
		plain = cwd / "plain.xlls"
		plain.write_text("define i32 @main() { &ret 42 }\n")
		subprocess.run([driver, "build", plain, "-o", "plain"], cwd=cwd, env=env, check=True, timeout=30)
		result = subprocess.run([cwd / "plain"], cwd=cwd, capture_output=True, timeout=15)
		if result.returncode != 42 or result.stdout or result.stderr:
			# Check execution independently of the linker's exit status.
			sys.exit(f"native_installed_bindings: standalone execution failed {result}")
		check_installed_registrations(driver, cwd, env)

		# An old installation or cwd catalogue must not silently supply a header.
		source = work / "consumer.xlls"
		source.write_text("&import <stdio.h> { @puts }\n")
		legacy = driver.parent.parent / "share/xllc/bindings"
		legacy.mkdir(parents=True)
		(legacy / "stdio.xlls").write_text("&binding c <stdio.h>\ndeclare i32 @puts(ptr)\n")
		shutil.copytree(legacy, cwd / "bindings")
		error = report(subprocess.run([driver, "inspect", source, "--json"], cwd=cwd,
			env=env, capture_output=True, timeout=15), 1)["diagnostics"][0]
		if error["code"] != "unknown_header":
			# An installed binary must use the same explicit lookup rules as a checkout build.
			sys.exit(f"unexpected installed header lookup: {error}")


def native_catalogue_report():
	"""Compare catalogue snapshots, explicit link inputs and Make prerequisites across products."""
	driver = (build / "xllc").resolve()
	clang = clang_args()
	env = _host_environment(CLANG=clang[0])
	with tempfile.TemporaryDirectory(dir=build, prefix="catalogue report ") as folder:
		root = Path(folder).resolve()
		parts = root / "parts"
		parts.mkdir()
		main = root / "main.xlls"
		idle = root / "idle.xlls"
		api = root / "api.xlls"
		part = parts / "api-part.xlls"
		leaf = parts / "function.ll"
		archive = parts / "lib example.a"
		report = root / "report.json"
		deps = root / "graph.d"
		output = root / "product"
		main.write_text('&include "parts/function.ll"\n&import "idle.xlls" as idle\n'
			'&import "api.xlls" as other\n&import "./api.xlls" as lib\n'
			'@cb = global ptr lib::@run\ndefine i32 @main() {\n  &ret lib::@run()\n}\n')
		idle.write_text('declare void @idle()\n')
		api.write_text('&include "parts/api-part.xlls"\n&export @external_value as @run\n')
		part.write_text('&include "function.ll"\n')
		leaf.write_text('declare i32 @external_value()\n')
		paths = [main, leaf, idle, api, part]

		def invoke(command, *args, status=0):
			"""Require a fresh machine report even when an input disappears."""
			report.write_bytes(b"")
			result = subprocess.run([driver, command, "--report", report, main, *args], cwd=root,
				env=env, capture_output=True, timeout=30)
			if result.returncode != status:
				# Surface the host tool diagnostic on unexpected build failures.
				sys.exit(f"native_catalogue_report: {result}")
			return json.loads(report.read_bytes(), object_pairs_hook=unique), result.stdout

		doc, raw = invoke("inspect", "--json")
		view = json.loads(raw, object_pairs_hook=unique)
		items = doc["inputs"]
		if (view["sources"] != list(map(str, paths)) or [item["path"] for item in items] != view["sources"]
				or [item["source"] for item in items] != list(range(len(paths)))
				or [item.get("catalogue", False) for item in items] != [False, True, True, True, True]
				or selected(main.read_bytes(), items[1]["include_site"]) != '&include "parts/function.ll"'):
			# Shared ordinary sources retain their original inclusion and acquire the catalogue role.
			sys.exit(f"native_catalogue_report: wrong inventory {items}")

		def inventory(data, linked=False):
			"""Distinguish canonical source snapshots from consumed link files."""
			if (not data["sources_complete"] or data["inputs"] != items or data["version"] != 2 or "link_requirements" in data
					or data.get("link_inputs") != ([str(archive)] if linked else None)):
				# The source inventory is independent of the executable link plan.
				sys.exit(f"native_catalogue_report: inconsistent product {data}")

		inventory(doc)
		for command in ("check", "expand"):
			# A front-end operation must work before the archive exists.
			inventory(invoke(command)[0])
		args = ("--depfile", deps, "-o", output.name, "--emit")
		explicit = ("--link-input", archive, "-lm", "--link-input", archive)
		for kind in ("bc", "obj", "exe"):
			# Only the executable needs a real implementation.
			if kind == "exe":
				# Create the explicit archive only when the executable needs it.
				obj = root / "value.o"
				subprocess.run([*clang, "-x", "c", "-c", "-", "-o", obj], input=b"int external_value(void) { return 42; }",
					env=env, check=True, timeout=20)
				subprocess.run([llvm / "llvm-ar", "rcs", archive, obj], check=True, timeout=15)
			options = explicit if kind == "exe" else ()
			inventory(invoke("build", *args, kind, *options)[0], kind == "exe")
			expected = [str(path).replace(" ", "\\ ") for path in paths + ([archive] if kind == "exe" else [])]
			if deps.read_text().splitlines()[0] != output.name + ": " + " ".join(expected):
				# Each canonical prerequisite appears once despite repeated arguments and aliases.
				sys.exit(f"native_catalogue_report: wrong {kind} rule {deps.read_text()}")
		before = output.read_bytes(), deps.read_bytes()
		leaf.write_text(leaf.read_text() + "; changed\n")
		# Force a distinct timestamp even on hosts with coarse filesystem clocks.
		future = output.stat().st_mtime + 10
		os.utime(leaf, (future, future))
		(root / "rules").write_text("include graph.d\nproduct:\n\t@echo rebuild\n")
		query = subprocess.run(["make", "-q", "-f", "rules", output.name], cwd=root,
			env=dict(env, MAKEFLAGS="", MFLAGS="", GNUMAKEFLAGS="", MAKEFILES=""), capture_output=True, timeout=15)
		if query.returncode != 1:
			# A fragment edit must invalidate the executable through the published rule.
			sys.exit(f"native_catalogue_report: expected stale product {query}")
		changed = invoke("check")[0]["inputs"][1]
		if changed["hash"] == items[1]["hash"] or changed["bytes"] != leaf.stat().st_size:
			# A shared fragment edit invalidates its single snapshot.
			sys.exit(f"native_catalogue_report: stale fragment {changed}")
		for missing in (idle, part, archive):
			# Failure at each phase must preserve both published files.
			saved = missing.read_bytes()
			missing.unlink()
			failed = invoke("build", *args, "exe", *explicit, status=1)[0]
			if missing == archive:
				# A diagnostic report must never create the missing implementation.
				result = subprocess.run([driver, "build", "--report", archive, main, *args, "exe", *explicit], cwd=root,
					env=env, capture_output=True, timeout=30)
				if result.returncode == 0 or archive.exists() or failed["diagnostics"][0]["code"] != "unreadable_link_input":
					# Resolution succeeded even though the archive was unavailable.
					sys.exit(f"native_catalogue_report: missing archive {result} {failed}")
			if (failed["sources_complete"] != (missing == archive) or (output.read_bytes(), deps.read_bytes()) != before
					or str(missing) in [item["path"] for item in failed["inputs"]]):
				# No unread path can appear as a successful snapshot.
				sys.exit(f"native_catalogue_report: failed publication {failed}")
			missing.write_bytes(saved)


def native_catalogue_link():
	"""Exercise explicit arguments and real archives through the executable driver."""
	driver = (build / "xllc").resolve()
	clang = clang_args()
	env = _host_environment(CLANG=clang[0])
	with tempfile.TemporaryDirectory(dir=build, prefix="catalogue link ") as folder:
		base = Path(folder).resolve()
		lib = base / "library dir"
		api = base / "bindings"
		nested = api / "parts"
		lib.mkdir()
		nested.mkdir(parents=True)
		main = base / "main.xlls"
		output = base / "app"
		report_path = base / "build.json"
		a = api / "a.xlls"
		b = api / "b.xlls"
		fragment = nested / "callback.xlls"
		archive = nested / "support code.a"
		shared = 'declare i32 @foo_open()\n&export @foo_open as @open\n'
		a.write_text(shared)
		b.write_text(shared)
		(api / "idle.xlls").write_text('declare void @idle()\n')
		for name, body in (("a1", "int foo_open(void) { return 42; }"), ("a2", "int tail(void) { return 41; }"),
				("b", "int extra(void) { return 0; }"), ("support", "int tail(void); int callback(void) { return tail() + 1; }")):
			# The support archive needs the named library to follow it in argv.
			obj = base / (name + ".o")
			subprocess.run([*clang, "-x", "c", "-c", "-", "-o", obj], input=body.encode(), env=env, check=True, timeout=20)
			# The explicit object is consumed directly by the link driver.
			if name == "b":
				continue
			dest = archive if name == "support" else lib / f"lib{name}.a"
			subprocess.run([llvm / "llvm-ar", "rcs", dest, obj], check=True, timeout=15)

		def invoke(*args, status=0):
			"""Parse a fresh report and verify publication agrees with process status."""
			report_path.write_bytes(b"")
			result = subprocess.run([driver, "build", "--report", report_path, main, *args], cwd=base,
				env=env, capture_output=True, timeout=30)
			if result.returncode != status or result.stdout:
				# Preserve host diagnostics when an executable cannot be produced.
				sys.exit(f"native_catalogue_link: unexpected build {result}")
			doc = json.loads(report_path.read_bytes())
			if doc["success"] != (status == 0):
				# The report must reflect the complete operation.
				sys.exit(f"native_catalogue_link: incorrect status {doc}")
			return doc

		def executable(*options):
			"""Compare literal driver arguments with the real link invocation."""
			doc = invoke("--emit", "exe", *options, "-o", output)
			compile_step, link_step = doc["invocations"][-2:]
			argv = link_step["argv"]
			expected = [arg for arg in options if arg != "--link-input"]
			# Provider order must never append or reorder explicit arguments.
			if (link_step["stage"] != "link" or argv[2:argv.index("-o")] != expected
					or any(arg in compile_step["argv"] for arg in expected)):
				sys.exit(f"native_catalogue_link: expected {expected} in {doc}")
			result = subprocess.run([output], capture_output=True, timeout=10)
			if result.returncode != 42 or result.stdout or result.stderr:
				# Verify the linked implementation through the indirect function pointer.
				sys.exit(f"native_catalogue_link: unexpected execution {result}")
			return doc

		callback = (
			'@cb = global ptr foo::@open\n@again = global ptr foo::@open\n'
			'define i32 @main() {\n  %fn = load ptr, ptr @cb\n  %n = call i32 %fn()\n  ret i32 %n\n}\n'
		)
		for order in ("aba", "ba"):
			# Repeated imports select one declaration regardless of registration order.
			registrations = "".join(f'&import "bindings/{key}.xlls" as foo\n' for key in order)
			main.write_text(callback + registrations + '&import "bindings/idle.xlls" as foo\n')
			ir = subprocess.run([driver, "expand", main], capture_output=True, check=True, timeout=15).stdout
			# Only the used physical declaration should appear.
			if ir.count(b"declare i32 @foo_open()") != 1 or b"@idle" in ir:
				sys.exit(f"native_catalogue_link: wrong activation {ir!r}")
			executable("-Llibrary dir", "-la1", "--link-input", "b.o", "-la1")

		a.write_text('&include "parts/callback.xlls"\n&export @callback as @open\n')
		fragment.write_text('declare i32 @callback()\n')
		main.write_text('&import "bindings/a.xlls" as foo\n' + callback)
		# Move the implementation without editing the catalogue or importing source.
		for path in (archive, lib / archive.name):
			# The second build consumes a working-directory-relative path with spaces.
			if path != archive:
				archive.rename(path)
			doc = executable("--link-input", str(path.relative_to(base)), "-Llibrary dir", "-la2", "-la2")
			# Only the explicit archive is a tracked file dependency.
			if doc["link_inputs"] != [str(path)]:
				sys.exit(f"native_catalogue_link: wrong dependency inventory {doc}")
		old = output.read_bytes()
		path.unlink()
		for command in ("inspect", "expand", "check"):
			# Non-linking commands never resolve implementation paths.
			subprocess.run([driver, command, main], cwd=base, env=env, capture_output=True, check=True, timeout=20)
		for product in ("bc", "obj"):
			# Neither an absent archive nor an unavailable library prevents compilation.
			doc = invoke("--emit", product, "-o", base / product)
			if "link_inputs" in doc or any(tool["stage"] == "link" for tool in doc["invocations"]):
				# Assembly and code generation stay independent of host linkage.
				sys.exit(f"native_catalogue_link: unexpected link {doc}")
		for directive in ('&link file "support code.a"', '&link "a2"'):
			# Both ordinary source and nested provider directives need migration help.
			for source in (fragment, main):
				original = source.read_text()
				source.write_text("; legacy build input\n" + directive + "\n" + original)
				doc = invoke("--emit", "exe", "-o", output, status=1)
				error, = doc["diagnostics"]
				# Reject before launching tools or overwriting the last executable.
				if (error["code"] != "retired_link" or error["location"]["path"] != str(source)
						or error["location"]["line"] != 2 or selected(source.read_bytes(), error["location"]) != directive
						or not all(flag in error["help"] for flag in ("-L", "-l", "--link-input"))
						or doc.get("invocations") or "link_requirements" in doc or output.read_bytes() != old):
					sys.exit(f"native_catalogue_link: incorrect migration diagnostic {doc}")
				source.write_text(original)
