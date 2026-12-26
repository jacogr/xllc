<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native delivery and compiler adoption

The [Y syntax migration and issue index](syntax.md#delivery-and-gates) precede [module composition and visibility](modules.md). See the [M and MA issue index and review gates](module-plan.md) for early usage reporting, enforcement and compiler adoption.

This is the implementation issue index. The [existing delivery history](implementation.md) records E and G. Dependencies below are prerequisites. Row order is a suggested sequence.

## Order and gates

1. [E13](https://github.com/jacogr/xllc/issues/71) established external reproduction and [V1a](https://github.com/jacogr/xllc/issues/128) delivered the independent process library. V1b and L0 can now proceed in parallel. Prioritize V → S, with no dependency on L, D, P, F, C or ownership.
2. Allow any ready L increment alongside V and S when edits are independent. Coordinate changes to the harness, CLI, diagnostics and the shared `@emit.module` boundary. Keep syntax pilots in fixtures. Compare the same revision and selected host root while investigating reproduction failures.
3. After V4, S1 builds intermediate A from Python and B with A. S2 compares A and B expanding the same sources with the same host root and toolchain, tests B and verifies another rebuild from B. Reach this first fixpoint before migrating live sources. A compiler built by Python can run language fixtures before this point. That alone does not demonstrate self-hosting.
4. S3 makes B the routine development compiler once S2 is reliable. It can land independently of R1. A clean checkout must always rebuild through Python and LLVM. No previous XLLC binary, downloaded seed or checked-in compiler artifact is required. Local incremental reuse is optional.
5. Native language work (L), behaviour and ownership (O) can progress without adopting those features in compiler source. R changes that source only after S2 and the corresponding Python and native support. Each adoption repeats the clean source build, native IR comparison, focused behaviour tests and compiler inspection checks. Compare identical inputs across compilers. A deliberate source rewrite need not reproduce the previous revision’s IR.

Keep the existing Make entry points and test harness. Check the intended target layout before optimization. Use focused IR checks for ordering and allocation, execution for semantics, and negative fixtures with source locations and suggested fixes. Keep generated names deterministic and comments on every function and control-flow branch. A change to the Python subset requires its own scope decision.

## Verification and self-hosting

[Host and process contracts](architecture.md#v1-host-selection) · [Verification](../driver.md#verification) · [Bootstrap](bootstrap.md)

| Issue | Needs | Scope and acceptance |
|---|---|---|
| [V1b](https://github.com/jacogr/xllc/issues/131) | [E13](https://github.com/jacogr/xllc/issues/71), [V1a](https://github.com/jacogr/xllc/issues/128) | Select the host root and stage verified bitcode output. Keep host selection consistent across inspection, expansion and reproduction. |
| [V2](https://github.com/jacogr/xllc/issues/133) | [V1b](https://github.com/jacogr/xllc/issues/131) | Implement native check and translate LLVM diagnostics. Exercise exact and generated origins, unlocated verifier errors, launch failures and empty stderr. Keep successful checks silent and leave no persistent output. |
| [V3](https://github.com/jacogr/xllc/issues/134) | [V2](https://github.com/jacogr/xllc/issues/133) | Render check `--json` with the shared diagnostic writer. Compare codes, locations, facts and exit status with text mode for source errors, rejected IR and missing tools. Require one document on stdout. |
| [V4](https://github.com/jacogr/xllc/issues/135) | [V3](https://github.com/jacogr/xllc/issues/134) | Build verified bitcode and publish it atomically. Stage beside the destination, clean up on every error and verify old output survives translation, tool and publication failures. Test with `llvm-dis` and a real linked program. |
| [S1](https://github.com/jacogr/xllc/issues/136) | [V4](https://github.com/jacogr/xllc/issues/135) | Build intermediate A and B from source with `make build`. Use Python once, A build for B and external Clang for linking. Verify a clean checkout with no previous compiler and no downloaded binary. |
| [S2](https://github.com/jacogr/xllc/issues/137) | [S1](https://github.com/jacogr/xllc/issues/136) | Verify the native fixpoint through the build command. Compare A and B expand byte for byte on the same host root, use B to rebuild C, and run representative success and failure fixtures. Record settings and repeat from clean sources in CI. |
| [S3](https://github.com/jacogr/xllc/issues/138) | [S2](https://github.com/jacogr/xllc/issues/137) | Use the shipping compiler for routine development. Preserve the Python entry point for clean rebuilds, bootstrap-only tests and reproduction. Exercise clean and incremental Make targets without a seed binary. |

## Native language delivery

[Passes and type representation](native.md) · [Extension semantics](extensions.md) · [Queries and operands](queries.md). Preserve authored inspection, ordinary LLVM passthrough and source maps. L9h is an integration check independent of query delivery.

| Issue | Needs | Scope and acceptance |
|---|---|---|
| [L0](https://github.com/jacogr/xllc/issues/132) | [E13](https://github.com/jacogr/xllc/issues/71) | Unify type children and split sequence details. Compare existing inspection, expansion and wrapper equality including packed aggregates. |
| [L1](https://github.com/jacogr/xllc/issues/139) | [L0](https://github.com/jacogr/xllc/issues/132) | Declaration-local variables, type queries and the shared matcher. Check shadowed spellings, alpha-equivalent interfaces and strict nested annotations. |
| [L2a](https://github.com/jacogr/xllc/issues/140) | [L1](https://github.com/jacogr/xllc/issues/139) | Resolve generic headers, concrete and runtime layout queries, parameter passing and hidden ABI order. Check padded records, pointer layouts and unused pairs. |
| [L2b](https://github.com/jacogr/xllc/issues/141) | [L2a](https://github.com/jacogr/xllc/issues/140) | Complete explicit type lists and direct calls. Compare the G2 fixtures and reject missing or extra arguments. |
| [L3a](https://github.com/jacogr/xllc/issues/142) | [L2b](https://github.com/jacogr/xllc/issues/141) | Materialized simultaneous substitution, inference evidence and forwarding. Exercise swapped K/V, opaque inputs and conflict origins. |
| [L3b](https://github.com/jacogr/xllc/issues/143) | [L3a](https://github.com/jacogr/xllc/issues/142) | Retain generic call decisions, discover path types without effects and complete argument-driven calls. Verify later evidence, single evaluation and stack restoration. L9 adds destination and default rules. |
| [L4](https://github.com/jacogr/xllc/issues/144) | [L3b](https://github.com/jacogr/xllc/issues/143) | Run the G4 allocation and growth pilot natively. Verify unchanged outputs on rejection and review before migrating allocation sites. |
| [L5](https://github.com/jacogr/xllc/issues/145) | [L4](https://github.com/jacogr/xllc/issues/144) | Fixed generic headers, substituted fields and direct base erasure. Check nested maps, pointer arrays, missing arguments and protected boundaries as access support lands. |
| [L6](https://github.com/jacogr/xllc/issues/146) | [L5](https://github.com/jacogr/xllc/issues/145) | Transparent alias templates, forward chains, cycles and retained source identities. Run the G6 collection comparison. |
| [L7a](https://github.com/jacogr/xllc/issues/147) | [L6](https://github.com/jacogr/xllc/issues/146) | Shared fixed and aligned dynamic slots. Check loop-local initialization, zero size and supported over-alignment. |
| [L7b](https://github.com/jacogr/xllc/issues/148) | [L7a](https://github.com/jacogr/xllc/issues/147) | Lower erased indexing, initialization and overlap-safe assignment. Check signed offsets, explicit dereference and self-copy. Run the G7 reference append pilot with aliased growth and rejection. |
| [L7c](https://github.com/jacogr/xllc/issues/149) | [L7b](https://github.com/jacogr/xllc/issues/148) | Lower independent indirect arguments and results. Give each snapshot and result a distinct slot. Test concrete callers of bare T, nested calls and a later argument mutating an earlier source. Leave reuse and forwarding to P. |
| [L8](https://github.com/jacogr/xllc/issues/150) | [L6](https://github.com/jacogr/xllc/issues/146) | Receiver shorthand. Compare direct and receiver calls, dotted owners, reference selection and a side-effecting indexed receiver. |
| [L9a](https://github.com/jacogr/xllc/issues/151) | [L3b](https://github.com/jacogr/xllc/issues/143) | Resolve typed operands and contextual literal categories. Test explicit widths, provisional defaults, constants, context-only null and opaque raw results without registering incidental SSA annotations. |
| [L9b](https://github.com/jacogr/xllc/issues/152) | [L9a](https://github.com/jacogr/xllc/issues/151) | Infer fresh bindings and use immediate destinations. Resolve before registration, distinguish assignment from declaration, test typed fields and result-only producers and reject ambiguous initializers. |
| [L9c](https://github.com/jacogr/xllc/issues/153) | [L9b](https://github.com/jacogr/xllc/issues/152) | Complete bounded nested inference. Test inward expectations, later argument evidence, mixed known and provisional siblings, conflicts and unresolved calls. Preserve single evaluation without solver retries. |
| [L9d](https://github.com/jacogr/xllc/issues/154) | [L9b](https://github.com/jacogr/xllc/issues/152) | Resolve local `&typeof` and shared unevaluated queries. Extend size and alignment to values and support fixed array lengths. Test SSA/type collisions, explicit dereferences, preserved qualifiers and absence of emitted loads or calls. |
| [L9e](https://github.com/jacogr/xllc/issues/155) | [L9d](https://github.com/jacogr/xllc/issues/154), [L6](https://github.com/jacogr/xllc/issues/146) | Resolve lexical aliases immediately. Test duplicates, outer shadowing, module conflicts, sibling arms, generic identity and visibility after a loop. Keep local templates and forward references out. |
| [L9f](https://github.com/jacogr/xllc/issues/156) | [L9e](https://github.com/jacogr/xllc/issues/155) | Substitute `&typeof` into native LLVM for type and value inputs. Check module operands, nested aliases, phi positions and quoted text. Reject bare erased representations while permitting erased pointers and fixed headers. |
| [L9g](https://github.com/jacogr/xllc/issues/157) | [L9f](https://github.com/jacogr/xllc/issues/156), [L7c](https://github.com/jacogr/xllc/issues/149) | Materialize values with explicit LLVM types in function bodies. Test indirect calls, address versus load, attributes left to LLVM, indexed effects exactly once and rejection of bare erased operands and illegal placements. |
| [L9h](https://github.com/jacogr/xllc/issues/158) | [L7b](https://github.com/jacogr/xllc/issues/148), [L8](https://github.com/jacogr/xllc/issues/150), [L9c](https://github.com/jacogr/xllc/issues/153) | Compare the full G9 append pilot natively. Exercise direct, receiver and inferred snapshots before growth, failure and retry. Compare same-source semantics, inspection and generated IR. Record differences before R4. |
| [L10a](https://github.com/jacogr/xllc/issues/159) | [L7c](https://github.com/jacogr/xllc/issues/149) | Lower fallible and optional producers. Verify hidden output positions with a raw LLVM caller. Distinguish `!void`, successful false, failure, absence and erased payloads. Publish only successful results. |
| [L10b](https://github.com/jacogr/xllc/issues/160) | [L10a](https://github.com/jacogr/xllc/issues/159), [L9b](https://github.com/jacogr/xllc/issues/152) | Propagate whole-expression results through `&try`. Test statements, assignments and returns with independent slots, preserved destinations on failure, incompatible status and rejected propagation of absence. |
| [L10c](https://github.com/jacogr/xllc/issues/161) | [L10b](https://github.com/jacogr/xllc/issues/160) | Bind local outcomes in conditionals and loops. Exercise successful scope, SSA uniqueness, continue retry, absence exit and explicit failure arms. Never swallow a scanner error as EOF. |
| [L10d](https://github.com/jacogr/xllc/issues/162) | [L10b](https://github.com/jacogr/xllc/issues/160), [L9c](https://github.com/jacogr/xllc/issues/153) | Propagate nested managed failures in evaluation order. Skip subsequent arguments on failure and preserve earlier snapshots across calls. Keep placement-sensitive LLVM operands protected. |
| [L11](https://github.com/jacogr/xllc/issues/163) | [L9c](https://github.com/jacogr/xllc/issues/153) | Enforce shallow inputs and pointer access qualifiers. Check nested slots, erased collections, address extraction, receiver access when available and literal backing bytes. |
| [L12](https://github.com/jacogr/xllc/issues/164) | [E13](https://github.com/jacogr/xllc/issues/71) | Emit lexical `&defer` cleanup (also O1). Verify reverse registration order, binding capture, loops, propagation, return preservation and native region boundaries. Extend coverage as new exit forms land. |

## Behaviour and ownership delivery

[Ownership contract](ownership.md) · [Behaviour and implementations](extensions.md#behaviour-and-implementations). O1 and L12 are one delivery. Keep consumption in library fixtures until adoption.

| Issue | Needs | Scope and acceptance |
|---|---|---|
| [O2a](https://github.com/jacogr/xllc/issues/166) | [L11](https://github.com/jacogr/xllc/issues/163), [L8](https://github.com/jacogr/xllc/issues/150) | Callable `&hook destroy` and direct generic receiver resolution. Check duplicate roles, invalid signatures and operation without a trait import. |
| [O2b](https://github.com/jacogr/xllc/issues/168) | [O2a](https://github.com/jacogr/xllc/issues/166), [L7c](https://github.com/jacogr/xllc/issues/149) | Trait signatures, explicit implementations, derived single-method membership, ordered constraints and contextual method ABI. Check direct calls and mixed address/value adapters. |
| [O3](https://github.com/jacogr/xllc/issues/170) | [L12](https://github.com/jacogr/xllc/issues/164), [O2b](https://github.com/jacogr/xllc/issues/168), [L10c](https://github.com/jacogr/xllc/issues/161) | Owned bindings and synthetic cleanup. Activate only after success, including per-iteration acquisition. |
| [O4](https://github.com/jacogr/xllc/issues/172) | [O3](https://github.com/jacogr/xllc/issues/170) | Whole-binding moves, reinitialization and reachable branch joins. Check moves conflicting with deferred uses. |
| [O5](https://github.com/jacogr/xllc/issues/174) | [O4](https://github.com/jacogr/xllc/issues/172), [L10d](https://github.com/jacogr/xllc/issues/162) | Unconditional and success-only transfer. Check failed argument preparation, retries and multiple provisional resources. |
| [O6](https://github.com/jacogr/xllc/issues/176) | [O5](https://github.com/jacogr/xllc/issues/174) | Explicit initialization, extraction and relocation. Protect borrowed and tracked slots and preserve return values across cleanup. |
| [O7](https://github.com/jacogr/xllc/issues/179) | [O6](https://github.com/jacogr/xllc/issues/176) | Owning collection pilot. Exercise append, pop, ordered removal, growth and exactly-once destruction. Review the library contract before broadening it. |
| [O8a](https://github.com/jacogr/xllc/issues/181) | [O2b](https://github.com/jacogr/xllc/issues/168) | Generic implementation adapters, global and invocation-local contexts, forwarding and cycle diagnostics. Check a provider across a shared-library boundary. |
| [O8b](https://github.com/jacogr/xllc/issues/182) | [O7](https://github.com/jacogr/xllc/issues/179), [O8a](https://github.com/jacogr/xllc/issues/181), [L10d](https://github.com/jacogr/xllc/issues/162) | Nested destruction and fallible library cloning. Fail at different inner and outer elements, verify reverse cleanup and source validity. |

## File inputs and dependencies

[Input inventory and syntax](../inputs.md). F2–F3 cover the native and Python depfiles plus Make integration. When F4 or D5 lands, extend dependency coverage for the newly available inputs.

| Issue | Needs | Scope and acceptance |
|---|---|---|
| [F0](https://github.com/jacogr/xllc/issues/225) | [S3](https://github.com/jacogr/xllc/issues/138) | [Guard includes by OS](../inputs.md#host-guards) in both translators and retire the two compiler wrappers. Use the shared root for F1. |
| [F1](https://github.com/jacogr/xllc/issues/183) | [E13](https://github.com/jacogr/xllc/issues/71) | Separate shared input ownership from source metadata. Preserve source IDs, paths, sites, line indices, diagnostics and include cycles. Test repeated loads, binary bytes and growth without dangling views. |
| [F2](https://github.com/jacogr/xllc/issues/184) | [F1](https://github.com/jacogr/xllc/issues/183), [V4](https://github.com/jacogr/xllc/issues/135) | Generate native Make dependencies from loaded inputs. Test escaping, repeated includes, deleted headers, incomplete traversal and preserving good output. Incorporate explicit link inputs and embedded files as supported. |
| [F3](https://github.com/jacogr/xllc/issues/185) | [F2](https://github.com/jacogr/xllc/issues/184), [S2](https://github.com/jacogr/xllc/issues/137) | Mirror `--depfile` in bootstrap build and replace Make directory scans. Compare native and Python dependencies. Exercise clean builds, absent sidecars, included versus unrelated changes and deleted includes. Keep Python language frozen. |
| [F4](https://github.com/jacogr/xllc/issues/186) | [F1](https://github.com/jacogr/xllc/issues/183) | Discover literal &embed paths in pass 1. Check containing-file resolution, include and embed of the same file in either order, repeated references, unused missing assets and diagnostics at the request. |
| [F5](https://github.com/jacogr/xllc/issues/187) | [F4](https://github.com/jacogr/xllc/issues/186) | Emit shared embedded slices and zero-terminated pointers. Verify exact bytes, empty assets, embedded zeroes, one backing global per input across functions and no output for unused assets. |
| [F6](https://github.com/jacogr/xllc/issues/188) | [F5](https://github.com/jacogr/xllc/issues/187) | Collect named embedded and inline byte constants. Preserve lookup, forward references, inspection spelling and global initializer use. Reject noninteger extents and check repeated use across functions. |
| [F7](https://github.com/jacogr/xllc/issues/189) | [F6](https://github.com/jacogr/xllc/issues/188), [L9d](https://github.com/jacogr/xllc/issues/154) | Resolve byte lengths and scalar &const length initializers. Check decoded escapes, embedded zeroes, trailing terminators, forward references, named array extents and length-only use without emitting storage. |

## Statistics and performance

[Measurement contract](../driver.md#statistics-and-measurement). P1, P2 and P3 replace the proposed L7d, L7e and L10e optimizations. Keep the conservative baseline. P0d provides the [common benchmark and pre-adoption baseline](bench.md).

| Issue | Needs | Scope and acceptance |
|---|---|---|
| [P0a](https://github.com/jacogr/xllc/issues/165) | [V1b](https://github.com/jacogr/xllc/issues/131) | Add opt-in `--stats`, a host monotonic clock and phase timing. Retain failed durations, distinguish omitted and zero phases, keep stdout clean and add external timings as commands land. |
| [P0b](https://github.com/jacogr/xllc/issues/167) | [P0a](https://github.com/jacogr/xllc/issues/165) | Snapshot memory and emission statistics. Walk sources, declarations and arena blocks on request. Capture committed section lengths and peaks before destruction. Verify failed functions do not inflate committed counts. |
| [P0c](https://github.com/jacogr/xllc/issues/191) | [P0b](https://github.com/jacogr/xllc/issues/167), [F1](https://github.com/jacogr/xllc/issues/183) | Write the versioned `--report` JSON envelope. Include per-function structural records, diagnostics, input fingerprints and available invocation data. Test partial loads, binary hashes and independent stdout JSON. |
| [P0d](https://github.com/jacogr/xllc/issues/192) | [P0c](https://github.com/jacogr/xllc/issues/191), [S2](https://github.com/jacogr/xllc/issues/137) | Establish `make bench` with repeatable compiler workloads. Time Python, native phases and external tools, report medians, memory and IR counts. Compare identical inputs and verify clean reproduction. Avoid CI performance thresholds. |
| [P1](https://github.com/jacogr/xllc/issues/193) | [L7c](https://github.com/jacogr/xllc/issues/149) | Reuse temporary slots under evaluation marks. Compare sequential and overlapping counts, K/V separation, cleanup lifetimes and surviving results. Prefer measurement after R3. |
| [P2](https://github.com/jacogr/xllc/issues/194) | [L7c](https://github.com/jacogr/xllc/issues/149) | Construct directly into independent destinations. Retain conservative copies for existing or exposed storage. Check source mutation, nested calls and aliasing. Prefer measurement after R4. |
| [P3](https://github.com/jacogr/xllc/issues/195) | [L10b](https://github.com/jacogr/xllc/issues/160), [P2](https://github.com/jacogr/xllc/issues/194) | Forward compatible fallible return slots. Test rejection, cleanup order, output independence and successful publication. Prefer measurement after R5 or use an equivalent scanner fixture. |
| [P4](https://github.com/jacogr/xllc/issues/338) | [Y8](https://github.com/jacogr/xllc/issues/296) | Share cleanup-free native `&try` failure returns per function. Can proceed alongside M. |
| [P5](https://github.com/jacogr/xllc/issues/339) | P4 and the [R7 review](https://github.com/jacogr/xllc/issues/203) | Retain P4 after the [Level 1.5 remeasurement](p5-cleanup-tails.md#remeasurement-at-927de96). Revisit only if ordinary cleanup volume or generated code costs change materially. |

### Shared failure returns

Keep the Python translator and the bounded [R7 pilot](#compiler-adoption-r) unchanged. Neither optimization gates M or MA. The native emitter must still validate each propagation site, including provisional transfers, preserve flow splitting, evaluate each operand once and publish payloads only on success. Map each incoming branch to its own use and each cleanup call to its registration. Leave successful returns, loop exits and other exit kinds unchanged.

**P4.** For boolean and fallible `&try` with an empty cleanup stack, reuse a function-local destination ending in `ret i1 false`. Emit a label once, including when a nested argument propagates during evaluation of an outer test. Preserve negation and fresh success continuations. Test repeated guards, nested propagation, entry to and exit from a cleanup scope and isolation between functions. Use existing inline cleanup for nonempty stacks.

A pre-Y6 native scratch comparison on the same 98-source input removed 1,267 labels across 294 functions (9,665 → 8,398) and 2,534 source mappings. Text IR fell from 2,968,718 to 2,934,732 bytes. On Apple Silicon the unoptimized object’s `__TEXT` fell 5.37% with LLVM 16 and 5.57% with LLVM 22. At `-O2` the difference was zero and eight bytes respectively. Timings showed no clear speedup. Repeat on current sources using the [measurement contract](../driver.md#statistics-and-measurement), including bitcode size and clean reproduction. These figures are observations, not thresholds. The [matched P4 measurements](p4-failure-returns.md) record the post-R7 comparison.

**P5 (deferred).** The [remeasurement](p5-cleanup-tails.md) found 40 duplicate failure calls. Sharing either complete stacks or shorter tails reduced self-built object text only at `-O0`. Both variants grew at `-O1`, `-O2`, `-O3`, `-Os` and `-Oz`. The simpler variant kept the original failure body but still needed a second target and eligibility checks. The proposed algorithm would cache a failure label on the top ordinary registration only when an exit needs that stack. Reuse an existing block for an identical stack. On a miss emit newer calls inline, newest first, until a compatible previously emitted tail can be reached by a branch. If none exists, finish the failure inline. Preserve captured bindings, evaluation at exit and SSA dominance. Keep ownership-sensitive chains and uncertain cases inline.

For example, after a failure path for A exists, registering B then C and propagating again emits C and B together before jumping to A. If the first failure occurs with all three active, emit C, B and A together. Neither case needs a separate B block. Verify both orders, repeated exits, exactly-once cleanup and a failure before any registration. Compare against P4 alone using a cleanup-heavy fixture and compiler workloads. Record static calls, labels, branches, mappings, output sizes and timings. Keep the simpler version if the evidence is weak.

Full Level 2 would generate a separate reusable block for every registration, even on a single exit. It remains unscheduled after the P5 review.

## Native driver

[Driver and publication contract](../driver.md). The first verified build is V4. D extends that interface incrementally. Add timings at the invocation boundary whenever a stage becomes available.

| Issue | Needs | Scope and acceptance |
|---|---|---|
| [D1](https://github.com/jacogr/xllc/issues/169) | [V4](https://github.com/jacogr/xllc/issues/135) | Select output kind, optimization level and Clang driver. Test explicit format precedence, default naming, unknown suffixes, configuration and unsupported paths. Diagnose stages still unavailable. |
| [D2](https://github.com/jacogr/xllc/issues/171) | [D1](https://github.com/jacogr/xllc/issues/169) | Manage private workspaces and `--save-temps`. Reuse V4 publication. Test concurrent builds, partial output, preserved destinations, cleanup and unique retained directories. D7 adds automatic reports. |
| [D3](https://github.com/jacogr/xllc/issues/173) | [D2](https://github.com/jacogr/xllc/issues/171) | Generate optimized bitcode and textual LLVM through Clang. Preserve the O0 bitcode path. Exercise target layout on padded aggregates, verify outputs and compare with raw expand. |
| [D4](https://github.com/jacogr/xllc/issues/175) | [D2](https://github.com/jacogr/xllc/issues/171) | Generate host assembly and objects. Check target-aware optimized code, external linking and execution, stage timing and preservation on failure. |
| [D5](https://github.com/jacogr/xllc/issues/177) | [D4](https://github.com/jacogr/xllc/issues/175) | Link executables through Clang. Preserve ordered -l, -L and `--link-input` arguments. Test an external object and archive, missing library, executable permissions and old output on failure. |
| [D6](https://github.com/jacogr/xllc/issues/180) | [D5](https://github.com/jacogr/xllc/issues/177) | Forward explicit driver arguments and report verbose invocations. Verify one argv element per flag, spaces, phase routing, output safeguards and separate stderr. |
| [D7](https://github.com/jacogr/xllc/issues/196) | [D6](https://github.com/jacogr/xllc/issues/180), [D3](https://github.com/jacogr/xllc/issues/173), [P0c](https://github.com/jacogr/xllc/issues/191) | Save `build.json` and raw tool stderr automatically. Share the report writer and serialize once for both destinations. Check failure, incomplete artifacts, paths and no duplicate stats file. |

## External bindings

Continue after the disk provider with [C8–C15, embedded bindings and compiler adoption](bindings-plan.md).

### Original C1–C5 pilot

See the [catalogue contract](../bindings.md). C1 can start with ordinary declaration fixtures after E13. Keep catalogue work outside the compiler root and clear of S and L changes to the same lookup code. F1 enables isolated collection. C3 can use external linking before D5. C4a and C4b can proceed independently. F2 and P0c enable the combined dependency and reporting checks. C5 evaluates packaging after S2 and embedding. No issue in this pilot requires Python language changes or gates V, S, L, O or R.

| Issue | Needs | Scope and acceptance |
|---|---|---|
| [C1](https://github.com/jacogr/xllc/issues/209) | [E13](https://github.com/jacogr/xllc/issues/71) | Prepare target-aware C binding fixtures. Assemble unchanged LLVM fragments and check the maintained host interfaces. |
| [C2a](https://github.com/jacogr/xllc/issues/210) | [C1](https://github.com/jacogr/xllc/issues/209), [F1](https://github.com/jacogr/xllc/issues/183) | Collect isolated declaration catalogues and export mappings. Preserve default names beside aliases and keep declarations private until selected. |
| [C2b](https://github.com/jacogr/xllc/issues/211) | [C2a](https://github.com/jacogr/xllc/issues/210) | Resolve file-local import namespaces and qualified uses. Check file-local visibility, forward references, merged providers and quoted LLVM names. |
| [C3](https://github.com/jacogr/xllc/issues/212) | [C2b](https://github.com/jacogr/xllc/issues/211) | Lower imported calls and function addresses to canonical LLVM symbols. Prove one physical declaration across calls, globals and function pointers. Diagnose ABI conflicts. |
| [C4a](https://github.com/jacogr/xllc/issues/213) | [C3](https://github.com/jacogr/xllc/issues/212) | Expose import provenance through inspect. Compare used and available symbols, import origins and stable inspection locations. |
| [C4b](https://github.com/jacogr/xllc/issues/214) | [C3](https://github.com/jacogr/xllc/issues/212), [D5](https://github.com/jacogr/xllc/issues/177) | First-use catalogue linking was retired by [M1](https://github.com/jacogr/xllc/issues/305). Use [explicit link inputs](../bindings.md#linking-and-provenance). |
| [C4c](https://github.com/jacogr/xllc/issues/215) | [C4a](https://github.com/jacogr/xllc/issues/213), [C4b](https://github.com/jacogr/xllc/issues/214), [F2](https://github.com/jacogr/xllc/issues/184), [P0c](https://github.com/jacogr/xllc/issues/191) | Report catalogue inputs and track link dependencies. Compare inspection with reports and depfiles across catalogue edits and link inputs. |
| [C5](https://github.com/jacogr/xllc/issues/217) | [C4c](https://github.com/jacogr/xllc/issues/215), [F5](https://github.com/jacogr/xllc/issues/187), [S2](https://github.com/jacogr/xllc/issues/137) | Evaluate packaging maintained bindings with the compiler. Compare disk and embedded providers before deciding on compiler adoption. |

## Compiler adoption (R)

Each pilot needs the clean S2 gate and both translators supporting the exact source. Compare before and after. Keep the simpler version when the change brings no clear benefit.

| Issue | Needs | Scope and acceptance |
|---|---|---|
| [R1](https://github.com/jacogr/xllc/issues/197) | [S2](https://github.com/jacogr/xllc/issues/137), [G4](https://github.com/jacogr/xllc/issues/102), [L4](https://github.com/jacogr/xllc/issues/144) | Typed creation in function interfaces and reserve in bindings. Keep concrete headers, explicit initialization and raw byte helpers. |
| [R2](https://github.com/jacogr/xllc/issues/198) | [S2](https://github.com/jacogr/xllc/issues/137), [G6](https://github.com/jacogr/xllc/issues/104), [L6](https://github.com/jacogr/xllc/issues/146) | Shared array headers and transparent aliases for repeated binding and definition tables. Keep different ownership or growth policies separate. |
| [R3](https://github.com/jacogr/xllc/issues/199) | [S2](https://github.com/jacogr/xllc/issues/137), [G7](https://github.com/jacogr/xllc/issues/105), [L7b](https://github.com/jacogr/xllc/issues/148) | Snapshot-before-growth append for compatible tables. Use the address-taking pilot until both translators support indirect by-value calls. |
| [R4](https://github.com/jacogr/xllc/issues/200) | [S2](https://github.com/jacogr/xllc/issues/137), [G8](https://github.com/jacogr/xllc/issues/106), [G9](https://github.com/jacogr/xllc/issues/107), [L9h](https://github.com/jacogr/xllc/issues/158) | Select readable receiver calls and inferred bindings. Check order, ambiguity and generated output. |
| [R5](https://github.com/jacogr/xllc/issues/201) | [S2](https://github.com/jacogr/xllc/issues/137), [G10](https://github.com/jacogr/xllc/issues/108), [L10c](https://github.com/jacogr/xllc/issues/161) | Completed. Retain the existing scanner paths and G10 support. |
| [R6](https://github.com/jacogr/xllc/issues/202) | [S2](https://github.com/jacogr/xllc/issues/137), [read-only bootstrap support](https://github.com/jacogr/xllc/issues/335), [L11](https://github.com/jacogr/xllc/issues/163) | Pilot genuinely read-only references first and audit nested access and foreign writes. |
| [R7](https://github.com/jacogr/xllc/issues/203) | [S2](https://github.com/jacogr/xllc/issues/137), [G11](https://github.com/jacogr/xllc/issues/109), [L12](https://github.com/jacogr/xllc/issues/164) | Pilot ordinary lexical cleanup on a bounded temporary resource. Stop for review. |

The [R5 evidence](https://github.com/jacogr/xllc/issues/201#issuecomment-7907078962) showed 22 net extra lines for the include walker and 73 for the element readers across ten files. Both passed LLVM 16 and 22 checks. Retain ordinary boolean scanner contracts and successful EOF. Keep G10 available.

**R7 review completed.** [Retain the pilot](r7-pilot.md) in `@edits.incoming` for clarity. Its scratch buffer was released exactly once on both failure paths and success. The replacement copied the bytes before release. Keep essential I/O, process handling and state restoration explicit. Further conversion requires a separate review.

[MS4](ownership.md#explicit-cleanup) and [MS5](ms5.md) supersede [G12](https://github.com/jacogr/xllc/issues/110) and the [original ownership pilot](https://github.com/jacogr/xllc/issues/336). Review owning parameters and conditional transfers separately after MS5.

### R6 read-only input pilot

After [bootstrap reference support](bootstrap.md#read-only-inputs), [R6](https://github.com/jacogr/xllc/issues/202) changes four descriptor inputs to `&const`. On the compiler root at `b7068d2`, inspect each function with `--refs` and `--symbol` using the same libc catalogue. The calls pass storage paths directly. The [query fixture](../../tests/suite/library/readonly_queries.xlls) also exercises receiver shorthand and explicit addresses through both translators.

| Step | Function | Calls | Reason to retain |
|---|---|---:|---|
| 1 | `@buffer.view` | 87 | Reads the data pointer and length into a separate borrowed `%Str`. |
| 1 | `@index.find` | 26 | Reads capacity and entries. The slot probe only compares keys and hashes. |
| 2 | `@module.lookup` | 8 | Decodes into a local arena and forwards the index to `@index.find`. Only the ID survives scratch cleanup. |
| 2 | `@catalogue.find` | 3 | Forwards the embedded export index to the same query. |

Keep the buffer view only until the next mutation or destruction. For example, `@header.resolve` copies a normalized triple before releasing scratch and `@diagnostics.add` copies temporary messages. The fixture destroys the borrowing index before the key buffer. The qualifiers protect descriptor fields. They leave pointer targets and foreign calls unchanged. Keep `%Str` keys by value, `@buffer.detach` writable because it clears the descriptor, and `@index.reserve` writable because it can replace storage. Stop at the two forwarding queries pending review.

On macOS arm64 with LLVM 22.1.8, both steps produced byte-identical bootstrap and native bitcode relative to their respective baselines. `make verify` passed. Inspection retained the caller sets and pointer ABI and reported the new parameter modes. Adding one field write at a time in scratch, including `~cat/exports/len`, produced `readonly_store` and empty expansion output at all four sites. Run `make test TEST=library`, `make test TEST=lifetime/borrowing` and `make test TEST=errors/input_access` for the runtime and access checks.

### Internal review sequence for ownership adoption

Finish M and MA and publish the initial compiler before widening live adoption. Keep the [experimental native facilities](ownership.md) in contributor references. Introduce them in user guidance only after reviewing the corresponding use in the compiler. This sequence describes proposed experiments and leaves the gates above in place.

Start from the [R7 scratch buffer](r7-pilot.md). Keep a working explicit version as a baseline for each experiment. Change one responsibility at a time and decide whether to retain, revise or revert before continuing.

| Pilot | What to verify |
|---|---|
| Ordinary `&defer` (R7 complete) | One release on partial write failure, replacement failure and success. The published copy outlives scratch. |
| Explicit registered destructor | Compare one concrete resource with its existing release operation. Check the actual resource freed, including partial initialization and any promised empty state. |
| Automatic local destruction | Replace the explicit cleanup. Failed acquisition leaves no live owner. Verify early returns, loop exits and reverse order alongside ordinary defers. |
| Whole-binding move | Move on one branch, reinitialize and force reacquisition failure. Only the current owner releases each resource. Reject use of a moved value. |
| Unconditional transfer | Fail a later argument before entry, then fail inside the callee. Responsibility changes at entry. |
| Conditional transfer | Reject, retry and accept. The caller retains the original on rejection. Acceptance leaves exactly one new owner. |
| Nested ownership | Exercise growth, extraction and partial clone failure. Check live elements and backing allocations separately, preserve the original and retry. |

Trace resource identities and order. A leak and a duplicate release can cancel in a total count. For example, the [nested clone fixture](../../tests/suite/lifetime/ownership/owned_clone.xlls) expects `54321` when element five fails. The partial producer releases first, then elements four through one. Run `make test TEST=lifetime/ownership` to exercise this case.

Observe the relevant paths in Python-built A and native-built B separately. Bitcode reproduction alone cannot establish that cleanup ran inside A. The bootstrap must emit cleanup for the ownership subset in live compiler sources. Keep explicit cleanup where required and never register a second release for an automatic owner.

These pilots need no general borrow checker. Keep lifetime analysis separate. A destructor registration identifies an operation but cannot establish whether a library retained an escaping view.

### Ownership validation

[OV (#403)](https://github.com/jacogr/xllc/issues/403) adds focused tests to the existing native harness. Keep compiler semantics, bootstrap support and compiler source adoption unchanged. Report compiler defects separately.

**Existing evidence.** [Parameter transfers](../../tests/suite/lifetime/ownership/owner_parameters.xlls) distinguish failed argument preparation, rejection after entry and successful acceptance. They exercise mixed `&owned` and `&owned(success)`, forwarding, paired rejection and retry. [Moves](../../tests/suite/lifetime/ownership/owner_moves.xlls) cover joins and failed reacquisition. [Array tests](../../tests/suite/lifetime/ownership/owned_array.xlls) cover relocation, extraction and retry. [Nested clones](../../tests/suite/lifetime/ownership/owned_clone.xlls) check selected rollback points, source integrity and independent mutation. [Conditional cleanup](../../tests/suite/lifetime/ownership/conditional_defer.xlls) checks ordinary defers interleaved with owner destruction.

Run `build/xllc inspect tests/suite/lifetime/ownership/owner_parameters.xlls --symbol @retry` to see the caller retain both actions on final rejection and mark both moved on success. Run `make test TEST=lifetime/ownership` to check execution. A static action ID identifies a registration. A runtime resource ID identifies one acquisition, even across moves or repeated execution of the same registration.

**Scratch baseline.** On Darwin arm64 with LLVM 22 at `c81d629`, two local extensions of the fixtures passed when compiled by both intermediate A and final B, before and after O2. One rejected each of eight allocation attempts and nine element producers individually in a three-by-three clone, preserved the original and eventually retried successfully. The other joined acceptance and rejection of a forwarded pair before an independent `&try`. The table describes caller obligations after the join.

| Transfer | Later operation | Selected defer | Caller releases |
|---|---|---|---|
| Accepted | Succeeds | Success | Neither resource |
| Accepted | Fails | Failure | Neither resource |
| Rejected | Succeeds | Success | Both in reverse order |
| Rejected | Fails | Failure | Both in reverse order |

These probes used the existing digit traces and allocation counts. Equal payloads can hide a wrong release, and a duplicate can offset a leak. The probes are local evidence only. Add permanent coverage in order.

1. [OV1 #424](https://github.com/jacogr/xllc/issues/424) tracks unique acquisition IDs in a bounded test registry. Moves retain identity and clones acquire new IDs. Check live sets and release order separately for resources and backing storage. Exercise duplicate, unknown and missed releases without performing invalid frees.
2. [OV2 #425](https://github.com/jacogr/xllc/issues/425) counts allocation and producer attempts on a successful run. Fail each ordinal independently, confirm the injection fired and verify pending values, committed prefixes, source identity and backing storage. Retry successfully after each failure and check final teardown.
3. [OV3 #426](https://github.com/jacogr/xllc/issues/426) makes the four paths above permanent. Check gaps around loop retries, reinitialization, mixed transfers and generic forwarding. Compare A- and B-generated program traces before and after optimization with the possible exits from `inspect --symbol`.

[OV4 #427](https://github.com/jacogr/xllc/issues/427) adds [opt-in local sanitizer validation](../tooling.md#local-ownership-sanitizers) after [OV3](https://github.com/jacogr/xllc/issues/403). Confirm instrumentation with isolated negative controls and report unsupported checks. Keep default CI unchanged. Instrumenting generated programs does not establish that the compiler itself is free of memory errors. See the [guard measurements](owner-guards.md) for the separate Level 1 decision.

### Planned conditional cleanup and inspection

Native [lexical cleanup](../language.md#lexical-cleanup) supports [fallible and optional outcomes](https://github.com/jacogr/xllc/issues/399) and [boolean returns](https://github.com/jacogr/xllc/issues/400). [Bootstrap parity and inspection](https://github.com/jacogr/xllc/issues/401) cover the [controlled subset](bootstrap.md#conditional-cleanup) and [static outcomes](../tooling.md#cleanup-in-selected-definitions). Keep the [adoption gates](#internal-review-sequence-for-ownership-adoption) in place.

**Exit semantics.** Add `&defer(success)` and `&defer(failure)` alongside `&defer` in functions returning `i1`, `!T` or `?T`. Reject conditional registrations on other return contracts initially. Keep one lexical stack. Filter reached entries in reverse order, interleaving ordinary and conditional calls. Preserve registration-time bindings and evaluate only selected calls at exit. Scope exit consumes only the suffix being left. A later function failure cannot revisit a completed scope.

| Exit | Selected outcome |
|---|---|
| Scope fallthrough, break or continue | Success for each scope left |
| Propagated failed guard or call, explicit failure or absence | Failure for all scopes unwound |
| Handled rejection | No function exit. Apply ordinary scope rules as execution continues. |
| Successful fallible or optional return | Success even for a false boolean payload |
| Plain boolean return | True selects success and false selects failure |

Preserve ordinary boolean functions without active conditional cleanup. For a dynamic boolean return with conditional cleanup, evaluate the expression once, branch on the saved result and emit the two filtered sequences with constant returns. A nested propagation failure exits before that branch. Keep literal outcomes direct and preserve the existing cleanup-free P4 path. Check Python-built A and native-built B with the same observable traces, including interleaved calls, negated guards, inner scopes, loops and a return operand changed by cleanup. An outcome filter alone must never validate a transfer or suppress a required destructor.

**Inspect before optimizing.** Use the native [symbol report](modules.md#symbol-inspection) via `inspect ROOT --symbol @function [--json]`. Only definitions have cleanup observations. M18g covers existing behavior. Compare each action filter with the possible exit outcomes. Keep original source ranges and function-local action IDs so distinct nested sites on one line remain navigable.

Deliver and review in small steps.

1. Record ordinary registrations, resolved operations, scope exits and replay order. Reproduce the [R7 helper](r7-pilot.md) first.
2. Add outcome filters and both paths of a dynamic boolean return when conditional syntax lands.
3. Identify synthetic owners, selected destructors or generic dispatch slots, acquisition and reinitialization.
4. Record moves and meaningful ownership joins. Keep available, moved and possibly moved states distinct.
5. Explain argument reservation, unconditional transfer at entry, conditional acceptance on success and rejection with caller ownership intact. Include failure while preparing a later argument.
6. Compare logical actions and reasons with direct, guarded or omitted emission. Count static sites separately from runtime executions. Check actual cleanup with resource identities, release order and injected allocation failures.

Observe existing compiler decisions at registration, transfer, merge and exit. Exclude speculative validation and duplicate replay observations. Static inspection cannot establish what an external destructor frees or whether an alias escapes.

**Level 1 pilot.** Measure [guard optimization](https://github.com/jacogr/xllc/issues/404) alongside MS4 after the [OV3 review](#ownership-validation). Keep flag allocation and updates. Where the compiler proves the owner live, emit direct destruction. Omit it for a definitely moved source. Preserve the guard at ambiguous joins and skip provisional snapshots. Preserve all transfer diagnostics. Two failures can require different cleanup if a successful `&owned(success)` intervenes. Compare a rejected append, a later failure after acceptance, a handled retry and a common exit after a conditional transfer.

An exploratory LLVM 22 run on the fixtures at `831480e` found 271 static destructor guard sites across `owned_bindings`, `owner_moves`, `owner_parameters` and `owner_slots`. After `mem2reg`, 149 branch conditions were true, 121 false and one remained dynamic. The remaining case in `owner_slots` joins acceptance and rejection before a common exit. Repeat on matched sources and compare emitted guards, object sizes and observable cleanup. LLVM's results do not prove that the emitter knows each state. Defer lazy flag allocation and explicit ownership SSA.
