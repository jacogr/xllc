<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# XLLC bootstrap design

XLLC source files use `.xlls` and extend textual LLVM IR. Write ordinary LLVM for the computation and use XLLC for storage, addressing, calls and structured control flow. The expansion is readable `.ll` that can be assembled by an unmodified `llvm-as`.

The [implementation plan](implementation.md) tracks the Python bootstrap and native compiler. The bootstrap extensions cover [boolean propagation](language.md#boolean-propagation), [source inclusion](language.md#source-inclusion) and [compile-time constants](language.md#compile-time-constants).

| Document | What to review |
|---|---|
| [Build and test plan](testing-plan.md) | T0–T5 delivery order, review gates, fixture conventions and runner ownership |
| [Extension plan for review](implementation.md#extension-plan-for-review) | Python scope, completed G4 and G6 reviews and the R5 decision and G11 pilot |
| [Native delivery and adoption](native-plan.md) | Linked V, S, L, O, F, P, D, C and R work with prerequisites |
| [Native extension architecture](native.md) | Pass boundaries, types, inference, calls, slots and reuse |
| [External declaration catalogues](bindings.md) | File-local imports, export aliases, shared symbols and explicit linking |
| [Extending libc coverage](libc-coverage.md) | Header batches, host ABI checks and coverage accounting |
| [Shared opaque handles](opaque-handles.md) and [binding suggestions](binding-suggestions.md) | Shared type identity and Clang-assisted declarations |
| [Storage operand plan](storage-operands.md) | Y10–Y16, explicit addresses, borrowing, typed paths and view retirement |
| [Callable signature plan](callable-plan.md) | Y9, FP1–FP8, decision record, open questions and review points |
| [Driver, reporting and performance](driver.md) | Output selection, tool invocations, saved artifacts, statistics and benchmarks |
| [Inputs and named bytes](inputs.md) | Ownership, dependency files, embedding and shared globals |
| [Type and operand queries](queries.md) | Discovery, local aliases and explicit LLVM substitutions |
| [G9 pilot](g9-pilot.md) | Append parity, inference boundaries and the original G9 decision |
| [G6 collection pilot](g6-pilot.md) | Aliased collection growth, parity and Python cost |
| [G4 allocation and growth pilot](g4-pilot.md) | Typed wrapper comparisons, failure checks, translator cost and scope recommendation |
| [Proposed language extensions](extensions.md) | Generic ABI, inference, calls, receivers, traits and examples |
| [Cleanup and ownership design](ownership.md) | Ordinary lexical cleanup and experimental native features |
| [Python bootstrap](bootstrap.md) | Minimal translation contract, controlled source conventions and completion criteria |
| [Language specification](language.md) | Source syntax, meaning, diagnostics and the boundary with LLVM |
| [Architecture](architecture.md) | Declaration index and body expansion, binding and storage resolution, control flow and output |
| [Tooling](tooling.md) | Build-only Python bootstrap, native commands, diagnostic quality and Make targets |
| [Examples](examples.md) | Complete source modules with corresponding LLVM IR and expected behaviour |
| [Implementation plan](implementation.md) | Dependencies, acceptance tests, self-hosting and deferred work |

## Bootstrap contract

**Stage 1** is the small Python bootstrap compiler. Its only command is `build`, producing bitcode for the native build. **Stage 2** is the native compiler written in XLLC, used both by users and to rebuild itself. Stage numbers identify the implementations. Rebuilding Stage 2 does not create another product stage.

```text
Stage 2 source ── bootstrap (Python) ──► build/stage-1/xllc (A)
same source    ── build/stage-1/xllc ─► build/stage-2/xllc (B)
same source    ── build/stage-2/xllc ─► build/xllc (distributed)
make verify    ── compare build/stage-2/xllc.bc with build/xllc.bc
```

The [G11 plan](bootstrap.md#g11-ordinary-lexical-cleanup) requires ordinary deferred calls to execute inside A. Both native builds must emit full cleanup for their input programs. Stage 2 can eventually accept more than Stage 1 as long as its own sources remain bootstrappable. The earlier `llmacro.py` prototype is useful for regression cases. Its syntax and behaviour do not define XLLC.

## Scope

Use UTF-8 input, a single module and a 64-bit host for the initial libc workload. Slice lengths remain `i64` independently of the host. Python translates valid bootstrap inputs. Stage 2 owns language validation, general compatibility, inspection and actionable diagnostics. Compare behaviour across implementations and emitted text across successive native builds.

See [code comments](architecture.md#code-comments) for the documentation required on every function and branch in both languages.
