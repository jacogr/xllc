<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Stage 2 — inspect the compiler

The first native milestone is a compiler that can describe its own interfaces. Build it with Stage 1. Run both commands without invoking LLVM at inspection time.

```sh
make
build/xllc inspect src/xllc.xlls
build/xllc inspect src/xllc.xlls --json
```

Both renderers consume the [pass 1 index](architecture.md#pass-1--collect-interfaces) that later drives expansion. Keep declarations in source order with original file spans, source types, ordered fields, parameter names and modes, return types and declaration or definition status. Retain the header and optional body span. Skip balanced bodies even if their expressions are invalid. Report structural errors and invalid managed interfaces. See the [command contract](tooling.md#stage-2).

## Source layout

Create files as their responsibilities appear. Small related routines can share a file. Each file includes its direct dependencies. The build takes only the root and produces a single LLVM module.

```text
src/
  xllc.xlls          entry point, invocation lifetime and dispatch
  cli.xlls           arguments, options, help and version
  lib/               libc.xlls, str.xlls, arena.xlls, buffer.xlls, file.xlls
  source/            source.xlls, span.xlls, scanner.xlls, include.xlls
  diagnostics/       diagnostic.xlls, text.xlls, json.xlls
  module/            module.xlls, types.xlls, functions.xlls, collect.xlls, resolve.xlls
  commands/          inspect.xlls
```

Keep support routines independent of compiler state. The driver owns one invocation's options, memory, source files, diagnostics and module. Pass only the required state to lower-level routines. Borrow source bytes for strings and keep file IDs and half-open byte ranges for persistent locations. Keep the scanner independent of signatures and rendering.

## Proposed increments

Start I1 after [B9](https://github.com/jacogr/xllc/issues/19) and [B10](https://github.com/jacogr/xllc/issues/20). Each row builds on the previous one. Adjust PR boundaries as the code grows.

| ID | Deliverable | Focused evidence |
|---|---|---|
| I1 | Native entry point, CLI, libc declarations, Make and CI | Replace the placeholder CI build. Build and run help and version. Explain incorrect usage. |
| I2 | Slices and strings | Compare by content, slice and search length-delimited bytes including empty input. |
| I3 | Arena and growable buffer | Grow without losing content, guard size arithmetic and release owned storage. |
| I4 | File I/O, source storage and spans | Read a file and map offsets to lines and columns, including EOF. |
| I5 | Diagnostic records and text rendering | Locate and underline the offending text, explain the error and give a supported correction. |
| I6 | Shared scanner | Handle quotes, comments, nested delimiters and multiline constructs. Locate unmatched openers. |
| I7 | Source inclusion | Traverse shared and cyclic dependencies once in order. Preserve file locations and report missing dependencies with their include chain. |
| I8 | Module index | Distinguish declarations from definitions and skip balanced bodies containing invalid expressions. |
| I9 | Source types and named fields | Retain annotations and field order alongside lowered types. |
| I10 | Function signatures | Record parameter modes, external declarations, return types and shorthand eligibility. |
| I11 | Interface resolution | Resolve forward references and diagnose conflicting managed interfaces with both locations. |
| I12 | Human-readable inspection | Inspect the compiler root and check representative interfaces from included files. |
| I13 | JSON inspection | Document the schema. Parse one JSON document on success or failure and verify locations, order and exit status. |

Keep errors actionable from I1. I5 centralizes rendering as soon as source locations are available. Follow the [comment requirements](architecture.md#code-comments) in the compiler and test helpers.

## Build and tests

Use Make to translate the root with the Python bootstrap and link the bitcode with clang. Keep the executable at `build/xllc`. Keep `make test` running the existing bootstrap suite and add focused native checks through the existing runner. Small standalone programs under `tests/native/` can include the routines they exercise. Use the native CLI for end-to-end inspection tests. No separate library build or test language is needed.
