<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Stage 1 bootstrap contract

[Y1](syntax.md#delivery-and-gates) adds only the controlled paths, aggregate reads and enum references needed for the compiler source migration. Retain the current forms until cutover.

The Python translator has one customer, the controlled source of the native Stage 2 compiler. Translate valid bootstrap programs correctly. The [language specification](language.md) describes the user-facing compiler. Python need not diagnose every violation of that specification or generalize beyond this subset.

On macOS and Linux with glibc, use `src/xllc.xlls`. Its [guarded includes](inputs.md#host-guards) select the host platform before loading common code.

```sh
make build/version.txt
python3 bootstrap/xllc.py build src/xllc.xlls -o build/a.bc --depfile build/a.d
```

`build` is the only command. Read one root and its dependencies as one module, expand it in memory and invoke `llvm-as` to produce bitcode. Propagate tool failures. A short error with a source location when available is sufficient for translation failures. Do not recover from malformed input. Reject unsupported computational constructs. The controlled cleanup exception below applies only to building the intermediate compiler.

For [build metadata](tooling.md#compiler-version), Python supports the literal `&embed z"relative/path"` operand. Resolve it in the containing file during the include walk, record its dependency and lower its bytes to an escaped pointer literal. Slice embeds and byte queries remain native features.

The [G track](implementation.md#extension-plan-for-review) starts with recursive types and generic layouts. G4 and G6 reviews retained the pilots. The [G9 decision](https://github.com/jacogr/xllc/issues/107#issuecomment-7891971349) retains G1–G9. [F0](inputs.md#host-guards) adds only OS-guarded includes for the shared compiler root. The [optional Make depfile](inputs.md#reports-and-make) reuses the Python include walk and adds no language features. Keep B1–B11 as the baseline for live sources until each [adoption gate](native-plan.md#compiler-adoption-r) passes. Python may keep its own scratch storage until exit.

## G10 fallible results

The [post-G9 decision](https://github.com/jacogr/xllc/issues/108#issuecomment-7906393608) authorizes [G10](https://github.com/jacogr/xllc/issues/108) and the [R5 scanner comparison](https://github.com/jacogr/xllc/issues/201). Keep G10 tests in fixtures. Review R5 before changing live scanner code or starting G11. G12 requires a separate decision.

For concrete `!R`, including aggregates, return an `i1` status and pass a hidden output pointer first. For `!void`, return only the status. Lower `&ret` as success and `&fail` as failure. A false payload of `!i1` still reports success.

Allow `&try` on a complete managed right-hand side, including inferred bindings and SSA destinations, and in `&ret &try`. Evaluate the call once into private storage and publish only on success. Keep the temporary even for a direct return. [P3](https://github.com/jacogr/xllc/issues/195) demonstrated that a callee can write before failing. Preserve ordinary boolean propagation and negation.

Leave optional results, conditional bindings, nested value propagation, erased generic payloads and ownership outside G10.

## Bootstrap, intermediate and final

Every clean build starts from checked-in source, Python and the LLVM and host toolchain. Never require a previous XLLC binary, including after self-hosting. The build has three roles and two implementations. The Python bootstrap translates the controlled compiler source. Its output, linked as **intermediate A**, is used to build **final B** and verify the rebuild through the full native expansion, LLVM tools and linker. B is the compiler for users and routine rebuilds. The same native source implements A and B.

Python need not inject resource cleanup into A. Keep operations essential to successful compilation explicit, including flushing and closing output before another tool reads it, waiting for children, publishing files and restoring state. In bootstrap sources reserve deferred cleanup for effects safe to omit for the entire invocation. Check resource bounds even for repeated operations in loops. Descriptor exhaustion or a missing file close can still break the build.

| Proposed source feature | Minimum Python translation for A |
|---|---|
| Resource-only deferred call | Consume the complete statement without evaluating it. The compiler source author ensures omission is safe. |
| Ownership, moves and access | Erase checks, destructor scheduling and active flags where unused. Preserve reference passing, snapshots, value copies, successful results and required side effects. |
| Layout, storage, calls and control flow | Preserve computations, ABI agreement, evaluation order, status branches and failure propagation. |

This exception concerns cleanup **inside A**. A must emit the full native semantics when compiling B, including cleanup and transfer logic. Python must preserve the code that generates those instructions. Never strip cleanup from the program A emits. Test this distinction with a small native input whose cleanup changes an observable counter and is emitted identically by A and B. Keep that input out of the Python behaviour-parity suite.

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
| Valid bootstrap input | Deterministic translation under the controlled contract | Same observable behaviour on the shared subset |
| Annotations and scopes | Track information needed to lower valid source | Enforce known compatibility, visibility and duplicate rules |
| Unknown fields and unusable calls | Fail when expansion cannot proceed | Explain the error, declaration and correction |
| Raw LLVM | Preserve supported source patterns | Preserve ordinary input, protect native contexts and handle collisions |
| Diagnostics | Fail fast, preserve assembler errors | Actionable source context from the first milestone, recovery where practical |
| Interface | Build only | [Native commands and diagnostics](tooling.md#stage-2) |

For example, Python may lower two incompatible pointer annotations to `ptr` on invalid input. The native compiler must reject a known mismatch in an ordinary assignment. An explicit local `&ref` can reinterpret an address in either compiler.

## Evidence of completion

1. Build the small valid fixtures and execute the relevant programs without optimization. Check driver failures without requiring a Python negative-language suite.
2. Once native sources exist, build and link intermediate A using Python's bitcode. Exercise the build path and check that A emits native cleanup when adopted.
3. Build and link final B with A. Run native conformance tests with B and confirm it can rebuild. Compare **A's and B's** expanded IR for the same source and settings byte for byte. Python's generated IR may differ in naming and instruction sequence.

The first check is the initial Stage 1 delivery gate. The remaining checks establish self-hosting once Stage 2 exists. See the [milestones](implementation.md#stage-1--python-bootstrap).
