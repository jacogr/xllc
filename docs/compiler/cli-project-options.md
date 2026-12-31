<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native CLI and project options

Implementation plan for [#1326](https://github.com/jacogr/xllc/issues/1326).
Examples describe the agreed design. See [current driver behaviour](../driver.md)
and [project roots](../inputs.md#project-roots) for shipped options.

Ragnaröx currently scans source headers to choose machine arguments. XLLC
already selects a target for each root. Let the project supply defaults and
use that selection directly. Keep environment policy and orchestration in
the build system. Leave the Python bootstrap and compiler release flags alone.

## One invocation

Keep the command first. Parse the original argument vector once on success,
without copying or compacting it. Each option and its operand form one group.
Accept groups in any order and keep the order of linker inputs and forwarded
arguments. Require one source for source commands. Preserve help and version.

```sh
xllc inspect --json --tests --refs=@helper root.xlls
xllc inspect root.xlls --refs @helper --tests --json
xllc expand -o result.ll --function @run main.xlls
xllc test --filter=--json tests --json
```

All 24 permutations of the four inspection groups above should agree.
A shared iterator splits long value options at the first equals sign or
consumes the adjacent argument. A missing value differs from an empty one.
Keep existing short forms. Flags such as `--json` take no value.

| Operand | Options | Separate value |
|---|---|---|
| Ordinary | `--refs`, `--symbol`, `--function`, `--target`, `--define`, `--emit` | Leave a following flag unconsumed and report a missing value |
| Literal | `--filter`, `--report`, `--depfile`, `--dep-target`, `--link-input`, `--clang-arg`, `--link-arg`, `-I`, `-o` | Consume the next argument even if it looks like a flag |

Apply each handler's validation after decoding. Keep forwarding restrictions.
`--filter=` selects the empty substring. Reject empty selectors. The former
`--refs -Dfast @foo` compaction accident becomes a missing operand.
Report individual errors in argument order. Validate relationships afterwards,
including exclusive inspection modes, `--tests` requiring `--refs`, mapping
and depfile prerequisites, and command-specific output restrictions.

Accept one `--json` anywhere on inspect, check and test. On early failure,
use the same iterator to find any remaining unconsumed format flag without
running handlers, reading sources or publishing reports. Preserve usage
status 2 and stream contracts. `--refs --json` produces a JSON error.
`--filter --json` consumes the string as a filter. A second `--json` then
selects JSON output. Unknown options never consume a guessed operand.

Invocation storage owns normalized CLI values, project strings, definitions,
validated import mappings and resolved settings through the last report.
Discover test paths once. Start each root from the original CLI profile,
with fresh diagnostics, workspaces, timing, dependency tracking and output
state. Keep directory ordering, filtering, empty selection, totals and
failure status. A directory cannot use a single-file report. Never share
mutable driver buffers through a shallow plan copy.

## Eager options, per-root selection

```jsonc
{
    "roots": ["lib=vendor/xllc-lib/lib"],
    "defaults": ["-O3", "-Dfusion"],
    "targets": {
        "linux-x86_64": ["-march=x86-64-v3", "-mtune=generic", "-Dsimd"],
        "linux-aarch64": ["-march=armv8.2-a+sha3", "-mtune=generic"]
    }
}
```

Keep nearest-file discovery, existing root overrides and JSONC diagnostics.
`{}` stops parent discovery. `--no-config` bypasses discovery. Preserve
isolated fixture invocations and explicit Make roots. Ordinary user tests
inherit the project. Validate the entire file once, including unused targets
and overridden values. Reject duplicate keys, unsupported families and
malformed values at the original locations. Store one option per decoded
string. No shell expansion, arbitrary forwarding, wildcards or inheritance.
Leave CPU model support to the selected Clang invocation.

| Family | Configuration | Resolution |
|---|---|---|
| Optimization | `-O0`, `-O1`, `-O2`, `-O3`, `-Os`, `-Oz` | One per layer, builtin O0, explicit O0 overrides |
| Machine | `-march=`, `-mcpu=`, `-mtune=` with nonempty values | Reject repeated selectors within one layer. Replace the whole group on any selection in a higher layer |
| Definitions | `-Dname` with existing identifier rules | Ordered union, first occurrence owns the name, no undefine |

Use builtin, project defaults, matching target, then CLI in increasing
priority. Accept those families directly on all five native source commands.
Keep `native` machine values CLI-only and retain existing target triple rules.
Normalize direct machine options and supported forwarded `-m` arguments into
one group, preserving order. Even a CLI tune alone replaces the configured
group. Other forwarded arguments do not suppress it. Only build and test use
the optimization level for optimization. Check retains its verification path.

Prepare one immutable fallback and one effective record per configured
entry. Borrow stable strings. A single optimization origin and machine
origin suffice. Record the ordered definition count after defaults and
after the target to recover origins by index. Keep the existing set lookup.
Do not append selected definitions to the invocation-wide CLI set.

After header resolution, match the exact canonical OS and architecture before
feature discovery, guards and test filtering. Apply the same rule to implicit
hosts, authored triples and explicit CLI targets, including cross-compilation.
Linux GNU and musl share a key. Darwin versions share a key. Wasm uses
`unknown-wasm32`. Unmatched and opaque targets use the fallback. Preserve
triple conflict checks and host execution restrictions. Selection never
authorizes running a foreign executable.

## Clang and inspection

Use the effective machine group once in the feature query and applicable
backend commands. Fingerprint the actual query arguments. Changes to
optimization and definitions alone must not trigger feature probes. Preserve
the current eager cache and avoid additional Clang launches.

Allow validated machine options for unoptimized bitcode. Keep
`-Xclang -disable-llvm-passes`, reject unrelated forwarding and preserve
authored attributes. Leave automatic function attributes out. In local
Apple Clang 21 and upstream Clang 22 probes, plain vector IR produced
identical O0 bitcode for different CPU selections. An AVX2 guard changed
the selected source. Later Clang code generation still needed compatible
flags to produce the intended instructions. Document this consumer contract
and recommend direct object emission for a completed machine selection.
Keep `make verify` comparing the two native generations with the existing
explicit roots and `--no-config`.

For the example above, a Linux x86-64 inspection with
`-O2 -march=native -Dtrace -Dsimd` includes these fields.

```json
{
  "settings": {
    "target": {"os":"linux","arch":"x86_64","triple":"","pointer_width":64,"origin":"host"},
    "optimization": {"value":"O2","origin":"cli"},
    "machine": {"args":["-march=native"],"origin":"cli"},
    "defines": [
        {"name":"fusion","origin":"defaults"},
        {"name":"simd","origin":"target"},
        {"name":"trace","origin":"cli"}
    ]
  }
}
```

Target origins are `host`, `source` and `cli`. Settings use `builtin`,
`defaults`, `target` and `cli`. Show the effective settings alongside roots
in full and focused JSON once resolved. Keep successful focused text concise
and add a compact summary to full text. Preserve existing report schemas
and early errors. Omit partial settings, discarded values and macro dumps.

## Delivery and review

| Issue | Requires | Work |
|---|---|---|
| [CLI1](https://github.com/jacogr/xllc/issues/1327) | Start | Capture CLI behaviour and the intended compatibility changes |
| [CLI2](https://github.com/jacogr/xllc/issues/1328) | CLI1 | Share operand decoding and select JSON on parse failure |
| [CLI3](https://github.com/jacogr/xllc/issues/1329) | CLI2 | Unify native command parsing and allow option groups in any order |
| [CLI4](https://github.com/jacogr/xllc/issues/1330) | CLI3 | Parse once per invocation and isolate each test root |
| [TC1](https://github.com/jacogr/xllc/issues/1331) | CLI4 | Accept direct CPU flags and optimization levels across native commands |
| [TC2](https://github.com/jacogr/xllc/issues/1332) | TC1 | Allow machine selection for unoptimized bitcode and verify later code generation |
| [TC3](https://github.com/jacogr/xllc/issues/1333) | CLI4 | Parse and validate project defaults and target option arrays |
| [TC4](https://github.com/jacogr/xllc/issues/1334) | TC2, TC3 | Resolve effective settings eagerly and select by normalized target per root |
| [TC5](https://github.com/jacogr/xllc/issues/1335) | TC4 | Keep feature discovery, cache identity and Clang execution consistent |
| [TC6](https://github.com/jacogr/xllc/issues/1336) | TC5 | Expose effective settings and origins through inspect and reports |
| [TC7](https://github.com/jacogr/xllc/issues/1337) | TC6 | Validate project options against Ragnaröx and review adoption |

1. Review CLI1's baseline and deliberate compatibility changes before
   replacing the parser. TC2 experiments can run alongside CLI1.
2. After CLI4, compare complexity, warm directory timings, memory, diagnostic
   streams and selection order. Require the full suite and `make verify`
   before TC1 and TC3 proceed in parallel.
3. Review TC2 bitcode compatibility and TC3 validation before TC4. Review
   TC4 ownership, overrides and per-root isolation. Keep new configuration
   acceptance behind working integration through TC5. Use draft or stacked
   changes where needed so no release silently ignores settings.
4. Check cold and warm caches, argv and guard parity, filtered and reordered
   roots, report and inspection output through TC6. Use data-only fixtures.
   Review the TC7 read-only Ragnaröx comparison before wider adoption.

[Named profiles](https://github.com/jacogr/xllc/issues/1338) are deferred until after TC7.
No dedicated debug or release switches are planned here.
