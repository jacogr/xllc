# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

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

from discovery_tests import runner_discovery
from document_tests import runner_documents
from job_tests import runner_jobs, runner_schedule
from range_tests import runner_ranges
from driver_tests import (
	native_build, native_codegen, native_forward, native_link, native_optimized,
	native_saved_reports,
)
from checks import assets, bootstrap_generics, bootstrap_modules, bootstrap_symbols, inspection, language, results
from checks import bindings, callbacks, control_flow, expansion, field_lowering, host, inspection_json, modules, targets, type_checks, verification
from checks.bindings import native_binding_metadata
from checks.catalogue import native_catalogue_link, native_catalogue_report
from checks.cli import usage_vectors
from runner_support import (
	bootstrap, bootstrap_api, build, compiler, development_paths, fingerprint, inspect_json, llvm,
	project_headers, report, run_example, selected, source_build, unique,
)
from runner import Config
from runner.schedule import run_selected, workers
from runner.operations import Operations, binding_args
from runner.plan import groups, plan, prepare, resolve
from runner_tests import runner_context, runner_operations, runner_process
from reproduction import compiler_root, native_fixpoint as verify_fixpoint, native_reproduction


def plain(job):
	"""Build with the selected compiler and run the unoptimized bitcode."""
	ops = Operations(job, job.group.case("plain"))
	program = ops.compile_bc("run/plain.xlls", Path("plain.bc"))
	ops.execute(program, status=42)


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
		verified("named.o", "-o", "named.o", "-O0", source, "--emit", "bc")
		verified("result.custom", source, "--emit=bc", "-o", "result.custom")
		verified("literal.bc", "-O0", source, "-o", "literal.bc")
		verified("--stats", source, "-o", "--stats", "--emit=bc")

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

		real = shutil.which(os.environ.get("CLANG") or str(llvm / "clang"))
		tool = base / "clang"
		tool.write_text("""#!/bin/sh
# Leave observable partial bytes before reporting the compiler failure.
cat >/dev/null
printf partial
printf 'staged then failed\\n' >&2
exit 1
""")
		tool.chmod(0o755)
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


def native_fixpoint(job):
	"""Queue status output for the coordinator while retaining published evidence."""
	verify_fixpoint(emit=job.messages.append)


def native_development_graph(job):
	"""Check compiler selection, incremental reuse and dependency invalidation."""
	_development(job, recovery=False)


def native_development_recovery(job):
	"""Check bootstrap prerequisites and recover from tool and source failures."""
	_development(job, recovery=True)


