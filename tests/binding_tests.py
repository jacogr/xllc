# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise the maintained C bindings and their catalogue providers."""

import errno
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

from runner.operations import binding_args
from runner_support import bootstrap, build, fingerprint, llvm, report, selected, source_build, unique


def native_provider():
	"""Compare one leaf through the production disk loader and a fixture-only byte provider."""
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	link = clang + shlex.split(os.environ.get("LDFLAGS", ""))
	with tempfile.TemporaryDirectory(dir=build, prefix="provider ") as folder:
		work = Path(folder).resolve()
		native = work / "tests/native"
		headers = work / "bindings"
		native.mkdir(parents=True)
		headers.mkdir(parents=True)
		# Keep relative paths intact while mutating only the private payload.
		(work / "src").symlink_to(Path("src").resolve())
		for name in ("provider_disk", "provider_embedded", "provider_probe"):
			# Both builds must use the same selection and rendering code.
			shutil.copy(Path("tests/native") / (name + ".xlls"), native)
		leaf = headers / "stdlib.xlls"
		shutil.copy("bindings/stdlib.xlls", leaf)
		directory = str(headers) + "/"
		target = f"stdlib.h v1 {sys.platform}64".encode()

		# Both probes now compile the real loader with its generated static inventory.
		generated = [str((build / path).resolve()) for path in runpy.run_path("tools/bindings.py")["inventory"]().values()]

		def compile_probe(kind):
			"""Check compiler-build inputs before linking each optimized test binary."""
			bc = work / (kind + ".bc")
			app = work / kind
			report = work / "build.json"
			deps = work / "build.d"
			subprocess.run([build / "xllc", "build", native / f"provider_{kind}.xlls", *binding_args(), "-o", bc,
				"--report", report, "--depfile", deps], check=True, timeout=30)
			items = json.loads(report.read_bytes(), object_pairs_hook=unique)["inputs"]
			assets = [item["path"] for item in items if item.get("embedded")]
			expected = [str(leaf)] if kind == "embedded" else []
			payloads = [item["path"] for item in items if item["path"] == str(leaf)]
			# Imported compiler sources also have a catalogue role. The runtime
			# binding must remain an opaque asset, never a compiled catalogue.
			catalogues = [item["path"] for item in items if item.get("catalogue")
				and ("source" not in item or item.get("embedded") or not item["path"].endswith(".xlls"))]
			if (assets != generated + expected or payloads != expected or catalogues
					or (str(leaf).replace(" ", "\\ ") in deps.read_text()) != bool(expected)):
				# The bundle is an opaque asset during compilation, parsed only at lookup.
				sys.exit(f"native_provider: unexpected build inventory {assets} {payloads} {catalogues} {deps.read_text()}")
			subprocess.run([*link, "-O2", bc, "-o", app], check=True, timeout=60)
			return app

		def lookup(app, path, key, *args, status=0):
			"""Run from an unrelated directory so missing assets cannot resolve by accident."""
			result = subprocess.run([app, path, key, *args], cwd=work, capture_output=True, timeout=20)
			if result.returncode != status:
				# Include parser diagnostics when a provider fails unexpectedly.
				sys.exit(f"native_provider: unexpected lookup {result}")
			return result

		disk = compile_probe("disk")
		bundle = compile_probe("embedded")
		for key, decl in (("@malloc", b"declare ptr @malloc(i64)"), ("@free", b"declare void @free(ptr)")):
			# Exercise the disk override too, keeping the disk loader live in both executables.
			for app, path in ((disk, directory), (bundle, ""), (bundle, directory)):
				# Only runtime disk loads should report a consumer file.
				meta = target + (b" " + os.fsencode(leaf) if path else b"")
				result = lookup(app, path, key)
				if result.stdout != meta + b"\n" + decl or result.stderr:
					# Compare the entire selected span, excluding every unrequested declaration.
					sys.exit(f"native_provider: wrong selection {result}")
		if os.environ.get("XLLC_PROVIDER_BENCH"):
			# Keep machine-dependent timings informational and outside ordinary CI.
			from statistics import median
			from time import perf_counter_ns
			for app, path in ((disk, directory), (bundle, "")):
				# Warm up the binary and filesystem before measuring fresh contexts.
				lookup(app, path, "@malloc", "batch")
				samples = []
				for _ in range(11):
					# One process per thousand parses amortizes launch and output costs.
					start = perf_counter_ns()
					lookup(app, path, "@malloc", "batch")
					samples.append((perf_counter_ns() - start) / 1000)
				print(f"{app.name}: {app.stat().st_size} bytes, median {median(samples):.0f} ns/load")
		leaf.unlink()
		lookup(disk, directory, "@malloc", status=1)
		if lookup(bundle, "", "@malloc").stdout != target + b"\ndeclare ptr @malloc(i64)":
			# The embedded build must remain deployable without its original payload.
			sys.exit("native_provider: lost bundled bytes")
		leaf.write_bytes(b"; broken mapping\n&export @missing as @local\n")
		broken = compile_probe("embedded")
		for app, path, source in ((disk, directory, str(leaf)), (broken, "", "builtin/v1/stdlib.xlls")):
			# Rebuilding the bundle must expose the same location and parser error as disk.
			result = lookup(app, path, "@malloc", status=1)
			if result.stdout or os.fsencode(source + ":2:9") not in result.stderr or b"unknown_export" not in result.stderr:
				# Virtual source identities retain ordinary byte and line coordinates.
				sys.exit(f"native_provider: wrong diagnostic {result}")


def native_catalogue():
	"""Verify isolated disk catalogues with both bootstrap and native collection."""
	# The runtime fixture exercises the legacy filename-based loader independently.
	headers = str(Path("bindings").resolve()) + "/"
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	link = clang + shlex.split(os.environ.get("LDFLAGS", ""))
	with tempfile.TemporaryDirectory(dir=build, prefix="catalogue ") as folder:
		work = Path(folder).resolve()
		src = work / "sub"
		src.mkdir()
		# Resolve both header-first and path-first requests through canonical aliases.
		(src / "allocator.ll").symlink_to(Path(headers) / "stdlib.xlls")
		(src / "strings.ll").symlink_to(Path(headers) / "string.xlls")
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
		for label, compiler in (("bootstrap", [sys.executable, bootstrap]), ("native", [build / "xllc"])):
			# Both front ends must preserve the catalogue implementation's source subset.
			bc = work / (label + ".bc")
			app = work / label
			subprocess.run([*compiler, "build", "tests/native/catalogue.xlls", *binding_args(), "-o", bc], check=True, timeout=30)
			subprocess.run([*link, bc, "-o", app], check=True, timeout=30)
			catalogue.write_text(valid)
			subprocess.run([app, root, headers], check=True, timeout=10)
			for source, code, location, related in (
				("&export @missing as @local", "unknown_export", "1:9", None),
				("&export @x as @bad.name", "invalid_export", "1:1", None),
				("declare void @x()\n&export @x as @y\n&export @x as @z", "conflicting_export", "3:15", "2:15"),
				('declare void @x()\n&export @x as @shared\n&include "../shared.ll"', "duplicate_export", None, "2:15"),
				('declare void @"\\73imple"()\ndeclare void @x()\n&export @x as @simple', "duplicate_export", "3:15", "1:14"),
			):
				# Use fresh processes so each failure sees a new immutable snapshot.
				catalogue.write_text(source + "\n")
				result = subprocess.run([app, root, headers], capture_output=True, text=True, timeout=10)
				primary = f"{catalogue}:{location}" if location else f"{work / 'shared.ll'}:1:14"
				expected = [primary, f"error[{code}]"]
				if related:
					# Both competing spellings must remain locatable across files.
					expected.append(f"{catalogue}:{related}")
				if result.returncode != 1 or any(part not in result.stderr for part in expected):
					# A crash or incidental lookup failure must never satisfy a rejection.
					sys.exit(f"native_catalogue: {label} expected {expected} for {source!r}, got {result}")


