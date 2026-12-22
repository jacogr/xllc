<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Stage 2 — inspect the compiler

The first native milestone is a compiler that can describe its own interfaces. Build it with Stage 1. Run both commands without invoking LLVM at inspection time.

On macOS and Linux with glibc, use `src/xllc.xlls`. Its [OS guards](inputs.md#host-guards) select the host platform before loading common code.

```sh
make
build/xllc inspect src/xllc.xlls
build/xllc inspect src/xllc.xlls --json
```

For fallible and optional functions, text inspection includes the result marker. JSON adds `outcome` (`fallible` or `optional`) and `return_range` covering the complete marked result. The nested `return` describes the payload alone. Hidden output and layout parameters stay outside the source parameter list.

Both renderers consume the [pass 1 index](architecture.md#pass-1--collect-interfaces) that later drives expansion. Keep declarations in source order with original file spans, source types, ordered fields, parameter names and modes, return types and declaration or definition status. Retain the header and optional body span. Skip balanced bodies even if their expressions are invalid. Report structural errors and invalid managed interfaces. See the [command contract](tooling.md#stage-2).

## Source layout

Create files as their responsibilities appear. Small related routines can share a file. Each file includes its direct dependencies. The build takes only the root and produces a single LLVM module.

```text
src/
  xllc.xlls          entry point, invocation lifetime and dispatch
  cli.xlls           arguments, options, help and version
  lib/               platform.xlls, str.xlls, arena.xlls, array.xlls, index.xlls, buffer.xlls, file.xlls, fmt.xlls, json.xlls
  source/            source.xlls, span.xlls, scanner.xlls, include.xlls
  diagnostics/       diagnostic.xlls, text.xlls, json.xlls
  module/            module.xlls, type.xlls, typedef.xlls, functions.xlls, collect.xlls, resolve.xlls
  commands/          inspect.xlls
```

Keep support routines independent of compiler state. The driver owns one invocation's options, memory, source files, diagnostics and module. Pass only the required state to lower-level routines. Borrow source bytes for strings and keep file IDs and half-open byte ranges for persistent locations. Keep the scanner independent of signatures and rendering.

## Compiler source conventions

These conventions apply to the compiler's own sources. They add no language syntax or access checks.

| Construct | Convention | Examples |
|---|---|---|
| Files and directories | Use snake_case. Keep a type with the routines that own it. | `lib/buffer.xlls`, `source/scanner.xlls` |
| Named types | Use PascalCase. Qualify subordinate types where it clarifies ownership. | `%Buffer`, `%Scanner.Delimiter` |
| Functions | Use a lowercase owner and snake_case operation separated by a dot. Add a qualifier for a group of related operations. | `@buffer.append_byte`, `@inspect.json.field` |
| Locals | Use snake_case. Use slashes for selected fields. Dots remain part of LLVM identifiers. | `~source_id`, `%next`, `~buf/len` |
| Generated names | Preserve the [bootstrap reservations](bootstrap.md#source-conventions). | `%xllc.1`, `xllc.end.1` |

Name functions for their logical owner even when the implementation spans files. For object operations pass the object first. Pass small immutable values such as `%Str` by value and mutable storage through `&ref`. For example, `@buffer.append(&~buf, %text)` takes the buffer address and a slice value.

Keep dependencies directed from commands to the module index, then to scanning and diagnostics, source storage and finally library routines. Diagnostics can render a source span without importing function definitions. Keep shared types with their owners and avoid relying on include cycles to supply undeclared dependencies.

### Linkage

Use ordinary external linkage for `@main` and intentional external interfaces, `internal` for shared compiler routines and `private` for implementation helpers and private constants. Retain the owner prefix even on helpers, for example `@buffer.grow` and `@arena.grow`.

All included files form one LLVM module. A helper marked `private` remains callable from another included file and its name must still be unique in the module. Respect that helper boundary by convention. Neither shorthand lookup nor inspection rejects a call on the basis of its source file.

Retain function linkage in the signature index independently of declaration or definition status. Both inspection formats report it in source order. Exercise an ordinary definition, an external declaration, an `internal` routine and a `private` helper in one fixture.

## Compilation context

The driver owns one `%Context` per invocation. Initialize it in its final storage and pass it by reference. Keep its address stable until destruction so workers can borrow individual fields. Use no mutable global state. Add fields as their implementations arrive, starting with the context at I5 and the module at I8.

```llvm
%Context = &type {
	options:     %Options,
	arena:       %Arena,
	inputs:      %Inputs,
	sources:     %Sources,
	diagnostics: %Diagnostics,
	module:      %Module
}
```

- Commands and phase entry points can take `&ref %Context ~ctx`. Pass specific subsystems or values to lower-level routines. Keep the current file, cursor, function, lexical binding marks, temporary buffers and rendering state local to the operation.
- A scanner borrows source bytes and a pointer to the diagnostics field. Bound its cursor to a file ID and byte range. Record failures using original spans. Resolve locations and render diagnostics while source buffers are still alive. Independent scanners can traverse nested ranges without disturbing their callers.
- Introduce a collector record only if the same dependencies recur across collection routines. Borrow the required subsystems, keeping traversal state local to the collector.
- Stable context fields do not guarantee stable addresses inside growable storage. A worker must respect the lifetime of each borrowed value.
- Use `&try` in fallible workers. The owning wrapper saves the worker result, reports diagnostics, releases separately owned storage and destroys the arena on either outcome before returning the result. Keep borrowed data alive until its last consumer has finished.

## Collections and stable references

Keep typed collection definitions beside their owners. Use `data: ptr(T)`, `len: i64` and `cap: i64` for a growable array of elements of type `T`. Share checked increment, capacity growth, byte-size multiplication and reallocation in `lib/array.xlls`. Pass the element stride from `&sizeof`. Keep typed indexing and insertion with the caller. Defer generics until actual implementations show which operations repeat.

| Lifetime and use | Representation | Reference to retain |
|---|---|---|
| Source descriptors, diagnostics and declaration order | Append-only contiguous arrays | Index. Never reorder or compact while IDs are live |
| Source bytes | Immutable storage independent of descriptor growth | Span or borrowed byte slice |
| Line offsets and delimiter stacks | Contiguous arrays | Index or depth valid for the active range |
| Shared function and named type records | Individually allocated in non-moving arena blocks | Typed record pointer. A growing array of references can move independently |
| Parameters and fields of a completed declaration | Fixed arena array and count | Ordinal within its owner |
| Temporary and output buffers | Resizable byte storage | Offset until reset |

After any operation that can grow an array, reacquire element addresses from its current base. In particular, keep the parent file ID across recursive inclusion. Check that the ID fits the span's file field before narrowing it. Keep growth tests small and force a resize while earlier references are still in use.

For balanced parameter and field lists, count elements with the shared scanner, allocate the exact array and fill it on a second traversal. Treat an empty list as zero elements and ignore a permitted final comma. For unpredictable counts, a reusable scratch array can be copied into the arena once complete.

## Slice formatting

Introduce `src/lib/fmt.xlls` in I5 and use it in the human diagnostic renderer. Keep it independent of compiler state, source maps and LLVM. `@fmt.write` appends to a caller-owned `%Buffer` using a compiler-authored `%Str` template, a borrowed `&ref [%Str]` argument view and an explicit count. Provide `@fmt.write1` through `@fmt.write4` with fixed local argument arrays. No variadic ABI or bootstrap extensions are needed.

Replace only exact `{}` pairs, in order. Copy all other bytes unchanged. Insert arguments by length without rescanning them, even when they contain braces or embedded zeroes. Pass a literal `{}` as an argument when needed. A placeholder count mismatch is an internal invariant failure. Convert numbers separately and keep JSON escaping in the JSON renderer.

Exercise a diagnostic such as `expected '{}', found '{}'`, verbatim arguments, ordinary braces and both mismatch directions. Later emission helpers can format a generated line under one source origin. Mixed-origin instructions still need separate mapped writes.

## Shared lookup index

I7a supplies `src/lib/index.xlls` for canonical source paths. I8 uses separate instances for declaration names and qualified compile-time constants. Preserve ordered arrays as the authoritative storage and always traverse them for emission and inspection. Leave small field lists, lexical bindings and sparse SSA definitions linear initially.

- Use `@str.hash` with 64-bit FNV-1a. Start at `14695981039346656037`, XOR each zero-extended byte and multiply by `1099511628211` with wrapping arithmetic. Hash exactly the slice length.
- Each entry borrows immutable key bytes and retains the hash and an encoded nonnegative ID. Store ID plus one, reserving zero for vacant entries. Empty keys, embedded zeroes and ID zero are valid. Keep generated keys such as qualified enum members and canonical paths in stable owner storage. Never retain scratch bytes.
- Start empty. Allocate 16 slots on first insertion and double before exceeding 75% occupancy. Mask the hash by capacity minus one. Probe linearly with wraparound and compare bytes on hash matches. Stop at an empty entry. No deletion is needed.
- Reserve for an expected element count with checked arithmetic. Reinsert occupied entries into cleared replacement storage using cached hashes. Publish only after success. Destroy only the table storage and restore its zero state.
- Lookup returns `-1` on absence. Insertion preserves the first ID and reports it for duplicates or `-1` for a new key. Use a separate failure status for allocation errors. The caller handles conflicts and retains source occurrences.

## Ordered declaration index

Use one append-only array of `%Decl` in expanded source order. The array index is the declaration ID. Keep the original name slice including its sigil, full source span, kind and the applicable typed payload. Allocate payloads in the compilation arena. Each carries its declaration ID for access to the name and location after array growth. Keep four nullable typed pointers on `%Decl`. Dispatch on `kind` and use the corresponding typed field directly. Only `@module.add` establishes these pointers. Leave all inactive fields null.

| Declaration kind | Active field | Payload |
|---|---|---|
| Function | `function: ptr(%Function)` | Signature, linkage, flags and parameter records |
| Type | `type_def: ptr(%TypeDef)` | Managed field records or native identity |
| Constant or enum | `literal: ptr(%Literal)` | Ordered symbol range |
| Global | `global: ptr(%Global)` | Source global classification from I12c |
| Raw | None | Skip during inspection |

Retain every occurrence, including conflicting interfaces, so diagnostics can cite both locations. Resolve names after collection. Check managed conflicts before using a signature. Leave native LLVM validity to LLVM.

Index managed spellings by declaration ID. `@module.find` returns an ID or `-1`. Typed wrappers such as `@module.find_function`, `@module.find_type` and `@module.find_global` return stable pointers or null for a missing or wrong-kind name. Check the kind since globals and functions share the `@` prefix.

Inspection and emission walk the same array. Retain ordered source fragments separately so pass 2 can copy raw gaps across include boundaries. Exercise forward references, missing names, conflicting interfaces and typed lookup after array growth.

### Constants and enums

Index `&const` and `&enum` occurrences in source order. Extend `%Decl` with a nullable pointer to a stable literal declaration record for these kinds. Leave the function and type pointers null. Keep each enum's members in declaration order with their names, spans and computed values. Use the [constant rules](language.md#compile-time-constants) for one module-wide lookup table, including forward references from earlier files.

Resolve interface uses such as `[&Buffer.InitialCapacity x i8]` and `[&Token::Width x i8]` against the complete table. Check declaration ownership when distinguishing an enum member from a standalone dotted constant. Preserve the original type spelling and use-site span alongside the resolved count. Leave uses in balanced bodies for expansion. Both inspection formats report constants and enum members with their values and original locations. Test an implicit member following an explicit value and a duplicate qualified key with both locations.

## Source type occurrences

Keep each occurrence's original span for inspection and diagnostics. In `typedef.xlls` keep the named definitions and ordered field records. Store the root `%Type` inline in each field, parameter and function result. Allocate each ordered `children` array in its final arena storage. Only arrays and vectors allocate a `%TypeSequence` with the original count span and resolved decimal extent. A parser taking `&ref %Type ~out` fills either location directly. Reserve kind zero for an unknown type. A known opaque pointer instead has pointer kind with no element.

Resolve each occurrence in its final storage before sharing it. A shallow copy would share nested records while duplicating the root's unresolved state. Treat resolved descriptors as immutable. Later bindings and expression results can borrow pointers to stable types. Never retain addresses into resizable arrays across growth. Give generated types storage lasting through their last use and preserve the originating expression span for diagnostics.

| Kind | Information and operations |
|---|---|
| Native | Retain LLVM spelling. Recognize specific cases such as `i1` and integer indices where needed. |
| Pointer | Retain the immediate element, absent for plain `ptr`. Lower to `ptr`. Each explicit dereference consumes one annotation. |
| Fixed array | Retain the count and immediate element. Recursively lower the element and index through the array object. |
| View | Retain the element only for a directly referenced `&ref` view. Index from the supplied base. |
| Named | Keep the original occurrence and resolve the base name after collection. Applied headers expose ordered `arguments` in JSON and retain the base as their LLVM spelling. Native named types have no XLLC field names. |
| Inline aggregate | Store one child per member in declaration order, including zero children for an empty struct. |
| Packed | Keep the braced structure as one child. Its outer wrapper remains distinct from an ordinary single-member struct. |
| Vector | Keep the element as one child, retain the scalable flag and compare the normalized count. |

Traverse children in order when resolving nested annotations. Inspection JSON retains the `aggregate` kind for inline structures, packed wrappers and vectors. Inline structures expose `members`, while wrappers expose `element`. Stop at a named definition's identity. Resolve its own fields independently so recursive pointer types terminate. Preserve forward references and distinguish a missing managed name from a native definition without named fields.

Keep the original alias declaration and each occurrence, including the spans of nested arguments. Resolve targets in declaration scope, including unused templates. Resolve arguments in caller scope before applying a template, so nested applications such as `%Id(%Id(i32))` are valid. Re-entering an unfinished target reports `alias_cycle` at the reference with the first declaration as a related location. Use the resulting type for comparison and lowering without replacing the written tree.

Separate structural equality from [assignment compatibility](language.md#annotation-propagation-and-compatibility). Restrict opaque refinement to the outermost comparison and retain pointer access. Compare nested annotations exactly through writable slots and allow weakening through protected pointers. Keep named applications invariant. Preserve unknown native spellings for LLVM. Leave layout to LLVM and defer interning.

### Finalized call interfaces

I9 retains the original span and a lowered `llvm: %Str` per representable type occurrence. Borrow unchanged source slices and static spellings such as `ptr`. Reconstruct changed compound types once into stable arena storage. Leave dependent spellings pending until resolution. A reference-only view has no standalone LLVM value spelling. Never cache scratch buffer addresses.

I10 keeps `abi: %Str` and `expected: ptr(%Type)` alongside each inline parameter type in its final fixed array. The ABI spelling is what the call emits. The expected descriptor constrains the source argument before erasure. The return type carries its own lowered spelling.

| Parameter mode | Expected argument | ABI spelling |
|---|---|---|
| Ordinary or mutable copy `T` | Borrow the inline `T` | Reuse `T.llvm` |
| `&ref T` | Arena pointer descriptor for `ptr(T)` referencing the inline type | `ptr` |
| `&const T` | Protected address `ptr(&const T)` of the original object | `ptr` |
| `&const [T]` | Protected address `ptr(&const T)` of the first element | `ptr` |
| `&ref [T]` | Arena pointer descriptor for `ptr(T)` referencing the view element | `ptr` |

I11 finishes dependent spellings after resolving symbolic counts and names, then freezes the descriptors before consumers borrow them. Finalization can occur as part of resolution. Avoid a separate whole-module traversal. Keep inspection spelling and locations intact. Check repeated access after scratch reuse and declaration array growth. Use function-lifetime storage for types synthesized during body emission.

## Native declaration inventory

In I12c, classify each source global during the existing pass 1 scan. Retain `%Global` with `decl: i64`, `kind: i32`, `status: i32` and `linkage: %Str`. Use `GlobalKind` (Unknown, Variable, Constant, Alias, IFunc) and `GlobalStatus` (Unknown, Declaration, Definition) with zero for unknown. Empty linkage denotes uncertainty. Reuse the parent declaration's name and spans. Defer global types, keyword and initializer spans. The frozen index remains independent of the emitter's staged backing data.

I12c exposes source globals in declaration order. Preserve the name and source ranges even when classification is incomplete. Recognize `global`, `constant`, `alias` and `ifunc` in the top-level assignment prefix. Report effective linkage and definition status only when established. Distinguish an explicit external declaration from a definition with default external linkage. Ignore apparent modifiers in quoted names, comments, nested groups and initializer bytes. Leave unfamiliar native syntax to LLVM.

Keep the existing text display for native named types. Preserve their original right-hand-side spelling and range for JSON, including opaque and packed forms. Omit managed field lists for native layouts. Both renderers cover the same source declarations. Omit global initializer contents and pass-2 backing globals. For example, `@message = private constant %Str &s"hello"` contributes one source global even when expansion later emits a separate byte array.

## Shared JSON writer

I12b provides `src/lib/json.xlls` independently of command schemas. A zero-initialized `%Json` owns one growable buffer and a pending-comma boolean. Every successful value renderer emits one complete value into that writer. A key, scalar or opening delimiter first emits a pending comma. Keys include the colon. Keys and opening delimiters clear the flag. Scalars and closing delimiters set it. A closing delimiter never takes a prefix. Callers pair containers correctly without a writer stack.

Provide object and array boundaries, keys, strings, signed and unsigned integers, booleans, null and dotted helpers such as `@json.field.string`. Reuse integer formatting. Escape keys and values identically, copying unchanged UTF-8 runs in bulk. Escape quotes, backslashes and control bytes including NUL. Replace malformed UTF-8 with U+FFFD without changing original source offsets. Finish compact documents with one newline. Propagate failures and discard partial buffers before publication.

I13 renders the inventory and diagnostics through this writer. V3 reuses the diagnostic renderer. Parse representative output in the Python runner with duplicate-key detection. Exercise nested and empty containers, omitted fields between siblings, escaping, malformed bytes and integer boundaries.

## Proposed increments

Start I1 after [B11](https://github.com/jacogr/xllc/issues/25). Each row builds on the previous one. Adjust PR boundaries as the code grows.

| ID | Deliverable | Focused evidence |
|---|---|---|
| [I1](https://github.com/jacogr/xllc/issues/26) | Native entry point, CLI, libc declarations, Make and CI | Replace the placeholder CI build. Build and run help and version. Explain incorrect usage. |
| [I2](https://github.com/jacogr/xllc/issues/27) | Slices and strings | Compare by content, slice and search length-delimited bytes including empty input. |
| [I3](https://github.com/jacogr/xllc/issues/28) | Arena, shared array growth and growable buffer | Grow without losing content, guard size arithmetic and release owned storage. |
| [I4](https://github.com/jacogr/xllc/issues/29) | File I/O, source storage and spans | Read a file and map offsets to lines and columns, including EOF. |
| [I5](https://github.com/jacogr/xllc/issues/30) | Diagnostic records, slice formatting and text rendering | Format messages from borrowed arguments. Locate and underline the offending text, explain the error and give a supported correction. |
| [I6](https://github.com/jacogr/xllc/issues/31) | Shared scanner | Handle quotes, comments, nested delimiters and multiline constructs. Locate unmatched openers. |
| [I7](https://github.com/jacogr/xllc/issues/32) | Source inclusion | Traverse shared and cyclic dependencies once in order. Preserve file locations and report missing dependencies with their include chain. |
| [I7a](https://github.com/jacogr/xllc/issues/52) | Shared lookup index | Exercise collisions, growth, borrowed keys and stable include IDs. |
| [I8](https://github.com/jacogr/xllc/issues/33) | Module index | Index definitions, declarations, constants and ordered enum members. Retain [lexical facts for expansion](architecture.md#lexical-facts-for-expansion). Skip balanced bodies containing invalid expressions. |
| [I9](https://github.com/jacogr/xllc/issues/34) | Source types and named fields | Retain source spans, field order and stable lowered spellings. |
| [I10](https://github.com/jacogr/xllc/issues/35) | Function signatures | Record linkage, parameter modes, external declarations, return types, shorthand eligibility, argument expectations, ABI spellings and header/prologue flags. |
| [I11](https://github.com/jacogr/xllc/issues/36) | Interface resolution | Resolve forward type and constant references and finalize call interfaces. Diagnose conflicting managed interfaces and duplicate keys with both locations. |
| [I12](https://github.com/jacogr/xllc/issues/37) | Human-readable inspection | Inspect the compiler root and check constants, enum values, linkage and representative interfaces from included files. |
| [I12a](https://github.com/jacogr/xllc/issues/78) | [Symbolic diagnostic codes](tooling.md#diagnostic-codes) | Cover located and unlocated errors, related spans, stable identifiers and [eight inline scalar facts](architecture.md#diagnostic-facts). |
| [I12b](https://github.com/jacogr/xllc/issues/82) | [Shared JSON writer](#shared-json-writer) | Check compact nested output, separators, escaping and integer boundaries before command integration. |
| [I12c](https://github.com/jacogr/xllc/issues/85) | [Native declaration inventory](#native-declaration-inventory) | Expose source globals and preserve native type spellings without interpreting initializers. |
| [I13](https://github.com/jacogr/xllc/issues/38) | JSON inspection | Document the schema. Parse one JSON document on success or failure and verify constants, enum values, linkage, locations, order, diagnostic codes, [typed data](tooling.md#structured-diagnostic-data) and exit status. |

Keep errors actionable from I1. I5 centralizes rendering as soon as source locations are available. Follow the [comment requirements](architecture.md#code-comments) in the compiler and test helpers.

## Build and tests

Use Make to translate the root with the Python bootstrap and link the bitcode with clang. Keep the executable at `build/xllc`. Keep `make test` running the existing bootstrap suite and add focused native checks through the existing runner. Small standalone programs under `tests/native/` can include the routines they exercise. Use the native CLI for end-to-end inspection tests. No separate library build or test language is needed.
