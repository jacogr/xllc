# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Measure the verified shipping compiler on one fixed, linkable input."""

import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
from statistics import median
import subprocess
import sys
import tempfile
import time


compiler_root = Path(os.environ.get("XLLC_ROOT", "stage-2/xllc.xlls"))
library = os.environ.get("LIB_DIR", "vendor/xllc-lib/lib")
llvm_bindings = os.environ.get("LLVM_BINDINGS_DIR", "vendor/xllc-bindings/bindings/llvm")
binding_args = ("-I", os.environ.get("BINDINGS_DIR", "vendor/xllc-bindings/bindings/libc"), "-I", f"lib={library}",
	"-I", f"llvm={llvm_bindings}")


# Keep generation identities independent of the shared executable basename.
generations = {"stage-1": Path("build/stage-1/xllc"), "stage-2": Path("build/stage-2/xllc"),
	"final": Path("build/xllc")}


def fingerprint(data):
	"""Compute FNV-1a over the original binary contents, including zero bytes."""
	value = 14695981039346656037
	for byte in data:
		# Wrap at the same width as the native unsigned multiply.
		value = ((value ^ byte) * 1099511628211) & ((1 << 64) - 1)
	return f"{value:016x}"


def digest(path):
	"""Identify the exact bytes even in a dirty checkout or source archive."""
	return hashlib.sha256(path.read_bytes()).hexdigest()


def ir_command(clang, output):
	"""Compile native IR from stdin without applying optimization passes."""
	return [clang, "-x", "ir", "-", "-O0", "-c", "-emit-llvm", "-Xclang",
		"-disable-llvm-passes", "-o", output]


def native_fixpoint(out=Path("build/fixpoint"), *, emit=print):
	"""Verify the shipping generations, keeping evidence in the caller's directory."""
	label = "native_fixpoint"
	out.mkdir(parents=True, exist_ok=True)
	root = compiler_root
	bootstrap = Path("stage-1/xllc.py")
	llvm = Path(os.environ.get("LLVM_BIN", ""))
	lli = llvm / "lli"
	clang = [os.environ.get("CLANG") or str(llvm / "clang")]
	link = clang + shlex.split(os.environ.get("LDFLAGS", ""))
	a, b, c = generations.values()
	first, second = out / "a.ll", out / "b.ll"
	commands = []

	directory = str(Path(binding_args[1]).resolve())

	def run(*args, check=True, stdin=None):
		"""Retain the actual argument order and show tool diagnostics on failure."""
		commands.append(list(map(str, args)))
		result = subprocess.run(args, stdin=stdin, capture_output=True, timeout=120)
		if check and result.returncode:
			# Include driver and frontend errors without dumping the compiler IR.
			sys.exit(f"{label}: {args} failed: {result.stderr.decode(errors='replace')}")
		return result

	def expand(driver, source, target):
		"""Keep generated text on disk for byte comparison and failure diagnosis."""
		result = run(driver, "expand", source, "--no-config", *binding_args)
		if result.stderr or not result.stdout:
			# A missing module must never reuse an earlier run's successful output.
			sys.exit(f"{label}: unexpected output from {driver}: {result.stderr!r}")
		target.write_bytes(result.stdout)

	def compare(left, right):
		"""Identify the first differing byte, including strict prefix mismatches."""
		before, after = left.read_bytes(), right.read_bytes()
		if before != after:
			# Retain both expansion files for direct inspection.
			offset = next((i for i, pair in enumerate(zip(before, after)) if pair[0] != pair[1]),
				min(len(before), len(after)))
			sys.exit(f"{label}: {left} and {right} first differ at byte {offset}")

	# Check the physical filename independently of the compiler lookup cache.
	def inputs(driver):
		"""Collect actual sources and reject fallback headers before hashing inputs."""
		module = json.loads(run(driver, "inspect", root, "--no-config", *binding_args, "--json").stdout)
		sources = module["sources"]
		headers = {}
		helpers = {}
		intrinsics = {}
		for entry in module["imports"]:
			# Quoted module imports have no catalogue key.
			if "header" not in entry:
				continue
			key = entry["header"]
			path = sources[entry["provider_source"]]
			# Check named helpers against their own root, even for matching basenames.
			base, name, selected = (library, key[4:], helpers) if key.startswith("lib:") else (directory, key, headers)
			if key.startswith("llvm:"):
				base, name, selected = llvm_bindings, key[5:], intrinsics
			if (Path(base) / (name + ".xlls")).resolve(strict=True) != Path(path):
				# Matching IR cannot prove the compiler used the requested tree.
				sys.exit(f"{label}: {driver} used {path} for <{key}> outside the configured module root")
			selected[name] = path
		if not headers:
			# The compiler itself always needs host declarations.
			sys.exit(f"{label}: {driver} reported no compiler headers")
		if not helpers:
			# A quoted fallback would bypass verification of the library root.
			sys.exit(f"{label}: {driver} reported no library imports")
		return sources, headers, helpers, intrinsics

	# A failed rerun must never leave a previous successful comparison on display.
	(out / "record.json").unlink(missing_ok=True)
	# Verify both translations with the configured bindings before invoking either compiler.
	compare(b.with_suffix(".bc"), c.with_suffix(".bc"))
	fingerprints = {name: digest(path) for name, path in generations.items()}
	expand(a, root, first)
	expand(b, root, second)
	compare(first, second)
	sources, headers, helpers, intrinsics = inputs(a)
	for driver in (b, c):
		# Compare the full ordered source graph as well as the key-to-path mapping.
		if inputs(driver) != (sources, headers, helpers, intrinsics):
			sys.exit(f"{label}: {a} and {driver} selected different compiler inputs")
	revision = None
	if shutil.which("git"):
		# Source archives can lack repository metadata even with git installed.
		revision = run("git", "rev-parse", "HEAD", check=False).stdout.decode().strip() or None
	record = {
		"revision": revision, "bootstrap_sha256": digest(bootstrap),
		"bindings": {"directory": directory, "headers": headers},
		"llvm_bindings": {"directory": str(Path(llvm_bindings).resolve()), "modules": intrinsics},
		"library": {"directory": str(Path(library).resolve()), "modules": helpers},
		"sources": [{"path": os.path.relpath(path), "sha256": digest(Path(path))} for path in sources],
		"python": sys.version, "target": run(*link, "-print-target-triple").stdout.decode().strip(),
		"tools": {}, "commands": commands,
		"host": sys.platform, "root": str(root), "llvm_bin": os.environ.get("LLVM_BIN", ""), "link": link,
		"ir_bytes": first.stat().st_size, "a_sha256": digest(first), "b_sha256": digest(second),
	}
	for tool in (clang, [lli]):
		# Use the same binaries for version reporting and actual execution.
		record["tools"][str(tool[0])] = run(*tool, "--version").stdout.decode().strip()

	# Use the shipping executable and retain its own evidence alongside both stages.
	record["bindings"]["bitcode_sha256"] = digest(c.with_suffix(".bc"))
	record["generations"] = {name: {"path": str(path), "sha256": fingerprints[name]}
		for name, path in generations.items()}
	third = out / "c.ll"
	expand(c, root, third)
	compare(second, third)
	record["c_sha256"] = digest(third)
	for name, path in generations.items():
		# A simultaneous rebuild invalidates a comparison across toolchains.
		if digest(path) != fingerprints[name]:
			sys.exit(f"{label}: {path} changed during verification")
	(out / "record.json").write_text(json.dumps(record, indent=2) + "\n")
	emit(f"{label}: {root}, {record['ir_bytes']} bytes, SHA-256 {record['a_sha256']}")
	return record


