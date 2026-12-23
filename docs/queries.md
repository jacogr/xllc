<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native type queries and operands

The native compiler supports [layout and length queries](language.md#local-type-and-length-queries) and [explicit LLVM type substitutions](language.md#explicit-native-types). This note describes their [implementation](native.md#matching-and-completion). Compiler sources still need the [bootstrap subset](bootstrap.md).

## One discovery path

| Form | Meaning | Evaluates the operand? |
|---|---|---|
| `&sizeof(X)` | Allocation stride in bytes from the target layout or incoming generic size | No |
| `&alignof(X)` | ABI alignment in bytes from layout or incoming generic alignment | No |
| `&len(X)` | Known logical element count | No |
| `&typeof(X)` | Resolved source type, lowered to its LLVM spelling only in native text | No |
| `&operand(value)` | LLVM type, a space and the materialized operand | Yes |

Size, alignment and length produce i64. Parse an explicit type, discover a storage or annotated SSA path, or decode a known literal. Keep the resolved type and optional byte descriptor. Walk fields with generic substitution, allow simple indices, explicit `[]` and address extraction. Validate names and index types without loads, generated names, GEPs, calls or moves. Reject effectful indices, calls and nested instructions inside unevaluated value queries initially. No inference from native opcodes.

For a bare `%Name`, all four queries look for a visible type and an in-scope SSA value. A match in both namespaces is ambiguous even when the types agree. Ordinary SSA names participate across the function even when the defining block appears later in the file. Condition bindings participate only inside their successful arm. An unannotated native result still contributes its name. If only that value matches, annotate the definition. Quoted and dotted identifiers retain LLVM naming rules. Capitalization has no semantic role.

For a type alias `%Row = &alias [4 x i16]` and parameter `%Row %input`, the following inputs resolve independently. The final column assumes an additional parameter named `%Row`.

| Form | Type input `%Row` | Value input `%input` | Shared name `%Row` |
|---|---|---|---|
| `&typeof` | `[4 x i16]` | `[4 x i16]` | Ambiguous |
| `&sizeof` | Array stride | Array stride | Ambiguous |
| `&alignof` | Array alignment | Array alignment | Ambiguous |
| `&len` | 4 | 4 | Ambiguous |

Use a distinct type alias to select a type when a parameter already has its name. Rename the parameter to query its value.

```llvm
%Buffer = &struct { data: ptr, len: i64, cap: i64 }
%Descriptor = &alias %Buffer

; The explicit alias resolves independently of the parameter.
define i64 @example(i32 %Buffer) {
    &ret &sizeof(%Descriptor)
}
```

`&typeof` in function-local type positions returns an ordinary canonicalizable type. Preserve the query span, generic parameter identity and nested access qualifiers. Independent storage inherits neither binding access nor ownership, initialization or cleanup. Taking an address preserves the source's access protection. Copying an owner still requires a valid transfer. Accept local declarations, SSA annotations, local references, nested type arguments and explicit generic calls. Defer signature and module-level value discovery and projections on types without an instance.

```llvm
; Derive local types without reading the first element.
~slot: &typeof(~items/data[0])
~address: ptr(&typeof(~slot))
~fresh = @arena.create<&typeof(~slot)>(&addr(~arena))
```

## Length

Use the outer extent of a resolved fixed array, including through aliases and fields. For `~m: [8 x [16 x i32]]`, `&len(~m)` is 8 and `&len(~m[0])` is 16. A `ptr([64 x i32])` requires `&len(~p[])`. Reject pointers without explicit fixed-array dereference, arbitrary records, materialized slices and bare generic T. Use `~text/len` for a record field. No hidden length argument.

For [known bytes](inputs.md#named-bytes), count decoded bytes including embedded zeroes, excluding the added terminator. `&len(&z"a\00b")` is 3. Size and alignment query the pointer or slice representation. A length-only reference requires no backing global. Accept `&const Size = &len(&Asset)` for named bytes or direct byte literals, resolving after byte declarations so forward references work. Reuse integer extent resolution via `[&Size x i8]`. Defer arbitrary constant expressions, type-dependent constant initializers and nested queries directly in array count syntax.

## Lexical aliases

```llvm
; Resolve aliases in order and preserve the original generic identity.
%Element = &alias &typeof(~items/data[0])
%Address = &alias ptr(%Element)
~scratch: %Element
~next = @arena.create<%Element>(&addr(~arena))
```

Resolve the RHS against the current environment before publishing. Retain the name, resolved type and site in a separate function-local alias array, searched backwards. Save the length beside binding marks and restore it after cleanup at each lexical exit. Function arena storage survives for the whole function. Native labels never open scopes. Sibling arms are independent.

Reject same-scope duplicates, module type or constructor collisions and unresolved forward references. Allow inner scopes to shadow an outer local alias. The outer alias remains visible in the inner RHS. Bare T and `%T` are distinct. Applications may use enclosing generic variables but local generic templates are deferred. Only managed type positions and explicit substitutions expand aliases. Never replace bare native identifiers by spelling.

## Native substitutions

```llvm
; Explicit markers preserve the surrounding native instruction.
%Index = &alias i64
%next = add &typeof(%Index) %current, 1
%wide = zext &operand(~small) to &typeof(%Index)
store &operand(~items/data[@next_index()]), ptr %destination
%ok = call i1 %callback(&operand(~ctx), &operand(&addr(~entry)))
```

Distinguish `&struct {` declarations from `&typeof(...)`. Reuse balanced spans and replacement edits outside strings and comments. Resolve aliases, erase annotations and substitute the static LLVM spelling, including in global initializers and already parsed type positions. Pure substitutions can appear in phi operands without inserting instructions. An unevaluated `&typeof` may resolve to bare T in a managed annotation or layout query. Reject it when a native spelling is requested. `ptr(T)` lowers to ptr, `%Array(T)` to its fixed header and `[16 x ptr(T)]` to an array of ptr. Reject bare T and arrays containing it by value. Recommend a pointer, byte offset or managed call as appropriate. Never substitute the indirect ABI pointer for T itself.

Inside functions `&operand` requests an independently materializable managed value. Evaluate exactly once in ordinary left-to-right order, capture bases before indices, then format the resolved LLVM type and operand together. An address avoids the final load. Require explicit annotations for unknown SSA values and context-only literals. Use L9 defaults otherwise. Preserve existing restrictions on placement, ownership and managed failure. Reject erased by-value operands and suggest `&operand(&addr(~item))` for an address or a managed by-value call. Leave attributes between type and value explicit, e.g. `ptr nonnull %p`. No C variadic promotions, implicit address extraction, call ABI inference or opcode changes. LLVM still validates the resulting instruction.
