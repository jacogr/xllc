<!--
Copyright (c) 2026, 2027 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Compiler contributor guide

For writing XLLC programs, start with the [user guides and references](../README.md).

## Build and test

Read [repository conventions](../../AGENTS.md) and [build and test commands](../tooling.md#keep-make-small) first. Use the [benchmark guide](bench.md) to compare changes. For header work, see [coverage](https://github.com/jacogr/xllc-bindings/blob/93d89d9c154ee95e6bcb47b5a92a93b76d5e6517/docs/libc/libc-coverage.md), [Clang suggestions](https://github.com/jacogr/xllc-bindings/blob/93d89d9c154ee95e6bcb47b5a92a93b76d5e6517/docs/libc/binding-suggestions.md) and [opaque handles](opaque-handles.md).

The [explicit memory rules](../explicit-memory.md) describe checked, source-directed cleanup. The [ownership contract plan](ownership-contracts.md#delivery-and-review) tracks the next compiler and libc changes.

The [architecture](architecture.md) describes the two passes. [Native implementation](native.md) covers type matching, layout and lowering. [Inspection internals](inspect.md) describes the original declaration and diagnostic design. [Cleanup and ownership](ownership.md) records experimental native work and its limits.
See the [reference inventory delivery record](reference-inventory.md) for wildcard queries and the bindings migration.

The [native compile flags guide](compile-flags.md) covers command-line definitions, guard predicates and function-body selection.

The [statement macro plan](statement-macros.md) covers stage 2 expansion, hygiene, diagnostic ancestry and the M1–M8 review points. See the [M8 pilot results](statement-macro-pilots.md) and [replay instructions](statement-macro-replay.md).

The [CLI and project options plan](cli-project-options.md) covers argument parsing, target defaults and per-root selection.

The [native alignment plan](alignment.md) covers stack storage, explicit alignment and library allocation.

The [assignment plan](assignment-blocks.md) covers trailing field writes and later whole-local zero stores.

The [CLI compatibility matrix](cli-compatibility.md) records current argument handling, planned changes and directory replay costs.

The [native diagnostics plan](diagnostics-plan.md) covers caller-owned fields, cleanup order and the review required before surfacing findings in `check`.

The [test helper localisation plan](test-helper-localisation.md) tracks failure sites, propagation and operand capture.

## Bootstrap contract

The bootstrap targets 64-bit hosts. Use UTF-8 source and one composed LLVM module. Slice lengths use `i64`.

**Stage 1** is the [Python translator](bootstrap.md) at [stage-1/xllc.py](../../stage-1/xllc.py) used for the compiler's own source. Its only command is `build`. **Stage 2** is the [native XLLC implementation](../../stage-2/xllc.xlls). The numbered build directories identify successive executables of that implementation.

| Translator | Output executable |
|---|---|
| Python bootstrap | `build/stage-1/xllc` (A) |
| A | `build/stage-2/xllc` (B) |
| B | `build/xllc` (shipping compiler) |

All three generations start from `stage-2/xllc.xlls` and use the same two module roots. Make defaults `BINDINGS_DIR` to `vendor/xllc-bindings/bindings/libc` and `LIB_DIR` to `vendor/xllc-lib/lib`. Run `make verify` to compare existing stage-2 and final bitcode. Compiler sources must stay within the bootstrap subset even when the native compiler accepts more.

## Implementation notes

- [Modules and visibility](modules.md), [type queries](queries.md) and [shared opaque handles](opaque-handles.md)
- [Storage paths and initialization](storage-analysis.md)
- [Nightly recovery](nightly-recovery.md)

## Plans and pilot reports

See the [language reference](../language.md) and [CLI guide](../tooling.md) for shipped behavior. Plans and pilot reports below include older syntax, proposed interfaces and decisions that were later revised.

| Area | Plans and historical evidence |
|---|---|
| Build and testing | [T0–T5 delivery and review gates](testing-plan.md) |
| Inline tests | [Outcome expectations, test bodies and the xllc test command](inline-tests.md) |
| External bindings | [X1–X14 registration and libc extraction](extraction.md) |
| Driver and targets | [Clang migration, Wasm and general target selection](clang-plan.md) |
| Compiler delivery | [Original milestones](implementation.md), [native delivery and adoption](native-plan.md) |
| Unified module roots | [Resolution, public interfaces and migration](import-roots.md) |
| Syntax and modules | [Syntax migrations](syntax.md), [Y17–Y23](syntax.md#y17y23), [module adoption](module-plan.md), [embedded bindings](bindings-plan.md) |
| Domain types and optional libraries | [Compiler and xllc-lib delivery plan](domain-library-plan.md) |
| Types and ABI | [Extension design](extensions.md), [storage migration](storage-operands.md), [callable signatures](callable-plan.md) |
| Generic pilots | [Allocation](g4-pilot.md), [collection headers](g6-pilot.md), [append and inference](g9-pilot.md) |
| Cleanup pilots | [Incoming parameters](r7-pilot.md), [failure returns](p4-failure-returns.md), [cleanup tails](p5-cleanup-tails.md), [owning returns](ms5.md), [lexical scopes](sc2-pilot.md) |
| Retired automatic cleanup | [array cleanup](array-cleanup.md), [hook bounds](hook-bounds.md) and [ownership guards](owner-guards.md) |