def instructions(path):
	"""Count direct LLVM instructions in the compiler's line-oriented textual IR."""
	counts = dict(fixed_allocas=0, dynamic_allocas=0, copies=0, loads=0, stores=0)
	for line in path.read_bytes().splitlines():
		# Remove quoted content before comments so strings cannot fake an opcode.
		code = re.sub(rb'"[^"]*"', b'""', line).split(b";", 1)[0].strip()
		op = re.sub(rb"^%\S+\s*=\s*", b"", code)
		if op.startswith(b"alloca "):
			# Only an SSA element count is variable. Constant arrays and alignment are fixed.
			dynamic = re.search(rb",\s*i\d+\s+%", op)
			counts["dynamic_allocas" if dynamic else "fixed_allocas"] += 1
		elif op.startswith(b"load "):
			# Atomic and volatile modifiers follow the opcode.
			counts["loads"] += 1
		elif op.startswith(b"store "):
			# Count instructions, independent of the stored type or byte width.
			counts["stores"] += 1
		elif re.match(rb"(?:(?:musttail|tail|notail) )?call ", op):
			# Count direct libc and LLVM block-copy calls, excluding declarations.
			if re.search(rb"@(?:llvm\.)?mem(?:cpy|move)(?:\.[\w.]+)?\(", op):
				# Scalarized copies are represented by their loads and stores instead.
				counts["copies"] += 1
	return counts


