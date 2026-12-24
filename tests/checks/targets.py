# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check target selection, source layout and compilation across the same profiles."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from checks.cli import usage_vectors
from checks.wasm import native_wasm_interface, native_wasm_link
from checks.target_profiles import native_profiles, native_target_driver, native_target_guards, native_target_header
from runner.plan import groups
from runner.support import build, llvm
from checks.reports import native_machine_report, native_standalone, native_stats
from runner.profiles import snippets


# Keep the expected ABI independent of the compiler's chosen profile.
WASM_TRIPLE = "wasm32-unknown-unknown"
WASM_LAYOUT = "e-m:e-p:32:32-p10:8:8-p20:8:8-i64:64-i128:128-n32:64-S128-ni:1:10:20"


def registered():
	"""Run reports before the target matrix and keep standalone checks isolated."""
	return (
		*groups(native_stats, native=True, bindings=True),
		*groups(native_machine_report, native_target, native_target_expand, native_target_compile, native=True),
		# Standalone only reads the prepared compiler and sources and buffers its report.
		*groups(native_standalone, native=True, context=True, isolated=True, bindings=True),
		*groups(native_wasm_interface, native_wasm_link, native_target_header, native_target_guards, native_target_driver, native=True, context=True),
		*groups(native_profiles, shared=True, context=True, bindings=True),
	)


def native_target():
	"""Select one graph before touching inputs and keep Wasm inspection tool-free."""
	driver = (build / "xllc").resolve()
	bootstrap = Path("bootstrap/xllc.py").resolve()
	arch = "aarch64" if os.uname().machine == "arm64" else os.uname().machine
	triple = WASM_TRIPLE
	flag = "--target=" + triple
	with tempfile.TemporaryDirectory(dir=build) as directory:
		work = Path(directory).resolve()
		root = work / "main.xlls"
		api = work / "api"
		api.write_text('&binding web <demo>\n&cfg(os="unknown") { declare i32 @foreign() }\n'
			'&cfg(pointer_width="64") { declare i32 @local() }\n')
		(work / "small").write_text('&cfg(pointer_width="32") { @size32 = constant i32 1 }\n')
		(work / "large").write_text('&cfg(pointer_width="64") { @size64 = constant i32 1 }\n')
		root.write_text('&cfg(arch="wasm32") &include "small"\n'
			f'&cfg(arch="{arch}") &include "large"\n'
			'&cfg(os="unknown") {\n&import <demo> { @foreign }\n@fn = constant ptr @foreign\n}\n'
			f'&cfg(os="{sys.platform}") {{\n&import <demo> {{ @local }}\n@fn = constant ptr @local\n}}\n')
		report = work / "profile.json"

		def run(*args, status=0):
			"""Any dependency on the installed target tools must fail."""
			result = subprocess.run([driver, *args], cwd=work, capture_output=True, timeout=15,
				env={**os.environ, "LLVM_BIN": str(work), "CLANG": str(work / "absent")})
			if result.returncode != status:
				sys.exit(f"native_target: unexpected status {result}")
			return result

		for options, target, symbol, size, leaf in (
			([], {"triple": "", "os": sys.platform, "arch": arch, "pointer_width": "64", "layout": ""},
				"@local", "@size64", "large"),
			([flag], {"triple": triple, "os": "unknown", "arch": "wasm32", "pointer_width": "32",
				"layout": WASM_LAYOUT},
				"@foreign", "@size32", "small"),
		):
			# The provider and the root must agree on the active declaration.
			info = json.loads(run("inspect", root, "-Iapi", *options, "--report", report, "--json").stdout)
			if (json.loads(report.read_bytes())["target"] != target
					or {row["name"] for row in info["declarations"]} != {size, "@fn", symbol}
					or set(info["sources"]) != {str(root), str(work / leaf), str(api)}):
				sys.exit(f"native_target: incorrect source graph {info}")
		run("inspect", flag, root, "-Iapi", "--symbol", "@foreign", "--json")
		# Python has no cross-target switch. Compare the host selection in bitcode.
		subprocess.run([sys.executable, bootstrap, "build", root, "-Iapi", "-o", "native.bc"],
			cwd=work, check=True, timeout=15)
		ir = subprocess.check_output([llvm / "llvm-dis", work / "native.bc", "-o", "-"], timeout=15)
		if (b"@size64" not in ir or b"@local" not in ir or b"@foreign" in ir
				or b"target triple" not in ir or b"target datalayout" not in ir or b"wasm32" in ir):
			# Native Clang now supplies both host directives after source selection.
			sys.exit(f"native_target: bootstrap selected the wrong profile {ir!r}")

		# Reject unsupported routes before discovery, tool execution or publication.
		report.write_bytes(b"keep")
		for line, code, args in usage_vectors("native_target"):
			# The missing provider and stale report expose any work done before rejection.
			error = run(*args, "-Imissing", "--report", report, status=2)
			prefix = f"xllc: error[{code}]: ".encode()
			if not error.stderr.startswith(prefix) or report.read_bytes() != b"keep":
				# Check the diagnostic and publication boundary for every route.
				sys.exit(f"native_target: native_target.tsv:{line}: failed preflight {error}")
		predicates = snippets(Path("tests/fixtures/target_predicates/cases.xlls"))
		if not predicates:
			# Check both loaders even when fixture names change.
			sys.exit("native_target: missing predicate probes")
		for name, data in predicates.items():
			# A malformed selector cannot silently discard a branch in either loader.
			root.write_bytes(data)
			error = run("inspect", root, flag, status=1)
			result = subprocess.run([sys.executable, bootstrap, "build", root, "-o", "bad.bc"],
				cwd=work, capture_output=True, timeout=15)
			if b"invalid_include_guard" not in error.stderr or result.returncode != 1 or b"invalid include guard" not in result.stderr:
				sys.exit(f"native_target: invalid predicate {name} accepted {error} {result}")


