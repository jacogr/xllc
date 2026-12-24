# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check output planning and private workspaces through publication and rollback."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from checks.cli import usage_vectors
from runner_support import build, clang_args, llvm


def write_tool(path, script, *, mode):
	"""Install a test executable with the permissions required by its scenario."""
	path.write_text(script)
	path.chmod(mode)


def native_driver():
	"""Check output planning separately from actual verified bitcode publication."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="driver ") as folder:
		base = Path(folder).resolve()
		sub = base / "source.dir"
		sub.mkdir()
		source = sub / "answer.v1.xlls"
		good = b"define i32 @main() { ret i32 42 }\n"
		source.write_bytes(good)
		report = base / "report.json"
		missing = str(base / "missing clang")
		sdk = str(base / "host sdk")

		def run(*args, status=0, **env):
			"""Use a fresh report marker to distinguish usage errors from failed plans."""
			report.write_bytes(b"old")
			config = {**os.environ, "SDKROOT": sdk, **env}
			result = subprocess.run([driver, "build", "--report", report, *args], cwd=base,
				env=config, capture_output=True, timeout=15)
			if result.returncode != status or result.stdout or bool(result.stderr) != bool(status):
				# Both usage and stage diagnostics belong exclusively on stderr.
				sys.exit(f"native_driver: unexpected outcome: {result}")
			if status == 2:
				# Invalid options cannot authorize sidecar publication.
				if report.read_bytes() != b"old":
					# A stale report is preferable to overwriting an unvalidated path.
					sys.exit(f"native_driver: usage touched report: {args}")
				return result.stderr
			doc = json.loads(report.read_bytes())
			if doc["source"] != str(source) or doc["success"] != (status == 0):
				# Option order must not leak into source identification.
				sys.exit(f"native_driver: wrong source or success: {doc}")
			return doc

		def verified(path, *args):
			"""Check direct native bitcode compilation under the configured Clang."""
			doc = run(*args)
			tool, = doc["invocations"]
			if (doc["output"] != path or doc["emit"] != "bc" or doc["optimization"] != "O0"
					or tool["stage"] != "compile" or tool["exit_code"] or tool["stdin"] != "expanded_ir"
					or not (base / path).read_bytes().startswith((b"BC\xc0\xde", b"\xde\xc0\x17\x0b"))):
				# The direct path must record only the actual frontend invocation.
				sys.exit(f"native_driver: wrong direct route: {doc}")

		verified("answer.v1.bc", "--emit=bc", source, "--depfile", "module.d")
		if not (base / "module.d").read_bytes().startswith(b"answer.v1.bc: ") or (sub / "answer.v1.bc").exists():
			# The derived basename belongs in the command directory and in the Make target.
			sys.exit("native_driver: derived output or dependency target is misplaced")
		for line, output, args in usage_vectors("native_bitcode"):
			# Preserve the absolute input even when it follows explicit output options.
			if args.count("{source}") != 1:
				# Every vector must exercise the same valid input.
				sys.exit(f"native_driver: native_bitcode.tsv:{line}: expected one source")
			verified(output, *(source if arg == "{source}" else arg for arg in args))

		doc = run(source, status=1, CLANG=missing)
		if (doc["output"] != "answer.v1" or doc["emit"] != "exe" or doc["failed_stage"] != "compile"
				or [t["stage"] for t in doc["invocations"]] != ["compile"]
				or doc["diagnostics"][0]["data"]["executable"] != missing or (base / "answer.v1").exists()):
			# Default executable planning must stop before linking if Clang cannot run.
			sys.exit(f"native_driver: wrong default build: {doc}")
		for line, code, args in usage_vectors("native_driver"):
			# Invalid arguments take precedence over a nonexistent source.
			if code.encode() not in run("absent", *args, status=2):
				# Pin the correction to the rejected part of the command.
				sys.exit(f"native_driver: native_driver.tsv:{line}: expected {code} for {args}")

		(base / "answer.v1.bc").write_bytes(b"original")
		source.write_bytes(b"invalid IR\n")
		doc = run(source, "--emit=bc", status=1)
		tool, = doc["invocations"]
		if (tool["stage"] != "compile" or not tool["exit_code"] or doc["failed_stage"] != "compile"
				or (base / "answer.v1.bc").read_bytes() != b"original" or list(base.glob(".xllc-*"))):
			# A real failed tool must leave both the default output and directory intact.
			sys.exit(f"native_driver: failed publication: {doc}")
		source.write_bytes(good)
		(base / "link.bc").symlink_to(sub)
		doc = run(source, "-o", "link.bc", status=1)
		if doc["invocations"] or not (base / "link.bc").is_symlink():
			# Replacing a directory symlink could hide the input directory.
			sys.exit(f"native_driver: unsafe directory replacement: {doc}")
		source.write_text('&include "../answer.v1.bc"\n')
		(base / "answer.v1.bc").write_bytes(good)
		doc = run("--emit=bc", source, status=1)
		if (doc["diagnostics"][0]["code"] != "output_is_source" or doc["invocations"]
				or (base / "answer.v1.bc").read_bytes() != good):
			# Inference must not bypass the complete input inventory.
			sys.exit(f"native_driver: lost an included input: {doc}")


def native_workspace():
	"""Check private staging, concurrent retention, rollback and bounded cleanup."""
	driver = (build / "xllc").resolve()
	with tempfile.TemporaryDirectory(dir=build, prefix="workspace ") as folder:
		base = Path(folder).resolve()
		src = base / "source.xlls"
		outdir = base / "output dir"
		outdir.mkdir()
		output = outdir / "same.bc"
		deps = base / "same.d"
		report = base / "report.json"
		src.write_bytes(b'define i32 @main() { &ret 42 }\n; exact tail')
		expanded = subprocess.check_output([driver, "expand", src])
		args = [driver, "build", src, "-o", output]
		prefix = b"xllc: saved temporaries in "
		seen = set()

		def retained(stderr):
			"""Resolve the single announced path and verify private sibling ownership."""
			paths = [line[len(prefix):] for line in stderr.splitlines() if line.startswith(prefix)]
			if len(paths) != 1:
				# Every saved operation must identify exactly one directory.
				sys.exit(f"native_workspace: missing or duplicate notice: {stderr!r}")
			path = base / os.fsdecode(paths[0])
			if (path.parent != outdir or path in seen or not path.is_dir() or path.is_symlink()
					or path.stat().st_mode & 0o077):
				# Distinct requests may target the same output but never share scratch state.
				sys.exit(f"native_workspace: unsafe or reused workspace: {path}")
			seen.add(path)
			return path

		# Concurrent saves publish complete identical modules to one destination.
		children = [subprocess.Popen([*args, "--save-temps"], cwd=base,
			stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(6)]
		for child in children:
			# Check each child's own notice and exact expansion independently.
			stdout, stderr = child.communicate(timeout=30)
			path = retained(stderr)
			if (child.returncode or stdout or set(path.iterdir()) != {path / "expanded.ll", path / "build.json", path / "compile.stderr"}
					or (path / "expanded.ll").read_bytes() != expanded):
				# Each save keeps its own report and stderr without duplicating published bitcode.
				sys.exit(f"native_workspace: concurrent build failed: {stderr!r}")
		subprocess.run([llvm / "llvm-dis", output, "-o", os.devnull], check=True)

		def saved(*extra, status=0, target=output, **env):
			"""Compare explicit report paths with actual retained filesystem entries."""
			result = subprocess.run([driver, "build", "--save-temps", src, "-o", target, "--report", report, *extra],
				cwd=base, env={**os.environ, **env}, capture_output=True, timeout=20)
			if result.returncode != status or result.stdout:
				# Preserve both the tool diagnosis and workspace notice on failure.
				sys.exit(f"native_workspace: wrong outcome: {result}")
			path = retained(result.stderr)
			doc = json.loads(report.read_bytes())
			artifacts = {key: base / value for key, value in doc["artifacts"].items()}
			retained_files = {path / "build.json", *(base / item["stderr"] for item in doc["invocations"])}
			if (base / doc["workspace"] != path or doc["success"] != (status == 0)
					or (path / "build.json").read_bytes() != report.read_bytes()
					or any(not p.is_file() for p in artifacts.values())
					or set(path.iterdir()) != retained_files | {p for p in artifacts.values() if p.parent == path}):
				# Never advertise prospective files or consumed intermediate names.
				sys.exit(f"native_workspace: stale artifact paths: {doc}")
			return path, artifacts, doc

		path, artifacts, doc = saved("--depfile", deps)
		if (artifacts != {"expanded": path / "expanded.ll", "bitcode": output}
				or any(p.stat().st_mode & 0o077 for p in artifacts.values())
				or artifacts["expanded"].read_bytes() != expanded or [t["stage"] for t in doc["invocations"]] != ["compile"]
				or not deps.read_bytes() or b".xllc-" in deps.read_bytes()):
			# The final rename consumes compiled.bc and the Make rule names only public paths.
			sys.exit(f"native_workspace: wrong successful publication: {doc}")
		old = output.read_bytes()
		deps.write_bytes(b"old dependency rule")
		# An unwritable descriptor 2 must fail before either public name changes.
		output.write_bytes(b"prior bitcode")
		with src.open("rb") as stream:
			result = subprocess.run([*args, "--save-temps", "--report", report, "--depfile", deps],
				cwd=base, stdout=subprocess.PIPE, stderr=stream, timeout=20)
		doc = json.loads(report.read_bytes())
		path = base / doc["workspace"]
		if (result.returncode != 1 or result.stdout or doc["success"] or doc["failed_stage"] != "workspace"
				or doc["diagnostics"][0]["code"] != "workspace_notice_failed" or doc["invocations"]
				or doc["artifacts"] or path in seen or set(path.iterdir()) != {path / "build.json"} or output.read_bytes() != b"prior bitcode"
				or deps.read_bytes() != b"old dependency rule"):
			# The explicit report is the only available diagnostic channel.
			sys.exit(f"native_workspace: published despite failed notice: {doc}")
		seen.add(path)
		output.write_bytes(old)
		blocked = outdir / "blocked.bc"
		blocked.mkdir()
		path, artifacts, doc = saved("--depfile", deps, status=1, target=blocked)
		if (doc["failed_stage"] != "publish" or not blocked.is_dir() or deps.read_bytes() != b"old dependency rule"
				or artifacts["bitcode"] != path / "compiled.bc" or artifacts["bitcode"].read_bytes() != old):
			# Roll back the old rule and keep the verified bitcode for diagnosis.
			sys.exit(f"native_workspace: lost completed artifact: {doc}")

		real = shutil.which(clang_args()[0])
		tool = base / "clang"
		write_tool(tool, """#!/bin/sh
