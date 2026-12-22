# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Measure the frozen S6 samples without changing normal audit or binding inventories."""

import json
from pathlib import Path
import runpy
import sys


AUDIT = runpy.run_path(str(Path(__file__).with_name("bindings-audit.py")))
# C11 7.22.1 and 7.22.3 exclude inttypes.h, POSIX and multibyte conversions.
ALLOCATIONS = "aligned_alloc calloc free malloc realloc".split()
NUMBERS = "atof atoi atol atoll strtod strtof strtold strtol strtoll strtoul strtoull".split()
# C11 7.4 addresses only. Exclude macro expansions, wide characters and locale extensions.
CHARACTERS = """isalnum isalpha isblank iscntrl isdigit isgraph islower isprint
	ispunct isspace isupper isxdigit tolower toupper""".split()
SAMPLES = {
	"strings": ("string.h", AUDIT["PILOTS"]["string.h"]),
	"streams": ("stdio.h", AUDIT["PILOTS"]["stdio.h"]),
	"callbacks": ("stdlib.h", AUDIT["PILOTS"]["stdlib.h"]),
	"allocation-conversion": ("stdlib.h", ALLOCATIONS + NUMBERS),
	"characters": ("ctype.h", CHARACTERS),
}


def measure(clang):
	"""Keep full local evidence and log exact drafts and exceptions for cross-host comparison."""
	work = AUDIT["WORK"]
	work.mkdir(parents=True, exist_ok=True)
	for sample, (header, names) in SAMPLES.items():
		# Only ctype.h lacks a maintained header at the measurement revision.
		path = AUDIT["ROOT"] / "bindings" / Path(header).with_suffix(".xlls")
		if header == "ctype.h" and not path.exists():
			# No source declarations or skips can contribute to this baseline.
			path = None
		report = AUDIT["audit"](clang, path, suggest=True, header=header, sample=(sample, names))
		(work / f"{sample}.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
		rows = report["suggestions"]
		if report["conflicts"] or report["stale_skips"] or sorted(rows) != sorted(names):
			# Never shrink a denominator to the successfully recovered subset.
			raise ValueError(f"{sample}: incomplete or conflicting inventory")
		host = report["host"]
		summary = dict(sample=sample, host={key: host[key] for key in ("target", "compiler", "sdk_or_libc", "flags")},
			counts=report["counts"], bound=sorted(report["bound"]), skipped=report["skipped"],
			unchanged=sorted(name for name, row in rows.items() if row["category"] == "unchanged"),
			redirects={name: row["clang_symbol"] for name, row in rows.items() if row["clang_symbol"]
				and AUDIT["linker_name"](row["clang_symbol"]) != AUDIT["linker_name"]("@" + name)},
			review={name: row["reasons"] for name, row in rows.items() if row["category"] == "review"},
			missing_evidence=sorted(name for name, row in rows.items()
				if row.get("evidence", {}).get("status") == "unverified"))
		for category in ("missing", "annotation"):
			# Retain exact declaration bytes so two successful but different drafts cannot agree.
			summary[category] = {name: row["declaration"] for name, row in rows.items()
				if row["category"] == category and row["verification"] == "verified"}
		print("S6", json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
	# Select the same host compiler as the default native test job.
	measure(sys.argv[1])
