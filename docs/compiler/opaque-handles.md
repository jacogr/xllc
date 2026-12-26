<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Shared opaque handles

This [implementation plan](https://github.com/jacogr/xllc/issues/476) extends [module composition](modules.md) to repeated public opaque declarations. The native compiler shares public opaque types across providers. See [tooling](../tooling.md) for reference queries and provider attribution.

## Source contract

Repeating a public LLVM named opaque type across **distinct physical sources** asserts that the declarations describe one type in this compilation. Apply the same rule to includes, quoted imports, header imports and mixtures of these. No new syntax or platform registry is required.

For example, two self-contained providers can each describe the handle they need.

```llvm
; streams.xlls
%FILE = type opaque
declare ptr(%FILE) @tmpfile()
declare i32 @fclose(ptr(%FILE))
```

```llvm
; wide.xlls
%FILE = type opaque
declare i32 @fwide(ptr(%FILE), i32)
```

A caller can use both interfaces without naming the type.

```llvm
&import "streams.xlls" { @tmpfile, @fclose }
&import "wide.xlls" { @fwide }

; Set the orientation of a temporary stream and release it.
define i32 @example() {
    %file = @tmpfile()
    ; No stream exists on failure.
    &if icmp eq ptr %file, null {
        ret i32 1
    }
    %orientation = @fwide(%file, 1)
    %status = @fclose(%file)
    ret i32 %status
}
```

To write `~file: ptr(%FILE)`, select `%FILE` from either provider. Selecting it from both is unambiguous. Selecting only a function does not grant the spelling. A namespace grants only its qualified uses. A sibling caller cannot inherit another caller's selection.

The physical name is a contract. Independent libraries should use distinct LLVM names such as `%database.Handle` and `%graphics.Handle`. File-local namespaces cannot separate two equal physical names. The compiler cannot tell whether an author intended unrelated handles with the same name.

## Matching and emission

1. Recognize public native declarations whose right-hand side consists of the single token `opaque`. Compare ordinary named type keys using existing identifier handling. Preserve native handling of numbered slots. Ignore whitespace and comments, never match text inside strings.
2. Keep every authored declaration, source span, candidate and visibility bit. Pick one deterministic definition identity per eligible name. A type comparison uses this identity even inside nested pointers or generic arguments. Preserve the existing permission checks.
3. Check access against the occurrence visible at the use site. Prefer a local declaration, then follow existing include and import selection rules. Apply this to deferred signature checks, native type references and bodies. An unrelated first declaration cannot grant or deny access. Do not union providers' visibility rows.
4. Emit one definition at the first eligible output position and retain its source mapping. Suppress only the repeated declaration spans. Keep comments, surrounding native text and the mapping of later uses intact. LLVM still receives ordinary `ptr` operands.

Never coalesce by structural similarity. Different names remain distinct. Opaque versus concrete, managed, alias or trait declarations retain their conflict rules. Private and internal declarations receive no new equivalence. Repeated declarations in a single physical file remain errors even if another provider appeared first. Loading the same physical file twice still follows include-once rules.

Keep source inspection occurrence-based. Aggregate `inspect --refs` by type identity without double counting. Attribute `inspect --usage`, import suggestions and diagnostics to the provider that actually supplied the spelling. Preserve the existing JSON shape where possible.

Python only needs to suppress eligible duplicate output when composing controlled sources. No general visibility implementation or new handle assignment checker is required there.

## Layout and adoption

The pointer is sized. The object behind it has no known layout. Passing, returning, storing and comparing the pointer, forwarding it as a generic element and computing `&sizeof(ptr(%FILE))` are valid. Accessing a slot of type `ptr(%FILE)` through `ptr(ptr(%FILE))` is also valid. A further dereference would require the layout of `%FILE`.

Diagnose managed operations that require that missing layout, including by-value storage, indexing the object, size, alignment and generic layout arguments. Report the operation and declaration and suggest using a handle operation. Preserve native LLVM validation for raw instructions. Erasing an annotation to plain `ptr` can lose handle identity. These annotations convey neither ownership nor lifetime.

Review identity, navigation and bootstrap parity before converting stream positions in `stdio.h`. Preserve the existing lowered ABI. Introduce `%DIR` with [directory bindings](https://github.com/jacogr/xllc/issues/462). The [suggestion tool](https://github.com/jacogr/xllc-bindings-libc/blob/63fba4032c8e957dca7db03f38758150ccec2e83/docs/binding-suggestions.md) can reuse these public names even when an SDK exposes private layouts.

## Delivery

| Issue | Requires | Scope |
|---|---|---|
| [H1](https://github.com/jacogr/xllc/issues/477) | Independent | Coalesce public native opaque types without widening visibility |
| [H2](https://github.com/jacogr/xllc/issues/478) | H1 | Preserve opaque type provenance in inspect |
| [H3](https://github.com/jacogr/xllc/issues/479) | H1 | Deduplicate opaque declarations in the Python bootstrap |
| [H4](https://github.com/jacogr/xllc/issues/480) | H1 | Diagnose unsized opaque uses in managed operations |
| [H5](https://github.com/jacogr/xllc/issues/481) | H2, H3, H4 | Pilot typed FILE handles in stdio.h |
