<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Callable signatures and function pointers

This is a plan for [typed callbacks](https://github.com/jacogr/xllc/issues/498). The [language reference](language.md) describes the current compiler. The examples below use the proposed spelling. A successful build of a callback today proves very little about its type. The compiler can erase the annotation while treating the function type inside it as native text.

## Decision record

| Status | Decision or evidence |
|---|---|
| Delivered | [C8–C15](bindings-plan.md) provide embedded headers, compiler adoption, standalone packaging and catalogue inspection. [H1–H5](opaque-handles.md) provide shared opaque handles and typed streams. |
| Delivered | [S1](https://github.com/jacogr/xllc/pull/496) recovers recursive Clang types. The [B0 evidence](https://github.com/jacogr/xllc/issues/453#issuecomment-7942849091) still needs native Linux audit runs. Cross-target probes cover a different question. |
| Agreed | Use `&const` for read-only access. Keep `&ref` writable. Share a source signature across functions, trait slots and callback types. |
| Proposed for review | Directional callback checking, explicit erased C boundaries, indirect shorthand and the library pilot below. |
| Open before FP1 | Embed the signature in functions and methods, or give all consumers stable arena pointers. Measure copy cost, allocations and lifetime constraints before choosing. |
| Open before FP4 | Specify which pointer contracts guarantee valid storage for a borrowed implementation. Matching LLVM pointer types alone provides no such guarantee. |

## Y9 read-only access

[Syntax Y9](https://github.com/jacogr/xllc/issues/497) replaces the read-only marker `&in` in one migration. The old spelling retires. Preserve the existing semantic input mode, shallow access rules and inspection data.

```llvm
&const Limit = 42

define i1 @within(ptr(&const i32) %p) {
    &const ~value = %p
    &ret icmp sle i32 ~value, &Limit
}

define i32 @read(&const i32 ~value) {
    &ret ~value
}
```

The module collector recognizes a constant name. The local parser recognizes a storage binding. A local `&const ~value: i32 = %address` binds existing storage and requires an address. It never creates an immutable copy of an integer literal. Local compile-time constants remain outside scope. Until Y13 migrates compiler views and Y16 retires them, apply the same qualifier to views, opaque pointers, nested pointers and trait parameters. Protect the addressed slot at the marked depth. A pointer read from that slot retains its own permissions.

Keep Python's constant collection intact. [Bootstrap read-only support](https://github.com/jacogr/xllc/issues/335) stays deferred until compiler sources need it. Preserve a clean source build without a previous executable.

## Shared signature

Extract the source contract carried by `%Function` and the full function record embedded in `%Method`. Keep the result type and span, outcome, ownership, parameter array and count, variadic flag, owned generic binders and supported ABI facts together. Keep declaration identity, linkage, body, generated names, prologue and implementation metadata with their owners. Store the dispatch context, slot and evaluated target separately from the contract.

Reuse `%Parameter` with its authored mode, passing convention, type and effective expected address. Unnamed callback parameters can have empty names. A populated expectation may point into its own record. Allocate at a stable address and repair dependent pointers when substituting a copy. Function types are unsized and can reference a signature indirectly, breaking the recursive layout dependency with `%Type`.

Share type traversal while retaining distinct operations for exact redeclaration equality, directional callback compatibility and trait implementation matching. Preserve existing trait adapters. Reuse an unchanged signature. When needed, materialize a substituted signature in the arena appropriate to its lifetime. Never mutate the declaration or retain function-local evidence in permanent records.

## Generic parameters and compatibility

```llvm
&generic T
%Compare = &alias ptr(i32 (&const T, &const T))
```

The alias owns `T`. Its callback references that binder. Instantiating `%Compare(i32)` yields a two-address function with no hidden layout arguments. A trait method similarly references its trait's `Self`. A generic implementation that owns binders receives size, alignment and any bound tables even when its visible parameters look identical. Use a concrete wrapper before passing that implementation to C.

Check the physical ABI first, including arity, variadic status, calling convention and relevant attributes. Preserve exact scalar types. For a supplied implementation, check each argument from contract to implementation and the result from implementation to contract.

| Contract offers | Implementation requires | Proposed outcome |
|---|---|---|
| `&ref T` | `&const T` | Accept read-only use of writable storage |
| `&const T` | `ptr(&const T)` | Accept the address while retaining its permissions |
| `&const T` | `&ref T` | Reject acquired write access |
| `ptr(&const)` | `ptr(&const i32)` | Reject an unsupported element assumption |
| Possibly null pointer | Borrowed object | Require evidence of valid storage or an explicit wrapper |

Normalize address modes for comparison and inference only. Preserve authored modes for invocation, diagnostics and inspection. Writable nested slots require exact child types. Never erase protected children or infer a borrow from an indirectly passed by-value parameter. Collect exact evidence from the base and callback before contextual completion. Diagnose conflicting evidence at both arguments.

## Invocation and library boundary

Resolve direct names, indirect operands and trait slots into a signature and a target. Discover types without emitting effects. Materialize the target exactly once before arguments, then evaluate arguments left to right. Reuse automatic borrowing and explicit `&addr(path)` from the [storage plan](storage-operands.md). Start with `%compare(~a, ~b)` and `~compare(~a, ~b)` for reference parameters, then support fields and indexed targets. Preserve raw LLVM for unsupported forms. Inspection can distinguish a dynamic call without claiming a statically known callee.

A C comparator for `qsort` receives two `ptr(&const)` arguments. Interpret addresses explicitly with local read-only bindings, or use a library wrapper that connects the base, element size and comparator type. Keep that deliberate native call inside the wrapper. Pilot `qsort` and `bsearch` on integers and non-owning records before considering compiler adoption. No assumption about relocation of owning elements follows from these examples.

## Delivery and reviews

| Step | Requires | Scope |
|---|---|---|
| [FP1](https://github.com/jacogr/xllc/issues/499) | [Y16](storage-operands.md#delivery-and-migration) | Extract the shared %Signature record |
| [FP2](https://github.com/jacogr/xllc/issues/500) | FP1 | Share signature comparison and substitution |
| [FP3](https://github.com/jacogr/xllc/issues/501) | FP2 | Represent structural function types and expose them in inspect |
| [FP4](https://github.com/jacogr/xllc/issues/502) | FP3 | Validate function addresses against callback contracts |
| [FP5](https://github.com/jacogr/xllc/issues/503) | FP4 | Lower indirect shorthand calls through SSA and local bindings |
| [FP6](https://github.com/jacogr/xllc/issues/504) | FP5 | Infer and substitute generic callback aliases |
| [FP7](https://github.com/jacogr/xllc/issues/505) | FP6 | Call functions stored in fields and indexed paths |
| [FP8](https://github.com/jacogr/xllc/issues/506) | FP7 | Pilot qsort and bsearch with a typed library wrapper |

- After FP2, compare representative IR, inspection output, reproduction, permanent allocations and per-function peaks. Confirm trait dispatch can reuse the signature without copying a whole function.
- After FP4, review real C callback contracts, wrong-signature diagnostics and pointer permissions. This unblocks structural suggestions independently of shorthand.
- Review FP6 and [S6](binding-suggestions.md#delivery) together when both are available. Measure generic inference and unchanged proposals across a reviewed inventory. Decide whether to regroup the remaining libc batches. No percentage is assumed.

Keep one compiler sequence and one independent audit sequence. S2 can prepare rendering against the agreed spelling while Y9 is underway. Merge it after Y9 and verify its examples with the migrated compiler. S3 and S4 can proceed alongside compiler work.

## Deferred

[Future callback work](https://github.com/jacogr/xllc/issues/509) covers generic address specialization, closures and captured environments, automatic adapters, ownership-bearing arguments and results, fallible and optional shorthand, variadic shorthand, alternate conventions, bound trait method values and devirtualization. Revisit each on demonstrated demand. The current plan requires no ownership rollout.