def native_target_compile():
	"""Verify the explicit profile through the actual Clang frontend and backend."""
	driver = (build / "xllc").resolve()
	triple = WASM_TRIPLE
	flag = "--target=" + triple
	layout = WASM_LAYOUT
	with tempfile.TemporaryDirectory(dir=build) as directory:
		work = Path(directory).resolve()
		main = work / "main.xlls"
		leaf = work / "leaf.ll"
		report = work / "report.json"
		out = work / "product"
		deps = work / "deps"
		main.write_text('&cfg(pointer_width="32") &include "leaf.ll"\n'
			'%Wide = &struct { tag: i8, value: i128 }\n'
			'%Slice = &struct { data: ptr, len: i64 }\n'
			'define i64 @width() { &ret &sizeof(ptr) }\n'
			'define i64 @alignment() { &ret &alignof(i128) }\n'
			'define i64 @stride() { &ret &sizeof(%Wide) }\n'
			'define i64 @array() { &ret &sizeof([2 x %Wide]) }\n'
			'define i128 @read(ptr(%Wide) %p) { &ret %p[1]/value }\n'
			'&generic T\ndefine internal i64 @measure(ptr(T) %p) { &ret &sizeof(T) }\n'
			'define i64 @forward(ptr(%Wide) %p) { &ret @measure(%p) }\n'
			'define i64 @length(%Slice %s) { &ret %s/len }\n')
		leaf.write_text(f'target triple = "{triple}"\ntarget datalayout = "{layout}"\n')
		env = {**os.environ, "SDKROOT": str(work / "host sdk"), "MACOSX_DEPLOYMENT_TARGET": "14.0"}

		def run(command, *args, status=0, environment=env):
			result = subprocess.run([driver, command, main, flag, *args, "--report", report],
				cwd=work, env=environment, capture_output=True, timeout=15)
			if result.returncode != status:
				sys.exit(f"native_target_compile: unexpected status {result}")
			doc = json.loads(report.read_bytes())
			if doc["target"]["triple"] != triple or doc["target"]["layout"] != layout:
				sys.exit(f"native_target_compile: wrong profile {doc}")
			if doc["invocations"]:
				tool, = doc["invocations"]
				argv = tool["argv"]
				if (tool["stage"] != ("check" if command == "check" else "compile")
						or [arg for arg in argv if arg.startswith("--target=")] != [flag]
						or any(arg.startswith(("-isysroot", "--sysroot", "-mmacos", "-lc", "crt")) for arg in argv)):
					sys.exit(f"native_target_compile: wrong invocation {tool}")
			elif not status:
				sys.exit(f"native_target_compile: missing invocation {doc}")
			return doc

		run("check")
		args = ["-o", out, "--depfile", deps]
		for level in ("-O0", "-O2"):
			for kind in ("bc", "ll", "asm", "obj"):
				run("build", *args, "--emit=" + kind, level)
				data = out.read_bytes()
				if kind == "obj":
					if not data.startswith(b"\0asm\1\0\0\0") or b"linking" not in data:
						sys.exit("native_target_compile: expected relocatable Wasm")
				elif kind == "asm":
					if not re.search(rb"\.functype\s+length\s+\(i32, i64\) -> \(i64\)", data):
						sys.exit(f"native_target_compile: wrong slice ABI {data!r}")
				else:
					# Fold O0 independently and read optimized products without further optimization.
					passes = "default<O2>" if level == "-O0" else "verify"
					ir = subprocess.check_output([llvm / "opt", "-S", "-passes=" + passes, out, "-o", "-"], timeout=15)
					if (f'target triple = "{triple}"'.encode() not in ir or f'target datalayout = "{layout}"'.encode() not in ir
							or re.findall(rb"ret i64 (\d+)", ir) != [b"4", b"16", b"32", b"64", b"32"]
							or b"getelementptr i8, ptr %p, i32 48" not in ir
							or not re.search(rb"load i128, ptr [^\n]+, align 16", ir)):
						sys.exit(f"native_target_compile: wrong {level} {kind} layout {ir!r}")

		out.write_bytes(b"keep")
		deps.write_bytes(b"keep")
		# The Darwin shim reads the environment before it sees the Clang arguments.
		fake = work / "no backend"
		keys = ["SDKROOT", "MACOSX_DEPLOYMENT_TARGET", "IPHONEOS_DEPLOYMENT_TARGET", "TVOS_DEPLOYMENT_TARGET",
			"WATCHOS_DEPLOYMENT_TARGET", "XROS_DEPLOYMENT_TARGET", "DRIVERKIT_DEPLOYMENT_TARGET"]
		probe = {**env, "CLANG": str(fake), **dict.fromkeys(keys, "host value")}
		trace = work / "settings"
		values = " ".join('"${' + key + '-absent}"' for key in keys)
		fake.write_text('#!/bin/sh\ncat >/dev/null\nprintf "%s\\n" ' + values + ' > settings\n'
			'echo "clang -cc1 version 21.1.8 based upon LLVM 21.1.8 default target test" >&2\n'
			'test "$1" != "-x" && exit 2\n'
			'case " $* " in *" -emit-llvm-only "*) exit 0;; esac\n'
			'echo "No available targets are compatible with triple wasm32" >&2\necho partial\nexit 1\n')
		fake.chmod(0o755)
		subprocess.run([driver, "check", main], cwd=work, env=probe, check=True, timeout=15)
		if trace.read_text().splitlines() != ["host value"] * len(keys):
			sys.exit("native_target_compile: native environment changed")
		expected = ["absent" if sys.platform == "darwin" else "host value"] * len(keys)
		run("check", environment=probe)
		if trace.read_text().splitlines() != expected:
			sys.exit("native_target_compile: unexpected check environment")
		trace.unlink()
		doc = run("build", *args, "--emit=obj", status=1, environment=probe)
		if trace.read_text().splitlines() != expected:
			sys.exit("native_target_compile: unexpected build environment")
		if doc["diagnostics"][0]["code"] != "clang_failed" or "No available targets" not in doc["diagnostics"][0]["message"]:
			sys.exit(f"native_target_compile: missing backend error {doc}")
		leaf.write_text(f'target triple = "{triple}"\ninvalid IR\n')
		doc = run("build", *args, "--emit=bc", status=1)
		error, = doc["diagnostics"]
		if (error["code"] != "llvm_rejected_ir" or error["location"]["path"] != str(leaf)
				or error["location"]["line"] != 2):
			sys.exit(f"native_target_compile: wrong included location {doc}")
		leaf.write_text('target datalayout = "e-p:64:64"\n')
		doc = run("build", *args, "--emit=ll", status=1)
		if doc["invocations"] or doc["diagnostics"][0]["code"] != "target_mismatch":
			sys.exit(f"native_target_compile: missed layout conflict {doc}")
		if out.read_bytes() != b"keep" or deps.read_bytes() != b"keep":
			sys.exit("native_target_compile: replaced destination after failure")


