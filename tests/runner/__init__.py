# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Invocation settings and private workspaces for the incremental test runner."""

from dataclasses import dataclass, field
from functools import cached_property
import os
from pathlib import Path
import re
import shutil
import tempfile
from threading import Lock
from types import MappingProxyType
from typing import Mapping, Optional


def tool_settings(env):
	"""Render only known tool selections, never the full inherited environment."""
	keys = ("COMPILER", "LLVM_BIN", "CLANG", "SDKROOT", "BINDINGS_DIR", "XLLC_BINDINGS_DIR", "XLLC_ROOT")
	return tuple(f"{key}={env[key]}" for key in keys if key in env)


@dataclass(frozen=True)
class Config:
	"""Snapshot selections before any job changes its subprocess working directory."""

	root: Path
	env: Mapping[str, str] = field(default_factory=lambda: os.environ, repr=False)
	_compiler: Optional[Path] = field(init=False)
	native: Path = field(init=False)
	tools: Mapping[str, Path] = field(init=False)
	make_settings: tuple = field(init=False)
	compile_timeout: int = 15
	execute_timeout: int = 10

	def __post_init__(self):
		"""Anchor relative paths at the checkout without following compiler symlinks."""
		root = self.root.absolute()
		env = dict(self.env)
		# Replay Make from the checkout with the original spelling, before anchoring
		# paths for children. Legacy Python helpers can split CLANG into arguments.
		object.__setattr__(self, "make_settings", tool_settings(env))
		search = os.pathsep.join(str(root / entry) for entry in os.get_exec_path(env))
		if "PATH" in env:
			# Child tool lookups should resolve relative entries just as the runner did.
			env["PATH"] = search

		def command(value):
			"""Resolve bare commands on the original PATH, allowing unbuilt local tools."""
			if "/" not in value:
				# A supplied compiler can be a command installed outside the tree.
				found = shutil.which(value, path=search)
				return Path(found) if found else None
			return root / value

		if env.get("LLVM_BIN"):
			# The compiler also needs the same tool directory from a case cwd.
			env["LLVM_BIN"] = str(root / env["LLVM_BIN"])
		tools = {}
		for name in ("llvm-as", "llvm-dis", "opt", "lli", "clang"):
			# A bootstrap-only selection need not have every native tool installed.
			value = str(Path(env.get("LLVM_BIN", "")) / name)
			if name == "clang" and env.get("CLANG"):
				# The native driver treats the entire override as one executable path.
				value = env["CLANG"]
			tool = command(value)
			if tool is not None:
				# Never silently substitute a checkout file for a missing PATH command.
				tools[name] = tool
		if env.get("CLANG") and "clang" in tools:
			# Preserve empty and absent overrides so the driver reports its fallback.
			env["CLANG"] = str(tools["clang"])
		object.__setattr__(self, "root", root)
		object.__setattr__(self, "_compiler", command(env.get("COMPILER", "build/xllc")))
		object.__setattr__(self, "native", root / "build/xllc")
		object.__setattr__(self, "tools", MappingProxyType(tools))
		object.__setattr__(self, "env", MappingProxyType(env))

	@property
	def binding_args(self):
		"""Anchor explicit project inputs before entering a case working directory."""
		directory = self.env.get("BINDINGS_DIR", "bindings")
		if not directory:
			# An empty override must never select the entire checkout.
			raise ValueError("BINDINGS_DIR must name a project directory")
		return ("-I", str(self.root / directory))

	@property
	def local_compiler(self):
		"""Identify local generations before they exist without following external symlinks."""
		if self._compiler is None:
			# A missing bare external command must not trigger a local compiler build.
			return False
		path = Path(os.path.normpath(self._compiler))
		return path in (self.native, self.root / "build/stage-1/xllc", self.root / "build/stage-2/xllc")

	@property
	def compiler(self):
		"""Allow native-only jobs to ignore an unavailable external compiler."""
		if self._compiler is None:
			# Report a missing bare command only when a shared build requests it.
			raise FileNotFoundError(self.env["COMPILER"])
		return self._compiler


def _reserve(names, name, *, hierarchical=False):
	"""Check every component and reserve the complete selector once."""
	parts = name.split("/") if hierarchical else (name,)
	if name.casefold() in names or not all(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", part) for part in parts):
		# Reject aliases and traversal before allocating any output.
		raise ValueError(f"unsafe or duplicate test name {name!r}")
	names.add(name.casefold())


def _fresh(path):
	"""Never adopt existing output, including a symlink to another workspace."""
	path.mkdir()
	return path


@dataclass(frozen=True, eq=False)
class Run:
	"""Own one fresh tree and reserve group names during planning.

	The coordinator must access run.work before dispatching independent groups
	and group.cases before dispatching siblings. First access to cached_property
	can race. Each case then owns its private directories on a single worker.
	"""

	config: Config
	_groups: set = field(default_factory=set, init=False, repr=False)
	layout_lock: Lock = field(default_factory=Lock, init=False, repr=False)
	host_layouts: dict = field(default_factory=dict, init=False, repr=False)

	@cached_property
	def work(self):
		"""Allocate a unique root only when the first job needs it."""
		parent = self.config.root / "build/tests"
		parent.mkdir(parents=True, exist_ok=True)
		return Path(tempfile.mkdtemp(dir=parent))

	def finish(self):
		"""Only the coordinator can remove the common root after all groups finish."""
		if "work" in vars(self) and not any(self.work.iterdir()):
			# Leave retained groups and interrupted jobs intact.
			self.work.rmdir()

	def group(self, name, fixture, *, hierarchical=False):
		"""Share the original fixture path so relative includes still resolve."""
		return Group(self, name, self.config.root / fixture, hierarchical)


@dataclass(frozen=True)
class Group:
	"""A selected group owns its cases and any shared program artifacts."""

	run: Run
	name: str
	fixture: Path
	hierarchical: bool = False
	_names: set = field(default_factory=set, init=False, repr=False, compare=False)

	def __post_init__(self):
		"""Check the component before it can enter any output path."""
		_reserve(self.run._groups, self.name, hierarchical=self.hierarchical)

	@property
	def config(self):
		"""Read the run's common configuration without copying it per case."""
		return self.run.config

	@cached_property
	def work(self):
		"""Refuse to reuse any pre-existing group directory."""
		return _fresh(self.run.work / self.name.replace("/", "+"))

	@cached_property
	def cases(self):
		"""Create the shared parent once, before individual cases write files."""
		return _fresh(self.work / "cases")

	@cached_property
	def programs(self):
		"""Keep shared preparation outside every member's writable case tree."""
		return _fresh(self.work / "programs")

	def case(self, name):
		"""Reserve a child without touching the fixture or creating its work."""
		return Case(self, name)


@dataclass(frozen=True)
class Case:
	"""A case shares inputs with its siblings and owns every writable output."""

	group: Group
	name: str

	def __post_init__(self):
		"""Reject duplicate cases even before they request a directory."""
		_reserve(self.group._names, self.name)

	@cached_property
	def work(self):
		"""Keep case evidence above the program's writable working directories."""
		return _fresh(self.group.cases / self.name)

	@cached_property
	def cwd(self):
		"""Give an unoptimized execution a fresh working directory."""
		return _fresh(self.work / "run")

	@cached_property
	def optimized_cwd(self):
		"""Keep optimized execution independent of unoptimized side effects."""
		return _fresh(self.work / "run-o2")
