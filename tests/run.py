# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

from pathlib import Path
import sys

from discovery_tests import runner_discovery
from document_tests import runner_documents
from job_tests import runner_jobs, runner_schedule
from range_tests import runner_ranges
from checks import assets, bootstrap_generics, bootstrap_modules, bootstrap_symbols, inspection, language, results
from checks import bindings, callbacks, control_flow, development, driver, expansion, field_lowering, host, inspection_json, modules, targets, type_checks, verification
from checks.bindings import native_binding_metadata
from checks.catalogue import native_catalogue_link, native_catalogue_report
from runner_support import build
from runner import Config
from runner.schedule import run_selected, workers
from runner.operations import Operations
from runner.plan import groups, plan, prepare, resolve
from runner_tests import runner_context, runner_operations, runner_process


def plain(job):
	"""Build with the selected compiler and run the unoptimized bitcode."""
	ops = Operations(job, job.group.case("plain"))
	program = ops.compile_bc("run/plain.xlls", Path("plain.bc"))
	ops.execute(program, status=42)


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
		*driver.compilation(),
		*groups(native_catalogue_link, native_catalogue_report, native=True),
		*driver.publication(),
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
		*development.registered(),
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
