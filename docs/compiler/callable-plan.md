<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Callable signatures and function pointers

This is a plan for [typed callbacks](https://github.com/jacogr/xllc/issues/498). The [language reference](../language.md) describes the current compiler. The compiler recognizes [structural function types](../language.md#function-types) and checks known function addresses in managed callback positions. Explicit native LLVM can still erase a contract. Typed field and indexed targets use the same [indirect call rules](../language.md#indirect-calls).

## Decision record

| Status | Decision or evidence |
|---|---|
| Delivered | [C8–C15](bindings-plan.md) provide embedded headers, compiler adoption, standalone packaging and catalogue inspection. [H1–H5](opaque-handles.md) provide shared opaque handles and typed streams. |
| Delivered | [S1](https://github.com/jacogr/xllc/pull/496) recovers recursive Clang types. The [B0 evidence](https://github.com/jacogr/xllc/issues/453#issuecomment-7942849091) still needs native Linux audit runs. Cross-target probes cover a different question. |
| Agreed | Use `&const` for read-only access. Keep `&ref` writable. Share a source signature across functions, trait slots and callback types. |
| FP8 | [Exercise the typed library boundary](#typed-sort-and-search-pilot) in native tests. |
| FP1 | [Embed the signature](#fp1-measurement) in stable function and method records. Allocate independent parameter storage for substitutions. |
| FP2 | [Compare and specialize signatures](#fp2-signature-operations) independently of direct and bound targets. |
| FP3 | [Inspect structural function types](../tooling.md#symbol-inspection) in aliases and nested pointer annotations. Keep bare functions unsized. |
| FP4 | [Check known callback addresses](#callback-storage-guarantees). Only an explicit borrow mode promises live object storage. Keep the opaque C comparator boundary. |

## Y9 read-only access

[Syntax Y9](https://github.com/jacogr/xllc/issues/497) uses `&const` for read-only access. The existing semantic input mode, shallow access rules and inspection data are preserved.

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

Keep Python's constant collection intact. [Bootstrap read-only support](https://github.com/jacogr/xllc/issues/335) precedes the R6 compiler pilot. Preserve a clean source build without a previous executable.

## Shared signature

FP1 embeds `%Signature` in the arena-allocated `%Function` and the fixed `%Method` array. The contract contains the result and its span, outcome, ownership, parameter group and count, variadic flag, generic scope and supported ABI facts. Declaration identity, linkage, body, generated names, prologue and implementation metadata stay with their owners. A method carries its own declaration index, slot and builtin marker. Dispatch context stays outside the contract.

Allocate `%Parameter` arrays in their final arena before binding expectations. A direct expectation may address the inline type. A borrowed expectation can point back through its children. Copies that share an immutable array also share its lifetime. When specializing a method, populate each worker-owned parameter first and then rebuild its expectation with `@parameter.expect`. Preserve canonical aliases and binder identities. Worker storage must never escape into a permanent signature. A function type holds a pointer to its signature to break the recursive dependency with `%Type`.

### FP1 measurement

LLVM 22 folded record strides from the expanded compiler IR for Darwin arm64, Linux arm64 and Linux x86-64. All three target layouts agreed.

| Record | Before FP1 | Embedded FP1 |
|---|---:|---:|
| `%Function` | 392 B | 392 B |
| `%Method` | 456 B | 336 B |
| `%Parameter` | 224 B | 224 B |
| `%Signature` | — | 232 B |

Before Y16, a scratch compiler at `f497337` counted 981 original function allocations and 42 shallow import copies during self-expansion. An estimated 168-byte pointer owner sharing all imported signatures would reduce the copied payload from 16,464 to 7,056 bytes. With a separate 232-byte signature for each original, total function and signature payload would fall from 401,016 to 399,456 bytes at the cost of 981 extra arena requests and an indirection. These estimates exclude arena slack and do not measure elapsed time. The trait fixture had four slots in two arrays and four dispatch copies involving six parameters.

On Darwin arm64, `build/xllc expand src/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" --stats` compared Y16 at `927637a` with FP1. Permanent arena use rose from 1,712,152 to 1,716,088 bytes (449 to 451 blocks), peak worker use from 74,408 to 74,536 bytes, and expanded IR from 3,784,727 to 3,808,709 bytes. The changed compiler source includes two more functions. Eight representative inputs produced byte-identical expanded IR and inspection JSON. The query callback still takes three pointers.

### FP2 signature operations

Repeated declarations use `@signature.equal`. It pairs generic binders by position, checks every ordered bound and preserves the distinction between copying, borrowing and transferring ownership. `@signature.implements` matches whole borrowed `Self` against the association pattern. A trait adapter may load a read-only input for a value parameter. A writable slot still requires a writable implementation. The context mapper checks the target's required subset of captured bounds.

`@signature.compatible` compares supported signatures in the direction of use. Arguments flow into the implementation and the result flows back. A writable borrow may supply a reader. Writable slots keep invariant children. FP4 uses this helper for known callback addresses. Direct argument borrowing keeps its existing rules.

`@signature.substitute` borrows an unchanged signature. A result-only substitution shares the original parameter array. A changed array receives fresh storage and rebuilt expectations, including fixed siblings. Inspection uses the module arena for receiver projections. Bound calls use the worker arena and retain the context and a pointer to the permanent method that owns the slot. Neither retains the temporary substitution map.

LLVM 22 reported the same strides on Darwin arm64, Linux arm64 and Linux x86-64. Removing context and slot reduced `%Function` from 392 to 368 bytes. A bound call now allocates a 32-byte dispatch record and a 232-byte signature in place of a 392-byte function copy, before parameter storage. The optional dispatch pointer increases `%ResolvedCall` from 264 to 272 bytes.

On Darwin arm64, `build/xllc expand --stats` gave these arena measurements against FP1 at `7aeb3db`.

| Input | Permanent before | Permanent after | Peak worker before | Peak worker after |
|---|---:|---:|---:|---:|
| `src/xllc.xlls` | 1,716,088 B | 1,704,968 B | 74,536 B | 74,536 B |
| `tests/suite/lifetime/traits/traits.xlls` | 14,848 B | 14,632 B | 4,952 B | 4,576 B |

The compiler gained seven functions. Its expanded IR changed from 3,808,709 to 3,808,444 bytes. Eight representative inputs retained identical expanded IR and inspection JSON. Text and JSON for `@probe`, `@run` and the generic owner cleanup in `@generic` also matched. The query definition and its indirect call still use three pointers.

## Generic parameters and compatibility

```llvm
%Compare = &alias<T> ptr(i32 (&const T, &const T))
```

The alias owns `T`. Its callback references that binder. Instantiating `%Compare(i32)` yields a two-address function with no hidden layout arguments. A trait method similarly references its trait's `Self`. A generic implementation that owns binders receives size, alignment and any bound tables even when its visible parameters look identical. Use a concrete wrapper before passing that implementation to C.

### Callback storage guarantees

FP4 checks known function addresses in managed calls, assignments, returns and explicit `&typeof(...)` initializers. A selected import contributes its source declaration even when the emitted symbol belongs to another provider. A typed callback value retains its contract across a load. An ordinary native instruction or an initializer written with a raw LLVM `ptr` supplies no managed callback contract.

Only `&ref T` and `&const T` promise live object storage for callback substitution. An address annotation describes access and element type. A `nonnull` attribute alone establishes neither object validity nor lifetime. This rule applies to the contract offered to the implementation. Ordinary direct calls still use their existing borrowing and explicit address rules.

Check the physical ABI first, including arity, variadic status, calling convention and relevant attributes. Preserve exact scalar types. For a supplied implementation, check each argument from contract to implementation and the result from implementation to contract.

| Contract offers | Implementation requires | Outcome |
|---|---|---|
| `&ref T` | `&const T` | Accept read-only use of writable storage |
| `&const T` | `ptr(&const T)` | Accept the address while retaining its permissions |
| `&const T` | `&ref T` | Reject acquired write access |
| `ptr(&const)` | `ptr(&const i32)` | Reject an unsupported element assumption |
| `ptr`, `ptr(T)`, `ptr(&const)` or `ptr(&const T)` | `&ref T` or `&const T` | Reject the missing storage guarantee |
| `&ref T` | `ptr(T)` or `ptr(&const T)` | Accept an address within its permissions |
| `&const T` | `ptr(T)` | Reject acquired write access |

Normalize address modes for comparison and inference only. Preserve authored modes for invocation, diagnostics and inspection. Writable nested slots require exact child types. Never erase protected children or infer a borrow from an indirectly passed by-value parameter. FP6 collects exact evidence from the base and callback before contextual completion. It diagnoses conflicting evidence at both arguments. [Generic callback aliases](../language.md#generic-callback-aliases) require a fixed ABI, so bare variables passed or returned by value remain unsupported.

## Invocation and library boundary

FP5 resolves direct names, [indirect operands](../language.md#indirect-calls) and trait slots into a signature and a target. Discovery emits no loads. A local callback loads exactly once before the arguments, which evaluate left to right. SSA targets already hold their value. Both forms share automatic borrowing and explicit `&addr(path)` with direct calls. Inspection records dynamic sites without claiming a statically known callee. A final dot retains receiver dispatch. FP7 discovers the target type through the ordinary field and index walk. Materialization evaluates indices once and captures the selected value before the first argument.

### Typed sort and search pilot

The [pilot library](../../tests/suite/callbacks/callback_library.xlls) keeps the C11 `qsort` and `bsearch` declarations together. Both comparators receive two read-only, erased addresses through `ptr(i32 (ptr(&const), ptr(&const)))`. The two explicit LLVM calls inside the library form the boundary where the wrapper supplies the element guarantee. Neither comparator receives hidden layout arguments.

- `@sort` takes a writable `ptr(T)`, an element count and a `%Compare(T)`. It derives the stride from `&sizeof(T)`. Ranges shorter than two elements need no sort.
- `@find` takes a read-only base, count, borrowed key and the same comparator type. The key must have the element type. Search an already sorted range with the same ordering. An empty range or miss returns null. A hit can select any matching element and remains valid only while its storage is live and unmoved.

C returns a plain pointer from `bsearch`. The wrapper exposes only `ptr(&const T)` because the result aliases the input. The [S6 review](https://github.com/jacogr/xllc-bindings-libc/blob/63fba4032c8e957dca7db03f38758150ccec2e83/docs/binding-suggestions.md#results-at-2a15149) still applies to any public binding. Coordinate adoption with [B2](https://github.com/jacogr/xllc/issues/455) and replace the pilot declarations with imports if the catalogue gains these names.

Run `make test TEST=callbacks/callback_pilot` for the [integer and record examples](../../tests/suite/callbacks/callback_pilot.xlls). The caller must supply a valid comparator and a live contiguous range of the stated count for nonempty input. Only use non-owning, byte-relocatable elements of positive size. The generic signature cannot establish these preconditions. The pilot neither moves owners nor changes the bootstrap.

The compiler's [outgoing call ordering](../../stage-2/commands/inspect_calls.xlls) merges linked lists and coalesces repeated deferred sites. The [reference index](../../stage-2/commands/inspect_refs.xlls) merges scratch-backed runs and finds the first site at or after a source position. A lookup for any equal element would lose that lower bound. Keep both algorithms until a migration demonstrates equivalent behavior and a concrete benefit.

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
- Review FP6 and [S6](https://github.com/jacogr/xllc-bindings-libc/blob/63fba4032c8e957dca7db03f38758150ccec2e83/docs/binding-suggestions.md#delivery) together when both are available. Measure generic inference and unchanged proposals across a reviewed inventory. Decide whether to regroup the remaining libc batches. No percentage is assumed.

Keep one compiler sequence and one independent audit sequence. S2 can prepare rendering against the agreed spelling while Y9 is underway. Merge it after Y9 and verify its examples with the migrated compiler. S3 and S4 can proceed alongside compiler work.

## Deferred

The [retired callback wishlist](https://github.com/jacogr/xllc/issues/509) covered generic address specialization, closures and captured environments, automatic adapters, ownership-bearing arguments and results, fallible and optional shorthand, variadic shorthand, alternate conventions, bound trait method values and devirtualization. Revisit each on demonstrated demand. The current plan requires no ownership rollout.
