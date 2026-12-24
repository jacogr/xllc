# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Read fixture ownership and case names without loading validators or building tools."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
from typing import Callable

from .legacy import Table


@dataclass(frozen=True)
class Legacy:
	"""Tables associated with a registered Python check and its optional rejection fixture."""

	check: Callable
	tables: tuple


def legacy(check, *folders, execute=False):
	"""Claim diagnostic tables and, when requested, the primary execution table."""
	folders = folders or (check.__name__.removeprefix("native_"),)
	tables = [f"{folder}/diagnostics.tsv" for folder in folders]
	if execute:
		# Execution rows and diagnostics may belong to the same group.
		tables.append(f"{folders[0]}/execute.tsv")
	return Legacy(check, tuple(tables))


def legacy_execution(check, *extra):
	"""Keep the execution table in Python and transfer the original rejection selectors."""
	name = check.__name__
	tables = (f"{name}/rejections/cases.tsv", f"{name.removeprefix('native_')}/execute.tsv")
	return Legacy(check, tables + tuple(f"{folder}/diagnostics.tsv" for folder in extra))


@dataclass(frozen=True)
class Manifest:
	"""One fixture directory, its ordered members and optional whole-group validator."""

	name: str
	folder: Path
	members: tuple
	hybrid: bool
	rows: tuple
	parent: str = ""

	def selector(self, member):
		"""Retain the original member names when only the rejection table moves."""
		return f"{self.parent or self.name}/{member}"

	@property
	def selectors(self):
		"""List public names in table order for ownership checks and filtering."""
		return tuple(self.selector(member) for member in self.members)


def _component(value, source):
	"""Keep selector components usable as private child directory names."""
	if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", value):
		# Reject empty or ambiguous path components before planning.
		raise ValueError(f"{source}: invalid fixture name {value!r}")


def _rows(path):
	"""Keep literal fields and original line numbers for later profile validation."""
	return tuple((line, *row.split("\t")) for line, row in enumerate(path.read_text(encoding="utf-8").split("\n"), 1)
		if row.strip() and not row.startswith("#"))


def _members(path, rows):
	"""Collect first occurrences without interpreting declarative property values."""
	members = {}
	standalone = set()
	for line, name, *fields in rows:
		if path.name == "execute.tsv":
			# Legacy execution results are keyed by the source file stem.
			name = Path(name).stem
		_component(name, f"{path}:{line}")
		if path.name != "cases.tsv" or not fields:
			# A property may follow a standalone declaration, but not a second declaration.
			if name in standalone:
				raise ValueError(f"{path}:{line}: duplicate case {name!r}")
			standalone.add(name)
		members[name] = None
	if not members:
		# An empty table must never yield a successful empty test.
		raise ValueError(f"{path}: no cases")
	return tuple(members)


def input_directories(children):
	"""Keep generated trees and expected outputs outside both discovery passes."""
	return sorted(child for child in children if child not in
		("__pycache__", "build", "artifacts", "expected") and not child.endswith(".files"))


def _directories(root):
	"""Traverse in stable order, pruning output trees before examining their contents."""
	if not root.exists():
		# Source-only builds can run independent checks without a fixture tree.
		return

	def unreadable(error):
		"""Never silently drop the cases in a directory that could not be scanned."""
		raise error

	parents = set()
	for directory, children, files in os.walk(root, onerror=unreadable):
		children[:] = input_directories(children)
		tables = sorted(name for name in files if name.endswith(".tsv"))
		if not tables:
			# Sources, expected files and validate.py alone do not define groups.
			continue
		folder = Path(directory)
		if folder == root or parents.intersection(folder.parents):
			raise ValueError(f"{folder}: root or nested fixture manifest")
		parents.add(folder)
		for part in folder.relative_to(root).parts:
			_component(part, folder)
		for name in tables:
			if name not in ("cases.tsv", "diagnostics.tsv", "execute.tsv"):
				raise ValueError(f"{folder / name}: unknown fixture table")
		if "cases.tsv" in tables and len(tables) != 1:
			raise ValueError(f"{folder}: mixed declarative and legacy tables")
		yield folder, tables


def discover(root, registered):
	"""Return legacy member selectors by owner and newly discovered manifests."""
	claims = {}
	owned = {}
	selectors = {}

	def reserve(name):
		"""Check both group and member namespaces, including case-insensitive aliases."""
		key = name.casefold()
		if key in selectors:
			raise ValueError(f"ambiguous selector {name!r} also registered as {selectors[key]!r}")
		selectors[key] = name

	for spec in registered:
		reserve(spec.name)
		for table in spec.tables:
			if table in claims:
				raise ValueError(f"{table}: duplicate owners {claims[table]} and {spec.name}")
			claims[table] = spec.name

	manifests = []
	for folder, tables in _directories(root):
		name = folder.relative_to(root).as_posix()
		hybrid = (folder / "validate.py").is_file()
		if tables == ["cases.tsv"]:
			# Validators belong to the manifest. Never import them just to list cases.
			reserve(name)
			rows = _rows(folder / "cases.tsv")
			members = _members(folder / "cases.tsv", rows)
			# A split table runs as a manifest while its sibling keeps execute.tsv.
			parent = claims.pop(f"{name}/cases.tsv", "")
			manifest = Manifest(name, folder, members, hybrid, rows, parent)
			for selector in manifest.selectors:
				reserve(selector)
			manifests.append(manifest)
			continue
		if hybrid:
			raise ValueError(f"{folder}: legacy tables already have a Python owner")
		for table in tables:
			relative = f"{name}/{table}"
			owner = claims.pop(relative, None)
			if not owner:
				raise ValueError(f"{relative}: unclaimed legacy table")
			# Exceptional folders keep their identity under their procedural owner.
			prefix = owner if owner == "native_" + name else f"{owner}/{name}"
			path = folder / table
			# Legacy formats reject blank rows and use their original line splitting.
			rows = tuple((line, *row.split("\t")) for line, row in enumerate(path.read_text().splitlines(), 1)
				if not row.startswith("#"))
			names = tuple(f"{prefix}/{member}" for member in _members(path, rows))
			for selector in names:
				# Reserve each qualified name once before binding the execution adapter.
				reserve(selector)
			owned.setdefault(owner, []).append(Table(path, rows, names))
	if claims and root.exists():
		# Reduced source-only development trees omit the entire fixtures directory.
		raise ValueError(f"missing registered fixture tables: {sorted(claims)}")
	return owned, manifests
