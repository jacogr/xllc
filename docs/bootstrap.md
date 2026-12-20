<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Stage 1 bootstrap contract

The Python translator has one customer, the controlled source of the native Stage 2 compiler. Translate valid bootstrap programs correctly. The [language specification](language.md) describes the user-facing compiler. Python need not diagnose every violation of that specification or generalize beyond this subset.

```sh
python3 bootstrap/xllc.py build src/xllc.xlls -o build/xllc.bc
```

`build` is the only command. Read one root and its dependencies as one module, expand it in memory and invoke `llvm-as` to produce bitcode. Propagate tool failures. A short error with a source location when available is sufficient for translation failures. Do not recover from malformed input. Never silently omit a construct the translator cannot lower.

The [extension plan](implementation.md#extension-plan-for-review) proposes a separate review of typed allocation, growth and optional conveniences. B1–B11 remain the current contract. Python may keep its own scratch storage until exit. Any adopted source cleanup must execute in the emitted program.

## Keep the implementation small

- Start with one `bootstrap/xllc.py` using only the Python standard library. Use ordinary dictionaries, string or byte slices and integer offsets. No framework, package hierarchy, full token stream or instruction AST.
- Expand [`&include`](language.md#source-inclusion) into a single byte buffer before indexing. Resolve paths with `Path.resolve()` and mark each before recursion. Report unreadable files directly. Leave include-chain tracking to Stage 2.
- After inclusion, collect module-level [constants and enums](language.md#compile-time-constants) into one literal table. Remove their declarations while retaining line breaks. Substitute whole tokens at all depths before ordinary indexing. Shield comments and quoted text. Reuse the character decoder. Keep diagnostics short and avoid changes to individual instruction handlers.
- Index declarations in source order. Retain half-open source, header and body spans so pass 2 can reuse parsed interfaces, copy raw gaps and expand bodies. Ignore braces inside comments and quotes. See [scanner and passes](architecture.md#shared-scanner).
- Keep type text and the few operations required for erasure, element access and field lookup. The call table can keep lowered argument types and the source return annotation. Retain parameter modes in the definition for entry bindings. Skip general type equality, pointer compatibility checking and instruction result inference.
- Preserve the difference between an SSA value and a storage address. Resolve the destination, materialize the RHS once, then store. Reuse this machinery for calls, arguments, returns and conditions.
- Buffer the module in memory. Give the current function separate header, allocation, parameter initialization and body sections. Append literal globals in encounter order. Emit correct unoptimized IR. Leave optimization and linking to external tools.
- Follow the [code comment requirements](architecture.md#code-comments) even in the minimal translator.

## Source conventions

| Area | Bootstrap source can rely on |
|---|---|
| Structure | One UTF-8 `.xlls` root with module-level includes, balanced logical statements and predictable headers. Use managed multiline lists and trailing commas according to the spec |
| Types and signatures | Named `&type` fields, annotated pointers, fixed arrays, unbounded reference views, SSA and mutable parameters, `&ref` and `&unpack` |
| Storage | Explicit declarations, assignments, snapshots, addresses, indexing, dereferencing and member access. Supply the annotations required to expand them |
| Computation | Ordinary value-producing LLVM instructions, extended operands and nested materialization. No need for arithmetic opcode tables |
| Control flow | Structured arms and loops, negation, break, continue, [`&try`](language.md#boolean-propagation) in `i1` functions, `&ret`, native `ret` and `unreachable`. Avoid hand-written branches, phi nodes, switches or exceptional control flow mixed with generated blocks |
| Literals | Compile-time constants and enum members, byte characters, zero-terminated strings, slices and `&sizeof` on supported fixed-size types |
| Calls | Known fixed-arity direct signatures with ordinary calling convention. Supply reference addresses explicitly. Use ordinary LLVM for other calls outside shorthand |

Reserve `%xllc.` for generated locals, `xllc.` for generated labels and `@.xllc.` for generated globals in bootstrap input, including equivalent quoted names. Avoid clashes with explicit unpack names. Use deterministic per-function counters for locals and labels and a module counter for literals. Name every generated result, even a discarded non-void call. Python need not search arbitrary user IR for name collisions.

## Where the obligations differ

| Responsibility | Stage 1 Python | Stage 2 native |
|---|---|---|
| Valid bootstrap input | Correct deterministic translation | Same observable behaviour |
| Annotations and scopes | Track information needed to lower valid source | Enforce known compatibility, visibility and duplicate rules |
| Unknown fields and unusable calls | Fail when expansion cannot proceed | Explain the error, declaration and correction |
| Raw LLVM | Preserve supported source patterns | Preserve ordinary input, protect native contexts and handle collisions |
| Diagnostics | Fail fast, preserve assembler errors | Actionable source context from the first milestone, recovery where practical |
| Interface | Build only | [Native commands and diagnostics](tooling.md#stage-2) |

For example, Python may lower two incompatible pointer annotations to `ptr` on invalid input. The native compiler must reject a known mismatch in an ordinary assignment. An explicit local `&ref` can reinterpret an address in either compiler.

## Evidence of completion

1. Build the small valid fixtures and execute the relevant programs without optimization. Check driver failures without requiring a Python negative-language suite.
2. Once native sources exist, build and link native A using Python's bitcode. Run the native conformance tests.
3. Build and link B with A. Run the same tests with B and confirm it can rebuild. Compare **A's and B's** expanded IR for the same source and settings byte for byte. Python's generated IR may differ in naming and instruction sequence.

The first check is the initial Stage 1 delivery gate. The remaining checks establish self-hosting once Stage 2 exists. See the [milestones](implementation.md#stage-1--python-bootstrap).
