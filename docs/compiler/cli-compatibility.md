<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native CLI compatibility matrix

[CLI1](https://github.com/jacogr/xllc/issues/1327) records master at
`d3deca73`. Run `make test TEST=driver/cli-matrix` for the
[observations](../../tests/suite/driver/cli-matrix/cases.tsv).
The [existing CLI cases](../../tests/suite/driver/cli/cases.tsv) also
cover help, version, output restrictions, misspellings and missing names.

## Behavior before CLI2

The command comes first. Standalone `--help` and `--version` take no other
arguments. Each source command takes one file, with directory input also
available for `test`. The [common pass](../../stage-2/cli.xlls) removes
options before the command sees the remaining words. Positions below refer
to that shortened argument list.

| Command | Current order and options | Output |
|---|---|---|
| `inspect` | Source first, then at most one of `--usage`, `--symbol NAME`, `--refs NAME`. Only a preceding reference query permits one `--tests`. | Text or final `--json` on stdout |
| `check` | Source then optional `--json` | Silent on text success, JSON on stdout when requested |
| `expand` | Source first. One each of `--function NAME`, `-o FILE` and `--mappings` in any order. Mappings require a function and report. | IR on stdout or in the file |
| `build` | Options may precede the source. One `-o FILE` and one `--emit KIND` or `--emit=KIND`. Build alone accepts `--save-temps`, `--depfile PATH` and `--dep-target TARGET`. Either dependency pair may come first. | Artifact and requested sidecars |
| `test` | Options may precede the root. One `--filter TEXT` and one `--json` in either order. No public output or emit option. Requires a host-compatible target. | Text or a single JSON case array and summary. A report requires one file. |

All five recognize `-I DIR` or `-IDIR` (including named roots), `-Dname`,
`--define=name`, `--target=TRIPLE`, `--no-config`, `--stats`, `--report PATH`
and supported `--clang-arg=-m…` forwarding. Definitions retain first
insertion order. Repeated `--no-config` is harmless. Duplicate targets,
reports and stats are errors.

[Build and test](../../stage-2/commands/driver.xlls) also parse
`--verbose`, one of `-O0 -O1 -O2 -O3 -Os -Oz`, `--clang-arg=ARG`,
`--link-arg=ARG`, `--link-input PATH`, `-Ldir` and `-lname`.
Link items retain order and repetitions. Output, target, phase and forwarding
restrictions still apply, including fixed unoptimized bitcode flags.

### Errors and side effects

- Success exits 0. Source or execution failure exits 1. For example, an
  unreadable check input writes a requested failure report with stage
  `load`. A directory filter matching nothing yields an empty case list,
  zero totals and one `no_tests` diagnostic on stderr.
- Usage errors exit 2 without publishing a report, depfile or artifact.
  Invalid or conflicting import directories can fail during common
  processing before a report is enabled. A missing `-I` operand is usage.
- A selected JSON diagnostic goes to stdout. Text diagnostics use stderr.
  Stats and verbose output also use stderr. The common pass pre-scans for
  JSON, skipping literal operands. A test driver option error such as
  `test missing.xlls --bad --json` still uses text. An earlier common
  failure such as `test -D --filter --json --json` uses JSON.
- `check FILE --report --json` writes a file named `--json` and leaves
  stdout empty. `inspect FILE --refs --json` reports a missing name as
  JSON. `test DIR --filter --json` consumes the string as filter text.
  Appending a second `--json` selects the result format.

### Inspection order experiment

Run `inspect --no-config` with each ordering of four groups.
**S** is `tests/suite/driver/answer.v1.xlls`, **R** is the adjacent pair
`--refs @main`, **T** is `--tests` and **J** is `--json`.
All 24 orders were exercised. Every rejection reported
`unexpected_arguments` and left the other stream empty.

| Observed result | Orders |
|---|---|
| 0, JSON stdout with target `@main` | SRTJ |
| 2, JSON stdout | STRJ, RSTJ, RTSJ, TSRJ, TRSJ |
| 2, text stderr with S first | SRJT, STJR, SJRT, SJTR |
| 2, text stderr with R first | RSJT, RTJS, RJST, RJTS |
| 2, text stderr with T first | TSJR, TRJS, TJSR, TJRS |
| 2, text stderr with J first | JSRT, JSTR, JRST, JRTS, JTSR, JTRS |

## Intended changes for CLI2 and CLI3

The [native argument contract](../tooling.md#native-argument-order) now
implements these changes. The first column of results records the baseline.
The regression fixtures follow the implemented behavior.

| Input or rule | Current | Intended |
|---|---|---|
| Inspection orders above | 1 of 24 succeeds | All 24 produce the same successful JSON. Repeat with `--refs=@main`. |
| `check --json FILE`, `expand -o out.ll FILE` | Usage errors | Accept option groups on either side of the source. Keep command first. |
| Long value options | Only `--emit` accepts both spellings | Accept an adjacent word or split at the first `=`. Preserve embedded equals such as `--clang-arg=-march=native`. |
| `--refs -Dflag @main` or `--function -Dflag @main` after a source | Compaction silently supplies `@main` | Diagnose the missing adjacent operand. |
| `inspect FILE --bad -D --json`, `build FILE --bad --target=` | Later common error wins | Report `unknown_option` first. Validate relationships after individual arguments. |
| `test FILE --bad --json` | Usage text on stderr | Usage JSON on stdout, exit 2, no report |
| `--tests` before `--refs NAME` | Rejected | Accept either order. Require references, reject repeats and conflicting modes. |

Use one iterator for the successful pass and for locating an unconsumed
`--json` in the remaining arguments after failure. The failure scan runs
no handlers, reads no files and enables no sidecars. Preserve a selector
already seen. Unknown options never take an inferred operand.

- Ordinary values for `--refs`, `--symbol`, `--function`, `--target`,
  `--define` and `--emit` leave a following switch available.
- Literal values for `--filter`, `--report`, `--depfile`, `--dep-target`,
  `--link-input`, `--clang-arg`, `--link-arg`, `-I` and `-o` consume the next
  word even if flag-like. Apply each option's validation afterwards.
  Distinguish an absent value from an empty one. An empty filter matches
  all descriptions. Empty selectors are invalid.

Retain short spellings and command restrictions. Direct machine options
and wider optimization support are separate work.

## Directory replay and warm baseline for CLI4

The [test loop](../../stage-2/xllc.xlls) copies `argc` pointers and calls
`@cli.run` once per discovered root, including roots without matching tests.
Discovery happens once. An empty directory or a single file takes one pass.
For [the three-root fixture](../../tests/suite/inline/selection/roots),
both filters below therefore take three copies, three JSON pre-scans,
three common passes and three driver parses. With seven argv entries
including the executable and `--no-config`, that copies 21 pointers.
Three stats sections confirm three contexts even on a miss. The matching
filter runs three cases in two executables. CLI4 should retain those
contexts and totals with one parse and no argv copies.

Measured on Darwin arm64, LLVM 22.1.8, ordinary `make build`. From
`build/cli1`, use absolute executable and fixture paths. Pass
`--no-config` immediately after the command. Time a fresh process with
both streams captured, one warm-up then 11 elapsed samples per row.
Median peak RSS uses five separate Darwin `wait4` observations with output
discarded. The matching run includes tool and test execution, so it
cannot isolate parser cost.

| Arguments after command and isolation flag | Exit | Median ms (min–max) | Median RSS bytes |
|---|---:|---:|---:|
| `inspect` with SRTJ above | 0 | 4.44 (3.96–5.09) | 2,523,136 |
| `test` with roots, `--filter STATS --json` | 1 | 7.56 (4.36–9.04) | 2,048,000 |
| `test` with roots, `--filter --stats --json` | 0 | 737.20 (638.19–1380.53) | 47,267,840 |

## CLI4 review

The [command entry point](../../stage-2/xllc.xlls) retains the parsed
invocation through the final root. Directory candidates borrow the validated
mapping array, definitions, feature cache, filter and ordered flag and link
vectors. Each starts with a copy of the original target profile before its
own header is read. Project bytes enter a fresh input index for each root.
Tool buffers, link inventories, workspaces, diagnostics and timing stay local.
The invocation releases the mapping array after all borrowers finish.

For both three-root filters above, temporary entry counters in expanded IR
with one additional `-I` directory measured one call each to `@cli.parse`,
`@driver.option` for the filter, `@roots.add`, `@project.apply` and
`@tests.discover`. There were three root executions, three workspace
cleanups and four context teardowns including the invocation. No argv copy
remains. The [directory cases](../../tests/suite/inline/plan/cases.tsv)
check empty selection, a rejected directory report and a foreign target
before and after two native roots.

Across `cli.xlls`, `xllc.xlls`, `commands/{arguments,driver,test_plan,usage}.xlls`,
`context.xlls` and `source/input.xlls`, CLI1 to CLI4 went from 1,137 to
1,185 nonblank, non-comment lines. Function definitions increased from 41
to 52 and `&while` loops decreased from 16 to 13. The extra code separates
decoding, option validation and lifetime management. The main maintenance
cost is the explicit list of settings borrowed in `@command.root`.
When adding settings, decide whether each belongs to the invocation or
must be recomputed after target selection. Keep mutable tool state local.

### Paired warm comparison

Using the CLI1 method and fixtures above, alternate CLI3 and CLI4 in each
pair. Times include process startup. RSS is in bytes. Both streams and
exit status matched within every pair.

| Command | CLI3 median ms (min–max) | CLI4 median ms (min–max) | CLI3 median RSS | CLI4 median RSS |
|---|---:|---:|---:|---:|
| Inspect SRTJ | 5.19 (4.72–22.28) | 5.53 (4.54–7.12) | 2,539,520 | 2,539,520 |
| Directory miss | 5.16 (4.51–5.55) | 5.11 (4.65–9.48) | 2,048,000 | 2,048,000 |
| Directory match | 870.62 (671.76–2364.30) | 748.85 (649.92–1032.00) | 47,546,368 | 47,644,672 |

The directory miss changed by 0.05 ms with identical median RSS. The
matching run used 96 KiB more at the median. Tool timings varied too
widely to attribute a speedup to parsing. The repeatable improvement is
one parse regardless of the number of roots.

Both spellings of `--refs` passed all 24 orders on the original input and
on a root with a test-only reference. CLI3 and CLI4 agreed on stdout,
stderr and status for 90 usage-error probes and five directory commands.
The mixed-target fixture preserved both native passes and the failing
overall status in either order. AddressSanitizer passed 26 cases across
`inline/plan`, `inline/selection` and `modules/project` on Darwin with
leak detection disabled.
