# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Compiler and LLVM operations with shared byte and report validation."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import re
from subprocess import CompletedProcess
import sys
from typing import Sequence

from . import Case
from .process import Failure, Job


# Legacy procedures call shared helpers without passing a Job.
_project = ContextVar("project_bindings", default=())


@contextmanager
def project_bindings(config, enabled):
	"""Scope registrations to one Python procedure or declarative preparation."""
	token = _project.set(config.binding_args if enabled else ())
	try:
		yield
	finally:
		# Neither failure nor thread reuse may affect a later selection.
		_project.reset(token)


def binding_args():
	"""Return only this procedure's explicit compiler registration arguments."""
	return _project.get()


bootstrap = "bootstrap/xllc.py"


def bootstrap_api(script=bootstrap):
	"""Load an independent translator without runpy changing sys.argv or sys.modules."""
	spec = spec_from_file_location("fixture_bootstrap", script)
	driver = module_from_spec(spec)
	spec.loader.exec_module(driver)
	return driver


def stable_expansion(name, path, script=bootstrap):
	"""Require two identical expansions from the same bootstrap instance."""
	driver = bootstrap_api(script)
	source = driver.read_module(path, registrations=binding_args()[1:])
	ir = driver.expand(source)
	if ir != driver.expand(source):
		# Counters and literal collections must start fresh for each module.
		sys.exit(f"{name}: unstable generated text")
	return ir


def unique(pairs):
	"""Reject duplicate keys at every nesting depth before building a dictionary."""
	obj = dict(pairs)
	if len(obj) != len(pairs):
		# A last-value-wins parse could hide an extra field.
		sys.exit(f"native_json: repeated key in {pairs!r}")
	return obj


def _constant(token):
	"""Reject Python's nonstandard NaN and infinity extensions."""
	raise ValueError(f"invalid JSON number {token}")


def decode(data):
	"""Decode UTF-8 once with unique keys and precise decimal comparisons."""
	text = data.decode("utf-8") if isinstance(data, bytes) else data
	try:
		return json.loads(text, object_pairs_hook=unique, parse_float=Decimal, parse_constant=_constant)
	except InvalidOperation as exc:
		# Reject a numeric exponent beyond the decoder's representation.
		raise ValueError("JSON number out of range") from exc
	except SystemExit as exc:
		# Legacy callers of unique exit directly. Manifest errors need table context.
		raise ValueError(str(exc)) from exc


def report(result, status):
	"""Require exactly one document with unique keys and stable primary codes."""
	if result.returncode != status or result.stderr or result.stdout.count(b"\n") != 1 or not result.stdout.endswith(b"\n"):
		# Machine output must stay on stdout even for a failed command.
		sys.exit(f"unexpected JSON command result: {result}")
	doc = decode(result.stdout)
	if (doc["success"] is not (status == 0) or not isinstance(doc["diagnostics"], list)
			or bool(doc["diagnostics"]) != bool(status)):
		# The process and document must agree on the outcome.
		sys.exit(f"inconsistent report: {doc}")
	for error in doc["diagnostics"]:
		# Validate every primary independently of the expected example code.
		if not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z][a-z0-9]*)*", error["code"]) or not isinstance(error["data"], dict):
			# Missing machine identifiers cannot be recovered from English text.
			sys.exit(f"invalid diagnostic: {error}")
	return doc


