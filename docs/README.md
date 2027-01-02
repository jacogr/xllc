<!--
Copyright (c) 2026, 2027 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# XLLC documentation

XLLC extends textual LLVM IR. Start with an existing module or build a small program, then use `expand` to see what the compiler generated.

## Start here

| I want to… | Read |
|---|---|
| Build from source and run my first program | [Getting started](getting-started.md) and [tested hosts and tools](getting-started.md#hosts-and-tools) |
| Find a small example I can run | [XLLC cheat sheet](../CHEATSHEET.md) |
| Try an extension in existing LLVM IR | [From LLVM IR to XLLC](from-llvm.md) |
| Look up a spelling or check feature status | [Quick reference](from-llvm.md#quick-reference), [all built-in `&` identifiers](builtins.md) and [language specification](language.md) |
| See a whole program alongside its LLVM IR | [Worked examples](examples.md) |
| Use a packaged compiler | [Native archives](distribution.md) |

## Reference

- The [command reference](tooling.md#stage-2) covers expansion, verification, builds and inspection. For a failing command, see [diagnostics](tooling.md#diagnostics) and [source ranges](tooling.md#ranges-and-diagnostics).
- [Inspect a symbol](tooling.md#symbol-inspection), [find references](tooling.md#finding-references) or [review dependencies](tooling.md#cross-file-usage-and-import-suggestions).
- [Modules and visibility](language.md#source-inclusion), [host guards and embedded assets](inputs.md) and [installed libc bindings](bindings.md#installed-libc-bindings) explain how source files fit together.
- [Calling C and working with the ABI](from-llvm.md#calling-c) covers pointer annotations, callbacks and layout. See [output selection and linking](driver.md#output-and-tool-selection) for build flags.
- [Type queries](language.md#local-type-and-length-queries), [lexical cleanup](language.md#lexical-cleanup) and [native LLVM compatibility](language.md#native-llvm-compatibility) describe the boundaries of expansion.
- [Explicit memory management](explicit-memory.md) explains who owns a resource and where to release it.

## Working on the compiler?

The [compiler contributor guide](compiler/README.md) covers the bootstrap, implementation, tests, design plans and pilot reports.
