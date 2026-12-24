<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Repository workflow

- Use `master` as the default branch and the base for pull requests.
- Use Conventional Commits for every commit subject and pull request title. Use `type: description` or `type(scope): description`, for example `docs: define repository workflow`.
- After the initial commit, make all changes on a separate branch and submit them through a pull request. Never push directly to `master`.
- Work only in your assigned folders. Use the assigned checkout as your working repository; do not substitute a temporary checkout or an unassigned worktree. Keep build output, scratch files, logs, and current delivery records in that checkout's `build/` directory.

## Use inspect first

Start with the [local compiler](docs/tooling.md) for questions about XLLC source. Run `make build` if it is missing or stale. For a separately built compiler, run `make build/version.txt` before inspecting the compiler root. Run `git submodule update --init --recursive` for the pinned libc catalogue. Maintain the headers and ABI tests in [xllc-bindings-libc](https://github.com/jacogr/xllc-bindings-libc). Update the gitlink only after verifying the library revision. Run `make test TEST=native_binding_metadata` for marker placement. Both stages require explicit registrations for angle imports. Compiler callers use explicit brace imports. Use `export BINDINGS_DIR="/absolute/path to headers"` before `make build` to select the same explicit tree for all three translations. The default is `vendor/ll-libc/bindings`. Keep the same setting for tests, benchmarks and inspection. Run `sh tools/rehearse-bindings.sh build/rehearsal 3` from the repository root for the [external rehearsal](docs/tooling.md#external-binding-rehearsal) at HEAD. Use a fresh destination. This runs the full suite once. Run `make verify` to compare the existing stage-2 and final bitcode. Check incremental behavior and clean relocation with `make test TEST=native_development`. Run `make test TEST=native_fixpoint` and `make test TEST=native_reproduction` with the same `BINDINGS_DIR`. Compare `bindings.headers` in the two records under `build/fixpoint/` and `build/reproduction/` for the required keys and actual paths. Use the relevant module root so the compiler sees the same dependencies as the build.

- Run `build/xllc inspect tests/native/callable_types.xlls --target=wasm32-unknown-unknown --report build/wasm-profile.json --json` to inspect the Wasm source graph and selected profile. Use `make test TEST=native_target` for guard parity, provider selection and output restrictions. Keep compiler host operations separate from source selection.
- Use angle brackets for logical keys in both stages. A file marked `&binding web <web/dom>` supplies `&import <web/dom> { @dom_text }`. Preserve key bytes, including case. Use quotes for physical source paths. Run `make test TEST=native_web_bindings` for cross-stage lookup, collision diagnostics and inspection.
- For Python `build`, repeat `-I PATH` for files or directories. After `make build/version.txt`, run `python3 bootstrap/xllc.py build src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" -o build/a.bc --depfile build/a.d`. Check discovery with `make test TEST=bootstrap_bindings`.
- An active native `&include` of a marked binding registers its key for the whole module. Select names with a local `&import`. Run `make test TEST=native_binding_includes` for discovery, guards, visibility and CLI overlap.
- Repeat `-I PATH` on native module commands and standalone binding inspection for individual files and recursive trees. Run `make test TEST=native_binding_directories` and `make test TEST=bootstrap_bindings` for discovery order, Make dependencies and parity. Check the selected source with `build/xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --symbol @cli.run --json`. Distinct providers for the same key conflict. Coalesce repeated paths by canonical identity. Keep prefix scans out of the source inventory and resolve a marker before using its file ID. Run `make test TEST=native_binding_files`, `make test TEST=native_binding_includes` and `make test TEST=native_inspect_bindings` for registration changes.
- Run `make test TEST=native_installed_bindings` for the [relocated consumer](docs/bindings.md#registering-application-headers). It shares the [package smoke test](tools/verify_package.py) with the native builds and nightly downloads, then checks both registration methods with a local archive. Run `make test TEST=native_package` for archive integrity and offline publication recovery.
- Use `build/xllc inspect --bindings -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --json` for ordered keys, canonical origins, ecosystems and marker ranges. With no flags the inventory is empty. Retrieve exact bytes with `build/xllc inspect --bindings stdio.h -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --source` and apply byte ranges before decoding. Use `--key=KEY` for literal option-shaped keys such as `--key=--stats`. Use module inspection for marked includes. Run `make test TEST=native_inspect_bindings` for inventory changes.
- Use `build/xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --json` for declarations, signatures, types, source locations and direct dependency `edges`.
- To locate committed definitions in a full expansion, run `build/xllc expand src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" -o build/module.ll --report build/module.json`. Slice the bytes of `build/module.ll` with each function’s half-open `output_range`.
- Use `build/xllc expand src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --function @cli.expand` to examine one lowered definition. Pass `-o build/cli-expand.ll` for file output. The fragment omits supporting definitions and can use different generated names. Run `make test TEST=native_expand_function` for selection and publication changes.
- Use `build/xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --symbol @edits.incoming --json` to investigate one function. Check scoped locals, outgoing calls and cleanup order. Match each defer’s `filter` against the exit `outcome`. One return range can have separate success and failure paths referencing the same registration IDs. Verify actual execution with a focused test when changing cleanup.
- Use `build/xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --symbol %Buffer --json` for fields, associated operations and helpers. Check `eligible` and `reason` in the relevant root before relying on receiver syntax. Inspect specialized signatures for generic aliases.
- Use `build/xllc inspect tests/native/callable_types.xlls --symbol %Visit --json` to inspect nested function types. Follow `target.element` and each parameter's `type` for the result, access modes and variadic tail. Check the original ranges before editing. Use `build/xllc check tests/native/callback_contracts.xlls --json` for known address validation. Only explicit borrows promise live storage for callback substitution. Run `build/xllc inspect tests/native/callback_calls.xlls --symbol @main --json` to distinguish indirect sites from direct and receiver calls. Use explicit LLVM for opaque or variadic targets.
- Use `build/xllc inspect tests/native/callback_inference.xlls --symbol %Compare --json` to locate the alias binder. Compare `%Words` and `@invoke` for specialization and forwarding. Run `make test TEST=native_callback_inference` to check layout ownership and conflict locations.
- Run `build/xllc inspect tests/native/callback_paths.xlls --symbol @indexed --json` to distinguish a complete indirect path from the direct calls in its index and arguments. Run `make test TEST=native_callback_paths` to check target capture order.
- Use `build/xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --usage --json` for resolved cross-file uses and their origins. Check `behavior` for dependencies supplied by empty imports. Review `suggestions` relative to the requesting file and preserve intentional re-exports. Omit `--json` for text. An absent use alone does not establish that a dependency can be removed.
- For shared opaque types, use `--refs %FILE` for all explicit sites and `--usage` to identify which provider supplied each cross-file spelling. Qualify the query as `--refs io::%FILE` to navigate to a particular namespace’s declaration.
- Use `build/xllc inspect src/xllc.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --refs @cli.usage --json` for references including repeated and same-file calls. Substitute the target function, type, alias, constant or enum member. Quote names containing `&`.
- Use `rg` for text searches, implementation details and cross-checks.

For a native build whose Make target differs from `-o`, pair `--depfile PATH` with `--dep-target TARGET`. Pass the literal target as one argument and let the driver escape it. Run `make test TEST=native_depfile` for rule and publication changes and `make test TEST=native_link` for overlapping asset and link inputs. Keep the ordered Make prerequisites independent of canonical link reports and repeated linker arguments. The Python bootstrap uses the output path as its target.

When a change affects how agents use the compiler, update these instructions and [tooling documentation](docs/tooling.md) in the same pull request. Run changed examples against the rebuilt compiler.

When inspection cannot answer a relevant question or gives a misleading answer, continue with a fallback. Agents have standing permission to log reproducible `inspect` gaps directly in this repository without asking the user first. Search existing GitHub issues before filing. Add new evidence to a matching issue or open a focused issue with the question, exact command, expected and observed results, fallback and a verification case. When fixing the gap, repeat the original query and check the answer against the source.

## Language changes

Write `&"hello"` or `&s"hello"` for a slice and `&z"hello"` for a terminated pointer. A pointer destination cannot convert a slice. Use `&embed z"file"` for a terminated file pointer. Check generated source and the [installed example](docs/getting-started.md) when changing byte syntax.

Use `&operand(value)` to emit a complete LLVM type and value inside a native instruction. For a nested instruction, write the result type explicitly, as in `store i32 &(mul i32 %a, %b), ptr %out`. Run `make test TEST=native_materialized_operands` for placement and evaluation order.

Declare managed records with `%Name = &struct { field: Type }`. Run `make test TEST=native_types` for layouts and `make test TEST=native_expand_fields` for field access.

Use `&typeof(X)` for type substitution or native value discovery. For a bare name shared by a type and an SSA value, rename the value or use a distinct type alias. Run `make test TEST=native_local_queries` and `make test TEST=native_type_substitution` when changing input resolution.

Write `%Name = &alias Type` at module and function scope. Run `make test TEST=native_local_aliases` for lexical scope, shadowing and SSA name reuse.

Check the [built-in identifier index](docs/builtins.md) before introducing an `&` spelling. When a form changes, update the index, its stage coverage and the matching language reference in the same PR.

## Testing

Follow the [T0–T5 build and test plan](docs/testing-plan.md) for migration work. Keep the current runner conventions until the replacement for that group lands. Give each fixture one owner and preserve focused selectors throughout migration.

- Identify the defect in XLLC or its tooling that each test would catch. Use representative calls to check lowering, access permissions and linking. Leave libc behavior to its own suite.
- Run `make test TEST=string_set` for ordered string storage and `make test TEST=generic_reserve` for the shared array header. Keep borrowed key bytes immutable and destroy the set before its backing arena.
- Use independent ABI evidence for reviewed bindings. Keep tool behavior tests on controlled inputs so ordinary catalogue additions need no test changes.
- Keep subsystem tests in focused modules as those areas change. Register groups in `tests/run.py` and preserve their names, ordering and `TEST` filtering. Declare prerequisites beside the check in `registered()`. Use `native=True` for local driver commands, `shared=True` for selected builds and `assets=` for independent generated inputs. Confirm selection with `make -s test TEST=plain PLAN=1` or list names with `make -s test LIST=1`.
- Opt a Python group into project headers with `bindings=True`. In a declarative fixture add one tab-separated `bindings` row for each case that needs them. Use `Operations` for standard compiler commands or unpack `binding_args()` from `runner.operations` on the specific legacy compiler call. Keep raw driver vectors and isolated provider tests explicit. Run `make test TEST=runner_jobs` for mixed selections and replay.
- Local tests default to one worker. Use `make test JOBS=3` on Darwin or `make test JOBS=4` on Linux for CI concurrency. Use `barrier=True` for process-wide mutations and nested scheduler tests. Review writable paths, child environments and outputs before using `parallel=True` for concurrent workers. Reserve `isolated=True` for workers also reviewed for early overlap with serial checks. Run `make test TEST=runner_schedule` when changing scheduling.
- Run `make test TEST=native_development JOBS=2` for the isolated source builds. Keep edits under each job’s private tree and use the runner environment snapshot for child processes.
- Use `make test TEST=runner/shared JOBS=3 XLLC_TEST_TIMING=1` for the [CI timing summary](docs/tooling.md#preparation-and-replay). Compare scheduled units and exclusive time before changing worker eligibility.
- For a failed master test, check the [three-day failure artifact](docs/tooling.md#failed-ci-tests) for that platform. Start with the group’s `failure.txt` and replay its Make command from the checkout. Use the job log if preparation failed before a group ran.
- Run `make test TEST=native_resolve KEEP=1` or `make test TEST=native_include KEEP=1` for [private module fixtures](docs/tooling.md#preparation-and-replay). Resolve generated inputs relative to the case working directory and keep bootstrap checks independent of process-wide state.
- Use `make -s test LIST=cases` for qualified fixture selectors. Declare legacy table ownership with `legacy(check)` beside registration. Keep custom preparation in `tests/checks/`. For cross-case assertions add a sibling `validate.py` and inspect the supplied results without rerunning commands. Keep each table under one owner and run `make test TEST=runner_discovery` when changing discovery.
- For a declarative fixture, put literal tab-separated rows in `tests/fixtures/<group>/cases.tsv`. Follow the [profile examples](docs/tooling.md#shared-tests) and run a single member with `make test TEST=runner/shared/other`. The table owns registration and requests the native driver automatically.
- Use [byte and file expectations](docs/tooling.md#byte-and-file-expectations) for declarative runtime checks. Keep raw samples byte-exact. Run `make test TEST=runner/io` for shared input, case overrides and independent ordinary and optimized outputs.
- Use [JSON expectations](docs/tooling.md#json-expectations) for partial object matches, exact arrays and counts over one document. Keep cross-document relationships in Python. Run `make test TEST=runner_documents` when changing pointer or matching semantics.
- Use [literal IR expectations](docs/tooling.md#literal-ir-expectations) for byte matches on a program, definition or emission section. Keep ordering checks in the validator and reuse the expanded bytes. Run `make test TEST=native_expand_paths/traversal` for the pilot and `make test TEST=runner_jobs` for shared preparation.
- Use [source range expectations](docs/tooling.md#source-range-expectations) for reported locations and trailing `; @mark NAME` comments to check exact reference sites. Run `make test TEST=runner_ranges` when changing byte bounds, source resolution or marker discovery.
- Keep [shared program preparation](docs/tooling.md#preparation-and-replay) local to selected members of one group. Put writable outputs under the case and mode. Run `make test TEST=runner_jobs` when changing task planning, stage dependencies or failure reporting.

## Copyright headers

- Start xllc source and fixtures with a copyright header
  `; Copyright (c) 2026 xllc contributors` and
  `; SPDX-License-Identifier: MIT OR Apache-2.0`, in that order.
- Start other checked-in files with the same notices in their own comment syntax.
- Keep a shebang on the first line when present. Preserve the archived license texts verbatim.
