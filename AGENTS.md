<!--
Copyright (c) 2026, 2027 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Repository workflow

- Use `master` as the default branch and the base for pull requests.
- Use Conventional Commits for every commit subject and pull request title. Use `type: description` or `type(scope): description`, for example `docs: define repository workflow`.
- After the initial commit, make all changes on a separate branch and submit them through a pull request. Never push directly to `master`.
- Work only in your assigned folders. Use the assigned checkout as your working repository; do not substitute a temporary checkout or an unassigned worktree. Keep build output, scratch files, logs, and current delivery records in that checkout's `build/` directory.

Keep guides for writing and running XLLC in [docs/](docs/README.md). Put compiler internals, delivery plans and pilot reports in [docs/compiler/](docs/compiler/README.md). Update the relevant index when adding a page.

## Use inspect first

For [reference invalidation](docs/language.md#reference-invalidation), check
`invalidate` on the parameter and `invalidations` on focused JSON calls.
Run `make test TEST=lifetime/invalidation` for direct and receiver edges,
deferred execution and pointer ABI coverage.

For [borrowed result contracts](docs/language.md#borrowed-results), inspect
`borrowed_sources` on the function signature. Count the receiver as source
zero and exclude hidden operands. Run `make test TEST=lifetime/borrowed`
for selector validation and direct sentinel ABI coverage. For field paths,
inspect `borrowed_projections` and run `make test TEST=lifetime/borrow-projections`.
Only terminal `[]` selects backing storage. Known prior dependencies survive
either form. Native findings are non-fatal and cannot prove a lifetime.

Start with the [local compiler](docs/tooling.md) for questions about XLLC source. Run `git submodule update --init --recursive` for the pinned libc catalogue and [xllc-lib](https://github.com/jacogr/xllc-lib) sources. Update shared helpers upstream first, pin a merged revision under `vendor/xllc-lib` and verify the compiler from source, then `make build`. Maintain headers and ABI tests in [xllc-bindings](https://github.com/jacogr/xllc-bindings). Update the gitlink only after verifying the library revision. For external roots, export `BINDINGS_DIR` for libc, `LLVM_BINDINGS_DIR` for the LLVM bindings and `LIB_DIR` for the xllc-lib `lib` directory before building. Keep all three for tests, inspection and benchmarks. Use extensionless imports such as `&import <lib:array> { %Array, @array.reserve }` for shared helpers. Use explicit brace imports in the compiler. Run `make verify` for bitcode identity, `make test TEST=selfhost` for expansion and Clang reproduction, and `sh tools/rehearse-bindings.sh build/rehearsal 3` in a fresh destination for the [external rehearsal](docs/tooling.md#external-binding-rehearsal) at HEAD. Reproduce release archives with the platform-specific `FINAL_FLAGS` in [tooling](docs/tooling.md#release-archives). Linux x86-64 releases require x86-64-v2.

The checkout's [xllc.jsonc](xllc.jsonc) registers the three pinned roots. From the repository root, run `build/xllc inspect stage-2/xllc.xlls --symbol @cli.run`, `build/xllc check stage-2/xllc.xlls` and `build/xllc test vendor/xllc-lib/lib/encoding/json_reader.xlls --filter "walk a roots-only"`. From `stage-2/`, use `../build/xllc inspect xllc.xlls --symbol @cli.run`, `../build/xllc check xllc.xlls` and `../build/xllc test ../vendor/xllc-lib/lib/encoding/json_reader.xlls --filter "walk a roots-only"`.

For external roots or source archives, use `build/xllc inspect --no-config stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" --json`. Keep `--no-config` and all three roots together on other native compiler commands. Make passes them explicitly and isolates fixtures. See [checkout commands](docs/tooling.md#compiler-checkout).

- Follow the [tool requirements](docs/tooling.md#tool-requirements). Use upstream Clang 21+ or Apple build `clang-2100.4.1.1` for check and build. For the full suite, select matching `lli`, `opt` and `llvm-dis` through `LLVM_BIN` or `PATH`. Keep functional tests in CI Test. `CI / Build / Verify` runs the three generations and `make verify` on pull requests and master.
- Compare `build/xllc check tests/suite/driver/failures/invalid.xlls` with the same command using `--json`. For mapped LLVM errors, read `data.reason` for the text headline and `message` for the full stderr. Use `dominance.xlls` in the same directory for unlocated verifier output.
- Run `build/xllc check stage-2/xllc.xlls --report build/check.json --json` for native verification. Check and every native build use one Clang IR invocation selected by `CLANG`, `LLVM_BIN` or `PATH`. Executables add a separate link.
- Run `build/xllc inspect tests/suite/callbacks/callable_types.xlls --target=wasm32-unknown-unknown --report build/wasm-profile.json --json` to inspect the Wasm source graph and selected profile. Keep compiler host operations separate from source selection.
- Run `build/xllc expand tests/suite/callbacks/callable_types.xlls --target=wasm32-unknown-unknown -o build/wasm-profile.ll --report build/wasm-expand.json` for Wasm IR before verification.
- Compare `settings` from `build/xllc inspect stage-2/xllc.xlls --json` with the [effective settings](docs/tooling.md#effective-settings) in a build report from the same directory and options. Read the profile from `settings.target`. Only named reference queries have a top-level `target`.
- Match `--target` and `--clang-arg=-m...` across source commands when checking `&cfg(feature = "__AVX2__")`. Clear the [working-directory cache](docs/driver.md#target-feature-cache) after changing a native CPU or replacing Clang in place.
- Run `build/xllc build tests/suite/callbacks/callable_types.xlls --target=wasm32-unknown-unknown -O2 -o build/wasm-profile.o` for a relocatable Wasm object. Use `--emit=wasm` or a `.wasm` output for [freestanding linking](docs/driver.md#freestanding-wasm-modules). Use the [external example](docs/tooling.md) with a matching `wasm-ld` and Node.js for execution checks.
- Native source commands use the nearest [project roots](docs/inputs.md#project-roots) from the working directory. The same file can set [project options](docs/inputs.md#project-options) for all roots and individual targets. Use `--no-config` for isolated CLI roots and options. Run `make test TEST=modules/project` for discovery and override coverage and `make test TEST=driver/project-options` for driver and feature parity.
- Pass existing module directories with `-I DIR` or `-I name=DIR`. Use `<web/dom>` for `web/dom.xlls` under an unnamed root, `<lib:array>` for `array.xlls` under `lib`, and quotes for physical paths. Keep `&embed` quoted.
- For Python `build`, repeat `-I DIR` for module directories. After `make build/version.txt`, run `python3 stage-1/xllc.py build stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" -o build/a.bc --depfile build/a.d`.
- Verify imports with `build/xllc inspect stage-2/xllc.xlls --json`. Follow `provider_source` into `sources`. Test shared module lookup with `make test TEST=modules/roots` and binding interfaces with `make test TEST=modules/bindings`.
- Diagnose an invalid directory with `build/xllc inspect --no-config stage-2/xllc.xlls -I lib=build/absent-root --json` when that directory is absent. Check `diagnostics[0].data.path` and `root`. For conflicting names compare `first_path` and `second_path`.
- Use the [import root examples](docs/tooling.md#inspect-import-roots) to trace an override or ambiguity. Read `config` and `roots[].name`, `path` and `origin` from `inspect --json`. An empty name participates in unnamed lookup. For `ambiguous_module`, compare `data.key`, `first_path` and `second_path` with the effective roots. Remove an unintended root or qualify the module with a registered name.
- Compare `build/xllc inspect --no-config tests/suite/modules/roots/missing-import.xlls --json` with the same command using `-ILib_1-a=tests/suite/modules/roots` before `--json`. Check `data.key` and `data.root` for both failures and `data.attempted_paths` for the file search.

For `missing_import_export`, look up `data.name` in the files listed by `data.provider_paths` and their includes. A selection lists one provider. A qualified reference supplies `data.namespace` and lists local registrations in source order. Use `build/xllc inspect tests/suite/modules/roots/lib/sub/value.xlls` to find `@value` for the misspelled `@valu` in `missing-selection.xlls`.
- Use `build/xllc inspect stage-2/xllc.xlls --json` for declarations, signatures, types, source locations and direct dependency `edges`.
- Use `make test TEST=lifetime/buffer-views` for the borrowed-view pilot. Inspect `@stale` in `tests/suite/lifetime/buffer-views/client.xlls` with `-I vendor/xllc-bindings/bindings/libc --symbol @stale --json` to compare the first managed use with its acquisition and invalidation. An empty findings list does not prove safety.
- For a caller-field escape, [trace the exit, write and backing](docs/tooling.md#trace-a-caller-field-back-to-its-storage) with `inspect --symbol`. Compare `symbol.findings` with `findings` in the check report. Preserve `data.confidence` and compare `@nested`, `@conditional` and `@replaced` with `make test TEST=lifetime/borrow-publication`.
- Run `make test TEST=analysis/initialization` for first reads of scalar and pointer locals and `make test TEST=analysis/initialization-flow` for reaching arms and loop exits. Run `make test TEST=analysis/initialization-fields` for named fields and whole arrays. Use `--report` or `inspect --symbol` to see `init_uninitialized`, `init_incomplete` and declaration sites.
- Run `make test TEST=analysis/initialization-outputs` for `&ref(out)` parameters. Compare `@literal.unsigned` with `@file.read_stream` via `inspect --symbol`. Every completed output call invalidates backing guarantees. Only success establishes initialization.
- Use `make test TEST=driver/reports` for storage pilot reporting. Send non-fatal observations through `@context.finding` with a complete diagnostic record. Keep errors in `~ctx/diagnostics`. See [analysis counters](docs/driver.md#reading-the-aggregate-counters).
- To locate committed definitions in a full expansion, run `build/xllc expand stage-2/xllc.xlls -o build/module.ll --report build/module.json`. Slice the bytes of `build/module.ll` with each function’s half-open `output_range`.
- Use `build/xllc expand stage-2/xllc.xlls --function @cli.expand` to examine one lowered definition. Pass `-o build/cli-expand.ll` for file output. The fragment omits supporting definitions and can use different generated names.
- Run `build/xllc expand tests/suite/modules/navigation/symbols/reader.xlls --function @explicit --mappings --report build/explicit.json -o build/explicit.ll` for [source navigation](docs/tooling.md#navigate-between-source-and-focused-ir). Match `source` to `inputs[].source`. Translate offsets within exact rows, keep the full origin for generated rows and leave gaps unmapped. For reverse lookup, collect every overlapping source range.
- Use `build/xllc inspect stage-2/xllc.xlls --symbol @edits.incoming --json` to investigate one function. Check scoped locals, outgoing calls and cleanup order. Match each defer’s `filter` against the exit `outcome`. One return range can have separate success and failure paths referencing the same registration IDs. Verify actual execution with a focused test when changing cleanup.
- To distinguish the four `@diagnostics.copy` calls, repeat the focused query with `--symbol @diagnostics.add --json`. For each matching `symbol.calls` entry, slice `stage-2/diagnostics/diagnostic.xlls` as bytes using `argument_ranges[1]`. The message copy selects `~dest/message`.
- Use `build/xllc inspect stage-2/xllc.xlls --symbol %Buffer --json` for fields, associated operations and helpers. Check `eligible` and `reason` in the relevant root before relying on receiver syntax. Inspect specialized signatures for generic aliases.
- Use `build/xllc inspect tests/suite/callbacks/callable_types.xlls --symbol %Visit --json` to inspect nested function types. Follow `target.element` and each parameter's `type` for the result, access modes and variadic tail. Check the original ranges before editing. Use `build/xllc check tests/suite/callbacks/callback_contracts.xlls --json` for known address validation. Only explicit borrows promise live storage for callback substitution. Run `build/xllc inspect tests/suite/callbacks/callback_calls.xlls --symbol @main --json` to distinguish indirect sites from direct and receiver calls. Use explicit LLVM for opaque or variadic targets.
- Use `build/xllc inspect tests/suite/callbacks/callback_inference.xlls --symbol %Compare --json` to locate the alias binder. Compare `%Words` and `@invoke` for specialization and forwarding.
- Compare `build/xllc check tests/suite/errors/callback_inference/address.xlls --json` with `build/xllc check tests/suite/errors/borrowing/inferred-pointer.xlls --json`. Both identify `data.variable`. Only conflicting evidence supplies `first_type` and `conflicting_type`. For a missing binder, follow the help to supply a complete type list, a typed argument when the binder occurs in a parameter, or a destination annotation when it occurs in the result.
- Run `build/xllc inspect tests/suite/callbacks/callback_paths.xlls --symbol @indexed --json` to distinguish a complete indirect path from the direct calls in its index and arguments.
- Use `build/xllc inspect stage-2/xllc.xlls --usage --json` for resolved cross-file uses and their origins. Check `usage` for the trait and receiver named by `&impl` and `behavior` for dependencies supplied by empty imports. Review `suggestions` relative to the requesting file and preserve intentional re-exports. Omit `--json` for text. An absent use alone does not establish that a dependency can be removed.
- For shared opaque types, use `--refs %FILE` for all explicit sites and `--usage` to identify which provider supplied each cross-file spelling. Qualify the query as `--refs io::%FILE` to navigate to a particular namespace’s declaration.
- Use `build/xllc inspect stage-2/xllc.xlls --refs @cli.usage --json` for references including repeated and same-file calls. Before renaming an alias, compare `references[].spelling` with `target.name` to distinguish written uses of the alias from other names for the same declaration. Substitute the target function, type, alias, constant or enum member. Quote names containing `&`.
- For a [caller and address audit](docs/tooling.md#auditing-callers-and-function-addresses), run `build/xllc inspect stage-2/xllc.xlls --refs '*' --json`. Keep the original `declarations` array including anonymous rows. Follow each site’s `candidate` to its target and optional `enclosing` to its context. Group calls by numeric target `owner` when present. Keep addresses separate. Use `candidate` in place of the removed `declaration` field.
- To find calls inside tests, run `build/xllc inspect vendor/xllc-lib/lib/memory/arena.xlls -I vendor/xllc-bindings/bindings/libc -I lib=vendor/xllc-lib/lib --refs @arena.create --tests --json`. Select the file that owns the tests. Imported files stay in production mode.
- Before changing a global, run `build/xllc inspect tests/suite/modules/navigation/globals/client.xlls --refs data::@counter --json` with the relevant root and name. Read each enclosing declaration to distinguish loads, stores and address uses.
- When `conflicting_function_signatures` or `duplicate_function_definition` includes `data.name` and a first definition note, compare both bodies. Private linkage and selective imports preserve the physical LLVM name. Rename one definition and its uses if both are needed. For a prototype mismatch, check the return and parameter annotations instead.
- Use `rg` for text searches, implementation details and cross-checks.

For a native build whose Make target differs from `-o`, pair `--depfile PATH` with `--dep-target TARGET`. Pass the literal target as one argument and let the driver escape it. Keep the ordered Make prerequisites independent of canonical link reports and repeated linker arguments. The Python bootstrap uses the output path as its target.

When a change affects how agents use the compiler, update these instructions and [tooling documentation](docs/tooling.md) in the same pull request. Run changed examples against the rebuilt compiler.

When inspection cannot answer a relevant question or gives a misleading answer, continue with a fallback. Agents have standing permission to log reproducible `inspect` gaps directly in this repository without asking the user first. Search existing GitHub issues before filing. Add new evidence to a matching issue or open a focused issue with the question, exact command, expected and observed results, fallback and a verification case. When fixing the gap, repeat the original query and check the answer against the source.

For unknown types, mutable bindings and shorthand functions, read `data.name` before searching for the declaration. Run `build/xllc check tests/suite/errors/aliases/unknown-target.xlls --json` to see the unresolved `%Unknown` token.

For shorthand call errors, read [structured diagnostic data](docs/tooling.md#structured-diagnostic-data) from `check --json` or `--report`. Count the receiver as parameter zero for type mismatches and exclude it from written argument counts. Run `make test TEST=errors/calls` for direct and receiver controls. For `invalid_move` with a `parameter` index, follow `related` to the non-consuming parameter. Transfer to a consuming parameter or use a borrowing interface without `&move`. Removing `&move` alone can attempt an owner copy.

Run `build/xllc check tests/suite/errors/fields/missing-deref.xlls --json` for `missing_dereference`. Compare `data.path` and `data.field` with the pointer annotation at the related location. For `ptr(%N)`, check that `%N` declares the field before inserting `[]`. An opaque `ptr` needs an element annotation first.

For `missing_element_annotation`, follow the highlighted brackets. Run `build/xllc expand tests/suite/errors/opaque_elements/chained-store.xlls` and compare [the annotated paths](tests/suite/errors/opaque_elements/annotated.xlls). The first `[]` needs a pointer layout even though the final store already specifies `i32`.

For `storage_type_mismatch`, compare `data.expected` and `data.actual` at each pointer level. Run `build/xllc expand tests/suite/errors/pointer_operands/nested-readonly.xlls --report build/assignment.json`. Preserve the inner `&const` with `%p = ptr(ptr(&const i8)) %nested`. Run `make test TEST=language/pointer_operands` for the accepted form.

For `incompatible_callback`, run `build/xllc check tests/suite/errors/callback_inference/contract-parameter.xlls --json`. Follow `related` to the required parameter and `secondary` to the supplied one. The index in `data.parameter` belongs to the callback signature.

For `readonly_store`, run `build/xllc check tests/suite/errors/input_access/field-index-store.xlls --json`. Follow `data.path` to the write and `related` to the protecting annotation when present. Check the mutable pointee control with `make test TEST=lifetime/borrowing/shallow-access`.

## Language changes

Keep each `} &else &if condition {` on one line. Run `make test TEST=errors/conditionals` for malformed arms and `make test TEST=language/arm-query` for scoped condition bindings.

Write `&"hello"` or `&s"hello"` for a slice and `&z"hello"` for a terminated pointer. A pointer destination cannot convert a slice. Use `&embed z"file"` for a terminated file pointer. Check generated source and the [installed example](docs/getting-started.md) when changing byte syntax.

For `invalid_ssa_operand` at a slice literal, change both the binding and its uses. With `%Bytes` imported from `<lib:slice>`, write `~wire: %Bytes = &s"abc"` and `&addr(~wire/data[1])`. Run `make test TEST=errors/ssa_slices` for direct assignments and native instruction operands.

Write the LLVM type separately from the operand. Use `&typeof` only with an unevaluated type or value. For a nested instruction, write the result type explicitly, as in `store i32 &(mul i32 %a, %b), ptr %out`.

At module scope, give `&sizeof` and `&alignof` a sized type. For `&sizeof(42)`, inspect `unsized_type` with `build/xllc check tests/suite/errors/literals/numeric-type.xlls --json`. Choose the intended type explicitly. See `tests/suite/errors/literals/layout-types.xlls` for `&sizeof(i32)`, `&alignof(i32)` and valid local value queries.

Use `&scope { … }` in either stage to release local resources before continuing in the same block. Keep values needed later outside the body and check that no borrowed view outlives its owner.

For native `!(%Error)T`, write `&ret(failure) code` and use `&try` only within the same integer domain. Handle other failures with `&else %err { ... }`. Use `&try(code)` for optional absence or a false guard. See [typed failure](docs/language.md#typed-failure).

In a `?T` producer, use `&try` on a `?U` call to propagate absence. Inspect `tests/suite/lifetime/results/optional.xlls` with `--symbol @scan --json` to check cleanup before and after the unconditional defer.

When checking [address origins](docs/language.md#address-origins), run `make test TEST=lifetime/origins` for both lightweight and external-slot tracking. Distinguish the address of a slot from the pointer loaded from it.

Follow the [explicit memory rules](docs/explicit-memory.md). Start with ordinary explicit code and add annotations that catch concrete mistakes. Check the [ownership plan](docs/compiler/ownership-contracts.md) against the live reference before using proposed forms. Account for each tracked owner on every managed exit with an explicit release or transfer. Register cleanup with `&defer` when appropriate. Check that the selected defers run in the intended order and that a successful move leaves no pending use of its source.

Use `&owned` for ownership. In native code, use `&move %slot[]` to take a live external object into a fresh mutable binding, an owning return or a vacant external destination such as `%dst[] = &move %slot[]`. Keep the initialized range explicit and check `make test TEST=lifetime/ownership` for relocation and cleanup. Pass a whole owner directly to a consuming parameter or assert ownership with `&move ~name`. Use `&owned &ref T` for unconditional consumption through writable caller storage. Run `make test TEST=lifetime/consuming` for transfer timing, reference ABI and borrowed-address checks. A by-value parameter of a fallible function or a fixed external declaration with a [failure sentinel](docs/language.md#external-failure-sentinels) can use `&owned(success)` to delay transfer until success. Test direct ABI calls, rejection cleanup and bootstrap acquisition with `make test TEST=lifetime/sentinels`. Bootstrap can adopt explicitly typed, zero-initialized concrete locals and transfer them with `~next = &move ~owner` into fresh mutable locals. Return a matching local with `&ret &move ~owner` from a concrete `&owned %Type` or `&owned !%Type` producer. Bind the result to fresh storage, using `&try` for the fallible form. Check move validity with the native compiler.

For native [local SSA owners](docs/language.md#local-ssa-owners), use a fresh name and finish manual cleanup with `&disown %handle`. Use mutable owners in bootstrap sources except for [guarded external handles](docs/compiler/bootstrap.md#external-failure-sentinels). Run `make test TEST=lifetime/ssa-owners` for unoptimized IR and deferred uses and `make test TEST=lifetime/ssa-transfer` for consuming parameters, success arms and owning returns.

For explicit trait selection, use `%Key::hash(~slot)`. Run `make test TEST=lifetime/traits/qualified` and compare `--symbol @bound` with `--symbol @main` on `tests/suite/lifetime/traits/qualified/client.xlls`.

For concrete receiver lookup, run `make test TEST=lifetime/traits/concrete`. Inspect `build/xllc inspect tests/suite/lifetime/traits/concrete/client.xlls --symbol @main --json` and compare the public method with `target.implementation.target`.

For domain delegation, name scalar targets explicitly in `&impl`. Only `&const Self` inputs can use the underlying integer. Run `make test TEST=lifetime/traits/delegation` to check the public trait calls and the private adapter targets.

Use an ordinary consuming function for cleanup. Keep the pointer ABI with `&owned &ref T`, then end manual cleanup with `&disown ~value`. Generic forwarding requires no bound. Request an ordinary trait only for operations the body needs. Inspect ordered bounds with `build/xllc inspect tests/suite/lifetime/traits/provider.xlls --symbol @provider --json`.

Declare managed records with `%Name = &struct { field: Type }`.

Use `&typeof(X)` for type substitution or native value discovery. For a bare name shared by a type and an SSA value, rename the value or use a distinct type alias.

Use `<T: &const>` in view headers and forwarding functions. Both stages translate the slice subset. Use native checking to enforce element access. Check `build/xllc inspect tests/suite/generics/views/fixed.xlls --symbol %Read --json` for the protected receiver result. Run `make test TEST=generics/views` to exercise view conversions.

Write `%Name = &alias Type` at module and function scope. For a native integer domain, declare `%Slot = &alias(distinct) i32` at module scope. Convert known values explicitly with `%Slot %word` or `i32 ~slot`. Native `%Opcode = &enum i8 { Trap }` adds typed members. Keep `&enum Opcode { Trap }` for untyped constants.

For direct fixed calls, preserve explicit `zeroext` or `signext` on ordinary `i1`, `i8` and `i16` slots.

Check the [built-in identifier index](docs/builtins.md) before introducing an `&` spelling. When a form changes, update the index, its stage coverage and the matching language reference in the same PR.

If a change affects a command or example in the [XLLC agent skill](skills/xllc/SKILL.md), update it and run the affected example with the rebuilt compiler. Keep compiler contribution instructions here.

## Testing

Run `make test TEST=test-bodies` for [test fallthrough and rejection](docs/language.md#named-test-bodies). Keep cross-domain rejection and implicit success local to the test definition. Helpers inside test guards follow ordinary function rules. Check `make test TEST=test-bodies/records` after changing [test failure sites](docs/compiler/inline-tests.md#failure-record) or shared rejection blocks.

Run `make test TEST=test-helpers` after changing helper scheduling, forwarding or reporting. In `build/xllc test tests/suite/test-helpers/forward.xlls --filter cleanup`, expect exit 1 and follow the original comparison in `@leaf` through `@relay` to the test. Check [helper failures](docs/tooling.md#failures-inside-test-helpers) for the corresponding JSON fields.

Run `make test TEST=test-selection` when changing module selection. Keep `&cfg(test)` local to the selected root and skip inactive `&test` bodies before dependency discovery in both stages.

- Add [fixtures](docs/tooling.md#add-an-ordinary-case) under `tests/suite`. Put the complete program, support files and expected behavior together. Identify the defect being guarded against. Leave libc behavior to its own suite.
- A compiler regression should change only fixture data. Reject test code in Python, validator hooks, command strings containing scripts, generated source fragments and case-specific branches in the runner. Keep language syntax, diagnostic codes, schema knowledge and tool selection in the data or Make.
- For a genuinely missing runner operation, show a second use with an unrelated executable. Keep the runner independent of the checkout. Run `python3 tests/run.py tests/suite/runner --artifacts build/tests` to exercise this boundary.
- List selectors with `make -s test LIST=cases`. Preview with `make -s test TEST=generics/calls/abi PLAN=1`. Run with `make test TEST=generics/calls/abi KEEP=1`. Verify that changing the expected result causes the intended failure, then restore it.
- Treat source directories as read-only. Write to relative paths in the case working directory. Reuse an output for several assertions. Keep dependent commands in one case.
- Run `make test JOBS=3` on Darwin or `make test JOBS=4` on Linux. For [failed CI tests](docs/tooling.md#failed-ci-tests), read `failure.txt` and replay the recorded selector. Review the [coverage boundaries](docs/compiler/testing-plan.md) when replacing old checks.

## Copyright headers

- Start xllc source and fixtures with a copyright header
  `; Copyright (c) 2026 xllc contributors` and
  `; SPDX-License-Identifier: MIT OR Apache-2.0`, in that order.
- Start other checked-in files with the same notices in their own comment syntax.
- Keep a shebang on the first line when present. Preserve the archived license texts verbatim.
