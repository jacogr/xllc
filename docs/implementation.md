<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Staged implementation plan

This is a proposed sequence for later GitHub issues. No work is assigned here. Stages identify the two compilers. Milestones below describe delivery order within the project. Each milestone should land with its own tests and document any change to the [language contract](language.md).

## Design review

Confirm the [proposed defaults](README.md#review-boundaries), review both [reference modules](examples.md) and agree on the initial toolchain. Pin the tool versions in test records. Keep tests for exact expansion separate from tests of behaviour. Generated names in hand-written IR are illustrative.

## Stage 1 — Python bootstrap

Use standard Python. Separate internal expansion from the [build-only driver](tooling.md#stage-1). Use the prototype to identify regression tests without carrying over the regex grammar. Build the [architecture](architecture.md) in small, testable increments.

| ID | Depends on | Deliverable | Acceptance evidence |
|---|---|---|---|
| B1 | Design review | Single-file source, spans, scanner, raw pass-through and `build` via `llvm-as` | Check byte-for-byte preservation internally, including quoted names, metadata, comments, escaped bytes, multiline LLVM strings and missing final newline. Cover multiline logical statements and nested lists. Build one LLVM-only fixture to bitcode. Report a malformed extended literal at its source location |
| B2 | B1 | Top-level declaration scan, type erasure, named field and signature tables | Preserve ordinary declarations. Lower annotated headers and nested pointer types. Resolve later structs and mutually recursive functions. Reject duplicate field names and incompatible declarations. Handle managed trailing commas |
| B3 | B1, B2 | Function buffering, SSA annotations, mutable declarations, snapshots, direct assignments and instruction materialization | Assemble assignments and nested arithmetic. Show initialization stays in place and allocas follow an explicit entry label. Propagate snapshot types. Check generated-name collisions, undefined slots and invalid untyped declarations |
| B4 | B3 | Structured blocks, scope marks, condition materialization and returns | Execute nested loops, negation, early exits and an elif chain. Promote a local counter with `mem2reg`. Reject orphan arms, invalid loop exits and escaped bindings. Require a terminator after a final unconditional loop |
| B5 | B3 | Typed paths, references, fields, indexing, unpack and parameter prologues | Distinguish pointer rebinding from mutation through a reference. Exercise array-of-pointers versus reference-to-pointer, an SSA pointer store, an explicit index width and nested struct access. Reject bare opaque pointer indexing and missing dereferences. Cover local reinterpretation, top-level opaque refinement, exact nested annotations and named address results |
| B6 | B1, B3 | Characters, zero-terminated literals, slices and `&sizeof` | Verify empty, UTF-8, escaped and embedded-zero lengths, stable generated globals, literal contents containing directive syntax and rejection of multi-byte characters. Test padded struct sizes under explicit 32-bit and 64-bit layouts |
| B7 | B2–B6 | Direct call expansion and result propagation in every agreed context | Exercise forward and nested calls, character widths, named slices, explicit reference arguments, annotated pointer results and discarded non-void results before numbered SSA. Check reference arguments against declared pointer types. Reject unknown targets, wrong arity, void value uses and unsupported ABI shorthand |
| B8 | B4–B7 | Consolidate the shared build-based suite | Build and run both worked examples from XLLC. Check assembly failures, deterministic internal expansion and targeted test selection |

B4, B5 and B6 can be reviewed independently after their prerequisites. Earlier milestones may diagnose unsupported extension sites until the corresponding feature lands. Keep ordinary LLVM working throughout.

### Required regressions

The original Python experiment exposed two failures. Carry these forward as focused tests even though the old syntax has changed.

1. Initialize `~flag: i1 = true` and branch on `&if ~flag {`. The branch must consume a loaded `i1`. Exercise `!~flag` and reevaluation inside a loop too.
2. Return from both arms of a final conditional. The function must assemble without a stray merge block. Add cases with an earlier fallthrough arm in an `&elif` chain, an absent else, and a loop body split between break and continue.

Keep routine [shared tests](tooling.md#shared-tests) small. Add a raw `switch` with an adjacent empty case list and a discarded non-void shorthand call before `%0`. Use selected round trips or optimized execution for structural regressions. Stage 1 negative cases need only a location and basic reason.

## Bootstrap workload

Before translating the compiler, exercise the subset with small XLLC programs that can become Stage 2 support routines.

| Workload | What to establish |
|---|---|
| Slices and growable buffers | Compare length-delimited input, append bytes and numbers, handle an empty slice, growth, allocation failure and size overflow |
| Source scanner | Track byte offsets and line starts, preserve quotes, distinguish comments and identify balanced arguments |
| Symbol tables | Look up names by content, resolve a later declaration, restore lexical scope and avoid stale pointers after growth |
| Driver and file I/O | Read input, report a located error, process `argv`, write expanded text and surface failures |

Use ordinary LLVM declarations and libc where appropriate. Source slices borrow from a buffer kept alive through emission. A linear table is sufficient initially. No standard string type, mandatory allocator or runtime dependency for user programs follows from these choices.

## Stage 2 — native compiler

1. Establish source spans and [actionable diagnostics](tooling.md#diagnostics) with the first native routines. Translate declaration collection, source type lowering and signature lookup. Exercise `inspect` on readable interfaces with an incomplete implementation. Compare rejection reasons across stages and separately check Stage 2 guidance.
2. Translate function expansion, storage resolution, calls, control flow and output. Expose `build`, `check` and `expand` plus JSON reports for `check` and `inspect`. Run the shared positive and negative suite against both implementations. Compare semantics and relevant IR structure when generated names differ.
3. Build the complete Stage 2 source using Stage 1 and a fixed LLVM toolchain and linker. Call this executable **A**. Record source revision, target, tool versions, flags and input order under `build/`.
4. Use A’s `build` to produce bitcode and link **B** with the same tools. Run A and B’s `expand` on that source without Python. Compare the expanded LLVM text emitted by A and B byte for byte. Investigate differences before claiming a stable bootstrap. Binary equality is a separate reproducible-build check because linkers may embed build-specific data.
5. Run the shared suite with B and confirm it can produce a working compiler again. The release compiler must run without the Python bootstrap. Retain the bootstrap and its fixtures for future rebuilds.

## First extension after the initial subset

Add `&include "relative/path.xlls"` when the Stage 2 source first warrants splitting. Resolve source composition before declaration collection so every file contributes to the same module. Preserve origin spans and deterministic ordering. Decide path roots, duplicate treatment, cycle errors and include-chain diagnostics then. Add support to Stage 1 before Stage 2 sources depend on it. Until then use one source module.

## Deferred decisions

- Defer `&alignof`, `&offsetof`, value-based size queries, language-level test discovery and native linking in the compiler driver.

- Revisit `&defer` with explicit scope exits and cleanup ordering. Ownership transfer, borrowing and lifetime checks need their own semantics. `&ref` currently makes no such promises.
- Revisit `&for`, `&switch` and short-circuit conditions against real scanner or dispatch code. Use `&while true` for unconditional loops. Leave implicit dereferencing, slice ranges and bounds checks out of the initial subset.
- Keep byte-prefix literals, interpolation, user macros, general infix expressions and inference out until workloads justify them. String manipulation belongs in XLLC libraries initially.
- Keep indirect, variadic and special-ABI calls in LLVM. Modules, separate compilation, direct bitcode emission and LLVM parser modifications are outside the bootstrap.
