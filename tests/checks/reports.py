# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check compiler reports, phase accounting and standalone source inventories."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from runner.operations import binding_args, report, unique
from runner.rejections import named_rejections
from runner.reproduction import compiler_root, fingerprint
from runner.support import build, llvm


def native_machine_report():
	"""Check report structure independently of stdout, clocks and tool speed."""
	driver = (build / "xllc").resolve()

	with tempfile.TemporaryDirectory(dir=build, prefix="report ") as folder:
		root = Path(folder).resolve()
		source = root / "main.xlls"
		leaf = root / "leaf.ll"
		report = root / "details.json"
		output = root / "test.bc"
		other = {"linux": "darwin", "darwin": "linux"}[sys.platform]
		prefix = (f'&cfg(os="{other}") &include "ignored"\n&include "leaf.ll"\n'
			'&include "./leaf.ll"\n').encode()
		good = b'define i32 @main() {\n &ret 0\n}\n'
		leaf.write_bytes(b'; binary \x00\xff\r\n')
		source.write_bytes(prefix + good)

		def run(*args, **env):
			"""Execute from a directory containing spaces and retain both streams."""
			return subprocess.run([driver, *args], cwd=root, env={**os.environ, **env},
				capture_output=True, timeout=20)

		def compare(command, *args, status=0, **env):
			"""The sidecar alone must not change any ordinary command result."""
			plain = run(command, source, *args, **env)
			report.write_bytes(b"old report")
			result = run(command, "--report", report, source, *args, **env)
			if (plain.returncode != status or result.returncode != status or
					plain.stdout != result.stdout or plain.stderr != result.stderr):
				# Compare the entire streams even when LLVM or a source file failed.
				sys.exit(f"native_machine_report: output changed: {plain}, {result}")
			doc = json.loads(report.read_bytes(), object_pairs_hook=unique)
			if (doc["version"] != 2 or doc["command"] != command or doc["source"] != str(source)
					or doc["success"] != (status == 0) or ("failed_stage" in doc) != bool(status)
					or doc["stats"]["diagnostics"] != len(doc["diagnostics"])):
				# Envelope status belongs to the operation, before auxiliary publication.
				sys.exit(f"native_machine_report: wrong envelope: {doc}")
			if "--json" in args:
				# The command document must remain independent of report-only fields.
				stdout = json.loads(result.stdout, object_pairs_hook=unique)
				if stdout["diagnostics"] != doc["diagnostics"] or "stats" in stdout:
					# Both documents share diagnostics but have independent schemas.
					sys.exit(f"native_machine_report: inconsistent stdout: {stdout}")
			return doc

		doc = compare("inspect", "--json")
		files = doc["inputs"]
		if (doc["hash_algorithm"] != "fnv1a64" or not doc["sources_complete"] or
				[item["path"] for item in files] != [str(source), str(leaf)] or
				"functions" in doc or doc["invocations"] or "expansion" in doc["stats"]):
			# Inactive guards and repeated canonical paths cannot inflate the inventory.
			sys.exit(f"native_machine_report: wrong inventory: {doc}")
		for index, path in enumerate((source, leaf)):
			# A CRLF, embedded zero and invalid UTF-8 byte must all participate.
			raw = path.read_bytes()
			item = files[index]
			if (item["source"] != index or item["hash"] != fingerprint(raw) or
					item["bytes"] != len(raw) or item["lines"] != raw.count(b"\n") + 1):
				# Byte totals and source IDs refer to the unexpanded snapshot.
				sys.exit(f"native_machine_report: wrong fingerprint: {item}")
		site = files[1]["include_site"]
		if (site != files[1]["site"] or site["source"] != 0 or
				prefix[slice(*site["range"])] != b'&include "leaf.ll"' or
				doc["stats"]["sources"]["input_bytes"] != len(prefix + good) + leaf.stat().st_size):
			# The first inclusion owns the site even when an alias follows.
			sys.exit(f"native_machine_report: wrong first site: {files}")

		leaf.write_bytes(b"")
		doc = compare("expand")
		row, = doc["functions"]
		totals = doc["stats"]["expansion"]
		if (row["name"] != "@main" or row["location"]["path"] != str(source)
				or row["location"]["line"] != 4 or totals["functions"] != 1
				or doc["inputs"][1]["hash"] != fingerprint(b"") or doc["invocations"]):
			# A committed definition must retain its own name location.
			sys.exit(f"native_machine_report: wrong function: {row}")
		for key in ("header", "allocations", "prologue", "body", "temporaries", "labels"):
			# A single committed worker supplies the entire structural total.
			if row[key] != totals[key]:
				# Per-function clocks play no part in this comparison.
				sys.exit(f"native_machine_report: inconsistent {key}: {totals}")
		for command, args, sink in (("check", ["--json"], "/dev/null"), ("build", ["-o", output], "staged_bitcode")):
			# Check and direct bitcode share one invocation except for serialization.
			stage = "check" if command == "check" else "compile"
			program = Path(os.environ.get("CLANG") or "clang").name
			flags = ["-x", "ir", "-", "-Xclang", "-v", "-O0", "-c", "-emit-llvm", "-Xclang",
				"-disable-llvm-passes"]
			if command == "check":
				# Verification should not serialize a product.
				flags.extend(["-Xclang", "-emit-llvm-only"])
			flags.extend(["-o", "-"])
			doc = compare(command, *args)
			tool, = doc["invocations"]
			if (tool["stage"] != stage or Path(tool["argv"][0]).name != program
					or tool["argv"][1:] != flags or tool["cwd"] != str(root)
					or tool["stdout"] != sink or tool["exit_code"] != 0
					or tool["duration_ns"] != doc["stats"]["timing_ns"][stage]):
				# Only compare a sample with itself, never a wall-clock threshold.
				sys.exit(f"native_machine_report: wrong invocation: {tool}")

		result = run("check", source, "--json", "--stats", "--report", report)
		if result.returncode or b"xllc stats:" not in result.stderr or not json.loads(result.stdout)["success"]:
			# Both views can be requested together in either option order.
			sys.exit(f"native_machine_report: combined options failed: {result}")
		doc = compare("check", "--json", status=1, CLANG="", LLVM_BIN=str(root / "absent tools"))
		tool, = doc["invocations"]
		if doc["failed_stage"] != "check" or not tool["errno"] or not tool["operation"] or "exit_code" in tool:
			# A failed exec cannot be reported as a child exit.
			sys.exit(f"native_machine_report: missing launch metadata: {doc}")
		tool_path = root / "clang"
		for script, key, value in (("exit 7", "exit_code", 7), ("kill -TERM $$", "signal", 15)):
			# Distinguish tool exit and termination from launch failure.
			tool_path.write_text("#!/bin/sh\n" + script + "\n")
			tool_path.chmod(0o755)
			doc = compare("check", "--json", status=1, CLANG="", LLVM_BIN=str(root))
			if doc["invocations"][0].get(key) != value:
				# The original process result must outlive captured stderr.
				sys.exit(f"native_machine_report: lost process outcome: {doc}")
		# UTF-8 trivia, a prototype and a global separate the three definitions.
		raw = b'define i32 @"raw id"(i32 %x) { ret i32 %x }'
		last = b'define void @last() { ret void }'
		source.write_bytes(b'; \xcf\x80\n' + raw + b'\ndeclare void @skip()\n@flag = global i8 1\n'
			b'define i32 @copy(i32 ~x) {\n ~s: ptr(i8) = &z"abc"\n &ret ~x\n}\n' + last + b'\n')
		doc = compare("expand")
		ir = run("expand", source).stdout
		# Locate the rewritten definition independently of every reported count.
		begin = ir.index(b"define i32 @copy(")
		end = ir.index(b"\n}", begin) + 2
		expected = [(b'@"raw id"', raw), (b"@copy", ir[begin:end]), (b"@last", last)]
		rows = doc["functions"]
		if [row["name"] for row in rows] != [name.decode() for name, _ in expected]:
			sys.exit(f"native_machine_report: wrong definitions: {rows}")
		previous = 0
		for row, (name, definition) in zip(rows, expected):
			start, stop = row["output_range"]
			size = sum(row[key] for key in ("header", "allocations", "prologue", "body"))
			if (not previous <= start < stop <= len(ir) or stop - start != size
					or ir[start:stop] != definition or source.read_bytes()[slice(*row["location"]["range"])] != name):
				sys.exit(f"native_machine_report: wrong definition range: {row}")
			previous = stop
		if (not all(rows[1][key] for key in ("allocations", "prologue", "literal_bytes"))
				or b"@.xllc.str.1 =" not in ir[previous:]):
			sys.exit(f"native_machine_report: missing generated sections: {rows}")
		# Keep retained files outside the later checks for leaked workspaces.
		(root / "saved").mkdir()
		saved = run("build", source, "-o", root / "saved/test.bc", "--save-temps", "--report", report)
		retained = json.loads(report.read_bytes())
		if (saved.returncode or retained["functions"] != rows
				or (root / retained["artifacts"]["expanded"]).read_bytes() != ir):
			sys.exit(f"native_machine_report: retained IR mismatch: {saved}")

		source.write_bytes(prefix + good + b"define i32 @bad() {\n &ret ~missing\n}\n")
		doc = compare("expand", status=1)
		if doc["failed_stage"] != "expand" or [row["name"] for row in doc["functions"]] != ["@main"]:
			# Rollback must not publish the failing worker's record.
			sys.exit(f"native_machine_report: wrong rollback: {doc}")
		leaf.write_bytes(b'&include "missing.ll"\n')
		doc = compare("inspect", "--json", status=1)
		if (doc["sources_complete"] or len(doc["inputs"]) != 2 or doc["failed_stage"] != "load"
				or "collect" in doc["stats"]["timing_ns"] or doc["invocations"]
				or not doc["diagnostics"][0]["data"]["path"].endswith("/missing.ll")):
			# Keep the successful prefix and the attempted path in different places.
			sys.exit(f"native_machine_report: wrong partial graph: {doc}")
		result = run("inspect", source, "--report", "missing.ll")
		if result.returncode != 1 or (root / "missing.ll").exists():
			# Reporting a missing dependency must not supply it for a later invocation.
			sys.exit(f"native_machine_report: created missing input: {result}")
		# A missing target must stay missing through a chain of relative and absolute links.
		sub = root / "links"
		sub.mkdir()
		(sub / "broken").symlink_to("../middle")
		(root / "middle").symlink_to(root / "absent")
		leaf.write_bytes(b'&include "links/broken"\n')
		for args in (["inspect", source], ["build", "missing", "-o", "links/broken"], ["check", "links/broken"]):
			# Exercise the failed dependency, requested output and root separately.
			result = run(*args, "--report", "absent")
			if result.returncode != 1 or b"report_write_failed" not in result.stderr or (root / "absent").exists():
				# A successful report here would change the next command's input graph.
				sys.exit(f"native_machine_report: supplied dangling target: {result}")
		if (root / "MAIN.XLLS").exists():
			# Only a case-insensitive directory makes these spellings the same entry.
			leaf.write_bytes(b'&include "MISSING2"\n')
			result = run("inspect", source, "--report", "missing2")
			if b"report_write_failed" not in result.stderr or (root / "missing2").exists():
				# realpath cannot canonicalize the case of a nonexistent leaf.
				sys.exit(f"native_machine_report: supplied case alias: {result}")
		for protected, destination in (("CAFÉ.bc", "café.bc"), ("café.bc", "cafe\u0301.bc")):
			# Discover the actual filesystem rules without assuming a host-wide policy.
			first = root / protected
			second = root / destination
			first.touch()
			equivalent = second.exists()
			first.unlink()
			for command in ("build", "inspect"):
				# The same unresolved filename can be an output or a missing include.
				if command == "build":
					# A missing root stops before creation of the output.
					result = run("build", "missing", "-o", protected, "--report", destination)
				else:
					# Keep the requested dependency absent before the loader runs.
					leaf.write_text(f'&include "{protected}"\n')
					result = run("inspect", source, "--report", destination)
				if (result.returncode != 1 or first.exists() or second.exists() == equivalent
						or (b"report_write_failed" in result.stderr) != equivalent or list(root.glob(".xllc-*"))):
					# Equivalent names must remain absent. Distinct names still get a report.
					sys.exit(f"native_machine_report: wrong filesystem alias decision: {result}")
				if not equivalent:
					# Restore the missing destination before checking the other command.
					second.unlink()
		leaf.write_bytes(b"")
		source.write_bytes(prefix + good)
		with report.open("wb") as stream:
			# The shell can bind stdout to the requested report before launch.
			result = subprocess.run([driver, "inspect", source, "--json", "--report", report],
				stdout=stream, stderr=subprocess.PIPE, timeout=20)
		if (result.returncode != 1 or b"report_write_failed" not in result.stderr
				or "declarations" not in json.loads(report.read_bytes())):
			# Independent stdout remains visible under its original directory entry.
			sys.exit(f"native_machine_report: replaced stdout: {result}")
		with report.open("wb") as stream:
			# A redirected stderr must still receive the report failure diagnostic.
			result = subprocess.run([driver, "check", source, "--report", report],
				stdout=subprocess.PIPE, stderr=stream, timeout=20)
		if result.returncode != 1 or b"report_write_failed" not in report.read_bytes():
			# Auxiliary publication cannot replace the diagnostic stream.
			sys.exit(f"native_machine_report: replaced stderr: {result}")
		with source.open("rb") as stream:
			# Verification succeeds before the read-only stdout rejects JSON.
			result = subprocess.run([driver, "check", source, "--json", "--report", report],
				stdout=stream, stderr=subprocess.PIPE, timeout=20)
		doc = json.loads(report.read_bytes(), object_pairs_hook=unique)
		if (result.returncode != 1 or doc["failed_stage"] != "publish"
				or doc["invocations"][0]["exit_code"] or doc["diagnostics"][0]["code"] != "output_write_failed"):
			# Output failure must not invent an inspection phase after verification.
			sys.exit(f"native_machine_report: wrong stdout failure: {doc}")
		alias = root / "alias"
		alias.symlink_to(leaf)
		for path in (source, leaf, alias, root):
			# A collision or publication failure must leave the primary JSON intact.
			result = run("inspect", source, "--json", "--report", path)
			if (result.returncode != 1 or b"report_write_failed" not in result.stderr
					or not json.loads(result.stdout)["success"] or source.read_bytes() != prefix + good
					or leaf.read_bytes() or not alias.is_symlink()):
				# Refusing the report cannot corrupt a source or rewrite stdout.
				sys.exit(f"native_machine_report: unsafe report path: {result}")
		result = run("build", source, "-o", output, "--report", "./test.bc")
		if result.returncode != 1 or b"report_write_failed" not in result.stderr or not output.read_bytes().startswith((b"BC\xc0\xde", b"\xde\xc0\x17\x0b")):
			# A failed sidecar cannot undo or replace published bitcode.
			sys.exit(f"native_machine_report: lost output: {result}")
		for flags in (["--report"], ["--report", report, "--report", report]):
			# Missing and duplicate options are usage failures before report I/O.
			if run("inspect", source, *flags).returncode != 2:
				# Invalid options cannot be treated as another source path.
				sys.exit(f"native_machine_report: accepted {flags}")


