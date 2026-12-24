# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise native compilation, linking, tool forwarding and publication."""

import json
import os
import re
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

from checks.cli import usage_vectors
from runner_support import build, llvm


def clang_args():
	"""Use one executable name even when its path contains spaces."""
	return [os.environ.get("CLANG") or str(llvm / "clang")]


def invalid_dominance():
	"""Return parseable IR rejected only by the verifier."""
	# The branch to join can bypass the only definition of %v.
	return (b"define i32 @f(i1 %c) {\nentry:\n br i1 %c, label %left, label %join\n"
		b"left:\n %v = add i32 40, 2\n br label %join\njoin:\n ret i32 %v\n}\n")


def clang_ir():
	"""Check the real Clang IR reader across verification and every product kind."""
	valid = b"define i32 @main() { ret i32 42 }\n"
	syntax = b"define i32 @main() { ret i32 }\n"
	dominance = invalid_dominance()
	# Darwin wraps the bitcode header. Other hosts emit the raw signature.
	bitcode = (b"BC\xc0\xde", b"\xde\xc0\x17\x0b")
	o0 = ("-O0", "-c", "-emit-llvm", "-Xclang", "-disable-llvm-passes")
	for mode, flags in (
		("check", (*o0, "-Xclang", "-emit-llvm-only")),
		("bitcode", o0),
		("bitcode", ("-O2", "-c", "-emit-llvm")),
		("text", ("-O2", "-S", "-emit-llvm")),
		("object", ("-O0", "-c")),
		("assembly", ("-O0", "-S")),
	):
		# Every emission mode must reject broken IR before running transformations.
		cmd = [*clang_args(), "-x", "ir", "-", "-Xclang", "-v", *flags, "-o", "-"]
		for source, diagnostic in ((valid, None), (syntax, b"<stdin>:1:30: error:"), (dominance, b"does not dominate")):
			# The same invocation supplies the frontend identity and any rejection.
			result = subprocess.run(cmd, input=source, capture_output=True, timeout=15)
			if not re.search(rb"(?m)^clang -cc1 version [0-9]+\.", result.stderr):
				# SDK warnings can precede the banner.
				sys.exit(f"missing frontend identity for {cmd}: {result.stderr!r}")
			if diagnostic:
				# Reject a crash, option error or partial bitcode.
				if result.returncode != 1 or result.stdout or diagnostic not in result.stderr:
					# Keep the rejecting command and the actual diagnostic together.
					sys.exit(f"expected {diagnostic!r} from {cmd}: {result.stderr!r}")
				continue
			if result.returncode or bool(result.stdout) != (mode != "check"):
				# Only verification consumes the module without serializing an artifact.
				sys.exit(f"unexpected output for {cmd}: {result.stdout[:16]!r}, {result.stderr!r}")
			if mode == "bitcode" and not result.stdout.startswith(bitcode):
				# Textual LLVM output would corrupt a bitcode consumer.
				sys.exit(f"missing bitcode signature for {cmd}: {result.stdout[:16]!r}")


def write_tool(path, script, *, mode):
	"""Install a test executable with the permissions required by its scenario."""
	path.write_text(script)
	path.chmod(mode)


def build_report(path, result, status):
	"""Require a quiet stdout and agreement between publication and process status."""
	if result.returncode != status or result.stdout:
		# Preserve the command and tool diagnostics in any failure.
		sys.exit(f"unexpected build result: {result}")
	doc = json.loads(path.read_bytes())
	if doc["success"] != (status == 0):
		# Tool success alone does not establish publication.
		sys.exit(f"wrong build status for {result.args}: {doc}")
	return doc


def native_optimized():
	"""Verify target-aware LLVM emission and transactional failures at the Clang boundary."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="optimized ") as folder:
		base = Path(folder).resolve()
		src = base / "layout.xlls"
		src.write_text("""%Padded = &struct { small: i8, big: i64 }