def measure(directory, name, args, *, stdin=None, stdout=None):
	"""Reap this process alone so a previous high-water mark cannot leak into its RSS."""
	command = list(map(str, args))
	log = directory / (name + ".log")
	with log.open("wb") as errors:
		# Regular files avoid pipe backpressure while wait4 owns the child status.
		start = time.perf_counter_ns()
		with subprocess.Popen(command, stdin=stdin, stdout=stdout or errors, stderr=errors) as child:
			# Set returncode after reaping so Popen never waits for this child twice.
			_, status, usage = os.wait4(child.pid, 0)
			elapsed = time.perf_counter_ns() - start
			child.returncode = os.waitstatus_to_exitcode(status)
	if child.returncode:
		# Preserve tool stderr and any earlier complete outputs for investigation.
		sys.exit(f"bench: {name} exited {child.returncode}, see {log}")
	scale = 1 if sys.platform == "darwin" else 1024
	return {"argv": command, "wall_ns": elapsed, "peak_rss_bytes": usage.ru_maxrss * scale}


def inventory(report):
	"""Require a complete successful report and retain ordered content identities."""
	if report["version"] != 2 or not report["success"] or not report["sources_complete"]:
		# Never mix partial traversals or incompatible report schemas into medians.
		raise ValueError("bench: incomplete or incompatible command report")
	return [(item["path"], item["bytes"], item["hash"]) for item in report["inputs"]]


def medians(rows):
	"""Reduce matching numeric trees, refusing missing phases instead of inventing zeros."""
	first = rows[0]
	if isinstance(first, dict):
		# A skipped step is not a measured zero or a comparable sample.
		if any(row.keys() != first.keys() for row in rows):
			# All iterations must represent the same observable work.
			raise ValueError("bench: measurements differ in shape")
		return {key: medians([row[key] for row in rows]) for key in first}
	return median(rows)


def sample(directory, root, fixed, expected, binding_args):
	"""Run identical external and native operations, retaining all original reports."""
	directory.mkdir()
	driver = generations["final"]
	link = fixed["link"]
	steps = {}
	phases = {}
	sizes = {}
	structure = {}
	checks = []

	def run(name, *args, **streams):
		"""Keep one timed external boundary and its exact argv for each named step."""
		steps[name] = measure(directory, name, args, **streams)

	def compile_and_link(label, bitcode):
		"""Separate backend and linker wall time without optimizing the IR a second time."""
		obj = directory / (label + ".o")
		exe = directory / label
		run(label + "_codegen", *link, "-O0", "-c", bitcode, "-o", obj)
		run(label + "_link", *link, "-Wl,-v", obj, "-o", exe)
		sizes[label] = {"bitcode": bitcode.stat().st_size, "object": obj.stat().st_size,
			"executable": exe.stat().st_size}

	# Python invokes Clang internally. Its wall time is deliberately inclusive.
	python_bc = directory / "python.bc"
	run("python_build", sys.executable, "stage-1/xllc.py", "build", root, *binding_args, "-o", python_bc)
	compile_and_link("python", python_bc)
	raw = directory / "raw.ll"
	bc = directory / "raw.bc"
	for command, options in (("inspect", ["--json"]), ("expand", ["-o", raw]),
			("check", ["--json"]), ("build", ["-o", bc])):
		# The native timer excludes sidecar serialization, unlike external wall time.
		path = directory / (command + ".json")
		run(command, driver, command, root, "--no-config", *binding_args, *options, "--report", path)
		report = json.loads(path.read_bytes())
		actual = inventory(report)
		if actual != expected or report["command"] != command:
			# A changed include graph makes phase comparisons meaningless.
			raise ValueError(f"bench: inconsistent workload in {path}")
		stats = report["stats"]
		phases[command] = stats.pop("timing_ns")
		structure[command] = stats

	# Independently reproduce the native O0 product with the selected frontend.
	compiled = directory / "compiled.bc"
	with raw.open("rb") as source, compiled.open("wb") as target:
		run("compile", link[0], "-x", "ir", "-", "-Xclang", "-v", "-O0", "-c", "-emit-llvm",
			"-Xclang", "-disable-llvm-passes", "-o", "-", stdin=source, stdout=target)
	if digest(compiled) != digest(bc):
		# Native build and expansion must describe the very same module.
		raise ValueError(f"bench: native bitcode mismatch in {directory}")
	if root.resolve() == compiler_root.resolve() and digest(raw) != fixed["c_sha256"]:
		# A compiler self-workload must also match its independently verified fixpoint.
		raise ValueError("bench: expansion differs from the shipping fixpoint")
	compile_and_link("raw", bc)
	optimized = directory / "optimized.ll"
	optimized_bc = directory / "optimized.bc"
	with bc.open("rb") as source:
		# Stdin prevents per-sample paths from changing the optimized module header.
		run("optimize", *link, "-O2", "-S", "-emit-llvm", "-x", "ir", "-", "-o", optimized, stdin=source)
	with optimized.open("rb") as source:
		# Compile the exact optimized text whose instructions are counted below.
		run("optimized_compile", *ir_command(link[0], optimized_bc), stdin=source)
	compile_and_link("optimized", optimized_bc)
	for label, path in (("raw", raw), ("optimized", optimized)):
		# Keep artifact bytes separate from static instruction counts.
		sizes[label]["ir"] = path.stat().st_size
		structure[label] = {"sha256": digest(path), **instructions(path)}
		if root.resolve() == compiler_root.resolve():
			# Only execute known compiler artifacts. Arbitrary benchmark programs stay inert.
			check = directory / (label + ".verify.ll")
			checks.append(list(map(str, [directory / label, "expand", root, "--no-config", *binding_args, "-o", check])))
			subprocess.run(checks[-1], check=True, timeout=120)
			if digest(check) != fixed["c_sha256"]:
				# Transformations must preserve the compiler's own expansion.
				raise ValueError(f"bench: {label} failed self-reproduction")
	return {"steps": steps, "phases_ns": phases, "sizes_bytes": sizes, "structure": structure,
		"inputs": expected, "checks": checks}