def _development(job, *, recovery):
	"""Keep the entire Make history of each sequence in its own retained tree."""
	root = job.group.work.resolve() / "development tree"
	root.mkdir()
	config = job.group.config
	source, alternate, alias_include = development_paths(config)
	args, env = source_build(root, source=source, environ=config.env)
	# Use the actual runner and only the inputs needed for these filtered builds.
	(root / "tests/run").mkdir(parents=True)
	# The runner imports subsystem modules before applying the test filter.
	for package in ("tests/runner", "tests/checks"):
		# Include registered procedures but leave fixture validators undiscovered.
		shutil.copytree(package, root / package, ignore=shutil.ignore_patterns("__pycache__"))
	for path in ("tests/run.py", "tests/reproduction.py", *Path("tests").glob("*_tests.py"),
			"tests/runner_support.py", "tests/run/plain.xlls"):
		# No prebuilt compiler or fixture output is copied.
		shutil.copyfile(path, root / path)
	# Keep the nested default independent of the outer test filter and compiler.
	for key in ("MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEOVERRIDES", "JOBS", "XLLC_TEST_TIMING", "COMPILER", "TEST", "LIST", "PLAN", "KEEP"):
		# The fixture supplies command-line settings explicitly below.
		env.pop(key, None)

	def make(*targets):
		"""Run from the isolated source tree and keep build failures actionable."""
		result = subprocess.run([*args, *targets], cwd=root, env=env, capture_output=True, timeout=120)
		if result.returncode:
			# Preserve Make and tool diagnostics in the enclosing harness.
			sys.exit(f"native_development: {result}")
		return result.stdout

	driver = root / "build/xllc"
	trace = root / "python.args"
	catalogue = Path(env["BINDINGS_DIR"])
	registry = bootstrap_api().BindingRegistry(None)
	registry.discover(str(catalogue))
	errno_header = registry.headers[b"errno.h"]
	expected = ["bootstrap/xllc.py", "build", str(source), "-I", str(catalogue), "-o", "build/stage-1/xllc.bc"]
	intermediate = root / "build/stage-1/xllc"
	stage2 = root / "build/stage-2/xllc"
	settings = root / "build/settings"

	def probe_name(stem):
		"""Reserve a fixture spelling independent of both filenames and registered keys."""
		name = stem
		index = 0
		while os.path.lexists(catalogue / (name + ".xlls")) or (name + ".h").encode() in registry.headers:
			# A renamed provider or an unrelated alias can occupy either spelling.
			index += 1
			name = f"{stem}_{index}"
		return name

	# Bootstrap-only filters need Clang for bitcode but must never invoke a linker.
	compile_only = root / "compile only"
	compile_only.write_text("""#!/bin/sh
case " $* " in
	*" -emit-llvm "*) exec "$BOOTSTRAP_CLANG" "$@" ;;
	*) exit 42 ;;
esac
""")
	compile_only.chmod(0o755)
	env["BOOTSTRAP_CLANG"] = env.get("CLANG") or str(llvm / "clang")

	def selection():
		"""Exercise clean selector probes and the nested native Make invocation."""
		# Listing and misses must work without creating even an empty output tree.
		listed = make("test", "TEST=plain", "LIST=1", "MAKE=false")
		missed = subprocess.run([*args, "test", "TEST=plain no-match", "MAKE=false"],
			cwd=root, env=env, capture_output=True, timeout=15)
		if (b"plain" not in listed.splitlines() or not missed.returncode or
				b"No tests matched" not in missed.stderr or driver.parent.exists()):
			sys.exit("native_development: selection performed work or accepted a missing group")
		for stage in ("build/xllc", "./build/stage-1/xllc", str(root / "build/stage-2/xllc")):
			# Local intermediate paths share the final executable's Make owner.
			planned = make("test", "TEST=plain", "PLAN=1", "COMPILER=" + stage, "MAKE=false")
			if b"plain\tbuild/xllc" not in planned.splitlines() or driver.parent.exists():
				sys.exit(f"native_development: wrong local stage plan for {stage}")
		# An external executable with spaces must not trigger native preparation.
		external = root / "external compiler"
		external.symlink_to(root / "bootstrap/xllc.py")
		make("test", "TEST=plain", "COMPILER=" + str(external), "MAKE=false")
		make("test", "TEST=plain", "COMPILER=bootstrap/xllc.py", "CLANG=" + str(compile_only), "MAKE=false")
		if driver.exists():
			# An explicit bootstrap run must not require a linked compiler.
			sys.exit("native_development: bootstrap selection built the native driver")
		make("clean")
		# Trace the runner's selected Make, including a parallel outer invocation.
		probe = root / "nested make"
		probe.write_text("""#!/bin/sh
# Nested preparation must not inherit the runner's worker budget.
test -z "$JOBS" || exit 35
printf '%s\\n' "$@" >> make.args
exec make "$@"
""")
		probe.chmod(0o755)
		native = subprocess.run([*args, "-j4", "test", "JOBS=2", "TEST=native_cli", "COMPILER=absent",
			"MAKE=" + str(probe)], cwd=root, env=env, capture_output=True, timeout=120)
		if (native.returncode or b"jobserver" in native.stderr or b"PASS native_cli" not in native.stdout
				or (root / "make.args").read_text().splitlines().count("build/xllc") != 1):
			# A native-only check must never invoke the selected external compiler.
			sys.exit(f"native_development: nested native preparation failed: {native.stderr[-512:]!r}")
		make("clean")

	def filters(*groups):
		"""Start and finish every bootstrap-only filter without a build directory."""
		(root / "tests/native").mkdir()
		for group in groups:
			# Each isolated filter needs only its own assets and no native compiler.
			path = Path("tests/native") / (group + ".xlls")
			shutil.copyfile(path, root / path)
			make("test", "TEST=" + group, "COMPILER=bootstrap/xllc.py", "CLANG=" + str(compile_only))
			version_needed = group in ("native_module", "native_resolve")
			if (driver.exists() or (root / "build/bindings.xlls").exists() or
					(root / "build/version.txt").exists() != version_needed):
				# A prior filter must never supply a missing prerequisite.
				sys.exit(f"native_development: wrong bootstrap prerequisites for {group}")
			make("clean")

	def cold():
		"""Start each sequence from an independently verified three-generation build."""
		# Both roots already exist before the first build, so only selection can invalidate it.
		shutil.copyfile(root / source, root / alternate)
		trace.write_text("")
		# A fresh source tree cannot depend on an existing driver or a selected test compiler.
		if (root / "build").exists():
			sys.exit("native_development: expected a clean source tree")
		# Both native stages must select their provider independently of the caller.
		make("-j4", "build", "build/stage-1/xllc", "build/stage-2/xllc.bc", "COMPILER=build/absent")
		if trace.read_text().splitlines() != expected:
			# Only A may be built through Python.
			sys.exit("native_development: unexpected bootstrap translation")
		make("verify")
		versions(env["XLLC_BUILD_VERSION"])

	def query(status, *options):
		"""Check freshness without changing any generated files, including on failure."""
		def snapshot():
			"""Detect replacements even if file sizes are unchanged."""
			return {path: path.stat().st_mtime_ns for path in (root / "build").rglob("*")}
		before = snapshot()
		probe = subprocess.run([*args, "-q", *options], cwd=root, env=env, capture_output=True, timeout=15)
		if probe.returncode != status or snapshot() != before:
			# A stale result must leave the entire repair for the next build.
			sys.exit(f"native_development: expected read-only query status {status}: {probe}")

	def rebuild(*options):
		"""Require a single bootstrap translation followed by a matching final pair."""
		trace.write_text("")
		make(*options)
		if trace.read_text().splitlines() != expected:
			# Partial recovery can reuse a generation from an incompatible toolchain.
			sys.exit(f"native_development: expected one full rebuild for {options}")
		make("verify")

	def versions(expected):
		"""Require complete bitcode and a working executable for every generation."""
		for binary in (intermediate, stage2, driver):
			# Every compiler must carry the archive version outside the source tree.
			result = subprocess.run([binary, "--version"], cwd=job.group.work, env=env,
				capture_output=True, timeout=15)
			if (not binary.with_suffix(".bc").stat().st_size or result.returncode or result.stderr
					or result.stdout != f"xllc 0.0.{expected}\n".encode()):
				sys.exit(f"native_development: invalid generation {binary}: {result}")

	def dependencies(graph, target):
		"""Check the real prerequisite list against its escaped fallback rules."""
		rule, *fallbacks = graph.read_bytes().splitlines()
		paths = [line.removesuffix(b":") for line in fallbacks]
		# The compiler root is the only dependency with no empty fallback.
		suffix = b" " + b" ".join(paths)
		if not paths or not rule.startswith(target + b": ") or not rule.endswith(suffix):
			# A missing real prerequisite would let header edits go unnoticed.
			sys.exit(f"native_development: inconsistent prerequisites in {graph}")
		return rule.removeprefix(target + b": ").removesuffix(suffix), sorted(paths)

	def check_graph():
		"""Keep the no-op, missing outputs and graph mutations on a single build history."""
		native_deps = root / "build/xllc.d"
		artifacts = (intermediate.with_suffix(".bc"), intermediate, stage2.with_suffix(".bc"),
			stage2, driver.with_suffix(".bc"), driver, root / "build/version.txt",
			settings, native_deps)
		# A clean build needs only the version asset alongside the explicit binding tree.
		for name in ("bindings.xlls", "bindings.skips", "bindings"):
			if (root / "build" / name).exists():
				# Reject regenerated files even if they do not occur in the graph.
				sys.exit(f"native_development: unexpected generated build/{name}")
		# An old checkout may leave an invalid generated table behind. Ignore it even on rebuild.
		stale = root / "build/bindings.xlls"
		stale.write_text("invalid IR\n")
		query(0)
		# A mismatch must fail verification without rebuilding the changed stage.
		stage2.with_suffix(".bc").write_bytes(b"mismatch")
		failed = subprocess.run([*args, "verify"], cwd=root, env=env, capture_output=True, timeout=15)
		if not failed.returncode or stage2.with_suffix(".bc").read_bytes() != b"mismatch":
			# Verification must leave the evidence available for inspection.
			sys.exit("native_development: verification hid a bitcode mismatch")
		# Independent Clang compilation must detect a mismatch before executing the fixture suite.
		failed = subprocess.run([*args, "test", "TEST=native_reproduction", "COMPILER=bootstrap/xllc.py"],
			cwd=root, env=env, capture_output=True, timeout=120)
		if (not failed.returncode or b"external.bc and build/stage-2/xllc.bc first differ" not in failed.stderr
				or stage2.with_suffix(".bc").read_bytes() != b"mismatch"):
			sys.exit(f"native_development: missed independent Clang mismatch: {failed}")
		stage2.with_suffix(".bc").unlink()
		query(1)
		rebuild("build/stage-2/xllc.bc")
		if stale.read_text() != "invalid IR\n" or b"/build/bindings." in native_deps.read_bytes():
			# The rebuild must neither replace the table nor track it as a prerequisite.
			sys.exit("native_development: stale table affected the compiler build")
		stale.unlink()
		before = [path.stat().st_mtime_ns for path in artifacts]
		make()
		if before != [path.stat().st_mtime_ns for path in artifacts]:
			# Identical sources and settings must reuse all three generations.
			sys.exit("native_development: unchanged invocation rebuilt the compiler")
		# Query mode must see a clean build without touching a settings stamp.
		query(0, "STATS=1")
		make("test", "TEST=plain")
		if trace.read_text().splitlines().count("bootstrap/xllc.py") != 1 or before != [path.stat().st_mtime_ns for path in artifacts]:
			# The shared fixture must reuse the whole chain regardless of runner arguments.
			sys.exit("native_development: shared test reran the translator")
		# A different host, architecture, checkout or truncated record cannot authorize this graph.
		current = settings.read_text()
		graph = native_deps.read_bytes()
		native_deps.write_text("$(error loaded a foreign dependency graph)\n")
		for field in ("host", "arch", "checkout", "bootstrap", "native"):
			# Poisoned graph contents make accidental inclusion visible even on stale builds.
			settings.write_text(current.replace(field + "=", field + "=other-", 1))
			query(1)
		settings.write_text(current.rstrip())
		query(1)
		settings.write_text(current)
		native_deps.write_bytes(graph)
		# Missing intermediates and a lost graph both require a complete retry.
		for missing in (intermediate, native_deps):
			missing.unlink()
			query(1)
			rebuild()
			query(0)

		python_deps = root / "build/parity.d"

		# Keep one end-to-end CLI depfile as a byte-exact check on the inventory probe.
		translation = subprocess.run([sys.executable, "bootstrap/xllc.py", "build", source,
			"-I", str(catalogue), "-o", "build/parity.bc", "--depfile", python_deps], cwd=root, env=env, capture_output=True, timeout=120)
		if translation.returncode:
			# Report the isolated translator's output through the coordinator.
			sys.exit(f"native_development: {translation}")
		# Keep the fixture private to this worker without touching argv or the module registry.
		from importlib.util import module_from_spec, spec_from_file_location
		spec = spec_from_file_location("development_bootstrap", root / bootstrap)
		stage = module_from_spec(spec)
		spec.loader.exec_module(stage)

		def parity(*, baseline=False):
			"""Rediscover the isolated bootstrap graph without reassembling unused bitcode."""
			paths = {}
			stage.read_module(root / source, paths, registrations=[str(catalogue)])
			rule = stage.make_rule("build/parity.bc", paths)
			if baseline:
				# Check the CLI output before any later edit replaces it.
				if python_deps.read_bytes() != rule:
					# A different root spelling or provider would invalidate subsequent comparisons.
					sys.exit("native_development: bootstrap probe differs from CLI depfile")
			else:
				# Each changed tree supplies fresh paths, including missing fallbacks and aliases.
				python_deps.write_bytes(rule)
			# Import discovery order differs, so compare complete escaped fallback rules.
			python_files = dependencies(python_deps, b"build/parity.bc")
			native_files = dependencies(native_deps, b"build/xllc")
			if python_files != native_files:
				# Both disk translations must track the same files.
				sys.exit("native_development: compiler dependency inventories differ")
			# Both graphs must depend on the actual registered file.
			if stage.make_word(str(errno_header)).encode() not in native_files[1]:
				sys.exit("native_development: missing disk dependency for errno.h")

		parity(baseline=True)
		# Membership changes must invalidate the build even at the previous timestamp.
		name = probe_name("new")
		added = catalogue / (name + ".xlls")
		prerequisite = stage.make_word(str(added)).encode()
		# Never overwrite an existing provider or follow a copied symlink.
		with added.open("x") as stream:
			stream.write(f"&binding c <{name}.h>\ndeclare void @added()\n")
		stamp = driver.stat().st_mtime_ns
		os.utime(added, ns=(stamp, stamp))
		query(1)
		rebuild()
		parity()
		for graph in (python_deps, native_deps):
			# Both translators track the candidate even before its first import.
			if prerequisite not in graph.read_bytes():
				sys.exit(f"native_development: missing candidate in {graph}")
		added.unlink()
		rebuild()
		parity()
		query(0)
		if prerequisite in python_deps.read_bytes() + native_deps.read_bytes():
			# Depfile fallback rules must allow retirement of the missing input.
			sys.exit("native_development: deleted header remained in dependency graph")

		# Adding and then removing unrelated files must leave both generations current.
		unrelated = root / "src/unrelated.xlls"
		unrelated.write_text("invalid IR\n")
		make("-q", "-W", str(unrelated))
		unrelated.unlink()
		# A maintained header edit must invalidate the build even without an asset change.
		probe = subprocess.run([*args, "-q", "-W", str(errno_header)], cwd=root, env=env, capture_output=True, timeout=15)
		if probe.returncode != 1:
			# Make must see the real prerequisite as well as its fallback rule.
			sys.exit("native_development: ignored maintained header edit")
		# Adding a real include outside src invalidates both graphs through the root.
		external = root / "external #$.ll"
		external.write_text("; dependency\n")
		alias = root / "alias.ll"
		alias.symlink_to(external.name)
		selected = root / source
		original = selected.read_bytes()
		selected.write_bytes(original + f'\n&include "{alias_include}"\n'.encode())
		rebuild("-W", str(source))
		parity()
		for graph in (python_deps, native_deps):
			# A matching escaped byte sequence alone cannot prove Make tracked the file.
			if b"external\\ \\#$$.ll" not in graph.read_bytes() or b"/alias.ll" not in graph.read_bytes():
				# A directory scan would never observe this external file.
				sys.exit(f"native_development: missing external input in {graph}")
		trace.write_text("")
		external.write_text("; updated\n")
		make("-W", str(external))
		if trace.read_text().splitlines() != expected:
			# The external dependency must invalidate the Python translation too.
			sys.exit("native_development: ignored external edit")
		selected.write_bytes(original)
		alias.unlink()
		external.unlink()
		rebuild()
		parity()
		query(0)
		if b"external\\ \\#$$.ll" in python_deps.read_bytes() + native_deps.read_bytes():
			# Fallback rules permit rebuilding after a simultaneous include and file removal.
			sys.exit("native_development: retained deleted external input")
		# Replacing the actual translator must invalidate A without editing source files.
		probe = subprocess.run([*args, "-q", "-W", str(root / "python3")], cwd=root, env=env, capture_output=True, timeout=15)
		if probe.returncode != 1:
			# The fixture puts its instrumented Python executable first on PATH.
			sys.exit("native_development: missing interpreter prerequisite")

	def check_recovery(headers):
		"""Prove the linker change alone invalidates a current default build before failing it."""
		query(0)
		# Fail only the final link after writing a partial executable and a fresh graph.
		linker = root / "linker"
		linker.write_text("""#!/bin/sh
case "$FAIL_FINAL $* " in
	1*" build/xllc.bc "*)
		# A partial output must never replace the shipping executable.
		for last do :; done
		echo partial > "$last"
		echo deliberate-final-failure >&2
		exit 42 ;;
esac
exec "$REAL_CLANG" "$@"
""")
		linker.chmod(0o755)
		env["REAL_CLANG"] = env.get("CLANG", "clang")
		# Switch linkers on an otherwise current tree and check the new identity is reusable.
		switched = "CLANG=./linker"
		query(1, switched)
		rebuild(switched)
		query(0, switched)
		query(1)
		# A failed rebuild must invalidate the last successful shipping comparison.
		record = root / "build/fixpoint/record.json"
		record.parent.mkdir()
		record.write_text('{"previous": true}\n')
		previous = driver.read_bytes()
		names = set(driver.parent.iterdir())
		failed = subprocess.run([*args, switched, "-W", "Makefile"], cwd=root,
			env={**env, "FAIL_FINAL": "1"}, capture_output=True, timeout=120)
		if (not failed.returncode or driver.read_bytes() != previous or settings.exists() or record.exists()
				or set(driver.parent.iterdir()) != names - {settings} or b"deliberate-final-failure" not in failed.stderr):
			# Both temporary siblings must be removed after the failed link.
			sys.exit(f"native_development: unsafe final link failure: {failed}")
		query(1, switched)
		rebuild(switched)
		rebuild()
		# A fresh source timestamp must invalidate both stages without relying on sleeps.
		prior = driver.stat().st_mtime_ns
		trace.write_text("")
		make("-W", str(root / "src/lib/str.xlls"))
		if trace.read_text().splitlines() != expected or driver.stat().st_mtime_ns == prior:
			# Rebuilding only A would leave the routine compiler stale.
			sys.exit("native_development: source change did not reach the final compiler")
		# An empty fallback lets the translator diagnose a still-required missing input.
		dependency = root / "src/lib/str.xlls"
		saved = root / "str.xlls"
		dependency.rename(saved)
		failed = subprocess.run(args, cwd=root, env=env, capture_output=True, timeout=120)
		if not failed.returncode or b"str.xlls" not in failed.stderr:
			# A stale executable cannot substitute for compiling the reduced source tree.
			sys.exit(f"native_development: missed removed include: {failed}")
		# Restore the original mtime and require recovery before changing the root.
		saved.rename(dependency)
		trace.write_text("")
		make()
		if trace.read_text().splitlines() != expected:
			# Invalidating settings before the failed translation guarantees a retry.
			sys.exit("native_development: skipped recovery after restoring an include")
		# Changing the selected root must also invalidate otherwise current artifacts.
		trace.write_text("")
		switch = f"XLLC_ROOT={alternate}"
		probe = subprocess.run([*args, "-q", switch], cwd=root, env=env, capture_output=True, timeout=15)
		if probe.returncode != 1:
			# Configuration changes must be visible before any timestamp update.
			sys.exit("native_development: changed root should require a rebuild")
		# A relative alias must retain one provider. Discovery skips the nested directory link.
		probe_tree = root / "probe headers"
		probe_tree.mkdir()
		probe_key = probe_name("build_probe") + ".h"
		(probe_tree / "probe.xlls").write_text(f"&binding c <{probe_key}>\ndeclare void @build_probe()\n")
		(probe_tree / "alias.xlls").symlink_to("probe.xlls")
		(probe_tree / ".hidden").mkdir()
		shutil.copyfile(probe_tree / "probe.xlls", probe_tree / ".hidden/duplicate.xlls")
		(probe_tree / "nested").symlink_to(".hidden")
		# Copy both trees the same way, keeping the probe separate from arbitrary provider names.
		selected = Path(config.binding_args[1])
		for folder, name in ((selected, "catalogue"), (probe_tree, "probe")):
			# Dereferencing would duplicate the file and recurse through the directory link.
			shutil.copytree(folder, headers / name, symlinks=True)
		option = f"BINDINGS_DIR={headers}"
		# Directory selection alone must invalidate an otherwise current build.
		query(1, option)
		# A flat key keeps the missing leaf visible to strict path resolution.
		provider = headers / "probe/probe.xlls"
		alias = headers / "probe/alias.xlls"
		with (root / alternate).open("a") as stream:
			stream.write(f"\n&import <{probe_key}> {{ @build_probe }}\n")
		# Build all three generations from source against the relocated catalogue.
		make("clean")
		if (root / "build").exists():
			# No prebuilt stage may supply this translation.
			sys.exit("native_development: expected clean relocated build")
		make(switch, option)
		make("verify")
		query(0, switch, option)
		query(1, switch)
		if trace.read_text().splitlines() != [*expected[:2], str(alternate), "-I", str(headers), *expected[5:]]:
			# Source discovery alone cannot track a root or catalogue selection change.
			sys.exit("native_development: ignored the selected host root or binding tree")
		# Match whole escaped prerequisites, including spaces in the relocated path.
		word = bootstrap_api().make_word
		_, graph = dependencies(root / "build/xllc.d", b"build/xllc")
		if (option not in settings.read_text().splitlines() or word(str(provider)).encode() not in graph
				or word(str(alias)).encode() not in graph or not alias.samefile(provider)
				or word(str(errno_header)).encode() in graph):
			# Only the selected tree may supply binding dependencies.
			sys.exit("native_development: incorrect selected binding prerequisites")
		# Run the shipping fixpoint against these binaries and the same external inputs.
		for name in ("control", "include", "storage"):
			# Keep the nested fixture independent of the checkout's test outputs.
			shutil.copyfile(f"tests/run/{name}.xlls", root / f"tests/run/{name}.xlls")
		shutil.copytree("tests/fixtures/include", root / "tests/fixtures/include")
		# The execution probes need lli only after the Clang-only builds have finished.
		(Path(env["LLVM_BIN"]) / "lli").symlink_to(config.tools["lli"])
		# Invoke the helper directly. This source-only tree has no fixture discovery tables.
		result = subprocess.run([sys.executable, "-B", "-c", "from reproduction import native_fixpoint; native_fixpoint()"],
			cwd=root, env={**env, "PYTHONPATH": "tests", "XLLC_ROOT": str(alternate), "BINDINGS_DIR": str(headers)},
			capture_output=True, timeout=120)
		if result.returncode:
			# Preserve the failing generation and command in the outer diagnostic.
			sys.exit(f"native_development: relocated fixpoint failed: {result.stderr!r}")
		evidence = json.loads((root / "build/fixpoint/record.json").read_text())["bindings"]
		paths = evidence["headers"]
		if (evidence["directory"] != str(headers) or paths.get(probe_key) != str(provider)
				or any(not Path(path).is_relative_to(headers) or word(path).encode() not in graph
					for path in paths.values())):
			# An embedded or checkout provider must not satisfy the relocated build.
			sys.exit(f"native_development: unexpected relocated inputs: {evidence}")
		# Remove both spellings together so the key has no registration.
		saved = headers.parent / "saved probe"
		provider.parent.rename(saved)
		query(1, switch, option)
		failed = subprocess.run([*args, switch, option], cwd=root, env=env, capture_output=True, timeout=120)
		if not failed.returncode or b"unknown_header" not in failed.stderr or f"<{probe_key}>".encode() not in failed.stderr or settings.exists():
			# Missing registrations must reach the translator and invalidate the completion record.
			sys.exit(f"native_development: ignored missing binding: {failed}")
		saved.rename(provider.parent)
		query(1, switch, option)
		# Restore a complete build and then check the version override independently.
		make("build", switch, option)
		query(0, switch, option)
		version = root / "build/version.txt"
		updated = "240229.2359-012abcd"
		make("build", switch, option, "XLLC_BUILD_VERSION=" + updated)
		versions(updated)
		for invalid in ("230229.1200-012abcd", "240229.2400-012abcd", "bad"):
			# Refuse invalid metadata without replacing the last good asset.
			result = subprocess.run([*args, "build/version.txt", "XLLC_BUILD_VERSION=" + invalid],
				cwd=root, env=env, capture_output=True, timeout=15)
			if not result.returncode or version.read_text() != updated + "\n":
				# Failed validation must leave the previous version intact.
				sys.exit(f"native_development: invalid override published: {invalid}")

	if recovery:
		# Pair the longer resolver filter with the shorter recovery history.
		filters("native_external_views", "native_module", "native_resolve")
		# All three translations must work with a tool directory containing only Clang.
		tools = root / "clang only"
		tools.mkdir()
		(tools / "clang").symlink_to(shutil.which(env["BOOTSTRAP_CLANG"]))
		env["LLVM_BIN"] = str(tools)
		env["CLANG"] = str(tools / "clang")
		cold()
		# Keep the selected catalogue outside both the checkout and the isolated source tree.
		with tempfile.TemporaryDirectory(prefix="xllc bindings ") as folder:
			check_recovery(Path(folder).resolve() / "selected headers")
	else:
		# The selector probes and the two candidate filters each clean their own outputs.
		selection()
		filters("native_candidates", "native_visibility")
		cold()
		check_graph()


