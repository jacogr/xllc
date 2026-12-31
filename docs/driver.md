<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native build driver, reports and performance

The native [command contract](tooling.md) covers verification, compilation and linking. Python retains one build command with optional [depfile output](inputs.md#reports-and-make).

See the [Clang migration plan](compiler/clang-plan.md) for the direct compilation contract and the independent Wasm and general target work.

The [compiler checkout](tooling.md#compiler-checkout) supplies its three roots through `xllc.jsonc`. Use `--no-config` to bypass discovery on native commands. Use `-I DIR` or `-I name=DIR` to supply existing [module directories](bindings.md#logical-binding-keys) to native source commands and Python `build`. Both accept the joined forms `-IDIR` and `-Iname=DIR`.

## Verification

The shared compiler root selects the [host implementation](compiler/architecture.md#v1-host-selection). Reuse module preparation and mapped expansion. Both commands feed expanded IR to [Clang](tooling.md#clang-ir-verification) through the [shared IR stream](../stage-2/ir_stream.xlls). Check runs Clang once with `-x ir - -Xclang -v -O0 -c -emit-llvm -Xclang -disable-llvm-passes -Xclang -emit-llvm-only -o -`. O0 bitcode uses the same invocation without the final `-Xclang -emit-llvm-only` pair. Other builds use the selected optimization level and product with the same IR reader. Preserve all stderr until translation and optional retention. Parse only recognized location prefixes and severity. Translate through the final output mapping, retain the original LLVM message and mark unmapped generated locations explicitly. Keep unlocated verifier text whole without inventing a source position. Distinguish launch and system failures, signals and ordinary rejected IR. Keep stable symbolic codes and structured facts. Recognize tool line and byte column positions, checking range before searching the output map. Test line boundaries, tabs, UTF-8, CRLF, EOF and generated instructions. Include attempted executable and configuration in tool failures. Parser and verifier rejections use `llvm_rejected_ir` or `llvm_generated_ir`. Backend and linker failures record the failing stage and selected executable. A successful check is silent. JSON uses the same diagnostic data and exit status. Publish verified bitcode only after complete tool success and successful stream finalization.

## Target feature cache

After selecting the root target, native `inspect`, `expand`, `check`, `build`
and `test` look up `.xllc-cache/features/<fingerprint>.txt` under the current
working directory. On a miss they run `clang -dM -E -x c /dev/null` with
the selected target, applicable SDK and ordered machine options. This happens
even for source without [feature guards](inputs.md#host-guards). Help, version
and the Python bootstrap skip discovery.

The fingerprint includes host defaults for an implicit target, the selected
driver spelling, its search path for a bare name, and the query arguments.
The [project options](inputs.md#project-options) and CLI resolve once for
each profile. Every root selects its own record before feature lookup, test
filtering and includes. The query and compilation use the same ordered
machine arguments exactly once. The linker receives no extra machine flags.
Pass the same machine options to each command. For example, use
`-march=x86-64-v3 -mtune=generic` with an x86-64 Linux target. Each of
`-march=`, `-mcpu=` and `-mtune=` takes one nonempty value and can appear
once. Direct and forwarded forms such as `-march=native` and
`--clang-arg=-march=native` count as the same selector. Clang validates
CPU support. Other supported machine options still use `--clang-arg`,
and all keep their command-line order. Unoptimized bitcode accepts
these machine options and keeps LLVM passes disabled.
XLLC definitions, optimization levels and link flags do not select features.
The inventory contains raw predefined macros followed by a completion marker.
A missing marker triggers a fresh query. Explicit targets that must clear
Apple environment variables use `/usr/bin/env -u` for the probe alone. Use only a trusted working
directory and toolchain. Remove `.xllc-cache` after replacing a toolchain
in place, changing implicit SDK settings or moving a native build to another
CPU. This checkout’s `make clean` also removes the cache.

A successful query publishes a complete file by atomic rename. Concurrent
cold commands can each probe. A read-only directory permits in-memory use.
Failed queries leave no new entry. Commands that never evaluate a feature
guard can continue without an inventory. Compilation and linking still run
as usual. The setup query is outside the compile and link invocation list.

## Output and tool selection

The [native build planner](../stage-2/commands/driver.xlls) selects the output kind, optimization level and host driver. All six formats support all six optimization levels. The default executable build compiles one object and links it in a second Clang invocation.

Use `--emit=KIND` or `--emit KIND` once. Build options may appear before or after the single source argument. A filename such as `src/answer.v1.xlls` gives `answer.v1.bc` in the working directory with `--emit=bc`, or `answer.v1` with no options. A leading dot alone does not introduce an extension. An explicit format preserves an explicit output name verbatim.

A nonempty `CLANG` supplies one executable name without shell processing. Otherwise a nonempty `LLVM_BIN` supplies the directory, falling back to `clang` on `PATH`. On Darwin, set `SDKROOT="$(xcrun --show-sdk-path)"` if Clang needs an explicit SDK. Backend compilation uses `-isysroot` and linking uses both `-isysroot` and `--sysroot=` to match Make. Check and native O0 bitcode retain fixed frontend flags. Linux ignores `SDKROOT`. An explicit `--target=TRIPLE` or initial root triple selects the same [target profile](inputs.md#host-guards). Compilation and linking each receive one normalized triple. Explicit compilation also uses that spelling in the IR. An unexpected Clang override produces `target_mismatch`. The usual implicit host selection can still fill in a missing triple.

Only implicit native and registered host-compatible profiles may link native executables. The current native registry covers Linux GNU on x86_64 and aarch64 and versioned macOS on Apple silicon. The OS and architecture must both match. Musl and unspecified Linux environments require non-linking output. Freestanding Wasm uses its own module format. An incompatible CLI request fails during planning. A source-selected target gets the same check during root loading.

On Darwin, the single-shot compiler clears Apple deployment settings before selecting Clang for an explicit target. Only compatible Darwin builds retain the host SDK. ARM64 compilation requires macOS 11 or later because Clang silently raises earlier deployments to 11. Inspect and expand still accept older versions. The same explicit deployment version reaches both the object and executable through the target argument. Without a target, Clang keeps its usual deployment defaults.

```sh
xllc build main.xlls -o main.bc
xllc build main.xlls -O2 -o main.bc --report result.json
xllc build main.xlls -Os -o main.ll --save-temps
xllc build main.xlls -O2 -o main.o
xllc build main.xlls -O2 --link-input support.o -Llib -lfoo -o main
xllc build main.xlls --emit=exe -o application.bin --save-temps
```

An explicit `--emit` wins. Otherwise infer from the destination. With no destination, derive the basename in the working directory and append the selected suffix, defaulting to executable. Reject unknown suffixes without an explicit format, unsupported targets and accidental input/output collisions. Keep existing `expand` for the authored raw expansion without external tools.

| Emit | Suffix | Compilation |
|---|---|---|
| bc | .bc | Clang -c -emit-llvm with LLVM passes disabled at O0 |
| ll | .ll | Clang -emit-llvm -S for verified, optionally optimized IR |
| asm | .s | Clang -S |
| obj | .o | Clang -c |
| wasm | .wasm | Generate an object then invoke Clang to link a freestanding module |
| exe | none | Generate an object then invoke Clang separately to link |

For host assembly, relocatable objects, textual LLVM and optimized bitcode the [Clang stage](../stage-2/commands/clang.xlls) reads expanded LLVM text from stdin using `-x ir -`. Clang sets the host triple and data layout before optimization. It writes to a staged descriptor with `-o -`. For example, on a host with eight-byte alignment for `i64`, `-O2` folds the size of `{ i8, i64 }` to 16. Raw `expand` preserves the symbolic size expression.

For host formats, a single Clang invocation handles optimization and code generation. Use `--emit=asm` to inspect assembly or `--emit=obj` to produce a relocatable object. Link externally with the host toolchain and its usual SDK and library flags.

```sh
xllc build main.xlls -O2 -o main.s
xllc build main.xlls -O2 -o main.o --save-temps --report result.json
clang main.o -o main
./main
```

Default to `-O0`. Accept -O1, -O2, -O3, -Os and -Oz. Forward to the target-aware Clang compilation step. Check host layout before layout-dependent optimization, particularly on padded records. No separate opt or llc dependency. Keep host selection consistent with Make, respect a CLANG override, then LLVM_BIN and PATH and the configured SDK. Leave startup objects, system libraries and linker selection to Clang. Defer other cross-linking, shared and static library outputs, LTO, sanitizers, debug generation, profiles, custom passes and object caching.

The native [link stage](../stage-2/commands/link.xlls) passes the generated object first, then each `--link-input PATH`, `-Lpath` and `-lname` in command-line order, including repetitions. Use joined library names and search directories. Quote paths containing spaces. Prefix a filename starting with `-` or `@` with `./` so it cannot be interpreted as a driver option or response file. Relative paths resolve in the command working directory. Library search flags require native executable output.

Remove `&link "foo"` and `&link file "libfoo.a"` from source files and [catalogues](bindings.md#linking-and-provenance). The `retired_link` diagnostic points to the directive. Pass `-Llib -lfoo` for library search or `--link-input lib/libfoo.a` for a specific archive. Resolve the archive path from the build working directory. Imports and callbacks add no link arguments.

Reports list distinct canonical object and archive paths in `link_inputs` in first argument order. The front end never loads or hashes the linked files. [Make dependencies](inputs.md#reports-and-make) include explicit paths and their symlink spellings. Library search stays with the host linker. For example, when `support.o` calls a function in `libhelpers.a`, put the library after the object.

```sh
xllc build main.xlls --link-input support.o -Llib -lhelpers -o main
xllc build main.xlls --link-input support.o --link-input lib/libhelpers.a -o main
```

## Freestanding Wasm modules

Select `wasm32-unknown-unknown` with `--target` or the initial root triple. Use an output ending in `.wasm` or pass `--emit=wasm`. The latter defaults to the source basename with a `.wasm` suffix. The default executable mode remains native. Use `--emit=obj` to stop before linking.

Install a matching `wasm-ld` on Clang's search path. The second Clang invocation uses the same triple with `-nostdlib -Wl,--no-entry -Wl,--export-memory`. It exports linear memory without startup files, libc or a required `main`.

- Use [LLVM Wasm attributes](tooling.md) for individual host imports and named function exports. A misspelled unresolved call fails the link. An XLLC function alias adds a source name without changing the Wasm export.
- Pass `--link-arg=-Wl,--export=start` for a required physical symbol or `--link-arg=-Wl,--export-if-defined=web_complete` to retain an optional definition. Repeat the entire option per export. Additional comma fields, blanket imports and other linker flags are rejected.
- Pass `--link-input PATH` for Wasm `.o` files and `.a` archives. The driver preserves their order alongside export flags and tracks explicit paths in the report and Make rule.

## Forwarding arguments and inspecting invocations

Use `--clang-arg=ARG` for LLVM emission or host code generation and `--link-arg=ARG` for the separate Clang link driver. Repeat the flag for each self-contained option. Use an equals sign or a separate value as described in [native argument order](tooling.md#native-argument-order). Quote values containing spaces. The driver forwards the value verbatim as one argument without shell expansion. Clang can interpret its own syntax, including the commas in `-Wl,`.

```sh
xllc build main.xlls -O2 --clang-arg=-g --clang-arg=-fno-omit-frame-pointer -o main.o
xllc build main.xlls '--link-arg=-Wl,-rpath,/opt/example libs' -Llib -lhelpers --verbose -o main
```

Compilation options follow the driver options in occurrence order. Link options keep their position relative to `--link-input`, `-L` and `-l` after the generated object. For `-O0` bitcode, only validated machine options can pass through `--clang-arg`. See [machine selection for bitcode](tooling.md#native-bitcode-builds) before compiling that output. An object build rejects `--link-arg`.

Use trusted toolchain configuration. The [option checks](../stage-2/commands/forward.xlls) reserve the input files, output path, optimization level, phase, target, deployment version and SDK for xllc. These restrictions also apply to linker options inside `-Wl,` lists. Positional files, response files, help and completion actions such as `--help-hidden` and `--autocomplete=`, options such as `-o`, `-x` and `-c`, indirect switches such as `-Xclang`, and linker output overrides such as `-Wl,-o,other` are usage errors. Supply objects with `--link-input`. These checks do not sandbox Clang or its linker.

Add `--verbose` once to a build. Immediately before each tool launch the driver writes one JSON object with `stage` and `argv` to stderr. For example, a direct bitcode build using PATH prints a single line.

```json
{"stage":"compile","argv":["clang","-x","ir","-","-Xclang","-v","-O0","-c","-emit-llvm","-Xclang","-disable-llvm-passes","-o","-"]}
```

The same JSON escaping preserves argument boundaries in command reports. Diagnostic messages, saved workspace notices and requested statistics also use stderr. Verbose output leaves stdout unchanged. If a verbose write fails, the driver skips that invocation and preserves the prior output. A failed launch still has a verbose record. Use `--report` for process outcomes and durations.

## Saved workspaces

```sh
xllc build main.xlls -o main.bc --save-temps --report result.json
```

Native builds stage in a [private workspace](../stage-2/commands/workspace.xlls) named `.xllc-XXXXXX` beside the destination. With `--save-temps`, stderr identifies the directory as soon as it is created. If the notice fails, the driver stops before starting a tool or replacing either public file. Private staging uses same-directory hard links to claim unoccupied names without overwriting unexpected files. A complete expansion is saved as `expanded.ll`. Clang writes directly to the selected `compiled.*.partial` file. The driver requires a supported frontend identity, successful exit and nonempty output. It checks the raw LLVM or Darwin wrapper header for bitcode. Synchronization and close must succeed before the driver removes the partial suffix. A linked build keeps `compiled.o` and links to `linked.partial`. The driver reopens the linker result, checks for a nonempty native executable or a version 1 Wasm header, synchronizes it and promotes it to `linked`. Publication moves only the final artifact to the destination, preserving the linker’s permissions. A failed rename leaves the completed artifact in the saved workspace.

Every retained workspace includes `build.json` with the full version 2 command report, including statistics and the function records available after expansion. A source load failure can leave just this report, with an empty artifact map and no invocations. There is no separate `stats.json`. Add `--stats` to print the human summary too.

The absolute `artifact_base` is the command working directory. Resolve relative values in `workspace`, `artifacts` and each invocation's `stderr` against this base, even when the report lives elsewhere. `artifacts.expanded`, `artifacts.bitcode`, `artifacts.ir`, `artifacts.assembly`, `artifacts.object`, `artifacts.wasm` and `artifacts.executable` identify files actually created. An incomplete file keeps the `.partial` suffix. A linker that deletes its failed output leaves no linked artifact entry.

Each attempted stage saves its captured stderr bytes before releasing the process buffer. Even an empty capture produces a zero-length file. A launch failure records its operation and errno separately. The raw file contains no driver diagnostics or verbose records. Failure to save a requested stream stops the build before publication and preserves the earlier output and dependency rule. The report retains the actual tool status and uses `captured` when no stream file could be saved.

Without retention, the driver moves the completed artifact to an exclusive sibling staging name and removes the workspace before publishing the Make rule or primary output. If an unexpected entry prevents directory removal, the driver reports its location and leaves the entry and both prior destinations intact.

| Resource | Rule |
|---|---|
| expanded.ll | Exact complete expansion |
| compiled.bc, compiled.ll, compiled.s, compiled.o, linked | Only when produced by the selected pipeline |
| compile.stderr, link.stderr | Raw captured tool bytes including failures. Keep launch metadata separate |
| build.json | Complete [report](#reporting) including statistics and retained paths |

To replay a compilation, run the recorded `compile` argument vector from its `cwd` with the same environment. Feed `artifacts.expanded` to stdin and capture stdout in a fresh file. For an executable, compare the result with `artifacts.object`. A separate link replay needs the original libraries and a fresh output path in place of the recorded `-o` destination.

Keep the directory private. Arguments, source paths and raw tool output may contain sensitive information.

## Reporting

`--stats` prints a human summary to stderr. `--report PATH` writes a machine report for inspect, expand, check or build. Preserve ordinary stdout and the existing inspect/check JSON contracts. With both `--save-temps` and `--report PATH`, the driver serializes the operation once after the command timer stops. It attempts to publish the same bytes independently to `build.json` and the explicit destination. If either write fails, the command emits `report_write_failed` and exits with status 1. The other copy still describes the original operation, including any successful publication. An earlier build failure also keeps its original diagnostic and failed stage.

An illustrative failed report, abbreviated to show the envelope, follows.

```json
{
  "version": 2,
  "command": "build",
  "source": "main.xlls",
  "defines": [],
  "output": "main",
  "emit": "exe",
  "optimization": "O2",
  "success": false,
  "failed_stage": "link",
  "artifact_base": "/work",
  "workspace": ".xllc-a8F2kL",
  "artifacts": {"expanded": ".xllc-a8F2kL/expanded.ll", "object": ".xllc-a8F2kL/compiled.o"},
  "invocations": [
    {"stage":"compile","cwd":"/work","argv":["clang","-x","ir","-","-Xclang","-v","-O2","-c","-o","-"],"stdin":"expanded_ir","stdout":"staged_object","exit_code":0,"duration_ns":61000,"stderr":".xllc-a8F2kL/compile.stderr"},
    {"stage":"link","cwd":"/work","argv":["clang",".xllc-a8F2kL/compiled.o","-o",".xllc-a8F2kL/linked.partial"],"exit_code":1,"duration_ns":9000,"stderr":".xllc-a8F2kL/link.stderr"}
  ],
  "stats": {"timing_ns":{"compile":61000,"link":9000,"total":174000}}
}
```

Include [inputs and completeness](inputs.md#reports-and-make), existing structured diagnostics and available stats. Omit inapplicable stages and fields. Record ordered argv and working directory, redirections, duration and the actual process outcome (exit code, signal or failed operation and errno). Record retained stderr paths instead of embedding raw byte streams. Treat reports as potentially sensitive because paths and arguments may include private data. Keep result metadata alive after releasing process buffers. Use the same stats object for hand-written and machine summaries. Group numeric fields under `sources`, `declarations`, `expansion`, `memory` and `timing_ns`. The report includes a `functions` array of structural records when expansion ran.

### Compile definitions

Native `inspect`, `expand`, `check`, `build` and `test` accept repeatable
`-Dname` and `--define=name` options. Each name must match the ASCII pattern
`[A-Za-z_][A-Za-z0-9_]*`. Supply the name in the same argument, without
a value. Names are case-sensitive and apply to the entire invocation,
including dependencies and all selected test roots.

For example, `xllc check main.xlls -Dtrace --define=Trace -Dtrace --report run.json`
records `"defines":["trace","Trace"]`. The report and retained `build.json`
list distinct names in first-seen order, or `[]` when none were supplied.
Definitions do not create constants, substitute text or pass options to Clang.
Use [`&cfg(define = "trace")`](inputs.md#host-guards) to select module declarations or [body statements](inputs.md#guarded-statements).
`-Dtest` does not enable test mode. Include the definition set in your build
settings. Changing a flag can change generated code even when every path in
the depfile stays the same.

### Version 2 command reports

Use one `--report PATH` on any native source command, before or after the root, alongside `--json` where supported or `--stats` on any command. The argument after `--report` or `-o` is a literal filename. Keep the report private because paths, diagnostics and tool arguments can expose local information.

```sh
build/xllc inspect stage-2/xllc.xlls --json --report build/inspection.json >build/interfaces.json
build/xllc expand stage-2/xllc.xlls --report build/expansion.json -o build/compiler.ll
build/xllc check --report build/check.json stage-2/xllc.xlls --stats
build/xllc build stage-2/xllc.xlls -o build/compiler.bc --report build/translation.json
```

The report is one UTF-8 JSON object. The command keeps its normal stdout, stderr and status when the report succeeds. Usage errors exit with status 2 before writing a report. A report failure adds `report_write_failed` on stderr and exits with status 1. Publication uses a private temporary file beside the requested destination and a final rename. Choose a separate writable file for the report. The compiler checks loaded sources, missing dependencies, command output and redirected standard streams. It follows dangling link chains and compares missing names inside a temporary private sibling directory so the filesystem determines case and Unicode equivalence. Linux stream checks use /proc/self/fd. Report failure leaves the command's publication outcome intact.

- `version` is 2. `command`, `source` and optional `output` preserve argument spellings. Build records the selected `emit`, `optimization` (for example `O0`) and explicit or derived `output`. Expand sets `emit` to `ll`. `success` and `diagnostics` use the [command JSON contract](tooling.md). Failures include `failed_stage`.
- After target selection, `settings` matches [inspection settings](tooling.md#effective-settings), including on later failures. The existing top-level `target.pointer_width` remains a string, `defines` remains an array of names and build `optimization` remains a string. Check still verifies at O0 regardless of the resolved level.
- `sources_complete`, `hash_algorithm` and [ordered inputs](inputs.md#reports-and-make) describe the loaded prefix. Each optional `site` or `include_site` contains a source index and a half-open byte `range`. The root omits both. An input with `catalogue: true` participated in a catalogue walk, possibly also as ordinary source. Angled imports use ordinary physical source paths and hashes. A missing catalogue or fragment leaves `sources_complete` false. A missing implementation archive leaves it true.
- Version 2 removes the optional version 1 `link_requirements` field from every command report, including saved `build.json`. Consumers should branch on `version` and take library choices from the build configuration. For an attempted link, read the link invocation’s `argv` for the actual order and repetitions. The optional `link_inputs` array still lists distinct canonical paths of resolved explicit files in first-use order. It excludes library searches.
- An optional top-level `findings` array uses the [diagnostic record format](tooling.md#structured-diagnostic-data) for non-fatal storage observations. It is omitted when empty. A report can contain both findings and errors. Only the original command outcome determines `success` and `failed_stage`.
- `stats` contains `sources`, `declarations`, `memory`, the diagnostic count, `timing_ns` and, when available, `expansion` and `analysis`. The command timer stops before serialization. Both `--report` and `--save-temps` enable payload fingerprints and individual function records.
- When expansion ran, `functions` lists committed definitions in order, even after recovery. Each row has a name, name location, byte counts for header, allocations, prologue, body and deferred literals, and counts of temporaries and labels. Deferred bytes belong to the module literal total.
- The additive version 2 field `output_range` is a zero-based, half-open byte pair `[start, end)` in expanded LLVM IR, including `expanded.ll` from a saved build. Its length is `header + allocations + prologue + body`. Ranges are ordered and disjoint. They exclude deferred globals, prototypes and discarded definitions. The existing `location.range` still selects the authored name. Older reports can omit `output_range`.
- Successful `expand --function @name --report PATH --mappings` adds a top-level `mappings` array. Each row has a fragment `output_range`, a numeric `source` matching `inputs[].source`, a source `range` and a `kind` of `exact` or `generated`. Both ranges use zero-based, half-open byte offsets. Output ranges are ordered and disjoint. Gaps have no source claim. Source ranges can overlap or repeat. The existing `stats.expansion.mappings` counts all internal runs, including synthetic separators omitted from the array.
- `invocations` is empty until a tool is attempted. Verification records one `check` stage with `expanded_ir` on stdin and stdout redirected to `/dev/null`. Build records one `compile` stage, followed by `link` only for an executable or Wasm module with a completed object. Each attempt records the working directory when available, argv, stage, duration when measured and exactly one process outcome. An outcome uses `exit_code`, `signal` or the same numeric `operation` and `errno` as the process diagnostics. Clang compilation reads `expanded_ir` and writes `staged_ir`, `staged_bitcode`, `staged_assembly` or `staged_object`. The separate `link` invocation uses named files in argv and redirects stdin and stdout to `/dev/null`. The `stderr` field contains the retained stream path when available and `captured` otherwise.

## Native phase timing

Add `--stats` to `inspect`, `expand`, `check` or `build`. For example, `xllc check input.xlls --json --stats` leaves the JSON document on stdout and writes timings to stderr. The flag may follow the command or the input and may appear before or after `--json`. A filename immediately following `-o` remains a filename. The compiler samples the clock only for `--stats`, `--report` or `--save-temps`.

The summary follows ordinary diagnostics. Each measured phase shows nanoseconds, milliseconds and its percentage of command time. A measured zero has a row. Skipped phases have none. A failed operation retains its duration. The total stops before printing human diagnostics and statistics. The unaccounted row is the total minus all measured phases, including any gaps for staging and cleanup.

| Phase | Timed operation |
|---|---|
| `load` | Read the root and follow includes |
| `collect` | Collect module declarations |
| `resolve` | Resolve interfaces |
| `inspect` | Render the text or JSON inventory |
| `expand` | Emit the mapped module |
| `check` | Verify expanded IR with Clang, including launch, wait and stderr capture |
| `compile` | Compile expanded IR with Clang, including optimization, emission, launch, wait and stderr capture |
| `link` | Run the Clang link driver on the generated object and ordered inputs, including launch, wait and stderr capture |
| `publish` | Write expanded text or commit the completed build artifact and optional depfile |

### Reading the aggregate counters

After timing, `--stats` prints the available source and declaration totals. Files count once in first-visit order. Lines include the empty line after a trailing LF. Parameter counts include declarations and definitions. Index entries and slots combine the source path, declaration name and symbol key tables. On failure these figures describe the available prefix.

`permanent` measures the compiler context arena and `messages` measures retained diagnostic storage. Used bytes include block headers and alignment padding. Reserved bytes equal used bytes plus slack. Process RSS is outside these allocator totals.

When expansion runs, the `analysis` line and `stats.analysis` count function bodies visited, including failed workers. This counts opportunities for analysis. Individual checks may cover fewer bodies. `findings` counts observations, `unknowns` counts unresolved cases reported by analyses and `dropped` counts records that could not be retained. The borrowed-view pilot records invalidated uses and call conflicts for known local sources. Unknown sources and changes of backing across loop iterations count as gaps. Each successful return site that copies an erased payload with a declared borrowed result also counts once. The compiler cannot check its source against the declaration, but callers still use the declared relationship. Failure and absence supply no payload. The initialization pilot counts writable escapes of pending locals or fields as gaps. An indexed write to a pending array leaves its contents unknown. Indexed reads of a still uninitialized array also count as gaps. `record_bytes` measures allocated record capacity. The report's `text` arena accounts for copied messages and facts. Human stats show its `text_reserved` bytes. A stats-only run collects counts without copying finding details.

The `paths` line summarizes borrow acquisitions, destination invalidations, recorded changes, peak live log length and destination visits. In `stats.analysis.paths`, `redirects` counts destinations whose established backing follows an owned pointer to a new local. A saved slot address can independently lose its guarantee on the same move. `scans` counts queries for backing mutation, ownership changes and scope expiry. Visits include temporary operands tracked through argument evaluation or return cleanup. `peak_visits` gives the largest number of candidate destinations visited by one query. `arms` counts reaching histories folded at branches and loops, including empty ones. `entries` and `peak_arm` give the total and maximum changes before compaction. These counters measure compiler work, including replayed alternatives.

When expansion runs, `function_peaks` gives independent maxima for arena use, reserved bytes and scratch capacity, including failed workers. `committed` and `function_bytes` count only successfully appended definitions. The largest function is its contiguous header, allocations, prologue and body. Function literal bytes are a subset of the module’s deferred literal bytes, which also include global initializers.

`expansion` records output length, buffer capacity and source map entries before cleanup. On success the output length already includes the deferred literals and their separator. On failure the output buffer can be partial, with committed literals still deferred. No partial IR is published.

## Statistics and measurement

Use one optional invocation report with aggregate statistics and ordered invocation metadata. Borrow it through emission only where necessary. Reuse the JSON writer. No per-instruction instrumentation. Keep disabled paths cheap.

- Traverse sources, fragments, declaration kinds, definitions, parameters, symbols, diagnostics and index occupancy before context destruction. Count indexed lines including an empty line after a trailing LF.
- Walk arena block chains on request. Report block count, used (including headers and padding), reserved, slack and largest block. Keep permanent usage separate from peak function arena and scratch capacity, sampling before destruction even on failure. This does not measure process RSS.
- At successful function commit snapshot header, allocation, prologue, body and literal bytes, temporary and label deltas and largest function. Include per-function structural records with names and locations in JSON. Human output is aggregate. Record final output length, capacity and source map entries before destroying the emitter. Never add literals twice.
- Add feature counters with their implementations, including substitutions, inference, allocations, copy avoidance, slots requested and reused, cleanup and adapters. Avoid per-function clocks.
- Use host `@system.monotonic_ns` with the host monotonic clock. Accumulate i64 nanoseconds before propagating errors. Track load, collect, resolve, expand, inspection rendering, check, compile, link, publish and command total before reporting. Distinguish skipped stages from measured zero. Time external calls around the process wrapper including launch, wait and capture. Attribute combined optimization and code generation once to codegen. Report a combined clang phase for genuinely combined invocations. Derive stage totals from the same durations. Format human units and percentages with an unaccounted remainder.

Use [`make bench`](compiler/bench.md) for the pre-adoption baseline and subsequent comparisons. Use a small harness, repeated runs and medians on the same host, root, inputs, settings and tools. Measure inspect, expand, check and build, including external Python, Clang and linking steps as observable. Record peak RSS externally, IR, bitcode and executable sizes, fixed and dynamic allocas, copies, loads and stores. Compare raw and optimized results with timings in build/. No fixed CI speed gate.

For each optimization compare clean before/after builds and measure their shipping compilers on one common workload. Verify each revision's own fixpoint separately. Use isolated fixtures when live sources lack the relevant operation. Prefer P1 after R3, P2 after R4 and P3 after R5. Repeat measurements when adoption exercises the optimization. No adoption or language feature depends on a speedup.