define i64 @size() {
	&ret &sizeof(%Padded)
}
define i32 @main() {
	%n = @size()
	&ret trunc i64 %n to i32
}
""")
		report = base / "report.json"
		missing = str(base / "missing clang")
		clang = base / "host clang"
		# This symlink targets a single executable, including any spaces in its path.
		clang.symlink_to(Path(shutil.which(os.environ.get("CLANG") or str(llvm / "clang"))).absolute())
		sdk = subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip() if sys.platform == "darwin" else ""
		raw = subprocess.check_output([driver, "expand", src], cwd=base,
			env={**os.environ, "CLANG": missing, "LLVM_BIN": missing})
		if b"ptrtoint" not in raw or b"target datalayout" in raw:
			# Expansion must leave the padded size symbolic without consulting tools.
			sys.exit(f"native_optimized: target-specific expansion: {raw!r}")

		def emit(*args, tool=str(clang), status=0):
			"""Require a fresh, consistent report even for failed attempts."""
			report.write_bytes(b"")
			result = subprocess.run([driver, "build", src, "--report", report, *args], cwd=base,
				env={**os.environ, "CLANG": tool, "SDKROOT": sdk}, capture_output=True, timeout=20)
			if status and not result.stderr:
				# A failed optimization must explain the failure on stderr.
				sys.exit(f"native_optimized: missing diagnostic: {result}")
			return build_report(report, result, status)

		direct = emit("-O0", "--emit=bc")
		if [i["stage"] for i in direct["invocations"]] != ["compile"]:
			# O0 bitcode must compile from IR without an assembler handoff.
			sys.exit(f"native_optimized: indirect O0: {direct}")
		for suffix in ("ll", "bc"):
			# Reassemble text and disassemble binary to verify both output formats.
			for level in ("O0", "O1", "O2", "O3", "Os", "Oz"):
				# Direct bitcode uses the fixed bootstrap flags covered by native_machine_report.
				if suffix == "bc" and level == "O0":
					# Avoid repeating the direct compilation above.
					continue
				output = base / ("out." + suffix)
				doc = emit("-" + level, "-o", output)
				tool, = doc["invocations"]
				mode = "-S" if suffix == "ll" else "-c"
				argv = [str(clang), "-x", "ir", "-", "-Xclang", "-v", "-" + level, mode, "-emit-llvm", "-o", "-"]
				if sdk:
					# Respect the Darwin SDK as one argument.
					argv.extend(["-isysroot", sdk])
				if (tool["stage"] != "compile" or tool["argv"] != argv
						or tool["exit_code"] or tool["stdin"] != "expanded_ir"
						or doc["optimization"] != level or doc["emit"] != suffix or list(base.glob(".xllc-*"))):
					# The final destination must never reach the host tool.
					sys.exit(f"native_optimized: wrong stages: {doc}")
				if suffix == "ll":
					# Execute the verified round trip without replacing the module layout.
					bc = base / "checked.bc"
					subprocess.run([llvm / "opt", "-passes=verify", output, "-o", bc], check=True)
				else:
					# Clang emitted binary bitcode directly.
					bc = output
				ir = subprocess.check_output([llvm / "llvm-dis", bc, "-o", "-"])
				if (b"target datalayout" not in ir or b"target triple" not in ir
						or (level != "O0" and b"ret i64 16" not in ir)
						or subprocess.run([llvm / "lli", bc], timeout=15).returncode != 16):
					# Host padding puts the i64 at offset eight.
					sys.exit(f"native_optimized: wrong host layout: {ir!r}")

		doc = emit("--save-temps", "--emit=ll", "-o", "custom.bc", tool="")
		paths = {k: base / v for k, v in doc["artifacts"].items()}
		if (paths["expanded"].read_bytes() != raw or "assembled" in paths
				or paths["ir"] != base / "custom.bc" or b"target triple" not in paths["ir"].read_bytes()
				or set(p.name for p in (base / doc["workspace"]).iterdir()) != {
					"expanded.ll", "build.json", "compile.stderr"}):
			# Publication consumes only the final artifact even with a misleading suffix.
			sys.exit(f"native_optimized: wrong intermediates: {doc}")

		output, deps = base / "old.bc", base / "old.d"
		output.write_bytes(b"original")
		deps.write_bytes(b"deps")
		args = ["-O2", "-o", output, "--depfile", deps]
		fake = base / "fake clang"
		identity = "clang -cc1 version 21.1.8 based upon LLVM 21.1.8 default target test"
		for script, code in ((None, "clang_launch_failed"), ("kill -TERM $$", "clang_signaled"),
				("exit 0", "unsupported_clang"), (f"echo '{identity}' >&2", "empty_clang_output"),
				(f"echo '{identity}' >&2; printf partial; echo rejected >&2; exit 7", "clang_failed")):
			# Start with a missing executable, then exercise actual process failures.
			if script:
				# Consume the input before simulating an unsuccessful producer.
				write_tool(fake, "#!/bin/sh\ncat >/dev/null\n" + script + "\n", mode=0o700)
			doc = emit(*args, "--save-temps", tool=str(fake), status=1)
			paths = {k: base / v for k, v in doc["artifacts"].items()}
			if (doc["failed_stage"] != "compile" or doc["diagnostics"][0]["code"] != code
					or [i["stage"] for i in doc["invocations"]] != ["compile"]
					or output.read_bytes() != b"original" or deps.read_bytes() != b"deps"
					or "assembled" in paths or paths["bitcode"].name != "compiled.bc.partial"):
				# Never publish failed tool output or its dependency rule.
				sys.exit(f"native_optimized: wrong failure state: {doc}")
			retained = base / doc["invocations"][0]["stderr"]
			expected = {"empty_clang_output": identity.encode() + b"\n", "clang_failed": (identity + "\nrejected\n").encode()}
			if (retained != base / doc["workspace"] / "compile.stderr"
					or retained.read_bytes() != expected.get(code, b"")):
				# Empty captures still have a path. Launch metadata stays outside the stream.
				sys.exit(f"native_optimized: unexpected stderr bytes: {doc}")
			if code == "clang_failed":
				# Keep both partial bytes and the original tool message.
				if (paths["bitcode"].read_bytes() != b"partial" or doc["invocations"][0]["exit_code"] != 7
						or "rejected" not in doc["diagnostics"][0]["message"]):
					# An ordinary rejection has an exit status, distinct from a signal.
					sys.exit(f"native_optimized: lost rejection: {doc}")
		before = set(base.glob(".xllc-*"))
		emit(*args, tool=str(fake), status=1)
		for source, located in ((b"; line one\ninvalid IR\n", True), (invalid_dominance(), False)):
			# Native compile modes share the parser and verifier before linking or publication.
			src.write_bytes(source)
			for kind in ("bc", "ll", "asm", "obj", "exe"):
				doc = emit(*args, "--emit=" + kind, status=1)
				tool, = doc["invocations"]
				error, = doc["diagnostics"]
				if (doc["failed_stage"] != "compile" or tool["stage"] != "compile" or not tool["exit_code"]
						or error["code"] != "llvm_rejected_ir" or set(base.glob(".xllc-*")) != before
						or output.read_bytes() != b"original" or deps.read_bytes() != b"deps"):
					# A rejected executable must never reach the linker.
					sys.exit(f"native_optimized: failed {kind} compilation: {doc}")
				if located:
					# Translate the first real error after any SDK warnings and the verbose banner.
					site = error["location"]
					if (site["path"], site["line"], site["column"]) != (str(src), 2, 1):
						sys.exit(f"native_optimized: lost {kind} parser location: {error}")
				elif "location" in error or "does not dominate" not in error["message"]:
					# An instruction dump does not provide a source location.
					sys.exit(f"native_optimized: misplaced {kind} verifier error: {error}")


def native_target():
	"""Select one graph before touching inputs and keep Wasm inspection tool-free."""
	driver = (build / "xllc").resolve()
	bootstrap = Path("bootstrap/xllc.py").resolve()
	arch = "aarch64" if os.uname().machine == "arm64" else os.uname().machine
	triple = "wasm32-unknown-unknown"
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
				"layout": "e-m:e-p:32:32-p10:8:8-p20:8:8-i64:64-i128:128-n32:64-S128-ni:1:10:20"},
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
		for args, code in (
			(["inspect", "--target=wasm32", "missing"], b"unsupported_target"),
			(["inspect", flag, "missing", flag], b"duplicate_target"),
			(["inspect", "--bindings", flag], b"unsupported_target_command"),
			(["build", "missing", flag, "--emit=exe", "-o", "out.bc"], b"unsupported_target_command"),
			(["build", "missing", flag, "-o", "out"], b"unsupported_target_command"),
			(["build", flag, "missing"], b"unsupported_target_command"),
			(["build", flag, "missing", "--emit=obj", "--clang-arg=--target=x86_64-linux-gnu"], b"invalid_clang_arg"),
		):
			error = run(*args, "-Imissing", "--report", report, status=2)
			if code not in error.stderr or report.read_bytes() != b"keep":
				sys.exit(f"native_target: failed preflight {error}")
		for selector in ('arch="32"', 'pointer_width="wasm32"', 'pointer_width=32'):
			# A malformed selector cannot silently discard a branch in either loader.
			root.write_text(f'&cfg({selector}) {{}}\n')
			error = run("inspect", root, flag, status=1)
			result = subprocess.run([sys.executable, bootstrap, "build", root, "-o", "bad.bc"],
				cwd=work, capture_output=True, timeout=15)
			if b"invalid_include_guard" not in error.stderr or result.returncode != 1 or b"invalid include guard" not in result.stderr:
				sys.exit(f"native_target: invalid predicate accepted {error} {result}")


def native_target_compile():
	"""Verify the explicit profile through the actual Clang frontend and backend."""
	driver = (build / "xllc").resolve()
	triple = "wasm32-unknown-unknown"
	flag = "--target=" + triple
	layout = "e-m:e-p:32:32-p10:8:8-p20:8:8-i64:64-i128:128-n32:64-S128-ni:1:10:20"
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
	flag = "--target=wasm32-unknown-unknown"
	triple = b'target triple = "wasm32-unknown-unknown"'
	layout = b'target datalayout = "e-m:e-p:32:32-p10:8:8-p20:8:8-i64:64-i128:128-n32:64-S128-ni:1:10:20"'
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


def native_codegen():
	"""Link host assembly and objects externally and check the compiler's stage boundaries."""
	driver = (build / "xllc").resolve()
	clang = clang_args()
	flags = shlex.split(os.environ.get("LDFLAGS", ""))
	with tempfile.TemporaryDirectory(dir=build, prefix="host code ") as folder:
		base = Path(folder).resolve()
		src = base / "layout.xlls"
		src.write_text("""; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0
%Padded = &struct { small: i8, big: i64 }
; An internal helper should disappear when optimization folds the padded size.
define internal i64 @padded_size() {
	&ret &sizeof(%Padded)
}
; Expose the layout through the externally linked program's exit status.
define i32 @main() {
	%n = @padded_size()
	&ret trunc i64 %n to i32
}
""")
		raw = subprocess.check_output([driver, "expand", src])
		report = base / "report.json"
		deps = base / "layout.d"
		fake = base / "partial clang"
		write_tool(fake, "#!/bin/sh\ncat >/dev/null\nprintf partial\necho failed >&2\nexit 9\n", mode=0o700)

		def generate(*args, tool=clang[0], status=0):
			"""Compare measured codegen against the actual invocation on both outcomes."""
			report.write_bytes(b"")
			result = subprocess.run([driver, "build", src, "--stats", "--report", report, "--depfile", deps, *args],
				cwd=base, env={**os.environ, "CLANG": tool}, capture_output=True, timeout=20)
			doc = build_report(report, result, status)
			times = doc["stats"]["timing_ns"]
			tool, = doc["invocations"]
			if (tool["stage"] != "compile" or tool["stdin"] != "expanded_ir"
					or times["compile"] != tool["duration_ns"] or b"  compile:" not in result.stderr
					or {"assemble", "optimize", "codegen"} & times.keys() or "link" in times or ("publish" in times) != (status == 0)):
				# Optimization belongs to the single compilation and linking is external.
				sys.exit(f"native_codegen: wrong timing or stages: {doc}")
			return doc, tool

		for kind, suffix, key, mode in (("asm", "s", "assembly", "-S"), ("obj", "o", "object", "-c")):
			# Default names exercise explicit output selection at O0.
			target = base / ("layout." + suffix)
			existing = set(base.glob(".xllc-*"))
			doc, tool = generate("--emit=" + kind)
			if (base / doc["output"] != target or not target.stat().st_size or "-O0" not in tool["argv"]
					or set(base.glob(".xllc-*")) != existing):
				# Unsaved builds remove private files before publication.
				sys.exit(f"native_codegen: default output: {doc}")
			if kind == "asm" and b"padded_size" not in target.read_bytes():
				# Establish that the helper really was emitted without optimization.
				sys.exit("native_codegen: missing unoptimized helper")
			doc, tool = generate("-O2", "-o", target, "--save-temps")
			paths = {k: base / v for k, v in doc["artifacts"].items()}
			if (doc["emit"] != kind or tool["argv"][:10] != [clang[0], "-x", "ir", "-", "-Xclang", "-v", "-O2", mode, "-o", "-"]
					or tool["stdout"] != "staged_" + key or tool["exit_code"] or paths[key] != target
					or paths["expanded"].read_bytes() != raw or "assembled" in paths
					or set(p.name for p in (base / doc["workspace"]).iterdir()) != {
						"expanded.ll", "build.json", "compile.stderr"}):
				# Compilation retains the expanded input and publishes only the host artifact.
				sys.exit(f"native_codegen: wrong codegen route: {doc}")
			if kind == "asm" and b"padded_size" in target.read_bytes():
				# The internal constant helper should be folded away at O2.
				sys.exit("native_codegen: unoptimized assembly")
			app = base / ("program-" + suffix)
			subprocess.run([*clang, *flags, target, "-o", app], check=True, timeout=30)
			if subprocess.run([app], timeout=10).returncode != 16:
				# Both native formats must respect the alignment of the i64 field.
				sys.exit(f"native_codegen: wrong padded layout for {kind}")
			original = target.read_bytes()
			deps.write_bytes(b"old dependency")
			before = set(base.glob(".xllc-*"))
			doc, tool = generate("-Os", "-o", target, tool=str(base / "missing"), status=1)
			if (doc["diagnostics"][0]["code"] != "clang_launch_failed" or set(base.glob(".xllc-*")) != before
					or target.read_bytes() != original or deps.read_bytes() != b"old dependency"):
				# Failed launch cannot affect either public file or leak the private directory.
				sys.exit(f"native_codegen: unsafe launch failure: {doc}")
			doc, tool = generate("-Oz", "-o", target, "--save-temps", tool=str(fake), status=1)
			paths = {k: base / v for k, v in doc["artifacts"].items()}
			if (doc["failed_stage"] != "compile" or doc["diagnostics"][0]["data"]["stage"] != "compile"
					or tool["exit_code"] != 9 or paths[key].name != "compiled." + suffix + ".partial"
					or paths[key].read_bytes() != b"partial" or "assembled" in paths
					or target.read_bytes() != original or deps.read_bytes() != b"old dependency"):
				# Retention must expose the failed producer's bytes without publishing them.
				sys.exit(f"native_codegen: unsafe partial output: {doc}")


