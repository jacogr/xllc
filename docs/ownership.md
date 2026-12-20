<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Proposed access, cleanup and ownership

Read with the [extension design](extensions.md) and [implementation groups](implementation.md#extension-plan-for-review). These examples describe future syntax. Access governs operations through a path. Ownership assigns responsibility for release. Lifetime determines whether the underlying object is still valid. Stage 1 can translate controlled source without proving global alias or lifetime safety.

## Access through a binding

| Form | Object supplied | Permission through the parameter |
|---|---|---|
| `T %v` | SSA value of known LLVM type | Immutable SSA name |
| `T ~v` | Independent shallow copy | Writable local |
| `&unpack T %v` | Value with extracted fields | Ordinary value ABI |
| `&in T ~v` | Borrowed address | Read-only object |
| `&ref T ~v` | Borrowed address | Writable object |
| `&own T ~v` | Transferred value | Callee owns from entry |
| `&take T ~v` | Provisional value | Caller retains ownership on failure |

Raw pointers carry no implicit ownership. Borrowed access does not imply exclusivity or prevent escape through other aliases. Defer a separate `&borrow` until lifetime semantics are defined. Do not infer LLVM `readonly`, `noalias` or similar promises from source modes.

Keep a read-only flag on addressed storage and a separate immediate access qualifier on pointer types. Embedded fields, fixed arrays and reference views preserve storage access. Loading and following a pointer starts a new path with the pointer's own access. Explicitly dereference each additional level. Rebinding a pointer slot and writing the pointee are independent.

| Type of %p | Replace via `%p[]` | Write via `%p[][]` |
|---|---|---|
| `ptr(ptr(i8))` | Yes | Yes |
| `ptr(&in ptr(i8))` | No | Yes |
| `ptr(ptr(&in i8))` | Yes | No |
| `ptr(&in ptr(&in i8))` | No | No |

Taking the address of protected T produces `ptr(&in T)`. Dereferencing recovers the original permission. `&in [T]` protects the viewed elements and its address points to a read-only element. Prefer this spelling over a second `[&in T]` view syntax. `&in ~item = %p` borrows a single annotated object. Explicit types can reinterpret storage subject to access, size, lifetime and alignment requirements. A writable reference can never be recovered simply by reinterpreting a protected address.

Allow conversion from writable to read-only access. Require identical children at a writable destination pointer. Through a read-only destination pointer, recursively allow safe weakening. Thus `ptr(ptr(T))` may become `ptr(&in ptr(&in T))` but never `ptr(ptr(&in T))`. The latter would let a callee install a protected pointer in a caller's writable slot. Keep generic applications invariant. Inference captures whole subtrees with qualifiers. When matching `ptr(&in T)` to `ptr(i64)`, T is `i64`. Matching T to `ptr(&in i64)` captures that entire pointer.

Use `ptr(&in)` for a read-only opaque address. A top-level opaque pointer alone supplies no element evidence. Allow refinement consistent with its access. Block paths that erase a known protection and then recover writable access, including through bare collection bases. Conservatively reject erasure of protected nested arguments where the representation cannot retain their restrictions. Native LLVM and independent aliases remain outside these guarantees. A smaller bootstrap can initially restrict protected address extraction to direct `&in` uses until persistent annotations work.

### Views and strings

```llvm
%Buffer = &type { data: ptr(i8), len: i64, cap: i64 }
%Str = &type { data: ptr(&in i8), len: i64 }

&generic T
%Slice = &type { data: ptr(&in T), len: i64 }

&generic T
%SliceMut = &type { data: ptr(T), len: i64 }
```

Keep `%Str` named for its own operations. String backing globals grant read-only byte access, including zero-terminated and byte literals. Slice literals retain the structural pointer and length representation with protected bytes. Review existing writable pointer declarations and foreign inputs when adopting this rule. Read-only data still requires valid backing storage.

Array views copy the pointer and length without transferring ownership or exposing capacity. `view_mut` requires a writable receiver. A shallow `%Slice(ptr(T))` protects pointer slots only. A dedicated `view_refs` can construct `%Slice(ptr(&in T))` field by field using safe pointer weakening. Protected record fields may themselves contain writable pointers. Use explicit smaller descriptors such as a module view of source and declaration slices, or accessors returning protected pointers. Never reinterpret an entire recursive graph as a different layout. Growth or destruction can invalidate existing views.

## Ordinary lexical cleanup

Start with `&defer @free(%data)` or a direct receiver call such as `&defer ~buf.destroy()`. Register only when control reaches the statement. Save the call span with registration-time bindings. Evaluate arguments at cleanup in reverse registration order. A captured SSA value freezes an earlier read. Mutable operands observe their current values. Initially exclude deferred blocks, nested control transfers and fallible propagation during cleanup.

Use one ordered function-local collection. Entering a lexical scope records its length. Replay the required suffix before dropping bindings. An early exit emits cleanup for that path without removing entries needed when emitting another path. A terminated block gets no second cleanup. No runtime registration stack is needed for structured lexical control flow.

| Exit | Actions |
|---|---|
| Normal scope end | Replay entries since that scope's mark, then truncate |
| `&break`, `&continue` | Replay through the appropriate loop body mark, retaining outer entries |
| `&ret` | Evaluate and preserve the result first, complete any transfer, clean up, then return |
| `&fail`, `&none`, failed `&try` | Preserve caller ownership of rejected transfers, run active function cleanups, return the correct status |

Use the same exit helper for all structured exits. A return must not publish a dangling address. Keep direct emission at each exit initially. Shared cleanup blocks are optional later. These emission rules apply to both native compilers. Python may skip cleanup inside the intermediate executable under the [controlled bootstrap convention](bootstrap.md#bootstrap-intermediate-and-final).

Require structured returns where cleanup is pending. Native labels create no lexical scope. Assign a fresh region ID after each registration, including synthetic cleanups. Native edges can stay inside the same structured region and cleanup state. Reject forward jumps skipping registration, backward jumps repeating it, and unprovable indirect or exceptional exits in protected code. Python may assume controlled native edges and reject obvious bypasses. Stage 2 validates the edges with source locations. No exception unwinding is implied.

## Owning a binding

```llvm
%Destroy = &trait {
	void @destroy(&ref Self)
}

&impl %Destroy for %Buffer

; Successful construction transfers an owned result to the caller.
define internal &own !%Buffer @buffer.create(i64 %capacity) {
	&own ~buf: %Buffer = zeroinitializer
	&try ~buf.reserve(%capacity)
	&ret &move ~buf
}
```

`%Destroy` supplies a capability. A particular binding acquires cleanup responsibility through an explicitly owning return, a successful move or explicit local adoption. Inferred and typed fresh locals both preserve that responsibility. Ordinary untracked values retain shallow copy semantics. A zero-initialized owned local requires a valid destructible zero state. Defer uninitialized owners, automatic replacement of live owners and owned SSA aggregates. Raw pointers have no inferred destructor for their pointees.

- Require `&move ~name` to transfer an existing whole owner. Reject implicit duplication, moving borrowed storage and passing a move to an ordinary value parameter. Borrow with `&in` or `&ref`, or clone deliberately. Defer moves from arbitrary fields, indexed slots and dereferenced pointers. A collection operation can implement extraction explicitly while maintaining its initialized range.
- Require an owning return signature to return responsibility. Fresh owned results may forward directly. Reject discarded owned results. A fresh binding initialized from `&move` becomes owned. A moved binding can be reinitialized after a successful new acquisition. Reuse its original cleanup registration.
- Add a synthetic destructor to the ordinary defer collection only after initialization succeeds. Call concrete destructors directly. For bare generic T requiring automatic destruction, require a `T: %Destroy` bound and call its table slot. Destructors return void and must not propagate failure.
- Start with one entry-block `i1` active slot per tracked owner. Activate on acquisition, deactivate on completed transfer, test before cleanup. Reset per iteration. No ownership flag crosses the ABI. Keep ordinary defers unconditional. Reject duplicate destruction or moving a binding still required by an ordinary defer.
- Runtime flags decide cleanup only. Native validation tracks available, moved and possibly moved bindings across reachable branches. A terminating predecessor contributes no continuation. Diagnose use after move with both sites. Defer general loop, partial-move and lifetime analysis in Python. Never rely on a flag to validate an arbitrary later read.

### Unconditional and conditional transfer

Both modes use ordinary value or indirect snapshot passing. Prepare arguments left to right, reserving pending move sources against conflicting uses. Evaluate all arguments before committing transfers. If argument preparation fails, the outer callee never acquires anything. Retain ownership of any earlier fresh temporary until it is safely consumed. Initially require named owners for fallible acceptance of fresh resources.

| Point | `&own` | `&take` |
|---|---|---|
| Call entry | Disable caller cleanup. Callee owns and registers cleanup | Caller remains active. Callee has provisional access |
| Success | Callee accounts for resource even if it did not move it onward | Disable pending caller cleanups together on the success edge |
| Failure | Callee cleans up anything it still owns | Caller retains original resources for retry or cleanup |

Restrict `&take` initially to explicitly fallible calls with handled status. A provisional parameter may be inspected or forwarded to another conditional consumer. Do all fallible preparation before irreversibly consuming or publishing it. Do not destroy, mutate the resource through aliases or pass it to an unrestricted writer while failure remains possible. Require successful paths to account for every provisional value. All transfers commit together. A descriptor copy cannot reverse side effects. Python assumes this contract for controlled source. Stage 2 should reject provable failure after commitment and identify the earlier move.

```llvm
; The two collections accept ownership only on success.
define internal !void @queue(
	&ref %OwnedArray(%Buffer) ~primary,
	&ref %OwnedArray(%Buffer) ~backup
) {
	~buf = &try @buffer.create(64)
	&defer @log_completion()
	; A rejection leaves the original owner available to the fallback.
	&if ~primary.append(&move ~buf) {
		&ret
	} &else {
		&try ~backup.append(&move ~buf)
	}
	&ret
}
```

Assume `append` returns `!void` and accepts `&take T`. Creation failure runs neither cleanup. Either successful insertion leaves the accepting collection responsible. Two rejections run the log then the buffer destructor exactly once. With an `&own` consumer there is no retry after failure. Verify these paths with observable counters, including failed preparation of a later argument.

### Collection policy

Keep the two-scalar layout ABI. An array of arena-owned record pointers releases its backing allocation only. Owning a descriptor does not imply ownership of referenced bytes. Require an explicit destruction-aware API for elements transferred into a collection. A plain array destructor can operate on the erased base. A generic `@array.destroy_owned` constrained by `T: %Destroy` walks live elements in reverse order, then frees storage. Schedule that operation explicitly with `&defer` when automatic composition is unavailable. Never also register a second backing-store cleanup.

A dedicated `%OwnedArray(T)` wrapping `%Array(T)` is an illustrative library option. Its append takes ownership on success, get borrows, pop returns an owned optional, and removal, truncation and clearing must account for each live element. Success bindings in loops get per-iteration cleanup. Keep element policy out of transparent aliases. Decide the public wrapper versus explicit operations from a real resource-bearing workload.

A single nullable destructor pointer cannot capture the runtime element layout of an arbitrary nested generic. Defer a third uniform argument, specialized concrete adapters, callback contexts, recursive descriptors, metadata in every collection and general dependent trait implementations. Explicit generic destruction calls can already receive the layout and behaviour they need.
