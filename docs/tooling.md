<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Commands, diagnostics and build workflow

The [T0–T5 plan](testing-plan.md) tracks upcoming changes to Make, expansion reports and fixture discovery. The commands below describe the current workflow.

[Native commands](#stage-2) · [Inspection JSON](#inspection-json) · [Diagnostics](#diagnostics) · [Make targets](#keep-make-small)

## Tool requirements

| Task | Tools |
|---|---|
| Run an installed compiler for inspection, expansion, help or version | The native executable alone. Supply the source and any bindings needed by the module. |
| Check or build bitcode, LLVM text, assembly or an object | [Supported Clang](#clang-ir-verification) with the required target support. Check and each build use one IR invocation. |
| Build a native executable | Clang compiles an object and runs a separate link. Provide the host linker and development files or SDK. |
| Bootstrap from a checkout | Git with the pinned submodule, GNU Make, Python 3 and the native executable toolchain. See [source archives](#source-bootstrap) for offline inputs. |
| Run the full test suite | Add matching `lli` for execution, `opt` for verification and optimization, `llvm-dis` for bitcode inspection and `llvm-ar` for archive fixtures. The target checks exercise AArch64, x86-64 and WebAssembly. Darwin checks also use `xcrun` and `otool`. |
| Run `make bench` | Add `lli` for the prerequisite [fixpoint checks](#native-fixpoint). |

Set `CLANG` to a single executable or use `LLVM_BIN` to select a directory containing `clang` and any developer tools. Unset both to use `PATH`. The compiler takes `CLANG` first. The suite also uses `LLVM_BIN` or `PATH` for its independent tools. See the [migration measurements](bench.md#clang-migration) for command counts and costs.

## Clang IR verification

Run `make test TEST=clang_ir` to check the selected Clang directly. The test feeds LLVM text on stdin for verification, O0 and O2 bitcode, optimized LLVM text, object code and assembly. It checks valid output, a located syntax error and an unlocated dominance violation. Each command must reject invalid input without emitting bytes. This test runs in the existing Test jobs. The Python bootstrap and native O0 bitcode builds each use one Clang invocation with LLVM passes disabled. Native check uses the verification mode. All [native build outputs](driver.md#output-and-tool-selection) compile directly from expanded IR. Only executables require a second Clang invocation for linking.

For the [Clang migration](clang-plan.md), require upstream Clang 21 or later or a verified Apple build. Apple build `clang-2100.4.1.1` passed on Darwin arm64. Qualify Apple builds by their build identifier independently of upstream major versions. Use the `clang -cc1 version` banner from `-Xclang -v` on the actual IR command. Allow preceding SDK warnings and retain the complete diagnostic stream. Reject an unknown or unsupported identity before publishing output. Do not query a separate version, cache a result or retry with another backend.

## Stage 1

The [Python bootstrap](bootstrap.md) has **one command**.

On macOS and Linux with glibc, use `src/xllc.xlls`. Its [guarded includes](inputs.md#host-guards) select the host platform before loading common code.

```sh
make build/version.txt
python3 bootstrap/xllc.py build src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" -o build/bootstrap-example.bc
```

Repeat `-I PATH` or `-IPATH` on Python `build` to [register a file or directory](bootstrap.md#controlled-imports). Both stages reject unregistered keys. Run `make test TEST=bootstrap_bindings` to check registration, conflicts and depfiles without building a native driver.

The bootstrap expands one root and its included sources, then invokes Clang once with `-x ir - -Xclang -v -O0 -c -emit-llvm -Xclang -disable-llvm-passes -o -`. It validates the frontend identity and stages the native bitcode before publication. Use `make test TEST=bootstrap_clang` for tool selection, direct output, stdout and paired publication. Run `make test TEST=assembly_error` for parser and verifier diagnostics. Stage 1 exposes no text output mode, validation command, inspection API, test discovery, optimizer or linker. Make owns the native build.

## Stage 2

The [native driver](driver.md) builds verified bitcode, LLVM text, assembly, objects and executables. Start with `check` to validate a module or `expand` to read the generated instructions.

| Invocation | Contract |
|---|---|
| `xllc build input.xlls` | Generate an object and link the host executable `input` |
| `xllc build input.xlls -o build/output.bc` | Compile verified native bitcode with Clang |
| `xllc build input.xlls -O2 -o build/output.s` | Generate optimized host assembly |
| `xllc build input.xlls -O2 -o build/output.o` | Generate a relocatable host object for external linking |
| `xllc check input.xlls` | Expand and verify through LLVM, silent on success, no persistent output |
| `xllc expand input.xlls` | Write readable LLVM IR to stdout without requiring LLVM tools. Support `-o build/output.ll` |
| `xllc expand input.xlls --function @name` | Lower one definition to stdout or `-o FILE` |
| `xllc inspect --bindings [KEY \| --key=KEY] [-I PATH] [--stats] [--json]` | List registered keys, paths, ecosystems and marker ranges without loading a module |
| `xllc inspect --bindings (KEY \| --key=KEY) [-I PATH] [--stats] --source` | Write the exact selected header bytes to stdout |
| `xllc inspect input.xlls` | List constants, enums, types, fields, source globals, functions and external declarations from the declaration scan |
| `xllc check input.xlls --json` | Emit a machine-readable diagnostic report and retain the normal exit status |
| `xllc inspect input.xlls --target=wasm32-unknown-unknown --json` | Select the freestanding Wasm source graph without invoking LLVM |
| `xllc inspect input.xlls --json` | Emit the declaration inventory with source locations |
| `xllc inspect input.xlls --usage [--json]` | Resolve bodies and report cross-file uses, behaviour dependencies and import suggestions without running LLVM |
| `xllc inspect input.xlls --symbol NAME [--json]` | Show one authored interface and expand only its own definition |
| `xllc inspect input.xlls --refs NAME [--json]` | Find function, named type and symbolic literal references and enclosing declarations |

Use `xllc --help` for options and `xllc --version` for the installed version. Human diagnostics go to stderr. A zero exit status indicates success. A JSON command writes one JSON document to stdout without progress messages. Preserve source order. See the [inspection JSON schema](#inspection-json). Use the same [diagnostic codes](#diagnostic-codes) in both formats.

`expand` preserves ordinary LLVM text and lowers extensions into a single module before publishing output. It does not invoke LLVM. Translation failures leave existing output untouched. Use [check](#native-verification) to verify the result. For source rules, see [native instruction compatibility](language.md#native-llvm-compatibility), [storage paths](language.md#types-fields-and-indexing) and [control-flow boundaries](language.md#native-branches-and-lexical-regions).

Use `build/xllc expand src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --function @cli.expand -o build/cli-expand.ll` to examine a single definition. The root and all interfaces must pass the first pass. The command uses the same authored name lookup as `inspect --symbol`, then lowers only the selected body. Errors in unrelated bodies can therefore stay local. An ambiguous name, a missing symbol or a declaration without a body fails before publication. The two option pairs may appear in either order.

Run `build/xllc expand tests/native/materialized_operands.xlls --function @dispatch` to trace `&operand` evaluation. Each index calls `@advance` once. The first argument loads the indexed value, the second takes its address, and the final counter load observes both calls.

The fragment contains only the definition, ending at its closing brace. It can refer to globals, types, declarations, literal storage and generated adapters omitted from the output. Generated names may differ from full expansion. Use ordinary `expand` for a complete module. A focused `-o` refuses input paths and replaces the destination by rename after a successful write.

Keep extended instructions on separate logical lines. Nested operands materialize left to right with a limit of 64 active materialization calls. Conditionals and loops share a nesting limit of 64. Use explicit LLVM for variadics and unsupported ABI attributes. Run `make test TEST=native_extensions` for direct narrow integer calls with `zeroext` or `signext`, imported aliases and callback rejection. When optimizing layout-dependent IR, use [host-aware code generation](driver.md#output-and-tool-selection).

## Explicit targets

Use `--target=TRIPLE` once on a source command or supply a [root triple](inputs.md#host-guards). Omit both for native defaults. The CLI uses the same name syntax as exact guards and rejects `--target=native`. For example, `build/xllc build tests/native/callable_types.xlls --target=x86_64-linux-gnu -o build/linux-profile.o` selects `x86_64-unknown-linux-gnu` for a relocatable object.

For ARM64 macOS, check and build require version 11 or later. Inspection and expansion can still select older versions. Check and build use the normalized triple for both LLVM IR and Clang. Clang reports unsupported backends through `clang_failed` without a separate probe. Unexpected triple overrides produce `target_mismatch`. Forwarded platform overrides and `--clang-arg=-w` on explicit targets are rejected because blanket suppression can hide retargeting. Use `--emit=obj` for foreign output. Executables require a [compatible native profile](driver.md#output-and-tool-selection). Run `make test TEST=native_target_driver` to check target propagation, deployment and output preservation.

Use `build/xllc inspect tests/native/callable_types.xlls --target=wasm32-unknown-unknown --report build/wasm-profile.json --json` to inspect a module under the [Wasm guards](inputs.md#host-guards). The version 2 sidecar includes a `target` object with string fields `triple`, `os`, `arch`, `pointer_width` and `layout`. Implicit native selection leaves `triple` and `layout` empty. The [initial root header](inputs.md#host-guards) can also select a target before any guard runs. The static Wasm layout uses the LLVM 21+ ABI with 128-bit alignment for `i128`. Inspection needs no backend probe, SDK or configuration file.

Use `build/xllc expand tests/native/callable_types.xlls --target=wasm32-unknown-unknown -o build/wasm-profile.ll --report build/wasm-expand.json` to emit a complete module without invoking LLVM. Standalone LLVM expansion preserves authored header bytes, including repeated assignments and line endings. A CLI target can supply a missing triple. For composed input with a selected triple, expansion moves matching directives from active sources to the header and supplies missing known values. Opaque profiles preserve authored layouts without inventing one. Function output ranges include the header in their byte offsets. A focused `--function` expansion still emits only the definition.

Decode LLVM string escapes before comparing normalized triples and checking authored layouts byte for byte against known layouts. Conflicts produce `target_mismatch` and malformed target assignments produce `invalid_target_directive`. Repeated directives in composed input produce `duplicate_target_directive` with both locations. Standalone binding discovery rejects the option. Register any needed interfaces explicitly with `-I`. Run `make test TEST=native_target` for selection and `make test TEST=native_target_expand` for layout and diagnostics. Run `make test TEST=native_target_guards` for exact matching and `unavailable_target_property` diagnostics on opaque profiles. Run `make test TEST=native_target_header` for source selection, raw bytes and compilation preflight.

To verify and compile a freestanding module with Clang 21+ and a WebAssembly backend, run

```sh
build/xllc check tests/native/callable_types.xlls --target=wasm32-unknown-unknown
build/xllc build tests/native/callable_types.xlls --target=wasm32-unknown-unknown -O2 -o build/wasm-profile.o
```

Choose `.bc`, `.ll`, `.s` or `.o` for bitcode, LLVM text, assembly or a relocatable object. All optimization levels use the selected layout and triple. For these outputs, the Wasm driver invokes Clang once without host SDK or deployment flags. The object has no startup files or linked libc. Native executable requests for Wasm, including the default build without a suffix or format, fail before tool launch. The CLI option triggers this check before loading the module. A source triple triggers it during root header selection. Forwarded target overrides are rejected. Run `make test TEST=native_target_compile` for ABI, backend and publication checks.

To call a host function from Wasm, give the declaration an explicit module and field name. The following module imports `env.inc` and requests the export `result`. The [direct call rules](language.md#functions-and-direct-calls) apply. Run `make test TEST=native_wasm_interface` to check shorthand and source aliases.

```llvm
declare i32 @host(i32) "wasm-import-module"="env" "wasm-import-name"="inc"
define i32 @answer() "wasm-export-name"="result" { &ret @host(41) }
```

Save the example as `build/answer.xlls`. With a matching `wasm-ld` on PATH, build a [freestanding module](driver.md#freestanding-wasm-modules) and run it with Node.js.

```sh
build/xllc build build/answer.xlls --target=wasm32-unknown-unknown -O2 -o build/answer.wasm
node -e 'const m = new WebAssembly.Module(require("fs").readFileSync("build/answer.wasm")); console.log(new WebAssembly.Instance(m, {env: {inc: n => n + 1}}).exports.result())'
```

Expect `42`. The normal `make test TEST=native_wasm_link` check uses a controlled link step and requires neither Node.js nor LLD.

Plain `inspect` collects interfaces in source order, including private helpers. It reports structural and signature errors but can succeed with an invalid expression in a balanced body. Use [symbol inspection](#symbol-inspection) to analyze one definition, [references](#function-type-and-literal-references) or [usage](#cross-file-usage-and-import-suggestions) to examine uses across bodies, and `check` to validate the module.

On native or Python `build`, use [`--depfile PATH`](inputs.md#reports-and-make) to publish GNU Make dependencies alongside the bitcode. For example, run `build/xllc build src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" -o build/main.bc --depfile build/main.d`.

When a Make recipe tracks a separate stamp, use native `build/xllc build src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" -o build/main.bc --depfile build/main.d --dep-target 'build/main stamp'`. The compiler escapes the stamp name in the first rule. The recipe is responsible for updating the stamp after success.

Use [`--report PATH`](driver.md#version-2-command-reports) on any native source command to write a separate JSON file with input fingerprints, diagnostics, statistics, committed functions and tool attempts. Slice the expanded IR as bytes with each function’s `output_range` pair (start inclusive, end exclusive). Use `location.range` for the name in the original source. The command still writes its usual output, including independent `--json` documents on inspect and check.

Use [`--stats`](driver.md#native-phase-timing) for phase timings and aggregate source, memory and emission counts on stderr with any native source command. The flag preserves stdout and the ordinary command status, including for JSON reports.

## Native executables

Run `make test TEST=bootstrap_embed` to compare inline and file byte forms in both stages. For a managed pointer mismatch, change the byte source to `&z"hello"` or `&embed z"file"`. A bare literal and its explicit `s` form both produce a slice.

The [installed example](getting-started.md) uses `&z"hello"` for `strlen` and an explicit `z` prefix on the `printf` format. Run `make test TEST=native_installed_bindings` to check the [package consumer](../tools/verify_package.py) with an explicit application header and separately compiled object.

Run `xllc build main.xlls -O2 -o main` to produce a host executable. Add objects and libraries in dependency order, for example `--link-input helper.o -Llib -lmathhelper`. The driver runs Clang separately for code generation and linking. On Darwin, export `SDKROOT="$(xcrun --show-sdk-path)"` if Clang cannot locate the system libraries. See [output and tool selection](driver.md#output-and-tool-selection) for explicit formats and link arguments.

Use [argument forwarding and verbose output](driver.md#forwarding-arguments-and-inspecting-invocations) to inspect the exact arguments passed to each tool. For example, `xllc build main.xlls --clang-arg=-g --link-arg=-Llib --verbose -o main` sends `-g` to code generation and `-Llib` to linking. Each invocation appears on stderr as a JSON line.

## Native assembly and objects

Use `xllc build input.xlls --emit=asm` to write `input.s` or `xllc build input.xlls --emit=obj` to write `input.o`. Both run Clang once on the verified module. Link either file externally as shown in the [host output examples](driver.md#output-and-tool-selection).

## Native bitcode builds

Use `xllc build input.xlls -O2 -o output.bc` for optimized bitcode or `xllc build input.xlls -o output.ll` for target-aware LLVM text. Both run Clang on verified bitcode. Use `expand` for raw LLVM without external tools.

Run `xllc build input.xlls -o output.bc` to publish the same module verified by `check`. Alternatively, use `xllc build input.xlls --emit=bc` to write `input.bc` in the working directory. Without a format or destination the planner selects an executable. See [output and tool selection](driver.md#output-and-tool-selection) for suffixes, optimization levels and Clang configuration. Tools write to private staging files. The driver renames the final artifact after all stages succeed and the file is synchronized and closed. A failed build preserves any earlier output. Use [`--save-temps`](driver.md#saved-workspaces) to retain intermediates, raw per-stage stderr and a full `build.json` report on success or failure. The driver prints the workspace path to stderr. Adding `--report PATH` also writes the same report bytes to that destination. The driver rejects destinations that resolve to any source, embedded input or explicit link input.

## Native verification

Run `xllc check input.xlls` to verify expanded IR through one Clang invocation. A nonempty `CLANG` names a single executable. Otherwise the driver selects `LLVM_BIN/clang` or searches `PATH` for `clang`. Check runs the IR reader without optimization, code generation or a published artifact. It returns 0 silently on success, 1 on failure and 2 for invalid usage.

The same invocation supplies the [frontend identity](#clang-ir-verification). A missing or unsupported identity yields `unsupported_clang` even on exit 0. Check and build reject authored layouts without a registered ABI and attempts to retarget an implicit native build after selection with `unsupported_target_directive`. Use `inspect` or `expand` to examine these inputs without launching tools.

An `llvm_rejected_ir` diagnostic retains tool stderr. A recognized stdin error points to the copied source byte or the source expression that generated the instruction. A position without an origin is labeled `llvm_generated_ir`. Verifier messages without a position stay unlocated. The driver distinguishes `llvm_launch_failed`, `llvm_system_failed` and `llvm_signaled` from an ordinary nonzero exit.

Run `xllc check input.xlls --json` with the format flag last to receive one compact UTF-8 object followed by LF on stdout. A complete report leaves stderr empty and preserves the text command’s exit status. Success produces `{"success":true,"diagnostics":[]}`. On failure, `success` is false and the ordered [diagnostics](#ranges-and-diagnostics) include any source locations and structured facts. Verification never includes an inspection inventory. If the report cannot be buffered or written, the driver attempts a human diagnostic on stderr.

For LLVM rejections, `message` retains tool stderr when present. The `data` object records the executable, selection by `LLVM_BIN` or `PATH`, and exit code. Recognized IR positions add `ir_line`, `ir_column` and an `origin` of `exact`, `generated` or `synthetic`. Only exact and generated origins have a source location.

## Inspection JSON

Run `xllc inspect input.xlls --json` with the format flag last. The command writes one compact UTF-8 object followed by LF to stdout. A complete report leaves stderr empty. Exit status is 0 for success, 1 for source or output failure and 2 for usage errors. If the report itself cannot be buffered or written, the driver attempts a human diagnostic on stderr.

The common fields are `success` (boolean) and `diagnostics` (ordered array, empty on success). Successful inspection adds `sources`, `edges` and `declarations`, plus `imports` when the module registers a catalogue. A failure omits the entire inventory. For example, a file containing `&const Width = 3` produces the following report, formatted here for readability.

```json
{
  "success": true,
  "diagnostics": [],
  "sources": ["/work/input.xlls"],
  "edges": [],
  "declarations": [
    {"source": 0, "range": [0, 16], "name": "Width", "name_range": [7, 12], "kind": "constant", "value": "3"}
  ]
}
```

### Ranges and diagnostics

Every range is a pair of zero-based byte offsets `[start, end]` in the original file. The start is inclusive and the end exclusive. Equal offsets select a cursor. Index the source bytes before decoding. The writer replaces malformed UTF-8 with U+FFFD in JSON strings without changing any offsets.

Each diagnostic has a stable [code](#diagnostic-codes), a human-readable `message` and a [data object](#structured-diagnostic-data) with string or signed integer facts. Empty data is `{}`. Only incomplete data adds `data_truncated: true`. Optional `help` gives a correction. A located diagnostic includes a `location` object with `path`, `line`, `column` and `range`. Line and byte column are one-based at the range start. LF starts a new line and CR occupies a byte on the previous line. An optional `related` object carries its own `message` and `location`, possibly in a different file. For `ambiguous_query_name`, `location` identifies the operand, `related` identifies the type declaration and `secondary` identifies the SSA declaration with the same `message` and `location` fields as `related`. These locations stand alone without a source inventory. An unreadable root or usage error omits `location`.

### Cross-file usage and import suggestions

Run `xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --usage --json` on a whole module. Omit `--json` for text. This mode runs the compiler’s second pass, discards generated sections and invokes no Clang or linker. A malformed body can therefore fail usage inspection while ordinary inspection still lists its interface.

On success the additional `usage` array groups observations by requesting `source`, authored `candidate`, optional enum member, provenance `kind` and import binding. Each group retains the earliest half-open byte `range` in the requester. The target’s `name`, `target_source` and `target_range` identify its original declaration or member. When present, `declaration` indexes `declarations` and `member` indexes that declaration’s members. A namespace provider can share another occurrence’s LLVM definition and have no separate declaration row. Its candidate ID still identifies the selected contract within this compilation.

For ordinary globals and receiver operations with several declarations, the audit prefers a declaration in the requesting file, then the first visible included occurrence. If neither exists, the diagnostic points back to the original declaration. Provider-only declarations require an explicit registration.

Kinds are `direct` for an immediate include, `transitive` for a longer include path, `namespace` for a qualified use, `selective` for an explicitly imported operand and `inaccessible` for a currently resolved spelling outside the visibility row. Inaccessible rows give a `reason` of `private` or `missing_dependency`. Known native operands and managed uses outside their source visibility fail with `private_access`, `internal_access` or `missing_import` and locations for both the use and declaration. Registration entries are not uses. A selective and a namespace reference to the same authored candidate get separate rows.

For an existing import, `provider_source` identifies the provider root, which may include the file named by `target_source`. The row preserves the `exposed` spelling and any `namespace`. A resolved receiver adds the operation name in `receiver` and the first suffix in `receiver_range`, even when an earlier address of the same function supplies the group’s `range`.

The separate `behavior` array records a concrete need per requester, kind and registration. Kinds include `implementation` for a trait witness, `destruction` for a destructor and `builtin_receiver` for a registered operation. Use `source` for the requester, `site_source` and `range` for the evidence, and `provider_source` and `provider_range` for the registration. An empty import such as `&import "traits.xlls" {}` can supply behaviour without any ordinary usage row.

Review `suggestions` in first-observed order. Each group links a requesting `source` to a `provider_source` by a `path` relative to the requesting file. For `selective`, the public `names` form a candidate import such as `&import "str.xlls" { %Str }`. For `include`, the names explain which internal dependencies require inclusion. Check `guidance` on individual rows for a `renamed_export` or incompatible views needing `separate_namespaces`.

The audit skips uncertain edits, including private names, ambiguous native percent names and inferred types. It cannot account for every raw operand or generated adapter. Review re-exports and behaviour before changing dependencies. No suggestion or empty array establishes that an edge is safe to delete.

### Symbol inspection

For a managed record, `build/xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --symbol %Buffer` prints `&struct %Buffer` followed by its fields in declaration order. With `--json`, read `symbol.fields` under the existing `"kind": "type"`. Native LLVM layouts retain their written headers in text output.

Use `xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --symbol @cli.usage` for one signature or `--symbol %Buffer` for a layout. Choose one of `--symbol NAME`, `--refs NAME` and `--usage`. Put `--json` last. The entire source graph must load and resolve its interfaces. A selected function definition runs through ordinary expansion in temporary storage. Invalid bindings in that body fail inspection. Broken sibling and callee bodies do not, provided their interfaces are valid. External declarations and non-functions remain interface-only. Selection never activates an unused external.

Run `build/xllc inspect tests/native/callable_types.xlls --symbol %Visit --json` to follow a [function pointer](language.md#function-types). The alias's `target.element` has `kind` equal to `function`. Its `return`, `parameters` and `variadic` fields use the declaration schema. Follow `parameters[0].type.element` to reach the inner function. Each fixed parameter has a source `range`, `mode` and `type`. A distinct lowered operand appears as `abi`. The ellipsis has no parameter row. Function types have no declaration name, linkage or body. Named references stop at their written occurrence. Inspect the named alias to follow its target.

Run `build/xllc inspect tests/native/callable_types.xlls --symbol %Comparator` to see the canonical spelling `ptr(i32 (ptr, ptr))`. Unsupported native fragments retain `kind` equal to `native`. Inventory inspection describes the authored contract. Run `build/xllc check tests/native/callback_contracts.xlls --json` to validate managed uses. Run `build/xllc check tests/native/callback_mismatches.xlls --json` for deliberately incompatible examples. Each `incompatible_callback` diagnostic identifies the use, the declaration and both signatures when available. A [callback contract](language.md#callback-contracts) with a pointer parameter cannot promise a live borrow, even with matching LLVM pointer types.

Use `--stats` or `--report PATH` to measure the selected worker. A successful definition commits one function. The reported `output_range` starts at byte zero of the staged definition. Expansion bytes describe that definition, with deferred literal bytes counted separately. Literal numbering starts at one for this definition, so generated names and byte counts can be shorter than in a full expansion. No final module is written, no reference replay runs and no LLVM tool is invoked. Plain `inspect` remains available to read interfaces without expanding any body.

A root selection or namespace such as `api::@go` identifies the authored provider declaration. A unique physical name, including a private helper, is also valid. Quote names containing shell metacharacters. Use `'&Status.Success'` for a dotted constant, `'&Token'` for an enum with all members and `'&Token::Word'` for one member.

JSON retains `success`, `diagnostics` and the full `sources` array. The single `symbol` object reuses the [declaration fields](#inspection-json) and original byte ranges. Functions, globals, managed layouts, native types and constants use their ordinary interface rows. Aliases add a `canonical` string with expanded nested arguments alongside the written `target`. An `enum_member` has its own name, ranges, value and inherited linkage, plus `owner` and `owner_range` for the enum name. Failed queries return only the diagnostic envelope.

A selected type or alias adds two arrays in declaration order. `operations` lists compatible receivers under the lowercase canonical owner prefix and registered destructors under `destroy`. `helpers` lists other functions with that prefix, including a conventional destructor shadowed by a registration. For open generic types, a conventional destructor stays in `operations` when a registration covers only part of its domain. Distinct provider signatures retain their own source locations even when LLVM shares a declaration. Each entry gives the decoded `operation` suffix or role, the authored function name, source, ranges and inline signature. An unrelated function taking the same type is omitted. For example, `--symbol %Buffer` lists `view`, `append_byte`, `append`, `append_decimal` and `destroy`. Inspection never imports a function or expands an associated body.

Each entry has an `eligible` flag and a `reason`. Eligibility checks receiver lookup and shorthand compatibility in the root file. A successful lookup reports `builtin`, `namespace`, `selective` or `ordinary`. A namespace contributes only when it supplied the queried type or its alias target. Failure reasons are `inaccessible`, `other_candidate`, `ambiguous_import`, `ineligible_call` and `helper`. The flag does not check a particular call’s storage, permissions, remaining arguments or trait bounds. Open generic reports describe the matching applications of each operation.

When a receiver supplies generic arguments, `specialized` gives the canonical `return` type and ordered `parameters` as strings alongside the authored descriptors. For an alias of `%Box(i32)`, a receiver of type `%Box(T)` supplies `i32` for `T`. An independent parameter `U` stays visible. Bare headers retain the original generic contract.

A selected definition adds `scope_range` to named parameters and a source-ordered `locals` array. Each local has `name`, `name_range`, `range`, `scope_range`, `mode`, a resolved type string in `type` and an `inferred` flag. The declaration range covers the binding statement, the assertion for an annotated native result, or the successful binding expression for a condition. Local modes are `mutable`, `&ref`, `&const`, `&own` and `ssa`. A local `%Name = &alias Type` changes the resolved spelling of subsequent declarations without adding a row to `locals`. Module aliases use the same spelling in text inspection.

Scope ranges are half-open byte offsets inside the enclosing braces. Named parameters and ordinary SSA definitions use the whole function body. Mutable bindings use their lexical body and condition results use the successful arm. Use `name_range` to distinguish repeated names in separate arms. Reassignments add no row. SSA coverage is sparse. Inspection retains existing annotations and inferred types and omits native results with no type fact. It does not infer a type from an LLVM opcode.

Run `build/xllc inspect tests/native/callback_inference.xlls --symbol %Compare --json` to see the alias binder and both borrowed occurrences of `T`. Select `%Words` to see its concrete canonical signature. Select `@invoke` for the enclosing function's type parameter and the indirect call. [Generic callback aliases](language.md#generic-callback-aliases) add no hidden layout operands to that call.

Run `build/xllc inspect tests/native/callback_calls.xlls --symbol @main --json` to compare [indirect calls](language.md#indirect-calls) through `~slot` with the direct `@replace` call and the `read` receiver. Both uses of the same slot have `kind` equal to `indirect` and omit `target` because its contents can change between calls.

Run `build/xllc inspect tests/native/callback_paths.xlls --symbol @indexed --json` to see the entire `%callbacks[@next.index()]` selection as one indirect site. Its range encloses the separate direct call to `@next.index`. Use `build/xllc inspect tests/native/callback_paths.xlls --refs @next.index --json` to find that static reference.

A selected definition also has a `calls` array of outgoing sites in source order. Each row gives the callee’s `range` and `spelling`, its `kind` (`direct`, `receiver`, `trait`, `native` or `indirect`), its result `use` (`ordinary`, `condition`, `guard` or `propagate`) and a `deferred` flag. Receiver ranges select the operation alone. A deferred expression appears once even when several exits run it. Known targets include a `target` object with the original declaration source, name, ranges and inline signature. Trait methods identify the declaring `trait` and zero-based `slot`. Callee bodies are never traversed recursively. Use `--refs` for inbound references.

Native recognition looks for a named global or SSA operand followed by an argument list at the nesting level of `call`, `invoke` or `callbr`, within 64 significant tokens. Address arguments do not add calls. Indirect SSA operands and unresolved global names omit `target`. This bounded scan does not resolve inline assembly or arbitrary constant-expression callees.

#### Cleanup in selected definitions

Run `xllc inspect src/module/edits.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --symbol @edits.incoming` to see one deferred call referenced by two static exits. The failed `&try` and the final return each replay action #1. Only one path runs per invocation.

The JSON `cleanup.actions` array assigns one-based IDs in registration order. Each action includes its source `range`, lexical `scope_range`, `kind` and resolved `target`. A trait target also gives its method `slot`. A `defer` uses the signature already shown in `calls`. Its `filter` is `always`, `success` or `failure`. Owners and provisional parameters omit this field. An `owner` has the generated `live_flag` tested at cleanup. A `provisional` parameter keeps its identity for transfers and adds no local destruction step.

`cleanup.events` records static decisions in compiler traversal order. An exit has an `outcome` and ordered `steps` for the selected registrations leaving scope, newest first. An outcome of `success` or `failure` can have an empty sequence if every registration is skipped. A dynamic boolean return with only unconditional cleanup uses `either` for its shared sequence. Owner transitions omit `outcome`. Each step references its `action`. A `direct` defer runs if that exit is reached. For owners, `available`, `moved` and `possibly_moved` describe the compiler's state at that site. The emitted guard still tests the live flag. A fallthrough points at the closing brace. Return, failure, absence, failed propagation, break and continue retain their own source ranges. Scopes with no registrations to exit add no steps.

Run `xllc inspect tests/native/boolean_defer.xlls --symbol @dynamic --json` to see both possible outcomes of one boolean return. The two return events share a source range. Both use the same registration IDs and only the selected steps differ. The nested argument has a separate `try_failure` range. A successful `!i1` or `?i1` return has outcome `success` even when its payload is `false`.

Transitions refer to one `action`. A reservation (`reserve_own` or `reserve_take`) leaves cleanup active if a later argument fails. An unconditional transfer commits at `transfer_entry`. A conditional transfer commits at `accept_success` and leaves the caller responsible on rejection. Moves, reactivation and changed join states also reference the original ID. Events can describe mutually exclusive paths or repeated loop bodies. They do not predict runtime counts.

### Function, type and literal references

Run `xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --refs @cli.usage` to see each use of a function, including repeated calls, recursion and uses in its own file. Choose either `--refs NAME` or `--usage`. Add `--json` last for machine output. Both modes resolve bodies without invoking LLVM or a linker.

For a [shared opaque type](modules.md#shared-opaque-types), `--refs %FILE` groups explicit sites from all providers under one identity. A qualified query such as `--refs io::%FILE` points to the namespace’s declaration and returns the same sites. The declaration inventory keeps each occurrence. Use `--usage` for the provider visible at each cross-file use and for import suggestions. A provider’s own signature creates no dependency on another copy of the type.

Run `xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --refs %Buffer` for explicitly written type names in signatures, fields, nested pointers, generic arguments and local annotations. A root namespace such as `--refs api::%Buffer` selects the same authored type and preserves each use’s full written spelling. An alias query follows the written alias identity. Querying the underlying type includes its spelling in the alias declaration. Inferred types, generated lowering and ambiguous native percent tokens are excluded. Resolved provider signatures are included even when an external prototype remains inactive. Those sites can lack an enclosing inventory row. Each type site has kind `reference` and contributes no callers.

Use `xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --refs '&Status.Success'` for a standalone dotted constant or `xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --refs '&Token::Word'` for one enum member. Quote the entire operand so the shell passes the ampersand literally. A dotted key cannot select an enum member. For a namespace registered in the root, use a spelling such as `'ns::&Code::Ready'`. The result includes references through other spellings of that symbol. Import registrations and declarations do not count as sites.

Use a unique authored function name anywhere in the active graph, including private helpers. A selective alias registered in the root takes precedence over an ordinary spelling. A root namespace also works, for example `--refs api::@open`. Distinct authored prototypes can be ambiguous even when they share one LLVM symbol. An unused function succeeds with zero sites.

Text starts with the declaration location, lists sites in source inventory and byte order, and counts sites, distinct calling functions and files containing sites. Calls include ordinary receiver operations, deferred calls and direct native calls. An address stored in a global or passed as a callback does not establish an indirect caller. Declarations, registrations, comments, strings and generated uses are excluded.

JSON retains the ordinary inspection inventories and adds two fields.

- `target` has the authored `name`, `candidate`, `target_source` and `target_range` used by the usage report. For enum members, `member` is the zero-based position in the owning enum and `target_range` selects just the member name. Its optional `declaration` indexes `declarations` when the target has a separate row.
- Each entry in `references` has a `source`, half-open byte `range` and `kind` of `call`, `address` or `reference` for an unclassified site. The optional `enclosing` indexes the declaration containing the site, including a global initializer. A qualified reference spans the full spelling. A receiver site spans the operation name alone.

### Direct edges

Each active directive contributes one row to `edges`, including repeats and requests for an already loaded source. Ordinary includes appear in depth-first discovery order, followed by imports in registration order with each newly discovered provider’s includes. A standalone file has an empty array.

Each row has a `kind` of `include` or `import`. A marked include keeps its `include` row and source range even when another directive already registered the file. The zero-based `source` and `provider_source` indices identify the requester and direct target in `sources`. The half-open byte `range` belongs to the requester and includes an active guard but excludes indentation and trailing comments.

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

`sources` lists canonical paths in first encounter order, including empty files, with the root at index zero. Each declaration in `declarations` has a numeric `source` index, `kind`, original `name`, `name_range` and collected statement `range`. Nested ranges inherit that source. Authored declarations follow include expansion order. Selected external declarations that lack a compatible explicit entry follow in first-use order. A balanced function, managed type or enum body adds a brace-inclusive `body_range`. Its start marks the end of the header. The inventory excludes body expressions, global initializer text and generated backing storage. A global range covers the collected statement and does not attempt to delimit arbitrary multiline initializer continuations.

Managed types, aliases, constants, enums and traits report effective `linkage` as `public` (the default), `private` or `internal`. Enum members inherit the enclosing declaration’s linkage. An explicit modifier belongs to the declaration range and appears in text output. Native LLVM types omit `linkage`.

| Kind | Additional fields |
|---|---|
| `constant` | Scalar `value` is the computed operand as a string, preserving integer precision. For named bytes, `value` preserves the authored spelling. `value_range`, `bytes` (logical length), `embedded` (boolean) and `representation` (`pointer` or `slice`) describe the operand without including file contents. |
| `enum` | Ordered `members`, each with unqualified `name`, `name_range`, `range` and computed string `value`, including implicit successors. |
| `type` | Managed types have ordered `fields`, each with `name`, `name_range`, `range` and `type`. Native types have `native: true` and omit fields. When present, `rhs` and `rhs_range` select the layout after `type`, including internal trivia. |
| `alias` | `target` records the written type and its nested arguments. The `llvm` spelling, when different, reflects the resolved target. |
| `global` | Known assignments include `storage` (`global`, `constant`, `alias` or `ifunc`), effective `linkage` and boolean `definition`. Unknown prefixes omit these properties. |
| `function` | Effective `linkage`, boolean `definition` and `variadic`, a `return` type and ordered fixed `parameters`. Each parameter has `range`, `mode` (`ordinary`, `mutable`, `&ref`, `&const`, `&own` or `&take`) and `type`. Named parameters add `name` and `name_range`. A distinct passing type adds `abi`, for example `ptr` for a reference to an array. |

A `trait` row contains a `methods` array of source function signatures in slot order. Constrained generic parameters include a `constraints` array of trait names and source ranges in table argument order. Inspection omits generated adapters and hidden context parameters.

Explicitly registered functions add `builtin` (currently `destroy`) and `builtin_range` selecting the complete directive. Conventional method names alone produce neither field.

Generic functions, managed types and aliases add an ordered `generics` array. Each entry has a `name` and a `range` selecting the binder in the preceding `&generic` directive. The declaration range still starts at the declaration itself. Inspection compares corresponding binders by position. The inventory keeps the declared result and source parameters. Expansion adds the [hidden ABI operands](extensions.md#uniform-calling-convention). Native [direct calls](language.md#functions-and-direct-calls) supply these operands from explicit type lists or known argument annotations.

### Source types

Each descriptor has a `kind` and `range`. The `spelling` preserves the occurrence's source text. A `named` reference uses its declaration's `name` and adds `spelling` only for a different use-site spelling. A named application adds an ordered `arguments` array of type descriptors with their own ranges. Traversal stops at the constructor identity and never follows recursive field definitions. A distinct lowered value type adds `llvm`.

- `variable` identifies a use of a declaration-local parameter by its spelling and has no standalone LLVM type.
- `native` retains a primitive or opaque inline spelling.
- `pointer` adds `element` only for an annotated pointee. Each protected pointer layer adds `readonly: true`, including opaque `ptr(&const)`.
- `array` has an `element`, resolved decimal string `count` and original `count_range`, which may select a symbolic count.
- `aggregate` retains the inline spelling. Structures have ordered `members` of type descriptors. Packed structures wrap the inner structure as `element`. Vectors have an `element`, `count` and `count_range`.

## Diagnostics

Stage 1 needs only a short explanation with a source location when available, with fail-fast behaviour. Avoid implementing the native diagnostic renderer in Python.

Stage 2 must make the first reported error actionable **from the first native milestone**. Record source spans for declarations, fields, parameters, delimiter openers, arguments and individual path accesses. Keep diagnostic creation separate from text and JSON rendering.

- Identify the file, line, column and smallest useful span. Render the relevant source with a caret or underline.
- Explain the failed rule and show expected and actual types, arity or tokens when known. Point back to the relevant declaration or opening delimiter.
- Give a concrete correction when supported by the evidence. List available fields or missing parameters where helpful. Do not recommend an unchecked reinterpretation just to silence an error.
- Recover at reliable statement or block boundaries where practical. Suppress errors caused by an earlier invalid construct.
- Test diagnostic content and locations alongside functionality. Preserve origin spans so include chains and downstream LLVM diagnostics can be mapped to source. Until accurate remapping exists, label LLVM locations as generated IR.

For example, given `~node: ptr(%Node)` and a known field `slot`, the missing dereference should be apparent without opening the compiler source.

```text
lookup.xlls:12:12: error[missing_dereference]: member access requires struct storage
  12 | %id = ~node/slot
     |            ^^^^^
note: '~node' has type 'ptr(%Node)' (declared at lookup.xlls:8:1)
help: dereference the pointer first with '~node[]/slot'
```

### Diagnostic codes

Starting in [I12a](https://github.com/jacogr/xllc/issues/78), give every native primary diagnostic a stable, nonempty lower snake_case identifier. Render `error[duplicate_field]: ...` in text and `"code": "duplicate_field"` in JSON. Unlocated failures follow the same rule. Attached notes and help belong to their parent.

Choose a code by the failed rule and likely correction. Reuse `missing_return_type` across equivalent sites. Distinguish `unknown_field` from `missing_dereference`. Keep names independent of wording, severity, command, source values and internal phase. Once published, preserve each code’s meaning and never recycle it. Consumers should accept unfamiliar codes and use the message, severity and available location.

Store `code: %Str` as a borrowed static literal in `%Diagnostic`. Require it in `@diagnostics.error` and direct record construction. Avoid numeric translation tables. Check representative codes alongside actionable text, locations and exit status. I13 validates the spelling of returned codes and parity across renderers.

The following examples identify existing conditions. The source location, attached notes and help remain part of the same diagnostic.

| Code | Condition | Optional facts |
|---|---|---|
| `duplicate_field` | A managed type repeats a field name | `field` (string), `first_ordinal` (zero-based integer) |
| `missing_return_type` | A function header omits its result type | |
| `unreadable_source` | The root or an included file cannot be read | `path` (attempted path string) |
| `ambiguous_reference_target` | Several authored declarations match the query | First declaration |
| `unknown_reference_target` | No supported declaration matches the query | |
| `expected_function` | The selected symbol is a different kind of declaration | |
| `missing_function_body` | A definition is incomplete or `--function` selected a prototype | |
| `unknown_named_type` | A source annotation refers to an undeclared type | |

An unreadable root has no source span. Its message starts with `xllc: error[unreadable_source]:`. Usage errors exit with status 2. Source errors exit with status 1.

## Structured diagnostic data

I12a adds optional facts to primary diagnostics. I13 serializes them in a `data` object, using `{}` when there are none. Each key is a unique lower snake_case identifier within that diagnostic. Strings and signed 64-bit integers become JSON strings and numbers. String lists become ordered JSON arrays. Keep each key’s meaning and value type stable for a given code. Consumers must tolerate missing and unfamiliar keys.

Store up to eight facts. On duplicate keys or overflow, keep the first values, preserve the original diagnostic and emit `data_truncated: true` alongside `data`. Omit the flag otherwise. A list counts as one fact regardless of length. Native expansion records `unknown_field` with `type`, `field` and `available` in declaration order. Preserve human guidance even when facts are present.

Producers supply typed values. The shared diagnostic renderer for `inspect` and `check` escapes and formats them by value kind without dispatching on diagnostic codes. See [fact storage](architecture.md#diagnostic-facts).

## Keep Make small

Use one Makefile, the Python standard library and the [tools for the selected task](#tool-requirements). Let `LLVM_BIN` select the tool directory, for example `make test LLVM_BIN=/opt/homebrew/opt/llvm@22/bin`. Keep output under `build/`. No automatic installs, package manager or second build system.

| Target | Responsibility |
|---|---|
| `make` or `make build` | Build both numbered stages and the distributable `build/xllc` from the selected host root |
| `make verify` | Compare existing stage-2 and final bitcode byte for byte. Missing or different files fail without rebuilding |
| `make test` | Run shared fixtures through the final compiler by default. Use `TEST=buffer` for a subset or `COMPILER=bootstrap/xllc.py` to run shared builds through Python |
| `make install` | Stage only `$(DESTDIR)$(PREFIX)/bin/xllc`. |
| `make package` | Create the [native archive and checksum](distribution.md) with the executable, manifest, README and both licenses |
| `make bench` | Verify the shipping compiler and [measure repeated workloads](bench.md) |
| `make clean` | Remove generated artifacts under `build/` |

One Make recipe owns `build/xllc`. Python emits `build/stage-1/xllc.bc`. Stage 1 emits `build/stage-2/xllc.bc` and the [dependency graph](inputs.md#reports-and-make) `build/xllc.d`. Stage 2 emits `build/xllc.bc`. Clang links each generation before the next runs. Requesting an intermediate directly uses the same recipe, including under parallel Make.

Make tracks active inputs outside `src/` as well as the compiler sources. Unrelated files and inactive platform inputs do not trigger a rebuild. The readable `build/settings` records the host OS and architecture, checkout, root, binding path, LLVM directory, bootstrap producer, Clang, link flags and resolved tool paths. Run `make clean` after changes invisible to timestamps or tool paths.

Make passes `-I "$BINDINGS_DIR"` to Python and both native translations. The default is `vendor/ll-libc/bindings`. To select another tree, run `make build BINDINGS_DIR="vendor/compiler headers"`. Use the same setting with `make test` and `make bench`. Changing the path invalidates the settings record even if all files are older than the compiler. The native depfile tracks directories and candidate files under the selected root.

Only explicit registrations supply headers. Run `make verify` to compare the two native translations without rebuilding.

Python-specific tests, including the generic pilots and Clang diagnostic forwarding, always use the bootstrap. Native CLI tests use the final `build/xllc`. Run `make test TEST=native_development` to exercise clean builds, recovery, graph parity and compiler selection. The recovery test copies the selected tree to a temporary directory with spaces, adds a header unique to the test and runs a clean build and fixpoint. It checks each required provider against the native depfile before exercising removal and recovery. To verify the compiler source directly after a build, run `build/xllc check src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}"` or substitute the selected tree.

Run `make -q` to check freshness without writing files. A missing intermediate, graph or settings record, changed settings or stale inputs trigger all three translations and links. Make invalidates settings before rebuilding and replaces the final executable only after linking succeeds. Settings are published last. After a failure, retry with `make`. Use `make verify` for comparison alone, including after a suspected mismatch.

### Inspect the active bindings

A native module can register a file by including it from the root or an ordinary included source. If `vendor/api.xlls` starts with `&binding c <funky.h>`, an active `&include "vendor/api.xlls"` registers that header throughout the module. Each requester still needs its own `&import <funky.h> { @funky }`. The import can precede the include. A marked include grants access to neither declarations nor trait implementations. Use an empty import such as `&import <cell.h> {}` for implementation access alone. Run `make test TEST=native_binding_includes` and `make test TEST=native_witness_access` to check these cases.

Use `-I PATH` or `-IPATH` with native module `inspect`, `expand`, `check` and `build`. Repeat it for files and directories in argument order. Each path is absolute or relative to the invocation directory. A file starts with one unconditional `&binding c <name.h>` after comments and blank lines. Its filename can differ from the key. Repeated flags and aliases for one canonical file coalesce. Distinct files claiming one key are errors.

A directory contributes regular `*.xlls` files in full relative path byte order. Discovery skips hidden entries, unmarked helpers, sockets, FIFOs and nested directory symlinks. An explicit directory symlink and symlinks to regular files are followed. Explicit files require a marker even if discovered earlier as helpers. The native walker uses directory entry types. It needs readable parent directories for explicit paths and symlink targets and diagnoses an unknown entry type before opening a possible stream.

Each key has one provider. Missing exports fail against that file. Quoted imports remain relative to their requester. Build depfiles track explicit files, every visited directory and every candidate, including helpers that could gain a marker. Only fully loaded providers have source IDs and content hashes in reports. Supply the implementation separately when linking. The [installed consumer guide](bindings.md#registering-application-headers) shows how to link an archive and track registration changes with Make. Standalone `inspect --bindings` sees registrations from explicit files and trees. Use module inspection for registrations from active includes.

To check module selection with a known file, run `build/xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --symbol @cli.run --json`. Run `make test TEST=native_binding_files` for precedence, lazy loading and dependency tracking.

Use a header key such as `stdio.h` or `sys/wait.h` without angle brackets. The command needs neither an input module nor LLVM. It does not parse declarations. Use these commands from the checkout.

```sh
build/xllc inspect --bindings --json
build/xllc inspect --bindings -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --stats --json
build/xllc inspect --bindings stdio.h -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --source
```

With no registrations the command prints zero text bytes or `{"success":true,"diagnostics":[],"bindings":[]}`. Repeat `-I` for files or directories. Results are ordered by key in byte order. Filtering by one registered key keeps the same format. Distinct files claiming one key fail before output. With the [web interface example](bindings.md#logical-binding-keys), run `build/xllc inspect --bindings web/dom -I interface.xlls --json` and expect ecosystem `web`.

Use `--key=KEY` to select a literal name that looks like an option. For a file named `api` declaring `&binding web <--stats>`, run `build/xllc inspect --bindings -I api --key=--stats --json` for one row or replace `--json` with `--source` for the exact bytes. A separate `--stats` still writes counters to stderr. Supply one nonempty key, either positionally or with `--key=`.

Each JSON row has `key`, `origin` (canonical path), `ecosystem` and `range` (half-open marker byte offsets). Text uses five tab-separated columns in that order, with separate start and end offsets. Readers of older listings should drop the provider heading and the fields `provider`, `bytes`, `registration` and `shadows_base`.

Use `--source` with one key and omit `--json`. Apply diagnostic offsets to the exact stdout bytes before decoding. Repeat the same registration flags as the module command. The inventory form accepts `--stats` and excludes module queries and `--report`. Counters on stderr distinguish candidate paths, registrations and loads. Listing scans prefixes without loading providers. Retrieving one source loads that file alone.

### Compiler version

`make build` writes `build/version.txt` using the latest commit’s UTC author date and time and the first seven hexadecimal digits of its revision. All three compiler generations embed this one-line file with `&embed z"../build/version.txt"`. The CLI supplies the major and minor components. For example, `build/xllc --version` prints `xllc 0.0.261219.1114-2e5445d`. Running the binary requires no Git checkout or version file.

Make checks the metadata on each build and preserves the file timestamp when its contents match. For an archive without Git metadata, supply the build component explicitly with `make build XLLC_BUILD_VERSION=261219.1114-2e5445d`. Invalid overrides fail before replacing the file.

### Source bootstrap

Clone with `git clone --recurse-submodules https://github.com/jacogr/xllc.git`.
After switching revisions run `git submodule update --init --recursive` to match
the recorded gitlink. Once the toolchain and sources are present, `make clean`,
`make build` and `make verify` work offline. Make never fetches a dependency.

Git source archives omit submodule contents. For this revision, extract the
[matching library archive](https://github.com/jacogr/xllc-bindings-libc/archive/9de636f9b8f2a03bf2c328a868c3b6a34c040ba6.tar.gz)
separately. Set the version to the compiler commit's UTC author date and short SHA.
For example, from the extracted compiler root with the library alongside it, run

```sh
export BINDINGS_DIR="$PWD/../xllc-bindings-libc-9de636f9b8f2a03bf2c328a868c3b6a34c040ba6/bindings"
export XLLC_BUILD_VERSION=261219.1114-2e5445d  # replace with the compiler revision
make build
make verify
make test
```

The same override works in a Git checkout without initializing the submodule.
Point it at the directory containing the marked headers. The installed executable
and nightly packages ship without a catalogue.

Run `make build LLVM_BIN=/path/to/llvm/bin` from the repository root, followed by `make verify`. A clean checkout needs only Python and the host toolchain to start the [three-generation build](#keep-make-small). No prebuilt XLLC executable is required.

Run `make test TEST=native_development` for two independent source trees. Each checks clean bootstrap filters, one Python translation per cold build, all three executable versions and bitcode equality. Use `TEST=native_development_graph` for compiler selection, no-op builds and dependency changes or `TEST=native_development_recovery` for link and include failures, retries, binding directory changes and missing providers, and root or version changes. With multiple workers these two checks can start alongside serial procedures after the last selected hard barrier. Each uses a private copy of the compiler source and the runner’s environment snapshot. An absolute or relative `XLLC_ROOT` must resolve under the checkout’s `src/` directory. Each check retains its own artifacts and replay command on failure. The [external reproduction test](#native-expansion-reproduction) checks Clang bitcode independently.

### External binding rehearsal

From a clean checkout, run `sh tools/rehearse-bindings.sh build/rehearsal 3` to test the current commit with three workers. Choose a new destination each time. The script archives the source without the submodule, exports the pinned headers in a sibling directory with spaces and pins the build version to the commit. It compares compiler bitcode across two translations with different names for an unused declaration in `string.h`. Only the private copy changes. The full suite runs once with the original declarations, including package, installed consumer, fixpoint and independent Clang reproduction checks.

For separate commands, export `BINDINGS_DIR` before changing directories. The [library suite](https://github.com/jacogr/xllc-bindings-libc/blob/9de636f9b8f2a03bf2c328a868c3b6a34c040ba6/docs/migration.md) owns the string audit, measurements and ABI probes.

```sh
export BINDINGS_DIR="$PWD/build/rehearsal/external headers"
cd build/rehearsal/source
build/xllc inspect src/xllc.xlls -I "$BINDINGS_DIR" --usage --json
```

### Standalone compiler checks

Run `make test TEST=native_standalone` to check the selected compiler root and every filesystem source in its active `inspect --usage --json` inventory. Each file must pass `xllc check` as its own entry point, including Clang verification. The test also checks each root’s usage report for inaccessible references, including cross-file private access and dependencies supplied only by siblings. Recursive includes are supported. No active compiler source currently requires a fragment exception.

The summary reports the host, root count and number of usage groups in the full compiler. Run on both Darwin and Linux to cover their respective platform selections. Each run checks virtual headers through their importers and excludes embedded data. This group runs in `make test` and therefore in `CI / Test` on master. Incremental builds and `CI / Build` skip it.

### Native fixpoint

Run `make test TEST=native_fixpoint LLVM_BIN=/path/to/llvm/bin` to check the ordinary build. The test compares existing stage-2 and final bitcode before running stage 1 (A), stage 2 (B) and the final compiler (C). All three must emit identical compiler text using the same explicit `BINDINGS_DIR` as the build. Each compiler inspects its registrations and module imports. Every required key must resolve to its registered file, and all generations must report the same ordered sources and header paths. A missing registration fails the check.

Each generation builds and executes control, include and storage examples. Each must reject invalid source and invalid LLVM IR at the expected locations without replacing earlier output. The fixture filenames distinguish `stage-1`, `stage-2` and `final` even though the executables share a basename.

Inspect `build/fixpoint/a.ll`, `b.ll` and `c.ll` at the first differing byte. A successful comparison writes `build/fixpoint/record.json` with compiler fingerprints, sources, tools, commands and fixture results. The `bindings.directory` field records the resolved directory and `bindings.headers` maps each required logical key to its actual provider path. A rebuild or new comparison invalidates the previous record. Each [benchmark](bench.md) keeps a separate copy of the verification evidence inside its own run.

On pull requests and master pushes, the Linux x86-64 `CI / Build / Verify` job runs `make STATS=1` from checkout and then `make verify`. Both native compilations print statistics when they run. The separate verification step compares `build/stage-2/xllc.bc` and `build/xllc.bc` without modifying either. Keep fixture runs and all test groups in `CI / Test`.

Master pushes start Verify, Release and Test independently. Each `CI / Build / Release / <platform>` job runs `make package STATS=1 FINAL_FLAGS=-O3` on Linux x86-64, Linux arm64 or Darwin arm64. Only the final executable gets the extra flags. Changing `FINAL_FLAGS` invalidates the build settings. Each job runs the [relocated consumer](distribution.md#verify-a-master-build) in archive and downloaded modes before uploading its package. Package verification waits only for the release matrix.

The Linux x86-64, Linux arm64 and Darwin arm64 Test jobs each run the full compiler suite with a separate binding directory in an independent checkout. The native Ubuntu 26.04 jobs use the preinstalled LLVM 21. Darwin arm64 Test, Release and nightly verification install Homebrew `llvm@22`. Check the logged architecture and tool versions when investigating platform failures. Pull requests run only `Build / Verify`.

The additional master-only Linux x86-64 Test job installs LLVM 23 from the [versioned LLVM repository](https://apt.llvm.org/) and runs `make test` without publishing another package. The [Ubuntu 26.04 default](https://github.com/actions/runner-images/blob/main/images/ubuntu/toolsets/toolset-2604.json) already covers LLVM 21, two majors back. Recheck both versions when updating this coverage.

### Failed CI tests

Linux jobs use `make test JOBS=4`. Darwin uses `make test JOBS=3`. If that step fails with retained groups, download `test-failures-<platform>` from the workflow run within three days. The separate LLVM 23 job uses `test-failures-linux-x86_64-llvm23`. These names stay outside the package verifier's `xllc-*` selection.

Unzip the artifact and inspect `tar -tf test-failures.tar`. Extract into an empty directory to preserve the failed groups under `build/tests/<run>/<group>/`. Start with `failure.txt` for the failing stage and a fresh Make replay. See [preparation and replay](#preparation-and-replay) for command records and raw streams. The [archive helper](../tools/test-failures.sh) keeps links and file modes intact and excludes successful groups. A failure before the runner retains a group leaves only the job log.

## Shared tests

[The test runner](../tests/run.py) selects registered groups by name substring. Run `make test TEST=native_cli` for the native command interface. Use `make -s test LIST=1` to list names or `make -s test TEST=native_module PLAN=1 COMPILER=bootstrap/xllc.py` to see selected names and their Make targets. Both views leave the build tree untouched. Unmatched filters fail before preparation.

Use `make -s test LIST=cases` to see qualified selectors. For example, `make test TEST=native_expand_calls/borrowing/pointer-slot` selects the registered owner and runs it once, including its cross-case assertions. Existing Python groups run as a unit and announce member selections. Exact qualified names take precedence over substring matches.

### Add an ordinary case

Find a fixture with the same preparation and expected behavior. Add a new name to its `cases.tsv` and keep any new sources and expectations beside it. For a new group, create a directory under `tests/fixtures/` with its own `cases.tsv` outside other groups. Its relative directory is the selector. Discovery handles ordinary native cases without a Python registration or Make change.

For example, [runner/shared/main.xlls](../tests/fixtures/runner/shared/main.xlls) returns the argument count. To catch a dropped empty argument, append these two rows to [its manifest](../tests/fixtures/runner/shared/cases.tsv) using literal tabs. The executable name and one empty argument give an exit status of two.

```tsv
empty	args	[""]
empty	exit	2
```

```sh
make -s test TEST=runner/shared/empty LIST=cases
make -s test TEST=runner/shared/empty PLAN=1
make test TEST=runner/shared/empty
```

To test the assertion, temporarily change the expected exit to `1`. Look for `expected exit 1, got 2` in the reported [failure directory](#preparation-and-replay). Read `failure.txt` for the selector and Make command and `commands.txt` for the actual arguments and working directories. Restore `2` and run the recorded Make command from the repository root with `KEEP=1`. The replay prepares fresh inputs. Remove both example rows after the exercise.

### Choose the owner

- Use [manifest rows](#case-profiles) for a program, command, diagnostic or literal expectation. Add a [validator](#fixture-validators) when the assertion needs ordering or relationships across results. Reuse the captured products. A validator makes the group the unit of replay.
- Put custom setup, filesystem mutations, independent ABI evidence and ordered command histories in the relevant [checks domain](../tests/checks/__init__.py). Declare [prerequisites and scheduling](#preparation-and-replay) there. The entry point selects and dispatches the composed registrations.
- Extend [the runner](../tests/runner/) when multiple owners need the same mechanism and existing profiles or validators cannot express it. Show a fixture-only follow-up case and a wrong expectation that fails. Check discovery, focused replay and isolation before sharing preparation.

### Case profiles

The runner scans `tests/fixtures` in directory order before requesting Make targets. Register a legacy table with `legacy(check)` in `registered()`, add `execute=True` for an execution table and supply the directory names explicitly for exceptional mappings. A new `cases.tsv` gets its selector from the relative directory. The owning procedure consumes each legacy table once from the discovery snapshot. Keep custom preparation and multi-command procedures in [checks](../tests/checks/).

When a Python check still consumes `execute.tsv`, use `legacy_execution(check, *extra)` to move its primary rejection cases into `tests/fixtures/<check>/rejections/cases.tsv`. Additional diagnostic folders stay with the procedure. For example, `TEST=native_expand_paths/opaque-index` selects the original rejection, `TEST=native_expand_paths/paths` selects the execution owner and `TEST=native_expand_paths/rejections` runs the rejection table alone. The unqualified filter selects both owners and existing subgroups.

The [shared program](../tests/fixtures/runner/shared/cases.tsv) and [independent cases](../tests/fixtures/runner/profiles/cases.tsv) run directly from their manifests. Use literal tabs between the case name, property and values. The first occurrence sets the order. A bare name needs an external expectation such as `standalone.stdout`. The runner reads `<case>.stdout` and `<case>.stderr` as exact bytes. Unspecified program streams must be empty.

Run `make test TEST=runner/shared/other` to execute just one member. The runner resolves a fixture-relative `source`, then `main.xlls`, then either `<case>.xlls` or a named statement or module in `cases.xlls`. Real files keep their original paths. Only snippets are written to private case directories. An `exit` row runs the ordinary program and `exit-o2` runs the optimized one. Supply both for both executions. Stream or file expectations alone imply ordinary exit zero.

Use `args` for program arguments or put an optional JSON array of strings after `driver`, `inspect`, `check`, `expand` or `build`. A leading `{fixtures}/` resolves to the fixture directory. Raw `driver` passes the array directly to XLLC. Other commands insert the source first. Inspect and check append `--json` and validate the machine response. Run `make test TEST=runner/profiles/bad` for an `error` row that checks a single expansion rejection by code and selected text. An explicit command such as `check` can also take an `error` row.

A case opts into project bindings with one value-free row, as in [string_set](../tests/fixtures/string_set/cases.tsv). Use literal tabs.

```tsv
ordered	bindings
ordered	exit	0
ordered	exit-o2	0
```

The runner passes `-I` and the absolute `BINDINGS_DIR` to that case’s compiler operation. Relative directories start at the checkout. Cases without the row receive no implicit flags. A raw `driver` row owns its entire argument vector and cannot use the preset. Programs with different binding selections get separate preparations even when they name the same source.

Run `make test TEST=string_set` for the [ordered string set](extraction.md#ordered-paths-and-lifetimes) in ordinary and optimized builds. The fixture checks duplicate IDs at both growth thresholds, scratch reuse and failed publication. Run `make test TEST=generic_reserve` when changing the shared `%Array` header.

### Bootstrap examples

Run `make test TEST=generic/generic KEEP=1` for the [generic ABI fixture](../tests/fixtures/generic/cases.tsv). Its `bootstrap_fixture("generic")` registration keeps the group serial and independent of the native executable and `COMPILER`. Use the usual program rows. Only the module scope `*` is available for literal IR checks because Python emits no section report.

The runner reads the source once for the IR checks, expands it twice with the same Python translator and requires identical bytes. Inspect those bytes in `programs/0/program.ll`. The separate `build` invocation produces `program.bc` for execution. By default this also uses Python. With `bootstrap_fixture("constants", shared=True)` the [constant checks](../tests/fixtures/constants/cases.tsv) still inspect the repeated Python expansion, while `COMPILER` builds the bitcode. Only a local builder requires the native Make target. Cases sharing a source and binding selection share this preparation. With no stream assertions, bootstrap examples check the exit status alone. Set `stderr` to `""` to require silence on both streams.

### Literal IR expectations

Use tab-separated rows like the [traversal checks](../tests/fixtures/native_expand_paths/traversal/cases.tsv) to search the unoptimized bytes of a program.

```tsv
grouped	ir-count	*	4	"call i64 @index("
grouped	ir-absent	@read	"load %Cell,"
grouped	ir-contains	@write/body	"extractvalue %Array "
grouped	exit	42
```

Select the whole module with `*` or a unique definition by its exact reported name. Append `/header`, `/allocations`, `/prologue` or `/body` for one emission section. Empty sections are valid. Missing or ambiguous definitions and invalid byte ranges fail even for absence checks.

Supply a nonempty JSON string or byte array. Matches are literal and non-overlapping, including in strings and comments. Use `ir-count` for an exact decimal count, `ir-contains` for at least one match and `ir-absent` for none. Keep instruction and ordering checks in Python.

IR rows alone request expansion and compilation. Add `exit` and `exit-o2` to run both modes from the same bitcode. Runtime outputs still imply ordinary execution when neither mode is specified. Driver profiles cannot use IR rows. With `KEEP=1`, inspect `program.ll` and `expansion.json` in the shared program directory.

### Fixture validators

Add a sibling [validate.py](../tests/fixtures/native_expand_paths/traversal/validate.py) for ordering checks or assertions across cases. No registration is required. Discovery only checks for the file. Selecting `make test TEST=native_expand_paths/traversal/opaque` announces and runs the entire group as one job. After every case succeeds, the runner loads the module and calls `validate(ctx, results)` once while the files are still available.

Use `ctx.fixture`, `ctx.work` and `ctx.config` for the fixture directory, job directory and runner configuration. Results are keyed first by case in manifest order, then by stage (`ir`, `run`, `run-o2` or the command name). Each result exposes `source`, `cwd`, the completed `process` with captured bytes and the decoded `document` when parsed (otherwise `runner.pointers.MISSING`). For example, `results["opaque"]["ir"].ir` holds the expanded bytes used for assembly and its `document` holds the expansion report. Inspect these products without invoking the compiler again.

Return `None` on success or raise an exception describing the mismatch. A validation failure retains the group's artifacts and reports a whole-group replay command. Use `KEEP=1` to retain successful jobs too.

### Byte and file expectations

Use `make test TEST=runner/io/binary KEEP=1` to see the [binary fixture](../tests/fixtures/runner/io/cases.tsv) in separate `run` and `run-o2` directories. Both start with the same input and initial files. The runner compares exact bytes and reports the first differing offset, starting at zero.

- Write `stdin`, `stdout` or `stderr` followed by a tab and a JSON string or array of bytes. Strings use UTF-8. An empty string or `[]` means zero bytes. Keep tabs and newlines escaped inside JSON.
- Alternatively use `<case>.stdin`, `<case>.stdout` or `<case>.stderr`. A case input replaces the shared `stdin` file, including when empty. Without input the command receives EOF. Each stream has at most one case definition.
- Use `initial PATH VALUE` to seed a file before each run and `unchanged PATH` to compare its final bytes with that seed. Use tabs between fields. Run `make test TEST=runner/profiles/preserve` to check a rejected expansion preserves the original output.
- For a driver snippet with `initial` files, the runner writes `source.xlls` beside those files so relative includes and embeds resolve in the case directory. Reserve that name for the snippet. Real source paths and shared program builds keep their original locations.
- Use `file PATH VALUE` or a file under `<case>.files/` to compare output bytes. The runner checks nested files and allows extra outputs. Use `exists PATH` for a regular file and `absent PATH` to forbid any entry. Give each path one final expectation. Paths must stay inside the working directory. Run `make test TEST=runner/shared/publish` to check both IR and report publication.

### Plain expansion errors

Use a standalone `stderr-error` row for a failure that must be observed with plain `expand SOURCE`. The [binding cases](../tests/fixtures/native_expand_bindings/cases.tsv) require exit 1, empty stdout and the literal `error[CODE]` anywhere on stderr within 15 seconds. The command writes no report. Use `error` for report and range checks.

Separate the name, `stderr-error` and code with tabs. Only a fixture-relative `source` row may accompany the preset. Real files keep all bytes. For a generated snippet, one final line ending separates the case from the next marker or end of file. Leave an extra line ending to include one in the submitted bytes.

### JSON expectations

Run `make test TEST=runner/shared/symbols` for an inspect response and `make test TEST=runner/profiles/broken` for a diagnostic. JSON rows normally read stdout. Machine commands keep their framing, exit and diagnostic checks. An `error` row on expand or build makes its rejection report available to the same assertions while requiring silent stdout.

Select a generated file with `document PATH`, as in [the publish case](../tests/fixtures/runner/shared/cases.tsv). The file replaces stdout as the JSON source. Ordinary stdout checks still apply. Give the selected destination either structural checks or a raw byte expectation. All JSON rows share one parse of the document. Duplicate object keys and nonstandard numbers fail.

Use literal tabs between the fields below. Pointers start with `/` or are empty for the root. Escape `~` as `~0` and `/` as `~1` inside a key. Array indices start at zero and allow no leading zeroes.

- `json VALUE` or `<case>.json` constrains the root. Use `json POINTER VALUE` for a subtree. Objects require the listed fields. Arrays require the exact order and length. Numbers compare numerically, with booleans and null distinct.
- `json-has POINTER` requires a value, including explicit null. `json-lacks POINTER` requires a resolved parent and an absent final member.
- Add a JSON value to either presence row to require some or no matching elements in an array. Use `json-count POINTER N` to check its length or append a JSON value to count matching elements. All collection checks require an array.

Run `make test TEST=runner/io/document` to check escaped keys and exact arrays on both ordinary and optimized stdout.

### Source range expectations

Run `make test TEST=runner/ranges/refs` for [a reference query across two files](../tests/fixtures/runner/ranges/cases.tsv). Use tabs between fields. The runner compares the original bytes at half-open offsets, using the reported diagnostic path, paired `target_source` or nearest enclosing `source` index. It checks diagnostic lines and byte columns from LF boundaries. Run `make test TEST=runner/ranges/conflict` to check a primary and related location in separate files.

- `range POINTER BYTES` selects a pair or a record containing `range`. Use a JSON string or byte array. An empty value checks a zero-width cursor. Insert a fixture-relative source before the bytes to check the file as well.
- `range-all POINTER BYTES` requires a nonempty array. Every member must select the expected bytes.
- Insert `@NAME` before nonempty bytes to check exact sites. Add a trailing comment such as `; @mark calls` to the corresponding source line. All occurrences before the comment count. Use `; @mark calls 2` for just the second occurrence. A singular range needs one site. A collection must match all marked sites with the same multiplicities, in any order.

For a shared `main.xlls`, marker discovery scans fixture `.xlls` and `.ll` inputs recursively, independently of the compiler’s reported files. Expected output and artifact directories are skipped. Individual files and snippets use only the submitted source. Run `make test TEST=runner/profiles/bad` to check a marked statement in its generated wrapper.

### Preparation and replay

Declare each group's requirements alongside its check in `registered()`. A native driver command always needs the local final executable. Shared builds use `COMPILER`, including either local stage or an external executable. The Python bootstrap supports only `build`. Source-loading checks can request the version asset separately. Use `bindings=True` to pass the selected binding tree to compiler commands. After filtering, the runner requests all required targets in one synchronous Make call, skipping it entirely when no targets are needed. It passes the selected toolchain and effective host flags without reusing the outer Make jobserver.

Register a Python procedure with `bindings=True` to use the project directory for shared builds and native compiler operations. Legacy helpers can unpack `binding_args()` on individual compiler calls. The selection is local to the procedure and leaves tools, program arguments and custom providers alone. Replay retains the original directory spelling. Use `make test TEST=generic_reserve COMPILER=bootstrap/xllc.py BINDINGS_DIR=bindings` to exercise a bootstrap-only selection.

Local runs default to `JOBS=1`. Set a positive worker limit with `make test JOBS=3` on Darwin or `make test JOBS=4` on Linux to use the corresponding CI setting. The runner handles this limit separately from Make's `-j`. A single thread pool handles consecutive independent jobs and drains before each hard barrier. With multiple workers, isolated procedures can start early within the selected span between barriers. The coordinator counts as one slot while running a serial procedure. It collects completed jobs between procedures and while waiting for workers, cleaning up successes and retaining failures. It prints results in plan order, so a later group’s files can be ready before its status appears.

CI Test sets `XLLC_TEST_TIMING=1`. Reproduce the summary locally with `make test TEST=runner/shared JOBS=3 XLLC_TEST_TIMING=1`. Scheduled wall time starts after prerequisite Make. Exclusive phases count inline checks started with no outstanding workers. A check started alongside isolated work appears as `serial` in the ranking. Busy worker-seconds count each procedure, shared program preparation, individual driver or runtime mode and hybrid validator once. A blocked mode contributes no work. Idle capacity is scheduled wall time times the worker count minus measured work, including unused slots during exclusive checks. The final ten longest units show where time went without relying on buffered PASS timestamps.

After filtering, the runner plans jobs within each group. Program cases sharing a resolved source, binding selection and compiler settings expand once and compile that IR once with Clang. The bitcode carries the host layout into `opt` and `lli`. Only selected cases with `exit-o2` request optimization. Each materialized snippet has its own program. Each driver invocation is a separate job. Cases sharing a program run sequentially. A hybrid owns one worker through validation. Registered Python checks stay together with their cross-case assertions.

Python procedures run serially on the coordinator by default. Use `barrier=True` for process-wide changes or scheduler self-tests that need the full worker budget. Register independent procedures with `parallel=True` to run alongside other workers. Use `isolated=True` only after reviewing early execution alongside serial procedures as well. This implies parallel eligibility. Before opting in, review all paths and subprocesses. Keep writable files private or confined to a distinct published output directory. Set cwd and environment on individual commands, leave process globals alone and use `job.messages` for ordered status lines. Run `make test TEST=runner_schedule` to check worker overlap, failure isolation and exclusive boundaries.

For example, `native_standalone` reads the prepared compiler and sources, while `native_reproduction` owns `build/reproduction/` for the duration of the run. Both can overlap serial checks because preparation finishes before dispatch and nested development builds use private trees.

Run `make test TEST=native_resolve KEEP=1` to inspect a [module check](../tests/checks/modules.py). From the reported group directory, `cases/native_resolve/` holds the bitcode and its `run/` directory holds generated sources. Use the working directory in `commands.txt` for direct LLVM runs. The resolver's no-argument invocation checks the generated interface, while an explicit root requests resolution alone. The include walker runs from a nested directory to exercise relative discovery.

Run `make test TEST=runner/shared KEEP=1` to see shared IR and bitcode in `programs/<index>/`, with private writable directories in `cases/<name>/run/` and `run-o2/`. Compare `make test TEST=runner/shared/first KEEP=1` to see preparation for just the ordinary selection. Nested group names use `+` in artifact directory names and `/` in test selectors.

A failed group reports a fresh Make command and an artifact directory under `build/tests/<run>/<group>/`. The process helper records shell-quoted commands in `commands.txt`, outcomes and replay selectors in `failure.txt`, and raw stdin, stdout and stderr in numbered command directories outside the program's working directory. Legacy groups still manage their own subprocesses and outputs. Use `make test TEST=runner_process KEEP=1` to inspect a successful run. Without `KEEP=1` the runner removes successful group work after validation.

If preparation fails, the summary reports the failed stage once and marks affected modes `BLOCKED`. Ordinary runs can still use the original bitcode after optimization fails. Independent cases continue after an execution failure. The runner reports outcomes in fixture order and retains the group's shared products for diagnosis. Run `make test TEST=runner_jobs` to exercise this behavior with controlled failures.

| Directory | Expected result |
|---|---|
| `tests/pass/` | Successful IR compilation, with focused structural checks only where useful |
| `tests/fixtures/` | Group inputs and tables of expected execution results and diagnostic selections |
| `tests/native/` | Native compiler programs and probes used by the Python checks |
| `tests/run/` | Execute bitcode with `lli` and check the expected exit status or output |

Share valid bootstrap programs and execution checks. Test driver and frontend failure propagation separately. Do not require Python to validate arbitrary native LLVM mixtures or reject every invalid XLLC input. Stage 2 owns broader compatibility and negative cases. Follow the [comment requirements](architecture.md#code-comments) in the runner and fixtures.

Routine tests cover the contract and observed regressions. Use selected disassembly, optimization and cross-version checks when they address a specific risk. Keep the self-hosting comparison separate. Avoid snapshots of unrelated formatting or incidental temporary names.

## Native expansion reproduction

Run `make test TEST=native_reproduction LLVM_BIN=/path/to/llvm/bin` with a matched toolchain. The test uses the ordinary stage-1 and stage-2 executables. Stage 1 expands the compiler root with the same explicit binding path as Make. The runner feeds that text directly to external Clang with `-x ir - -Xclang -v -O0 -c -emit-llvm -Xclang -disable-llvm-passes -o -`, matching the driver’s stdin and stdout independently. The result must match `build/stage-2/xllc.bc` byte for byte. The runner also compares both stages’ expansions, ordered sources and required header paths using the same registration checks as the [native fixpoint](#native-fixpoint). Pass the same `BINDINGS_DIR` to the build and both tests.

Inspect `build/reproduction/external.bc` for the independently compiled module and `a.ll` and `b.ll` for stage-1 and stage-2 expansions. A mismatch reports the first differing byte. A successful run writes `build/reproduction/record.json` with the external bitcode hash, revision when available, binding directory and header paths, source hashes in include order, tool versions, target, commands and fixture results. Save the directory before switching toolchains.

The shared execution fixtures compare exit status, stdout and stderr with Stage 1. The headers fixture requires compilation only. The storage test exercises explicit pointer slot references, and a negative fixture checks that a nested pointer mismatch still fails. Generic fixtures cover explicit calls, argument inference, forwarding and single evaluation of indices. Later bootstrap pilots remain outside this comparison.