class Operations:
	"""Run one case against original fixture paths and private generated products."""

	def __init__(self, job: Job, case: Case, *, line: int | None = None):
		"""Retain the source table location across preparation and execution."""
		self.job = job
		self.case = case
		self.config = job.group.config
		self.line = line
		self.bindings = binding_args()

	def _source(self, source: str | Path) -> Path:
		"""Fixture names are strings. Explicit relative paths start at the checkout."""
		base = self.job.group.fixture if isinstance(source, str) else self.config.root
		return base / source

	def run(self, stage: str, argv: Sequence[str | Path], **options) -> CompletedProcess:
		"""Keep invocation-specific deadlines and stream assertions overridable."""
		if "cwd" not in options:
			# Optimized-only cases need no ordinary run directory.
			options["cwd"] = self.case.cwd
		options.setdefault("timeout", self.config.compile_timeout)
		return self.job.run(stage, argv, case=self.case, line=self.line, **options)

	def expand(self, source: str | Path, *flags: str, **options) -> bytes:
		"""Use the native frontend even when shared builds use the bootstrap."""
		return self.expansion(source, *flags, **options).stdout

	def expansion(self, source: str | Path, *flags: str, **options) -> CompletedProcess:
		"""Retain the original invocation for validators inspecting a program's IR."""
		path = self._source(source)
		options.setdefault("stderr", b"")
		return self.run("expand", [self.config.native, "expand", path, *self.bindings, *flags], inputs=[path], **options)

	def compile_bc(self, source: str | Path, output: Path, **options) -> Path:
		"""Only the common build interface accepts the selected compiler."""
		path = self._source(source)
		output = self.case.work / output
		self.run("build", [self.config.compiler, "build", path, *self.bindings, "-o", output], inputs=[path], **options)
		return output

	def assemble(self, ir: bytes, output: Path, **options) -> Path:
		"""Assemble the exact expanded bytes on stdin without inventing a source filename."""
		output = self.case.work / output
		self.run("assemble", [self.config.tools["llvm-as"], "-o", output], stdin=ir, **options)
		return output

	def _layout_flags(self, program: Path, **options) -> list[str]:
		"""Only supply a host layout when the input bitcode has none."""
		tools = self.config.tools
		module = self.run("read-layout", [tools["llvm-dis"], program, "-o", "-"], **options)
		if re.search(rb'^target datalayout = "[^"]+"', module.stdout, re.M):
			# opt's --data-layout overrides even an explicit module layout.
			return []
		clang = tools["clang"]
		layouts = self.job.group.run.host_layouts
		# Concurrent optimizers must publish a single successful probe per run.
		with self.job.group.run.layout_lock:
			if clang not in layouts:
				# Ask the selected Clang once, without an SDK or a source file.
				probe = self.run("host-layout", [clang, "-S", "-emit-llvm", "-x", "c", "-", "-o", "-"], **options)
				match = re.search(rb'^target datalayout = "([^"]+)"', probe.stdout, re.M)
				if not match:
					# Bare opt can fold offsets that disagree with the subsequent JIT.
					raise Failure(f"{clang} emitted no host data layout")
				layouts[clang] = match[1].decode("ascii")
			return [f"--data-layout={layouts[clang]}"]

	def optimize(self, program: Path, output: Path, **options) -> Path:
		"""Optimize host bitcode without changing the original program."""
		program, output = self.case.work / program, self.case.work / output
		# Stream and exit expectations apply only to the optimization itself.
		probe = {key: options[key] for key in ("cwd", "timeout", "env") if key in options}
		flags = self._layout_flags(program, **probe)
		self.run("optimize", [self.config.tools["opt"], *flags, "-passes=default<O2>", program, "-o", output], **options)
		return output

	def execute(self, program: Path, *args: str, optimized: bool = False, **options) -> CompletedProcess:
		"""Use separate writable directories for ordinary and optimized executions."""
		if "cwd" not in options:
			# Allow specialized checks to provide their own prepared working tree.
			options["cwd"] = self.case.optimized_cwd if optimized else self.case.cwd
		# Resolve products before changing directories for the optimized run.
		program = self.case.work / program
		options.setdefault("timeout", self.config.execute_timeout)
		return self.run("execute", [self.config.tools["lli"], program, *args], **options)

	def machine(self, command: str, source: str | Path, flags: Sequence[str], status: int, **options) -> tuple:
		"""Retain the original process and the validated single machine document."""
		path = self._source(source)
		args = [self.config.native, command, path, *self.bindings, *flags, "--json"]
		result = self.run(command, args, inputs=[path], status=status, stderr=b"", **options)
		return result, report(result, status)

	def check(self, source: str | Path, *flags: str, status: int = 0, **options) -> dict:
		"""Verify through the native compiler and its configured Clang frontend."""
		return self.machine("check", source, flags, status, **options)[1]

	def inspect(self, source: str | Path, *flags: str, status: int = 0, **options) -> dict:
		"""Inspect without requiring an assembly step."""
		return self.machine("inspect", source, flags, status, **options)[1]