# Leave observable partial bytes before reporting the compiler failure.
cat >/dev/null
printf partial
printf 'staged then failed\\n' >&2
exit 1
""", mode=0o755)
		path, artifacts, doc = saved("--depfile", deps, status=1, CLANG=str(tool))
		if (doc["failed_stage"] != "compile" or artifacts["bitcode"] != path / "compiled.bc.partial"
				or artifacts["bitcode"].read_bytes() != b"partial" or artifacts["expanded"].read_bytes() != expanded
				or output.read_bytes() != old or deps.read_bytes() != b"old dependency rule"):
			# A tool error cannot promote partial output or disturb a prior pair.
			sys.exit(f"native_workspace: wrong partial state: {doc}")

		# Use an isolated output directory so the fake tool can identify its workspace.
		isolated = base / "isolated"
		isolated.mkdir()
		target = isolated / "answer.bc"
		target.write_bytes(b"prior")
		tool.write_text("""#!/bin/sh
set -eu
# Model an otherwise successful tool leaving an unowned nested entry.
for space in "$OUTDIR"/.xllc-*; do test -d "$space"; done
mkdir "$space/extra"
printf sentinel >"$space/extra/unknown"
exec "$REAL_CLANG" "$@"
""")
		result = subprocess.run([driver, "build", src, "-o", target, "--depfile", deps], cwd=base,
			env={**os.environ, "CLANG": str(tool), "REAL_CLANG": real, "OUTDIR": str(isolated)}, capture_output=True, timeout=20)
		left, = isolated.glob(".xllc-*")
		if (result.returncode != 1 or b"output_cleanup_failed" not in result.stderr or os.fsencode(left) not in result.stderr
				or target.read_bytes() != b"prior" or deps.read_bytes() != b"old dependency rule"
				or set(left.iterdir()) != {left / "extra"} or (left / "extra/unknown").read_bytes() != b"sentinel"):
			# Never recurse into foreign names, and fail before publication.
			sys.exit(f"native_workspace: unsafe cleanup: {result}")

		occupied = base / "occupied"
		occupied.mkdir()
		target = occupied / "answer.bc"
		target.write_bytes(b"prior")
		tool.write_text("""#!/bin/sh