def native_stats():
	"""Check phase presence, accounting and stream parity without speed thresholds."""
	driver = (build / "xllc").resolve()
	prepared = ["load", "collect", "resolve"]
	expanded = [*prepared, "expand"]
	verified = [*expanded, "compile"]
	checked = [*expanded, "check"]

	def rows(summary, phases):
		"""Check the exact integer partition before any human unit rounding."""
		lines = summary.splitlines()
		if not lines or lines[0] != b"xllc stats:":
			# The marker separates ordinary diagnostics from one timing block.
			sys.exit(f"native_stats: missing summary: {summary!r}")
		values = {}
		counts = {}
		for line in lines[1:]:
			# Aggregate rows follow the timing table and carry only unsigned integers.
			if b"=" in line:
				group, fields = line.decode().strip().split(": ")
				pairs = [field.split("=") for field in fields.split()]
				if group in counts or len(dict(pairs)) != len(pairs) or not all(value.isdecimal() for _, value in pairs):
					# Repeated or malformed values cannot be reconciled with module totals.
					sys.exit(f"native_stats: invalid counts: {line!r}")
				counts[group] = {key: int(value) for key, value in pairs}
				continue
			# A duration can be zero regardless of host clock precision.
			match = re.fullmatch(rb"  ([a-z]+): (\d+) ns \(\d+\.\d{3} ms, \d+\.\d{2}%\)", line)
			if not match or match[1].decode() in values:
				# Reject duplicate phases and extra diagnostics after the summary.
				sys.exit(f"native_stats: unexpected row: {line!r}")
			values[match[1].decode()] = int(match[2])
		if list(values) != [*phases, "unaccounted", "total"] or sum(values.values()) != 2 * values["total"]:
			# Each measured interval belongs to one stage or to the remainder.
			sys.exit(f"native_stats: expected {phases}, got {values}")
		for group in ("permanent", "messages"):
			# The synthetic timing-only fixture has no invocation snapshot.
			if group in counts:
				arena = counts[group]
				if arena["used"] + arena["slack"] != arena["reserved"]:
					# Headers and padding must not be added twice.
					sys.exit(f"native_stats: unbalanced arena: {arena}")
		return values, counts

	# Synthesize an all-zero clock reading independently of real command timings.
	fixture = build / "timing.bc"
	subprocess.run([driver, "build", "tests/native/native_timing.xlls", *binding_args(), "-o", fixture], check=True)
	zero = subprocess.run([llvm / "lli", fixture], capture_output=True, check=True)
	if zero.stdout or any(rows(zero.stderr, ["load"])[0].values()):
		# A skipped collect and a measured zero load must remain distinct.
		sys.exit(f"native_stats: wrong zero summary: {zero}")

	with tempfile.TemporaryDirectory(dir=build, prefix="stats ") as directory:
		root = Path(directory).resolve()
		source = root / "input.xlls"
		output = root / "out.bc"

		def compare(args, phases, status=0, **env):
			"""Changing only --stats must preserve status, stdout and original stderr."""
			options = dict(cwd=root, env={**os.environ, **env}, capture_output=True, timeout=15)
			plain = subprocess.run([driver, *args], **options)
			timed = subprocess.run([driver, *args, "--stats"], **options)
			if (plain.returncode != status or timed.returncode != status or plain.stdout != timed.stdout
					or not timed.stderr.startswith(plain.stderr) or b"xllc stats:" in plain.stderr):
				# Compare the entire original output, including any LLVM excerpts.
				sys.exit(f"native_stats: changed command behavior: {plain}, {timed}")
			_, counts = rows(timed.stderr[len(plain.stderr):], phases)
			return timed.stdout, counts

		compare(["inspect", source], ["load"], 1)
		# Each failure must stop accounting at its own phase on both invocations.
		failures = {
			"collect": (["inspect", source, "--json"], prepared[:2]),
			"resolve": (["inspect", source], prepared),
			"expand": (["check", source], expanded),
			"compile": (["build", source, "-o", output], verified),
		}
		for name, data, (phase,) in named_rejections("stats_failures"):
			if phase not in failures:
				# Reject a misspelled phase before dispatching a different command.
				sys.exit(f"native_stats: unknown failure phase {phase} for {name}")
			source.write_bytes(data)
			compare(*failures[phase], status=1)
		source.write_text("define i32 @main() { ret i32 42 }\n")
		compare(["inspect", source], [*prepared, "inspect"])
		compare(["inspect", source, "--json"], [*prepared, "inspect"])
		compare(["expand", source], [*expanded, "publish"])
		compare(["expand", source, "-o", root], [*expanded, "publish"], 1)
		compare(["check", source, "--json"], checked)
		compare(["check", source, "--json"], checked, 1, CLANG="", LLVM_BIN=str(root))
		compare(["build", source, "-o", output], [*verified, "publish"])
		compare(["build", source, "--emit=bc", "-o", root], [*verified, "publish"], 1)
		compare(["check"], [], 2)
		# A literal output path remains a path even when another --stats enables timing.
		compare(["expand", source, "-o", "--stats"], [*expanded, "publish"])
		if (root / "--stats").read_bytes() != source.read_bytes():
			# The flag parser must not steal a destination from -o.
			sys.exit("native_stats: lost output argument")
		result = subprocess.run([driver, "check", "--stats", source, "--json"], capture_output=True, check=True)
		if json.loads(result.stdout) != {"success": True, "diagnostics": []}:
			# A format flag after the timing flag still requests one ordinary document.
			sys.exit(f"native_stats: invalid JSON: {result}")
		rows(result.stderr, checked)

		# A failed function allocates scratch, names and a literal before rollback.
		bad = (b'define ptr @bad(i32 ~n) {\n ~s: ptr = &z"discard"\n'
			b' &if icmp eq i32 ~n, 0 { &ret ~s }\n &ret ~missing\n}\n')
		source.write_bytes(bad)
		_, failed = compare(["expand", source], expanded, 1)
		if (not all(failed["function_peaks"].values()) or any(failed["committed"].values())
				or any(failed["function_bytes"].values()) or failed["expansion"]["literals"]
				or failed["expansion"]["literal_bytes"] or not failed["messages"]["used"]
				or failed["sources"]["diagnostics"] != 1):
			# Peak memory is sampled before release even when nothing is committed.
			sys.exit(f"native_stats: incorrect rollback accounting: {failed}")

		child = root / "definitions.xlls"
		data = (b'&const Width = 4\n&enum Code { First, Last }\n'
			b'%Pair = &struct { left: i32, right: i32 }\n@text = global ptr &z"outside"\n'
			b'declare void @sink(ptr)\ndefine i32 @good(i32 ~n) {\n @sink(&z"inside")\n'
			b' &if icmp eq i32 ~n, 0 { &ret 1 }\n &ret ~n\n}\n')
		child.write_bytes(data)
		include = b'&include "definitions.xlls"\n'
		source.write_bytes(include)
		_, inventory = compare(["inspect", source, "--json"], [*prepared, "inspect"])
		if (inventory["sources"] != {"files": 2, "bytes": len(data + include), "lines": data.count(b"\n") + 3,
				"fragments": 2, "diagnostics": 0} or "expansion" in inventory or inventory["declarations"] != {
				"total": 6, "raw": 0, "functions": 2, "types": 1, "globals": 1, "constants": 1, "enums": 1}):
			# Count original bytes and each source's final indexed line, even after LF.
			sys.exit(f"native_stats: wrong source inventory: {inventory}")
		info = inventory["interfaces"]
		if (info["definitions"], info["parameters"], info["symbols"]) != (1, 2, 3) or not 0 < info["index_entries"] <= info["index_slots"]:
			# A declaration contributes parameters but has no committed function body.
			sys.exit(f"native_stats: wrong interface totals: {info}")

		ir, good = compare(["expand", source], [*expanded, "publish"])
		module = good["expansion"]
		literals = [line for line in ir.splitlines(keepends=True) if line.startswith(b"@.xllc.str.")]
		if (module["bytes"] != len(ir) or module["capacity"] < len(ir) or not module["mappings"]
				or module["literals"] != len(literals) or len(literals) != 2
				or module["literal_bytes"] != sum(map(len, literals))):
			# The final IR already contains both deferred globals exactly once.
			sys.exit(f"native_stats: incorrect module output: {module}")
		sections = good["function_bytes"]
		size = ir.index(b"\n}") + 2 - ir.index(b"define i32 @good")
		if (sections["literals"] != len(literals[1]) or not all(sections.values())
				or sum(sections.values()) - sections["literals"] != size
				or good["committed"]["largest_function_bytes"] != size
				or good["committed"]["functions"] != 1 or not good["committed"]["temporaries"]
				or not good["committed"]["labels"]):
			# Function sections exclude global initializers and separate deferred literals.
			sys.exit(f"native_stats: incorrect function output: {good}")
		# Two equivalent workers have the same peaks but contribute twice the output.
		second = data[data.index(b"define i32"):].replace(b"@good", b"@also")
		source.write_bytes(include + second)
		_, pair = compare(["expand", source], [*expanded, "publish"])
		if (pair["function_peaks"] != good["function_peaks"] or pair["committed"]["largest_function_bytes"] != size
				or pair["committed"]["functions"] != 2 or pair["committed"]["temporaries"] != 2 * good["committed"]["temporaries"]
				or pair["committed"]["labels"] != 2 * good["committed"]["labels"]):
			# Counters restart per worker and peak memory must not accumulate.
			sys.exit(f"native_stats: incorrect multi-function totals: {pair}")
		source.write_bytes(bad + include)
		_, mixed = compare(["expand", source], expanded, 1)
		if (mixed["committed"] != good["committed"] or mixed["function_bytes"] != sections
				or mixed["expansion"]["literals"] != 2 or mixed["expansion"]["literal_bytes"] != module["literal_bytes"]
				or mixed["interfaces"]["definitions"] != 2):
			# Recovery commits the later definition without carrying over failed counters.
			sys.exit(f"native_stats: incorrect recovery totals: {mixed}")
		source.write_text("".join(f"declare void @f{i}(i32)\n" for i in range(100)))
		_, many = compare(["inspect", source], [*prepared, "inspect"])
		arena = many["permanent"]
		if arena["blocks"] < 2 or not 0 < arena["largest_block"] < arena["reserved"]:
			# Count the entire chain rather than just the current allocation block.
			sys.exit(f"native_stats: incomplete permanent arena: {arena}")


