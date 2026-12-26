<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Test suite

The [fixture guide](../tooling.md#shared-tests) defines the format. A contributor adding a compiler case should only need the program, its inputs and its expectations. The [runner](../../tests/run.py) must also work outside this checkout against unrelated programs. The [runner fixtures](../../tests/suite/runner) use ordinary command-line tools.

## Discovery, ownership and prerequisites

Make builds the local compiler and passes paths to the runner. A manifest records explicit command arguments and expected observations. The runner discovers manifests, schedules independent cases, runs commands, compares bytes or JSON and preserves failures. It has no project imports, program generators, validator hooks or compiler-specific assertions. A case may call the Python bootstrap as the program under test.

Keep the test readable from one directory. Reuse an existing source when several commands exercise the same input. Put expensive preparation and its consumers in one case. A separate case must work on its own in a clean directory. Do not write to the checkout or fixtures. Do not embed setup scripts in command arguments.

## Where to add a regression

| Behavior | Examples |
|---|---|
| Parsing, storage, control flow and operands | [Execution](../../tests/suite/language), [diagnostics](../../tests/suite/errors) |
| Generic calls, arrays and integer ABI | [Generics](../../tests/suite/generics), [callbacks](../../tests/suite/callbacks) |
| Ownership, transfers, traits and cleanup | [Lifetime](../../tests/suite/lifetime) |
| Includes, bindings and inspection | [Modules](../../tests/suite/modules), [diamond](../../tests/suite/diamond), [assets](../../tests/suite/assets) |
| CLI, targets, reports and publication | [Driver](../../tests/suite/driver) |
| Native data structures and byte handling | [Library](../../tests/suite/library), [internals](../../tests/suite/internals) |
| Generation parity and independent compilation | [Self-hosting](../../tests/suite/selfhost) |

## Coverage boundaries

The [previous suite](https://github.com/jacogr/xllc/tree/a37130283a5be13e72a49fdf81e29e9eabdad48b/tests) and [original plan](https://github.com/jacogr/xllc/blob/a37130283a5be13e72a49fdf81e29e9eabdad48b/docs/testing-plan.md) are available for comparison. Case counts do not measure equivalent coverage.

- Replaced internal bootstrap function calls and source templates with complete files passed to the public commands. Selected diagnostics pin source byte ranges directly. The old exhaustive spelling, renderer, repeated generation and stress matrices are not all represented.
- The [clean archive rehearsal](../tooling.md#external-binding-rehearsal) checks missing headers, a changed external catalogue, rebuilding, Make freshness and bitcode identity. It does not cover every previous timestamp, tool replacement, interrupted build, symlink or FIFO fault.
- [Release verification](../distribution.md) exercises the installed package separately. [Nightly snapshots](../../tests/suite/nightly) cover publication, recovery and retention decisions. Actual upload rollback and benchmark accounting remain outside the suite.
- The Wasm cases exercise compilation and a failed link plan. A successful Wasm link needs the [external tools](../tooling.md#explicit-targets). The trait context case uses separately compiled modules with the interpreter. Dynamic loading remains outside that case.
- The [libc repository](https://github.com/jacogr/xllc-bindings-libc) owns catalogue completeness. Compiler cases check registration, activation and representative ABI contracts.

Restore a missing behavior with the smallest observable reproduction. For fault injection that genuinely needs a separate tool, describe the defect and assess the tool separately. Do not add a per-test Python escape hatch.

## T6 · Recover compiler coverage

At [dd74914](https://github.com/jacogr/xllc/tree/dd74914/tests), the suite had 674 cases. The [previous 37 diagnostic tables](https://github.com/jacogr/xllc/tree/a371302/tests/fixtures) contained 593 rows and 158 distinct expected codes. Matching complete code tokens against the literal expectations in the replacement manifests identified 62 codes with no explicit check. All 163 affected rows reproduced their expected rejection against the current compiler in a local trial. This measures missing assertions in those tables. It does not measure branch coverage or account for all former procedural checks.

### Restore diagnostic assertions in parallel

| Issue | Fixture directory under `tests/suite/` | Original families and case counts | Cases | Codes |
|---|---|---|---:|---:|
| [T6a · Ownership and cleanup](https://github.com/jacogr/xllc/issues/893) | `lifetime/owner-errors/` | Owned bindings 14, moves 24, parameters 11, slots 23, ordinary and conditional defer 7 | 79 | 27 |
| [T6b · Results and propagation](https://github.com/jacogr/xllc/issues/894) | `lifetime/result-errors/` | Result bindings 23, producers 11, propagation 6, nested propagation 5 | 45 | 17 |
| [T6c · Remaining diagnostics](https://github.com/jacogr/xllc/issues/895) | `errors/contracts/` | Imports 13, mixed providers 3, bytes 8, expansion 6, receivers 5, generic ABI and inspection 4 | 39 | 19 |

Each issue lists the codes by original family. Keep the original case names recognizable. T6b and T6c exercise `unexpected_return_value` in different contexts. Count that code once across the three issues.

Use complete source files with the support files needed to reach the intended diagnostic. Keep expected codes and significant source sites independent of compiler output. For example, an ownership error may need both the rejected use and the earlier move. Assert the exit status and check that failed expansion emits no partial IR. A missing input, crash or unrelated parser failure must fail the case.

### Joint review after T6a–T6c

Wait for all three PRs to merge. Before starting T6d–T6g, record the joint review on [T6h](https://github.com/jacogr/xllc/issues/900).

1. Match the 163 original rows to the new cases and confirm explicit assertions for all 62 codes. Check exact codes so that `invalid_defer_outcome` cannot satisfy `invalid_defer`. Review representative locations and related declarations against the source.
2. Run each selector in isolation and the combined suite in parallel. Change a representative expectation in a scratch copy for each group and confirm the correct case fails.
3. Check that fixture directories are independent, every assertion protects an identifiable defect and the runner is unchanged. Record the platform, LLVM version, worker count and elapsed test time separately from the build.
4. Review the merged CI results. Resolve any regressions and record whether to proceed or adjust the remaining scope.

### Focused follow-up after the review

The four areas can proceed independently after the review. The estimates guide scope. Reuse existing inputs and commands wherever they already demonstrate the behavior.

| Issue | Estimated cases | Evidence to retain |
|---|---:|---|
| [T6d · Ownership contracts and trait visibility](https://github.com/jacogr/xllc/issues/896) | 15–25 | Dormant owning declarations, nested destructor requirements and cross-module witness visibility, including conflicts and legal forwarding |
| [T6e · Inspection and focused expansion](https://github.com/jacogr/xllc/issues/897) | 15–25 | Cleanup events and ordering in `@retry`, alias operations, navigation, deterministic output and function selection beside invalid bodies |
| [T6f · Assets and dependencies](https://github.com/jacogr/xllc/issues/898) | 15–20 | Named and length-only assets, binary payloads, shared storage, dependency order and escaping verified by Make in the case directory |
| [T6g · Driver, ABI and bootstrap boundaries](https://github.com/jacogr/xllc/issues/899) | 15–25 | Failed publication with saved artifacts, output aliases, bootstrap rejection, depth boundaries and independent ABI evidence |
| [T6h · Final coverage review](https://github.com/jacogr/xllc/issues/900) | Review | After T6d–T6g, remove redundant work, reconcile the coverage record and document remaining gaps |

Keep all T6 cases within the [existing fixture format](../tooling.md#add-an-ordinary-case). Leave the Python runner unchanged. For T6h run the full suite, the [clean external rehearsal](../tooling.md#external-binding-rehearsal) and `make verify`. Check Linux and Darwin results on master. Record timing and remaining risks alongside the final review.

Nightly recovery and retention, package corruption, incremental build fault injection, benchmark accounting, dynamic loading and a successful external Wasm link remain separate work. The previous runner's internal registration and scheduling tests can stay retired.

### T6h review at [203181e](https://github.com/jacogr/xllc/tree/203181e/tests)

The suite grew from 674 to 921 cases with no changes to the runner. The [first review](https://github.com/jacogr/xllc/issues/900#issuecomment-8043103340) reconciled all 163 missing rows by family and case. The combined audit confirmed all 62 exact code tokens, the primary source sites and 65 related locations. Changing an expectation in a scratch copy of each diagnostic group failed the selected case.

The remaining 84 cases cover ownership and traits (25), inspection and expansion (25), assets and dependencies (16) and driver, ABI and bootstrap boundaries (18). Repeated commands exercise different private inputs, check freshness after a change or compare preserved outputs. Each case can run independently.

[Linux CI](https://github.com/jacogr/xllc/actions/runs/51651304989) exposed a Darwin-specific assumption in `driver/boundaries/leaf-alias`. [The repair](https://github.com/jacogr/xllc/pull/916) checks that publishing over a directory symlink fails and leaves the source beneath it accessible. A symlink to an unrelated regular file can legitimately be replaced.

On Darwin arm64 with LLVM 22.1.8 and three workers, all 921 cases passed locally in 33.14 s and in the clean external bindings rehearsal in 35.10 s, excluding builds. Both bitcode comparisons passed. [All nine master jobs passed](https://github.com/jacogr/xllc/actions/runs/51652203550), including Darwin arm64, Linux arm64 and Linux x86_64 with the default LLVM and LLVM 23.

The current guide selectors resolve. Historical pilot reports retain their original commands. Exercise external toolchains and build faults separately where their prerequisites can be controlled.

### Nightly recovery after T6h

`make test TEST=nightly` runs the production policy against static inventories. The [publication sequence](../../tests/suite/nightly/workflow/cases.tsv) follows one request from missing CI through public verification, promotion, pointer repair and a verified retry without artifacts. The [maintenance sequence](../../tests/suite/nightly/maintenance/cases.tsv) checks interrupted replacement, restored bytes, private pointer state and cleanup after public readback. Separate cases cover the 14-build retention boundary, ancestry, changed digests and incomplete native results. These cases are separate from the historical T6h count.

[Read-only previews](nightly-recovery.md#standalone-maintenance) check observed tags, the pointer and ancestry. The suite does not dispatch workflows, poll live CI, mutate releases or exercise rollback against GitHub. Verify the matrix, readback and retention on the next ordinary scheduled run.
