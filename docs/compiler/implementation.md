<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Staged implementation plan

This milestone history records the original scope of each increment. For current work see the [build and test plan](testing-plan.md). For shipped behaviour see the [language](../language.md) and [commands](../tooling.md#stage-2).

Stages identify the two compilers. Each milestone includes focused tests and follows the [function and branch comment requirements](architecture.md#code-comments). Record the LLVM tools used when reporting results.

## Stage 1 — Python bootstrap

The [bootstrap contract](bootstrap.md) defines the scope of these eleven increments. Use a single standard-library Python translator and the [build-only interface](../tooling.md#stage-1). B8 integrates the original subset. B9 through B11 extend it for the first native workload. The two native builds are a later gate.

| ID | Depends on | Deliverable | Acceptance evidence |
|---|---|---|---|
| [B1](https://github.com/jacogr/xllc/issues/2) | — | Bootstrap driver and build infrastructure | Build one native LLVM fixture and run it through the minimal test harness. |
| [B2](https://github.com/jacogr/xllc/issues/3) | B1 | Source scanning and declaration indexing | Keep declaration, header and body spans. Exercise balanced multiline input and raw gaps. |
| [B3](https://github.com/jacogr/xllc/issues/4) | B2 | Types and function headers | Lower annotated signatures and named fields, including forward references. |
| [B4](https://github.com/jacogr/xllc/issues/5) | B3 | Variables and materialization | Buffer functions, hoist slots and evaluate initializers and nested instructions once. |
| [B5](https://github.com/jacogr/xllc/issues/6) | B4 | Storage access and references | Exercise aliasing, indexing, SSA field reads and the difference between pointer and array views. |
| [B6](https://github.com/jacogr/xllc/issues/7) | B4 | Structured control flow | Run loops and conditionals without double terminators or empty final merge blocks. |
| [B7](https://github.com/jacogr/xllc/issues/8) | B4 | Literals and allocation size | Check byte lengths, slice backing and LLVM-computed allocation size. |
| [B8](https://github.com/jacogr/xllc/issues/9) | B5, B6, B7 | Shorthand calls and integration | Build and execute the scanner and buffer examples with expected results 2 and 42. |
| [B9](https://github.com/jacogr/xllc/issues/19) | B8 | [Boolean propagation](../language.md#boolean-propagation) | Exercise both outcomes, negation and a side effect proving single evaluation. |
| [B10](https://github.com/jacogr/xllc/issues/20) | B8 | [Source inclusion](../language.md#source-inclusion) | Build a diamond with a cycle, relative aliases, cross-file forward references and a final comment without a newline. Check missing-file failure. |
| [B11](https://github.com/jacogr/xllc/issues/25) | B10 | [Compile-time constants and enums](../language.md#compile-time-constants) | Exercise qualified names, cross-file forward uses, numbering, character and boolean literals, array bounds and untouched comments and strings. |

B3 records parameter modes. B4 emits mutable copies and B5 binds references and extracts named fields. B5, B6 and B7 share B4's operand machinery but can be tested independently. Keep the test runner small and use valid inputs throughout.

### Required regressions

The original Python experiment exposed two failures. Carry these forward as focused tests even though the old syntax has changed.

1. Initialize `~flag: i1 = true` and branch on `&if ~flag {`. The branch must consume a loaded `i1`. Exercise `!~flag` and reevaluation inside a loop too.
2. Return from both arms of a final conditional. The function must assemble without a stray merge block. Add cases with an earlier fallthrough arm in an `&else &if` chain, an absent else, and a loop body split between break and continue.

Keep routine [shared tests](../tooling.md#shared-tests) small. Test a discarded non-void shorthand result before `%0`. Reserve the raw `switch` with an adjacent empty case list, invalid-program rejection and detailed diagnostics for native coverage. Use selected round trips or optimized execution for structural regressions.

## Bootstrap workload

Before translating the compiler, exercise the subset with small XLLC programs that can become Stage 2 support routines.

| Workload | What to establish |
|---|---|
| Slices and growable buffers | Compare length-delimited input, append bytes and numbers, handle an empty slice, growth, allocation failure and size overflow |
| Source scanner | Track byte offsets and line starts, preserve quotes, distinguish comments and identify balanced arguments |
| Symbol tables | Look up names by content, resolve a later declaration, restore lexical scope and avoid stale pointers after growth |
| Driver and file I/O | Read input, report a located error, process `argv`, write expanded text and surface failures |

Use ordinary LLVM declarations and libc where appropriate. Source slices borrow from a buffer kept alive through emission. Use the [shared lookup index](inspect.md#shared-lookup-index) for paths, module names and constants. Keep small local tables linear. No standard string type, mandatory allocator or runtime dependency for user programs follows from these choices.

## Stage 2 — native compiler

Start with the [native inspection plan](inspect.md). Deliver both text and JSON inspection before expanding function bodies.

1. Establish source spans and [actionable diagnostics](../tooling.md#diagnostics) with the first native routines. Translate declaration collection, source type lowering and signature lookup. Exercise `inspect` on readable interfaces with an incomplete implementation. Check Stage 2 rejection reasons and guidance against the language specification.
2. Translate function expansion, storage resolution, calls, control flow and output. Expose `build`, `check` and `expand` plus JSON reports for `check`. Run shared valid inputs through both implementations and negative language cases through Stage 2. Compare behaviour across implementations. Python output need not match native IR text.
3. Build the complete Stage 2 source using Stage 1 and a fixed LLVM toolchain and linker. Call this executable **intermediate A**. Apply the [bootstrap contract](bootstrap.md#bootstrap-intermediate-and-final). Record source revision, target, tool versions, flags and input order under `build/`.
4. Use A’s `build` to produce bitcode and link **stage 2 (B)** with the same tools. Run A and B’s `expand` on that source without Python. Compare the expanded LLVM text emitted by A and B byte for byte. Investigate differences before claiming a stable bootstrap. Binary equality is a separate reproducible-build check because linkers may embed build-specific data.
5. Use B to build the shipping compiler and run the native suite with it. The release compiler must run without the Python bootstrap. Retain the bootstrap and its fixtures for future rebuilds.

## Expansion after inspect

Start E1 after [I13](https://github.com/jacogr/xllc/issues/38). Each subsequent issue depends on the preceding one. Use the resolved [inspection index](inspect.md) and shared scanner for `build/xllc expand input.xlls`. Until a feature lands, diagnose unsupported extensions and leave existing output files intact.

| ID | Deliverable | Focused evidence |
|---|---|---|
| [E1](https://github.com/jacogr/xllc/issues/59) | Command and source traversal | Preserve ordinary LLVM byte for byte, including final newline state. Check stdout and `-o`. |
| [E2](https://github.com/jacogr/xllc/issues/60) | Module lowering | Compose includes, substitute symbolic literals and lower named types and external signatures. |
| [E3](https://github.com/jacogr/xllc/issues/61) | Function emission | Exercise entry labels, ordered output sections, generated name collisions and isolation after failure. |
| [E4](https://github.com/jacogr/xllc/issues/62) | Bindings and scopes | Track SSA annotations, mutable parameter copies, references and SSA field selections. |
| [E5](https://github.com/jacogr/xllc/issues/63) | Scalar storage | Hoist allocations while preserving initializer execution sites. Check loads, stores and addresses. Diagnose mixed native branches when region safety cannot yet be established. |
| [E6](https://github.com/jacogr/xllc/issues/64) | Operand rewriting | Exercise [native operand policies](../language.md#native-llvm-compatibility), nested instructions and single evaluation. |
| [E7](https://github.com/jacogr/xllc/issues/65) | Pointers and arrays | Exercise explicit dereferences, fixed arrays, views and index widths. |
| [E8](https://github.com/jacogr/xllc/issues/66) | Fields and local references | Resolve nested paths, field ordinals, snapshots and explicit reinterpretation. Add [string-list facts](../tooling.md#structured-diagnostic-data) for available fields. |
| [E9](https://github.com/jacogr/xllc/issues/67) | Calls and returns | Use collected signatures, check argument evaluation order and retain result annotations. Exercise discarded calls. |
| [E10](https://github.com/jacogr/xllc/issues/68) | Conditionals | Exercise negated conditions, chained arms, native labels, multiline `switch` and [native region checks](architecture.md#native-branch-regions) in both directions. |
| [E11](https://github.com/jacogr/xllc/issues/69) | Loops and propagation | Exercise loop-local native switch dispatch, rejected jumps across loop boundaries, nested break and continue targets and early `&try` returns. |
| [E12](https://github.com/jacogr/xllc/issues/70) | Literals and allocation size | Check bytes, strings, slices, managed globals and LLVM-computed sizes. |
| [E13](https://github.com/jacogr/xllc/issues/71) | Integration | Expand the compiler, assemble and link externally, then compare expanded compiler IR across native generations. |

Discard failed function output and any associated literal globals. Retain diagnostics and resume at the next indexed function when safe. Withhold output on failure. Preserve source origins through reordering. Use [mapped output sections](architecture.md#mapped-output-sections) and check exact and generated origins after hoisting.

Reuse applicable bootstrap fixtures through the existing runner. Assemble native expansion externally and compare execution results. Check structural properties and actionable failures where execution alone is insufficient.

E13 introduced independent compilation of the expanded compiler. The reproduction harness now feeds the expansion directly to Clang.

## Verification and self-hosting

Share module preparation and emission across `expand`, `check` and `build`. Keep LLVM integration at the external tool boundary. For optimized execution tests set the intended target layout before layout-dependent passes run. In I7 the LLVM 16 source fixture failed under standalone `opt -O2` with a 20-byte `%Span` stride instead of the host’s 24 bytes. Use the target toolchain’s layout and avoid hardcoded host sizes.

| ID | Deliverable |
|---|---|
| V1a | [Synchronous execution](https://github.com/jacogr/xllc/issues/128) with captured stderr and structured failures, independent of E13. |
| V1b | [Host roots and assembler integration](https://github.com/jacogr/xllc/issues/131) after E13 and V1a. |
| V2 | Verify with `check`. Map located assembler diagnostics where possible and label unmapped generated IR. |
| V3 | Render `check --json` with the same errors and exit status. |
| V4 | Produce verified bitcode with `build` and protect existing output on failure. |
| S1 | Build intermediate A with Python and B with A through `make build`. |
| S2 | Compare native expansions, test B and verify another rebuild. |
| S3 | Use the native compiler for ordinary development and retain the Python bootstrap. |

## Extension plan for review

The G track extends the build-only Python bootstrap. [Language and ABI design](extensions.md) and [ownership](ownership.md) describe the full native destination. B1–B11 already build the current compiler. The E, V and S milestones keep their existing scope. Use isolated bootstrap fixtures until the native emitter can expand the same source. Migrate live compiler code only after S2 and the corresponding adoption gate. Keep the existing Make targets and focused test harness.

Use the [native delivery and adoption index](native-plan.md) for issues, dependencies and measurement points. The [driver](../driver.md), [inputs](../inputs.md) and [query rules](queries.md) extend the baseline in stages.

**R5 retained the scanner. [G11](bootstrap.md#g11-ordinary-lexical-cleanup) shipped. [R7](r7-pilot.md) retained one explicit cleanup. [MS4](ownership.md#explicit-cleanup) and [MS5](ms5.md) supersede G12.** The [G4 decision](https://github.com/jacogr/xllc/issues/102#issuecomment-7890883188) retained typed output inference. The [G6 decision](https://github.com/jacogr/xllc/issues/104#issuecomment-7891285385) retained shared headers and aliases for compatible policies. The [G9 pilot](g9-pilot.md) demonstrated identical IR across append spellings and same-source compiler parity. The [review](https://github.com/jacogr/xllc/issues/107#issuecomment-7891971349) retained G1–G9. The optional Python depfile in F3 is build integration.

### 1. Translate the computational subset

| Increment | Change | Focused evidence |
|---|---|---|
| [G1](https://github.com/jacogr/xllc/issues/99) | Reuse immutable recursive managed types without changing syntax | Compare expansion of the same compiler root before and after. Preserve native wrappers, views, fixed arrays and pointer layers. |
| [G2](https://github.com/jacogr/xllc/issues/100) | Declare generics, lower explicit calls and append uniform size/alignment pairs | Check a padded struct against the intended target layout, explicit arity and unused pairs. |
| [G3](https://github.com/jacogr/xllc/issues/101) | Infer from typed arguments and forward layouts | Check opaque then informative arguments, swapped variables, pointer results and one evaluation of an indexed address. |
| [G4](https://github.com/jacogr/xllc/issues/102) | Pilot typed arena creation and array growth with existing boolean status and output slots | Compare behaviour and implementation cost against both raw helpers. Record the review evidence below. |

The two alternatives below use the existing boolean convention. Keep the pilot in fixtures and use distinct helper names when the raw functions share a module.

```llvm
; Current allocation and failure check, shown as a design fragment.
~arg/expected = @arena.alloc(~parser/arena, 1, &sizeof(%Type))
&try icmp ne ptr ~arg/expected, null

; Alternative with &ref ptr(T) as the final output parameter.
&try @arena.create(~parser/arena, &addr(~arg/expected))

; Infer the stride from the address of the typed data pointer.
&try @array.reserve_typed(&addr(~bindings/data), &addr(~bindings/cap), ~bindings/len, 1)
```

Keep a raw allocator behind the typed wrapper. The [current arena](../../vendor/xllc-lib/lib/memory/arena.xlls) supports alignment up to eight bytes. It must honor the requested alignment or reject the request before publishing a result. Test zero stride and unsupported alignment for growth as well as allocation. The realloc-based growth helper cannot promise arbitrary alignment. Reject unsupported requests before changing the old pointer or capacity. Include no full expression checker, alias analysis or implementation-body ABI inference in this group.

### G4 review point

The [allocation pilot](g4-pilot.md) found identical typed explicit and inferred IR. Retain raw helpers for independent slots and variable counts. The [collection pilot](g6-pilot.md) reduced four source arguments to two at the cost of a wrapper call and 101 net Python lines for G5–G6. Neither pilot justifies new cleanup omissions or production migration before native parity.

### Translation after review

| Increment | Change | Focused evidence and fallback |
|---|---|---|
| [G5](https://github.com/jacogr/xllc/issues/103) | Fixed-layout generic collections and substituted field types | Infer from an empty collection, access pointer elements and call an erased helper. Concrete headers remain usable. |
| [G6](https://github.com/jacogr/xllc/issues/104) | Transparent aliases, including parameterized aliases | Test nested substitution, forward references and cycles. Expanded type spellings still work. |
| [G7](https://github.com/jacogr/xllc/issues/105) | Index, copy and allocate erased objects using G2 layouts | Exercise signed offsets, overlap, over-aligned locals and loop initialization. Native byte operations remain available. |
| [G8](https://github.com/jacogr/xllc/issues/106) | Convention-based receivers on known signatures | Resolve an alias and a side-effecting path once. Retain direct calls for unrelated namespaces. |
| [G9](https://github.com/jacogr/xllc/issues/107) | Infer new locals and match immediate destinations | Exercise field storage, annotated SSA and generic pointer returns. Require annotations for unknown instruction results. |
| [G10](https://github.com/jacogr/xllc/issues/108) | Fallible results and value-producing `&try` | Check successful false, failure, loops and a preserved destination. Keep explicit boolean outputs available. |

### 2. Lexical cleanup and reference contracts

Follow the [G11 bootstrap contract](bootstrap.md#g11-ordinary-lexical-cleanup). No M issue depends on wider cleanup adoption.

| Increment | Python treatment | Check |
|---|---|---|
| [G11](https://github.com/jacogr/xllc/issues/109) after [M2a](https://github.com/jacogr/xllc/issues/306) | Emit ordinary direct and receiver `&defer` calls at structured exits | [R7](r7-pilot.md) verified observable cleanup inside A and B. |
| [Read-only bootstrap support](https://github.com/jacogr/xllc/issues/335) | Preserve reference passing and pointer shapes | Pilot existing read-only inputs in [R6](https://github.com/jacogr/xllc/issues/202). |
| [MS4](ownership.md#explicit-cleanup) and [MS5](ms5.md) | Schedule explicit cleanup for supported locals and test whole-owner moves separately | Compare destruction traces as well as stage 2 and final bitcode. |

### 3. Evaluate separately and complete native semantics

No Python issue is scheduled for these features. Reconsider them only if compiler sources need them. Keep ordinary native language validation, source-preserving inspection, mapped lowering and actionable diagnostics in Stage 2.

| Candidate | Existing alternative or native acceptance |
|---|---|
| Optional results and condition bindings | Keep lookup sentinels, EOF tokens and explicit output slots. Separate absence, successful false and failure in native tests. |
| Indirect generic by-value parameters and returns | Use address-based helpers and annotated pointer returns first. Test snapshot order and aliasing across growth before adoption. |
| Computational traits, matching and adapters | Retain the current string index or explicit callbacks. Never erase behaviour required by a program. Exercise collisions and mixed signatures if a second key type justifies generalization. |
| Native access, cleanup and transfer | Check permissions, cleanup regions, early exits and exactly-once destruction. Exercise branch joins, retries, argument preparation failure and multiple conditional transfers. |
| Library integration | Evaluate explicit receiver registration with selective imports and an owning collection wrapper against real resource-bearing data. |

Keep combined fallible optionals, arbitrary call chaining, specialized code generation, partial moves, full borrowing, implicit recursive destruction and broader trait machinery as future questions. The optional third layout argument remains excluded from the agreed ABI.

## Lexical scopes

The [MS5c scanner pilot](ms5.md#scanner-ownership) showed where a scanner can release its delimiter stack before the enclosing function returns. [SC1](https://github.com/jacogr/xllc/issues/964) added `&scope` to both stages. This example publishes the span only after a successful scan. The span refers to the source, so releasing the scanner leaves it valid.

```llvm
define private i1 @example.first(&ref %Sources ~files, &ref %Diagnostics ~items, %Span %range, &ref %Span ~out) {
    ~item: %Span
    &scope {
        ~scan = @scanner.init(~files, ~items, %range)
        &try @scanner.element(~scan, ~item)
    }
    ~out = ~item
    &ret true
}
```

### SC1 implementation

- Accept one balanced brace group on the same logical statement. Allow empty and nested bodies under the existing depth rules. Reject conditions, alternates and trailing operands. A scope has no result or named exit.
- Run the body once in the current LLVM block. The wrapper emits no test, label or branch. Mutable bindings and native local aliases expire at the closing brace. Outer writes persist. Native SSA names keep their function-wide identity and normal dominance rules. Entry allocations stay in the entry block.
- Reuse Python `scope()` and native `@control.scope` with an empty condition and the enclosing loop. Normal fallthrough runs the inner success and unconditional actions in reverse registration order, even if the function fails later. On a transfer, apply the existing outcome rules and unwind exactly the scopes being left. A terminated path gets no second cleanup.
- Preserve moves of outer owners on the sole reachable continuation. Reuse the native ownership snapshot and region checks so a native branch cannot enter or leave the body or skip a change in availability. Keep [native branch restrictions](../language.md#native-branches-and-lexical-regions) and existing `inspect --symbol` ranges and cleanup events.

### SC2 adoption and review

**Decision** — Retain SC1 and all three [SC2](https://github.com/jacogr/xllc/issues/965) changes. The [pilot report](sc2-pilot.md) compares them with the same compiler before adoption.

- In `@call.resolve`, the scope ends the argument scanner before recursive completion. Keep the separate helpers for entry labels, operand validation and shared signature parsing.
- In `@directory.kind`, release the parent pathname after `opendir`. The open handle survives for the directory search.
- In `@emitter.local`, copy the rendered spelling into permanent storage before publishing the inspection row. Both failure paths release scratch without linking a partial row.

### Ordinary cleanup adoption

Use `&owned` for fresh sole owners and `&defer` for an existing cleanup call. Add `&scope` when the last use comes well before the surrounding block ends. Keep explicit teardown of aggregate members, replacement and detachment, checked closes and transactional rollback. No language changes are needed.

| Batch | Work | Prerequisite |
|---|---|---|
| [MAA1](https://github.com/jacogr/xllc/issues/969) | Local buffer ownership, including repeated scratch use and failed publication | SC2 |
| [MAA2](https://github.com/jacogr/xllc/issues/970) | Ordinary defers for local indexes, arenas, emitters and JSON | SC2 |
| [MAA3](https://github.com/jacogr/xllc/issues/971) | Shorten inspection and emission lifetimes where copied results survive | SC2 |
| [MAA4](https://github.com/jacogr/xllc/issues/972) | Audit `%Type.Parser` scratch allocation before piloting owning returns. Measure token-only paths separately. | First review |
| [MAA5](https://github.com/jacogr/xllc/issues/973) | Simple local libc allocations with unambiguous ownership and preserved error reporting | First review |

**First review** — Run MAA1–MAA3 in parallel. Review all three before starting MAA4 or MAA5. Keep changes that make the operation easier to follow and preserve its error contract. Count manual releases separately from existing defers converted to owned locals.

**Second review** — MAA4 and MAA5 can proceed independently after approval. Review both before extending adoption or changing ownership semantics. Document any justified manual cleanup and investigate any confirmed missed releases separately.

At both reviews compare matched inputs and settings. Check release order, balance and peak storage on success and failure separately from static call counts. Include diagnostics, IR and object size, build timings, native check, the three-generation build, `make verify` and the test suite. Record a retain, revise or revert decision per batch.

## Deferred decisions

- Revisit unions after self-hosting using the four typed `%Decl` payload pointers as a concrete example. Explore overlapping pointer storage and checked tagged access separately. General members would require size and alignment rules. Keep I12c on ordinary typed fields.

- [Host guards](../inputs.md#host-guards) support inline includes and braced groups of module statements. Architecture and ABI selection remain [under review](https://github.com/jacogr/xllc/issues/622).

- Explore array argument shorthand such as `@fmt.write(&addr(~out), %format, [%a, %b])` for an adjacent view and count. A possible lowering fills a temporary fixed array left to right and passes its base and length for the call. Settle empty arrays, inference and lifetime rules before adopting syntax. I5 uses explicit wrappers.
- Defer `&offsetof` and language-level test discovery.
- Revisit `&for`, `&switch` and short-circuit conditions against real scanner or dispatch code. Use `&while true` for unconditional loops. Leave implicit dereferencing, slice ranges and bounds checks out of the initial subset.
- Keep byte-prefix literals, interpolation, user macros, general infix expressions and whole-program inference out until workloads justify them. String manipulation belongs in XLLC libraries initially.
- [Typed indirect calls](../language.md#indirect-calls) and [module composition](modules.md) are available. Keep variadic and special-ABI calls in LLVM. Separate compilation and direct bitcode emission remain outside the bootstrap.

## External declarations

The [C track](native-plan.md#external-bindings) uses [file-local imports and declaration catalogues](../bindings.md). Both stages require explicit [binding registration](../bindings.md#installation-and-lookup). See the [extraction plan](extraction.md) for the transition from the static inventory.