def benchmark_helpers():
	"""Check benchmark accounting without running performance workloads in CI."""
	from bench import fingerprint, instructions, inventory, medians

	ir = build / "benchmark-counts.ll"
	ir.write_bytes(b'''; Ignore these spellings: load i32, store i64 and alloca i1
declare ptr @memcpy(ptr, ptr, i64)
@text = constant [4 x i8] c"load"
%a = alloca i32, align 4
%b = alloca [3 x i32], i64 2
%c = alloca { i32, i64 }, i64 %count, align 8
%value = load volatile i32, ptr %a
store i32 %value, ptr %a
%copy = call ptr @memcpy(ptr %b, ptr %c, i64 4)
tail call void @llvm.memmove.p0.p0.i64(ptr %b, ptr %a, i64 4, i1 false)
''')
	if instructions(ir) != dict(fixed_allocas=2, dynamic_allocas=1, copies=2, loads=1, stores=1):
		# Delimiters in aggregate types and comments must not create spurious counts.
		sys.exit("benchmark_helpers: incorrect IR classification")
	if fingerprint(b"a") != "af63dc4c8601ec8c":
		# Cross-check the independent reader against a known FNV-1a value.
		sys.exit("benchmark_helpers: wrong fingerprint")
	if medians([{"phase": {"ns": n}} for n in (10, 0, 4, 2)]) != {"phase": {"ns": 3}}:
		# Zero is measured, and the even median averages both central observations.
		sys.exit("benchmark_helpers: wrong median")
	for action, args in ((medians, [{"load": 0}, {}]),
			(inventory, {"version": 2, "success": True, "sources_complete": False, "inputs": []})):
		# Missing phases and incomplete inputs both invalidate a comparison.
		try:
			action(args)
		except ValueError:
			# Only an explicit refusal prevents a misleading result record.
			continue
		sys.exit(f"benchmark_helpers: accepted incomplete {action.__name__}")