def native_standalone(job):
	"""Verify the active compiler and each of its sources without sibling entry points."""
	driver = build / "xllc"

	def audit(root):
		"""Use each root's own source IDs to locate inaccessible references."""
		result = subprocess.run([driver, "inspect", root, *binding_args(), "--usage", "--json"], capture_output=True, timeout=30)
		doc = report(result, 0)
		sources = doc["sources"]
		if not sources or sources[0] != str(root.resolve()):
			# A missing entry point could otherwise leave the entire check empty.
			sys.exit(f"native_standalone: missing root {root} in {sources}")
		for row in doc["usage"]:
			# Only explicit inaccessible references block compiler adoption.
			if row["kind"] == "inaccessible":
				source = sources[row["source"]]
				target = sources[row["target_source"]]
				sys.exit(f"native_standalone: {root}: {source} at bytes {row['range']} uses "
					f"{row['name']} from {target} ({row['reason']})")
		return doc

	inventory = audit(compiler_root)
	# Virtual catalogues are checked through their importers and have no filesystem root.
	sources = inventory["sources"]
	for path in sources:
		root = Path(path)
		result = subprocess.run([driver, "check", root, *binding_args()], capture_output=True, timeout=30)
		if result.returncode or result.stdout or result.stderr:
			# Diagnostics may name an included leaf, so retain the failing entry point too.
			detail = (result.stderr or result.stdout).decode(errors="replace")
			sys.exit(f"native_standalone: check failed for {root} (exit {result.returncode})\n{detail}")
		if path != sources[0]:
			# A different root can resolve a different declaration for the same spelling.
			audit(root)
	job.messages.append(f"native_standalone: {sys.platform}, {len(sources)} roots, "
		f"{len(inventory['usage'])} compiler usage groups, no inaccessible references")
