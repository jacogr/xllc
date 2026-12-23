# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Measure the verified shipping compiler on one fixed, linkable input."""

import hashlib
import json
import os
from pathlib import Path
import platform
import re
from statistics import median
import subprocess
import sys
import tempfile
import time

from reproduction import compiler_root, digest, generations, native_fixpoint
from runner import Config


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


def fingerprint(data):
	"""Check native FNV-1a fingerprints against bytes read outside the timed interval."""
	value = 14695981039346656037
	for byte in data:
		# LLVM i64 multiplication wraps after each byte.
		value = ((value ^ byte) * 1099511628211) & ((1 << 64) - 1)
	return f"{value:016x}"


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


def sample(directory, root, fixed, llvm, expected, binding_args):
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

	# Python invokes llvm-as internally. Its wall time is deliberately inclusive.
	python_bc = directory / "python.bc"
	run("python_build", sys.executable, "bootstrap/xllc.py", "build", root, *binding_args, "-o", python_bc)
	compile_and_link("python", python_bc)
	raw = directory / "raw.ll"
	bc = directory / "raw.bc"
	for command, options in (("inspect", ["--json"]), ("expand", ["-o", raw]),
			("check", ["--json"]), ("build", ["-o", bc])):
		# The native timer excludes sidecar serialization, unlike external wall time.
		path = directory / (command + ".json")
		run(command, driver, command, root, *binding_args, *options, "--report", path)
		report = json.loads(path.read_bytes())
		actual = inventory(report)
		if actual != expected or report["command"] != command:
			# A changed include graph makes phase comparisons meaningless.
			raise ValueError(f"bench: inconsistent workload in {path}")
		stats = report["stats"]
		phases[command] = stats.pop("timing_ns")
		structure[command] = stats

	# Verify byte identity separately from timing the direct assembler.
	assembled = directory / "assembled.bc"
	with raw.open("rb") as source, assembled.open("wb") as target:
		# Match the driver's llvm-as stream arguments and source filename.
		run("assemble", llvm / "llvm-as", "-o", "-", stdin=source, stdout=target)
	if digest(assembled) != digest(bc):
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
		# Assemble the exact optimized text whose instructions are counted below.
		run("optimized_assemble", llvm / "llvm-as", "-o", optimized_bc, stdin=source)
	compile_and_link("optimized", optimized_bc)
	for label, path in (("raw", raw), ("optimized", optimized)):
		# Keep artifact bytes separate from static instruction counts.
		sizes[label]["ir"] = path.stat().st_size
		structure[label] = {"sha256": digest(path), **instructions(path)}
		if root.resolve() == compiler_root.resolve():
			# Only execute known compiler artifacts. Arbitrary benchmark programs stay inert.
			check = directory / (label + ".verify.ll")
			checks.append(list(map(str, [directory / label, "expand", root, *binding_args, "-o", check])))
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
	binding_args = Config(Path.cwd()).binding_args
	llvm = Path(os.environ.get("LLVM_BIN", ""))
	# Benchmark the same physical header inputs as Python so each hash can be verified.
	os.environ.pop("XLLC_BINDINGS_DIR", None)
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
	initial_command = list(map(str, [driver, "inspect", root, *binding_args, "--json", "--report", initial]))
	subprocess.run(initial_command,
		stdout=subprocess.DEVNULL, check=True, timeout=120)
	expected = inventory(json.loads(initial.read_bytes()))
	sources = identities(expected)
	results = []
	for index in range(repeats):
		# A fresh directory prevents any sample from accepting old artifacts.
		result = sample(out / str(index + 1), root, fixed, llvm, expected, binding_args)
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
	# Importing counting helpers in the functional suite must never run benchmarks.
	main()