def check_binding_discovery(command):
	"""Run the same registration, dependency and failure cases with either build driver."""
	with tempfile.TemporaryDirectory(dir=build, prefix="discovery-") as directory:
		work = Path(directory).resolve()
		tree = work / "tree"
		nested = tree / "a"
		empty = nested / "empty"
		empty.mkdir(parents=True)
		alias = work / "alias"
		alias.symlink_to(tree, target_is_directory=True)
		api = work / "arbitrary"
		api.write_bytes(b";" + b"x" * 70000 + b"\r\n\t&binding c <sys/probe.h> ; api\r\n"
			b"declare i32 @physical()\n&export @physical as @probe\n")
		link = nested / "provider.xlls"
		link.symlink_to(api)
		# Compare the full relative bytes rather than visiting all of a/ first.
		sibling = tree / "a.xlls"
		sibling.touch()
		helper = tree / "blank.xlls"
		helper.touch()
		(tree / "comment.xlls").write_text("; comment only")
		(tree / "helper.xlls").write_text("ordinary text\n&binding invalid\n")
		unused = tree / "unused.xlls"
		unused.write_text("&binding c <unused.h>\n&binding c <repeated.h>\n")
		# None of these entries can introduce a key or a prerequisite.
		os.mkfifo(tree / "fifo.xlls")
		(tree / "cycle.xlls").symlink_to(tree, target_is_directory=True)
		(tree / ".hidden").mkdir()
		for path in (tree / ".hidden/bad.xlls", tree / ".bad.xlls", tree / "bad.txt"):
			# A mistaken visit would diagnose the malformed marker during discovery.
			path.write_text("&binding invalid\n")
		root = work / "main.xlls"
		(work / "entry").symlink_to(root)
		other = "linux" if sys.platform == "darwin" else "darwin"
		shared = work / "shared"
		shared.write_text(f'&cfg(os="{other}") &include "missing"\n')
		root.write_text('&import <sys/probe.h> { @probe }\n&include "shared"\n@address = constant ptr @probe\n')
		flags = ["-I", "alias", "-Itree/a", "-Iarbitrary", "-I", "alias/a/../a/provider.xlls"]

		def run(*options, error=None):
			"""Require the requested discovery diagnostic before invoking the assembler."""
			result = subprocess.run([*command, "entry", *options, "-o", "result.bc", "--depfile", "result.d"],
				cwd=work, capture_output=True, timeout=15)
			if error is None:
				# Successful registration is silent and uses the selected physical symbol.
				if result.returncode or result.stderr or result.stdout:
					sys.exit(f"binding discovery: {result}")
			elif result.returncode != 1 or error.encode() not in result.stderr or b"Traceback" in result.stderr:
				# A generic assembler failure cannot stand in for registration diagnostics.
				sys.exit(f"binding discovery: expected {error}, got {result}")
			return result.stderr

		run(*flags)
		paths = ["entry", root, tree, "alias", nested, sibling, empty, api, link, helper, tree / "comment.xlls",
			tree / "helper.xlls", unused, flags[-1], shared]
		words = [str(path).replace(" ", "\\ ").replace("#", "\\#").replace("$", "$$") for path in paths]
		expected = "result.bc: " + " ".join(words) + "\n" + "".join(word + ":\n" for word in words[1:])
		if (work / "result.d").read_text() != expected:
			# Alias requests and empty directories must survive canonical deduplication.
			sys.exit(f"binding discovery: wrong prerequisites {(work / 'result.d').read_text()}")
		# First exercise the directory alone, then activate the forward marked include.
		run("-Itree")
		shared.write_text('&include "arbitrary"\n')
		for options in ([], ["-I", "arbitrary", "-Iarbitrary"]):
			# The forward include must work alone and coalesce with repeated explicit files.
			run(*options)
			ir = subprocess.check_output([llvm / "llvm-dis", work / "result.bc", "-o", "-"], timeout=15)
			if b"@address = constant ptr @physical" not in ir or ir.count(b"declare i32 @physical()") != 1:
				sys.exit(f"binding discovery: wrong provider {ir!r}")
		run("-Itree", "-I", helper, error="missing_binding")
		run("-Iabsent", error="unreadable_source")
		for marker, code in (("&binding c <../bad.h>", "invalid_binding"),
				("&binding rust <unused.h>", "unsupported_binding_ecosystem")):
			# Unused candidates must still validate their first meaningful line.
			helper.write_text(marker + "\n")
			run("-Itree", error=code)
		helper.unlink()
		os.link(api, helper)
		error = run("-Itree", error="duplicate_binding")
		if not all(os.fsencode(path) in error for path in (api, helper)):
			# Hard links have different canonical paths even with identical payloads.
			sys.exit(f"binding discovery: missing conflict origins {error!r}")
		helper.unlink()
		root.write_text("&import <unused.h> {}\n")
		run("-Itree", error="misplaced_binding")


def bootstrap_bindings():
	"""Exercise discovery without requiring an existing native compiler."""
	command = [sys.executable, Path(bootstrap).resolve(), "build"]
	check_binding_discovery(command)
	with tempfile.TemporaryDirectory(dir=build) as directory:
		work = Path(directory).resolve()
		# Use an isolated transition base so this test never depends on the libc inventory.
		script = work / bootstrap
		script.parent.mkdir()
		shutil.copyfile(bootstrap, script)
		command = [sys.executable, script, "build"]
		base = work / "bindings"
		base.mkdir()
		(base / "old.xlls").write_text("declare void @old()\n")
		(base / "keep.xlls").write_text("&const VALUE = 8\n")
		root = work / "main"
		root.write_text("&import <old.h> { @custom }\n&import <keep.h> { &VALUE }\n"
			"@value = constant i32 &VALUE\n@address = constant ptr @custom\n")
		api = work / "new"
		api.write_text("&binding c <old.h>\ndeclare void @custom()\n")
		output = work / "result.bc"
		subprocess.run([*command, "-I", api, root, "-o", output], check=True, timeout=15)
		ir = subprocess.check_output([llvm / "llvm-dis", output, "-o", "-"], timeout=15)
		if b"@value = constant i32 8" not in ir or b"@address = constant ptr @custom" not in ir or b"@old(" in ir:
			# Explicit replacement preserves the old default for unrelated keys only.
			sys.exit(f"bootstrap_bindings: wrong fallback {ir!r}")
		helper = work / "unused.xlls"
		helper.write_text("; helper")
		for options in ([], ["--depfile", work / "result.d"]):
			# Even an unmarked candidate must be protected from assembler output.
			result = subprocess.run([*command, root, "-I", api, "-I", work, "-o", helper, *options],
				capture_output=True, timeout=15)
			if result.returncode != 1 or b"protected destination" not in result.stderr or helper.read_text() != "; helper":
				sys.exit(f"bootstrap_bindings: unprotected candidate {result}")
		# An include-only provider remains an input even without a depfile or angle import.
		root.write_text('&include "new"\ndefine i32 @main() { ret i32 0 }\n')
		original = api.read_bytes()
		result = subprocess.run([*command, root, "-o", api], capture_output=True, timeout=15)
		if result.returncode != 1 or b"protected destination" not in result.stderr or api.read_bytes() != original:
			# Check the original bytes as well as status in case of a late refusal.
			sys.exit(f"bootstrap_bindings: unprotected marked include {result}")


