<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Staged implementation plan

Stages identify the two compilers. Each milestone includes focused tests and follows the [function and branch comment requirements](architecture.md#code-comments). Record the LLVM tools used when reporting results.

## Stage 1 — Python bootstrap

The [bootstrap contract](bootstrap.md) defines the scope of these eleven increments. Use a single standard-library Python translator and the [build-only interface](tooling.md#stage-1). B8 integrates the original subset. B9 through B11 extend it for the first native workload. The two native builds are a later gate.

| ID | Depends on | Deliverable | Acceptance evidence |
|---|---|---|---|
| [B1](https://github.com/jacogr/xllc/issues/2) | — | Bootstrap driver and build infrastructure | Build one native LLVM fixture and run it through the minimal test harness. |
| [B2](https://github.com/jacogr/xllc/issues/3) | B1 | Source scanning and declaration indexing | Keep declaration, header and body spans. Exercise balanced multiline input and raw gaps. |
| [B3](https://github.com/jacogr/xllc/issues/4) | B2 | Types and function headers | Lower annotated signatures and named fields, including forward references. |
| [B4](https://github.com/jacogr/xllc/issues/5) | B3 | Variables and materialization | Buffer functions, hoist slots and evaluate initializers and nested instructions once. |
| [B5](https://github.com/jacogr/xllc/issues/6) | B4 | Storage access and references | Exercise aliasing, indexing, unpacking and the difference between pointer and array views. |
| [B6](https://github.com/jacogr/xllc/issues/7) | B4 | Structured control flow | Run loops and conditionals without double terminators or empty final merge blocks. |
| [B7](https://github.com/jacogr/xllc/issues/8) | B4 | Literals and allocation size | Check byte lengths, slice backing and LLVM-computed allocation size. |
| [B8](https://github.com/jacogr/xllc/issues/9) | B5, B6, B7 | Shorthand calls and integration | Build and execute the scanner and buffer examples with expected results 2 and 42. |
| [B9](https://github.com/jacogr/xllc/issues/19) | B8 | [Boolean propagation](language.md#boolean-propagation) | Exercise both outcomes, negation and a side effect proving single evaluation. |
| [B10](https://github.com/jacogr/xllc/issues/20) | B8 | [Source inclusion](language.md#source-inclusion) | Build a diamond with a cycle, relative aliases, cross-file forward references and a final comment without a newline. Check missing-file failure. |
| [B11](https://github.com/jacogr/xllc/issues/25) | B10 | [Compile-time constants and enums](language.md#compile-time-constants) | Exercise qualified names, cross-file forward uses, numbering, character and boolean literals, array bounds and untouched comments and strings. |

B3 records parameter modes. B4 emits mutable copies and B5 binds references and extracts named fields. B5, B6 and B7 share B4's operand machinery but can be tested independently. Keep the test runner small and use valid inputs throughout.

### Required regressions

The original Python experiment exposed two failures. Carry these forward as focused tests even though the old syntax has changed.

1. Initialize `~flag: i1 = true` and branch on `&if ~flag {`. The branch must consume a loaded `i1`. Exercise `!~flag` and reevaluation inside a loop too.
2. Return from both arms of a final conditional. The function must assemble without a stray merge block. Add cases with an earlier fallthrough arm in an `&elif` chain, an absent else, and a loop body split between break and continue.

Keep routine [shared tests](tooling.md#shared-tests) small. Test a discarded non-void shorthand result before `%0`. Reserve the raw `switch` with an adjacent empty case list, invalid-program rejection and detailed diagnostics for native coverage. Use selected round trips or optimized execution for structural regressions.

## Bootstrap workload

Before translating the compiler, exercise the subset with small XLLC programs that can become Stage 2 support routines.

| Workload | What to establish |
|---|---|
| Slices and growable buffers | Compare length-delimited input, append bytes and numbers, handle an empty slice, growth, allocation failure and size overflow |
| Source scanner | Track byte offsets and line starts, preserve quotes, distinguish comments and identify balanced arguments |
| Symbol tables | Look up names by content, resolve a later declaration, restore lexical scope and avoid stale pointers after growth |
| Driver and file I/O | Read input, report a located error, process `argv`, write expanded text and surface failures |

Use ordinary LLVM declarations and libc where appropriate. Source slices borrow from a buffer kept alive through emission. Use the [shared lookup index](inspect.md#shared-lookup-index) for paths, module names and constants. Keep small local tables linear. No standard string type, mandatory allocator or runtime dependency for user programs follows from these choices.

## Stage 2 — native compiler

Start with the [native inspection plan](inspect.md). Deliver both text and JSON inspection before expanding function bodies.

1. Establish source spans and [actionable diagnostics](tooling.md#diagnostics) with the first native routines. Translate declaration collection, source type lowering and signature lookup. Exercise `inspect` on readable interfaces with an incomplete implementation. Check Stage 2 rejection reasons and guidance against the language specification.
2. Translate function expansion, storage resolution, calls, control flow and output. Expose `build`, `check` and `expand` plus JSON reports for `check`. Run shared valid inputs through both implementations and negative language cases through Stage 2. Compare behaviour across implementations. Python output need not match native IR text.
3. Build the complete Stage 2 source using Stage 1 and a fixed LLVM toolchain and linker. Call this executable **intermediate A**. Apply the [controlled cleanup exception](bootstrap.md#bootstrap-intermediate-and-final). Record source revision, target, tool versions, flags and input order under `build/`.
4. Use A’s `build` to produce bitcode and link **final B** with the same tools. Run A and B’s `expand` on that source without Python. Compare the expanded LLVM text emitted by A and B byte for byte. Investigate differences before claiming a stable bootstrap. Binary equality is a separate reproducible-build check because linkers may embed build-specific data.
5. Run the native suite with B and confirm it can produce a working compiler again. The release compiler must run without the Python bootstrap. Retain the bootstrap and its fixtures for future rebuilds.

## Expansion after inspect

Start E1 after [I13](https://github.com/jacogr/xllc/issues/38). Each subsequent issue depends on the preceding one. Use the resolved [inspection index](inspect.md) and shared scanner for `build/xllc expand input.xlls`. Until a feature lands, diagnose unsupported extensions and leave existing output files intact.

| ID | Deliverable | Focused evidence |
|---|---|---|
| [E1](https://github.com/jacogr/xllc/issues/59) | Command and source traversal | Preserve ordinary LLVM byte for byte, including final newline state. Check stdout and `-o`. |
| [E2](https://github.com/jacogr/xllc/issues/60) | Module lowering | Compose includes, substitute symbolic literals and lower named types and external signatures. |
| [E3](https://github.com/jacogr/xllc/issues/61) | Function emission | Exercise entry labels, ordered output sections, generated name collisions and isolation after failure. |
| [E4](https://github.com/jacogr/xllc/issues/62) | Bindings and scopes | Track SSA annotations, mutable parameter copies, references and unpacking. |
| [E5](https://github.com/jacogr/xllc/issues/63) | Scalar storage | Hoist allocations while preserving initializer execution sites. Check loads, stores and addresses. Diagnose mixed native branches when region safety cannot yet be established. |
| [E6](https://github.com/jacogr/xllc/issues/64) | Operand rewriting | Exercise [native operand policies](language.md#native-llvm-compatibility), nested instructions and single evaluation. |
| [E7](https://github.com/jacogr/xllc/issues/65) | Pointers and arrays | Exercise explicit dereferences, fixed arrays, views and index widths. |
| [E8](https://github.com/jacogr/xllc/issues/66) | Fields and local references | Resolve nested paths, field ordinals, snapshots and explicit reinterpretation. Add [string-list facts](tooling.md#structured-diagnostic-data) for available fields. |
| [E9](https://github.com/jacogr/xllc/issues/67) | Calls and returns | Use collected signatures, check argument evaluation order and retain result annotations. Exercise discarded calls. |
| [E10](https://github.com/jacogr/xllc/issues/68) | Conditionals | Exercise negated conditions, chained arms, native labels, multiline `switch` and [native region checks](architecture.md#native-branch-regions) in both directions. |
| [E11](https://github.com/jacogr/xllc/issues/69) | Loops and propagation | Exercise loop-local native switch dispatch, rejected jumps across loop boundaries, nested break and continue targets and early `&try` returns. |
| [E12](https://github.com/jacogr/xllc/issues/70) | Literals and allocation size | Check bytes, strings, slices, managed globals and LLVM-computed sizes. |
| [E13](https://github.com/jacogr/xllc/issues/71) | Integration | Expand the compiler, assemble and link externally, then compare expanded compiler IR across native generations. |

Discard failed function output and any associated literal globals. Retain diagnostics and resume at the next indexed function when safe. Withhold output on failure. Preserve source origins through reordering. Use [mapped output sections](architecture.md#mapped-output-sections) and check exact and generated origins after hoisting.

Reuse applicable bootstrap fixtures through the existing runner. Assemble native expansion externally and compare execution results. Check structural properties and actionable failures where execution alone is insufficient.

E13 uses external `llvm-as` and `clang` to test the expanded compiler. Keep tool invocation in the test harness until the verification track.

## Verification and self-hosting

Share module preparation and emission across `expand`, `check` and `build`. Keep LLVM integration at the external tool boundary. For optimized execution tests set the intended target layout before layout-dependent passes run. In I7 the LLVM 16 source fixture failed under standalone `opt -O2` with a 20-byte `%Span` stride instead of the host’s 24 bytes. Use the target toolchain’s layout and avoid hardcoded host sizes.

| ID | Deliverable |
|---|---|
| V1 | Select a host root and implement [synchronous execution](architecture.md#v1-host-selection) with captured stderr and structured failures. |
| V2 | Verify with `check`. Map located assembler diagnostics where possible and label unmapped generated IR. |
| V3 | Render `check --json` with the same errors and exit status. |
| V4 | Produce verified bitcode with `build` and protect existing output on failure. |
| S1 | Build intermediate A with Python and final B with A through `make bootstrap`. |
| S2 | Compare native expansions, test B and verify another rebuild. |
| S3 | Use the native compiler for ordinary development and retain the Python bootstrap. |

## Extension plan for review

The [language and ABI design](extensions.md) and [ownership design](ownership.md) describe the destination. The split below is a proposed cut for review before opening issues. B1–B11 already build the current compiler. No new syntax is a prerequisite for the existing E, V or S milestones. Keep the existing source buildable until **both** implementations can expand each newly adopted construct. Change the translators before migrating compiler sources. Keep Python build-only, the Make workflow small and native diagnostics actionable.

### 1. Bootstrap essentials

The hard requirement is that intermediate A can build final B with full native semantics. Python can omit dispensable cleanup in A. For the proposed typed allocation and growth pilot, start with the following narrow dependency chain. If those two operations do not justify a Python extension, retain explicit layout parameters and the existing bootstrap.

| Order | Smallest useful change | Focused evidence |
|---|---|---|
| Type handling | Parse recursive managed shapes, retain native spellings and handle explicit layout queries. Preserve the existing ABI for ordinary code. | Expand the compiler unchanged. Round-trip nested pointers, views and a fixed array. Check stride and alignment with the target layout. |
| Generic functions | One or more declared variables, erased pointer and reference parameters, annotated pointer results where needed and inference from informative arguments. Forward two scalars per variable. | Allocate one record by explicit type. Grow a pointer array. Check opaque first argument, missing evidence and reversed forwarding. |
| Pilot and parity | Reuse current boolean status and explicit output slots where convenient. Keep ordinary LLVM for copies and operations that lack syntax. | Compare allocation and growth behaviour with existing helpers, including failure. Inspect the compiler root and compare native rebuild output when available. |

Use [function parameters](../src/module/functions.xlls) and [binding growth](../src/module/bindings.xlls) as the comparison. With the existing boolean convention both can infer T from an address, so even explicit generic arguments can wait if these are the only adopters.

```llvm
; Current allocation and failure check, shown as a design fragment.
~arg.expected = @arena.alloc(~parser.arena, 1, &sizeof(%Type))
&try icmp ne ptr ~arg.expected, null

; Alternative with &ref ptr(T) as the final output parameter.
&try @arena.create(~parser.arena, &~arg.expected)

; Infer the stride from the address of the typed data pointer.
&try @array.reserve(&~bindings.data, &~bindings.cap, ~bindings.len, 1)
```

Keep a raw allocator behind the typed wrapper. The [current arena](../src/lib/arena.xlls) supports alignment up to eight bytes. It must honor the requested alignment or reject the request before publishing a result. Test zero stride and unsupported alignment for growth as well as allocation. The realloc-based growth helper cannot promise arbitrary alignment. Reject unsupported requests before changing the old pointer or capacity. Include no full expression checker, alias analysis or implementation-body ABI inference in this group.

### 2. Bootstrap conveniences

Select independently by repeated use in compiler sources and measured translator complexity. Each row has an existing fallback. The first two candidates address current resource cleanup and repeated collection wrappers directly.

| Candidate and dependency | Why include it | Test and fallback |
|---|---|---|
| Recognize resource-only defer and ownership syntax | Allow native cleanup in compiler sources without Python cleanup injection | Explicitly perform essential effects. Verify cleanup order on failure, continue and break through A and B. |
| Fixed-layout generic collections on recursive types | Share array headers and infer from empty collections | Check field substitution, erased-base calls and a pointer element. Retain concrete headers and raw reserve otherwise. |
| Transparent aliases, destination inference and convention-based receivers on known interfaces | Shorten repeated nested types and first arguments | Check alias cycles, one receiver evaluation and unknown destinations. Use explicit type arguments and direct calls otherwise. |
| Erased indexing, address copies and aligned locals on layout pairs | Enable swap and generic element movement | Check overlap, zero size, signed indices, repeated initialization and an over-aligned slot. Use explicit byte operations otherwise. |
| Shallow input references and persistent pointer access on typed paths | Protect borrowed bytes and input records | Check direct writes, nested weakening, view extraction and protected receiver calls. Retain documented read-only conventions otherwise. |
| Limited local inference and indirect values on typed operands | Preserve value snapshots and reduce output boilerplate | Check aliasing, argument order and a concrete SSA destination. Keep typed locals and explicit output references otherwise. |
| Fallible and optional returns on hidden outputs | Separate absence from failure and keep success bindings scoped | Check false payload, missing key, EOF and scanner failure. Retain boolean propagation with explicit outputs otherwise. |
| Minimal traits and concrete adapters after access and signature support | Share hash and equality across key types if a second key type is needed | Exercise collisions and mixed value/reference implementations. Existing string index or ordinary callback tables suffice otherwise. |

Keep conservative output temporaries first. Combine generic values, traits or conditional ownership only when callers actually need them. A successful isolated prototype alone does not require migrating the compiler.

### 3. Stage 2 language extensions

Mirror the adopted bootstrap subset first. For every adopted feature implement full native validation, source-preserving inspection, mapped lowering and specific diagnostics. Keep native-only features out of the compiler sources while Python must still build them.

| Work | Prerequisite and acceptance |
|---|---|
| Remaining generic, access and call features from group 2 | Use existing index and emitter. Check incompatible bindings with both origins, precise argument evaluation, no permission recovery through erasure and native ABI compatibility. |
| Behaviour and library integration | Add outstanding trait validation, explicit receiver registration and selective visibility after interfaces stabilize. Test duplicate registrations and external signatures. Use ordinary library functions for slices and maps. |
| Structured cleanup and ownership | Complete lexical exits and native edge checks before synthetic destructors. Introduce whole-local moves, owning results and unconditional parameters before provisional acceptance. Verify retry, multiple transfers, use after a branch and exactly-once destruction. |
| Owning collections | Exercise the explicit destruction-aware API with owned buffers and borrowed arena pointers. Decide wrapper versus explicit operations before automating nested destruction. |

Keep combined fallible optionals, arbitrary call chaining, specialized code generation, partial moves, full borrowing, implicit recursive destruction and broader trait machinery as separate future questions. They have no scheduled implementation group. The optional third layout argument is excluded from the agreed ABI.

### Stage 1 review

Before splitting work into issues, compare the cost of the allocator and growth pilot with the existing explicit helpers. Decide which cleanup statements can safely be skipped inside A, whether any source actually needs generic applications beyond pointer annotations, and which remaining conveniences have a second concrete use. Run focused tests through the existing harness and preserve the [native rebuild checks](#verification-and-self-hosting). Do not require a separate benchmark suite or a new Python command.

## Deferred decisions

- Revisit unions after self-hosting using the four typed `%Decl` payload pointers as a concrete example. Explore overlapping pointer storage and checked tagged access separately. General members would require size and alignment rules. Keep I12c on ordinary typed fields.

- Before V1, weigh a limited OS-only guard on includes against the two explicit roots. A provisional single-line `&cfg(os = "darwin") &include "lib/platform/darwin.xlls"` lets the bootstrap reuse the existing include matcher. Restrict it to known OS names and skip disabled files before opening or registering them. Both compilers must agree on the selected OS when expanding themselves. Native builds can default to the host while host and compilation target coincide. Keep explicit roots unless both implementations stay small.
- Defer wider `&cfg` support until after self-hosting. Consider architecture and ABI selectors and whole declarations, constants and definitions. Evaluate against the compilation target and exclude disabled items before indexing, resolution, inspection and emission.

- Consider `&scope { ... }` for explicit case-local lifetimes and future cleanup. Native labels remain independent of lexical scope. When `&defer` lands, start a fresh region at registration and revisit native exits that could bypass cleanup.
- Explore array argument shorthand such as `@fmt.write(&~out, %format, [%a, %b])` for an adjacent view and count. A possible lowering fills a temporary fixed array left to right and passes its base and length for the call. Settle empty arrays, inference and lifetime rules before adopting syntax. I5 uses explicit wrappers.
- Defer `&offsetof`, value-based size queries, language-level test discovery and native linking in the compiler driver.
- Revisit `&for`, `&switch` and short-circuit conditions against real scanner or dispatch code. Use `&while true` for unconditional loops. Leave implicit dereferencing, slice ranges and bounds checks out of the initial subset.
- Keep byte-prefix literals, interpolation, user macros, general infix expressions and whole-program inference out until workloads justify them. String manipulation belongs in XLLC libraries initially.
- Keep arbitrary indirect, variadic and special-ABI calls in LLVM. Modules, separate compilation, direct bitcode emission and LLVM parser modifications are outside the bootstrap.

### Embedding files and importing C declarations

Revisit `&embed` after E12 if a real binary asset needs to ship with a program. Resolve paths relative to the containing file as for `&include`, track the file as a build dependency and preserve every byte, including embedded zeroes. Reuse E12’s backing globals. A byte slice with an explicit length would work for text and binary data alike. Decide separately whether to offer zero termination. Keep the compiler’s own sources usable by the Python bootstrap.

For now, use `&include` with curated declarations like [libc.xlls](../src/lib/libc.xlls). After self-hosting, ship maintained bindings grouped by C header and target so projects can reuse them. Start with **explicit selective imports**. The spelling is provisional.

```llvm
&include-c <stdlib.h> exit
&include-c <stdio.h> fopen, fclose
```

Pass 1 looks up each requested name in the bundled declarations for the target. Register only those symbols in the signature table and emit each declaration once across the module. The first line alone adds just `@exit`. Diagnose missing names at the import and point to both sites for conflicting declarations. Defer whole-header imports and automatic selection based on uses.

Embedding could package the bindings with the compiler. If maintaining them becomes costly, try a separate Clang-based generator that writes reviewable `.xlls` for a given target, header search path and set of defines. Flag unsupported macros, layouts and calling conventions for manual binding or a C wrapper. Importing arbitrary headers would still require a C frontend and the appropriate target headers. Both features remain outside the expansion track.
