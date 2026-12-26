<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Addresses, borrowing and typed storage

[Plan #511](https://github.com/jacogr/xllc/issues/511) follows [Y9](callable-plan.md#y9-read-only-access). The [language reference](../language.md) describes the current syntax.

## Select the object first

A path selects storage. Its consumer decides whether to read, write or borrow it. An explicit type applies once and does not itself force a load. Use `&addr(path)` when the address is the value wanted, including in native instructions. The result retains access permissions and origin.

```llvm
~count: i32 = 0
@increment(~count)
@increment(&addr(~count))
~p: ptr(i32) = &addr(~count)
&ref ~slot = ~p
&ref ~number = ~p[]
~number = 42
```

Here `@increment` takes `&ref i32`. The two calls pass the same address. Assigning to `~slot` replaces the pointer. Assigning to `~number` writes through it. Passing `~p` to `@increment` would select the wrong object. Suggest `~p[]` in the diagnostic.

- Borrow a matching path automatically at local bindings and managed reference arguments, including receivers, trait methods and eventually callbacks. Capture lexical bindings at registration. Evaluate receiver and argument paths only on selected cleanup exits. Use an earlier local reference to snapshot an address explicitly. Evaluate each path once, in source order. Ordinary pointer parameters take pointer values. Use explicit addresses in native LLVM.
- An SSA pointer, pointer result or explicit address already supplies an address. Accept opaque or unknown SSA when the required object type is independently known. Leave the physical check to LLVM. Reject known mismatches, direct null, undef or poison, and borrowed scalars or SSA aggregates without storage. Never invent a temporary to satisfy a borrow.
- `&const` protects the selected object shallowly. Preserve nested pointer qualifiers. A reference never grants write access or reinterprets an incompatible object. Apply the same checks to explicit and implicit addresses. No lifetime or non-null proof is implied.
- For `&ref T`, infer from the selected storage type or the known pointee of an address value. A local `~p: ptr` gives evidence for `T = ptr` when borrowing its slot. A plain SSA `ptr` supplies no pointee evidence. Complete missing information from other arguments, explicit type arguments or the immediate destination. Never peel extra pointer levels or infer a type by searching implementations.

## Interpret an operand once

| Form | Meaning |
|---|---|
| `%words: ptr(i32) = %bytes` | Checked destination. Refine an opaque pointer. Reject known `ptr(i8)`. |
| `%words = ptr(i32) %bytes` | Explicitly interpret the pointer value. Keep the original definition unchanged. |
| `i32 ~count` | Confirm the type and preserve the original storage, including read-only access. |
| `i32 %raw` | Assert an unknown SSA type for this use. Reject a known wider integer. |
| `T ~value` | Preserve an erased value of the same binder through its address. |
| `ptr(T) %raw` | Supply an element type, using the existing layout arguments when indexing. |

Resolve aliases first. Preserve storage only for the same object type or an unknown element completed by context. Changing a pointer slot's type produces a pointer **value**. It cannot provide a writable alias to the original slot under a different type. Dereference the result to select new storage. Preserve address space, read-only access and nested protection. Reject conflicting applications of the same generic header. Keep callback compatibility checks in FP. No scalar conversion, aggregate relabelling or new cast syntax.

Collect independent evidence first. Supply missing context to nested calls, validate the operand, then expose its interpreted type to the enclosing expression. For `@fill(ptr(T), i64, T)`, `@fill(ptr(i32) %bytes, 64, 42)` establishes `T = i32`. A final `i64 42` conflicts. Explicit `@fill<i32>` alone cannot reinterpret a known byte pointer. Keep discovery free of effects.

A checked SSA alias must remain usable in managed and native operands. Cover the existing failure where `%words: ptr(i32) = %bytes` from opaque `ptr` expands successfully but LLVM rejects a later use of undefined `%words`. Verify assembly, including a native use.

## Opaque storage and indexing

Only the last unknown dereference or index can take its element type from context. A local or SSA annotation, reference, parameter, return, typed address context or explicit operand can supply it. Do not retain that refinement on the base. With `ptr(ptr)`, the outer stride is known and the final index can use context. A plain `ptr` cannot supply both levels. Never guess an intermediate record layout.

```llvm
&ref ~word: i32 = %opaque[]
%opaque[~i] = i32 42
%opaque[~i] = i32 %raw
%opaque[~i] = i32 ~count
%opaque[~i] = i32 @next()
%opaque[~i] = i32 &(add i32 %x, %y)
%dst[~i] = T %src[~j]
```

Require an explicit RHS type for a write through an unknown element, even when the value has a known type. Discover the prefix without effects. Capture the destination and evaluate its indices once before the RHS. Reuse generic stride and overlap-safe copying. Independent binders never match by size. Reject construction of `T 42` or `T zeroinitializer` for erased T. Preserve normal by-value copy and ownership rules.

An index counts elements of the established base. For `ptr(i8) %bytes`, reject `i32 %bytes[~i]`. Use `(ptr(i32) %bytes)[~i]` for words. For a byte offset with unknown alignment, write `load i32, ptr &addr(%bytes[~offset]), align 1` or the corresponding native store. The caller must ensure sufficient accessible bytes. Ordinary managed accesses retain their ABI alignment requirements.

## Grouped roots

Recognize a balanced, complete typed operand followed by an existing path suffix in a managed operand position. Start with names and storage paths. Leave general grouping, call and instruction roots for later. Preserve raw LLVM groups, strings and comments.

```llvm
%kind = (%Token %opaque[~i])/kind
(ptr(%Token) %opaque)[~i]/kind = &Token::Identifier
&ref ~item = (ptr(%Array(%Token)) %headers)[~i]/data[~j]
%status = (%Result %result)/status
```

Reuse the existing path walk for discovery, queries and emission. Resolve the root before indices. Substitute each field's arguments as usual. The first example addresses a field without loading the complete record. An SSA aggregate uses extraction and cannot supply a field address. A pointer extracted from it can select storage. Preserve these distinctions for reads, writes, borrowing and `&addr`. No new expression tree or standalone grouped assignment form.

## Delivery and migration

| Step | Needs | Scope |
|---|---|---|
| [Y10](https://github.com/jacogr/xllc/issues/512) | Y9 | Add `&addr(path)` in both stages |
| [Y11](https://github.com/jacogr/xllc/issues/513) | Y10 | Preserve typed operands and fix SSA pointer aliases |
| [Y12](https://github.com/jacogr/xllc/issues/514) | Y11 | Resolve final opaque elements and typed generic writes |
| [Y13](https://github.com/jacogr/xllc/issues/515) | Y12 | Prepare reference bindings and replace view uses |
| [Y14](https://github.com/jacogr/xllc/issues/517) | Y13 | Unify automatic borrowing at calls and local bindings |
| [Y15](https://github.com/jacogr/xllc/issues/518) | Y14 | Support postfix paths on grouped typed operands |
| [Y16](https://github.com/jacogr/xllc/issues/519) | Y15 | Finish address migration and retire `[T]` views |

Keep Python build-only. Implement the subset used by compiler sources before adopting it. [Bootstrap read-only support](https://github.com/jacogr/xllc/issues/335) precedes the [R6 input pilot](https://github.com/jacogr/xllc/issues/202). Each step must build from source without a previous executable. Y9 changes spelling alone. The [S2 audit work](https://github.com/jacogr/xllc-bindings-libc/blob/63fba4032c8e957dca7db03f38758150ccec2e83/docs/binding-suggestions.md#delivery) can proceed independently after Y9.

**Review after Y13.** Check actual callers with `inspect --refs` and inspect the expanded addresses. Migrate ambiguous bindings while both compilers still understand explicit addresses.

| Existing intent | Transition | Final form |
|---|---|---|
| Borrow the function behind `~call/fn` | `&ref ~fn: %Function = &addr(~call/fn[])` | `&ref ~fn = ~call/fn[]` |
| Borrow the pointer slot | `&ref ~slot = &addr(~call/fn)` | `&ref ~slot = ~call/fn` |
| Interpret byte storage as a launch record | Capture an explicit `ptr(%Process.Launch)` value after checking length and alignment | Borrow its pointee or read through the pointer |
| Replace a typed data pointer during reserve | Explicitly interpret the slot address at the low-level boundary | Evaluate generic `&ref ptr(T)` separately to remove repeated erasure |

The count-free reference view `[T]` has been removed. Use `ptr(T) %items` for a fixed base, `~cursor: ptr(T)` for a movable cursor, `&ref ptr(T)` for a caller's pointer slot and a library slice for pointer plus length. Keep `[N x T]` as an LLVM array. No implicit decay. Pass `&addr(~items[0])` for the first element. For `@process.start`, borrow the actual `[3 x i32]` array. Use a typed pointer plus count for the two formatting functions. Adopt `ptr(&const %Str)` there when bootstrap supports it.

**Review after Y16.** Use `&addr(~x)` and `&addr(%p[i])` in place of the removed `&~x` and `&%p[i]` spellings. Update live examples, diagnostics, inspection and generators. Verify a clean build, `make verify`, `make test` and representative native IR passthrough. Then [FP1](callable-plan.md#delivery-and-reviews) can extract the signature. FP5 and FP7 reuse these rules for indirect calls. Keep callback target evaluation before arguments.

## Deferred packed records

[Future work #516](https://github.com/jacogr/xllc/issues/516) explores `%Header = &struct <{ version: i8, length: i32 }>`. Preserve LLVM layout. Carry possible byte alignment through embedded fields, fixed arrays and local aliases. Load an embedded pointer using the slot's alignment, then resume the pointee's contract. SSA extraction needs no load. Review address escape, forwarding and generic copies before permitting cross-function borrows of potentially misaligned fields. Avoid hidden copy-back.

A scratch experiment on Darwin ARM64 with LLVM 22.1.8 at `fb72dbb` changed 4,318 loads and 966 stores derived from reference parameters to `align 1`. The unoptimized machine code was identical. Optimized text grew by 44 bytes. This measured one compiler workload with no read-only parameters. It does not settle the reference ABI. No alignment changes gate Y or FP.