def native_web_bindings():
	"""Use the same synthetic catalogue for both drivers and native inspection."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="web-") as directory:
		work = Path(directory).resolve()
		tree = work / "tree"
		tree.mkdir()
		provider = tree / "unrelated.xlls"
		provider.write_text("&binding web <web/dom>\ndeclare i32 @physical()\n&export @physical as @dom_text\n")
		other = tree / "z.xlls"
		other.write_text("&binding c <web/dom.h>\n&binding invalid\n")
		root = work / "main.xlls"
		use = "&import <web/dom> { @dom_text }\n@address = constant ptr @dom_text\n"

		def run(command, *args, failure=None):
			"""Require the expected diagnostic instead of a later assembler failure."""
			result = subprocess.run([*command, *args], cwd=work, capture_output=True, timeout=15)
			if failure is None:
				if result.returncode:
					sys.exit(f"web bindings failed: {result}")
				return result.stdout
			if result.returncode != 1 or failure not in result.stderr:
				sys.exit(f"web bindings expected {failure!r}: {result}")
			return result.stderr

		inspect = [driver, "inspect", "--bindings", "-Itree"]
		rows = json.loads(run(inspect, "--json"))["bindings"]
		found = [(row["key"], row["ecosystem"]) for row in rows if row["key"].startswith("web/")]
		if found != [("web/dom", "web"), ("web/dom.h", "c")]:
			sys.exit(f"web bindings changed keys or ecosystems: {found}")
		if (run(inspect, "web/dom", "--source") != provider.read_bytes()
				or b"\tweb\tcli\tfalse" not in run(inspect, "web/dom")):
			sys.exit("web bindings lost raw source or text metadata")

		# The quoted path and the logical key can have identical bytes.
		(work / "web").mkdir()
		(work / "web/dom").write_text("declare void @local()\n")
		for command in ([driver, "build"], [sys.executable, Path(bootstrap).resolve(), "build"]):
			# The second marker in the unused C provider must stay unloaded.
			args = [*command, root, "-o", "result.bc"]
			for flags in (["-Itree"], ["-I", provider], []):
				root.write_text(use + ('' if flags else '&include "tree/unrelated.xlls"\n'))
				run(args, *flags)
				ir = run([llvm / "llvm-dis"], "result.bc", "-o", "-")
				if b"@address = constant ptr @physical" not in ir:
					sys.exit(f"web bindings lost selection: {ir!r}")
			root.write_text('&import "web/dom" { @local }\n@local_addr = constant ptr @local\n' + use)
			run(args, "-Itree")
			root.write_text(use.replace("web/dom", "web/DOM"))
			run(args, "-Itree", failure=b"unknown_header")
			root.write_text(use.replace("<web/dom>", "web/dom"))
			error = run(args, "-Itree", failure=b"&import <web/dom>")
			if b'&import "file.xlls"' not in error:
				sys.exit(f"bare import lacks physical path guidance: {error!r}")
			root.write_text("@plain = global i32 0\n")
			conflict = work / "conflict"
			conflict.write_text("&binding web <web/dom.h>\n")
			error = run(args, "-Itree", "-Iconflict", failure=b"duplicate_binding")
			if not all(os.fsencode(path) in error for path in (other, conflict)):
				sys.exit(f"web conflict lacks both origins: {error!r}")
			conflict.write_text("&binding web <web/../dom>\n")
			run(args, "-Iconflict", failure=b"invalid_binding")


def native_binding_directories():
	"""Check native discovery against the bootstrap contract and actual Make rebuilds."""
	driver = (build / "xllc").resolve()
	check_binding_discovery([driver, "build"])
	with tempfile.TemporaryDirectory(dir=build, prefix="tree-") as directory:
		work = Path(directory).resolve()
		tree = work / "tree"
		nested = tree / "empty"
		nested.mkdir(parents=True)
		main = work / "main.xlls"
		main.write_text("@value = global i32 1\n")
		helper = tree / "helper.xlls"
		helper.write_text("; ordinary helper\n")
		api = nested / "new.xlls"
		moved = nested / "moved.xlls"
		alias = work / "alias"
		alias.symlink_to(tree, target_is_directory=True)
		output = work / "result.bc"
		deps = work / "result.d"
		args = [str(driver), "build", main.name, "-Ialias", "-I", "tree", "-o", output.name, "--depfile", deps.name]
		(work / "Makefile").write_text(f"-include result.d\nresult.bc:\n\t{shlex.join(args)}\n\t@echo built >> builds\n")
		# Age existing files so even a backdated addition depends on its parent directory.
		then = int(time.time()) - 120
		for path in (main, helper, nested, tree):
			# Avoid reliance on timestamp precision or scheduling delays.
			os.utime(path, (then, then))

		def rebuild(count, changed=None):
			"""Require exactly one rebuild followed by a no-op, with real generated rules."""
			if changed:
				# Only the changed prerequisite should be newer than the existing output.
				os.utime(output, (then + 10, then + 10))
				os.utime(changed, (then + 20, then + 20))
			for _ in range(2):
				# Make must rediscover stale dependencies without a separate directory walk.
				result = subprocess.run(["make", "result.bc"], cwd=work, capture_output=True, timeout=30)
				if result.returncode or (work / "builds").read_text().splitlines() != ["built"] * count:
					sys.exit(f"native_binding_directories: expected {count} builds after {changed}: {result}")

		rebuild(1)
		api.write_text("&binding c <added.h>\ndeclare void @added()\n")
		os.utime(api, (then, then))
		rebuild(2, nested)
		if str(api) not in deps.read_text():
			# A backdated file in a previously empty directory must enter the graph.
			sys.exit("native_binding_directories: missed addition")
		api.rename(moved)
		rebuild(3, nested)
		if str(api) in deps.read_text() or str(moved) not in deps.read_text():
			# Stale fallback rules must disappear on regeneration.
			sys.exit("native_binding_directories: stale rename")
		moved.unlink()
		rebuild(4, nested)
		if str(moved) in deps.read_text():
			# Missing names cannot survive another successful walk.
			sys.exit("native_binding_directories: stale deletion")
		helper.write_bytes(b"&binding c <promoted.h>\r\ndeclare void @promoted()\r\n")
		os.utime(nested, (then, then))
		rebuild(5, helper)

		def inspect(*options, status=0):
			"""Use the same directory through two spellings and an overlapping root."""
			result = subprocess.run([driver, "inspect", "--bindings", "-Ialias", "-I", tree, "-Itree/empty",
				*options, "--stats"], cwd=work, capture_output=True, timeout=15)
			if result.returncode != status:
				# Include the inventory command's diagnostic on failure.
				sys.exit(f"native_binding_directories: unexpected selection {result}")
			return result

		# Nested aliases to special entries must never be opened, even when selected by suffix.
		fifo = tree / "pipe"
		os.mkfifo(fifo)
		(tree / "pipe.xlls").symlink_to(fifo)
		(tree / "self.xlls").symlink_to(tree, target_is_directory=True)
		unused = nested / "unused.xlls"
		unused.write_bytes(b"&binding c <unused.h>\nbad\x00body")
		listing = inspect("promoted.h", "--json")
		rows = json.loads(listing.stdout)["bindings"]
		if ([row["origin"] for row in rows] != [str(helper)]
				or b"candidates=2 registrations=2 loads=0" not in listing.stderr):
			# Filtering consults metadata without opening the selected body.
			sys.exit(f"native_binding_directories: wrong filtered inventory {listing}")
		raw = inspect("promoted.h", "--source")
		if raw.stdout != helper.read_bytes() or b"candidates=2 registrations=2 loads=1" not in raw.stderr:
			# Exact bytes include CRLF, and the unused malformed body remains dormant.
			sys.exit(f"native_binding_directories: unexpected payload {raw}")
		main.write_text("&import <promoted.h> { @promoted }\n@fn = constant ptr @promoted\n")
		for command in ("check", "expand", "inspect"):
			# All native module commands must accept the same directory argument.
			subprocess.run([driver, command, main, "-I", tree], cwd=work, check=True, capture_output=True, timeout=15)
		# Protect helpers and linked providers even after discovery stops validating markers.
		bad = tree / "a.xlls"
		bad.write_text("&binding invalid\n")
		outside = work / "outside"
		outside.write_text("; independent target\n")
		(tree / "last.xlls").symlink_to(outside)
		for source, destination in ((main, helper), (main, unused), (main, outside), (work / "missing", outside)):
			# Includes of later directories cannot be overwritten by failure JSON.
			original = destination.read_bytes()
			result = subprocess.run([driver, "check", source, "-I", alias, "--report", destination],
				cwd=work, capture_output=True, timeout=15)
			if result.returncode != 1 or b"report_write_failed" not in result.stderr or original != destination.read_bytes():
				sys.exit(f"native_binding_directories: overwrote {destination}: {result}")
		failure = work / "failure.json"
		result = subprocess.run([driver, "check", main, "-I", tree, "--report", failure],
			cwd=work, capture_output=True, timeout=15)
		if result.returncode != 1 or json.loads(failure.read_bytes())["diagnostics"][0]["code"] != "invalid_binding":
			# Independent reports retain the first registration failure.
			sys.exit(f"native_binding_directories: lost failure report {result}")
		bad.unlink()
		broken = nested / "broken.xlls"
		broken.symlink_to("absent")
		error = inspect("promoted.h", "--json", status=1)
		if json.loads(error.stdout)["diagnostics"][0]["code"] != "unreadable_source":
			# A dangling candidate is a discovery failure even for a different selected key.
			sys.exit(f"native_binding_directories: ignored broken candidate {error}")


def native_binding_files():
	"""Check explicit provider precedence, lazy parsing and input tracking across commands."""
	driver = (build / "xllc").resolve()
	env = os.environ.copy()
	env.pop("XLLC_BINDINGS_DIR", None)
	with tempfile.TemporaryDirectory(dir=build, prefix="registered ") as directory:
		work = Path(directory).resolve()
		root = work / "src/main.xlls"
		root.parent.mkdir()
		custom = work / "renamed api"
		custom.write_text("; independent of the filename\n&binding c <stdio.h>\n"
			"declare i32 @physical()\n&export @physical as @local\ndeclare void @idle()\n")
		extra = work / "new"
		extra.write_text("&binding c <sys/extra.h>\ndeclare i32 @extra()\n")
		unused = work / "unused"
		unused.write_text("&binding c <unused.h>\ndeclare void @bad(\n")
		alias = work / "alias"
		alias.symlink_to(unused)
		root.write_text("&import <sys/extra.h> { @extra }\n&import <stdio.h> { @local }\n"
			"&import <stdlib.h> { @free }\n@refs = constant [3 x ptr] [ptr @extra, ptr @local, ptr @free]\n")
		flags = ["-I", custom.name, f"-I{extra}", "-Ialias"]

		def run(command, *args, status=0):
			"""Resolve CLI paths from the invocation directory independently of the source."""
			result = subprocess.run([driver, command, *args], cwd=work, env=env, capture_output=True, timeout=30)
			if result.returncode != status:
				# Keep both channels available when a provider fails unexpectedly.
				sys.exit(f"native_binding_files: {result}")
			return result

		def reject(code, *options):
			"""Require a located registration or selection failure when a source exists."""
			error = report(run("check", root, *options, "--json", status=1), 1)["diagnostics"][0]
			if error["code"] != code:
				# A downstream missing name cannot substitute for a registration error.
				sys.exit(f"native_binding_files: expected {code}, got {error}")
			return error

		for options in (flags, ["-Ialias", "-Inew", "-I", custom]):
			# Import order and argument order must not affect selection or activation.
			ir = run("expand", *options, root).stdout
			if (b"ptr @physical" not in ir or b"ptr @extra" not in ir or b"ptr @free" not in ir
					or b"@idle" in ir or b"&binding" in ir):
				sys.exit(f"native_binding_files: unexpected expansion {ir!r}")
		run("check", root, *flags)
		doc = report(run("inspect", root, *flags, "--json"), 0)
		paths = [doc["sources"][row["provider_source"]] for row in doc["imports"]]
		if paths != [str(extra), str(custom), "builtin/stdlib.xlls"]:
			# A complete replacement affects only its own key.
			sys.exit(f"native_binding_files: wrong providers {paths}")
		run("build", root, *flags, "-Iunused", "-Ialias", "-o", "main.bc", "--depfile", "main.d", "--report", "report.json")
		record = json.loads((work / "report.json").read_bytes())
		files = [item["path"] for item in record["inputs"] if item.get("catalogue") and item.get("provider") != "embedded"]
		counts = record["stats"]["sources"]
		if (files != list(map(str, (extra, custom))) or not record["sources_complete"]
				or [counts["binding_" + name] for name in ("candidates", "registrations", "loads")] != [3, 3, 2]):
			# Only selected providers have hashes or source IDs, in first use order.
			sys.exit(f"native_binding_files: wrong registration inputs {files}")
		(work / "Makefile").write_text("include main.d\nmain.bc:\n\t@echo rebuild\n")
		if subprocess.run(["make", "-q", "main.bc"], cwd=work, timeout=10).returncode:
			# A target that was already stale cannot prove invalidation.
			sys.exit("native_binding_files: fresh output needs rebuilding")
		for path in (unused, custom, extra):
			# Ask Make itself whether an identity change invalidates this output.
			probe = subprocess.run(["make", "-q", "-W", path, "main.bc"], cwd=work, timeout=10)
			if probe.returncode != 1:
				sys.exit(f"native_binding_files: untracked path {path}")
		rule = (work / "main.d").read_text().splitlines()[0]
		if shlex.split(rule.replace("$$", "$")) != ["main.bc:", str(root), str(custom), str(extra), str(unused), "alias"]:
			# Preserve CLI order independently of import order, including a single late alias.
			sys.exit(f"native_binding_files: wrong discovery order {rule!r}")

		# A disk override must not reintroduce a missing selection either.
		disk = work / "disk"
		disk.mkdir()
		(disk / "stdio.xlls").write_text("declare i32 @puts(ptr)\n")
		for provider in (None, disk):
			# The first pass has no override and exercises the embedded header.
			if provider:
				env["XLLC_BINDINGS_DIR"] = str(provider)
			for source in ("&import <stdio.h> { @puts }", "&import <stdio.h> as io\n@p = constant ptr io::@puts"):
				# Both braces and namespace use must explain which replacement won.
				root.write_text(source + "\n")
				run("check", root)
				error = reject("missing_import_export", *flags)
				if not all(text in error["message"] for text in ("stdio.h", "@puts", str(custom))) or "replaces" not in error["help"]:
					sys.exit(f"native_binding_files: incomplete replacement diagnostic {error}")
		for invalid in ("", "relative"):
			# Validate the override even when no base header would be opened.
			env["XLLC_BINDINGS_DIR"] = invalid
			root.write_text("&import <stdio.h> {}\n")
			reject("missing_bindings_directory", *flags)
			# Quoted-only requests still bypass provider configuration.
			root.write_text('&import "../new" { @extra }\n')
			run("check", root, *flags)
		env["XLLC_BINDINGS_DIR"] = str(work / "absent-base")
		root.write_text("&import <stdio.h> {}\n")
		run("check", root, *flags)
		env.pop("XLLC_BINDINGS_DIR")
		for other in ("stdlib.h", "sys/extra.h"):
			# A namespace miss must identify every registered contributor in either order.
			messages = []
			for keys in ((other, "stdio.h"), ("stdio.h", other)):
				# An unrelated registration must never be blamed for this namespace.
				root.write_text("".join(f"&import <{key}> as io\n" for key in keys) + "@p = constant ptr io::@puts\n")
				error = reject("missing_import_export", *flags)
				message = error["message"]
				messages.append(message)
				if not all(text in message for text in ("stdio.h", "@puts", str(custom))) or "unused.h" in message:
					sys.exit(f"native_binding_files: missing namespace contributors {error}")
				if ("sys/extra.h" in message and str(extra) in message) != (other == "sys/extra.h"):
					sys.exit(f"native_binding_files: wrong second contributor {error}")
			if messages[0] != messages[1]:
				# Source order cannot change which provider the error identifies.
				sys.exit(f"native_binding_files: order-dependent messages {messages}")
		root.write_text("&import <unused.h> {}\n")
		error = reject("unclosed_delimiter", *flags)
		if error["location"]["path"] != str(unused) or "replacement for <unused.h>" not in error["message"]:
			# An unused malformed body fails only once the key is requested.
			sys.exit("native_binding_files: expected deferred provider diagnostic")
		root.write_text('&import "../new" { @extra }\n&import <sys/extra.h> { @extra }\n')
		doc = report(run("inspect", root, *flags, "--json"), 0)
		if doc["sources"].count(str(extra)) != 1 or len({row["provider_source"] for row in doc["imports"]}) != 1:
			# Quoted import and angle lookup must share the same source ID.
			sys.exit(f"native_binding_files: split canonical input {doc}")
		reject("unknown_header")
		# A registered file may also be reached through a selected provider's include graph.
		outer = work / "outer"
		outer.write_text('&binding c <outer.h>\n&include "new"\n')
		root.write_text('&import <outer.h> { @extra }\n')
		run("check", root, "-Iouter", "-Inew")
		run("check", root, "-Iouter", "-I", disk)
		reject("unreadable_source", "-Iabsent")
		# Protect a prefix-only file from primary and auxiliary writes.
		original = unused.read_bytes()
		root.write_text("; no imports\n")
		run("check", root, "-Ialias", "-Iunused", "-I", unused)
		for options in (["-o", unused], ["-o", "main.bc", "--depfile", unused], ["-o", "main.bc", "--report", unused]):
			# Canonical paths remain protected through symlink spellings.
			run("build", root, "-Ialias", *options, status=1)
			if unused.read_bytes() != original:
				# A failed publication must leave registration metadata and payload intact.
				sys.exit("native_binding_files: overwrote unloaded provider")
		# A failed registration can precede both later flags and active source discovery.
		leaf = root.parent / "lib.xlls"
		leaf.write_text("declare void @helper()\n")
		asset = root.parent / "bytes"
		asset.write_bytes(b"payload")
		root.write_text('&include "lib.xlls"\n@data = constant ptr &embed z"bytes"\n')
		missing = work / "absent"
		failed = ["-Iabsent", "-Ialias", "-Inew", "-o", "failed.bc", "--report"]
		for destination in (leaf, asset, unused, alias, extra, missing):
			# Retain both the requested alias and the referent, even for later arguments.
			before = destination.read_bytes() if destination.exists() else None
			result = run("build", root, *failed, destination, status=1)
			after = destination.read_bytes() if destination.exists() else None
			if b"report_write_failed" not in result.stderr or before != after or not alias.is_symlink():
				# A failure report cannot overwrite or create a dependency.
				sys.exit(f"native_binding_files: unsafe failure report at {destination}: {result}")
		failure = work / "failure.json"
		run("build", root, *failed, failure, status=1)
		doc = json.loads(failure.read_bytes())
		if doc["success"] or doc["diagnostics"][0]["code"] != "unreadable_source":
			# Independent destinations still receive the original registration error.
			sys.exit(f"native_binding_files: missing independent failure report {doc}")
		second = work / "second"
		second.write_text("&binding c <stdio.h>\n")
		error = reject("duplicate_binding", "-I", custom, "-Isecond")
		if error["location"]["path"] != str(second) or error["related"]["location"]["path"] != str(custom):
			# Both distinct registration sites must survive the conflict.
			sys.exit(f"native_binding_files: lost duplicate origins {error}")
		for text, code in (("; empty", "missing_binding"), ("&binding rust <a.h>", "unsupported_binding_ecosystem"),
				("&binding c <../a.h>", "invalid_binding")):
			# Even an unused explicit file needs valid unconditional metadata.
			second.write_text(text)
			if reject(code, "-Isecond")["location"]["path"] != str(second):
				sys.exit(f"native_binding_files: wrong location for {text}")
		# An ordinary include pauses the source walk between discovery and import.
		gate = work / "gate"
		os.mkfifo(gate)
		reject("unreadable_source", "-Igate")
		root.write_text('&include "../gate"\n&import <stdio.h> {}\n')
		for replacement, code in (("&binding c <changed.h>\n", "changed_binding"),
				(None, "unreadable_source"), ("; shifted\n&binding c <stdio.h>\n", None)):
			# Restore the discovered identity before each independent load.
			second.write_text("&binding c <stdio.h>\n")
			process = subprocess.Popen([driver, "check", root, "-Isecond", "--json"],
				cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
			try:
				deadline = time.monotonic() + 15
				while True:
					# Only a reader already waiting on this FIFO permits a nonblocking writer.
					try:
						writer = os.open(gate, os.O_WRONLY | os.O_NONBLOCK)
						break
					except OSError as error:
						# Bound the wait even if registration failed before reaching the gate.
						if error.errno != errno.ENXIO or process.poll() is not None or time.monotonic() > deadline:
							raise
						time.sleep(0.01)
				with os.fdopen(writer, "wb") as stream:
					if replacement is None:
						# A missing file has no source ID for a located diagnostic.
						second.unlink()
					else:
						# Preserve the key in one run to check adoption of the new offsets.
						second.write_text(replacement)
					stream.write(b"; resume the source walk\n")
				output, errors = process.communicate(timeout=15)
			finally:
				if process.poll() is None:
					# Reap a failed probe even when the child is blocked on the FIFO.
					process.kill()
					process.wait()
			doc = json.loads(output)
			if process.returncode != int(code is not None):
				# A changed key cannot satisfy the old import.
				sys.exit(f"native_binding_files: unexpected refresh {doc} {errors}")
			if code:
				# Failures must report real locations or an unlocated path, never a sentinel.
				error = doc["diagnostics"][0]
				if (error["code"] != code or str(second) not in error["message"]
						or (code == "unreadable_source") != ("location" not in error)):
					sys.exit(f"native_binding_files: unresolved marker {error}")
		run("check", root, "-I", status=2)


def native_binding_includes():
	"""Exercise registration through the active ordinary include graph before lookup."""
	driver = (build / "xllc").resolve()
	env = os.environ.copy()
	env.pop("XLLC_BINDINGS_DIR", None)
	with tempfile.TemporaryDirectory(dir=build, prefix="marked-") as directory:
		work = Path(directory).resolve()
		root = work / "main.xlls"
		shared = work / "parts/shared"
		shared.parent.mkdir()
		api = work / "api"
		api.write_text("; vendor header\n\n&binding c <sys/funky.h>\ndeclare i32 @funky()\ndeclare void @idle()\n")
		alias = work / "alias"
		alias.symlink_to(api)
		unused = work / "unused"
		unused.write_text("&binding c <unused.h>\ndeclare void @broken(\n")
		conflict = work / "other"
		conflict.write_text("&binding c <sys/funky.h>\n")
		inactive = "linux" if sys.platform == "darwin" else "darwin"
		shared.write_text('&include "../main.xlls"\n' + f'&cfg(os = "{sys.platform}") {{\n'
			' &include "../api"\n &include "../unused"\n}\n@ordinary = global i32 42\n')
		request = "&import <sys/funky.h> { @funky }\n"
		include = '&include "parts/shared"\n'
		root.write_text(request + include + f'&cfg(os = "{inactive}") &include "other"\n@ref = constant ptr @funky\n')

		def run(command, *args, status=0):
			"""Run from outside the fixture so nested include paths must be requester-relative."""
			result = subprocess.run([driver, command, root, *args], env=env, capture_output=True, timeout=30)
			if result.returncode != status:
				# Expose the complete failure when the registry chose the wrong provider.
				sys.exit(f"native_binding_includes: {result}")
			return result

		def reject(code, *args):
			"""Check the first diagnostic at its original physical location."""
			error = report(run("check", *args, "--json", status=1), 1)["diagnostics"][0]
			if error["code"] != code:
				# A later assembler failure must not mask a registration or lookup error.
				sys.exit(f"native_binding_includes: expected {code}, got {error}")
			return error

		# Only the nested include supplies this forward import. The ordinary cycle closes once.
		ir = run("expand").stdout
		if ir.count(b"@ordinary = global") != 1 or ir.count(b"declare i32 @funky()") != 1 or b"@idle" in ir:
			sys.exit(f"native_binding_includes: wrong activation {ir!r}")
		run("check")
		deps = work / "main.d"
		record = work / "report.json"
		run("build", "-o", work / "main.bc", "--depfile", deps, "--report", record)
		inputs = json.loads(record.read_bytes())["inputs"]
		if [row["path"] for row in inputs] != list(map(str, (root, shared, api, unused))):
			# The inactive conflicting file is absent even from dependency tracking.
			sys.exit(f"native_binding_includes: wrong inputs {inputs}")
		for row, path in zip(inputs[2:], (api, unused)):
			# Both the used and deferred file retain the original nested directive.
			site = row["include_site"]
			directive = shared.read_bytes()[slice(*site["range"])]
			if (site["source"] != 1 or directive != f'&include "../{path.name}"'.encode() or not row.get("catalogue")
					or str(path).replace(" ", "\\ ") not in deps.read_text().splitlines()[0]):
				sys.exit(f"native_binding_includes: lost registration {row}")
		root.write_text(request + include + '&include "alias"\n&include "api"\n')
		for flags in ([], ["-I", alias]):
			# Repetition, aliases and CLI overlap share one provider without losing edges.
			doc = report(run("inspect", *flags, "--json"), 0)
			target = doc["sources"].index(str(api))
			edges = [edge for edge in doc["edges"] if edge["provider_source"] == target]
			if doc["sources"].count(str(api)) != 1 or [edge["kind"] for edge in edges] != ["include"] * 3 + ["import"]:
				sys.exit(f"native_binding_includes: split or missing provider sites {doc}")
		root.write_text(include)
		if b"@funky" in run("expand").stdout:
			# Registration by itself cannot splice declarations into the module.
			sys.exit("native_binding_includes: marked body composed without import")
		root.write_text(include + request + "@ref = constant ptr @idle\n")
		reject("missing_import")
		# Registration is global, but even a selected name stays local to the importer.
		sibling = work / "sibling"
		sibling.write_text('&include "api"\n@leak = constant ptr @funky\n')
		root.write_text(request + '&include "sibling"\n')
		if reject("missing_import")["location"]["path"] != str(sibling):
			sys.exit("native_binding_includes: leaked the parent selection")
		root.write_text(include + '&include "other"\n')
		for flags in ([], ["-I", alias]):
			# Distinct providers conflict even when unused. Report the first origin too.
			error = reject("duplicate_binding", *flags)
			if (error["location"]["path"] != str(conflict) or error["location"]["line"] != 1
					or error["related"]["location"]["path"] != str(api)):
				sys.exit(f"native_binding_includes: wrong conflict sites {error}")
		root.write_text(include)
		error = reject("duplicate_binding", "-I", conflict)
		if error["location"]["path"] != str(api) or error["related"]["location"]["path"] != str(conflict):
			# Conflicts point at physical markers independently of the requesting include.
			sys.exit(f"native_binding_includes: wrong CLI conflict {error}")
		root.write_text(f'&cfg(os = "{inactive}") &include "api"\n' + request)
		reject("unknown_header")
		# Loading a quoted catalogue cannot register its includes for later angle requests.
		(work / "late").write_text('&include "api"\n')
		root.write_text('&import "late" {}\n' + request)
		reject("unknown_header")
		# A marked replacement still hides unselected exports of the base header.
		api.write_text("&binding c <stdio.h>\ndeclare void @custom()\n")
		root.write_text('&include "api"\n&import <stdio.h> { @puts }\n')
		error = reject("missing_import_export")
		if str(api) not in error["message"] or "replaces" not in error["help"]:
			sys.exit(f"native_binding_includes: lost whole-header replacement {error}")


def native_inspect_bindings():
	"""Check both inventories and byte-exact retrieval independently of LLVM and parsing."""
	driver = (build / "xllc").resolve()
	env = dict(os.environ, PATH="", LLVM_BIN="")
	env.pop("XLLC_BINDINGS_DIR", None)

	def run(*args, settings=env):
		"""Invoke the input-free form without any external tools available."""
		return subprocess.run([driver, "inspect", "--bindings", *args], env=settings, capture_output=True, timeout=15)

	def inventory(settings, provider, files, registered=None):
		"""Require identical ordered metadata for text, JSON and single-key selection."""
		registered = registered or {}
		flags = []
		for index, path in enumerate(registered.values()):
			# Mix both option spellings in the same inventory.
			flags.extend([f"-I{path}"] if index % 2 else ["-I", path])
		rows = []
		text = provider + "\n"
		for key, path in sorted({**files, **registered}.items()):
			# Embedded offsets refer to compacted bytes. Disk aliases retain canonical origins.
			origin = "builtin/" + key[:-2] + ".xlls" if provider == "embedded" and key not in registered else str(path.resolve())
			data = path.read_bytes()
			registration = "cli" if key in registered else "base"
			shadow = key in files and key in registered
			row = {"key": key, "bytes": len(data), "origin": origin, "ecosystem": "c",
				"registration": registration, "shadows_base": shadow}
			rows.append(row)
			line = f"{key}\t{len(data)}\t{origin}\tc\t{registration}\t{str(shadow).lower()}\n"
			text += line
			single = report(run(key, *flags, "--json", settings=settings), 0)
			if single["bindings"] != [row] or single["provider"] != provider:
				# Selection must never include a sibling.
				sys.exit(f"native_inspect_bindings: wrong selection {single}")
			for args, expected in (((key,), (provider + "\n" + line).encode()), ((key, "--source"), data)):
				# Raw mode must not add separators or even one trailing newline.
				result = run(*flags, *args, settings=settings)
				if result.returncode or result.stderr or result.stdout != expected:
					sys.exit(f"native_inspect_bindings: unexpected {args} output {result}")
		for _ in range(2):
			# Filesystem enumeration order must not affect either rendering.
			doc = report(run(*flags, "--json", settings=settings), 0)
			listing = run(*flags, settings=settings)
			if (doc["bindings"] != rows or doc["provider"] != provider or listing.returncode or
					listing.stderr or listing.stdout != text.encode()):
				# Include the actual rows to diagnose ordering and path differences.
				sys.exit(f"native_inspect_bindings: wrong inventory {doc}, {listing}")

	headers = runpy.run_path("tools/bindings.py")["inventory"]()
	embedded = {key: build / path for key, path in headers.items()}
	inventory(env, "embedded", embedded)
	# Use an actual import site to locate a declaration in the compacted source.
	probe = Path("tests/native/c_bindings.xlls")
	doc = report(subprocess.run([driver, "inspect", probe, "--json"], env=env, capture_output=True, timeout=15), 0)
	row = next(item for item in doc["declarations"] if item["name"] == "@memchr")
	raw = run("string.h", "--source").stdout
	if doc["sources"][row["source"]] != "builtin/string.xlls" or selected(raw, row, "name_range") != "@memchr":
		# Offsets in maintained headers include comments absent from the embedded source.
		sys.exit("native_inspect_bindings: wrong embedded declaration range")
	for args in (("--source",), ("stdio.h", "time.h"), ("--source", "--json"), ("stdio.h", "--json", "--source")):
		# Invalid combinations cannot publish raw source bytes.
		result = run(*args)
		if args[-1] == "--json":
			# A final JSON flag requests the usual structured usage error.
			if report(result, 2)["diagnostics"][0]["code"] != "unexpected_arguments":
				sys.exit(f"native_inspect_bindings: wrong usage error {args}")
		elif result.returncode != 2 or b"unexpected_arguments" not in result.stderr or result.stdout:
			# Human usage diagnostics belong exclusively on stderr.
			sys.exit(f"native_inspect_bindings: accepted {args}")
	with tempfile.TemporaryDirectory(dir=build, prefix="headers ") as folder:
		work = Path(folder).resolve()
		root = work / "override"
		root.mkdir()
		disk = dict(env, XLLC_BINDINGS_DIR=str(root))
		inventory(disk, "disk", {})
		(root / "sys").mkdir()
		(root / "sys/back").symlink_to(root, target_is_directory=True)
		# A directory link with a header suffix must not hide valid sibling files.
		(root / "dir.xlls").symlink_to(".", target_is_directory=True)
		# A FIFO contributes no base key and must never be opened for shadow metadata.
		os.mkfifo(root / "pipe.xlls")
		(root / "bad.name.xlls").touch()
		(root / "ignored.txt").touch()
		(root / "z.xlls").write_bytes(b"bad\x00bytes")
		(root / "sys/custom.xlls").write_bytes(b"; test\r\n&export @missing as @api\n")
		(root / "--empty.xlls").touch()
		(root / "alias.xlls").symlink_to(root / "z.xlls")
		files = {name + ".h": root / (name + ".xlls") for name in ("z", "sys/custom", "--empty", "alias")}
		inventory(disk, "disk", files)
		# The inventory reads markers only, even when the remaining bytes are malformed.
		unused = work / "unused"
		unused.write_bytes(b"&binding c <sys/custom.h>\r\nbad\x00bytes")
		api = work / "api"
		api.write_bytes(b"; original\r\n&binding c <stdio.h>\r\ndeclare void @custom()\r\n")
		alias = work / "alias"
		alias.symlink_to(api)
		extra = work / "extra"
		extra.write_text("&binding c <app/new.h>\ndeclare void @extra()\n")
		pipe = work / "pipe"
		pipe.write_text("&binding c <pipe.h>\n")
		registered = {"sys/custom.h": unused, "stdio.h": alias, "app/new.h": extra, "pipe.h": pipe}
		inventory(env, "embedded", embedded, registered)
		inventory(disk, "disk", files, registered)
		conflict = work / "conflict"
		conflict.write_text("&binding c <stdio.h>\n")
		duplicate = run("-I", alias, "-I", api, "-I", conflict, "--json", "--stats")
		if (duplicate.returncode != 1 or json.loads(duplicate.stdout)["diagnostics"][0]["code"] != "duplicate_binding"
				or b"bindings: candidates=2 registrations=1 loads=2" not in duplicate.stderr):
			# Count the rejected provider, coalescing both spellings of the original.
			sys.exit(f"native_inspect_bindings: wrong conflict counts {duplicate}")
		# Cross several stdio buffers before the first significant token.
		extra.write_bytes(b";" + b"x" * 32765 + b"\r\n\t&binding c <app/new.h>  ; note\r\n\x00")
		flags = ["-I", api, f"-I{alias}", "-I", extra, "-I", unused, "-I", api, "--stats"]
		listing = run(*flags, "--json")
		rows = json.loads(listing.stdout)["bindings"]
		if ([row["key"] for row in rows].count("stdio.h") != 1
				or b"bindings: candidates=3 registrations=3 loads=0" not in listing.stderr
				or b"sources: files=0 " not in listing.stderr):
			# Listing cannot create a single registered source, including for aliases.
			sys.exit(f"native_inspect_bindings: eager registration {listing}")
		raw = run(*flags, "app/new.h", "--source")
		if (raw.returncode or raw.stdout != extra.read_bytes()
				or b"bindings: candidates=3 registrations=3 loads=1" not in raw.stderr
				or b"sources: files=1 " not in raw.stderr):
			# Read exactly the selected provider without parsing the trailing body.
			sys.exit(f"native_inspect_bindings: wrong selected load {raw}")
		extra.write_text("&binding c <app/new.h>\ndeclare void @extra()\n")
		main = work / "main.xlls"
		main.write_text('&include "api"\n&import <stdio.h> { @custom }\n&import <app/new.h> { @extra }\n')
		for flags in ([], ["-I", alias]):
			# Module queries see the include, with or without a matching explicit file.
			doc = report(subprocess.run([driver, "inspect", main, f"-I{extra}", *flags, "--json"],
				env=env, capture_output=True, timeout=15), 0)
			for key, path, name in (("stdio.h", alias, "@custom"), ("app/new.h", extra, "@extra")):
				# Declaration ranges refer to the exact bytes selected by standalone inspection.
				raw = run("-I", path, key, "--source").stdout
				row = next(item for item in doc["declarations"] if item["name"] == name)
				if (doc["sources"][row["source"]] != str(path.resolve()) or selected(raw, row, "name_range") != name
						or not any(item["provider_source"] == row["source"] for item in doc["imports"])):
					sys.exit(f"native_inspect_bindings: wrong registered range {row}")
		# A selected source must not open even an unreadable sibling.
		(root / "broken.xlls").symlink_to(root / "absent")
		result = run("z.h", "--source", settings=disk)
		if result.returncode or result.stderr or result.stdout != (root / "z.xlls").read_bytes():
			# Fetching a valid key is independent of directory traversal.
			sys.exit("native_inspect_bindings: selected source depends on other headers")
		main.write_text("&import <sys/custom.h> as api\n")
		doc = report(subprocess.run([driver, "inspect", main, "--json"], env=disk, capture_output=True, timeout=15), 1)
		error = doc["diagnostics"][0]
		raw = run("sys/custom.h", "--source", settings=disk).stdout
		if error["code"] != "unknown_export" or selected(raw, error["location"]) != "@missing":
			# The diagnostic points into the authored bytes, including CRLF and comments.
			sys.exit(f"native_inspect_bindings: wrong source range {error}")
		for settings, key, code in ((env, "missing.h", "unknown_header"), (disk, "../sys.h", "unknown_header"),
				(disk, "stdio.h", "unreadable_source"), (dict(env, XLLC_BINDINGS_DIR=""), "stdio.h", "missing_bindings_directory"),
				(dict(env, XLLC_BINDINGS_DIR="relative"), "stdio.h", "missing_bindings_directory")):
			# All failures are unlocated. No header was imported by a source file.
			error = report(run(key, "-I", unused, "--json", settings=settings), 1)["diagnostics"][0]
			failure = run(key, f"-I{unused}", "--source", settings=settings)
			if (error["code"] != code or "location" in error or failure.returncode != 1 or
					failure.stdout or code.encode() not in failure.stderr):
				# Never fall through to a builtin or emit a partial payload.
				sys.exit(f"native_inspect_bindings: wrong diagnostic {error} {failure}")


def native_embedded_bindings():
	"""Check lazy loading, compacted origins and source-only dependencies."""
	driver = (build / "xllc").resolve()
	env = os.environ.copy()
	env.pop("XLLC_BINDINGS_DIR", None)
	override = Path("bindings").resolve()
	version = subprocess.check_output([driver, "--version"], env=env, text=True).split()[1]
	with tempfile.TemporaryDirectory(dir=build) as folder:
		work = Path(folder).resolve()
		main = work / "main.xlls"
		quoted = work / "builtin/stdlib.xlls"
		quoted.parent.mkdir()
		quoted.write_text("declare void @local()\n")
		main.write_text('&import <stdlib.h> { @malloc }\n&import <sys/wait.h> as unused\n'
			'&import <stdlib.h> as mem\n&import "builtin/stdlib.xlls" { @local }\n'
			'@release = global ptr mem::@free\n')
		doc = report(subprocess.run([driver, "inspect", main, "--json"], env=env, capture_output=True, timeout=15), 0)
		virtual = ["builtin/stdlib.xlls", "builtin/sys/wait.xlls"]
		if (doc["sources"] != [str(main), *virtual, str(quoted)] or
				[row["provider_source"] for row in doc["imports"]] != [1, 2, 1, 3]):
			# One cache entry can serve multiple directives without hiding a disk namesake.
			sys.exit(f"native_embedded_bindings: unexpected source graph {doc}")
		functions = [row for row in doc["declarations"] if row["kind"] == "function"]
		if sorted(row["name"] for row in functions) != ["@free", "@local", "@malloc"]:
			# Explicit imports activate unused declarations, idle namespaces do not.
			sys.exit(f"native_embedded_bindings: wrong activation {functions}")
		for row in functions:
			# The original physical name must be selectable from the compacted source.
			data = quoted if row["source"] == 3 else build / "bindings/stdlib.xlls"
			if selected(data.read_bytes(), row, "name_range") != row["name"]:
				# Virtual ranges must index the selected file without a header prefix.
				sys.exit(f"native_embedded_bindings: misplaced declaration {row}")

		for disk in (False, True):
			# Rebuild the same consumer with each provider and compare input inventories.
			settings = dict(env, XLLC_BINDINGS_DIR=str(override)) if disk else env
			subprocess.run([driver, "build", main, "-o", "main.bc", "--depfile", "main.d", "--report", "main.json"],
				cwd=work, env=settings, check=True, timeout=30)
			items = json.loads((work / "main.json").read_bytes())["inputs"]
			paths = [override / "stdlib.xlls", override / "sys/wait.xlls"] if disk else []
			expected = [str(path).replace(" ", "\\ ") for path in [main, *paths, quoted]]
			rule = "main.bc: " + " ".join(expected) + "\n" + "".join(path + ":\n" for path in expected[1:])
			if (work / "main.d").read_text() != rule:
				# Check both prerequisites and fallback targets, including the later quoted file.
				sys.exit(f"native_embedded_bindings: wrong depfile {(work / 'main.d').read_text()}")
			names = [str(main), *(list(map(str, paths)) if disk else virtual), str(quoted)]
			if [item["path"] for item in items] != names:
				# Quoted sources retain their absolute spelling under both providers.
				sys.exit(f"native_embedded_bindings: wrong provider {items}")
			for item in items:
				# Disk catalogue and ordinary source inputs retain their original semantics.
				if item["path"] not in virtual:
					if "provider" in item or "compiler_version" in item:
						# Compiler version metadata describes only borrowed inputs.
						sys.exit(f"native_embedded_bindings: builtin provenance on disk {item}")
					continue
				raw = (build / "bindings" / item["path"].split("/", 1)[1]).read_bytes()
				if (item["provider"] != "embedded" or item["compiler_version"] != version or
						not item["catalogue"] or item["hash"] != fingerprint(raw) or item["bytes"] != len(raw)):
					# Hash the exact compacted bytes used by this compiler.
					sys.exit(f"native_embedded_bindings: wrong provenance {item}")

		for request, code in (("<unknown.h> as unused", "unknown_header"),
				("<stdlib.h> as libc\n@p = global ptr libc::@missing", "missing_import_export")):
			# A missing provider and a missing export require distinct diagnostics.
			main.write_text("&import " + request + "\n")
			error = report(subprocess.run([driver, "inspect", main, "--json"], env=env, capture_output=True, timeout=15), 1)
			if error["diagnostics"][0]["code"] != code:
				# Reject a generic parse error at the import site.
				sys.exit(f"native_embedded_bindings: expected {code}, got {error}")


def check_installed_registrations(driver, cwd, env):
	"""Use the relocated compiler with a local archive and two application-owned headers."""
	project = cwd.parent / "project"
	project.mkdir()
	api = project / "acme"
	api.write_text("&binding c <funky.h>\ndeclare i32 @funky(i32)\n")
	replacement = project / "output.xlls"
	replacement.write_text("&binding c <stdio.h>\ndeclare i32 @finish(i32)\n")
	obj = project / "local.o"
	archive = project / "liblocal.a"
	clang = shlex.split(env.get("CLANG") or str(llvm / "clang"))
	subprocess.run([*clang, "-x", "c", "-c", "-", "-o", obj], check=True, env=env, timeout=20,
		input=b"int funky(int x) { return x * 5; }\nint finish(int x) { return x + 2; }\n")
	subprocess.run([llvm / "llvm-ar", "rcs", archive, obj], check=True, timeout=15)
	body = ("&import <funky.h> { @funky }\n&import <stdio.h> { @finish }\n&import <limits.h> { &CHAR_BIT }\n"
		"define i32 @main() {\n %value = @funky(&CHAR_BIT)\n %code = @finish(%value)\n &ret %code\n}\n")
	includes = '&include "acme"\n&include "output.xlls"\n'
	for mode, prefix, flags in (("cli", "", ["-I", api, f"-I{replacement}"]), ("include", includes, [])):
		# Each method must select the same physical providers from an unrelated working directory.
		source = project / f"{mode}.xlls"
		source.write_text(prefix + body)
		inspect = [driver, "inspect", source, *flags, "--json"]
		doc = report(subprocess.run(inspect, cwd=cwd, env=env, capture_output=True, timeout=15), 0)
		origins = [doc["sources"][row["provider_source"]] for row in doc["imports"]]
		if origins != [str(api), str(replacement), "builtin/limits.xlls"]:
			# A replacement cannot change the base for unrelated keys.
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
			# Both calls and the embedded constant contribute to the exit status.
			sys.exit(f"native_installed_bindings: unexpected {mode} result {result}")
		source.write_text(prefix + "&import <stdio.h> { @puts }\n")
		error = report(subprocess.run(inspect, cwd=cwd, env=env, capture_output=True, timeout=15), 1)["diagnostics"][0]
		if error["code"] != "missing_import_export" or not all(
				part in error["message"] for part in ("stdio.h", "@puts", str(replacement))):
			# The installed stdio catalogue must never fill a hole in the replacement.
			sys.exit(f"native_installed_bindings: wrong {mode} replacement error {error}")


def native_installed_bindings():
	"""Relocate a staged compiler and link a consumer outside the source tree."""
	env = dict(os.environ)
	env.pop("XLLC_BINDINGS_DIR", None)
	if sys.platform == "darwin":
		# Use the host SDK even when Make supplied it only in LDFLAGS.
		env["SDKROOT"] = env.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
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
		driver = work / "relocated compiler/bin/xllc"
		driver.parent.mkdir(parents=True)
		# The consumer has only the copied executable and the external toolchain.
		shutil.copy2(installed, driver)
		cwd = work / "unrelated"
		cwd.mkdir()
		source = work / "consumer.xlls"
		source.write_text('&import <stdlib.h> { @exit }\n&import <string.h> as text\n&import <stdio.h> as io\n'
			'@msg = private constant [4 x i8] c"ok\\0A\\00"\n'
			'; Exercise normal exit after buffered output.\ndefine i32 @main() {\n'
			' %size = text::@strlen(@msg)\n %written = call i32 (ptr, ...) io::@printf(ptr @msg)\n'
			' %code = trunc i64 %size to i32\n @exit(%code)\n unreachable\n}\n')

		def inspect_binding(status, **settings):
			"""Resolve the same consumer with an isolated environment."""
			return report(subprocess.run([driver, "inspect", source, "--json"], cwd=cwd,
				env={**env, **settings}, capture_output=True, timeout=15), status)

		doc = inspect_binding(0)
		if doc["sources"] != [str(source), "builtin/stdlib.xlls", "builtin/string.xlls", "builtin/stdio.xlls"]:
			# A lone executable resolves only its requested builtins.
			sys.exit(f"unexpected installed sources: {doc['sources']}")
		# Exercise application registrations before any disk inventory is available.
		check_installed_registrations(driver, cwd, env)
		# Supply a separate development tree only after verifying embedded origins.
		headers = work / "override"
		shutil.copytree("bindings", headers)
		override = dict(env, XLLC_BINDINGS_DIR=str(headers))
		expected = [str(source), *(str(headers / name) for name in ("stdlib.xlls", "string.xlls", "stdio.xlls"))]
		if inspect_binding(0, XLLC_BINDINGS_DIR=str(headers))["sources"] != expected:
			# Every requested header must come from the absolute override.
			sys.exit("installed compiler ignored the bindings override")
		for name, settings in (("embedded", env), ("disk", override)):
			# Separate outputs prevent one successful build from masking the other.
			app = work / name
			subprocess.run([driver, "build", source, "--emit=exe", "-o", app], cwd=cwd, env=settings, check=True, timeout=30)
			result = subprocess.run([app], cwd=cwd, capture_output=True, timeout=15)
			if result.returncode != 3 or result.stdout != b"ok\n" or result.stderr:
				# The status comes from strlen and exit must flush the printf stream.
				sys.exit(f"unexpected {name} consumer result: {result}")
		# Simulate an upgrade that left a stale sibling tree under the old prefix.
		legacy = driver.parent.parent / "share/xllc/bindings"
		legacy.mkdir(parents=True)
		(legacy / "stdlib.xlls").write_text("invalid legacy header\n")
		if inspect_binding(0)["sources"] != doc["sources"]:
			# A nearby tree must never implicitly replace the embedded provider.
			sys.exit("installed compiler discovered legacy sibling bindings")
		for value in ("", "relative"):
			# Invalid explicit settings never fall through to a working installation.
			error = inspect_binding(1, XLLC_BINDINGS_DIR=value)["diagnostics"][0]
			if error["code"] != "missing_bindings_directory":
				# Diagnose the directory before resolving a header.
				sys.exit(f"invalid bindings override accepted: {error}")
		# A valid installation must not rescue a missing override file.
		empty = work / "empty"
		empty.mkdir()
		error = inspect_binding(1, XLLC_BINDINGS_DIR=str(empty))["diagnostics"][0]
		if error["code"] != "unreadable_source" or error["data"]["path"] != str(empty / "stdlib.xlls"):
			# Report the exact absolute directory selected by the caller.
			sys.exit(f"unexpected override fallback: {error}")
		# A cwd copy cannot rescue a missing file in an explicit disk provider.
		shutil.copytree(headers, cwd / "bindings")
		leaf = headers / "stdlib.xlls"
		leaf.rename(cwd / "stdlib.xlls")
		error = inspect_binding(1, XLLC_BINDINGS_DIR=str(headers))["diagnostics"][0]
		if (error["code"] != "unreadable_source" or error["data"]["path"] != str(leaf)
				or error["location"]["line"] != 1):
			# Missing override files must identify the actual path and requesting directive.
			sys.exit(f"unexpected missing binding diagnostic: {error}")


def binding_sdk_flags():
	"""Select the same Darwin SDK for the C address probe and consumer object."""
	if sys.platform != "darwin":
		# Linux uses the native toolchain's default search paths.
		return []
	sdk = os.environ.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
	return ["-isysroot", sdk]


def check_binding_abi(abi, clang, reviewed, expanded):
	"""Check physical symbols and lowered prototypes against the native C headers."""
	flags = [*binding_sdk_flags(), "-std=c11", "-O0", "-fno-builtin", "-S", "-emit-llvm", "-x", "c", "-", "-o", "-"]
	linker = abi["linker_name"]
	for key, functions in reviewed.items():
		# Each header has its own probe, independent of the maintained XLLC declarations.
		ir = subprocess.check_output([*clang, *flags], input=abi["address_probe"](key), text=True, timeout=30)
		symbols = abi["addresses"](ir)
		expected = abi["signatures"](ir, extended=key != "string.h")
		actual = abi["signatures"](expanded, extended=key != "string.h")
		for name, physical in functions.items():
			# A missing or unsupported signature must never compare equal by accident.
			target = symbols.get(name)
			if target not in expected or linker(target) != linker(physical) or actual.get(physical) != expected[target]:
				sys.exit(f"native_c_bindings: {key} {name} expected {target} {expected.get(target)}, got {physical} {actual.get(physical)}")


def native_catalogue_report():
	"""Compare catalogue snapshots, explicit link inputs and Make prerequisites across products."""
	driver = (build / "xllc").resolve()
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	env = dict(os.environ, CLANG=clang[0])
	if sys.platform == "darwin":
		# Use the same host SDK for the C helper and executable.
		env["SDKROOT"] = env.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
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
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	env = dict(os.environ, CLANG=clang[0])
	if sys.platform == "darwin":
		# Use the host SDK selected by Make for both helper objects and executables.
		env["SDKROOT"] = env.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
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


def check_binding_metadata():
	"""Check physical placement and omission in both loaders before inventory migration."""
	stage = runpy.run_path(bootstrap)
	with tempfile.TemporaryDirectory(dir=build, prefix="metadata ") as folder:
		leaf = Path(folder).resolve() / "leaf.xlls"
		root = leaf.with_name("main.xlls")
		root.write_bytes(b'&import "leaf.xlls" { @probe }\n@address = constant ptr @probe\n')
		body = b'declare i32 @probe()\n'
		marker = b'&binding\tc <sys/test-api_2.h>'
		prefix = b'; license\r\n\r\n  '
		leaf.write_bytes(prefix + marker + b' ; comment\r\n' + body)
		identity = stage["binding_identity"](leaf.read_bytes(), leaf)
		if identity != (b"c", b"sys/test-api_2.h", slice(len(prefix), len(prefix) + len(marker))):
			# The generator needs the original key and byte range independent of the filename.
			sys.exit(f"binding metadata: wrong identity {identity}")
		for header in (leaf.read_bytes(), body):
			# Quoted imports remain ordinary direct sources with or without a marker.
			leaf.write_bytes(header)
			python = stage["expand"](stage["read_module"](root))
			native = subprocess.check_output([build / "xllc", "expand", root], timeout=15)
			for ir in (python, native):
				# The declaration must survive while the marker disappears.
				if b"&binding" in ir or b"declare i32 @probe()" not in ir:
					sys.exit(f"binding metadata: wrong expansion {ir!r}")
		for text, code in (
				(b"&binding <foo.h>", b"invalid_binding"),
				(b"&binding c <sys/../foo.h>", b"invalid_binding"),
				(marker + b" extra", b"invalid_binding"),
				(b"&binding rust <foo.h>", b"unsupported_binding_ecosystem"),
				(marker + b"\n" + marker, b"misplaced_binding"),
				(body + marker, b"misplaced_binding"),
				(b'&cfg(os = "linux") {\n' + marker + b'\n}', b"misplaced_binding")):
			# Validate physical placement before host selection or declaration collection.
			leaf.write_bytes(text)
			try:
				stage["read_module"](leaf)
			except ValueError as error:
				# Attribute the failure to the original source.
				if str(leaf) not in str(error) or "binding" not in str(error):
					raise
			else:
				sys.exit(f"binding metadata: bootstrap accepted {text!r}")
			result = subprocess.run([build / "xllc", "expand", leaf], capture_output=True, timeout=15)
			if not result.returncode or code not in result.stderr or b"leaf.xlls:" not in result.stderr:
				# Reject unrelated scanner errors as evidence of metadata validation.
				sys.exit(f"binding metadata: wrong diagnostic for {text!r}: {result}")


def native_header_inventory():
	"""Check source identities and every generated descriptor in both stages."""
	check_binding_metadata()
	headers = runpy.run_path("tools/bindings.py")["inventory"]()
	expected = b"".join(key.encode() + b"\0" + (build / path).read_bytes() + b"\0" for key, path in headers.items())
	for label, command in (("bootstrap", [sys.executable, bootstrap]), ("native", [build / "xllc"])):
		# Exercise the generated globals and actual embedded lengths, including empty headers.
		bc = build / f"header-inventory-{label}.bc"
		subprocess.run([*command, "build", "tests/native/header_inventory.xlls", *binding_args(), "-o", bc], check=True, timeout=30)
		if subprocess.check_output([llvm / "lli", bc], timeout=15) != expected:
			# Truncation or a mismatched key must be visible even when the table assembled.
			sys.exit(f"native_header_inventory: {label} inventory differs from generated sources")


def binding_inventory():
	"""Exercise the Make generator without a prior compiler or generated files."""
	with tempfile.TemporaryDirectory(dir=build, prefix="headers ") as folder:
		root = Path(folder)
		args, env = source_build(root)
		output = root / "build"
		table = output / "bindings.xlls"
		skips = output / "bindings.skips"
		sources = root / "bindings"
		tool = [sys.executable, "-B", "tools/generate_bindings.py"]

		def generate(*options, status=0):
			"""Check Make query results separately from actual generation."""
			result = subprocess.run([*args, *options, "build/bindings.xlls"], cwd=root,
				env=env, capture_output=True, timeout=15)
			if result.returncode != status:
				# Keep generator diagnostics visible on a failed clean build.
				sys.exit(f"binding_inventory: {result}")

		generate()
		headers = runpy.run_path("tools/bindings.py")["inventory"](sources)
		select = runpy.run_path(bootstrap)["selected_ranges"]
		for host in ("linux", "darwin"):
			# Select both platforms from the same maintained inputs.
			subprocess.run([*tool, "--host", host], cwd=root, env=env, check=True)
			rows = re.findall(r'&s"([^"]+)", %Str &embed "([^"]+)"', table.read_text())
			if rows != [(key, path.relative_to(root).as_posix()) for key, path in headers.items()]:
				# Include nested keys and their actual paths in the ordering check.
				sys.exit(f"binding_inventory: unexpected entries {rows}")
			for key, path in headers.items():
				# Maintained headers use full-line comments and one declaration per line.
				data = path.read_bytes()
				active = b"".join(data[a:b] for a, b in select(data, path, host))
				expected = b"".join(line.strip() + b"\n" for line in active.splitlines()
					if line.strip() and not line.lstrip().startswith(b";"))
				if (output / path.relative_to(root)).read_bytes() != expected:
					# Compare the full payload, including final statement boundaries.
					sys.exit(f"binding_inventory: wrong {host} source for {key}")
			if ("F_GETPATH —" in skips.read_text()) != (host == "linux"):
				# Darwin defines the constant while Linux documents its replacement.
				sys.exit(f"binding_inventory: wrong skips for {host}")

		# Restore the host and verify a clean Make query and stable timestamps.
		generate()
		generate("-q")
		files = [table, skips, *(output / "bindings").rglob("*.xlls")]
		before = [path.stat().st_mtime_ns for path in files]
		subprocess.run(tool, cwd=root, env=env, check=True)
		if before != [path.stat().st_mtime_ns for path in files]:
			# Direct regeneration must also preserve every unchanged file.
			sys.exit("binding_inventory: unchanged inputs touched outputs")

		def rename(old, new):
			"""Keep case-only filename and directory changes in sync with their keys."""
			target = (sources / old).rename(sources / new)
			for path in ([target] if target.is_file() else target.rglob("*.xlls")):
				# Update the physical spelling using the requested directory case.
				key = path.relative_to(sources).with_suffix(".h").as_posix()
				path.write_text(re.sub(r"^&binding c <.*>$", f"&binding c <{key}>", path.read_text(), flags=re.M))

		for old, new in (("stdio.xlls", "Stdio.xlls"), ("sys", "Sys")):
			# Case-insensitive lookups can hide missing or incorrectly cased directory entries.
			rename(old, new)
			generate()
			expected = {file.relative_to(root) for file in sources.rglob("*.xlls")}
			actual = {file.relative_to(output) for file in (output / "bindings").rglob("*.xlls")}
			if actual != expected:
				# Check exact spellings immediately, before any second pass can repair the tree.
				sys.exit(f"binding_inventory: case-only rename lost {actual ^ expected}")
			for _ in range(2):
				# Queries must stay clean after just one generation.
				subprocess.run([*tool, "--check"], cwd=root, env=env, check=True)
			rename(new, old)
			generate()
			generate("-q")

		extra = sources / "sys/quoted.xlls"
		marker = b"&binding c <sys/quoted.h>\n"
		for directive, reason in (
				(b"", b"missing &binding"),
				(b"&binding c <other.h>", b"expected <sys/quoted.h>"),
				(b"&binding c <stdio.h>", b"binding collision"),
				(b"&binding c <STDIO.h>", b"binding collision")):
			# Distinct paths exercise both kinds of collision even on case-insensitive hosts.
			extra.write_bytes(directive + b"\ndeclare void @unused()\n")
			rejected = subprocess.run(tool, cwd=root, env=env, capture_output=True, timeout=15)
			if not rejected.returncode or reason not in rejected.stderr or b"sys/quoted.xlls" not in rejected.stderr:
				# The diagnostic must identify the offending provider and reason.
				sys.exit(f"binding_inventory: wrong rejection for {directive!r}: {rejected}")
		payload = marker + b'declare  void @"a;  \\22{;}"()\n@"multi  \n  line" = constant [2 x i8] c";}"\n'
		extra.write_bytes(b'\t; comment\r\n\n  ' + payload.replace(b'()\n', b'()  ; trailing\r\n\t') +
			'; @skip EXAMPLE — example reason\n'.encode())
		generate("-q", status=1)
		generate()
		asset = output / "bindings/sys/quoted.xlls"
		if asset.read_bytes() != payload or "sys/quoted.h: EXAMPLE — example reason" not in skips.read_text():
			# Embedded punctuation and multiline margins belong to the quoted token.
			sys.exit(f"binding_inventory: damaged literal or omission {asset.read_bytes()}")
		stamp = table.stat().st_mtime_ns
		extra.write_bytes(marker + b"declare void @updated()")
		generate()
		if asset.read_bytes() != marker + b"declare void @updated()\n" or table.stat().st_mtime_ns != stamp:
			# An edit to one payload does not change the globals.
			sys.exit("binding_inventory: unstable table or stale payload")
		moved = extra.rename(sources / "new.xlls")
		moved.write_bytes(moved.read_bytes().replace(b"sys/quoted.h", b"new.h"))
		generate()
		if asset.exists() or '"new.h"' not in table.read_text() or '"sys/quoted.h"' in table.read_text():
			# A rename must retire the old path and its table row together.
			sys.exit("binding_inventory: stale renamed header")
		moved.unlink()
		generate()
		if (output / "bindings/new.xlls").exists() or '"new.h"' in table.read_text():
			# A deleted file cannot survive in the compiler's input graph.
			sys.exit("binding_inventory: stale deleted header")
		# Missing compacted output must be regenerated without touching the table.
		asset = output / "bindings/stdlib.xlls"
		asset.unlink()
		generate()
		generate("-q")
		# Change only the isolated generator to check Make's tool invalidation.
		script = root / "tools/generate_bindings.py"
		script.write_text(script.read_text().replace("Only the immutable slice", "Updated immutable slice"))
		generate("-q", status=1)
		generate()
		if "Updated immutable slice" not in table.read_text():
			# Source membership and mtimes alone cannot detect a generator change.
			sys.exit("binding_inventory: stale generator output")