def registered():
	"""Keep selector order and build requirements together during migration."""
	return (
		*groups(runner_context, runner_discovery, runner_documents, runner_ranges),
		*groups(runner_process, context=True),
		# Scheduler self-tests start their own pools and need the entire worker budget.
		*groups(runner_schedule, context=True, barrier=True),
		*groups(runner_operations, native=True, context=True),
		*groups(runner_jobs, native=True, context=True, barrier=True),
		*groups(benchmark_helpers),
		*groups(plain, shared=True, context=True),
		*bootstrap_modules.registered(),
		*bootstrap_generics.registered(),
		*language.registered(),
		*bootstrap_symbols.registered(),
		*bindings.registered(),
		*targets.registered(),
		*verification.registered(),
		*assets.registered(),
		*groups(
			native_driver, native_workspace, native_optimized,
			native_codegen, native_link, native_catalogue_link, native_catalogue_report, native=True
		),
		*groups(native_forward, native_saved_reports, native_build, native=True),
		*host.registered(),
		*modules.registered(),
		*inspection.registered(),
		*callbacks.registered(),
		*inspection_json.registered(),
		*expansion.registered(),
		*field_lowering.registered(),
		*control_flow.registered(),
		*results.registered(),
		*type_checks.registered(),
		*groups(native_binding_metadata, native=True),
		# Both source builds edit and rebuild only their private copies.
		*groups(native_development_graph, native_development_recovery, context=True, isolated=True),
		*groups(native_fixpoint, native=True, context=True, parallel=True),
		# Reproduction reads the prepared stages and alone writes build/reproduction.
		*groups(native_reproduction, native=True, isolated=True),
	)


def main():
	"""Plan once, then prepare the selected groups before any work starts."""
	config = Config(Path.cwd())
	selected = plan(config, registered(), config.env.get("TEST", ""))
	listing = config.env.get("LIST")
	show_targets = config.env.get("PLAN") == "1"
	if listing in ("1", "cases") or show_targets:
		# Keep group listings stable and expose individual selectors on request.
		for spec in selected:
			names = spec.requested or (spec.members if listing == "cases" else ())
			for name in names or (spec.name,):
				print(name, *(spec.targets if show_targets else ()), sep="\t")
		return
	selected = tuple(resolve(selected))
	count = workers(config)
	prepare(config, selected)
	build.mkdir(exist_ok=True)
	if not run_selected(config, selected, count):
		# Report every independent result before failing the invocation.
		sys.exit(1)


if __name__ == "__main__":
	# Only command-line invocation should create artifacts.
	main()
