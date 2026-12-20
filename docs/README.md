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
| [Examples](examples.md) | Complete source modules with corresponding LLVM IR and expected behaviour |
| [Implementation plan](implementation.md) | Dependencies, acceptance tests, self-hosting and deferred work |

## Bootstrap contract

**Stage 1** is the small Python bootstrap compiler. It expands enough XLLC to build Stage 2. **Stage 2** is the native compiler written in XLLC, used both by users and to rebuild itself. Stage numbers identify the implementations. Rebuilding Stage 2 does not create another product stage.

```text
Stage 2 source ── Stage 1 ──► LLVM IR ── LLVM tools and linker ──► native A
same source    ── native A ─► LLVM IR ── same build settings ───► native B
same source    ── native B ─► LLVM IR ── compare with A's emitted IR
```

Both implementations share the bootstrap subset. Stage 2 can eventually accept more than Stage 1 as long as its own sources remain bootstrappable. The earlier `llmacro.py` prototype is useful for regression cases. Its syntax and behaviour do not define XLLC.

## Review boundaries

The language document takes precedence over examples. The following **proposed defaults** close gaps for test planning and can be changed before implementation.

- Use a single input module, UTF-8 source bytes and a 64-bit host for the initial libc workload. Slice lengths are always `i64` independently of the host.
- Keep extended statements and extended headers on one logical line initially. Keep braces on the lines shown in the examples. Raw LLVM quoted text may span lines.
- Use explicit addresses for reference arguments, one function-wide namespace for SSA names and lexical scopes without shadowing for mutable names.
- Use `&ret` and explicit `&unpack`. An annotated aggregate does not create hidden field names. Assign a shorthand call to an SSA temporary before using it inside a raw LLVM instruction. Resolve assignment destinations before evaluating the RHS.
- Target the fixed-arity direct-call subset first. Exact CLI naming, minimum LLVM version, unsupported mixed-IR diagnostics and generated-name spelling remain implementation review items.

The first delivery is documentation. Implementation work and issue assignment follow review.