def native_link():
	"""Exercise ordered linking, executable publication and the explicit dependency inventory."""
	driver = (build / "xllc").resolve()
	clang = clang_args()
	env = dict(os.environ, CLANG=clang[0])
	if sys.platform == "darwin":
		# Use the same host SDK as Make even when SDKROOT was not exported.
		env["SDKROOT"] = env.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
	else:
		# Darwin configuration must not enter either Linux command.
		env["SDKROOT"] = "/missing host SDK"
	with tempfile.TemporaryDirectory(dir=build, prefix="link ") as folder:
		base = Path(folder).resolve()
		lib = base / "library dir"
		lib.mkdir()
		src = base / "example.v1.xlls"
		src.write_text("""; Copyright (c) 2026 xllc contributors
; SPDX-License-Identifier: MIT OR Apache-2.0
declare i32 @external_value()
; Call through an object, an explicit archive and a searched library in order.
define i32 @main() {
	&ret @external_value()
}
""")
		for name, body in (("entry", "int middle(void); int external_value(void) { return middle() + 1; }"),
				("middle", "int last(void); int middle(void) { return last() + 1; }"),
				("last", "int last(void) { return 40; }")):
			# Keep the C helpers independent of system headers.
			subprocess.run([*clang, "-x", "c", "-c", "-", "-o", base / (name + ".o")],
				input=body.encode(), env=env, check=True, timeout=20)
		for name, archive in (("middle", base / "middle.a"), ("last", lib / "libxllclast.a")):
			# A one-way symbol chain exercises both explicit and searched archives.
			subprocess.run([llvm / "llvm-ar", "rcs", archive, base / (name + ".o")], check=True, timeout=15)
		alias = base / "entry alias.o"
		alias.symlink_to("entry.o")
		report = base / "result.json"
		deps = base / "main.d"
		target = base / "example.v1"
		search = ["-Llibrary dir"] * 10
		options = ["--link-input", alias.name, "-L.", "--link-input", "middle.a", *search, "-lxllclast"]
		ordered = [alias.name, "-L.", "middle.a", *search, "-lxllclast"]

		def run(*args, status=0, **configuration):
			"""Require the report and process status to describe the same build."""
			report.write_bytes(b"")
			result = subprocess.run([driver, "build", "--report", report, "--stats", *args], cwd=base,
				env={**env, **configuration}, capture_output=True, timeout=30)
			return build_report(report, result, status)

		def linked(doc):
			"""Check actual argv and disjoint timing for one complete tool pipeline."""
			tools = doc["invocations"]
			times = doc["stats"]["timing_ns"]
			if ([t["stage"] for t in tools] != ["compile", "link"] or {"assemble", "optimize", "codegen"} & times.keys()
					or any(times[t["stage"]] != t["duration_ns"] for t in tools)
					or tools[0]["stdout"] != "staged_object" or "-c" not in tools[0]["argv"]
					or any(a in tools[0]["argv"] for a in ordered)):
				# User libraries must never reach code generation.
				sys.exit(f"native_link: wrong process boundaries: {doc}")
			# Both vectors must agree on native platform policy even with repeated link inputs.
			sdk = ["-isysroot", env["SDKROOT"]] if sys.platform == "darwin" else []
			link_sdk = [*sdk, "--sysroot=" + sdk[1]] if sdk else []
			compile_args, link_args = (item["argv"] for item in tools)
			if (compile_args[compile_args.index("-o") + 2:] != sdk
					or link_args[link_args.index("-o") + 2:] != link_sdk
					or any(arg.startswith("--target=") for arg in compile_args + link_args)):
				# Implicit native leaves target and deployment version selection to Clang.
				sys.exit(f"native_link: incorrect SDK or target arguments: {tools}")
			return tools[1]

		doc = run(*options[:2], src, "-O2", *options[2:], "--save-temps", "--depfile", deps)
		tool = linked(doc)
		paths = {k: base / v for k, v in doc["artifacts"].items()}
		workspace = base / doc["workspace"]
		argv = tool["argv"]
		if (doc["emit"] != "exe" or doc["output"] != target.name or tool["exit_code"]
				or base / argv[1] != paths["object"] or argv[2:2 + len(ordered)] != ordered
				or argv[2 + len(ordered)] != "-o" or base / argv[3 + len(ordered)] != workspace / "linked.partial"
				or paths["executable"] != target or not os.access(target, os.X_OK)
				or set(workspace.iterdir()) != {workspace / n for n in ("expanded.ll", "compiled.o",
					"build.json", "compile.stderr", "link.stderr")}
				or subprocess.run([target], timeout=10).returncode != 42):
			# Publication consumes only the linked artifact and keeps its executable mode.
			sys.exit(f"native_link: wrong saved pipeline: {doc}")
		# Replay exactly the recorded command from the retained expansion, without an assembler.
		compile_step = doc["invocations"][0]
		replay = subprocess.run(compile_step["argv"], cwd=compile_step["cwd"], env=env,
			input=paths["expanded"].read_bytes(), capture_output=True, timeout=30)
		if replay.returncode or replay.stdout != paths["object"].read_bytes():
			# The report must describe the real object passed to the linker.
			sys.exit(f"native_link: object replay failed: {replay.stderr!r}")
		rule = deps.read_text().splitlines()[0]
		if ([Path(item["path"]) for item in doc["inputs"]] != [src]
				or doc["link_inputs"] != [str(alias.resolve()), str(base / "middle.a")]
				or "entry.o" not in rule or "entry\\ alias.o" not in rule or "middle.a" not in rule or "xllclast" in rule):
			# Preserve explicit inputs and alias spellings without guessing library resolutions.
			sys.exit(f"native_link: wrong dependencies: {rule} {doc}")
		baseline = target.read_bytes(), deps.read_bytes()
		before = set(base.glob(".xllc-*"))
		doc = run(src, *options, "-lxllc_missing_177", "--depfile", deps, status=1)
		tool = linked(doc)
		if (doc["failed_stage"] != "link" or not tool["exit_code"] or "publish" in doc["stats"]["timing_ns"]
				or "xllc_missing_177" not in doc["diagnostics"][0]["message"] or set(base.glob(".xllc-*")) != before
				or (target.read_bytes(), deps.read_bytes()) != baseline or subprocess.run([target], timeout=10).returncode != 42):
			# A failed host link must leave the previous executable and dependency rule usable.
			sys.exit(f"native_link: unsafe missing library: {doc}")
		wrapper = base / "fake linker"
		write_tool(wrapper, """#!/bin/sh
# Delegate code generation and simulate only the path-based link invocation.
if [ "$1" = "-x" ]; then exec "$REAL_CLANG" "$@"; fi
# With no user options the output path is the third linker argument.
printf partial > "$3"
exit "$LINK_STATUS"
""", mode=0o700)
		for code, expected in ((7, "clang_failed"), (0, "invalid_link_output")):
			# Even a successful process must leave a usable executable.
			doc = run(src, "--save-temps", "--depfile", deps, status=1,
				CLANG=str(wrapper), REAL_CLANG=clang[0], LINK_STATUS=str(code))
			partial = base / doc["artifacts"]["executable"]
			if (linked(doc)["exit_code"] != code or doc["diagnostics"][0]["code"] != expected
					or partial.name != "linked.partial" or partial.read_bytes() != b"partial"
					or not (base / doc["artifacts"]["object"]).is_file() or (target.read_bytes(), deps.read_bytes()) != baseline):
				# Saved partial output cannot replace the old program or dependency rule.
				sys.exit(f"native_link: unsafe incomplete executable: {doc}")
		before = set(base.glob(".xllc-*"))
		doc = run(src, "--link-input", "absent.o", status=1)
		if doc["invocations"] or doc["diagnostics"][0]["code"] != "unreadable_link_input":
			# Missing explicit inputs are detected before code generation.
			sys.exit(f"native_link: missing dependency: {doc}")
		original = alias.read_bytes()
		doc = run(src, *options, "--emit=exe", "-o", "entry.o", status=1)
		if doc["invocations"] or alias.read_bytes() != original or doc["diagnostics"][0]["code"] != "output_is_source":
			# A canonical alias of an explicit link input is protected.
			sys.exit(f"native_link: clobbered an input: {doc}")
		doc = run(src, *options, "--depfile", "entry.o", status=1)
		if doc["diagnostics"][0]["code"] != "invalid_depfile_path" or alias.read_bytes() != original:
			# Sidecars must protect path-only inputs even when linking succeeded.
			sys.exit(f"native_link: depfile overwrote link input: {doc}")
		doc = run(src, *options, "--emit=exe", "-o", "custom.bc")
		if (subprocess.run([base / "custom.bc"], timeout=10).returncode != 42 or set(base.glob(".xllc-*")) != before):
			# An explicit executable kind wins over a misleading suffix.
			sys.exit(f"native_link: failed explicit output: {doc}")
		doc = run(src, *options, "--save-temps", "-o", "blocked", "--depfile", "missing/dep", status=1)
		saved = base / doc["artifacts"]["executable"]
		if (linked(doc)["exit_code"] or saved.name != "linked" or not os.access(saved, os.X_OK)
				or (base / "blocked").exists() or subprocess.run([saved], timeout=10).returncode != 42):
			# A late dependency failure retains the completed executable privately.
			sys.exit(f"native_link: lost staged executable: {doc}")

		# Visit the archive as an asset before the object, then link it through a late alias twice.
		shared = base / "shared.xlls"
		shared.write_text(src.read_text() + '@archive = constant ptr &embed z"middle.a"\n')
		entry = base / "root.xlls"
		entry.symlink_to(shared.name)
		late = base / "late #$%.a"
		late.symlink_to("middle.a")
		extra = ["--link-input", late.name] * 2
		doc = run(entry.name, *options, *extra, "--depfile", deps)
		argv = linked(doc)["argv"]
		paths = [entry.name, shared, late.resolve(), alias.resolve(), alias.name, late.name]
		# A percent sign requires quoting only when a fallback repeats the path as a target.
		words = [str(p).replace("$", "$$").replace(" ", "\\ ").replace("#", "\\#") for p in paths]
		expected = "root: " + " ".join(words) + "\n"
		expected += "".join(word.replace("%", "\\%") + ":\n" for word in words[1:])
		if (deps.read_bytes() != expected.encode() or doc["link_inputs"] != [str(alias.resolve()), str(late.resolve())]
				or argv[2:4 + len(ordered)] != [*ordered, late.name, late.name]):
			# Make, the report and the linker each have their own ordering contract.
			sys.exit(f"native_link: overlapping asset and link inputs: {deps.read_bytes()!r} {doc}")