def native_target_expand():
	"""Move matching active directives and check text and bitcode layout independently."""
	driver = (build / "xllc").resolve()
	flag = "--target=" + WASM_TRIPLE
	triple = f'target triple = "{WASM_TRIPLE}"'.encode()
	layout = f'target datalayout = "{WASM_LAYOUT}"'.encode()
	with tempfile.TemporaryDirectory(dir=build) as directory:
		work = Path(directory).resolve()
		main = work / "main.xlls"
		leaf = work / "leaf.ll"
		report = work / "report.json"
		output = work / "out.ll"

		def run(command, *args, status=0):
			"""Neither source command can delegate layout selection to an external tool."""
			result = subprocess.run([driver, command, main, *args, "--report", report],
				cwd=work, capture_output=True, timeout=15,
				env={**os.environ, "CLANG": str(work / "absent"), "LLVM_BIN": str(work)})
			if result.returncode != status:
				sys.exit(f"native_target_expand: unexpected status {result}")
			doc = json.loads(report.read_bytes())
			if doc["invocations"]:
				sys.exit(f"native_target_expand: tool invocation {doc}")
			return result.stdout, doc

		raw = b'source_filename = "test"\r\ntarget datalayout = "e-p:64:64"\r\ntarget triple = "native"\r\n'
		main.write_bytes(raw)
		if run("expand")[0] != raw:
			sys.exit("native_target_expand: native preamble changed")
		main.write_bytes(b'; target triple = "comment"\nsource_filename = "target triple"\n'
			b'&cfg(pointer_width="64") { target datalayout = "inactive" }\n'
			b'%Wide = &struct { tag: i8, value: i128 }\n'
			b'define i64 @width() { &ret &sizeof(ptr) }\n'
			b'&cfg(arch="wasm32") &include "leaf.ll"\n'
			b'define i64 @alignment() { &ret &alignof(i128) }\n'
			b'define i64 @stride() { &ret &sizeof(%Wide) }\n'
			b'define i64 @array() { &ret &sizeof([2 x %Wide]) }\n'
			b'define i128 @read(ptr(%Wide) %p) { &ret %p[]/value }\n')
		leaf.write_bytes(b"")
		ir, doc = run("expand", flag)
		if not ir.startswith(layout + b"\n" + triple + b"\n"):
			sys.exit(f"native_target_expand: incorrect generated header {ir!r}")
		# LLVM text and bitcode readers can differ when a legacy layout is upgraded.
		output.write_bytes(ir)
		bc = work / "out.bc"
		subprocess.run([llvm / "opt", "-passes=verify", output, "-o", bc], check=True, timeout=15)
		for path in (output, bc):
			folded = subprocess.check_output([llvm / "opt", "-S", "-passes=instcombine", path, "-o", "-"], timeout=15)
			if (re.findall(rb"ret i64 (\d+)", folded) != [b"4", b"16", b"32", b"64"]
					or not re.search(rb"load i128, ptr [^\n]+, align 16", folded)):
				sys.exit(f"native_target_expand: wrong Wasm ABI for {path}: {folded!r}")

		# Existing directives after a definition must move before it without shifting report sites.
		authored = triple.replace(b" = ", b"\t=\t")
		leaf.write_bytes(authored + b" ; retained\n" + layout + b"\n")
		ir, doc = run("expand", flag)
		if (not ir.startswith(layout + b"\n" + authored + b"\n") or ir.count(layout) != 1
				or ir.count(authored) != 1 or b"; retained" not in ir):
			sys.exit(f"native_target_expand: incorrect relocation {ir!r}")
		if len(doc["functions"]) != 5:
			sys.exit(f"native_target_expand: missing function ranges {doc}")
		for row in doc["functions"]:
			start, end = row["output_range"]
			body = ir[start:end].strip()
			if not body.startswith(b"define ") or row["name"].encode() not in body or not body.endswith(b"}"):
				sys.exit(f"native_target_expand: incorrect range {row} {body!r}")
		fragment, _ = run("expand", flag, "--function", "@width")
		if b"target " in fragment or b"define i64 @width" not in fragment:
			sys.exit(f"native_target_expand: module header leaked into fragment {fragment!r}")

		# A split assignment supplies just the triple, leaving the layout synthetic.
		split = triple.replace(b" = ", b" ; comment\n=\n")
		leaf.write_bytes(split)
		ir, _ = run("expand", flag)
		if not ir.startswith(layout + b"\n" + split + b"\n") or ir.count(split) != 1:
			sys.exit(f"native_target_expand: incorrect mixed header {ir!r}")
		leaf.write_bytes(b"target triple = 123")
		_, failure = run("expand", flag, status=1)
		if failure["diagnostics"][0]["code"] != "invalid_target_directive":
			sys.exit(f"native_target_expand: missing assignment diagnostic {failure}")

		output.write_bytes(b"keep")
		for directive in (layout, triple):
			# A repeated spelling has two locations even across physical sources.
			main.write_bytes(directive + b'\n&include "leaf.ll"\n')
			leaf.write_bytes(directive)
			_, failure = run("expand", flag, "-o", output, status=1)
			error = failure["diagnostics"][0]
			if (error["code"] != "duplicate_target_directive" or error["location"]["path"] != str(leaf)
					or error["related"]["location"]["path"] != str(main)):
				sys.exit(f"native_target_expand: missing duplicate sites {error}")
			main.write_bytes(b'&include "leaf.ll"\n')
			leaf.write_bytes(directive.split(b'"')[0] + b'"conflict"')
			for command in ("inspect", "expand"):
				_, failure = run(command, flag, status=1)
				error = failure["diagnostics"][0]
				if error["code"] != "target_mismatch" or error["location"]["path"] != str(leaf):
					sys.exit(f"native_target_expand: missing conflict site {error}")
		if output.read_bytes() != b"keep":
			sys.exit("native_target_expand: failed expansion replaced output")
