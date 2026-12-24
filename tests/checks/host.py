# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise native library fixtures with the selected compiler and host tools."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

from checks import byte_diagnostics
from runner.operations import binding_args, ir_command
from runner.plan import bootstrap_fixture, groups
from runner.support import build, clang_args, compiler, run_example


def registered():
	"""Keep the shared compiler for all host programs and bindings for direct probes."""
	return (
		bootstrap_fixture("native_str", shared=True),
		bootstrap_fixture("native_storage", shared=True),
		*groups(native_process, native_assembler, native_source, shared=True, bindings=True),
		bootstrap_fixture("native_fmt", shared=True),
		*byte_diagnostics.selected_checks(),
		bootstrap_fixture("native_bitrows", shared=True),
		bootstrap_fixture("native_index", shared=True),
	)


def link_host_fixture(name):
	"""Use the compiler's host, linker and SDK flags for executable fixtures."""
	source = Path("tests/native") / f"{name}.xlls"
	program = build / f"native_{name}"
	bitcode = program.with_suffix(".bc")
	subprocess.run([compiler, "build", source, *binding_args(), "-o", bitcode], check=True)
	flags = shlex.split(os.environ.get("LDFLAGS", ""))
	subprocess.run([*clang_args(), *flags, bitcode, "-o", program], check=True)
	return program


def native_process():
	"""Run a real host executable so execvp can launch it again."""
	subprocess.run([link_host_fixture("process")], check=True, timeout=15)


def native_assembler():
	"""Compare descriptor-based IR compilation to a direct invocation of the same tool."""
	with tempfile.TemporaryDirectory(prefix="IR tools ", dir=build) as temp:
		# Isolate symlinks so a previous test or a parallel runner cannot select a stand-in.
		check_ir_stream(link_host_fixture("ir_stream"), Path(temp).resolve())


def check_ir_stream(program, directory):
	"""Check real tool output, PATH search, launch failures and signal status."""
	source = build / "stream-input.ll"
	pending = build / "stream-pending.bc"
	tool, = clang_args()
	link = directory / "clang"
	link.symlink_to(Path(shutil.which(tool)).absolute())
	valid = b"; padding\n" * 2048 + b"define i32 @main() { ret i32 42 }\n"

	def invoke(data, command, output):
		"""Control tool lookup without changing the environment of other groups."""
		source.write_bytes(data)
		env = {**os.environ, "PATH": str(directory)}
		return subprocess.run([program, source, *command], env=env, stdout=output,
			stderr=subprocess.PIPE, timeout=20)

	# Compare the actual bitcode bytes written to a caller-owned pending file.
	direct = subprocess.run(ir_command(link, "-"), input=valid, capture_output=True, check=True)
	with pending.open("wb") as stream:
		# Spaces must not change argv boundaries.
		result = invoke(valid, ir_command(link, "-"), stream)
	if result.returncode or result.stderr != direct.stderr or pending.read_bytes() != direct.stdout:
		# A truncated input can still be valid IR, so require exact bitcode parity.
		sys.exit(f"native_assembler: pending output mismatch: {result}")
	result = invoke(valid, ir_command("clang", "-"), subprocess.DEVNULL)
	if result.returncode or result.stderr != direct.stderr:
		# PATH lookup and discard require neither a destination path nor a shell.
		sys.exit(f"native_assembler: PATH or discard failed: {result}")
	bad = b"define i32 @bad() { ret i32 %" + b"x" * 8192 + b" }\n"
	direct = subprocess.run(ir_command(link, "-"), input=bad, capture_output=True)
	result = invoke(bad, ir_command(link, "-"), subprocess.PIPE)
	if not direct.returncode or len(direct.stderr) <= 4096 or (
			result.returncode, result.stdout, result.stderr) != (direct.returncode, direct.stdout, direct.stderr):
		# Avoid pinning the wording of LLVM's parser diagnostics.
		sys.exit(f"native_assembler: lost rejection details: {result}")
	missing = directory / "missing"
	result = invoke(valid, [missing], subprocess.PIPE)
	if result.returncode != 126 or result.stdout or result.stderr:
		# Launch records are private, with operation and errno checked in the fixture.
		sys.exit(f"native_assembler: wrong launch failure: {result}")
	result = invoke(valid, ["/bin/sh", "-c", "kill -TERM $$"], subprocess.PIPE)
	if result.returncode != 143 or result.stdout or result.stderr:
		# Distinguish a signal from a normal exit.
		sys.exit(f"native_assembler: lost signal status: {result}")


def native_source():
	"""Write binary fixtures without host newline translation and check byte locations."""
	(build / "source-binary").write_bytes(b"\xff\x00\xfe\n")
	for suffix in "abcdefghijklmnop":
		# Distinct paths force descriptor and hash table growth despite deduplication.
		(build / f"source-grow-{suffix}").write_bytes(suffix.encode())
	(build / "source-empty").write_bytes(b"")
	(build / "source-mixed").write_bytes("A\r\n\né\0Z".encode())
	(build / "source-large").write_bytes(b"x" * 4095 + b"\r\n" + b"\n" * 9)
	run_example("native_source", 0, "tests/native")