def native_forward():
	"""Compare verbose stderr, reported argv and the arguments actually received by Clang."""
	driver = (build / "xllc").resolve()
	clang = clang_args()[0]
	with tempfile.TemporaryDirectory(dir=build, prefix="forward ") as folder:
		base = Path(folder).resolve()
		src = base / "main.xlls"
		src.write_bytes(b"define i32 @main() { ret i32 42 }\n")
		out = base / "my program"
		report = base / "report.json"
		trace = base / "trace.jsonl"
		helper = base / "helper object.o"
		subprocess.run([clang, "-x", "c", "-c", "-", "-o", helper], input=b"int helper;", check=True)
		wrapper = base / 'record "clang"'
		write_tool(wrapper, """#!/usr/bin/env python3
import json, os, sys
# Record each received argument before handing it to Clang unchanged.
with open(os.environ["TRACE"], "a") as log:
	print(json.dumps(sys.argv), file=log)
# Give tests a deterministic failure on the requested phase.
if "-DFAIL_COMPILE" in sys.argv or "-Lfail link" in sys.argv:
	print("forced failure", file=sys.stderr)
	sys.exit(8)
os.execvp(os.environ["REAL_CLANG"], [os.environ["REAL_CLANG"], *sys.argv[1:]])
""", mode=0o700)
		# Leave the tool directory without an assembler so any extra handoff fails.
		env = dict(os.environ, LLVM_BIN=str(base), CLANG=str(wrapper), REAL_CLANG=clang, TRACE=str(trace))
		if sys.platform == "darwin":
			# The real driver still resolves the host startup files.
			env["SDKROOT"] = env.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()

		def invoke(*args, status=0):
			"""Demand one complete stderr record per attempted process before any diagnostics."""
			trace.write_text("")
			report.write_bytes(b"old")
			result = subprocess.run([driver, "build", "--verbose", "--report", report, *args], cwd=base,
				env=env, capture_output=True, timeout=30)
			if result.returncode != status or result.stdout:
				# Verbose output never occupies the command's stdout.
				sys.exit(f"native_forward: unexpected result: {result}")
			if status == 2:
				# Invalid argument vectors must stop before tool launch or report publication.
				if trace.read_bytes() or report.read_bytes() != b"old" or not result.stderr.startswith(b"xllc: error"):
					# No invocation line belongs to an unexecuted plan.
					sys.exit(f"native_forward: late rejection: {result}")
				return result.stderr
			doc = json.loads(report.read_bytes())
			tools = doc["invocations"]
			lines = result.stderr.splitlines()
			seen = [json.loads(line) for line in trace.read_bytes().splitlines()]
			if ([json.loads(line) for line in lines[:len(tools)]] != [
					{"stage": t["stage"], "argv": t["argv"]} for t in tools]
					or seen != [t["argv"] for t in tools] or (not status and len(lines) != len(tools))):
				# A quoted value must round-trip with the same spelling and argv position.
				sys.exit(f"native_forward: argv mismatch: {seen!r} {tools!r} {lines!r}")
			return tools

		flags = ['-DNAME=one two', '-DQUOTE="a\\b"', '-DLINE=a\nb', '-DVALUE=$(touch injected)', '-DNAME=one two']
		compile_args = ["--clang-arg=" + value for value in flags]
		rpath = "-Wl,-rpath," + str(base / "runtime dir")
		link_args = ["-Lfirst dir", helper.name, "-Lsecond dir", rpath, "-Lfirst dir"]
		tools = invoke(compile_args[0], "--link-arg=" + link_args[0], "--link-input", helper.name, src, *compile_args[1:],
			"-Lsecond dir", "--link-arg=" + rpath, "--link-arg=" + link_args[0], "-o", out)
		if ([t["stage"] for t in tools] != ["compile", "link"] or tools[0]["argv"][-len(flags):] != flags
				or tools[1]["argv"][2:2 + len(link_args)] != link_args or any(a in tools[1]["argv"] for a in flags)
				or any(a in tools[0]["argv"] for a in link_args) or (base / "injected").exists()
				or subprocess.run([out], timeout=10).returncode != 42):
			# Interleaved options preserve phase-local order and never invoke a shell.
			sys.exit(f"native_forward: incorrect routing: {tools}")
		for suffix in ("ll", "bc", "s", "o"):
			# Every standalone backend product must use a single recorded compilation.
			tools = invoke(src, "-O2", "-o", "optimized." + suffix, *compile_args)
			if len(tools) != 1 or tools[0]["stage"] != "compile" or tools[0]["argv"][-len(flags):] != flags:
				# No link stage belongs to LLVM emission.
				sys.exit(f"native_forward: wrong compilation arguments: {tools}")
		direct = invoke(src, "-o", "direct.bc")
		if len(direct) != 1 or direct[0]["stage"] != "compile":
			# Direct bitcode needs exactly one Clang invocation.
			sys.exit(f"native_forward: indirect O0: {direct}")
		original = out.read_bytes()
		for value, phase in (("--clang-arg=-DFAIL_COMPILE", "compile"), ("--link-arg=-Lfail link", "link")):
			# The final invocation is precisely the one which failed.
			tools = invoke(src, value, "-o", out, status=1)
			if (tools[-1]["stage"] != phase or tools[-1]["exit_code"] != 8 or out.read_bytes() != original
					or list(base.glob(".xllc-*"))):
				# Preserve the old executable and remove incomplete output.
				sys.exit(f"native_forward: failed tool published output: {tools}")
		for prefix in ("--clang-arg=", "--link-arg="):
			# Reject both joined and separate driver-owned forms before any filesystem changes.
			for value in ("", "-", "--", "extra.o", "@opts", "-o", "-oescape", "--output=escape", "-c", "-S", "-E",
					"--target=wasm32-unknown-unknown", "-target", "-arch", "-m32", "-m64", "-mabi=ilp32",
					"-EB", "-EL", "-mbig-endian", "-mlittle-endian", "-Wl,-EB", "-Wl,-EL",
					"-isysroot/sdk", "--sysroot=/sdk", "-mmacosx-version-min=13", "-mtargetos=macos14",
					"-Wl,-syslibroot,/sdk", "-Wl,--sysroot=/sdk", "-Wl,-macos_version_min,13",
					"-x", "-xc", "-emit-llvm", "-O3", "-fsyntax-only", "-save-temps", "-Xclang", "-Xlinker",
					"-Wl,-o,escape", "-Wl,--output=escape", "-Wl,@opts", "-Wl,extra.o", "-Wl,-shared"):
				# Neither phase may redirect output, change the product or add untracked inputs.
				invoke(src, prefix + value, "-o", out, status=2)
		for line, code, args in usage_vectors("native_forward"):
			# Missing equals signs, duplicate verbosity and unused phases are usage errors.
			stderr = invoke(src, *args, status=2)
			if not stderr.startswith(f"xllc: error[{code}]: ".encode()):
				# A different usage error could hide an unrecognized forwarding option.
				sys.exit(f"native_forward: native_forward.tsv:{line}: expected {code} for {args}, got {stderr!r}")
		if out.read_bytes() != original or (base / "escape").exists():
			# Rejected output overrides cannot escape staging.
			sys.exit("native_forward: rejected arguments altered output")
		plain = subprocess.run([driver, "build", src, "--verbose", "-o", "plain.o"], cwd=base,
			env=env, capture_output=True, timeout=20)
		if (plain.returncode or plain.stdout
				or [json.loads(line)["stage"] for line in plain.stderr.splitlines()] != ["compile"]):
			# Rendering is independent of reports and timing.
			sys.exit(f"native_forward: no standalone verbose output: {plain}")
		with src.open("rb") as stream:
			unwritable = subprocess.run([driver, "build", src, "--verbose", "--report", report, "-o", out],
				cwd=base, env=env, stdout=subprocess.PIPE, stderr=stream, timeout=20)
		doc = json.loads(report.read_bytes())
		if (unwritable.returncode != 1 or unwritable.stdout or doc["invocations"] or out.read_bytes() != original
				or doc["diagnostics"][0]["code"] != "verbose_write_failed"):
			# A failed notice must stop before launch or publication.
			sys.exit(f"native_forward: unsafe verbose write failure: {doc}")
		quiet = subprocess.run([driver, "build", src, "--clang-arg=-g", "-o", "quiet.o"], cwd=base,
			env=env, capture_output=True, timeout=20)
		if quiet.returncode or quiet.stdout or quiet.stderr:
			# Forwarding without verbose keeps normal streams silent.
			sys.exit(f"native_forward: unexpected output: {quiet}")
		obj = base / "quiet.o"
		saved = obj.read_bytes()
		for value in ("--help", "-help", "--help-hidden", "-help-hidden", "--autocomplete=-O",
				"--version", "-dumpversion", "-print-target-triple", "-ccc-print-phases", "-module-file-info"):
			# Check both active phases. A non-linking build alone would reject all link options.
			invoke(src, "--clang-arg=" + value, "-o", obj, status=2)
			invoke(src, "--link-arg=" + value, "-o", out, status=2)
			if obj.read_bytes() != saved or out.read_bytes() != original:
				# A successful help action must never publish its text as an artifact.
				sys.exit(f"native_forward: informational action replaced output: {value}")


