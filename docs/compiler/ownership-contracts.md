<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Ownership contracts after EO1

Start with the explicit memory management a programmer would write by hand.
Add an annotation when it lets the compiler identify a contradiction. Keep
the allocation, cleanup and transfer of resources under programmer control.

**Plan, not the current grammar.** [EO1](https://github.com/jacogr/xllc/pull/1032)
removed implicit destruction. The [live reference](../language.md#owned-bindings)
still describes the supported forms. The examples below show the intended
end state. Update the reference, bootstrap subset, inspection and
[built-in index](../builtins.md) with each implementation change.

## Where responsibility lives

| Source | Contract |
|---|---|
| Ordinary binding or raw LLVM call | The programmer manages the resource. |
| `&ref T`, `&const T` | Borrow writable or read-only storage. Responsibility stays with the caller. |
| `&owned` binding | Adopt a resource explicitly. A successful owning result also establishes an owner by inference. |
| `&owned` parameter | Accept responsibility on entry, even when the call later reports an error. |
| `&owned(success)` parameter | Commit on success. Rejection leaves the original owner available to the caller. |
| `&owned &ref T` parameter | Accept responsibility on entry through a writable reference to the caller's storage. |
| `&move` | Transfer a whole owner. Move a whole binding or a live [external slot](../language.md#external-slot-lifetimes). |
| `&disown` | Acknowledge that the implementation has accounted for the resource. |
| `&defer` | Schedule the authored call at lexical exit. |

A plain integer can be a count or an owned descriptor. A pointer can be a
borrowed address, an allocation or an unmanaged handle. The type alone
cannot choose a cleanup operation.

### Implementing a release

```llvm
define internal void @buffer.destroy(&owned &ref %Buffer ~buf) {
    @heap.release(~buf/data)
    &disown ~buf = zeroinitializer
    &ret
}
```

The body explicitly frees the backing allocation. The final statement
requests a store and ends the obligation. A released owner stays unavailable
even when the stored value is a valid empty representation. A fresh acquisition
can reinitialize a mutable binding. A failed reset must not record a release.

Bare `&disown ~buf` or `&disown %handle` emits no instructions. Use this
trusted acknowledgement after a manual operation such as a native call or
publication into externally managed storage. The compiler cannot verify the
external action. Never suggest a bare acknowledgement to silence a leak.
Reject release of a borrow, a field, a provisional value before commitment
or an already discharged owner.

XLLC retired `&hook destroy` and the generic destruction bound after migrating
their consumers. No replacement hook. A generic forwarder needs no destructor
table, even for an erased value. Where a library actually invokes an element
operation, pass an explicit callback or use an ordinary trait with the required
signature. Keep the existing generic layout ABI and ordinary trait dispatch.

### Calling and scheduling

The resolved signature supplies the contract for shorthand calls, including
receivers. `~items.append(~item)` and `~items.append(&move ~item)` both transfer a
tracked item to an owning parameter. The explicit form also asserts that the
argument is a tracked owner. Reject explicit moves to borrowing parameters.
Show implicit transfers in inspection at the argument that caused them.

| Argument to a consuming parameter | Plain argument | Explicit move |
|---|---|---|
| Live whole owner | Transfer per parameter contract | Same |
| Fresh owning result | Allow unconditional transfer when preparation cannot strand it | Bind it first |
| Ordinary unmanaged value | Trust caller, no caller-side obligation | Reject |
| Known borrowed object or non-owning address | Reject | Reject |
| Moved or released owner | Reject | Reject |

Prepare arguments left to right. Reserve each source until entry. Earlier
borrows, a second transfer and later conflicting uses remain errors. A failure
before entry leaves named owners with the caller. A conditional transfer
requires a recoverable source. A provisional callee cannot fail after
committing that transfer. Check the callee's obligations independently.
Trust declarations at foreign boundaries. Raw LLVM calls keep their existing
semantics and do not silently satisfy tracked obligations.

```llvm
&owned ~buf: %Buffer = zeroinitializer
&defer ~buf.destroy()
&try ~buf.append(%text)
```

A scheduled call consumes at execution. Keep ordinary late evaluation,
reverse order, scope boundaries and success/failure filters. Check pending
uses before a move. A failure-only defer can coexist with a terminal
successful move when their exits are disjoint. Never cancel a defer implicitly.

## Addresses and SSA

An unmanaged pointer is a programmer assertion at the call boundary. A
known borrow is different. Reject both adoption and consumption of an
address into a local, inline field or array, protected borrowed object or
known static literal. Preserve that fact through obvious managed SSA captures
and pointer reinterpretations. Read-only pointee access is independent of
ownership. Always apply the access rules too.

```llvm
~slot: ptr = %raw
%address = &addr(~slot)  ; address of a local, cannot be consumed
%value = ~slot           ; loaded pointer, no ownership inferred from the slot
```

Reuse the origin pointers on storage, values, bindings and SSA definitions.
When full tracking is off, use a shared immutable marker for a known
non-owning address. Keep it out of the mutable alias graph. When tracking
external slots for owned assignments and `&move`, preserve the distinction between
local addresses and the existing restrictions on independent slot lifetimes.
An existing origin pointer alone proves neither ownership nor borrowing.
Avoid a new enum, enabling full tracking everywhere or permanently labelling
a mutable slot after reassignment. Arbitrary LLVM pointer arithmetic,
memory round trips and alias invalidation remain outside the guarantee.

SSA ownership applies first to directly representable values. Reuse the
owner record, separate from address origin. An immutable handle can still
refer to writable memory. No reassignment, reactivation or reset store on an
SSA owner. A deferred use names the same value throughout. Keep runtime-sized
erased values in storage. Preserve real LLVM names for native uses. Defer
SSA-to-SSA renaming if it would require general native rewriting.

```llvm
; A checked ordinary result can be explicitly adopted.
&owned %handle: i32 = %valid_handle
&defer @close(%handle)
```

Adoption requires the caller to stop treating other unmanaged aliases as
owners. Use inferred ownership directly when the declaration supplies it.
Allow SSA parameters, conditional transfer and owning returns such as
`&ret &move %handle`. Check managed uses after discharge. Do not promise
general use checking inside native instructions.

## Acquisition at the ABI boundary

```llvm
declare &owned(failure = null) ptr @malloc(i64)
declare void @free(&owned ptr)
declare &owned(failure = null) ptr(%FILE) @fopen(ptr(&const i8), ptr(&const i8))
declare i32 @fclose(&owned ptr(%FILE))
declare &owned(failure = -1) i32 @acquire_fd()
declare i32 @close(&owned i32)
```

Start with external declarations and a single pointer null or representable
integer sentinel. Keep the physical C result. Compare once against the
sentinel and reuse existing presence branches without an extra output
pointer. Zero is a valid descriptor. Handle rejection explicitly through
`&if`, `&while` or compatible `&try` forms. Preserve caller control of error
translation and capture errno before other calls when needed.

```llvm
; In a compatible optional producer.
%stream = &try @fopen(%path, %mode)
&defer @fclose(%stream)
```

Failure never reaches the defer. No owner exists to discharge. A valid
stream is consumed even if close reports an error. Check the return directly
when that status matters. Keep `&defer` unchanged. The real `@open` is
variadic and still needs an appropriate call path. The fixed example above
illustrates the sentinel without changing the open ABI.

## Replacement through a borrowed slot

```llvm
; Contract of a helper that rejects zero before calling realloc.
declare &owned(failure = null) ptr @resize_nonzero(&owned(success) ptr, i64)

; In a compatible optional producer.
~memory = &try @malloc(64)
&defer @free(~memory)
~memory = &try @resize_nonzero(~memory, 128)
```

On rejection, the original allocation remains live. Propagating failure runs
the authored defer on that allocation. Handling rejection locally leaves it
available. Success consumes the old value and publishes the new one even at
the same address. The deferred call reads the current slot at exit.

The [native pilot](../language.md#conditional-replacement) uses ordinary RHS
evaluation and assignment checks. It requires a stable whole destination,
the same conditional input, a compatible result and no fallible gap
between commitment and publication. Keep the existing
checks for unrelated live overwrites, conflicting aliases and uses while
unavailable. Never preserve a pointer into an allocation across successful
growth on the strength of the owner's continued existence.

[Array growth](../../vendor/xllc-lib/lib/array.xlls) borrows a writable pointer slot via
`&ref ptr(T)`. The caller retains responsibility for the containing resource.
The library must update pointer and capacity together on success and leave
both untouched on failure. Keep the explicit temporary and status check if
they make this contract clearer. [Arena growth](../../vendor/xllc-lib/lib/memory/arena.xlls) uses
null input to acquire a fresh block. Neither case warrants field-level
tracking, a new reference mode or a special compiler rule for allocators.

The [comparison fixture](../../tests/suite/lifetime/replacement/growth.xlls)
runs both the borrowed-slot form and the current array code against the
same deterministic provider. The slot form saves the explicit temporary
and presence check, but requires a provider that guarantees rollback.
Keep the existing array and arena code until the binding and adoption
reviews. Arena growth always acquires a fresh block with null input.

Keep raw `realloc` unmanaged. A null result for a zero-size request does
not portably establish that a previous allocation remains live. See the
[Linux notes](https://man7.org/linux/man-pages/man3/malloc.3.html) and
[Darwin manual](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man3/realloc.3.html).

## Delivery and review

| Work | Depends on | Review focus |
|---|---|---|
| [EO2](https://github.com/jacogr/xllc/issues/1030) Actionable diagnostics | EO1 merged | Show acquisition, uncovered exit and a legal repair. Avoid guessing a destructor. |
| [EO3](https://github.com/jacogr/xllc/issues/1033) Explicit release | EO2 review | Bare release emits nothing. Reset emits the requested store. |
| [EO4](https://github.com/jacogr/xllc/issues/1034) Lightweight origin checks | EO2 review, parallel with EO3 | Preserve managed addresses without enabling the full graph globally. |
| [EO5](https://github.com/jacogr/xllc/issues/1035) Consuming calls and references | EO3 and EO4 | Check deferred execution, unmanaged callers, conditional commitment and ABI. |
| [EO6](https://github.com/jacogr/xllc/issues/1036) Retire hooks and migrate compiler | EO5 review | Compare Buffer and Scanner behaviour, generic forwarding and generated IR. |
| [EO7a](https://github.com/jacogr/xllc/issues/1037) SSA locals | EO6 review | No storage introduced for ownership bookkeeping. |
| [EO7b](https://github.com/jacogr/xllc/issues/1038) SSA parameters and transfers | EO7a | Check conditional moves, returns and native names. |
| [EO8](https://github.com/jacogr/xllc/issues/1039) External failure sentinels | EO7b review | Check failed acquisition, ABI and bootstrap compatibility before publishing a nightly. |
| [EO9](https://github.com/jacogr/xllc/issues/1040) Replacement pilot | EO8 | Compare explicit growth code, generated IR and failure behaviour. |
| [LC1](https://github.com/jacogr/xllc-bindings-libc/issues/13) Catalogue verification | Reviewed EO8 nightly, parallel with EO9 | Preserve authored contracts independently of C ABI verification. |
| [LC2](https://github.com/jacogr/xllc-bindings-libc/issues/14) Heap bindings | LC1 | Annotate malloc, calloc and free. Retain the raw realloc boundary. |
| [LC3](https://github.com/jacogr/xllc-bindings-libc/issues/15) Streams and directories | LC1 | Pair fopen/fclose and opendir/closedir. Gate open/close on variadic support. |
| [EO10](https://github.com/jacogr/xllc/issues/1041) Compiler adoption | EO9 review and merged LC2 and LC3 | Pin only a tested upstream revision. Review clarity, cost and remaining manual boundaries. |

Use declarative fixtures. Extend EO2 diagnostics and inspection as each
operation lands. Keep Python limited to translating valid compiler sources.
Check the candidate catalogue with `BINDINGS_DIR` before pinning, then build
all generations from source and run `make verify`, self-host checks and the
full suite. Check both Linux and Darwin. Keep library naming conventions in
[LIB7](https://github.com/jacogr/xllc-lib/issues/15) independent of the compiler.
