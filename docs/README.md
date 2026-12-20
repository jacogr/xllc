<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# XLLC bootstrap design

XLLC source files use `.xlls` and extend textual LLVM IR. Write ordinary LLVM for the computation and use XLLC for storage, addressing, calls and structured control flow. The expansion is readable `.ll` that can be assembled by an unmodified `llvm-as`.

This is a design for review. The examples describe intended behaviour. There is no compiler in this checkout yet.

| Document | What to review |
|---|---|
| [Language specification](language.md) | Source syntax, meaning, diagnostics and the boundary with LLVM |
| [Architecture](architecture.md) | Two source scans, binding and storage resolution, control flow and output |
| [Tooling](tooling.md) | Build-only Python bootstrap, native commands, diagnostic quality and Make targets |
| [Examples](examples.md) | Complete source modules with corresponding LLVM IR and expected behaviour |
| [Implementation plan](implementation.md) | Dependencies, acceptance tests, self-hosting and deferred work |

## Bootstrap contract

**Stage 1** is the small Python bootstrap compiler. Its only command is `build`, producing bitcode for the native build. **Stage 2** is the native compiler written in XLLC, used both by users and to rebuild itself. Stage numbers identify the implementations. Rebuilding Stage 2 does not create another product stage.

```text
Stage 2 source ── Stage 1 ──► LLVM IR ── LLVM tools and linker ──► native A
same source    ── native A ─► LLVM IR ── same build settings ───► native B
same source    ── native B ─► LLVM IR ── compare with A's emitted IR
```

Both implementations share the bootstrap subset. Stage 2 can eventually accept more than Stage 1 as long as its own sources remain bootstrappable. The earlier `llmacro.py` prototype is useful for regression cases. Its syntax and behaviour do not define XLLC.

## Review boundaries

The language document governs the shared source subset. The command contracts intentionally differ by stage. Use UTF-8 input, a single module and a 64-bit host for the initial libc workload. Slice lengths remain `i64` independently of the host.

Before splitting implementation issues, review the architecture, especially the boundary between native LLVM and extended operand scanning, the minimum LLVM baseline and handling of unsupported mixed control flow. Stage 2 diagnostic quality is an initial requirement. Machine-readable schema details can follow in the native driver milestone.

The first delivery is documentation. Implementation work and issue assignment follow review.
