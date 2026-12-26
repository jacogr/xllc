<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# XLLC documentation

XLLC extends textual LLVM IR. Start with an existing module or build a small program, then use `expand` to see what the compiler generated.

## Start here

| I want to… | Read |
|---|---|
| Build from source and run my first program | [Getting started](getting-started.md) and [tested hosts and tools](getting-started.md#hosts-and-tools) |
| Try an extension in existing LLVM IR | [From LLVM IR to XLLC](from-llvm.md) |
| Look up a spelling or check feature status | [Quick reference](from-llvm.md#quick-reference), [all built-in `&` identifiers](builtins.md) and [language specification](language.md) |
| See a whole program alongside its LLVM IR | [Worked examples](examples.md) |
| Use a packaged compiler | [Native archives](distribution.md) |

## Reference

- The [command reference](tooling.md#stage-2) covers expansion, verification, builds and inspection. For a failing command, see [diagnostics](tooling.md#diagnostics) and [source ranges](tooling.md#ranges-and-diagnostics).
- [Inspect a symbol](tooling.md#symbol-inspection), [find references](tooling.md#function-type-and-literal-references) or [review dependencies](tooling.md#cross-file-usage-and-import-suggestions).
- [Modules and visibility](modules.md), [host guards and embedded assets](inputs.md) and [installed libc bindings](bindings.md#installed-libc-bindings) explain how source files fit together.
- [Calling C and working with the ABI](from-llvm.md#calling-c) covers pointer annotations, callbacks and layout. See [output selection and linking](driver.md#output-and-tool-selection) for build flags.
- [Type queries](queries.md), [lexical cleanup](language.md#lexical-cleanup) and [native LLVM compatibility](language.md#native-llvm-compatibility) describe the boundaries of expansion.

## Compiler contributors

Read [repository conventions](../AGENTS.md) and [build and test commands](tooling.md#keep-make-small) first. Use the [benchmark guide](bench.md) to compare changes. For header work, see [coverage](https://github.com/jacogr/xllc-bindings-libc/blob/63fba4032c8e957dca7db03f38758150ccec2e83/docs/libc-coverage.md), [Clang suggestions](https://github.com/jacogr/xllc-bindings-libc/blob/63fba4032c8e957dca7db03f38758150ccec2e83/docs/binding-suggestions.md) and [opaque handles](opaque-handles.md).

The [explicit memory rules](explicit-memory.md) describe checked, source-directed cleanup. The [ownership contract plan](ownership-contracts.md#delivery-and-review) tracks the next compiler and libc changes.

The [architecture](architecture.md) describes the two passes. [Native implementation](native.md) covers type matching, layout and lowering. [Inspection internals](inspect.md) describes the original declaration and diagnostic design. [Cleanup and ownership](ownership.md) records experimental native work and its limits.

## Bootstrap contract

**Stage 1** is the [Python translator](bootstrap.md) used for the compiler's own source. Its only command is `build`. **Stage 2** is the native XLLC implementation. The numbered build directories identify successive executables of that implementation.

| Translator | Output executable |
|---|---|
| Python bootstrap | `build/stage-1/xllc` (A) |
| A | `build/stage-2/xllc` (B) |
| B | `build/xllc` (shipping compiler) |

All three generations start from `src/xllc.xlls` and use the same explicit binding path. Make defaults `BINDINGS_DIR` to `vendor/ll-libc/bindings`. Run `make verify` to compare existing stage-2 and final bitcode. Compiler sources must stay within the bootstrap subset even when the native compiler accepts more.

## Scope

The bootstrap targets 64-bit hosts. Use UTF-8 source and one composed LLVM module. Slice lengths use `i64`.

The current native language and CLI references above describe the shipped compiler. Plans and pilot reports below include older syntax, proposed interfaces and decisions that were later revised.

| Area | Plans and historical evidence |
|---|---|
| Build and testing | [T0–T5 delivery and review gates](testing-plan.md) |
| Inline tests | [Outcome expectations, test bodies and the xllc test command](inline-tests.md) |
| External bindings | [X1–X14 registration and libc extraction](extraction.md) |
| Driver and targets | [Clang migration, Wasm and general target selection](clang-plan.md) |
| Compiler delivery | [Original milestones](implementation.md), [native delivery and adoption](native-plan.md) |
| Syntax and modules | [Syntax migrations](syntax.md), [Y17–Y23](syntax.md#y17y23), [module adoption](module-plan.md), [embedded bindings](bindings-plan.md) |
| Domain types and optional libraries | [Compiler and xllc-lib delivery plan](domain-library-plan.md) |
| Types and ABI | [Extension design](extensions.md), [storage migration](storage-operands.md), [callable signatures](callable-plan.md) |
| Generic pilots | [Allocation](g4-pilot.md), [collection headers](g6-pilot.md), [append and inference](g9-pilot.md) |
| Cleanup pilots | [Incoming parameters](r7-pilot.md), [failure returns](p4-failure-returns.md), [cleanup tails](p5-cleanup-tails.md) |