def native_saved_reports():
	"""Verify a single report snapshot and exact raw streams throughout the saved pipeline."""
	driver = (build / "xllc").resolve()
	clang = shutil.which(clang_args()[0])
	with tempfile.TemporaryDirectory(dir=build, prefix="saved reports ") as folder:
		base = Path(folder).resolve()
		src = base / "main.xlls"
		src.write_bytes(b"define i32 @main() { ret i32 42 }\n")
		env = dict(os.environ, LLVM_BIN=str(base), CLANG=str(base / "host clang"),
			REAL_CLANG=clang)
		if sys.platform == "darwin":
			# The real host link still requires the installed SDK.
			env["SDKROOT"] = env.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
		wrapper = base / "host clang"
		write_tool(wrapper, r"""#!/usr/bin/env python3
import os, subprocess, sys
from pathlib import Path
# One IR compilation, followed by a named-file link only for executables.
stage = "compile" if "-x" in sys.argv else "link"
os.write(2, stage.encode() + b"\x00\xff\r\n" + b"x" * 9000)
if stage == "compile":
	# Include a known identity after arbitrary diagnostic bytes.
	os.write(2, b"\nclang -cc1 version 21.1.8 based upon LLVM 21.1.8 default target test\n")
if stage == "compile" and os.environ.get("OCCUPY"):
	# Simulate a tool creating an unexpected file in its own workspace.
	space, = Path("out").glob(".xllc-*")
	(space / os.environ["OCCUPY"]).write_bytes(b"untouched")
if stage == os.environ.get("FAIL_AT"):
	# A rejected link leaves its named partial file, other writers use stdout.
	if stage == "link":
		Path(sys.argv[sys.argv.index("-o") + 1]).write_bytes(b"partial")
	else:
		os.write(1, b"partial")
	sys.exit(9)
tool = os.environ["REAL_CLANG"]
# Suppress platform-specific driver warnings so the expected bytes are exact.
sys.exit(subprocess.run([tool, *sys.argv[1:]], stderr=subprocess.DEVNULL).returncode)
""", mode=0o700)

		def run(label, suffix, *extra, status=0, **config):
			"""Use separate output directories and relative paths to expose ambiguous report bases."""
			cwd = base / label
			cwd.mkdir()
			(cwd / "out").mkdir()
			(cwd / "reports").mkdir()
			target = cwd / ("out/program" + suffix)
			target.write_bytes(b"old")
			(cwd / "out/dep").write_bytes(b"old rule")
			result = subprocess.run([driver, "build", "--save-temps", src, "-o", "out/" + target.name,
				"--depfile", "out/dep", *extra], cwd=cwd, env={**env, **config}, capture_output=True, timeout=30)
			if result.returncode != status or result.stdout:
				# Report failures must surface independently from the recorded build outcome.
				sys.exit(f"native_saved_reports: unexpected outcome: {result}")
			space, = (cwd / "out").glob(".xllc-*")
			saved = space / "build.json"
			external = cwd / "reports/result.json"
			if config.get("OCCUPY") == "build.json":
				# The explicit destination must still receive the complete report.
				if saved.read_bytes() != b"untouched":
					# Private publication must never replace a tool-created entry.
					sys.exit("native_saved_reports: replaced occupied build.json")
				raw = external.read_bytes()
			else:
				# Without an explicit path the workspace alone must hold the full report.
				raw = saved.read_bytes()
				if external.exists() and external.read_bytes() != raw:
					# Both destinations share byte-identical timings, diagnostics and paths.
					sys.exit("native_saved_reports: report bytes differ")
			doc = json.loads(raw)
			if (Path(doc["artifact_base"]) != cwd or cwd / doc["workspace"] != space
					or "total" not in doc["stats"]["timing_ns"] or (space / "stats.json").exists()
					or any(not (cwd / name).is_file() for name in doc["artifacts"].values())):
				# Even pre-launch failures identify all retained files and the common base.
				sys.exit(f"native_saved_reports: invalid inventory: {doc}")
			for tool in doc["invocations"]:
				# Stream contents must survive invalid UTF-8, NUL and capture-buffer boundaries.
				stage = tool["stage"]
				path = space / (stage + ".stderr")
				if config.get("OCCUPY") == path.name:
					# The tool's file is not a retained stream and must not be advertised.
					if tool["stderr"] != "captured" or path.read_bytes() != b"untouched":
						# Failed retention must preserve an unexpected entry.
						sys.exit(f"native_saved_reports: occupied stream: {doc}")
					continue
				expected = stage.encode() + b"\x00\xff\r\n" + b"x" * 9000
				if stage == "compile":
					# Even the frontend banner belongs to the saved byte stream.
					expected += b"\nclang -cc1 version 21.1.8 based upon LLVM 21.1.8 default target test\n"
				if (cwd / tool["stderr"] != path or path.stat().st_mode & 0o077
						or path.read_bytes() != expected):
					# JSON diagnostics can replace malformed bytes, raw files cannot.
					sys.exit(f"native_saved_reports: damaged {stage} stderr")
			if not doc["success"] and (target.read_bytes() != b"old" or (cwd / "out/dep").read_bytes() != b"old rule"):
				# A failed operation must preserve both previous public files.
				sys.exit(f"native_saved_reports: premature publication: {doc}")
			return doc, result.stderr, target, space

		doc, stderr, target, space = run("automatic", "")
		if (not doc["success"] or not doc["functions"] or not doc["sources_complete"] or b"xllc stats:" in stderr
				or [t["stage"] for t in doc["invocations"]] != ["compile", "link"]
				or subprocess.run([target], timeout=10).returncode != 42):
			# Saving alone must enable full statistics without human output or a duplicate sidecar.
			sys.exit(f"native_saved_reports: incomplete automatic report: {doc}")
		for stage, suffix, key in (("compile", ".bc", "bitcode"), ("compile", ".ll", "ir"),
				("compile", ".o", "object"), ("compile", ".s", "assembly"), ("link", "", "executable")):
			# Every attempted phase must retain raw stderr even on rejection.
			doc, _, _, space = run(stage + suffix, suffix, "--report", "reports/result.json", status=1, FAIL_AT=stage)
			partial = space.parent.parent / doc["artifacts"][key]
			if (doc["success"] or doc["failed_stage"] != stage or doc["invocations"][-1]["exit_code"] != 9
					or partial.suffix != ".partial" or partial.read_bytes() != b"partial"
					or not (space.parent.parent / "reports/result.json").is_file()):
				# A failed stage can never claim a completed or published output.
				sys.exit(f"native_saved_reports: wrong failed artifact: {doc}")
		doc, _, _, _ = run("occupied stream", ".bc", status=1, OCCUPY="compile.stderr")
		if doc["success"] or doc["diagnostics"][0]["code"] != "stderr_write_failed" or doc["invocations"][0]["exit_code"]:
			# A driver I/O failure must preserve the successful child outcome.
			sys.exit(f"native_saved_reports: lost retention failure: {doc}")
		for label, dest, occupied in (("private", "reports/result.json", "build.json"), ("explicit", "reports", "")):
			# Either report writer may fail after a successful operation.
			doc, stderr, target, _ = run(label, ".bc", "--report", dest, status=1, OCCUPY=occupied)
			if not doc["success"] or b"report_write_failed" not in stderr or not target.read_bytes().startswith((b"BC\xc0\xde", b"\xde\xc0\x17\x0b")):
				# Report I/O cannot retroactively change the recorded build or undo publication.
				sys.exit(f"native_saved_reports: report failure changed operation: {doc}")
		src.unlink()
		doc, _, _, _ = run("load", ".bc", status=1)
		if doc["failed_stage"] != "load" or doc["invocations"] or doc["artifacts"] or doc["sources_complete"]:
			# An automatic report must also explain failure before expansion.
			sys.exit(f"native_saved_reports: missing load failure: {doc}")


