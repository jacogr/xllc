<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native extensions and compiler adoption

This is a plan for review before issue creation. The IDs below name reviewable increments. The [existing delivery plan](implementation.md#expansion-after-inspect) defines E, V, S and the Python G work. See the [native design](native.md), [language changes](extensions.md) and [ownership rules](ownership.md) for the contracts.

## Order and gates

1. Finish E through E13 on the current source subset. E delivers expansion of the compiler root and fixtures. Keep the new syntax in isolated fixtures while its implementation is being written.
2. After E13, prioritize V1 → V2 → V3 → V4 (host execution, mapped check, JSON, verified build). L0–L4 can proceed alongside V when changes to shared emitters and fixtures can be kept independent. V and S have no dependency on L, traits or ownership.
3. After V4, S1 builds intermediate A from Python and final B with A. S2 compares A and B expanding the same sources with the same host root and toolchain, tests B and verifies another rebuild from B. Reach this first fixpoint before migrating live sources. A compiler built by Python can run language fixtures before this point. That alone does not demonstrate self-hosting.
4. S3 makes B the routine development compiler once S2 is reliable. It can land independently of R1. A clean checkout must always rebuild through Python and LLVM. No previous XLLC binary, downloaded seed or checked-in compiler artifact is required. Local incremental reuse is optional.
5. Native language work (L), behaviour and ownership (O) can progress without adopting those features in compiler source. R changes that source only after S2 and the corresponding Python and native support. Each adoption repeats the clean source build, native IR comparison, focused behaviour tests and compiler inspection checks. Compare identical inputs across compilers. A deliberate source rewrite need not reproduce the previous revision’s IR.

Keep the existing Make entry points and test harness. Check the intended target layout before optimization. Use focused IR checks for ordering and allocation, execution for semantics, and negative fixtures with source locations and suggested fixes. Keep generated names deterministic and comments on every function and control-flow branch. A change to the Python subset requires its own scope decision.

## Native language delivery

The order below is the suggested work sequence. The prerequisites identify where an increment can move independently. Preserve ordinary LLVM passthrough, source maps and authored signatures in inspect throughout.

| ID | Needs | Deliverable and review evidence |
|---|---|---|
| L0 | E13 | Unify type children and split sequence details. Compare existing inspection, expansion and wrapper equality including packed aggregates. |
| L1 | L0 | Declaration-local variables, type queries and the shared matcher. Check shadowed spellings, alpha-equivalent interfaces and strict nested annotations. |
| L2a | L1 | Resolve generic headers, concrete and runtime layout queries, parameter passing and hidden ABI order. Check padded records, pointer layouts and unused pairs. |
| L2b | L2a | Complete explicit type lists and direct calls. Compare the G2 fixtures and reject missing or extra arguments. |
| L3a | L2b | Materialized simultaneous substitution, inference evidence and forwarding. Exercise swapped K/V, opaque inputs and conflict origins. |
| L3b | L3a | Retain generic call decisions, discover path types without effects and complete argument-driven calls. Verify later evidence, single evaluation and stack restoration. L9 adds destination and default rules. |
| L4 | L3b | Run the G4 allocation and growth pilot natively. Verify unchanged outputs on rejection and review before migrating allocation sites. |
| L5 | L4 | Fixed generic headers, substituted fields and direct base erasure. Check nested maps, pointer arrays, missing arguments and protected boundaries as access support lands. |
| L6 | L5 | Transparent alias templates, forward chains, cycles and retained source identities. Run the G6 collection comparison. |
| L7a | L6 | Shared fixed and aligned dynamic slots. Check loop-local initialization, zero size and supported over-alignment. |
| L7b | L7a | Runtime indexing, overlapping copies and independent indirect arguments/results. Run G7 append including self-source growth. Check declared generic ABI with a concrete caller. |
| L7c | L7b | Temporary reuse and evaluation marks. Compare sequential and overlapping slot counts in unoptimized IR, including separate K and V. |
| L7d | L7c | Forward fresh destinations and independent return slots. Preserve assignment snapshots and never alias live inputs. |
| L8 | L6 | Receiver shorthand. Compare direct and receiver calls, dotted owners, reference selection and a side-effecting indexed receiver. |
| L9a | L8, L3b | Typed operands, literal fallback, inferred locals and immediate expectations. Keep raw instruction results opaque. |
| L9b | L9a | Complete bounded nested inference. Check inward context, outward evidence, conflicts and unresolved calls. |
| L10a | L7d, L9b | Fallible and optional ABI, hidden results and successful publication. Distinguish successful false, failure and absence. |
| L10b | L10a | Whole-RHS propagation, condition bindings, loop retry and early exits. Check failure preserves existing destinations. |
| L10c | L10b | Forward compatible result slots, then handle nested managed failure edges. Verify left-to-right preparation and stop before evaluating later arguments on failure. |
| L11 | L9b | Shallow input references, pointer qualifiers and access-safe weakening. Test nested slots, erased collections, address extraction and literal backing bytes. |
| L12 / O1 | E13 | One lexical cleanup implementation shared by both tracks. It can start early. Test reverse order and native region boundaries. Extend exit tests as L10 and ownership land. |

Run the full G9 comparison once both L9b and L7b land. The append fixture needs a bare T snapshot, runtime indexing and overlapping copies. Keep this joint check separate from inference and require it before R4.

## Behaviour and ownership delivery

O1 is the same delivery as L12. Count it once. Keep the library as the first consumer of each feature. Use fixtures for functionality outside the compiler’s bootstrappable subset.

| ID | Needs | Deliverable and review evidence |
|---|---|---|
| O2a | L11 | Callable `&builtin destroy` and direct generic receiver resolution. Check duplicate roles, invalid signatures and operation without a trait import. |
| O2b | O2a, L7b | Trait signatures, explicit implementations, derived single-method membership, ordered constraints and contextual method ABI. Check direct calls and mixed address/value adapters. |
| O3 | O1, O2b, L10b | Owned bindings and synthetic cleanup. Activate only after success, including per-iteration acquisition. |
| O4 | O3 | Whole-binding moves, reinitialization and reachable branch joins. Check moves conflicting with deferred uses. |
| O5 | O4, L10c | Unconditional and success-only transfer. Check failed argument preparation, retries and multiple provisional resources. |
| O6 | O5 | Explicit initialization, extraction and relocation. Protect borrowed and tracked slots and preserve return values across cleanup. |
| O7 | O6 | Owning collection pilot. Exercise append, pop, ordered removal, growth and exactly-once destruction. Review the library contract before broadening it. |
| O8a | O2b | Generic implementation adapters, global and invocation-local contexts, forwarding and cycle diagnostics. Check a provider across a shared-library boundary. |
| O8b | O7, O8a | Nested destruction and fallible library cloning. Fail at different inner and outer elements, verify reverse cleanup and source validity. |

## Compiler adoption (R)

Start each row only after the clean S2 gate and the listed capabilities actually work on the chosen source. These are candidates for small before/after comparisons. Retain the simpler spelling when there is no measurable or readability benefit.

| ID | Python / native minimum | First use and guardrail |
|---|---|---|
| R1 | G4 / L4 | Typed creation in function interfaces and reserve in bindings. Keep concrete headers, explicit initialization and raw byte helpers. |
| R2 | G6 / L6 | Shared array headers and transparent aliases for repeated binding and definition tables. Keep different ownership or growth policies separate. |
| R3 | G7 / L7b | Snapshot-before-growth append for compatible tables. Use the address-taking pilot until both translators support indirect by-value calls. |
| R4 | G8–G9 / L7b, L8–L9b | Select readable receiver calls and inferred bindings. Check order, ambiguity and generated output. |
| R5 | G10 / L10b | Pilot fallible scanner results. Retain explicit EOF and failure distinctions. Use only supported status forms. |
| R6 | G11 / L11 | Start with borrowed strings and input interfaces. Audit foreign writes and nested access. |
| R7 | G11–G12 as needed / O1–O6 as needed | Start with dispensable lexical cleanup. Adopt ownership only after proving the intermediate resource bound and native exactly-once behaviour. |

G10–G12 remain subject to the G9 review. No R row authorizes unsupported computation in Python. Keep explicit callbacks for computational traits, explicit release where needed, and direct operations for unsupported indexing. Native-only features can ship to users without becoming compiler-source dependencies.
