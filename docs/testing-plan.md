<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Compiler build and test plan

[Tracking issue #640](https://github.com/jacogr/xllc/issues/640) covers T0–T5. This is the agreed implementation plan. [Tooling](tooling.md) describes the commands available today. Update that reference and [AGENTS.md](../AGENTS.md) as each interface lands.

An ordinary compiler test should take one fixture directory to add. Name the defect the test catches, keep the input readable and put the expected behaviour next to it. Keep Python for orchestration, independent evidence and checks that relate several results. Measure the total maintenance cost across the suite.

The [external bindings plan](extraction.md) records the split. The [libc checks](https://github.com/jacogr/xllc-bindings-libc/blob/63fba4032c8e957dca7db03f38758150ccec2e83/tests/libc_tests.py) own catalogue coverage and host ABI assertions. Keep [registration checks](../tests/checks/bindings.py) and [catalogue dependency checks](../tests/checks/catalogue.py) in the compiler suite and the independent callback probe in [callback tests](../tests/checks/callbacks.py).

## Delivery order

| Issue | Deliverable | After |
|---|---|---|
| [T0a](https://github.com/jacogr/xllc/issues/641) | Add native build `--dep-target` for one escaped Make target | Open |
| [T0b](https://github.com/jacogr/xllc/issues/642) | Build all three generations as one Make unit using the native depfile | T0a |
| [T0c](https://github.com/jacogr/xllc/issues/643) | Run fixpoint checks and benchmarks against the shipping generations | T0b |
| [T0d](https://github.com/jacogr/xllc/issues/644) | Consolidate clean source builds and independent assembly, retire make bootstrap | T0c |
| [T1a](https://github.com/jacogr/xllc/issues/645) | Introduce immutable configuration and isolated group and case contexts | T0d |
| [T1b](https://github.com/jacogr/xllc/issues/646) | Centralize process failures, reproduction commands and retained artifacts | T1a |
| [T1c](https://github.com/jacogr/xllc/issues/647) | Share compiler operations and let selected jobs request Make prerequisites | T1b |
| [T1d](https://github.com/jacogr/xllc/issues/648) | Pilot the context and prerequisite changes on three existing groups | T1c |
| [T1e](https://github.com/jacogr/xllc/issues/649) | Discover fixture groups recursively and enforce one owner per fixture | T1d |
| [T1f](https://github.com/jacogr/xllc/issues/650) | Resolve cases.tsv sources and execution profiles | T1e |
| [T1g](https://github.com/jacogr/xllc/issues/651) | Resolve program arguments, byte streams and filesystem expectations | T1f |
| [T1h](https://github.com/jacogr/xllc/issues/652) | Add partial JSON matching, pointers and collection counts | T1g |
| [T1i](https://github.com/jacogr/xllc/issues/653) | Validate source selections and unordered reference markers | T1h |
| [T1j](https://github.com/jacogr/xllc/issues/654) | Prepare shared programs once and plan Level 2 jobs | T1i |
| [T1k](https://github.com/jacogr/xllc/issues/655) | Pilot declarative migration, legacy adapters and fixture-local validators | T1j |
| [T1l](https://github.com/jacogr/xllc/issues/656) | Run independent jobs in a bounded Level 2 executor | T1k |
| [T1m](https://github.com/jacogr/xllc/issues/657) | Verify CI worker settings and retain failed test artifacts | T1l |
| [T2a](https://github.com/jacogr/xllc/issues/658) | Move remaining static inputs and ordinary execution expectations to fixtures | T1k |
| [T2b](https://github.com/jacogr/xllc/issues/659) | Migrate diagnostic, inspection and driver cases in reviewable batches | T2a |
| [T3a](https://github.com/jacogr/xllc/issues/660) | Expose function-only expand `--function` for focused lowering | T0a |
| [T3b](https://github.com/jacogr/xllc/issues/661) | Expose `output_range` on committed function records in expansion reports | T0a |
| [T3c](https://github.com/jacogr/xllc/issues/662) | Select emitted functions and sections for literal IR expectations | T1k, T3b |
| [T3d](https://github.com/jacogr/xllc/issues/663) | [Retain exact literal counts and Python for structural relationships](https://github.com/jacogr/xllc/issues/663#issuecomment-8023738807) | T3c |
| [T4a](https://github.com/jacogr/xllc/issues/664) | Separate binding inventory data from independent ABI and tool probes | T1k |
| [T4b](https://github.com/jacogr/xllc/issues/665) | Consolidate binding smoke fixtures and remove redundant libc tests | T4a |
| [T5a1](https://github.com/jacogr/xllc/issues/814) | Migrate bootstrap examples and scanner list inputs alongside T2b | T2a, T3c |
| [T5a2](https://github.com/jacogr/xllc/issues/831) | Extract multi-file import and inspection fixtures | T2a, T5a1 |
| [T5a3](https://github.com/jacogr/xllc/issues/832) | Extract ownership, trait and result contract fixtures | T2a, T3c, T5a1 |
| [T5a4](https://github.com/jacogr/xllc/issues/833) | Share repeated preparation and compiler calls | T5a2 and T5a3 pilot reviews |
| [T5a](https://github.com/jacogr/xllc/issues/666) | Finish the runner split and retire unused legacy paths | T1m, T2b, T3d, T4b, T5a1–T5a4 |
| [T5b](https://github.com/jacogr/xllc/issues/667) | Review test maintenance and publish the contributor workflow | T5a |

**Review points**

- After T0b, review the clean build, no-op, query, tool switch, failure and recovery evidence on macOS and Linux before changing reproduction. Accept the cost of rebuilding all generations for a missing intermediate.
- After T1d, compare three existing group migrations against their old invocations and assertions. Check prerequisite selection from a clean tree and reproduce an intentional failure before adding manifest discovery.
- After T1k, review a declarative execution, a driver or rejection group and a hybrid validator. Check coverage, single ownership, retained failures, selection and Python maintenance before concurrency or bulk conversions.
- T1l uses the configured CI Test limits of four workers on Linux and three on Darwin. T1m verifies the rollout and failure artifacts. Review the T5a1 generic pilot before converting further examples. T5b checks the full suite and the contributor experience before closing the track.

T3a and T3b are independent compiler improvements after T0a. Only T3b blocks function-scoped IR matching. T2, T3 runner work and T4 can proceed by subsystem after the T1k review. Keep edits to shared registration and runner interfaces coordinated.

## T0 · One source build

The real Make target is `build/xllc`. Keep the actual commands visible in one recipe. No previous binary seeds a build. Link each bitcode file with the same configured Clang and flags before running the next compiler.

| Translator | Provider | Result |
|---|---|---|
| Python bootstrap | `-I "$BINDINGS_DIR"` | `build/stage-1/xllc.bc` and executable |
| Stage 1 executable | `-I "$BINDINGS_DIR"` | `build/stage-2/xllc.bc` and executable, plus `build/xllc.d` |
| Stage 2 executable | `-I "$BINDINGS_DIR"` | `build/xllc.bc` and shipping executable |

The second translation records the explicit tree and the version asset.

```sh
build/stage-1/xllc build "$XLLC_ROOT" -I "$BINDINGS_DIR" \
    -o build/stage-2/xllc.bc --depfile build/xllc.d --dep-target build/xllc
```

Native `build` accepts one nonempty `--dep-target TARGET` with `--depfile PATH` in either order. The default remains the exact output spelling. Use existing target escaping for one literal Make word. Reject invalid spellings and option combinations. Change only the primary rule's left side. Never open the logical target. Preserve actual output paths, collision checks, transactional publication, input aliases and fallback rules. Python retains its existing depfile option for independent parity tests.

### Freshness and failure

- Make owns one readable `build/settings` record. Include host OS and architecture, checkout, selected root, `BINDINGS_DIR`, LLVM directory, Clang and effective link flags, and resolved interpreter and Clang paths. Keep actual tools, Makefile, bootstrap, root and the version file as prerequisites. Timing and test options do not affect build identity.
- Trust the native graph only when settings match and the expected artifacts exist. A changed configuration, missing or incomplete record, missing graph, absent intermediate or stale version or binding prerequisites forces the whole recipe. Make handles an absent final executable directly. Intermediate aliases can order-depend on the owner. Concurrent target requests within one Make run must execute the recipe once.
- Check version metadata without writing files. Track additions and removals through registered directory and candidate prerequisites. Limit expensive checks to goals that need compiler preparation where practical. Respect mixed goals and GNU Make 3.81. Querying `make -q` must observe stale state without modifying files. Once rebuilding, run all six commands even with equal timestamps. Ordinary file changes invisible to Make's timestamps may still require a clean build.
- Invalidate completion before modifying generations. Link the final executable to a temporary sibling and rename on success. Publish settings atomically last. Clean temporary files on failure. Retry the full chain after interruption, even if a new graph exists or the user restores the input timestamp. Intermediates can be disposable. Preserve the previous executable on a failed final link.
- Compare bootstrap and native active inventories independently in development tests, including escaped paths, symlinks, external includes, the version asset, maintained headers and deletions. Require the native graph to cover all bootstrap inputs. Keep equality for the compiler while both providers agree. Revisit the single graph if these diverge.

### Reproduction and CI

Keep `make verify` a bare comparison of existing stage-2 and final bitcode. Never rebuild a mismatch. `CI / Build / Verify` runs `make STATS=1` then `make verify` on pull requests and master. Master release jobs package optimized executables independently. Keep the fixture suite in CI Test.

Use the three ordinary executables in `native_fixpoint`. Compare compiler text across generations using one explicit binding directory, resolved header paths and ordered sources, bitcode, representative behavior, diagnostics and output preservation. Keep evidence paths distinct by generation. Benchmark the verified final binary with fingerprints and workload evidence local to each benchmark run.

In `native_reproduction`, independently compile stage 1 expansion with external Clang and LLVM passes disabled under equivalent input naming, tool settings and explicit bindings. Demonstrate equivalence before removing redundant generation links. Preserve cross-generation coverage until reviewed. Consolidate clean source-only checks into `native_development`, including no prior binary, one Python translation, all three linked versions, unchanged builds, configuration changes and failed retries. Retire the separate A/B recipe, its record consumers and `make bootstrap` together.

## T1 · Runner contract

### Discovery, ownership and prerequisites

[tests/run.py](../tests/run.py) selects, prepares and dispatches tests. [checks.registered](../tests/checks/__init__.py) composes the domain registrations in selector order. Add a procedural group to its domain alongside checks with the same prerequisites. Keep shared compiler operations, discovery, planning, assertions and reporting in [tests/runner](../tests/runner/). Use the Python standard library.

For another malformed profile or file expectation, add a row to [invalid_profiles.tsv](../tests/checks/invalid_profiles.tsv) or [invalid_io.tsv](../tests/checks/invalid_io.tsv). The first field is the diagnostic pattern. The second is a JSON string containing the entire rejected manifest, including tabs and newlines. Run `make test TEST=runner_discovery` to check the rejection before compiler preparation.

| Owner | Discovery and execution |
|---|---|
| Declarative | Recursively discover `tests/fixtures/**/cases.tsv`. Plan ordinary jobs automatically. |
| Hybrid | A sibling `validate.py` provides `validate(ctx, results)`. Run the cases once, retain their results through validation and schedule the group as one job. Selecting a member explicitly reports and runs the whole group. |
| Procedural | Register domain groups in `tests/checks/`. Keep custom preparation, mutations, independent ABI checks and multi-command procedures here. Declare exceptional prerequisites and parallel safety locally. |

Each manifest has exactly one owner. Preserve existing selectors, order and explicit legacy exceptions such as `borrowing` under `native_expand_calls`. Adapt `diagnostics.tsv` and `execute.tsv` with their original invocation, timeout and stream semantics. They may coexist with each other. Reject mixing either with `cases.tsv`, nested groups, unknown tables, collisions and unclaimed manifests. Never discover groups from support files or expected artifacts. A case dropped or run twice is a migration failure.

Derive names from relative directories, e.g. `native_imports/diamond`. Preserve substring filtering and support `make test TEST=native_imports/diamond/duplicate`. Fail unmatched selectors before any build. Listing and plan inspection must be read-only.

Make exports selected settings and starts the runner. Discover, filter and plan once. Union known prerequisites and request them through one synchronous Make invocation if needed, before workers start. Remove `DRIVER_TESTS` and test-specific Make conditions. Preserve Make/tool selections and avoid passing unusable jobserver descriptors. Never invoke the test target recursively.

- Native driver commands require the local final executable. Ordinary shared builds respect COMPILER. Local stage paths depend on the complete native unit. External compilers use their supplied path.
- Python bootstrap supports build only. A bootstrap-only test must work without linking XLLC. Keep native expansion requirements explicit. Source-loading procedures may request `build/version.txt` independently.
- Preserve compiler-specific stderr, timeouts, machine output and diagnostic validation. Offer reusable expand, compile IR, optimize, execute, compile-to-bitcode, check and inspect operations. Treat fixture-relative strings and explicit paths consistently.

### Manifest and input selection

Use literal tab separators. Split before decoding JSON. Ignore blank lines and whole-line # comments. No inline comments, shell expressions, conditionals, inheritance or sequencing. First occurrence establishes order. Any property registers the case. A single name suffices with external expectations. Reject duplicate standalone registrations, duplicate singular properties, contradictory expectations, orphaned expectations and cases with inputs alone. An explicit `exit 0` is a meaningful smoke test.

```text
calculator/
  cases.tsv
  main.xlls
  arithmetic.xlls
  stdin
  add.stdout
  overflow.stdin
  overflow.stderr
```

```tsv
add	args	["add"]
overflow	args	["add","2147483647","1"]
overflow	exit	1
```

Resolve an explicit fixture-relative `source` first, then shared `main.xlls`, then an individual `<case>.xlls` or named statement/module snippet in `cases.xlls`. Reject ambiguous matches and missing required sources. Compile real files in place for include resolution. Materialize snippets privately, keeping exact compiled bytes. Raw driver invocations can omit source. With a shared main, other source files are helpers unless selected explicitly.

Expectations always use case names. Share inputs only. A case-specific stdin replaces shared `stdin`. No implicit output inheritance or special naming for a single case. Preserve binary fixture bytes across Git checkouts. Apply repository headers using the format's comment syntax where supported, keeping byte-exact samples intact.

### Profiles and assertions

A case has one execution profile. Program is the default. Driver rows select a single compiler invocation. Extra columns in the following examples are tabs.

```tsv
hello
loop	exit	42
loop	exit-o2	42
version	driver	["--version"]
version	exit	0
refs	inspect	["--refs","@lexer.next"]
refs	json-count	/references	2
refs	range-all	/references	@ref	"@lexer.next"
bad	check
bad	error	missing_import	@missing
publish	build	["-o","out.bc","--report","result.json"]
publish	exists	out.bc
publish	document	result.json
publish	json	{"success":true,"diagnostics":[]}
```

Here `hello` needs an external expectation such as `hello.stdout`. The two `ref` markers belong to the fixture sources. Use `driver` for raw CLI behaviour. The `inspect`, `check`, `expand` and `build` presets insert the resolved source before optional arguments. Inspect and check append `--json` last. The standalone `error CODE [selection]` shorthand defaults to the standard expansion rejection report. Preserve one primary, required exit, diagnostic code, location, message, help and stream contracts where applicable. Use explicit JSON checks for several diagnostics.

- Program `args` and optional driver row arguments are JSON arrays of strings. Reject NULs and non-strings. Only replace a leading `{fixtures}/` with the fixture directory. Preserve whitespace, empty arguments and metacharacters. Pass argv directly. Use a fresh cwd per execution.
- Program IR assertions require expansion and compilation. `exit N` requests ordinary execution and `exit-o2 N` requests optimized execution. Request both explicitly to get both. Runtime expectations without a mode imply ordinary exit zero. Feed each requested mode identical fresh inputs and assertions. Driver exit checks apply to the selected command. Reject incompatible modes and profiles.
- Decode inline `stdin`, `stdout`, `stderr`, `file PATH VALUE` and `initial PATH VALUE` as strict UTF-8 JSON strings or arrays of integers 0–255. Reject booleans and floats. Read external `<case>.stdin`, `.stdout` and `.stderr` as bytes. No trimming, interpolation or newline conversion. New executions default to EOF and empty unspecified streams. External and inline definitions at the same level conflict even when empty.
- Compare `<case>.files/` recursively by relative path, allowing extra outputs. `exists PATH` requires a regular file. `absent PATH` forbids any entry. `unchanged PATH` compares with the bytes supplied by `initial`. Reject duplicate or conflicting final assertions, absolute paths, traversal and escapes through symlinks. Defer external initial trees until needed.

### JSON and source locations

Select stdout or one `document PATH` per case. Parse once with unique keys and strict JSON. Preserve XLLC machine command framing, exit/success consistency, empty stderr and diagnostic integrity where required. A JSON comparison replaces raw byte checking of its selected destination. A file document leaves stdout checks intact.

| Row after case name | Assertion |
|---|---|
| `json VALUE` or `<case>.json` | Partial root expectation, mutually exclusive |
| `json POINTER VALUE` | Partial match at a selected node |
| `json-has POINTER`, `json-lacks POINTER` | Present or absent, including explicit null as present |
| `json-has POINTER VALUE`, `json-lacks POINTER VALUE` | Some or no matching array elements |
| `json-count POINTER N [VALUE]` | Exact array length or count of recursively matching elements |

Use [JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901) with strict escaping and array indices. A negative existence check still needs the parent to resolve. A missing collection or wrong type fails every collection check. Use nonnegative decimal counts. Objects constrain listed keys, arrays retain exact length and order, numbers compare numerically, and booleans and null remain distinct. Report the failing pointer and bounded match indices. Keep dynamic timing relationships and cross-document invariants in Python.

| Row after case name | Selection |
|---|---|
| `range POINTER [SOURCE] BYTES` | One range pair or record with a range, optionally asserting the source path |
| `range POINTER @NAME BYTES` | Exact marked occurrence |
| `range-all POINTER BYTES` | All selections in a nonempty collection |
| `range-all POINTER @NAME BYTES` | Exact unordered multiset of marked occurrences |

Resolve reported sources independently of expected paths. Use diagnostic path, paired target_source for target_range, or nearest applicable enclosing source index into sources. Reject unknown origins. Verify half-open integer bounds before slicing original bytes, including zero-width cursors. Check one-based diagnostic lines and byte columns from LF boundaries. Preserve snippet wrapper offsets.

```llvm
    %a = @lexer.next()          ; @mark ref
    %b = add i32 %value, %value ; @mark rhs 2
```

Read annotations from actual trailing comments outside quoted data. Keep source unchanged. Search the code portion of the marked line for the expected nonempty bytes. Select all occurrences unless a one-based occurrence is supplied. Every requested marker must resolve, a singular match must be unique and an unmatched annotation for the requested name fails. Compare file, start and end with multiplicity. Report missing and unexpected sites. Unused names may serve other cases.

Discover expected annotations from fixture inputs independently of the compiler inventory. Scan shared-main fixture sources recursively (.xlls and .ll), excluding expected outputs and artifact trees. Isolate individual sources and materialized snippets. Cache immutable marker data only when requested. A missing reported dependency must never erase its own expectations.

### Shared preparation, jobs and failures

Use immutable configuration and group contexts with lightweight children under `build/tests/<unique-run>/<group>/`. Reject unsafe names, traversal and collisions. Create work lazily. Use absolute tools and immutable env defaults with per-invocation overrides. Never mutate global cwd or environment in parallel jobs.

1. Within each fixture, group selected program cases by resolved source and identical compilation settings. Expand once, request a report for scoped IR, compile IR once and optimize once if requested. No cross-fixture or persistent cache. Distinct materialized snippets remain independent.
2. Keep program artifacts under `programs/<index>/` and writable state under `cases/<name>/run/` and `run-o2/`. Run cases sharing a program sequentially within one job. Each driver invocation is a separate job. A hybrid or procedural group owns its entire job.
3. Run the same plan serially by default. Level 2 uses one bounded thread pool for reviewed independent work with `JOBS` workers. Keep exclusive procedures outside concurrent phases. No nested pools or workers waiting on sibling jobs. Aggregate results in discovery order. Report a shared failure once with blocked dependants. Preserve independent results if optimization or a sibling execution fails.
4. Retain relevant failed inputs, actual command vectors rendered with shell quoting, cwd, stdin, selected safe environment overrides, raw streams outside writable directories, generated files, reports and shared program artifacts. Write `commands.txt` and `failure.txt` on retention. Include selector, TSV line, stage, timeout or signal, bounded first difference and a copyable fresh `make test TEST=...` command with relevant overrides. Never dump inherited secrets. Keep interrupted work where available. Remove successful work after validation unless `KEEP=1`. Only the coordinator cleans shared parents.
5. CI Test uploads retained failures under unique matrix names with short retention. Check coverage and elapsed time in normal CI runs. Defer Level 3, persistent caching, failure.json and an aggregate machine report until evidence warrants them.

## T2–T5 · Adoption and tooling

**T2.** Convert static programs and snippets in subsystem batches, then ordinary diagnostics, inspection and driver assertions. Preserve byte and invocation parity, observable failures, selected compiler and include topology. Review intentional coverage changes separately. Keep specialized procedures until equivalent replacements exist.

**T3.** Native `expand INPUT --function @name` reuses interface resolution and selected lowering. Publish only the selected definition after success. Skip unrelated body lowering while retaining pass-1 constraints. Diagnose unknown, ambiguous and bodyless selections. Generated names can differ from module expansion. The fragment may reference missing globals, types or callees and need not assemble independently. Defer support material and source annotations.

Add only `output_range` to existing detailed function rows. Record the start at commit and derive the exclusive end from header, allocations, prologue and body byte sizes. Preserve authored locations and literal counts. Exclude deferred globals, prototypes and rolled-back definitions. Offsets always refer to expanded IR, including retained build IR. Check independent examples for bounds, ordering and non-overlap. Keep source mappings internal.

```tsv
slots	ir-count	@main/allocations	2	"alloca i32"
slots	ir-absent	@main/body	" = alloca "
slots	ir-contains	*	"define i32 @main("
slots	exit	42
```

Use raw, non-overlapping literal occurrences in the single expanded module. Select `*`, a uniquely named function or its `/header`, `/allocations`, `/prologue` or `/body` section. Derive boundaries from existing sizes and reject missing, ambiguous or invalid ranges even for negative checks. Sections describe emission and can span basic blocks. Literal counts include comments and strings. Keep true instruction checks separate. Assess external `<case>.check` FileCheck files for SSA captures and order only when justified and available. Bound exact counts and exclude extra matches. No optimized IR policy or new pattern language.

**T4.** Use maintained catalogues and independent ABI evidence. Keep controlled audit-tool cases, representative lowering, access, import and link coverage. Remove mirrored inventories, total-count assertions and redundant libc behaviour tests. Avoid a test per binding.

**T5a1.** Start with the [inventory of 33 run_example calls](https://github.com/jacogr/xllc/issues/666#issuecomment-8025094628). The [generic pilot](tooling.md#bootstrap-examples) checks the repeated Python expansion and runs Python-built bitcode. Preserve each remaining example’s builder, binding registrations, streams, timeouts and selector when migrating in batches. Move scanner list inputs and expected byte slices into fixtures while keeping the direct scanner call independent of any compiler build. Record the remaining procedural checks and their reasons on [T5a](https://github.com/jacogr/xllc/issues/666). T2b owns rejection, inspection and driver migrations.

### T5a2–T5a4 · Remaining fixture work

Separate inputs, expectations, preparation and procedural checks within each
group. An existing Python validator can compare related outputs while its
sources and expected values live in fixtures. Judge reuse by whether the next
equivalent case needs only fixture edits. Shared infrastructure can initially
add Python. There is no per-PR line-count target.

T5a2 and T5a3 can proceed independently alongside T2b. Coordinate changes to
shared functions before editing. T2b retains its active rejection tables, CLI
vectors and driver presets. Each selector has one owner.

| Pilot | Move into fixtures | Keep procedural where needed |
|---|---|---|
| T5a2 · `native_inspect` | Root and child sources, stable declaration expectations | Tool-free environment, self-inspection, dependency identities and text/JSON agreement |
| T5a3 · `native_owner_contracts` | Imported API examples, expected codes, spellings and ranges | Provider changes and checking that even a dormant declaration reports the right file and annotation |

Review each pilot before extending its family. Compare submitted bytes, source
relationships, selectors, prerequisites, invocation counts, deadlines and
diagnostic locations. Demonstrate a fixture-only addition and a deliberately
incorrect expectation that fails. Record repeated setup for T5a4.

- T5a2 can then cover imports, selective visibility, opaque declarations and
  usage. Keep relative paths intact and stage mutable trees privately.
- T5a3 can then cover results, witnesses, traits, owned bindings, moves,
  parameters and slots. Retain cleanup ordering and conditional transfer
  evidence. Keep ownership semantics unchanged.

**T5a4 starts after both pilot reviews.** The wider migrations can continue.
Measure repeated work and try one shared preparation pattern with two real
consumers. Reuse existing contexts, operations and program preparation only
within one isolation boundary with identical inputs, tools, modes, flags,
environment, working-directory semantics and bindings. Preserve intentional
repeat expansion, independent reproduction, mutations and failure injection.

Review command traces, elapsed time, selector plans, serial and parallel
results and isolated failure replay before extending reuse. Keep writable
outputs separate. If no safe duplicate exists, record why and stop there.
Avoid global caches and new fixture syntax. Each batch records its remaining
procedural owners and reasons on [T5a](https://github.com/jacogr/xllc/issues/666).

**T5.** Retire unused readers and central lists after migration. Keep remaining Python beside fixtures or in domain modules according to ownership. Compare total maintained Python, meaningful coverage, subprocess counts, wall time and reproduction quality. Demonstrate a new ordinary case requiring only fixture changes. Publish the contributor workflow and record deferred work.