set -eu
# An untracked file already occupies the planned complete name.
for space in "$OUTDIR"/.xllc-*; do test -d "$space"; done
printf sentinel >"$space/compiled.bc"
exec "$REAL_CLANG" "$@"
""")
		result = subprocess.run([driver, "build", src, "-o", target, "--depfile", deps], cwd=base,
			env={**os.environ, "CLANG": str(tool), "REAL_CLANG": real, "OUTDIR": str(occupied)}, capture_output=True, timeout=20)
		left, = occupied.glob(".xllc-*")
		if (result.returncode != 1 or b"output_publish_failed" not in result.stderr or os.fsencode(left) not in result.stderr
				or target.read_bytes() != b"prior" or deps.read_bytes() != b"old dependency rule"
				or set(left.iterdir()) != {left / "compiled.bc"} or (left / "compiled.bc").read_bytes() != b"sentinel"):
			# Promotion may only claim an absent name, even if the spelling is predictable.
			sys.exit(f"native_workspace: replaced unexpected entry: {result}")

		src.write_bytes(b'define i32 @main() { &ret ~missing }\n')
		path, artifacts, doc = saved(status=1)
		if artifacts or doc["invocations"] or doc["failed_stage"] != "expand":
			# A partial module must never become expanded.ll.
			sys.exit(f"native_workspace: partial expansion escaped: {doc}")
		src.rename(base / "away")
		path, artifacts, doc = saved(status=1)
		if artifacts or doc["invocations"] or doc["failed_stage"] != "load" or output.read_bytes() != old:
			# A retained directory is useful even before the first tool runs.
			sys.exit(f"native_workspace: unexpected early failure: {doc}")
		for bad in ([*args, "--save-temps", "--save-temps"], [driver, "check", src, "--save-temps"]):
			# Neither invalid form may create another workspace.
			if subprocess.run(bad, capture_output=True).returncode != 2 or set(outdir.glob(".xllc-*")) != seen:
				# Usage validation must precede all filesystem activity.
				sys.exit(f"native_workspace: accepted invalid retention: {bad}")