def identities(inputs):
	"""Bind the native input order and binary fingerprints to independent SHA-256 digests."""
	sources = []
	for path, size, expected in inputs:
		# Record stronger identities for comparisons between independent revisions.
		data = Path(path).read_bytes()
		if len(data) != size or fingerprint(data) != expected:
			# A later edit invalidates the association with the on-disk workload.
			raise ValueError(f"bench: changed input {path}")
		sources.append({"path": path, "sha256": hashlib.sha256(data).hexdigest(), "bytes": size})
	return sources


def main():
	"""Verify the shipping generations, then publish medians only after every comparison passes."""
	repeats = int(os.environ.get("BENCH_RUNS", "3"))
	if repeats < 2:
		# A single observation is not the repeated baseline.
		sys.exit("bench: BENCH_RUNS must be at least 2")
	root = Path(os.environ.get("BENCH_ROOT") or compiler_root)
	# Benchmark the same physical header inputs as Python so each hash can be verified.
	base = Path("build/bench")
	base.mkdir(exist_ok=True)
	out = Path(tempfile.mkdtemp(prefix="run-", dir=base))
	print(f"bench: {root}, {repeats} samples in {out}", flush=True)
	# Keep verification artifacts and the commands that produced them local to this run.
	fixed = native_fixpoint(out / "fixpoint")
	# Freeze the common workload before Python or any timed invocation can consume it.
	driver = generations["final"]
	driver_hash = fixed["generations"]["final"]["sha256"]
	initial = out / "workload.json"
	initial_command = list(map(str, [driver, "inspect", root, "--no-config", *binding_args, "--json", "--report", initial]))
	subprocess.run(initial_command,
		stdout=subprocess.DEVNULL, check=True, timeout=120)
	expected = inventory(json.loads(initial.read_bytes()))
	sources = identities(expected)
	results = []
	for index in range(repeats):
		# A fresh directory prevents any sample from accepting old artifacts.
		result = sample(out / str(index + 1), root, fixed, expected, binding_args)
		if results and result["structure"] != results[0]["structure"]:
			# Reject input drift, unstable expansion and inconsistent structural totals.
			raise ValueError(f"bench: sample {index + 1} differs from first sample")
		results.append(result)

	# Associate all timings with the same bytes seen before the Python build.
	if identities(expected) != sources or digest(driver) != driver_hash:
		# Changing a compiler or source during measurement invalidates the run.
		raise ValueError("bench: compiler or workload changed during sampling")
	summary = medians([{"wall_ns": {key: step["wall_ns"] for key, step in row["steps"].items()},
		"peak_rss_bytes": {key: step["peak_rss_bytes"] for key, step in row["steps"].items()},
		"phases_ns": row["phases_ns"], "sizes_bytes": row["sizes_bytes"]} for row in results])
	record = {"version": 1, "fixpoint": fixed, "machine": platform.platform(),
		"optimization": "clang -O2 -S -emit-llvm",
		"linker": (out / "1/raw_link.log").read_text(errors="replace"),
		"driver_sha256": driver_hash, "workload_command": initial_command, "workload": str(root), "sources": sources, "medians": summary, "samples": results}
	(out / "record.json").write_text(json.dumps(record, indent=2) + "\n")
	print(json.dumps({**summary, "instructions": {key: results[0]["structure"][key]
		for key in ("raw", "optimized")}}, indent=2))
	print(f"bench: verified {out / 'record.json'}")


if __name__ == "__main__":
	main()
