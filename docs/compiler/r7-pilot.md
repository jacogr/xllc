<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# R7 · Incoming parameter name cleanup

**Retain the single change to [`@edits.incoming`](../../stage-2/module/edits.xlls) and stop for review.** Registering destruction beside initialization makes the scratch lifetime explicit. The previous version carried a mutable success flag across a conditional and a common exit. The pilot propagates a failed write with `&try` and returns the replacement result directly. It removes one local but adds a second static cleanup site. This is a clarity decision. The measurements below establish no speed advantage.

## Lifetime and exits

[`@emit.span`](../../stage-2/module/emit.xlls) starts with zeroed edits and sets the signature for a rewritten function header. Only `@edits.signature` calls this helper. The staging pointer stays null. The staged operand path stores a borrowed view and would require a separate lifetime analysis.

The only registration is `&defer @buffer.destroy(&~name)`. It runs against the same local slot after writing, so even a changed backing pointer is read at exit. No reassignment replaces the whole buffer. Each parameter finishes cleanup before the next invocation. There is no loop inside the helper and no ordering dependency on another cleanup.

On success, `@edits.replace` calls [`@section.generated`](../../stage-2/module/section.xlls). The section writer reserves a mapping and [appends a copy](../../vendor/xllc-lib/lib/buffer.xlls) before recording the source span. Only the boolean result survives in the return operand. The caller retains section bytes independent of scratch.

| Path | Observed call order | Return | Generated mappings |
|---|---|---|---|
| Partial name write | write, destroy | false | 0 |
| Mapping reservation failure | write, replace, destroy | false | 0 |
| Success | write, replace, destroy | true | 1 |

## Runtime checks

Compared the explicit version at `d2873f1` with the pilot on macOS arm64 using Python 3.14.2 and LLVM 16.0.6 and 22.1.8. For each version and toolchain, disassembled disposable copies of both Python-built A and native-built B. Kept the original builds for parity and reproduction.

The probe called the real helper with a zero-length source gap, depth 2 and ordinal 17. It injected failure at the first underscore append after allocating the base, or at the mapping reservation inside `@section.copy`. A third case allowed both operations. It recorded write, replacement and destruction in order, rejected null or repeated destruction, overwrote the first scratch byte before the real destroy, then checked status and mapping count. On success it checked a distinct output address and the complete spelling `%xllc__.arg.17` after release. Each iteration also destroyed its section.

All 16 runs passed under `lli` with raw bitcode and after `opt -passes='default<O2>'`. Each ran the three paths 1,000 times apiece. The probe modified only disposable IR and simulated specific failures without exhausting system memory.

## Generated code and reproduction

Counts below cover only the uninstrumented helper. A and B agreed on both toolchains. Instructions exclude labels and comments. The simplified counts use `opt -passes=mem2reg,simplifycfg`.

| Form | Instructions | Allocations on stack | Static destroy calls |
|---|---:|---:|---:|
| Explicit, raw | 16 | 2 | 1 |
| Deferred, raw | 12 | 1 | 2 |
| Explicit, simplified | 12 | 1 | 1 |
| Deferred, simplified | 14 | 1 | 2 |

The failure block destroys scratch and returns false. The other block captures the result of `@edits.replace` in SSA before destruction. Simplification merges returns while keeping the two cleanup sites mutually exclusive.

Both revisions passed clean `make -j4 build STATS=1`, byte comparison against a B rebuild, `native_fixpoint` and `native_reproduction` through C on both LLVM versions. For each toolchain, A and B from both revisions processed the same pilot inputs. Expansion, text inspection and JSON inspection matched byte for byte for the compiler, pass headers, generic headers and the bootstrap defer fixture. Compiler expansion measured 2,940,152 bytes. An unknown mutable read after a rewritten parameter produced identical text and JSON diagnostics with `unknown_binding` at line 6, column 7.

This [pilot](https://github.com/jacogr/xllc/issues/203) leaves scanner contracts, essential I/O, process handling, state restoration, ownership and access qualifiers unchanged. Broader conversion requires a separate review.
