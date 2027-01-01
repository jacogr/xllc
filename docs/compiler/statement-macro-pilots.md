<!--
Copyright (c) 2026, 2027 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Statement macros in three callers

[Review 3](https://github.com/jacogr/xllc/issues/1389#issuecomment-8283836820) retained the
[stage 2 feature](../language.md#statement-macros) at
[97445773](https://github.com/jacogr/xllc/commit/97445773b7976e3e19021e86a28b831c8f0f1311).
The nested diagnostic and inspection results justify preserving expansion
ancestry. All three comparisons produced identical binaries within each
optimization level. Review 3 approved no production substitutions.

| Pilot | Decision | Reason |
| --- | --- | --- |
| Reader | Decline | Two lines already show the bounds check, failure exit and load. |
| Web click handler | Decline | The two branches are easier to audit with drawing order and dimensions visible. |
| Nested JSON arrays | Revise | Braces clarify nesting. The failure path and repeated writer argument need a narrower contract. |

The [pilots](statement-macros.md#delivery-order) remain isolated. They
leave consumers, pins, bootstrap inputs and production compiler sources unchanged.
The [replay guide](statement-macro-replay.md) contains the inputs, commands,
host assertions and measurement loop.

## Reader

The [library reader](https://github.com/jacogr/xllc-lib/blob/34472d315131dad200bd76187b4d848f0a568a39/lib/reader.xlls)
takes a checked slice before loading an integer. The pilot kept that API and
compared little- and big-endian 16-bit reads and a little-endian 32-bit read.

```llvm
; Handwritten body
%part = &try @reader.take(~r, 2)
&ret @load.le16(%part/data)

; Alternative body
&consume(~r, 2, @load.le16)
```

The template uses each supplied token group once and keeps its temporary
private. The caller still has to pair a byte width with the right load. It
also has to know that this statement returns from the enclosing function.
Three replacements plus the definition grew the file from 38 to 40 lines.
For this family, keep the direct spelling.

Both versions decoded 513, 772 and 134678021 from bytes 1 through 8.
A fourth read with one byte left returned none and left the cursor at 8.
That checks advancement on success and the early exit on failure.

## Web click handler

The control was the entire pinned
[web example](https://github.com/jacogr/xllc-bindings/blob/40a12abdf2fdf4cc2d38eb4f5981b6c13c537c78/examples/web/app.xlls).
The alternative replaced the text and rectangle calls in each arm with
`&paint(%output, %canvas, $label, $x)`, passing the literal label and
horizontal coordinate. Each argument appears once. The class toggle stays
before the branch and runs once per accepted click. The template fixes the
order and shares the vertical position and size, but separates those
constants from the two places a maintainer would change them. The file grew
from 57 to 60 lines. Use a typed helper if more callers need this sequence.

A Node host instantiated the real Wasm modules. Startup set Move, the
`aria-controls` attribute and Ready. Token zero produced no additional
recorded drawing or text. Three token-one calls cleared the canvas, set
**← Left**, **Right →**, **← Left** with byte lengths 8, 9, 8 and drew
48 × 48 rectangles at x = 8, 184, 8. This checks the Wasm import boundary.
It leaves browser rendering and event delivery untested.

## Nested JSON arrays

The compiler-shaped fixture models the
[inspection writer](../../stage-2/commands/inspect_json.xlls) with three
pairs of array opens and closes, including constraints inside generics.

```llvm
&macro &items($out, $key, $body) {
    &try @json.field.array($out, $key)
    $body
    &try @json.end_array($out)
}
```

The block puts the matching close at the same indentation as the open.
It makes nested membership easier to see even though the file grew from
40 to 46 lines. The key and body occur once. The writer occurs twice on
success, so the pilot passes a stable reference. The braces introduce no
scope and guarantee no cleanup. A return inside the body skips the close.

Both versions produced the following line followed by a newline.

```json
{"generics":[{"name":"T","constraints":["Drop"]}],"parameters":["i32"]}
```

An early failure left both writers at the same incomplete prefix ending in
`"constraints":[`. Both discarded the writer. Any revised version for a future
stage 2-only caller must use a stable, bound writer and discard incomplete
output on failure. Forbid exits that skip a required close if the writer
will be reused. Keep explicit operations for recovery and bootstrapped code.
The decision adds no cleanup semantics.

## Diagnostics

Each mutation used a separate copy. Line and column pairs are one-based in
the [replayed files](statement-macro-replay.md). Both forms rejected each
mutation with the same code.

| Change | Code | Handwritten | Macro |
| --- | --- | --- | --- |
| In the first reader body, replace `@load.le16` with `@load.le32` | `return_type_mismatch` | 9:7, whole load expression | 13:18, supplied loader, then `&consume` at line 13 |
| Replace the constraints key with `~missing` | `unknown_binding` | 14:31 | 20:16, then `&items` at lines 20 and 17 |
| Replace the right-hand label with `~missing` | `unknown_binding` | 53:26 | 57:28, then `&paint` at line 57 |

The two missing-name ranges selected exactly `~missing`. The reader's
shorter range points at the editable loader but omits the surrounding call.
The nested trace adds useful context. For a single invocation the note
repeats the line of the primary diagnostic.

## Inspection and generated code

Each alternative added one module-level macro. Focused inspection exposed
the same ordinary call order and targets in both forms. The extra source
ranges distinguish the template's calls from the caller's arguments.

| Focus | Direct calls per body | Expansions in alternative | Parent IDs in expansion order |
| --- | ---: | ---: | --- |
| Each of three reader wrappers | 2 | 1 each | 0 |
| `@click` | 6 | 2 | 0, 0 |
| `@emit` | 13 | 3 | 0, 1, 0 |

For example, the nested array's open, string and close all carry expansion
ID 2. Its parent is the generics array. The click handler's toggle and
clear remain at ID 0. Counts describe authored expansions, even when only
one branch executes. The handwritten bodies have no expansion tree.

| Input | LLVM text bytes, hand → macro | O0 bytes each | O3 bytes each |
| --- | ---: | ---: | ---: |
| Reader | 16,565 → 16,576 | 18,288 | 18,272 |
| Web | 57,187 → 57,193 | 1,990 | 1,280 |
| JSON | 50,809 → 50,842 | 36,240 | 36,240 |

Removing blank lines and trimming line edges gave matching whole-module
IR after renaming the reader's private `%__m1` to `%part`. Direct byte
comparison also matched every pair of native executables and every pair
of Wasm modules at O0 and O3. Both native checks returned zero at both
levels. This measures compilation and checks runtime behavior. It does
not estimate execution speed.

## Compilation cost

Darwin arm64, macOS 27.0.1, Homebrew LLVM and LLD 22.1.8, Node 24.11.1,
Python 3.14.2. The compiler was linked with `FINAL_FLAGS=-O3`. Each command
used a fresh process, one warm-up per side and 21 alternating pairs.
Times include startup and writing the output. Build here emits bitcode.
RSS is the Darwin `wait4` peak for the command, which can include tool
costs. It does not isolate memory used for expansion.

Cells give median wall time in milliseconds with the sixth and sixteenth
ordered samples in parentheses. Memory gives median peak MiB in the same
left-to-right order.

| Input and command | Handwritten | Macro | MiB |
| --- | ---: | ---: | ---: |
| Reader expand | 7.78 (7.53–9.17) | 8.08 (7.67–8.54) | 3.20 → 3.22 |
| Reader build | 73.35 (71.67–81.83) | 76.95 (71.08–79.86) | 34.48 → 34.48 |
| Web expand | 15.89 (15.33–16.05) | 15.91 (15.49–16.07) | 4.16 → 4.16 |
| Web build | 78.56 (76.93–86.61) | 78.82 (76.48–87.08) | 34.80 → 34.80 |
| JSON expand | 12.40 (10.50–13.14) | 11.99 (10.95–13.79) | 3.80 → 3.73 |
| JSON build | 73.25 (72.16–75.35) | 73.45 (72.55–77.92) | 34.78 → 34.80 |

For an ordinary module without macros, both compilers processed M7's
`stage-2/xllc.xlls` with identical version bytes. The parent compiler
was built from `6e1e8ca6` using M7 and linked at O3. Both produced identical
IR (6,207,462 bytes) and bitcode (1,996,208 bytes).

| Ordinary command | Parent | M7 | MiB |
| --- | ---: | ---: | ---: |
| Expand | 192.82 (189.92–197.10) | 196.45 (190.57–209.70) | 27.44 → 27.39 |
| Build | 477.02 (468.67–491.56) | 467.44 (460.26–473.38) | 86.84 → 86.22 |

The largest pilot increase was 3.60 ms for the reader build. Ordinary
expansion also rose by 3.63 ms while ordinary build fell by 9.58 ms.
The middle ranges overlap in every pair. These samples do not establish
a stable slowdown or speedup, especially for larger expansion trees.

## Verification

On this revision, `make build verify FINAL_FLAGS=-O3` reproduced the
compiler bitcode. `make test JOBS=4 FINAL_FLAGS=-O3` passed all 2,168 cases
in 115.82 seconds. [M7 master CI](https://github.com/jacogr/xllc/actions/runs/53154551559)
passed all nine jobs, including Darwin arm64, Linux arm64 and Linux x86-64
with both LLVM configurations. The isolated pilots ran locally on Darwin.
They are outside that CI matrix.
