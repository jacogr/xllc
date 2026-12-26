<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Lexical scope pilot

[SC1](https://github.com/jacogr/xllc/pull/967) added `&scope` in both stages. [SC2](https://github.com/jacogr/xllc/issues/965) compares three uses with the immediate pre-adoption compiler at `efe096d`. **The joint review retained all three pilots.** Each closing brace marks the last use of scratch storage. The three files together gained one source line.

## Decisions

- **Retain argument discovery in [`@call.resolve`](../../stage-2/module/calls.xlls).** The single caller now shows exactly when `@call.prepare` may add children. It saves the source span only if the list head changes. The span refers to the source. The delimiter stack dies before projection or recursive completion, just as it did in `@call.discover`. Keep `@emit.entry` for label and trivia handling, `@operand.single` for validation and `@function.arguments` for both signature paths.
- **Retain the shorter pathname lifetime in [`@directory.kind`](../../stage-2/catalogue/directory.xlls).** The temporary C string ends immediately after `opendir`. The SSA handle survives. The null check still precedes close registration. The leaf comparison reads the original canonical path at the saved prefix length. Both append failures, a null handle and a failed read still return `&DT_UNKNOWN`.
- **Retain the owned spelling in [`@emitter.local`](../../stage-2/module/emitter.xlls).** Two guards replace a mutable status and manual destruction. The first requires a complete description. The second copies its bytes into the permanent arena. Only then can execution leave the scope and link the row. This costs two extra static destructor calls across mutually exclusive exits.

## Static expansion

Compared native `expand --function` fragments, counting the former discovery helper with its caller. The explicit type argument scanner accounts for two of the four scanner sites in both versions.

| Function | IR lines before → after | Destructor sites before → after |
|---|---:|---:|
| Call resolution and discovery | 749 → 745 | 4 → 4 |
| Directory classification | 94 → 94 | 6 → 3 |
| Local inspection | 104 → 115 | 1 → 3 |

## Execution checks

Scratch probes in expanded IR reused the [MS5c](ms5.md#scanner-ownership) scanner counters. Both compilers expanded each input to identical output for that input. Each release matched the last live scanner and its recorded capacity where storage was reserved. Every run ended with zero live scanners and zero outstanding capacity.

| Input | Initializations and releases each | Peak live scanners | Peak total delimiter slots |
|---|---:|---:|---:|
| SC1 source | 139,888 | 23 | 120 |
| SC2 source | 139,848 | 23 | 120 |
| [Nested calls](../../tests/suite/generics/calls/nested.xlls) | 214 | 4 | 32 |
| [Rejected nested call](../../tests/suite/generics/diagnostics/nested.xlls) | 58 | 4 | 24 |
| 257 openers and a mismatched closer | 2 | 1 | 512 |

The difference of 40 follows the input tree. The malformed input produced the same diagnostic at line 2, column 264. All three new generations matched baseline status and both streams for all 26 generic diagnostic sources.

Separate scratch probes tracked buffer initialization and destruction, directory operations and row links with Darwin allocator scribbling enabled. They forced individual call results to fail, without attempting to simulate general memory exhaustion. Baseline and pilot status, JSON and diagnostics matched.

- Inspecting the pinned `stdio.xlls` binding used one parent buffer of peak capacity 150 bytes in this checkout. It was live at 16 of 16 reads before the change and zero afterward. Both versions closed the handle once. Forcing either append result to false prevented opening. A null open caused no close. A failed first read still closed once. Each path destroyed its buffer once.
- Inspecting [`@visit`](../../tests/suite/lifetime/scope/trace.xlls) produced two locals in the same order with identical type spellings. Both scratch buffers were released before their respective links. Peak live capacity was eight bytes. Forcing either description or copy to report failure on the first local released one buffer, performed no link stores and reported `output_render_failed`.

## Matched builds

Darwin arm64, LLVM 22.1.8, same version file, bootstrap, bindings and default flags. Three builds per tree ran in order A B B A A B, with A denoting SC1. Each build translated and linked all three generations and compared the last two bitcode files. Total times are medians of complete runs. Their ranges overlap, so these measurements establish no speed improvement.

| Measure | SC1 | SC2 |
|---|---:|---:|
| Total seconds, median (range) | 6.601 (6.110–6.903) | 6.274 (6.168–6.413) |
| Native expansion bytes | 4,225,103 | 4,224,950 |
| Static scanner destructor calls | 71 | 71 |
| Bootstrap bitcode bytes | 1,360,768 | 1,360,656 |
| Native bitcode bytes | 1,356,144 | 1,355,952 |
| Native object bytes at O0 | 954,600 | 954,456 |
| Native object bytes at O2 | 823,856 | 823,808 |

Native check, the three-generation build and `make verify` passed. `make test JOBS=3` passed 1,105 cases in 30.10 seconds. The [joint review](implementation.md#sc2-adoption-and-review) approved selective cleanup adoption.