def native_build():
	"""Check same-directory publication, preservation on failure and executable bitcode."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="native build ") as directory:
		root = Path(directory).resolve()
		source = root / "main.xlls"
		outputs = root / "output directory"
		outputs.mkdir()
		output = outputs / "answer module.bc"
		output.write_bytes(b"old output")
		valid = b"define i32 @main() {\n\t~answer: i32 = 42\n\t&ret ~answer\n}\n"

		def reject(code, *details, target=output, **env):
			"""A rejected build may neither alter existing files nor leave a sibling behind."""
			before = {p: p.read_bytes() if p.is_file() else None for p in root.rglob("*")}
			result = subprocess.run([driver, "build", source, "--emit=bc", "-o", target], cwd=root,
				env={**os.environ, **env}, capture_output=True, timeout=15)
			if result.returncode != 1 or result.stdout or not all(
					part in result.stderr for part in (b"error[" + code + b"]", *details)):
				# Tool stderr and mapped positions must survive pending-file cleanup.
				sys.exit(f"native_build: unexpected rejection: {result}")
			after = {p: p.read_bytes() if p.is_file() else None for p in root.rglob("*")}
			if before != after:
				# Compare the entire tree so staging in the wrong directory also fails.
				sys.exit(f"native_build: changed files after {code!r}: {before.keys()}, {after.keys()}")

		source.write_bytes(b"define i32 @main() {\n &ret ~missing\n}\n")
		reject(b"unknown_binding")
		source.write_bytes(b"; first\ninvalid IR\n")
		reject(b"llvm_rejected_ir", b"main.xlls:2:1:", b"invalid IR")
		source.write_bytes(valid)
		reject(b"output_open_failed", target=root / "missing" / "out.bc")
		reject(b"output_is_source", target=source)
		included = root / "included.xlls"
		included.write_bytes(valid)
		source.write_bytes(b'&include "included.xlls"\n')
		reject(b"output_is_source", target=included)
		source.write_bytes(valid)
		reject(b"llvm_launch_failed", CLANG="", LLVM_BIN=str(root))
		reject(b"llvm_launch_failed", target=outputs / "new.bc", CLANG="", LLVM_BIN=str(root))
		tool = root / "clang"
		# Check the old entry while a partial write is visible only in its sibling.
		write_tool(tool, """#!/bin/sh
