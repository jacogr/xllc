# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check dependency publication and preservation with both compiler stages."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from runner.operations import bootstrap
from runner.support import build


def native_depfile():
	"""Use the generated rules in GNU Make and exercise two-file publication failures."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="dep #$ ") as folder:
		root = Path(folder).resolve()
		main = root / "main.xlls"
		entry = root / "entry.xlls"
		entry.symlink_to(main.name)
		output = root / "result #$.bc"
		deps = root / "graph.d"
		report = root / "report.json"
		sub = root / "nested"
		sub.mkdir()
		left = sub / "left.xlls"
		leaf = root / "leaf #$% file.ll"
		leaf.write_text("; leaf")
		alias = root / "alias"
		alias.symlink_to(leaf.name)
		# Walking through a directory symlink before .. must preserve its actual parent.
		(sub / "child").mkdir()
		(root / "jump").symlink_to("nested/child")
		other = {"darwin": "linux", "linux": "darwin"}[sys.platform]
		active = root / f"{sys.platform}.ll"
		active.write_text("; platform")
		inactive = root / f"{other}.ll"
		inactive.write_text("; inactive")
		body = 'define i32 @main() {\n &ret 42\n}\n'
		left.write_text(f'&include "../{leaf.name}"\n&include "../entry.xlls"\n')
		main.write_text(f'&cfg(os="{other}") &include "{inactive.name}"\n'
			'&include "jump/../left.xlls"\n&include "nested/left.xlls"\n'
			f'&include "./{leaf.name}"\n&include "alias"\n&include "alias"\n'
			f'&cfg(os="{sys.platform}") &include "{active.name}"\n' + body)

		stage1 = (sys.executable, Path(bootstrap).resolve())

		def run(*args, compiler=(driver,)):
			"""Resolve relative paths in the same isolated directory for both stages."""
			return subprocess.run([*compiler, *args], cwd=root, capture_output=True, timeout=30)

		def word(path, target=False):
			"""Spell each tested GNU Make escape independently of the native writer."""
			name = str(path).replace("$", "$$").replace("#", "\\#").replace(" ", "\\ ")
			return name.replace("%", "\\%") if target else name

		def build_rule(requested=entry.name):
			"""Regenerate both outputs and a distinct JSON report in one invocation."""
			python_deps = root / "python.d"
			result = run("build", "--depfile", python_deps.name, requested, "-o", output.name, compiler=stage1)
			if (result.returncode or result.stderr or result.stdout
					or not output.read_bytes().startswith((b"BC\xc0\xde", b"\xde\xc0\x17\x0b"))):
				# A native success cannot mask an invalid bootstrap invocation.
				sys.exit(f"native_depfile: unexpected Python result: {result}")
			result = run("build", "--depfile", deps.name, requested, "-o", output.name, "--report", report)
			if result.returncode or result.stderr or result.stdout or not output.read_bytes().startswith((b"BC\xc0\xde", b"\xde\xc0\x17\x0b")):
				# A successful pair must retain normal silent build behavior.
				sys.exit(f"native_depfile: unexpected build result: {result}")

			if python_deps.read_bytes() != deps.read_bytes():
				# Compare the entire escaped rule, including requested aliases and fallbacks.
				sys.exit(f"native_depfile: Python rule differs: {python_deps.read_bytes()!r}")

		def query(expected, target=output.name):
			"""Run the actual Make parser, distinguishing stale targets from syntax errors."""
			(root / "rules").write_text(f"include graph.d\n{word(target, True)}:\n\t@echo rebuild\n")
			# Parent options such as -B must not force a current fixture to rebuild.
			env = dict(os.environ, MAKEFLAGS="", MFLAGS="", GNUMAKEFLAGS="", MAKEFILES="")
			result = subprocess.run(["make", "-q", "-f", "rules", target], cwd=root,
				env=env, capture_output=True, timeout=15)
			if result.returncode != expected:
				# Status two usually means a broken escape or missing fallback rule.
				sys.exit(f"native_depfile: expected make status {expected}: {result}, {deps.read_text()!r}")

		build_rule()
		paths = [entry.name, main, left, root / "jump/../left.xlls", leaf,
			sub / "../entry.xlls", alias, active]
		expected = word(output.name, True) + ": " + " ".join(map(word, paths)) + "\n"
		expected += "".join(word(path, True) + ":\n" for path in paths[1:])
		if deps.read_text() != expected:
			# Include the original requested root first and every distinct link at its visit.
			sys.exit(f"native_depfile: wrong order or escaping: {deps.read_text()!r} vs {expected!r}")
		if [item["path"] for item in json.loads(report.read_bytes())["inputs"]] != list(map(str, (main, left, leaf, active))):
			# Aliases do not introduce new snapshots or source IDs.
			sys.exit("native_depfile: changed canonical inventory")
		query(0)
		future = output.stat().st_mtime + 10
		os.utime(inactive, (future, future))
		query(0)
		os.utime(leaf, (future, future))
		query(1)
		# A logical target borrows the same prerequisites and fallback rules.
		stamp = root / "logical #$% stamp"
		output.unlink()
		report.unlink()
		result = run("build", "--dep-target", stamp.name, entry.name, "-o", output.name,
			"--depfile", deps.name, "--report", report)
		if (result.returncode or stamp.exists() or not output.read_bytes().startswith((b"BC\xc0\xde", b"\xde\xc0\x17\x0b"))
				or json.loads(report.read_bytes())["output"] != output.name
				or deps.read_text() != word(stamp.name, True) + expected.removeprefix(word(output.name, True))):
			# Only the rule's first word may change, including the target-only percent escape.
			sys.exit(f"native_depfile: unexpected target override: {result}, {deps.read_text()!r}")
		stamp.touch()
		os.utime(stamp, (future, future))
		query(0, stamp.name)
		leaf.write_text("; edited")
		os.utime(leaf, (future + 10, future + 10))
		query(1, stamp.name)
		# A stale graph must allow Make to rebuild after removing an obsolete include.
		main.write_text(body)
		leaf.unlink()
		query(1, stamp.name)
		build_rule()
		query(0)
		if word(leaf) in deps.read_text() or word(active) in deps.read_text():
			# Regeneration replaces the entire inventory without carrying stale names.
			sys.exit("native_depfile: stale dependency survived regeneration")

		# Two hard links remain distinct prerequisites even though stat IDs match.
		first = root / "Original.ll"
		second = root / "Other.ll"
		first.write_text("; distinct names")
		os.link(first, second)
		main.write_text('&include "Original.ll"\n&include "Other.ll"\n' + body)
		build_rule()
		if any(word(path) not in deps.read_text() for path in (first, second)):
			# Deduplication is by resolved filename, never inode alone.
			sys.exit("native_depfile: lost hard-link spelling")
		if (root / "MAIN.XLLS").exists():
			# An actual definition detects duplicate expansion as well as duplicate rules.
			first.write_text(body)
			main.write_text('&include "ORIGINAL.LL"\n&include "Original.ll"\n')
			build_rule("MAIN.XLLS")
			if deps.read_text().splitlines()[0] != f"{word(output.name, True)}: {word(main)} {word(first)}":
				# Use the stored directory entries rather than the supplied case.
				sys.exit("native_depfile: case aliases changed the canonical graph")
		main.write_text(body)
		build_rule()

		def reject(code, target=output, dep=deps, *extra):
			"""Compare bytes and timestamps to detect replacement as well as truncation."""
			def snapshot():
				"""Include any leaked staging files in the tree comparison."""
				return {p: (p.read_bytes(), p.stat().st_mtime_ns) if p.is_file() else None
					for p in root.rglob("*")}
			before = snapshot()
			if not extra:
				# The JSON report option belongs to the native command alone.
				python = run("build", entry, "-o", target, "--depfile", dep, compiler=stage1)
				if not python.returncode or not python.stderr or python.stdout or snapshot() != before:
					# Python must preserve both public names and remove all temporary files.
					sys.exit(f"native_depfile: Python failed preservation for {code!r}: {python}")
			result = run("build", entry, "--emit=bc", "-o", target, "--depfile", dep, *extra)
			if result.returncode != 1 or code not in result.stderr or snapshot() != before:
				# Neither failure nor rollback can leave a newly published rule behind.
				sys.exit(f"native_depfile: expected preserved outputs for {code!r}: {result}")

		main.write_text('&include "missing"\n')
		reject(b"unreadable_source")
		main.write_text("invalid IR\n")
		reject(b"llvm_rejected_ir")
		main.write_text(body)
		# A final rename over a directory symlink would cut off the whole subtree.
		main.write_text('&include "jump/../left.xlls"\n' + body)
		left.write_text("; nested")
		reject(b"invalid_depfile_path", output, root / "jump")
		reject(b"invalid_depfile_path", root / "jump", deps)
		main.write_text(body)
		reject(b"invalid_depfile_path", output, entry)
		reject(b"invalid_depfile_path", output, "./" + output.name)
		reject(b"invalid_depfile_path", output, deps, "--report", deps)
		reject(b"depfile_write_failed", output, root / "absent/graph.d")
		reject(b"depfile_write_failed", output, sub)
		for name in ("bad\nname", "tab\tname", "trailing "):
			# Make cannot represent these names reliably in a target position.
			reject(b"invalid_depfile_name", name)
		for name in ("tab\tname", "trailing "):
			# The final prerequisite and its empty rule must agree on every byte.
			(root / name).write_text("; invalid Make name")
			main.write_text(f'&include "{name}"\n' + body)
			reject(b"invalid_depfile_name")
		main.write_text(body)
		# Renaming regular bitcode over a directory fails after publishing the rule.
		reject(b"output_publish_failed", sub, deps)
		# A logical name never participates in output collision checks or rollback.
		reject(b"output_publish_failed", sub, deps, "--dep-target", main)
		reject(b"invalid_depfile_name", output, deps, "--dep-target", "bad:target")
		reject(b"output_publish_failed", sub, root / "new.d")
		(root / "dangling").symlink_to("new.bc")
		reject(b"invalid_depfile_path", root / "new.bc", root / "dangling")
		base = ["build", main, "-o", output, "--depfile", deps, "--dep-target"]
		for args in (base, [*base, ""], [*base, "one", "--dep-target", "two"],
				["build", main, "-o", output, "--dep-target", "one"], ["check", main, "--dep-target", "one"]):
			# Usage diagnostics must identify the offending option before compilation.
			result = run(*args)
			if result.returncode != 2 or b"--dep-target" not in result.stderr.partition(b"\n")[0]:
				sys.exit(f"native_depfile: unexpected target diagnostic: {result}")
		for args in (["check", main, "--depfile", deps], ["build", main, "-o", output, "--depfile"],
				["build", main, "-o", output, "--depfile", deps, "--depfile", deps]):
			# Option errors precede all input and output activity.
			if run(*args).returncode != 2:
				# Only build with a single complete destination pair is supported.
				sys.exit(f"native_depfile: accepted invalid arguments: {args}")
