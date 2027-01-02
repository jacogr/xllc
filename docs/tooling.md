<!--
Copyright (c) 2026, 2027 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Commands, diagnostics and build workflow

The [T0–T5 plan](compiler/testing-plan.md) tracks upcoming changes to Make, expansion reports and fixture discovery. The commands below describe the current workflow.

[Native commands](#stage-2) · [Inspection JSON](#inspection-json) · [Diagnostics](#diagnostics) · [Make targets](#keep-make-small)

## Tool requirements

| Task | Tools |
|---|---|
| Run an installed compiler for inspection, expansion, help or version | The native executable alone. Supply the source and any bindings needed by the module. |
| Check or build bitcode, LLVM text, assembly or an object | [Supported Clang](#clang-ir-verification) with the required target support. Check and each build use one IR invocation. |
| Build a native executable | Clang compiles an object and runs a separate link. Provide the host linker and development files or SDK. |
| Bootstrap from a checkout | Git with both pinned submodules, GNU Make, Python 3 and the native executable toolchain. See [source archives](#source-bootstrap) for offline inputs. |
| Run the full test suite | Add matching `lli`, `opt` and `llvm-dis`. The target checks exercise native and WebAssembly support. Darwin uses `xcrun` for SDK selection. |
| Run `make bench` | Add `lli` for the prerequisite [fixpoint checks](#native-fixpoint). |

Set `CLANG` to a single executable or use `LLVM_BIN` to select a directory containing `clang` and any developer tools. Unset both to use `PATH`. The compiler takes `CLANG` first. The suite also uses `LLVM_BIN` or `PATH` for its independent tools. See the [migration measurements](compiler/bench.md#clang-migration) for command counts and costs.

## Clang IR verification

Run `make test TEST=driver/failures` for compiler diagnostics and publication failures. Run `make test TEST=selfhost` to compare independently compiled IR with stage-2 bitcode.

For the [Clang migration](compiler/clang-plan.md), require upstream Clang 21 or later or a verified Apple build. Apple build `clang-2100.4.1.1` passed on Darwin arm64. Qualify Apple builds by their build identifier independently of upstream major versions. Use the `clang -cc1 version` banner from `-Xclang -v` on the actual IR command. Allow preceding SDK warnings and retain the complete diagnostic stream. Reject an unknown or unsupported identity before publishing output. Do not query a separate version, cache a result or retry with another backend.

## Stage 1

The [Python bootstrap](compiler/bootstrap.md) has **one command**.

On macOS and Linux with glibc, use `stage-2/xllc.xlls`. Its [guarded includes](inputs.md#host-guards) select the host platform before loading common code.

Ordinary builds, checks, expansion and inspection leave `&cfg(test)` inactive. They skip named `&test` bodies and omit their private inputs from depfiles. Bootstrap follows the same selection and never runs tests.

Run `make test TEST=test-bodies` to check [named test lowering](language.md#named-test-bodies). The fixture selects a root through the compiler context and calls its private definitions in the same LLVM module, both before and after optimization. Run `make test TEST=test-bodies/records` to check [failure records](compiler/inline-tests.md#failure-record), including separate nested and outer rejection sites, wide comparisons and cleanup order.

```sh
make build/version.txt
python3 stage-1/xllc.py build stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" -o build/bootstrap-example.bc
```

Repeat `-I DIR` or `-I name=DIR` on Python `build` to supply [module roots](compiler/bootstrap.md#controlled-imports). Both stages require existing directories.

With `--json`, early common option failures in `inspect`, `check` and `test` produce one failure object on stdout with `success: false` and `diagnostics`. They leave stderr empty and skip sidecar publication. A literal `--json` supplied as a directory, report filename or test filter remains an operand.

For `invalid_import_root` with a supplied directory, `data.path` holds its spelling and `data.root` gives the name when present. For `conflicting_import_root`, `data.root` names the mapping and `data.first_path` and `data.second_path` hold canonical directories in command order. Invalid directories and conflicting mappings exit with status 1. A missing `-I` operand also produces `invalid_import_root`, with status 2 and no path.

For an angled include or import, `unknown_module_root` means no registered directory matched the requested root. `missing_module` means the compiler searched matching directories but found no file. Both highlight the complete `<module>` operand and report the authored key without delimiters in `data.key`. A named key also supplies `data.root`. Only `missing_module` supplies `data.attempted_paths`, an array of candidate filenames in search order. Successful dependency edges keep the full directive range.

For `missing_import_export`, look up `data.name` in the files listed by `data.provider_paths` and their includes. A selection lists one provider. A qualified reference supplies `data.namespace` and lists local registrations in source order. Use `build/xllc inspect tests/suite/modules/roots/lib/sub/value.xlls` to find `@value` for the misspelled `@valu` in `missing-selection.xlls`.

The bootstrap expands one root and its included sources, then invokes Clang once with `-x ir - -Xclang -v -O0 -c -emit-llvm -Xclang -disable-llvm-passes -o -`. It validates the frontend identity and stages the native bitcode before publication. Stage 1 exposes no text output mode, validation command, inspection API, test discovery, optimizer or linker. Make owns the native build.

## Stage 2

### Native argument order

Put the command first. The source and option groups can follow in any order.
Keep each option next to its value. Every long value option accepts both
`--name VALUE` and `--name=VALUE`. Only the first equals sign separates
the value. For example, these commands include the selected source's tests.

```sh
xllc inspect --json --tests --refs=@answer tests/suite/modules/navigation/test-refs/root.xlls
xllc inspect tests/suite/modules/navigation/test-refs/root.xlls --refs @answer --tests --json
```

Selectors such as `--refs` require a nonempty operand and cannot borrow one
across a switch. Paths, filters, dependency targets and forwarded arguments
take the next word literally, even if it starts with a dash. For example,
`test lib --filter --json --json` filters for the text `--json` and uses the
second switch to select JSON. An empty filter matches every description.
The short forms keep their existing spelling, including `-Dname` and
`-I DIR`. Forwarded arguments and link inputs retain their order.

The parser reports the first invalid argument, then checks relationships
only if individual arguments are valid. One `--json` anywhere on `check`,
`inspect` or `test` selects JSON even on a usage error. Usage errors exit 2
without publishing a report. A literal operand never selects a renderer.

### Project roots

Native source commands discover [`xllc.jsonc`](inputs.md#project-roots) from the working directory. The file can also supply [project options](inputs.md#project-options) through `defaults` and `targets`. Use `--no-config` to isolate explicit roots and options. Run `make test TEST=modules/project` for discovery, overrides and diagnostics. Run `make test TEST=driver/project-options` for cache reuse, effective bitcode restrictions and per-root machine selection. Ordinary fixtures use a test launcher that supplies `--no-config` so ambient files cannot change reports or depfiles. Use `{raw_xllc}` to exercise discovery directly in a private case directory.

### Compiler checkout

The checkout's [xllc.jsonc](../xllc.jsonc) supplies the unnamed libc directory, `lib` for xllc-lib and `llvm` for the LLVM bindings. After [building from source](#source-bootstrap) with both submodules, try the same commands from two directories. On macOS, set `export SDKROOT="$(xcrun --show-sdk-path)"` if Clang needs the active SDK for linking.

```sh
build/xllc inspect stage-2/xllc.xlls --symbol @cli.run
build/xllc check stage-2/xllc.xlls
build/xllc test vendor/xllc-lib/lib/encoding/json_reader.xlls --filter "walk a roots-only"
(
    cd stage-2 || exit 1
    ../build/xllc inspect xllc.xlls --symbol @cli.run
    ../build/xllc check xllc.xlls
    ../build/xllc test ../vendor/xllc-lib/lib/encoding/json_reader.xlls --filter "walk a roots-only"
)
```

Source operands follow the working directory. Configured directories remain relative to `xllc.jsonc`. With a source archive or alternative roots, use the same explicit inventory as Make.

```sh
build/xllc inspect --no-config stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" --json
```

Make variables select build inputs independently of the checked-in project file. Use `--no-config` on native commands when supplying an isolated inventory. Otherwise a second unnamed libc directory can make a header ambiguous, and missing configured directories still fail validation. The Python bootstrap always takes explicit roots. Installed compilers discover configuration from the invocation directory, independent of the executable's location.

### Inspect import roots

Run `xllc inspect input.xlls` to see the selected [project file](inputs.md#project-roots) and effective directories before the source inventory. Each `root` line gives its origin and an optional `name=` prefix followed by the canonical directory. On a missing or ambiguous module, the same context precedes the diagnostic on stderr. Successful `--symbol` and `--refs` text stays focused on the query.

In JSON, read the following import fields alongside [effective settings](#effective-settings), including in focused queries.

- `config` is the absolute path where the compiler found `xllc.jsonc`. A symlink retains its discovered spelling because that directory anchors relative roots. The field is absent with `--no-config` or when no configuration was loaded.
- `roots` lists the effective mappings once in lookup order. Each object has a `name` (empty for unnamed directories), a canonical `path` and an `origin` of `cli` or `config`. An empty array means no mappings. Failed source lookups retain this array. Errors before root validation finishes omit it.

From a built checkout, run these examples in a scratch directory. The first, fourth and last inspections intentionally fail.

```sh
compiler="$PWD/build/xllc"
fixtures="$PWD/tests/suite/modules/roots"
work=$(mktemp -d "$PWD/build/roots.XXXXXX")
(
    cd "$work" || exit 1
    cp -R "$fixtures/lib" providers
    cp "$fixtures/../project/valid.jsonc" xllc.jsonc
    ln -s providers lib

    "$compiler" inspect "$fixtures/missing-import.xlls" --json
    "$compiler" inspect "$fixtures/namespace.xlls"
    "$compiler" inspect "$fixtures/namespace.xlls" -I "lib=$fixtures/lib" --json
    "$compiler" inspect "$fixtures/namespace.xlls" --no-config --json

    mkdir other
    cp providers/shared.xlls providers/array.xlls
    cp providers/array.xlls other/array.xlls
    "$compiler" inspect "$fixtures/unnamed.xlls" -I other --json
)
```

1. For `unknown_module_root`, compare `diagnostics[0].data.root` with the names in `roots`. The requested `Lib_1-a` differs from `lib`.
2. Compare the next two inspections. The first resolves `lib` through the symlink to `providers`. The explicit `-I` replaces that named entry with the fixture directory and changes its origin to `cli`. The unnamed configured directory remains. With `--no-config` both configured entries disappear.
3. For `ambiguous_module`, compare `data.key` with the requested module and `data.first_path` and `data.second_path` with the unnamed entries. These are the first two distinct canonical files in lookup order. Both `other` and `providers` contain a distinct `array.xlls`. Reordering them cannot select a winner. Drop `-I other` to use the configured file or write `<lib:array>` to select the named root.

### Run inline tests

Run `xllc test FILE|DIR` on library roots without an authored `@main`. Each selected file compiles and links once in a private workspace. Only the root activates its own `&cfg(test)` blocks and `&test` declarations. The command accepts repeated `-I` registrations, optimization levels and host link inputs. Use `--stats` for separate compile, link and execution timings. A `--report PATH` sidecar requires a single file.

Text test results show files under the working directory as relative paths. Files outside it keep their absolute paths. JSON and reports keep the original paths.

Try these examples from the checkout.

```sh
build/xllc test tests/suite/inline/selection/roots/a.xlls
build/xllc test tests/suite/inline/selection/roots --filter shared --json
build/xllc test tests/suite/inline/pass.xlls -I vendor/xllc-bindings/bindings/libc -O2
```

Discovery walks visible subdirectories and `.xlls` entries in bytewise path order. File aliases use the first spelling encountered for ordering and run once per canonical path. Directory links inside the tree are skipped. The case-sensitive `--filter TEXT` matches a literal substring of the authored description. Every matching declaration runs, including duplicates. Empty roots are skipped. An entirely empty selection prints a diagnostic and exits 1.

Tests run in source order. Failed expectations report their locations and available values, then the next test runs. A signal, an early exit with missing records or a malformed record fails the run. Completed results remain visible and an active test is marked incomplete. An empty selection also exits nonzero. The executable reserves descriptor 3 for results. The driver captures stdout and stderr separately for the whole executable and replays each on its original stream before the summary on stderr.

With `--json`, stdout carries a single object. Both captured program streams are replayed on stderr alongside diagnostics. The `cases` array follows execution order. Each item has a `description`, a `location` with canonical path, one-based line and byte column and half-open byte range, and a `status` of `passed`, `failed`, `incomplete` or `not_run`. The path and declaration range identify the case. A `failure` object records the failing site and kind, with `expected` and `actual` as strings when available.

The `summary` counts `selected`, `passed`, `failed` and `unfinished` cases.
When `unfinished` is nonzero, the summary also gives `incomplete` (started
without a valid completion) and `not_run` (no validated start). These add
up to `unfinished`. For example, a stopped root followed by a passing root
can produce this text summary.

```text
4 selected, 2 passed, 0 failed, 1 incomplete, 1 not run
```

Check `success` and the exit status too. A load or tool failure can occur
without any failed expectation. A process can die after every case passed.
A crash leaves later roots eligible to run. Any failure keeps the overall
exit at 1. Usage errors exit 2.

#### Failures inside test helpers

A failed test keeps its own heading and declaration location. Follow the
first detailed location to the rejecting expression. Whole positive
`&try` calls and direct boolean `&ret` calls through eligible private and
internal helpers preserve the failure. A saved, inverted or indirect
result can only be diagnosed where a guard or return rejects it.

Run these intentionally failing examples in the compiler checkout. Both
exit 1. The first reports `@leaf` in `chain.xlls` with expected 42 and
actual 7, then shows the return in `@relay` and the guard in the test.

```sh
build/xllc test tests/suite/test-helpers/forward.xlls --filter cleanup
build/xllc test tests/suite/test-helpers/forward.xlls --filter recursive --json
```

For a forwarded failure, `failure.helper` and `failure.expression` identify
the origin at `failure.location`. Supported scalar comparisons include
`predicate`, `inverted`, `bits` and `pointer`. Dynamic `indices` give the
side, expression, location, width and evaluated value. `index_count` and
`indices_omitted` describe the full and omitted counts.

Read `failure.forwarding` from the innermost caller out to the test.
Each entry has a `kind`, `expression` and `location`. Helper entries also
name the `helper`. The recursive example reports `forwarding_count` of
130 and `forwarding_omitted` of 126. The first three callers and final
test remain. Repeated locations are valid. Direct failures omit the
forwarding fields.

#### Interrupted test executables

The driver prints the signal number and a known host signal name, such as
`signal 9 (SIGKILL)`. When a start record lacks a valid completion, the
diagnostic identifies the last active test and its declaration. A process
that exits with missing or malformed records gets `test_incomplete` and
the exit code, even when the code is zero.

The suggested `rerun` command is for a POSIX shell in the original working
directory with the same environment and project files. It selects the
affected file, keeps the original build and link options and omits `--json`
and `--report` so the earlier report survives. When available, the full
active description replaces the filter. Substring matches and duplicate
descriptions can select several tests. Without an active case the original
filter is preserved. The driver never executes the suggestion.

In JSON, `interruptions` appears only for these process failures. Each entry
in root order has `source`, `rerun` and either `code: "test_signaled"` with
`signal` and optional `signal_name`, or `code: "test_incomplete"` with
`exit_code`. Use the optional zero-based `case_index` to look up the
description and location in `cases`. A signal before the first start or
after a completed case has no index. Single-file reports also include the
status and rerun command in diagnostic data.

### Other native commands

The [native driver](driver.md) builds verified bitcode, LLVM text, assembly, objects and executables. Start with `check` to validate a module or `expand` to read the generated instructions.

| Invocation | Contract |
|---|---|
| `xllc test input.xlls -O2` | Compile and run the [named tests](language.md#named-test-bodies) in one host executable |
| `xllc build input.xlls` | Generate an object and link the host executable `input` |
| `xllc build input.xlls -o build/output.bc` | Compile verified native bitcode with Clang |
| `xllc build input.xlls -O2 -o build/output.s` | Generate optimized host assembly |
| `xllc build input.xlls -O2 -o build/output.o` | Generate a relocatable host object for external linking |
| `xllc check input.xlls` | Expand and verify through LLVM, silent on success, no persistent output |
| `xllc expand input.xlls` | Write readable LLVM IR to stdout. Support `-o build/output.ll` |
| `xllc expand input.xlls --function @name` | Lower one definition to stdout or `-o FILE` |
| `xllc inspect input.xlls` | List constants, enums, types, fields, source globals, functions and external declarations from the declaration scan |
| `xllc check input.xlls --json` | Emit a machine-readable diagnostic report and retain the normal exit status |
| `xllc inspect input.xlls --target=wasm32-unknown-unknown --json` | Select the freestanding Wasm source graph without invoking LLVM |
| `xllc inspect input.xlls --json` | Emit the declaration inventory with source locations |
| `xllc inspect input.xlls --usage [--json]` | Resolve bodies and report cross-file uses, behaviour dependencies and import suggestions without running LLVM |
| `xllc inspect input.xlls --symbol NAME [--json]` | Show one authored interface and expand only its own definition |
| `xllc inspect input.xlls --refs NAME [--tests] [--json]` | Find function, global, named type, trait and symbolic literal references and enclosing declarations |
| `xllc inspect input.xlls --refs '*' [--tests] [--json]` | List resolved sites across all targets in one traversal |

Use `xllc --help` for options and `xllc --version` for the installed version. Human diagnostics go to stderr. A zero exit status indicates success. A JSON command writes one JSON document to stdout without progress messages. Preserve source order. See the [inspection JSON schema](#inspection-json). Use the same [diagnostic codes](#diagnostic-codes) in both formats.

`expand` preserves ordinary LLVM text and lowers extensions into a single module before publishing output. It does not invoke LLVM. Translation failures leave existing output untouched. Use [check](#native-verification) to verify the result. For source rules, see [native instruction compatibility](language.md#native-llvm-compatibility), [storage paths](language.md#types-fields-and-indexing) and [control-flow boundaries](language.md#native-branches-and-lexical-regions).

Use `build/xllc expand stage-2/xllc.xlls --function @cli.expand -o build/cli-expand.ll` to examine a single definition. The root and all interfaces must pass the first pass. The command uses the same authored name lookup as `inspect --symbol`, then lowers only the selected body. Errors in unrelated bodies can therefore stay local. An ambiguous name, a missing symbol or a declaration without a body fails before publication. The two option pairs may appear in either order.

Run `build/xllc expand tests/suite/language/materialized_operands.xlls --function @dispatch` to trace native operand evaluation. Each index calls `@advance` once. The first argument loads the indexed value, the second takes its address, and the final counter load observes both calls.

The fragment contains only the definition, ending at its closing brace. It can refer to globals, types, declarations, literal storage and generated adapters omitted from the output. Generated names may differ from full expansion. Use ordinary `expand` for a complete module. A focused `-o` refuses input paths and replaces the destination by rename after a successful write.

Keep extended instructions on separate logical lines. Nested operands materialize left to right with a limit of 64 active materialization calls. Conditionals, loops and `&scope` bodies share a native nesting limit of 64. Use explicit LLVM for variadics and unsupported ABI attributes. When optimizing layout-dependent IR, use [host-aware code generation](driver.md#output-and-tool-selection).

### Navigate between source and focused IR

```sh
build/xllc expand tests/suite/modules/navigation/symbols/reader.xlls --function @explicit --mappings --report build/explicit.json -o build/explicit.ll
```

Use `--mappings` once with both `--function` and `--report`. The [report](driver.md#version-2-command-reports) gains source mappings while the fragment stays byte-identical. Match each row’s `source` to an input’s `source` field to find the file.

- From IR, find the row whose `output_range` contains the byte. For `exact`, add the displacement within the row to the start of `range`. For `generated`, use the whole source range. In this example IR byte 31 points to source bytes `[314,332)`. The synthetic separator `[67,69)` has no origin.
- From source, collect all rows for that file whose `range` overlaps the selection. Translate the overlap by displacement for exact rows and keep the whole `output_range` for generated rows. A single call can supply several pieces of IR. Use the IR itself to follow branch targets and data flow.

## Explicit targets

Native source commands warm the [target feature cache](driver.md#target-feature-cache)
even without guards. Use the same `-march=`, `-mcpu=`, `-mtune=` and
forwarded machine options across commands. All five commands accept one
of `-O0`, `-O1`, `-O2`, `-O3`, `-Os` or `-Oz`. Only build and test use the
level for optimization. Check keeps its fixed verification path, and
inspect and expand still operate on unoptimized source.
Only evaluated `feature` guards require a successful inventory lookup during
inspection or expansion.


Use `--target=TRIPLE` once on a source command or supply a [root triple](inputs.md#host-guards). Omit both for native defaults. The CLI uses the same name syntax as exact guards and rejects `--target=native`. For example, `build/xllc build tests/suite/callbacks/callable_types.xlls --target=x86_64-linux-gnu -o build/linux-profile.o` selects `x86_64-unknown-linux-gnu` for a relocatable object.

For ARM64 macOS, check and build require version 11 or later. Inspection and expansion can still select older versions. Check and build use the normalized triple for both LLVM IR and Clang. Clang reports unsupported backends through `clang_failed` during compilation. Unexpected triple overrides produce `target_mismatch`. Forwarded platform overrides and `--clang-arg=-w` on explicit targets are rejected because blanket suppression can hide retargeting. Use `--emit=obj` for foreign output. Executables require a [compatible native profile](driver.md#output-and-tool-selection).

Use `build/xllc inspect tests/suite/callbacks/callable_types.xlls --target=wasm32-unknown-unknown --report build/wasm-profile.json --json` to inspect a module under the [Wasm guards](inputs.md#host-guards). The version 2 sidecar includes a `target` object with string fields `triple`, `os`, `arch`, `pointer_width` and `layout`. Implicit native selection leaves `triple` and `layout` empty in the report. Full native expansion of modules with storage names or extension words supplies the registered host data layout before LLVM reads the IR. This gives allocations, loads and stores their ABI alignment without selecting an explicit triple. Plain LLVM input keeps its original bytes. The [initial root header](inputs.md#host-guards) can also select a target before any guard runs. The static Wasm layout uses the LLVM 21+ ABI with 128-bit alignment for `i128`. Inspection needs no backend probe, SDK or configuration file.

Use `build/xllc expand tests/suite/callbacks/callable_types.xlls --target=wasm32-unknown-unknown -o build/wasm-profile.ll --report build/wasm-expand.json` to emit a complete module without invoking LLVM. Standalone LLVM expansion preserves authored header bytes, including repeated assignments and line endings. A CLI target can supply a missing triple. For composed input with a selected triple, expansion moves matching directives from active sources to the header and supplies missing known values. Opaque profiles preserve authored layouts without inventing one. Function output ranges include the header in their byte offsets. A focused `--function` expansion still emits only the definition.

Decode LLVM string escapes before comparing normalized triples and checking authored layouts byte for byte against known layouts. Conflicts produce `target_mismatch` and malformed target assignments produce `invalid_target_directive`. Repeated directives in composed input produce `duplicate_target_directive` with both locations. Standalone binding discovery rejects the option. Register any needed interfaces explicitly with `-I`.

To verify and compile a freestanding module with Clang 21+ and a WebAssembly backend, run

```sh
build/xllc check tests/suite/callbacks/callable_types.xlls --target=wasm32-unknown-unknown
build/xllc build tests/suite/callbacks/callable_types.xlls --target=wasm32-unknown-unknown -O2 -o build/wasm-profile.o
```

Choose `.bc`, `.ll`, `.s` or `.o` for bitcode, LLVM text, assembly or a relocatable object. All optimization levels use the selected layout and triple. For these outputs, the Wasm driver invokes Clang once without host SDK or deployment flags. The object has no startup files or linked libc. Native executable requests for Wasm, including the default build without a suffix or format, fail before tool launch. The CLI option triggers this check before loading the module. A source triple triggers it during root header selection. Forwarded target overrides are rejected.

To call a host function from Wasm, give the declaration an explicit module and field name. The following module imports `env.inc` and requests the export `result`. The [direct call rules](language.md#functions-and-direct-calls) apply. Run `make test TEST=driver/wasm` to check shorthand and source aliases.

```llvm
declare i32 @host(i32) "wasm-import-module"="env" "wasm-import-name"="inc"
define i32 @answer() "wasm-export-name"="result" { &ret @host(41) }
```

Save the example as `build/answer.xlls`. With a matching `wasm-ld` on PATH, build a [freestanding module](driver.md#freestanding-wasm-modules) and run it with Node.js.

```sh
build/xllc build build/answer.xlls --target=wasm32-unknown-unknown -O2 -o build/answer.wasm
node -e 'const m = new WebAssembly.Module(require("fs").readFileSync("build/answer.wasm")); console.log(new WebAssembly.Instance(m, {env: {inc: n => n + 1}}).exports.result())'
```

Expect `42`. The `driver/wasm` fixtures check object generation and link arguments without requiring a successful Wasm link.

Plain `inspect` collects interfaces in source order, including private helpers. It reports structural and signature errors but can succeed with an invalid expression in a balanced body. Use [symbol inspection](#symbol-inspection) to analyze one definition, [references](#finding-references) or [usage](#cross-file-usage-and-import-suggestions) to examine uses across bodies, and `check` to validate the module.

On native or Python `build`, use [`--depfile PATH`](inputs.md#reports-and-make) to publish GNU Make dependencies alongside the bitcode. For example, run `build/xllc build stage-2/xllc.xlls -o build/main.bc --depfile build/main.d`.

When a Make recipe tracks a separate stamp, use native `build/xllc build stage-2/xllc.xlls -o build/main.bc --depfile build/main.d --dep-target 'build/main stamp'`. The compiler escapes the stamp name in the first rule. The recipe is responsible for updating the stamp after success.

Use [`--report PATH`](driver.md#version-2-command-reports) on any native source command to write a separate JSON file with input fingerprints, diagnostics, statistics, committed functions and tool attempts. Slice the expanded IR as bytes with each function’s `output_range` pair (start inclusive, end exclusive). Use `location.range` for the name in the original source. The command still writes its usual output, including independent `--json` documents on inspect and check.

During the storage analysis pilot, only `inspect --symbol` on a definition can display findings in ordinary command output. Text lists them as `finding[code]` after cleanup observations. JSON includes `symbol.findings` only when records exist. The selected body is visited once and callees are outside the query. A separate [command report](driver.md#version-2-command-reports) can include findings from all visited bodies. Findings leave check JSON, diagnostics and the command status unchanged.

The initialization pilot reports `init_uninitialized` at the first managed read of a local or field that may lack a value. The related location identifies its declaration. Taking a slot address is independent of its contents. A store through `~p[]` reads `~p`. A writable call or native store can leave initialization unknown, including through an address saved in an SSA name. A deferred call affects initialization only at a selected exit. At a branch or loop exit, a known uninitialized path still produces a finding even when another path passes the address to a writer. If every reaching path either initializes the slot or passes it to a possible writer, the latter remains a coverage gap. The pilot cannot prove relationships between separate conditions or follow arbitrary native aliases. Run `make test TEST=analysis/initialization` for first reads and `make test TEST=analysis/initialization-flow` for branches, loops and deferred operands.

A whole named record read checks its declared fields recursively in declaration order. `init_incomplete` identifies the first missing leaf. For either kind of field finding, `data.value` names the local and `data.field` gives the full path, such as `~box/pair/b`. The secondary location points to the field declaration. Reading a supplied field does not require its siblings. A whole assignment replaces earlier field states. A whole array initializer supplies all elements. Indexed writes alone leave coverage unknown, even with constant indices. Run `make test TEST=analysis/initialization-fields` for these cases.

For [output parameters](language.md#output-parameters), `inspect` shows mode `&ref(out)`, `invalidate` set to `always` and ABI `ptr`. A successful exit without proof reports `init_incomplete` with `data.operation` set to `return`. The primary location is the exit, the related location is the output parameter and a secondary location identifies a missing field when available. A writable escape can produce both a coverage gap and an incomplete output finding. Compare `@literal.unsigned` with the appending `@file.read_stream` or run `make test TEST=analysis/initialization-outputs`.

The borrowed-view pilot reports `borrow_invalidated` at the first managed use after a declared backing change and `borrow_conflict` when an input view overlaps an invalidating argument. Related locations identify the acquisition and the invalidating argument. For example, a successful `@buffer.append` can invalidate the result of `@buffer.view`. Reacquiring the view repairs that binding. An unsuccessful append preserves the view, and taking the address of the descriptor is independent of its backing. An ordinary content write has no declared invalidation. An empty findings list makes no guarantee about unknown aliases or native instructions.

The pilot tracks a view as a whole. A finding on a copied `/len` is a use
of the view contract, even though only a read like `/data[0]` accesses the
backing bytes. A reborrow keeps the original acquisition and invalidation
locations. When a loop changes backing sources, the single-pass analysis
counts a gap in `unknowns` if an incoming read may depend on the new source.

A [local ownership move](../tests/suite/lifetime/borrow-moves/local.xlls)
can lead to `borrow_transferred` with `data.reason` equal to `move`. The
primary location is the first managed use. The related locations retain
the acquisition and first move that ended the guarantee. Compare
`@twice` with `@repair_twice` to see the effect of a direct field write.
In `@redirect` the owner is a pointer. Its view follows the transfer and
a later mutation identifies the final owner instead.

The [exit examples](../tests/suite/lifetime/borrow-exits/client.xlls)
distinguish the following findings. The primary location marks the managed
use or returned operand. The related location identifies the acquisition.

| Finding | `data.reason` | Secondary location |
| --- | --- | --- |
| `borrow_expired` | `scope` | Exit that ended the source's lifetime |
| `borrow_invalidated` | `release` | Explicit release of the owner |
| `borrow_transferred` | `move` | Transfer that ended the guarantee, including a consuming call |
| `borrow_escape` | `local` | Declaration of storage local to the returning function |
| `borrow_escape` | `contract` | Declared source contradicted by the returned value |
| `borrow_escape` | `publication` | Local backing declared for a view stored in a caller field |

For `borrow_escape`, `data.confidence` is `definite` when the same origin
is established on every tracked path reaching this exit. A `possible`
finding keeps a witness from one path, for example a loop that may run
zero times. An exit inside a loop is also possible because later iterations
can reach it with different backing. For publication the related location marks a surviving write.
Filtered cleanup outcomes and opaque writes can weaken confidence.
Unknown helper outputs alone supply no witness. Silence does not establish
safety. See the [join examples](../tests/suite/lifetime/borrow-confidence/paths.xlls).

For a [direct output copy](../tests/suite/lifetime/borrow-output/copy.xlls),
analysis can follow the backing of a by-value argument into a named field.
The same-file helper must take an `&ref(out)` parameter followed by the
value, assign that value to one field and return normally with `&ret`.
A private or internal definition can establish a definite copy. An
ordinary external definition supplies only a possible witness because
another definition may run instead. Declarations, weak definitions and
more complex bodies supply no such witness. A deferred copy takes effect
when cleanup runs, after any return operand has been captured.

A deferred operation can invalidate a result after the return operand was
evaluated. In `@publication`, the secondary location identifies the deferred
mutation. In `@length`, the return already holds an independent scalar.

### Trace a caller field back to its storage

Use the [publication examples](../tests/suite/lifetime/borrow-publication/fields.xlls)
to follow a `borrow_escape` from the exit to the write and the local backing.

```sh
src=tests/suite/lifetime/borrow-publication/fields.xlls
build/xllc inspect "$src" --symbol @nested
build/xllc inspect "$src" --symbol @nested --json --report build/nested.json
build/xllc check "$src" --json --report build/fields.json
```

At line 12 the function returns with a view in `~s/header/bytes`. Follow
the first note to the write on line 11 and the second to `~b` on line 9.
The local array expires on return. Use caller-owned backing or replace
the field before the exit.

In `symbol.findings`, read `location.range` for the exit, `related.location.range`
for the write and `secondary.location.range` for the backing declaration.
These are half-open byte ranges in the indicated source file. The same
record appears in the focused report’s `findings`. In the whole-file
report, match `data.function`, `data.value` and `data.source` to distinguish
other exits and fields. Successful check JSON has no advisory list.

Repeat both inspections with `@conditional`. The write to `~s/spare` only
happens on one arm, so the text says “may retain” and `data.confidence`
is `possible`. In `@replaced`, both destinations are overwritten before
return. The focused text has no finding and the JSON omits the list.

For statically named fields, borrowed-view findings identify the full
destination in `data.value` and the original backing owner in `data.source`.
For example, after a shallow copy, `~copy/item/message` can still depend on
`~src/text`. Inspect `@owner` in the
[field examples](../tests/suite/lifetime/borrow-fields/records.xlls)
to see the copy's use alongside the original acquisition and mutation.

Use [`--stats`](driver.md#native-phase-timing) for phase timings and aggregate source, memory and emission counts on stderr with any native source command. The flag preserves stdout and the ordinary command status, including for JSON reports.

## Native executables

For a managed pointer mismatch, change the byte source to `&z"hello"` or `&embed z"file"`. A bare literal and its explicit `s` form both produce a slice.

The [installed example](getting-started.md) uses `&z"hello"` for `strlen` and an explicit `z` prefix on the `printf` format.

Run `xllc build main.xlls -O2 -o main` to produce a host executable. Add objects and libraries in dependency order, for example `--link-input helper.o -Llib -lmathhelper`. The driver runs Clang separately for code generation and linking. On Darwin, export `SDKROOT="$(xcrun --show-sdk-path)"` if Clang cannot locate the system libraries. See [output and tool selection](driver.md#output-and-tool-selection) for explicit formats and link arguments.

Use [argument forwarding and verbose output](driver.md#forwarding-arguments-and-inspecting-invocations) to inspect the exact arguments passed to each tool. For example, `xllc build main.xlls --clang-arg=-g --link-arg=-Llib --verbose -o main` sends `-g` to code generation and `-Llib` to linking. Each invocation appears on stderr as a JSON line.

## Native assembly and objects

Use `xllc build input.xlls --emit=asm` to write `input.s` or `xllc build input.xlls --emit=obj` to write `input.o`. Both run Clang once on the verified module. Link either file externally as shown in the [host output examples](driver.md#output-and-tool-selection).

## Native bitcode builds

Use `xllc build input.xlls -O2 -o output.bc` for optimized bitcode or `xllc build input.xlls -o output.ll` for target-aware LLVM text. Both run Clang on verified bitcode. Use `expand` for raw LLVM before verification.

Use `xllc build input.xlls -O0 -o output.bc` to select unoptimized bitcode even in a project with an optimized default. At the effective `-O0` level, bitcode accepts only machine options as forwarded Clang arguments. Alternatively, use `xllc build input.xlls --emit=bc` to write `input.bc` in the working directory. Without a format or destination the planner selects an executable. See [output and tool selection](driver.md#output-and-tool-selection) for suffixes, optimization levels and Clang configuration. Tools write to private staging files. The driver renames the final artifact after all stages succeed and the file is synchronized and closed. A failed build preserves any earlier output. Use [`--save-temps`](driver.md#saved-workspaces) to retain intermediates, raw per-stage stderr and a full `build.json` report on success or failure. The driver prints the workspace path to stderr. Adding `--report PATH` also writes the same report bytes to that destination. The driver rejects destinations that resolve to any source, embedded input or explicit link input.

For unoptimized bitcode, machine options select feature guards during
expansion. XLLC keeps `-Xclang -disable-llvm-passes` and preserves authored
function attributes without adding CPU, feature or tuning attributes.
Plain IR can produce identical bitcode under different CPU selections.
A guard can also select an intrinsic that requires a particular CPU feature.

Pass compatible target and machine options to the final backend. For example,
if a guard selects AVX2 code, keep AVX2 enabled when compiling the bitcode.

```sh
xllc build input.xlls --target=x86_64-unknown-linux-gnu -march=x86-64-v3 -O0 -o output.bc
clang --target=x86_64-unknown-linux-gnu -march=x86-64-v3 -O0 -c output.bc -o output.o
```

Use `xllc build` with the same options and `-o output.o` to complete machine
code generation in one command.

## Native verification

Run `xllc check input.xlls` to verify expanded IR through one Clang invocation. A nonempty `CLANG` names a single executable. Otherwise the driver selects `LLVM_BIN/clang` or searches `PATH` for `clang`. Check runs the IR reader without optimization, code generation or a published artifact. It returns 0 silently on success, 1 on failure and 2 for invalid usage.

The same invocation supplies the [frontend identity](#clang-ir-verification). A missing or unsupported identity yields `unsupported_clang` even on exit 0. Check and build accept an initial standalone layout without a triple only when it exactly matches the registered host layout. This permits recompiling an implicit native expansion. They reject authored layouts without a registered ABI and attempts to retarget an implicit native build after selection with `unsupported_target_directive`. Use `inspect` or `expand` to examine these inputs without launching tools.

For a mapped `llvm_rejected_ir` diagnostic, the text headline shows the error from the recognized Clang header. JSON and reports retain complete tool stderr in `message`. A recognized stdin error points to the copied source byte or the source expression that generated the instruction. A position without an origin is labeled `llvm_generated_ir`. Verifier messages without a position stay unlocated. The driver distinguishes `llvm_launch_failed`, `llvm_system_failed` and `llvm_signaled` from an ordinary nonzero exit.

Run `xllc check input.xlls --json` to receive one compact UTF-8 object followed by LF on stdout. A complete report leaves stderr empty and preserves the text command’s exit status. Success produces `{"success":true,"diagnostics":[]}`. On failure, `success` is false and the ordered [diagnostics](#ranges-and-diagnostics) include any source locations and structured facts. Verification never includes an inspection inventory. If the report cannot be buffered or written, the driver attempts a human diagnostic on stderr.

For LLVM rejections, `message` retains tool stderr when present. The `data` object records the executable, selection by `LLVM_BIN` or `PATH`, and exit code. Recognized IR positions add `ir_line`, `ir_column` and an `origin` of `exact`, `generated` or `synthetic`. Only exact and generated origins have a source location. When the mapped error header includes an explanation, `data.reason` contains that single line without the location or severity prefix. Unlocated verifier output keeps the full message without a derived reason.

## Inspection JSON

For explicit [reference invalidation](language.md#reference-invalidation), a parameter
keeps `mode` equal to `&ref` and adds `invalidate` equal to `always` or
`success`. Outputs retain `mode` equal to `&ref(out)` with `invalidate` set to `always`. Ordinary references omit the field. Run
`build/xllc inspect tests/suite/lifetime/invalidation/edges.xlls --symbol @edges --json`.
Each affected call has an `invalidations` array in argument order. Each item
gives the zero-based `parameter` (receiver first), actual argument byte
`range` and `edge`. Hidden operands do not count.

| Edge | When backing guarantees end |
| --- | --- |
| `completion` | On every result |
| `then`, `else` | On the indicated conditional successor |
| `body`, `exit` | On loop entry to the body or termination of the test |
| `continue`, `reject` | On continuation or early return from a guard |
| `conservative` | Possibly on completion because the result has no direct test |

For `deferred: true`, these edges belong to cleanup execution. A single
registration appears once even when several exits run it.

For [borrowed results](language.md#borrowed-results), `borrowed_sources` lists zero-based parameter positions in written order. The receiver occupies position zero. Hidden output and layout operands do not count. `return_range` includes the qualifier. Run `xllc inspect tests/suite/lifetime/borrowed/client.xlls --symbol @choose --json` to see `[1, 0]`.

If any source uses a projection, `borrowed_projections` accompanies
`borrowed_sources` in the same order. Each entry gives zero-based embedded
field ordinals in `fields` and a boolean `pointed` for terminal `[]`.
A whole parameter has empty `fields` and `pointed: false`. In the
[signature example](../tests/suite/lifetime/borrow-projections/signature.xlls),
`@wrapper` lists positions `[1,1,0]`. Its first projection selects fields
`[1,0]` and has `pointed: true`.

For [external failure sentinels](language.md#external-failure-sentinels), `outcome` is `optional`, `owned` distinguishes owning from borrowed results and `failure_sentinel` is a string preserving the literal, including `"null"` and wide decimal integers. The ABI returns the payload directly. Run `xllc inspect tests/suite/lifetime/sentinels/client.xlls -I tests/suite/lifetime/sentinels --symbol @replace --json` to see the provisional input and direct result together.

For [typed failure](language.md#typed-failure), `outcome` remains `fallible`. `error_domain` names the canonical domain and `error_type` describes the source occurrence, including the authored alias and LLVM integer width. Try `xllc inspect tests/suite/typed-failure/sentinel.xlls --symbol @forward --json` to see `%Alias` resolve to `%Error` with width `i8`. Hidden output pointers do not appear in `parameters`.

Run `xllc inspect input.xlls --json`. The command writes one compact UTF-8 object followed by LF to stdout. A complete report leaves stderr empty. Exit status is 0 for success, 1 for source or output failure and 2 for usage errors. If the report itself cannot be buffered or written, the driver attempts a human diagnostic on stderr.

The common fields are `success` (boolean) and `diagnostics` (ordered array, empty on success). Successful inspection adds `sources`, `edges` and `declarations`, plus `imports` when the module registers a catalogue. Failures omit the source and declaration inventory. [Import roots](#inspect-import-roots) remain available after root validation. For example, on a Linux x86-64 host without a project, a file containing `&const Width = 3` produces the following report, formatted here for readability.

```json
{
  "success": true,
  "diagnostics": [],
  "roots": [],
  "settings": {
    "target": {"os":"linux","arch":"x86_64","triple":"","pointer_width":64,"origin":"host"},
    "optimization": {"value":"O0","origin":"builtin"},
    "machine": {"args":[],"origin":"builtin"},
    "defines": []
  },
  "sources": ["/work/input.xlls"],
  "edges": [],
  "declarations": [
    {"source": 0, "range": [0, 16], "name": "Width", "name_range": [7, 12], "kind": "constant", "value": "3"}
  ]
}
```

### Effective settings

To explain a guard or a build choice, run `xllc inspect input.xlls --json`
with the same working directory and options as the build. Compare `settings`
with the same object in the build's `--report` file. Full text and `--usage`
summarize the selection after the import roots. For `--symbol` and `--refs`,
use `--json` to see settings alongside the focused result.

- `settings.target` records the selected profile. Its origin is `host` for
  an implicit triple (the empty string), `source` for a root directive or
  `cli` for `--target`, including when the directive agrees. The top-level
  `target` in a named reference query describes the declaration. Wildcard
  queries omit this top-level field.
- The profile reports guard facts only. Pointer width is the number 32 or
  64 when known. Musl and opaque triples have empty `os` and `arch` and
  a null `pointer_width`. A recognized musl triple can still select Linux
  project options.
- `optimization.value` is the resolved level without the dash. Only build
  and test optimize. `machine.args` lists the selected group in feature
  query order. Each has one origin from `builtin`, `defaults`, `target`
  or `cli`. A CLI tune alone replaces the whole configured group.
- `defines` lists unique names in first-seen order. Each entry keeps the
  origin of its first occurrence, even if a later layer repeats the name.

Settings appear after successful root header selection. A conflicting
triple can leave validated roots visible without settings. A later error,
such as a missing symbol, retains the selection. Reports omit discarded
values and predefined macro lists from `settings`.

### Ranges and diagnostics

Every range is a pair of zero-based byte offsets `[start, end]` in the original file. The start is inclusive and the end exclusive. Equal offsets select a cursor. Index the source bytes before decoding. The writer replaces malformed UTF-8 with U+FFFD in JSON strings without changing any offsets.

Each diagnostic has a stable [code](#diagnostic-codes), a human-readable `message` and a [data object](#structured-diagnostic-data) with string or signed integer facts. Empty data is `{}`. Only incomplete data adds `data_truncated: true`. Optional `help` gives a correction. A located diagnostic includes a `location` object with `path`, `line`, `column` and `range`. Line and byte column are one-based at the range start. LF starts a new line and CR occupies a byte on the previous line. An optional `related` object carries its own `message` and `location`, possibly in a different file. For `ambiguous_query_name`, `location` identifies the operand, `related` identifies the type declaration and `secondary` identifies the SSA declaration with the same `message` and `location` fields as `related`. These locations stand alone without a source inventory. An unreadable root or usage error omits `location`.

### Cross-file usage and import suggestions

Run `xllc inspect stage-2/xllc.xlls --usage --json` on a whole module. Omit `--json` for text. This mode runs the compiler’s second pass, discards generated sections and skips IR verification and linking. A malformed body can therefore fail usage inspection while ordinary inspection still lists its interface.

On success the additional `usage` array groups observations by requesting `source`, authored `candidate`, optional enum member, provenance `kind` and import binding. Each group retains the earliest half-open byte `range` in the requester. The target’s `name`, `target_source` and `target_range` identify its original declaration or member. Use `declarations[candidate]` to find the authored contract, even if another occurrence owns its LLVM symbol. When present, `member` indexes that declaration’s members.

For ordinary globals and receiver operations with several declarations, the audit prefers a declaration in the requesting file, then the first visible included occurrence. If neither exists, the diagnostic points back to the original declaration. Provider-only declarations require an explicit registration.

Kinds are `direct` for an immediate include, `transitive` for a longer include path, `namespace` for a qualified use, `selective` for an explicitly imported operand and `inaccessible` for a currently resolved spelling outside the visibility row. Inaccessible rows give a `reason` of `private` or `missing_dependency`. Known native operands and managed uses outside their source visibility fail with `private_access`, `internal_access` or `missing_import` and locations for both the use and declaration. Names listed in an import directive do not count as uses. In `&impl %Read for %Box`, both the trait and the receiver are explicit uses in the implementing file. A selective and a namespace reference to the same authored candidate get separate rows.

For an existing import, `provider_source` identifies the provider root, which may include the file named by `target_source`. The row preserves the `exposed` spelling and any `namespace`. Within one namespace, `m::@go` and `m::@physical` get separate rows even when `@go = &alias @physical` gives them the same target. Repeated uses of each spelling share a row. A resolved receiver adds the operation name in `receiver` and the first suffix in `receiver_range`, even when an earlier address of the same function supplies the group’s `range`.

The separate `behavior` array records a concrete need per requester, kind and registration. The `implementation` kind identifies a trait witness. Use `source` for the requester, `site_source` and `range` for the evidence, and `provider_source` and `provider_range` for the registration. An empty import such as `&import "traits.xlls" {}` can supply behaviour without any ordinary usage row.

Review `suggestions` in first-observed order. Each group links a requesting `source` to a `provider_source` by a `path` relative to the requesting file. For `selective`, the public `names` form a candidate import such as `&import "str.xlls" { %Str }`. For `include`, the names explain which internal dependencies require inclusion. Check `guidance` for `separate_namespaces` when providers offer incompatible views.

The audit skips uncertain edits, including private names, ambiguous native percent names and inferred types. It cannot account for every raw operand or generated adapter. Review re-exports and behaviour before changing dependencies. No suggestion or empty array establishes that an edge is safe to delete.

### Symbol inspection

For a managed record, `build/xllc inspect stage-2/xllc.xlls --symbol %Buffer` prints `&struct %Buffer` followed by its fields in declaration order. With `--json`, read `symbol.fields` under the existing `"kind": "type"`. Native LLVM layouts retain their written headers in text output.

Use `xllc inspect stage-2/xllc.xlls --symbol @cli.usage` for one signature or `--symbol %Buffer` for a layout. Choose one inspection mode from `--symbol NAME`, `--refs NAME`, `--refs '*'` or `--usage`. The entire source graph must load and resolve its interfaces. A selected function definition runs through ordinary expansion in temporary storage. Invalid bindings in that body fail inspection. Broken sibling and callee bodies do not, provided their interfaces are valid. External declarations and non-functions remain interface-only. Selection never activates an unused external.

Run `build/xllc inspect tests/suite/callbacks/callable_types.xlls --symbol %Visit --json` to follow a [function pointer](language.md#function-types). The alias's `target.element` has `kind` equal to `function`. Its `return`, `parameters` and `variadic` fields use the declaration schema. Follow `parameters[0].type.element` to reach the inner function. Each fixed parameter has a source `range`, `mode` and `type`. A distinct lowered operand appears as `abi`. The ellipsis has no parameter row. Function types have no declaration name, linkage or body. Named references stop at their written occurrence. Inspect the named alias to follow its target.

Run `build/xllc inspect tests/suite/callbacks/callable_types.xlls --symbol %Comparator` to see the canonical spelling `ptr(i32 (ptr, ptr))`. Unsupported native fragments retain `kind` equal to `native`. Inventory inspection describes the authored contract. Run `build/xllc check tests/suite/callbacks/callback_contracts.xlls --json` to validate managed uses. Run `build/xllc check tests/suite/callbacks/callback_mismatches.xlls --json` for deliberately incompatible examples. Each `incompatible_callback` diagnostic identifies the use, the declaration and both signatures when available. A [callback contract](language.md#callback-contracts) with a pointer parameter cannot promise a live borrow, even with matching LLVM pointer types.

Use `--stats` or `--report PATH` to measure the selected worker. A successful definition commits one function. The reported `output_range` starts at byte zero of the staged definition. Expansion bytes describe that definition, with deferred literal bytes counted separately. Literal numbering starts at one for this definition, so generated names and byte counts can be shorter than in a full expansion. No final module is written, no reference replay runs and no LLVM tool is invoked. Plain `inspect` remains available to read interfaces without expanding any body.

A root selection or namespace such as `api::@go` identifies the authored provider declaration. A unique physical name, including a private helper, is also valid. Quote names containing shell metacharacters. Use `'&Status.Success'` for a dotted constant, `'&Token'` for an enum with all members and `'&Token::Word'` for one member.

JSON retains `success`, `diagnostics` and the full `sources` array. The single `symbol` object reuses the [declaration fields](#inspection-json) and original byte ranges. Functions, globals, managed layouts, native types and constants use their ordinary interface rows. Aliases add a `canonical` string with expanded nested arguments alongside the written `target`. An `enum_member` has its own name, ranges, value and inherited linkage, plus `owner` and `owner_range` for the enum name. Typed members report a percent-prefixed `owner` and their integer `llvm` spelling. Failed queries return only the diagnostic envelope.

Run `build/xllc inspect tests/suite/distinct/values.xlls --symbol %Slot --json` to compare a distinct integer’s `canonical` name (`%Slot`) with its `target.spelling` (`i32`). Select `%Key` to see the same receiver operations through an ordinary alias.

A selected type or alias adds two arrays in declaration order. `operations` lists compatible receivers under the lowercase canonical owner prefix. `helpers` lists other functions with that prefix. Distinct provider signatures retain their own source locations even when LLVM shares a declaration. Each entry gives the decoded `operation` suffix, the authored function name, source, ranges and inline signature. An unrelated function taking the same type is omitted. For example, `--symbol %Buffer` lists `view`, `append_byte`, `append`, `append_decimal`, `reset` and `destroy`. Inspection never imports a function or expands an associated body.

Each entry has an `eligible` flag and a `reason`. Eligibility checks receiver lookup and shorthand compatibility in the root file. A successful lookup reports `namespace`, `selective` or `ordinary`. A namespace contributes only when it supplied the queried type or its alias target. Failure reasons are `inaccessible`, `other_candidate`, `ambiguous_import`, `ineligible_call` and `helper`. The flag does not check a particular call’s storage, permissions, remaining arguments or trait bounds. Open generic reports describe the matching applications of each operation.

Run `build/xllc inspect tests/suite/lifetime/traits/delegation/client.xlls --symbol @check --json` to see the original trait targets. Compare `build/xllc expand tests/suite/lifetime/traits/delegation/client.xlls` to see the adapters call private scalar implementations. Each equality adapter forwards one address and loads the other operand once.

When a receiver supplies generic arguments, `specialized` gives the canonical `return` type and ordered `parameters` as strings alongside the authored descriptors. For an alias of `%Box(i32)`, a receiver of type `%Box(T)` supplies `i32` for `T`. An independent parameter `U` stays visible. Bare headers retain the original generic contract.

For a pointer parameter with explicit LLVM attributes, inspect the optional `attributes` string alongside `mode` and the lowered type. For example, `build/xllc inspect tests/suite/callbacks/contracts/handler.xlls --symbol @thread.literal --json` shows `nonnull` on the first `&ref` parameter. The spelling describes the declaration and does not establish that a caller satisfies it.

A selected definition adds `scope_range` to named parameters and a source-ordered `locals` array. Each local has `name`, `name_range`, `range`, `scope_range`, `mode`, a resolved type string in `type` and an `inferred` flag. The declaration range covers the binding statement, the assertion for an annotated native result, or the successful binding expression for a condition. Local modes are `mutable`, `&ref`, `&const`, `&owned` and `ssa`. A local `%Name = &alias Type` changes the resolved spelling of subsequent declarations without adding a row to `locals`. Module aliases use the same spelling in text inspection.

Scope ranges are half-open byte offsets inside the enclosing braces. Named parameters and ordinary SSA definitions use the whole function body. Mutable bindings use their lexical body and condition results use the successful arm. Use `name_range` to distinguish repeated names in separate arms. Reassignments add no row. SSA coverage is sparse. Inspection retains existing annotations and inferred types and omits native results with no type fact. It does not infer a type from an LLVM opcode.

Run `build/xllc inspect tests/suite/callbacks/callback_inference.xlls --symbol %Compare --json` to see the alias binder and both borrowed occurrences of `T`. Select `%Words` to see its concrete canonical signature. Select `@invoke` for the enclosing function's type parameter and the indirect call. [Generic callback aliases](language.md#generic-callback-aliases) add no hidden layout operands to that call.

Run `build/xllc inspect tests/suite/callbacks/callback_calls.xlls --symbol @main --json` to compare [indirect calls](language.md#indirect-calls) through `~slot` with the direct `@replace` call and the `read` receiver. Both uses of the same slot have `kind` equal to `indirect` and omit `target` because its contents can change between calls.

Run `build/xllc inspect tests/suite/callbacks/callback_paths.xlls --symbol @indexed --json` to see the entire `%callbacks[@next.index()]` selection as one indirect site. Its range encloses the separate direct call to `@next.index`. Use `build/xllc inspect tests/suite/callbacks/callback_paths.xlls --refs @next.index --json` to find that static reference.

A selected definition also has a `calls` array of outgoing sites in source order. Each row gives the callee’s `range` and `spelling`, its `kind` (`direct`, `receiver`, `trait`, `native` or `indirect`), its result `use` (`ordinary`, `condition`, `guard` or `propagate`) and a `deferred` flag. For a dotted call, the callee range selects the operation alone. A qualified call retains its full spelling, such as `api::%Key::hash`. A deferred expression appears once even when several exits run it. Known function targets include a `target` object with the original declaration source, name, ranges and inline signature. Authored trait methods identify the declaring `trait` and zero-based `slot`. Callee bodies are never traversed recursively. Use `--refs` for inbound references.

In focused JSON, shorthand calls also provide `argument_ranges` in written order. Slice the selected definition’s source bytes with each half-open pair. Nested calls remain part of the outer argument. For `~box.put(x, y)`, `receiver_range` selects `~box` and the two argument ranges select `x` and `y`. Type arguments and generated ABI operands are excluded. An empty array means zero explicit arguments. Raw LLVM calls omit these fields because the scanner does not split their operands.

For a concrete trait call, `target` describes the public method. Its `implementation` object gives the registration’s `source` and `range`, with the physical function under `implementation.target`. Use `--usage` to see the implementation provider in `behavior`. In the [concrete receiver example](../tests/suite/lifetime/traits/concrete/client.xlls), `--refs %Read` includes the implementation and the call. Trait references also include generic bounds and calls through those bounds. For `api::%Key::hash(~slot)`, use `--symbol api::%Key` for the trait signature and `--refs api::%Key` for the written trait name. References to the concrete target point to `hash`. `--refs @box.read` includes the concrete call even though the function is private.

Native recognition looks for a named global or SSA operand followed by an argument list at the nesting level of `call`, `invoke` or `callbr`, within 64 significant tokens. Address arguments do not add calls. Indirect SSA operands and unresolved global names omit `target`. This bounded scan does not resolve inline assembly or arbitrary constant-expression callees.

#### Cleanup in selected definitions

Run `xllc inspect stage-2/module/edits.xlls --symbol @edits.incoming` to see one deferred call referenced by two static exits. The failed `&try` and the final return each replay action #1. Only one path runs per invocation.

The JSON `cleanup.actions` array assigns one-based IDs in registration order. Each action includes its source `range`, lexical `scope_range`, `kind` and `target`. For owners and provisional parameters the target is an empty string. A trait target also gives its method `slot`. A `defer` uses the signature already shown in `calls`. Its `filter` is `always`, `success` or `failure`. Owners and provisional parameters omit this field. An `owner` or `provisional` row identifies an obligation for tracking. Only an explicit defer adds an exit step.

`cleanup.events` records static decisions in compiler traversal order. An exit has an `outcome` and ordered `steps` for the selected registrations leaving scope, newest first. An outcome of `success` or `failure` can have an empty sequence if every registration is skipped. A dynamic boolean return with only unconditional cleanup uses `either` for its shared sequence. Owner transitions omit `outcome`. Each step references its `action`. A `direct` defer runs if that exit is reached. A consuming argument records `reserve_own` and `transfer_entry` on entry. Both forms of `&disown` record a `release` transition spanning the entire statement. A deferred consumer appears as a selected step on its own defer ID. A fallthrough points at the closing brace. For `&scope`, compare that range with the end of each exiting action’s `scope_range`. Outer actions remain pending. Return, failure, absence, failed propagation, break and continue retain their own source ranges. Scopes with no registrations to exit add no steps.

Run `xllc inspect tests/suite/lifetime/results/optional.xlls --symbol @scan --json` to compare two optional exits. The standalone call can leave before the unconditional defer. Absence in the nested argument runs that defer before failure cleanup. A present result continues to the return and selects success cleanup.

Run `xllc inspect tests/suite/lifetime/ownership/boolean_defer.xlls --symbol @dynamic --json` to see both possible outcomes of one boolean return. The two return events share a source range. Both use the same registration IDs and only the selected steps differ. The nested argument has a separate `try_failure` range. A successful `!i1` or `?i1` return has outcome `success` even when its payload is `false`.

Run `build/xllc inspect tests/suite/lifetime/bootstrap/moves.xlls --symbol @visit --json` to compare two moves on one arm with an untouched owner on its sibling. The failed guard skips both moved sources. The sibling return still destroys the original. Use `make test TEST=lifetime/bootstrap/moves` to compare the executed order across stages.

Run `build/xllc inspect tests/suite/lifetime/bootstrap/results.xlls --symbol @visit --json` to see which owners are active on each failed guard. Compare with `make test TEST=lifetime/bootstrap/result`, which also checks that producer failure leaves the hidden output untouched.

Run `make test TEST=library/acquisition` to compare [guarded external handles](compiler/bootstrap.md#external-failure-sentinels) in both stages. A controlled provider rejects allocation and opens, then fails each close to check error precedence in the compiler's file helpers.

Run `build/xllc inspect tests/suite/lifetime/ssa-owners/handles.xlls --symbol @run --json` to see an inferred SSA owner. The local has mode `&owned` and name `%fd`. The two exits share the same owner and deferred call IDs. For explicit adoption and a bare release, inspect `@adopt` in the same file. Run `make test TEST=lifetime/ssa-owners` for the unoptimized bitcode and managed-use checks.

Transitions refer to one `action`. A reservation (`reserve_own` or `reserve_take`) leaves the caller responsible if a later argument fails. An unconditional transfer commits at `transfer_entry`. A plain whole owner and an explicit `&move` both identify the argument range. For a deferred transfer, the reservation and commitment follow the selected exit in the event stream. Inspect `@run` in [the consuming call trace](../tests/suite/lifetime/consuming/trace.xlls) to see both exits. The parameter mode `&owned &ref` has ABI `ptr`. A conditional transfer commits at `accept_success` and leaves the caller responsible on rejection. Moves, reactivation and changed join states also reference the original ID. Events can describe mutually exclusive paths or repeated loop bodies. They do not predict runtime counts.

### Finding references

Run `xllc inspect stage-2/xllc.xlls --refs @cli.usage` to see each use of a function, including repeated calls, recursion and uses in its own file. Use `--refs '*'` to collect resolved sites across all targets or `--usage` to group cross-file dependencies. Add `--json` for machine output. Both reference forms and grouped usage resolve bodies without invoking LLVM or a linker.

To include tests, select the file that owns them and add `--tests` before or after either reference form.

```sh
build/xllc inspect vendor/xllc-lib/lib/memory/arena.xlls -I vendor/xllc-bindings/bindings/libc -I lib=vendor/xllc-lib/lib --refs @arena.create --tests --json
```

By default the arena file has no production calls to `@arena.create`. This query finds five calls in two tests. As with `test FILE`, only the selected root activates its tests and `&cfg(test)` imports and helpers. Dependencies stay in production mode, so selecting the compiler root leaves the arena tests inactive. Inspection resolves the active code without generating a harness, invoking Clang or running tests.

In JSON, follow a site's `enclosing` index into `declarations`. A test has `kind` of `test`, its description in `name`, and a `source` index. The `range` covers the declaration and `name_range` includes the quotes. Separate tests can share a description.

Before changing a named LLVM global, run `build/xllc inspect tests/suite/modules/navigation/globals/client.xlls --refs data::@counter --json` on the [example client](../tests/suite/modules/navigation/globals/client.xlls). The six sites include reads, writes and addresses in functions and global initializers. Each has kind `reference`. Use the range and enclosing declaration to read the instruction. Inspection does not classify opcodes or follow a pointer after it leaves the named operand.

For a [shared opaque type](compiler/modules.md#shared-opaque-types), `--refs %FILE` groups explicit sites from all providers under one identity. A qualified query such as `--refs io::%FILE` points to the namespace’s declaration and returns the same sites. The declaration inventory keeps each occurrence. Use `--usage` for the provider visible at each cross-file use and for import suggestions. A provider’s own signature creates no dependency on another copy of the type.

Run `xllc inspect stage-2/xllc.xlls --refs %Buffer` for explicitly written type names in signatures, fields, nested pointers, generic arguments and local annotations. A root namespace such as `--refs api::%Buffer` selects the same authored type and preserves each use’s full written spelling. An alias query follows the written alias identity. Querying the underlying type includes its spelling in the alias declaration. Inferred types, generated lowering and ambiguous native percent tokens are excluded. Resolved provider signatures are included even when an external prototype remains inactive. Use the site's `enclosing` index to find that prototype in the inventory. Each type site has kind `reference` and contributes no callers.

Use `xllc inspect stage-2/xllc.xlls --refs '&Status.Success'` for a standalone dotted constant or `xllc inspect stage-2/xllc.xlls --refs '&Token::Word'` for one enum member. Quote the entire operand so the shell passes the ampersand literally. A dotted key cannot select an enum member. For a namespace registered in the root, use a spelling such as `'ns::&Code::Ready'`. The result includes references through other spellings of that symbol. Import registrations and declarations do not count as sites.

Use a unique authored function or global name anywhere in the active graph, including private helpers. A selective alias registered in the root takes precedence over an ordinary spelling. A root namespace also works, for example `--refs api::@open`. Distinct authored prototypes can be ambiguous even when they share one LLVM symbol. An unused target succeeds with zero sites.

For a named query, text starts with the declaration location, lists sites in source inventory and byte order, and counts sites, distinct calling functions and files containing sites. Calls include ordinary receiver operations, deferred calls and direct native calls. An address stored in a global or passed as a callback does not establish an indirect caller. Declarations, registrations, comments, strings and generated uses are excluded.

Named reference JSON retains the ordinary inspection inventories and adds two fields.

- `target` has the authored `name`, `candidate`, `target_source` and `target_range` used by the usage report. For enum members, `member` is the zero-based position in the owning enum and `target_range` selects just the member name. Look up the declaration with `declarations[target.candidate]`.
- Each entry in `references` has a `source`, half-open byte `range`, exact source `spelling` and `kind` of `call`, `address` or `reference` for an unclassified site. The optional `enclosing` indexes the declaration containing the site, including a global initializer. A qualified reference spans the full spelling. A receiver site spans the operation name alone.

Macro references keep the physical spelling and range, even when several calls expand the same template. The optional `expansion` matches the invocation number in the enclosing function’s focused inspection. Use `enclosing` and `expansion` together within one result. Declaration zero is valid. Invocation numbers restart in each function and ordinary sites omit `expansion`. Repeated observations of the same role at one site collapse into a single row. If a macro uses the same argument as both an address and a call, both roles appear at that range, address first.

Before renaming an alias, run `build/xllc inspect tests/suite/modules/function-aliases/namespace.xlls --refs 'm::@go' --json`. All eight sites resolve to `@physical`. Two spell it `m::@go` and one spells it `@go`. Querying `@physical` returns the same rows. For a receiver call such as `%p.read()`, the spelling is `read`.

### Auditing callers and function addresses

Quote the star so the shell passes one literal operand. `--refs '*'` and `--refs='*'` collect the same sites in one traversal of the active graph. Text shows the enclosing name when known and the resolved destination after `->`. JSON lists the same sites in the same order. Each row carries its own `candidate` and, for an enum member, a zero-based `member` within `declarations[candidate].members`. Shared opaque types use one identity across providers. A successful query can return an empty array. Check the exit status before consuming the report. Failed source inspection retains settings and diagnostics and omits the inventory and sites.

From a checkout, use [the inventory fixture](../tests/suite/modules/navigation/inventory/root.xlls) and `jq` to print the role, enclosing name, written operand, authored index and physical symbol owner.

```sh
build/xllc inspect tests/suite/modules/navigation/inventory/root.xlls --refs '*' --json > build/refs.json &&
jq -r '
  .declarations as $d
  | .references[]
  | select(.kind == "call" or .kind == "address")
  | [.kind, (if has("enclosing") then $d[.enclosing].name else null end),
     .spelling, .candidate, $d[.candidate].owner]
  | @tsv
' build/refs.json
```

The two calls from `@main` to `a::@shared` and `b::@shared` select candidates 9 and 11. Both have owner 9. Count distinct callers by `enclosing` for each target owner, keeping only `call` rows with a known enclosure. The `@alias` initializer takes the address of `@later` (candidate 1, owner 4). Keep that row in a separate address audit. It establishes no indirect call. Preserve sites without an owner for source-level review. Repeat the query for other roots and build options, joining results by source path and range because indices are local to each report.

### Direct edges

Each active directive contributes one row to `edges`, including repeats and requests for an already loaded source. Ordinary includes appear in depth-first discovery order, followed by imports in registration order with each newly discovered provider’s includes. A standalone file has an empty array.

Each row has a `kind` of `include` or `import`. The zero-based `source` and `provider_source` indices identify the requester and direct target in `sources`. The half-open byte `range` belongs to the requester and includes an active guard but excludes indentation and trailing comments.

Text inspection lists these rows before declarations. For example, `/work/main.xlls:2:1  edge include source 0 provider 1 range [17, 46)  /work/inspect-child.xlls` points to the directive and names its canonical target.

### Import inventory

When imports are present, `imports` lists registrations in include-expanded order. Repeated directives keep their own rows. Each row has a `source` index, a directive `range` and either a `header` key or an authored relative `path`. The `provider_source` index identifies the canonical catalogue root in `sources`. A nested declaration can belong to a different file.

Namespace registrations have a case-sensitive `namespace` and a `namespace_range` covering just the alias. Explicit lists have a `selection_range` covering both braces and their contents. Their `selections` array keeps each authored `name` with its sigil and its own byte `range` in source order, including duplicates. An empty list has `selections: []` and retains its import edge. Text inspection prints the original directive, including multiline lists.

`available_count` counts all exports in that provider. `symbols` and the parallel `bindings` array track namespace uses alone, once per exposed name in first-use order. An address counts as a use. Each compatible contributor to a merged namespace gets credit. Function and storage names omit the leading `@`. Types and literals keep their sigils, including the owner in `&Code::Two`.

Explicit lists record names under `selections` and leave `symbols` and `bindings` empty. Run `inspect --usage` to find actual unqualified uses of selected names under `selective`. An unused selection can activate an external declaration without creating a usage row.

All source indices refer to `sources` and all ranges use the original file's bytes.

| Fields | Meaning |
|---|---|
| `name`, `first_use_range` | Exposed component and complete qualified reference within the registration's source |
| `physical`, `source`, `name_range` | Physical spelling and name location in the provider, including a member’s own location |
| `export_source`, `export_range` | Explicit mapping's exposed operand, omitted for a default export |
| `target_source`, `target_range` | Source and name range of the selected entry in `declarations`, including a compatible explicit declaration or definition |

Text inspection appends the same registrations after the declaration list. Each used name shows its first use and physical origin, with an export location for an explicit mapping and a target location when the module reuses a different declaration.

### Declaration inventory

`sources` lists canonical paths in first encounter order, including empty files, with the root at index zero. Ordinary, `--usage` and both forms of `--refs` JSON share the same `declarations` array for the same graph and settings. The array starts with ordinary declarations in include order, followed by deferred provider occurrences in discovery order. It retains dormant prototypes and distinct compatible declarations that share a symbol. Repeated paths to the same physical occurrence share one row. Selected tests appear under `--tests`. Statement macros have their own `macros` inventory.

**Migration.** The redundant `declaration` field has been removed from usage rows and reference targets. Read the zero-based `candidate` from each usage row, from `target` for a named query or from each reference for a wildcard query. Use it and any `enclosing` directly as indices into this result’s `declarations`. Retain anonymous rows such as `impl` even when displaying only named declarations. Keep the original indices if you filter rows. A different root or configuration can change the numbering.

Participating functions and globals have a numeric `owner`. Follow it once to the declaration that claims the physical LLVM symbol. It can be zero, the row itself, or a later definition. A global alias owns its own symbol. Dormant prototypes and other namespaces omit this field. Check for field presence before comparing the owner with the row index. Ownership grants no access and makes no guarantee about the number of emitted headers. Focused `--symbol` results omit the inventory and numeric owners. Their enum members still have a string `owner`.

For example, run `xllc inspect tests/suite/modules/navigation/inventory/root.xlls --refs b::@shared --json`. Candidate 11 identifies the declaration in `b.xlls`, its owner 9 identifies the shared physical declaration in `a.xlls`, and the call’s enclosing candidate 6 identifies `@main`.

Each declaration has a numeric `source` index, `kind` and collected statement `range`. Named declarations include `name` and `name_range`. Nested ranges inherit that source. A balanced function, managed type or enum body adds a brace-inclusive `body_range`. Its start marks the end of the header. The inventory excludes body expressions, global initializer text and generated backing storage. A global range covers the collected statement and does not attempt to delimit arbitrary multiline initializer continuations.

Managed types, aliases, constants, enums and traits report effective `linkage` as `public` (the default), `private` or `internal`. Enum members inherit the enclosing declaration’s linkage. An explicit modifier belongs to the declaration range and appears in text output. Native LLVM types omit `linkage`.

| Kind | Additional fields |
|---|---|
| `impl` | Anonymous implementation with `header_range` up to the opening brace and brace-inclusive `body_range`. |
| `constant` | Scalar `value` is the computed operand as a string, preserving integer precision. For named bytes, `value` preserves the authored spelling. `value_range`, `bytes` (logical length), `embedded` (boolean) and `representation` (`pointer` or `slice`) describe the operand without including file contents. |
| `enum` | Ordered `members`, each with unqualified `name`, `name_range`, `range` and computed string `value`, including implicit successors. Typed groups add `llvm` and use the domain name, for example `%Opcode`. |
| `type` | Managed types have ordered `fields`, each with `name`, `name_range`, `range` and `type`. Native types have `native: true` and omit fields. When present, `rhs` and `rhs_range` select the layout after `type`, including internal trivia. |
| `alias` | `target` records the written type and its nested arguments. The `llvm` spelling, when different, reflects the resolved target. |
| `global` | Known assignments include `storage` (`global`, `constant`, `alias` or `ifunc`), effective `linkage` and boolean `definition`. Unknown prefixes omit these properties. |
| `function` | Effective `linkage`, boolean `definition` and `variadic`, a `return` type and ordered fixed `parameters`. Each parameter has `range`, `mode` (`ordinary`, `mutable`, `&ref`, `&const`, `&owned` or `&owned(success)`) and `type`. Named parameters add `name` and `name_range`. A distinct passing type adds `abi`, for example `ptr` for a reference to an array. |

A `trait` row contains a `methods` array of source function signatures in slot order. Constrained generic parameters include a `constraints` array of trait names and source ranges in table argument order. Inspection omits generated adapters and hidden context parameters.

Run `build/xllc inspect tests/suite/generics/views/fixed.xlls --symbol %Read --json` to see the receiver specialization return `ptr(&const i32)`. Bootstrap translation erases access for layout, so use native inspection to confirm the qualification. A binder declared with `T: &const` has `preserves_access` set to true. A protected application argument has `qualified` set to true. Its range selects the element type. A pointer’s own `readonly` flag independently describes access through that pointer.

Generic functions, managed types and aliases add an ordered `generics` array. Each entry has a `name` and a `range` selecting the binder in the attached parameter list. The declaration range still starts at the declaration itself. Inspection compares corresponding binders by position. The inventory keeps the declared result and source parameters. Expansion adds the [hidden ABI operands](compiler/extensions.md#uniform-calling-convention). Native [direct calls](language.md#functions-and-direct-calls) supply these operands from explicit type lists or known argument annotations.

### Source types

Each descriptor has a `kind` and `range`. The `spelling` preserves the occurrence's source text. A `named` reference uses its declaration's `name` and adds `spelling` only for a different use-site spelling. A named application adds an ordered `arguments` array of type descriptors with their own ranges. Traversal stops at the constructor identity and never follows recursive field definitions. A distinct lowered value type adds `llvm`.

- `variable` identifies a use of a declaration-local parameter by its spelling and has no standalone LLVM type.
- `native` retains a primitive or opaque inline spelling.
- `pointer` adds `element` only for an annotated pointee. Each protected pointer layer adds `readonly: true`, including opaque `ptr(&const)`.
- `array` has an `element`, resolved decimal string `count` and original `count_range`, which may select a symbolic count.
- `aggregate` retains the inline spelling. Structures have ordered `members` of type descriptors. Packed structures wrap the inner structure as `element`. Vectors have an `element`, `count` and `count_range`.

For a labelled aggregate alias, the descriptor also includes ordered `fields`. Each field has a `name`, zero-based `ordinal`, `canonical` type after substitution and `llvm` when its layout is known. A nested labelled literal has its own `fields`. The source `arguments` and their ranges remain separate. Run `build/xllc inspect tests/suite/generics/field-views/recover.xlls --symbol @read --json` to see the return spelling `%Overflow(i64)`, its LLVM layout `{ i64, i1 }` and the concrete `value` and `overflow` fields.

## Diagnostics

Stage 1 needs only a short explanation with a source location when available, with fail-fast behaviour. Avoid implementing the native diagnostic renderer in Python.

Stage 2 must make the first reported error actionable **from the first native milestone**. Record source spans for declarations, fields, parameters, delimiter openers, arguments and individual path accesses. Keep diagnostic creation separate from text and JSON rendering.

- Identify the file, line, column and smallest useful span. Render the relevant source with a caret or underline.
- Explain the failed rule and show expected and actual types, arity or tokens when known. Point back to the relevant declaration or opening delimiter.
- Give a concrete correction when supported by the evidence. List available fields or missing parameters where helpful. Do not recommend an unchecked reinterpretation just to silence an error.
- Recover at reliable statement or block boundaries where practical. Suppress errors caused by an earlier invalid construct.
- Test diagnostic content and locations alongside functionality. Preserve origin spans so include chains and downstream LLVM diagnostics can be mapped to source. Until accurate remapping exists, label LLVM locations as generated IR.

Run `build/xllc check tests/suite/errors/fields/missing-deref.xlls` for a pointer to a struct with a known field.

```text
missing-deref.xlls:6:20: error[missing_dereference]: '~obj/next' has type 'ptr(%N)', but field selection requires struct storage
  |  ret i32 ~obj/next/value
  |                    ^^^^^
missing-deref.xlls:4:34: note: pointer type here
help: dereference the pointer first with '~obj/next[]/value'
```

With `--json`, `data.path` selects the pointer expression, `data.type` describes its type and `data.field` names the requested field. The related location identifies the pointer type when available. The compiler suggests inserting `[]` only when the immediate pointee declares that field. An opaque pointer needs an element annotation first. A scalar pointee has no named fields.

For `invalid_field_base`, start at the highlighted field. The related note
points to the active storage binding or SSA definition when known. In
`~count/len` with `~count: i64`, use the scalar directly or select the
intended struct. For an array, select an element first. JSON reports
`data.base`, `data.field`, `data.type` and `data.reason`. An `unresolved`
reason means the compiler could not establish a named layout for the
complete spelling. Check the declaration before changing the access.
For example, if `%Thread` is a visible struct and a local declares
`%Thread algin 16`, the secondary note points to `algin 16`. JSON retains
the full type and adds `data.known_prefix` and `data.suffix` when the
struct name is unambiguous. The compiler leaves the spelling unchanged.

For a nested selection like `~state/history/slot/value`, the related note
points to the declaration of `slot` when that field supplied the failing
base. JSON names it in `data.base_field` and identifies its record in
`data.containing_type`. An index or dereference breaks this link. If the
written type is an alias with a known target, a secondary note points to
the active alias declaration. Compare `data.alias` with
`data.representation` before changing the access.

### Diagnostic codes

Starting in [I12a](https://github.com/jacogr/xllc/issues/78), give every native primary diagnostic a stable, nonempty lower snake_case identifier. Render `error[duplicate_field]: ...` in text and `"code": "duplicate_field"` in JSON. Unlocated failures follow the same rule. Attached notes and help belong to their parent.

Choose a code by the failed rule and likely correction. Reuse `missing_return_type` across equivalent sites. Distinguish `unknown_field` from `missing_dereference`. Keep names independent of wording, severity, command, source values and internal phase. Once published, preserve each code’s meaning and never recycle it. Consumers should accept unfamiliar codes and use the message, severity and available location.

Store `code: %Str` as a borrowed static literal in `%Diagnostic`. Require it in `@diagnostics.error` and direct record construction. Avoid numeric translation tables. Check representative codes alongside actionable text, locations and exit status. I13 validates the spelling of returned codes and parity across renderers.

The following examples identify existing conditions. The source location, attached notes and help remain part of the same diagnostic.

| Code | Condition | Optional facts |
|---|---|---|
| `borrowed_owner` | An explicit owner initializer adopts a known [non-owning address](language.md#address-origins) | |
| `duplicate_field` | A managed type repeats a field name | `field` (string), `first_ordinal` (zero-based integer) |
| `missing_return_type` | A function header omits its result type | |
| `unreadable_source` | The root or an included file cannot be read | `path` (attempted path string) |
| `ambiguous_reference_target` | Several authored declarations match the query | `mode`, `query` and a related location for the first declaration |
| `unknown_reference_target` | No supported declaration matches the query | `mode`, `query` |
| `expected_function` | The selected symbol is a different kind of declaration | |
| `missing_function_body` | A definition is incomplete or `--function` selected a prototype | |
| `unsized_type` | A layout query requires a sized type. For a numeric literal at module scope, the location covers the literal and help shows an explicit type, for example `&sizeof(i32)`. | For numeric literals, `query` (`&sizeof` or `&alignof`) and `literal` (source spelling) |
| `unknown_named_type` | A named type or type constructor cannot be resolved | `name` (written type name) |
| `unknown_binding` | A mutable binding is inactive at this use | `name` (written binding name) |
| `unknown_function` | A shorthand call has no matching function | `name` (written call target) |

A bare copy such as `%q = %p` triggers `unsupported_ssa_copy` at `%p`,
even if `%q` is unused. Remove the assignment and use `%p` directly.
For a checked pointer view, `%q: ptr(i8) = %p` and `%q = ptr(i8) %p`
both emit an instruction defining `%q`.

A direct slice literal such as `%wire = &s"abc"` triggers `invalid_ssa_operand` at the literal. Adding a type to the SSA name still leaves a constant where LLVM requires an instruction. To keep the slice in storage, import `%Bytes` from `<lib:slice>`, write `~wire: %Bytes = &s"abc"` and use `&addr(~wire/data[1])` for the second byte. A native instruction can still take a slice literal as an operand.

For a missing or ambiguous lookup, `data.mode` is `symbol`, `refs` or `function`. The message includes the option and the original argument. For example, `inspect input.xlls --refs 'api::@missing' --json` preserves `api::@missing` in `data.query`, including the namespace. A resolved target with no uses still returns a successful empty reference list.

An unreadable root has no source span. Its message starts with `xllc: error[unreadable_source]:`. Usage errors exit with status 2. Source errors exit with status 1.

## Structured diagnostic data

I12a adds optional facts to primary diagnostics. I13 serializes them in a `data` object, using `{}` when there are none. Each key is a unique lower snake_case identifier within that diagnostic. Strings and signed 64-bit integers become JSON strings and numbers. String lists become ordered JSON arrays. Keep each key’s meaning and value type stable for a given code. Consumers must tolerate missing and unfamiliar keys.

For `unknown_named_type`, `unknown_binding` and `unknown_function`, the message and `data.name` preserve the token at the primary range, including the sigil and any qualification. For example, `build/xllc check tests/suite/errors/conditionals/local-escape.xlls --json` reports `~x` because its declaring arm has ended. A constructor such as `%Missing(i32)` reports just `%Missing`. Visibility errors have their own diagnostics.

When `conflicting_function_signatures` or `duplicate_function_definition` includes `data.name` and a first definition note, compare both bodies. Private linkage and selective imports preserve the physical LLVM name. Rename one definition and its uses if both are needed. For a prototype mismatch, check the return and parameter annotations instead.

Shorthand call diagnostics include `callee` when available. For `wrong_arity` and `wrong_type_arity`, `expected` and `actual` are integer counts for the written argument list. A receiver is outside that list. For `argument_type_mismatch` and `invalid_reference_argument`, `expected` and `actual` are source type spellings. An untyped literal supplies its spelling instead. The zero-based `parameter` includes the receiver at position zero and excludes hidden ABI operands. For example, a mismatch at `@foo(i64 42)` against `declare void @foo(i32)` gives `{"callee":"@foo","parameter":0,"expected":"i32","actual":"i64"}` in both check JSON and the report. For `invalid_move` with a `parameter` index, follow `related` to the non-consuming parameter. Transfer to a consuming parameter or use a borrowing interface without `&move`. Removing `&move` alone can attempt an owner copy.

For `conflicting_type_arguments`, `data.variable` names the generic parameter. The `first_type` and `conflicting_type` strings preserve source annotations in inference order. The related location identifies the first constraint and the primary location identifies the conflict. When inference leaves a parameter unbound, `missing_type_arguments` supplies only `data.variable`. For a missing binder, follow the help to supply a complete type list, a typed argument when the binder occurs in a parameter, or a destination annotation when it occurs in the result. The same code for an omitted alias argument list carries no inference facts.

For `check` and `inspect`, an unrecognized flag such as `--jsno` produces `unknown_option`. A missing name after `inspect`’s `--symbol` or `--refs` produces `missing_option_value`. Both diagnostics identify the flag in text and in the JSON string `data.option`. An unconsumed `--json` selects the report format even when the name is missing. These usage errors exit with status 2. Passing two input paths still produces `invalid_input_count`.

`missing_element_annotation` points to the brackets that need an element type. In [the chained store](../tests/suite/errors/opaque_elements/chained-store.xlls), `%p[][0] = i32 42` needs the layout of `%p[]` before the compiler can index the next pointer. Changing the parameter to `ptr(ptr(i32)) %p` also supports a chained read. With `ptr(ptr) %p`, the first step is known and the explicit `i32` supplies the final write type. That type applies only to this write. For a read-only destination, use writable storage with an annotated pointer such as `ptr(i32)`. A type on the write cannot grant access. Compare [the valid paths](../tests/suite/errors/opaque_elements/annotated.xlls).

For `storage_type_mismatch`, `expected` describes the destination and `actual` describes the supplied value. Both strings preserve source-level pointer annotations. For example, `build/xllc check tests/suite/errors/fields/deep-assignment.xlls --json` reports `{"expected":"ptr(ptr(i32))","actual":"ptr(ptr(i8))"}`. Use the diagnostic’s `help` for byte literals or conversions between integer domains. LLVM checks raw SSA results whose source types are unknown.

When the destination drops only `&const`, preserve it at the same pointer level. If `%nested` has type `ptr(ptr(&const i8))`, write `%p = ptr(ptr(&const i8)) %nested` to keep the inner pointer read-only.

For `incompatible_callback`, compare the required signature in `expected` with the supplied signature or data address in `actual`. A zero-based `parameter` identifies the first incompatible callback parameter. A return type mismatch has `"component":"return"`. The `related` and `secondary` notes point to the required and supplied contracts respectively. Shape and unsupported ABI failures can leave the position unknown.

For `readonly_store`, `data.path` preserves the written destination. When available, `related` identifies the parameter, local reference or pointer type that restricts the write. Inline fields and array elements retain the enclosing restriction. Following a pointer uses the pointee access declared at that level.

For `unreleased_owner`, the primary range identifies the uncovered exit and `related` points to the acquisition. A `secondary` location can identify a conflicting transfer, release or scheduled call. The `exit` and `outcome` strings use the [cleanup inspection](#cleanup-in-selected-definitions) vocabulary. A named owner adds `owner` including the sigil. A skipped release can add its source spelling in `scheduled`. Check the indicated path before adding a defer. In particular a rejected conditional transfer leaves the argument with the caller while success consumes it.

Store up to eight facts. On duplicate keys or overflow, keep the first values, preserve the original diagnostic and emit `data_truncated: true` alongside `data`. Omit the flag otherwise. A list counts as one fact regardless of length. Native expansion records `unknown_field` with `type`, `field` and `available` in declaration order. Preserve human guidance even when facts are present.

Producers supply typed values. The shared diagnostic renderer for `inspect` and `check` escapes and formats them by value kind without dispatching on diagnostic codes. See [fact storage](compiler/architecture.md#diagnostic-facts).

## Keep Make small

Use one Makefile, the Python standard library and the [tools for the selected task](#tool-requirements). Let `LLVM_BIN` select the tool directory, for example `make test LLVM_BIN=/opt/homebrew/opt/llvm@22/bin`. Keep output under `build/`. No automatic installs, package manager or second build system.

| Target | Responsibility |
|---|---|
| `make` or `make build` | Build both numbered stages and the distributable `build/xllc` from the selected host root |
| `make verify` | Compare existing stage-2 and final bitcode byte for byte. Missing or different files fail without rebuilding |
| `make test` | Build and run the [command fixtures](#shared-tests). Select with `TEST=language/buffer`. |
| `make test-asan` or `make test-asan-leaks` | Run [local ownership checks](#local-ownership-sanitizers) with AddressSanitizer and optionally LeakSanitizer |
| `make install` | Stage only `$(DESTDIR)$(PREFIX)/bin/xllc`. |
| `make package` | Create the [native archive and checksum](distribution.md) with the executable, manifest, README and both licenses |
| `make bench` | Verify the shipping compiler and [measure repeated workloads](compiler/bench.md) |
| `make clean` | Remove generated artifacts under `build/` |

One Make recipe owns `build/xllc`. The Python translator in `stage-1/` compiles `stage-2/xllc.xlls` into `build/stage-1/xllc.bc`. The first native compiler emits `build/stage-2/xllc.bc` and the [dependency graph](inputs.md#reports-and-make) `build/xllc.d`. The second native compiler emits `build/xllc.bc`. Clang links each generation before the next runs. Requesting an intermediate directly uses the same recipe, including under parallel Make.

Make tracks active inputs outside `stage-2/` as well as the compiler sources. Unrelated files and inactive platform inputs do not trigger a rebuild. The readable `build/settings` records the host OS and architecture, checkout, root, both module directories, LLVM directory, bootstrap producer, Clang, link flags and resolved tool paths. Run `make clean` after changes invisible to timestamps or tool paths.

Make passes `-I "$BINDINGS_DIR" -I "lib=$LIB_DIR" -I "llvm=$LLVM_BINDINGS_DIR"` to Python and both native translations. The defaults are `vendor/xllc-bindings/bindings/libc`, `vendor/xllc-lib/lib` and `vendor/xllc-bindings/bindings/llvm`. Native bootstrap commands pass `--no-config`. For example, `&import <lib:array> { %Array, @array.reserve }` selects `$LIB_DIR/array.xlls`. To relocate only the library, run `make build LIB_DIR="/path/to/shared library/lib"`. Keep the same settings for `make test` and `make bench`. Changing any root path invalidates the settings record even if the files are older than the compiler. The native depfile records the selected inputs.

Run `make verify` to compare the two native translations without rebuilding.

Each manifest names its tools. `COMPILER=/absolute/path/to/xllc` overrides the native driver in rows using `{xllc}`. Bootstrap commands and the three build products used for reproduction remain independent.

Run `make -q` to check freshness without writing files. A missing intermediate, graph or settings record, changed settings or stale inputs trigger all three translations and links. Make invalidates settings before rebuilding and replaces the final executable only after linking succeeds. Settings are published last. After a failure, retry with `make`. Use `make verify` for comparison alone, including after a suspected mismatch.

### Inspect the active bindings

Supply existing directories with `-I DIR` or `-I name=DIR` on `inspect`, `expand`, `check`, `build` and `test`. Both joined and separate forms work. See [lookup rules](bindings.md#logical-binding-keys) and [Make dependencies](inputs.md#reports-and-make).

Look up an import’s `provider_source` in `sources` to find the canonical file. To inspect the compiler’s active imports from the checkout, run

```sh
build/xllc inspect stage-2/xllc.xlls --json
```

The `header` field retains the authored angle spelling without delimiters, including a named prefix when present. The `range` covers the original directive. Read the file listed in `sources` to apply byte offsets before decoding.

### Compiler version

`make build` writes `build/version.txt` using the latest commit’s UTC author date and time and the first seven hexadecimal digits of its revision. All three compiler generations embed this one-line file with `&embed z"../build/version.txt"`. The CLI supplies the major and minor components. For example, `build/xllc --version` prints `xllc 0.0.261219.1114-2e5445d`. Running the binary requires no Git checkout or version file.

Make checks the metadata on each build and preserves the file timestamp when its contents match. For an archive without Git metadata, supply the build component explicitly with `make build XLLC_BUILD_VERSION=261219.1114-2e5445d`. Invalid overrides fail before replacing the file.

### Source bootstrap

Clone with `git clone --recurse-submodules https://github.com/jacogr/xllc.git`.
After switching revisions run `git submodule update --init --recursive` to match
the recorded revisions of `vendor/xllc-bindings` and `vendor/xllc-lib`. Once the toolchain and sources are present, `make clean`,
`make build` and `make verify` work offline. Make never fetches a dependency.

When upgrading from the standalone libc submodule, Git may leave the old
`vendor/ll-libc` checkout as an untracked directory. The build ignores it.
Keep any local work there and update overrides that still point to it.
Set `BINDINGS_DIR` to the directory containing `stdio.h.xlls`, now
`vendor/xllc-bindings/bindings/libc`. The JSON reader also needs `<llvm:bit>` through Reader and endian. Set `LLVM_BINDINGS_DIR` to the sibling `bindings/llvm` directory.

Git source archives omit submodule contents. Extract the
[xllc-lib archive](https://github.com/jacogr/xllc-lib/archive/b38f688c03086dfec576c47a4f44c29c0a18b3dc.tar.gz)
beside the compiler archive. Keep the entire `lib` directory intact.
The [compiler's string helpers](#compiler-string-contracts) borrow read-only byte slices.

Extract the [bindings archive](https://github.com/jacogr/xllc-bindings/archive/40a12abdf2fdf4cc2d38eb4f5981b6c13c537c78.tar.gz)
separately. Set the version to the compiler commit's UTC author date and short SHA.
For example, from the extracted compiler root with the library alongside it, run

```sh
export LIB_DIR="$PWD/../xllc-lib-b38f688c03086dfec576c47a4f44c29c0a18b3dc/lib"
export BINDINGS_DIR="$PWD/../xllc-bindings-40a12abdf2fdf4cc2d38eb4f5981b6c13c537c78/bindings/libc"
export LLVM_BINDINGS_DIR="$BINDINGS_DIR/../llvm"
export XLLC_BUILD_VERSION=261219.1114-2e5445d  # replace with the compiler revision
make build
make verify
make test
```

For manual native commands in the extracted compiler tree, follow the [explicit inventory example](#compiler-checkout) with `--no-config`. Set each root independently. Point `BINDINGS_DIR` at the directory containing the `*.h.xlls` files and `LIB_DIR` at the directory containing `array.xlls`. The installed executable
and nightly packages ship without a catalogue.

Run `make build LLVM_BIN=/path/to/llvm/bin` from the repository root, followed by `make verify`. A clean checkout needs only Python and the host toolchain to start the [three-generation build](#keep-make-small). No prebuilt XLLC executable is required.

For a clean build with an external catalogue, use the [external binding rehearsal](#external-binding-rehearsal).

### Updating xllc-lib

The compiler uses the library revision recorded in Git. Installed binaries
embed the compiled helpers and run without either submodule. To update the
library in a clean compiler checkout, first test and merge the helper changes
upstream. Fetch the merged commit in `vendor/xllc-lib`, then run
`git -C vendor/xllc-lib switch --detach <merged-commit>` and
`git add vendor/xllc-lib`. Update the [source archive](#source-bootstrap)
link to the same full commit ID. Check the staged revision with
`git diff --cached --submodule=short -- vendor/xllc-lib`.

Commit the pin and archive link together on the compiler branch. Verify that
commit in a fresh recursive checkout with `make build`, `make verify` and
`make test`. Use [inspect usage](#cross-file-usage-and-import-suggestions)
to check which modules supply the imported names. To compare self-host costs,
run the [benchmark](compiler/bench.md) on each revision with the same toolchain and flags.

### Compiler string contracts

The compiler imports `%Str`, counted equality and the following string
operations from xllc-lib's `lib/str.xlls`.

- `@str.slice(text, start, end)` borrows a validated half-open range. Even
  an empty tail points at the requested offset. The library's `@slice.sub`
  takes a count and returns an optional result.
- `@str.find_byte` and `@str.hash` pass the view's pointer and length to the
  byte routines. Search returns a slice-relative index or `-1`. `@bytes.hash` calls
  `@fnv1a64` over the exact bytes, including embedded zeroes.

The [formatter](../vendor/xllc-lib/lib/fmt.xlls) expands templates supplied
by the compiler. Failed writes restore the visible length, but an earlier
append may have replaced the backing storage. Reacquire the buffer view
after any write, including a failed one. Run
`make test TEST=lifetime/buffer-views/format` to check the error edge.

The [JSON writer](../vendor/xllc-lib/lib/encoding/json.xlls) uses `@utf8.next` from
`lib/encoding/utf8.xlls` to consume one scalar or the maximal invalid prefix.
It emits one replacement character per invalid prefix. The
[include parser](../stage-2/source/include.xlls) uses `@utf8.valid` to reject a
malformed path as a whole.

The compiler uses the pinned library for dynamic storage. Import
`%Array` from `lib/array_type.xlls` in layout-only providers. Import
`@array.reserve` and, when needed, `%Array` from `lib/array.xlls` in
growing clients. The optional heap and arena modules use the external
libc bindings. The [snapshot code](../stage-2/snapshot.xlls) walks
`%Arena.Block` to count headers, padded payloads and remaining capacity.
Run `make test TEST=internals/arena-snapshot` to check two-block accounting.

The [array allocator](../vendor/xllc-lib/lib/array.xlls) chooses the growth policy.
It checks counts and byte sizes with `@size.add` and `@size.bytes` from
`lib/size.xlls`. Both leave the output unchanged on failure.

The [compiler index](../vendor/xllc-lib/lib/collections/index.xlls) probes past collisions and keeps
IDs stable through growth. The library's `@key.lookup` examines a single slot
and treats a collision as a miss. The [string set](../vendor/xllc-lib/lib/collections/string_set.xlls)
also preserves insertion order for interned strings.

### External binding rehearsal

From a clean checkout, run `sh tools/rehearse-bindings.sh build/rehearsal 3` to test the current commit with three workers. Choose a new destination each time. The script exports both pinned dependencies outside the compiler tree into sibling directories with spaces and pins the build version to the commit. It changes only `LIB_DIR` for a rebuild and checks the updated settings and prerequisites. It compares compiler bitcode across two translations with different names for an unused declaration in `string.h`. Only the private copy changes. The full suite runs once with the original declarations.

For separate commands, export `BINDINGS_DIR`, `LLVM_BINDINGS_DIR` and `LIB_DIR` before changing directories. The [library suite](https://github.com/jacogr/xllc-bindings/blob/93d89d9c154ee95e6bcb47b5a92a93b76d5e6517/docs/libc/migration.md) owns the string audit, measurements and ABI probes.

```sh
export BINDINGS_DIR="$PWD/build/rehearsal/external headers"
export LLVM_BINDINGS_DIR="$PWD/build/rehearsal/external llvm"
export LIB_DIR="$PWD/build/rehearsal/relocated library"
cd build/rehearsal/source
build/xllc inspect --no-config stage-2/xllc.xlls -I "$BINDINGS_DIR" -I "lib=$LIB_DIR" -I "llvm=$LLVM_BINDINGS_DIR" --usage --json
```

### Native fixpoint

Run `make test TEST=selfhost KEEP=1`. The three shipping generations expand the same source with the same catalogue. Compare the results as bytes, then pass the first expansion through Clang directly. The resulting bitcode must match stage 2 and the final compiler. Inspect `first.ll`, `second.ll` and `final.ll` under the retained working directory.

On pull requests and master pushes, the Linux x86-64 `CI / Build / Verify` job runs `make STATS=1` from checkout and then `make verify`. Both native compilations print statistics when they run. The separate verification step compares `build/stage-2/xllc.bc` and `build/xllc.bc` without modifying either. Keep fixture runs and all test groups in `CI / Test`.

### Release archives

Master pushes start Verify, Release and Test independently. The Release jobs build the archives that Nightly publishes. Linux arm64 and Darwin arm64 use `make package STATS=1 FINAL_FLAGS=-O3`. Linux x86-64 uses Ubuntu 24.04 with LLVM 21 from [apt.llvm.org](https://apt.llvm.org/) because the Ubuntu 26.04 startup objects require x86-64-v3. The release job links with GNU ld and verifies that the final ELF declares x86-64-v2 as its highest required ISA level before upload.

```sh
LLVM_BIN=/usr/lib/llvm-21/bin make package STATS=1 FINAL_FLAGS="-O3 -march=x86-64-v2 -mtune=generic -fuse-ld=bfd -Wl,-z,x86-64-v2"
```

This sets the Linux x86-64 compiler's CPU baseline independently of the runner CPU. Only the final executable gets the extra flags. Changing `FINAL_FLAGS` invalidates the build settings. Each job runs the [relocated consumer](distribution.md#verify-a-master-build) in archive and downloaded modes before uploading its package. Package verification waits only for the release matrix.

The Linux x86-64, Linux arm64 and Darwin arm64 Test jobs each run the full compiler suite with a separate binding directory in an independent checkout. All Linux CI and Nightly jobs use Ubuntu 24.04. Jobs that compile or run native consumers use `tools/ci-llvm.sh` to select LLVM 21 by default. Package aggregation and release management need no LLVM installation. Darwin arm64 Test, Release and nightly verification install Homebrew `llvm@22`. Check the logged architecture and tool versions when investigating platform failures. Pull requests run only `Build / Verify`.

The additional master-only Linux x86-64 Test job installs LLVM 23 from the [versioned LLVM repository](https://apt.llvm.org/) and runs `make test` without publishing another package. The default Linux jobs cover LLVM 21, two majors back. Recheck both versions when updating this coverage.

### Failed CI tests

Linux jobs use `make test JOBS=4`. Darwin uses `make test JOBS=3`. If that step fails with retained groups, download `test-failures-<platform>` from the workflow run within three days. The separate LLVM 23 job uses `test-failures-linux-x86_64-llvm23`. These names stay outside the package verifier's `xllc-*` selection.

Unzip the artifact and inspect `tar -tf test-failures.tar`. Extract into an empty directory. Each `failure.txt` starts with a selector. Replay from a matching checkout with `make test TEST=<selector> KEEP=1`. Paths in the recorded command refer to the original machine.

## Shared tests

[The runner](../tests/run.py) discovers every `cases.tsv` under [tests/suite](../tests/suite). Each case has a private working directory. Commands in that case run in order, and independent cases can run concurrently. Output is reported in discovery order.

### Add an ordinary case

Place the complete source and any input files next to the manifest. Use literal tabs. For example, [the diamond fixture](../tests/suite/diamond) checks cyclic includes and a shared filename containing a space. A minimal execution case looks like this.

```tsv
answer	run	["{xllc}","build","{dir}/main.xlls","-o","out.bc"]
answer	run	["{lli}","out.bc"]
answer	exit	42
```

The first column names a case. Keep its rows contiguous. Each `run` begins a new command. The remaining rows apply to that command. Blank lines and lines beginning with `#` are ignored. Commands are argument arrays with no shell interpolation. Expect exit zero by default, empty input and unconstrained output.

| Row | Remaining columns |
|---|---|
| `run` | JSON array of strings |
| `exit`, `timeout` | Integer status or positive deadline in seconds (default 60 per command) |
| `env` | Variable name and JSON string |
| `stdin`, `stdin-file` | JSON string or path to raw bytes |
| `eq`, `contains`, `absent` | Stream or file, then a JSON string encoded as UTF-8 |
| `count` | Stream or file, occurrence count and JSON string |
| `same` | Two streams or files to compare byte for byte |
| `exists`, `missing` | Path |
| `json` | Stream or file, JSON Pointer, expected JSON value. An empty pointer selects the root. Objects require the listed fields recursively. Arrays require exact order and length. Duplicate keys, NaN and infinity are invalid. |

Use `stdout` or `stderr` for the current streams. Use `./stdout` for a file with that name. Keep binary content in files. Paths, arguments and environment values accept `{dir}` for the manifest directory. Make passes `{root}`, `{bindings}`, `{lib}`, `{bootstrap}`, `{xllc}`, `{clang}`, `{lli}`, `{opt}` and `{dis}` through `-D`. Literal expectations are never interpolated.

### Preparation and replay

```sh
make -s test LIST=cases
make -s test TEST=generics/calls/abi PLAN=1
make test TEST=generics/calls/abi KEEP=1
make test TEST=modules JOBS=4
python3 tests/run.py tests/suite/runner --artifacts build/tests
```

The selector matches an exact case first, otherwise a substring of its qualified name. An empty selection fails. Listing and planning validate manifests without building. A normal test run prepares the compiler through Make once. The last example runs unrelated commands with no compiler or build prerequisites.

Failures retain numbered input and output streams, commands and the private `work/` tree under `build/tests/`. The first failing step stops that case. Other cases finish. Use `KEEP=1` for successful cases too.

## Local ownership sanitizers

Use a matching host Clang, compiler-rt and LLVM tool directory. The opt-in targets instrument **programs emitted by XLLC**. The compiler executables themselves run normally. Ordinary tests and CI do not invoke the controls or require sanitizer runtimes.

```sh
make test-asan JOBS=3
make test-asan-leaks JOBS=3 KEEP=1
```

Set `LLVM_BIN` as for [ordinary tests](#keep-make-small). To compare generations, repeat with `COMPILER=build/stage-1/xllc` and `COMPILER=build/stage-2/xllc`. Both targets use the [shared runner](#shared-tests) in private case directories. They run the [isolated controls](../tests/sanitizers/controls) first. Each must exit 86 with its expected error. The load and relocation cases also check the emitted ASan calls. The leak target additionally requires a [32-byte leak](../tests/sanitizers/leaks) to be reported. If a control fails, stop and check the tools and runtime. A passing address-only run gives no leak evidence.

The runner then reuses the [ownership cases](../tests/suite/lifetime/ownership/cases.tsv) and their original exit expectations. The [bitcode launcher](../tools/run-asan.sh) takes the place of `lli`. It marks functions with `sanitize_address` using `opt -passes=forceattrs,asan -force-attribute=sanitize_address`, compiles the instrumented IR and links the address runtime. Linking alone can intercept an invalid free while missing a raw load. With `KEEP=1`, inspect `work/*.asan.ll` and the captured stderr files under each printed directory.

**OV4 evidence.** On macOS 27.0.1 arm64 with Homebrew LLVM 22.1.8, both numbered stages and the final compiler passed the leak-enabled controls and seven ownership cases. The controls diagnosed heap use after free, an interior free, an eight-byte out-of-bounds write in the shared relocation helper and the deliberate leak. Eleven executions per compiler covered automatic destruction, local moves, conditional acceptance and retry, defer selection, overlap and rollback. Four cases also ran after O2. Optimization precedes instrumentation and can erase accesses. For example, the optimized boolean defer program returned 42 with no remaining fixture memory accesses to check.

LLVM 16 ignored the module-wide attribute in a local load probe. The launcher rejects unmarked IR. Linux, other toolchain versions, compiler memory safety and unexecuted paths remain unverified by this run.

## Native expansion reproduction

See [native fixpoint](#native-fixpoint) and the [benchmark](compiler/bench.md) for the corresponding generation and toolchain records.