set -eu
cat >/dev/null
printf partial
set -- "$OUTDIR"/.xllc-*/compiled.bc.partial
test "$#" = 1
test "$(cat "$1")" = partial
test "$(cat "$FINAL")" = 'old output'
echo 'clang -cc1 version 21.1.8 based upon LLVM 21.1.8 default target test' >&2
printf 'staged then failed\\n' >&2
exit 1
""", mode=0o755)
		reject(b"llvm_rejected_ir", b"staged then failed", CLANG="", LLVM_BIN=str(root), OUTDIR=str(outputs), FINAL=str(output))
		# A successful wrapper cannot publish an empty or malformed product.
		for payload, code in (("", b"empty_clang_output"), ("partial", b"invalid_bitcode")):
			write_tool(tool, "#!/bin/sh\ncat >/dev/null\n"
				"echo 'clang -cc1 version 21.1.8 based upon LLVM 21.1.8 default target test' >&2\n"
				f"printf '{payload}'\n", mode=0o755)
			reject(code, CLANG=str(tool))
		# A directory containing the old artifact cannot be replaced by a file.
		reject(b"output_publish_failed", target=outputs)

		# The original open file must remain intact across a successful replacement.
		with output.open("rb") as old:
			result = subprocess.run([driver, "build", source, "-o", output], cwd=root, capture_output=True, timeout=15)
			if result.returncode or result.stdout or result.stderr or old.read() != b"old output" or set(outputs.iterdir()) != {output}:
				# Writing through the destination would also change the open descriptor.
				sys.exit(f"native_build: failed atomic replacement: {result}")
		ir = subprocess.run([llvm / "llvm-dis", output, "-o", "-"], capture_output=True, check=True).stdout
		if b"define i32 @main()" not in ir or b"alloca i32" not in ir:
			# Require verified expansion of the mutable declaration.
			sys.exit(f"native_build: unexpected module: {ir!r}")
		clang = clang_args()
		flags = shlex.split(os.environ.get("LDFLAGS", ""))
		program = root / "answer"
		subprocess.run([*clang, *flags, output, "-o", program], check=True)
		if subprocess.run([program], timeout=15).returncode != 42:
			# The linked executable must return the value stored by the initializer.
			sys.exit("native_build: wrong linked result")
		result = subprocess.run([driver, "build", source, "-o", "local.bc"], cwd=root, capture_output=True, timeout=15)
		if result.returncode or result.stdout or result.stderr or (root / "local.bc").read_bytes() != output.read_bytes():
			# A bare basename stages in the current directory and publishes identical bitcode.
			sys.exit(f"native_build: failed relative destination: {result}")


def native_expand_function(job):
	"""Select one definition after pass one without publishing unrelated sections."""
	case = job.group.case("function")
	root = case.cwd / "expand function"
	root.mkdir()
	source = root / "input.xlls"
	output = root / "result.ll"
	report = root / "report.json"
	env = {"PATH": str(root), "LLVM_BIN": str(root)}
	native = b"define i32 @native() { ret i32 77 }"
	module = (b"@value = global i32 1\ndeclare void @many()\ndeclare void @many()\ndeclare void @other()\n"
		b"define i32 @bad() { &ret &Missing }\ndefine ptr @lit() { &ret &z\"hello\" }\n" + native + b"\n")
	source.write_bytes(module)

	def expand(*args, **expected):
		"""Exercise publication and capture both streams without LLVM tools."""
		return job.run("expand", [job.group.config.native, "expand", source, *args],
			case=case, cwd=case.cwd, env=env, inputs=[source], timeout=15, **expected)

	# Preserve native spelling while excluding gaps and the broken sibling.
	expand("--function", "@native", stdout=native, stderr=b"")
	expand("-o", output, "--function", "@lit", "--report", report, stdout=b"", stderr=b"")
	if (not re.fullmatch(rb"define ptr @lit\(\) \{ ret ptr @\.xllc\.str\.\d+ \}", output.read_bytes()) or
			[item["name"] for item in json.loads(report.read_bytes())["functions"]] != ["@lit"]):
		# The referenced literal belongs to a deferred section outside this fragment.
		sys.exit("native_expand_function: unexpected literal output or report")
	output.write_bytes(b"keep")
	for name, code in (("@bad", "unknown_symbolic_literal"), ("@many", "ambiguous_reference_target"),
			("@absent", "unknown_reference_target"), ("@other", "missing_function_body"),
			("@value", "expected_function")):
		# Lookup and worker failures must preserve both publication destinations.
		for options in ((), ("-o", output)):
			result = expand("--function", name, *options, status=1, stdout=b"")
			if f"error[{code}]".encode() not in result.stderr or output.read_bytes() != b"keep":
				sys.exit(f"native_expand_function: wrong failure for {name}: {result}")
	result = expand("--function", "@native", "-o", source, status=1)
	if b"output_is_source" not in result.stderr or source.read_bytes() != module:
		# A fragment cannot replace the original module.
		sys.exit(f"native_expand_function: unsafe source output: {result}")
	result = expand("--function", "@native", "-o", output, "--report", output, status=1)
	if b"invalid_report_path" not in result.stderr or output.read_bytes() != b"keep":
		# Refuse a report collision before publishing either artifact.
		sys.exit(f"native_expand_function: overwrote shared output: {result}")
	alias = root / "alias.ll"
	os.link(source, alias)
	result = expand("--function", "@native", "-o", alias)
	if alias.read_bytes() != native or source.read_bytes() != module:
		# Publish by replacing the output entry without truncating another link.
		sys.exit(f"native_expand_function: truncated linked input: {result}")
	# Keep the valid input intact for replay of the preceding driver commands.
	source = root / "unfinished.xlls"
	source.write_bytes(module + b"define void @unfinished()\n")
	result = expand("--function", "@native", "-o", output, status=1, stdout=b"")
	if b"missing_function_body" not in result.stderr or output.read_bytes() != b"keep":
		# Pass-one structural errors still reject the entire source.
		sys.exit(f"native_expand_function: ignored invalid interface: {result}")
