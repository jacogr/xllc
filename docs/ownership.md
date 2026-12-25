<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Access, cleanup and ownership

> [Explicit memory management](explicit-memory.md) describes the current rules. The MS4 pilot record below predates explicit cleanup for tracked owners.

This is a compiler design reference. [Ordinary lexical cleanup](#ordinary-lexical-cleanup) is available in both the Python bootstrap and native XLLC. The [R7 review](r7-pilot.md) retained one explicit cleanup in `@edits.incoming`.

**Experimental native support.** The native compiler implements protected views, ownership transfers and checked explicit destruction. The [Python bootstrap](bootstrap.md#ms4a-local-cleanup) supports local destruction of explicitly owned, zero-initialized concrete values and moves to [fresh locals](bootstrap.md#ms5a-local-moves) or [concrete owning results](bootstrap.md#ms5b-concrete-owning-results). Compiler adoption is a separate decision. The [adoption plan](native-plan.md#compiler-adoption-r) keeps wider use deferred. The collection sketches below illustrate library policies.

Access controls operations through a path. Ownership assigns responsibility for release. Neither guarantees the lifetime of every alias. The compiler checks managed transfers during expansion, before LLVM assembly. A registration identifies the destructor independently of its function name. The library remains responsible for releasing the right resources and preserving any views it promises to keep alive.

## Access through a binding

| Form | Object supplied | Permission through the parameter |
|---|---|---|
| `T %v` | SSA value of known LLVM type | Immutable SSA name |
| `T ~v` | Independent shallow copy | Writable local |
| `&const T ~v` | Borrowed address | Read-only object |
| `&ref T ~v` | Borrowed address | Writable object |
| `&owned T ~v` | Transferred value | Callee owns from entry |
| `&owned &ref T ~v` | Writable caller storage | Callee owns from entry |
| `&owned(success) T ~v` | Provisional value | Caller retains ownership on failure |

Raw pointers carry no implicit ownership. Borrowed access does not imply exclusivity or prevent escape through other aliases. Defer a separate `&borrow` until lifetime semantics are defined. Do not infer LLVM `readonly`, `noalias` or similar promises from source modes.

Keep a read-only flag on addressed storage and a separate immediate access qualifier on pointer types. Embedded fields and fixed arrays preserve storage access. Loading and following a pointer starts a new path with the pointer's own access. Explicitly dereference each additional level. Rebinding a pointer slot and writing the pointee are independent.

| Type of %p | Replace via `%p[]` | Write via `%p[][]` |
|---|---|---|
| `ptr(ptr(i8))` | Yes | Yes |
| `ptr(&const ptr(i8))` | No | Yes |
| `ptr(ptr(&const i8))` | Yes | No |
| `ptr(&const ptr(&const i8))` | No | No |

Taking the address of protected T produces `ptr(&const T)`. Dereferencing recovers the original permission. `&const [N x T]` protects a complete fixed array. Use `ptr(&const T)` to read elements through a pointer. `&const ~item = %p` borrows a single annotated object. Explicit types can reinterpret storage subject to access, size, lifetime and alignment requirements. A writable reference can never be recovered simply by reinterpreting a protected address.

Allow conversion from writable to read-only access. Require identical children at a writable destination pointer. Through a read-only destination pointer, recursively allow safe weakening. Thus `ptr(ptr(T))` may become `ptr(&const ptr(&const T))` but never `ptr(ptr(&const T))`. The latter would let a callee install a protected pointer in a caller's writable slot. Keep generic applications invariant. Inference captures whole subtrees with qualifiers. When matching `ptr(&const T)` to `ptr(i64)`, T is `i64`. Matching T to `ptr(&const i64)` captures that entire pointer.

Use `ptr(&const)` for a read-only opaque address. A top-level opaque pointer alone supplies no element evidence. Allow refinement consistent with its access. Block paths that erase a known protection and then recover writable access, including through bare collection bases. Conservatively reject erasure of protected nested arguments where the representation cannot retain their restrictions. Native LLVM and independent aliases remain outside these guarantees. The native compiler checks managed calls, including receivers, and retains access through aliases, address extraction and generic substitution. The Python bootstrap does not parse the new qualifiers. Run `make test TEST=lifetime/borrowing` for the [isolated fixture](../tests/suite/lifetime/borrowing/input_access.xlls).

### Views and strings

```llvm
%Buffer = &struct { data: ptr(i8), len: i64, cap: i64 }
%Str = &struct { data: ptr(&const i8), len: i64 }

&generic T
%Slice = &struct { data: ptr(&const T), len: i64 }

&generic T
%SliceMut = &struct { data: ptr(T), len: i64 }
```

Keep `%Str` named for its own operations. String backing globals grant read-only byte access, including zero-terminated and byte literals. Slice literals retain the structural pointer and length representation with protected bytes. For bootstrap compatibility, a direct literal may still initialize a legacy unqualified pointer or slice destination, including `ptr`, `ptr(i8)` and the existing `%Str`. These direct conversions remain unchecked until R6 audits and migrates consumers. Never write into literal backing bytes. This exception does not apply to a protected value after binding or inference, a writable borrow or a generic forwarding argument. An unrelated `&const` declaration does not change conversions elsewhere in a module. Read-only data still requires valid backing storage.

Array views copy the pointer and length without transferring ownership or exposing capacity. `view_mut` requires a writable receiver. A shallow `%Slice(ptr(T))` protects pointer slots only. A dedicated `view_refs` can construct `%Slice(ptr(&const T))` field by field using safe pointer weakening. Protected record fields may themselves contain writable pointers. Use explicit smaller descriptors such as a module view of source and declaration slices, or accessors returning protected pointers. Never reinterpret an entire recursive graph as a different layout. Growth or destruction can invalidate existing views.

## Ordinary lexical cleanup

Both the [native compiler](language.md#lexical-cleanup) and [Python bootstrap](bootstrap.md#g11-ordinary-lexical-cleanup) support `&defer @free(%data)` or a direct receiver call such as `&defer ~buf.destroy()`. Register only when control reaches the statement. Save the call span with registration-time bindings. Evaluate arguments at cleanup in reverse registration order. A captured SSA value freezes an earlier read. Mutable operands observe their current values. Deferred blocks, nested control transfers and fallible propagation during cleanup are unsupported.

Use one ordered function-local collection. Entering a lexical scope records its current head. Replay the required suffix before dropping bindings. An early exit emits cleanup for that path without removing entries needed when emitting another path. A terminated block gets no second cleanup. No runtime registration stack is needed for structured lexical control flow.

| Exit | Actions |
|---|---|
| Normal scope end | Replay entries since that scope's mark, then restore the mark |
| `&break`, `&continue` | Replay through the appropriate loop body mark, retaining outer entries |
| `&ret` | Evaluate and preserve the result first, complete any transfer, clean up, then return |
| `&fail`, `&none`, failed `&try` | Preserve caller ownership of rejected transfers, run active function cleanups, return the correct status |

Preserve the result before cleanup and ensure any returned address remains valid afterward. [P4](p4-failure-returns.md) shares native propagation failures only when no cleanup is active. Cleanup-bearing exits remain inline after the [P5 review](p5-cleanup-tails.md). Both stages emit only the deferred calls scheduled by the source. Native XLLC additionally checks ownership on each exit.

Require structured returns where cleanup is pending. Native labels create no lexical scope. Assign a fresh region ID after each registration, including synthetic cleanups. Native edges can stay inside the same structured region and cleanup state. Reject forward jumps skipping registration, backward jumps repeating it, and unprovable indirect or exceptional exits in protected code. Python may assume controlled native edges and reject obvious bypasses. Stage 2 validates the edges with source locations. No exception unwinding is implied.

### Compiler cleanup pilots

Start with resources whose release is already explicit. Use the same code in all three generations. A zeroed buffer is safe to destroy. An ordinary descriptor assignment copies the pointer and does nothing to prevent both copies from freeing it.

| Pilot | Obligation | Evidence for adoption |
|---|---|---|
| [MS1](https://github.com/jacogr/xllc/issues/918) | Keep scratch storage local in `@include.input`. Register cleanup as each resource becomes safe to release. | Partial construction, missing paths, failed reads and cache hits leave no borrowed path in the input inventory or diagnostics. |
| [MS2](https://github.com/jacogr/xllc/issues/919) | Replace one buffer with another or detach the allocation into an owning record. Empty the source immediately. | In `@sidecar.separate`, finish reading the old directory view before replacement. In `@input.read`, the input releases even partially read bytes. Ordinary `@buffer.view` remains a borrow. |
| [MS3](https://github.com/jacogr/xllc/issues/920) | Try failure-only cleanup in `@depfile.stage` after creating a temporary file. | Creation failure cannot remove someone else's file. A write, sync or close failure removes ours. Success leaves it for publication. |

Review after MS3. Compare the resulting code and failure paths, check the affected fixtures and verify the three-generation build. Keep explicit cleanup where it makes release order or error handling clearer. These pilots do not check whether a borrowed view survives reallocation.

### Destruction hooks and MS4

In the [native compiler](language.md#functions-and-direct-calls), use `&hook destroy` to register a destructor on a function declaration or definition. It requires no prelude, special type name or trait import.

```llvm
&hook destroy
define internal void @buffer.destroy(&ref %Buffer ~buf) {
	@free(~buf/data)
	~buf = zeroinitializer
	ret void
}
```

The hook gives the operation its meaning. The single writable reference identifies the canonical receiver, including through aliases. The function can have any valid named spelling. The compiler checks for an ordinary void result, reachable registration and non-overlapping receiver patterns. A hook on a declaration is sufficient for an external implementation. A conventional name alone grants no cleanup responsibility.

**One registration per receiver.** [H1](https://github.com/jacogr/xllc/issues/926) provides direct function registration, diagnostics and inspection. [H2](hook-bounds.md) supplies a compiler-owned contract for generic callers. The bound `&generic T: &hook destroy` requests destruction without registering a second implementation. The table below records the earlier MS4 experiments. The current compiler explicitly defers the release in `@include.guard` and emits no owner flags.

| Step | Scope | Gate |
|---|---|---|
| [MS4a](https://github.com/jacogr/xllc/issues/928) after H1 | Support the [bootstrap subset](bootstrap.md#ms4a-local-cleanup) and compare destructor identity and order across stages. | Keep compiler sources unchanged. |
| [Level 1](https://github.com/jacogr/xllc/issues/404) in parallel | Use [proven availability](native-plan.md#planned-conditional-cleanup-and-inspection) at each exit. The experiment retained flag allocation and updates. | Compare matched inputs before and after. Keep the baseline if benefits do not justify the change. |
| [MS4b](https://github.com/jacogr/xllc/issues/929) after MS4a and MS1–3 | Register the existing buffer destructor and change only `@include.guard` to `&owned ~normalized: %Buffer = zeroinitializer`. The pilot temporarily removed its explicit defer. | Check success, failed selectors and early propagation. Verify destruction once per acquisition. Build all three generations and use `make verify` to compare stage 2 and final bitcode. |
| [MS4c](https://github.com/jacogr/xllc/issues/930) after MS4b and the Level 1 decision | Compare source clarity, diagnostics, expansion, optimized IR, object size and build cost. | Record a decision before expanding to any other non-transferring scratch locals. |

Review whole-local moves separately, followed by unconditional transfers and then transfers on success. No borrow checker or guard allocation redesign is part of MS4.

See [Y24 and MS5](ms5.md) for the ownership spelling migration, whole-local moves, scanner ownership and the isolated fallible path fixture.

## Owning a binding

Register a destructor with [`&hook destroy`](language.md#functions-and-direct-calls) to tell native XLLC how to release a value. An [owned binding](language.md#owned-bindings) establishes an obligation to account for the resource. After manual cleanup or publication, `&release ~name` ends that obligation without invoking a hook. A concrete or generic hook supplies [destruction evidence](language.md#traits-and-constrained-calls). The following example uses the registered buffer destructor above. See [parameter transfers](language.md#transferring-arguments) for the call boundary.

```llvm
; Successful construction transfers an owned result to the caller.
define internal &owned !%Buffer @buffer.create(i64 %capacity) {
	&owned ~buf: %Buffer = zeroinitializer
	&defer(failure) ~buf.destroy()
	&try ~buf.reserve(%capacity)
	&ret &move ~buf
}
```

The hook supplies a capability. A particular binding acquires cleanup responsibility through an explicitly owning return, a successful move or explicit local adoption. Inferred and typed fresh locals both preserve that responsibility. Ordinary untracked values retain shallow copy semantics. A zero-initialized owned local requires a valid destructible zero state. Defer uninitialized owners, automatic replacement of live owners and owned SSA aggregates. Raw pointers have no inferred destructor for their pointees.

- Use `&move ~name` for local moves and owning returns. Resolved consuming parameters transfer whole owners implicitly. Reject implicit duplication, moving borrowed storage and passing a move to an ordinary value parameter. Borrow with `&const` or `&ref`, or clone deliberately. Reject ordinary `&move` from fields, indexed slots and dereferenced pointers. A collection operation can implement extraction explicitly while maintaining its initialized range.
- Require an owning return signature to return responsibility. Fresh owned results may forward directly. Reject discarded owned results. A fresh binding initialized from `&move` becomes owned. A moved binding can be reinitialized after a successful new acquisition. Account for each acquisition separately.
- Call the resolved hook directly or schedule it with an ordinary defer. A generic hook call on `T` requires a `T: &hook destroy` bound. Forwarding an owner requires no such bound. Destructors return void and must not propagate failure.
- Check the selected defers in execution order. Reject duplicate destruction, later uses and moves that strand a deferred use. A failure-only defer can coexist with a successful terminal return of the owner.
- Track availability across reachable branches. A terminating predecessor contributes no continuation. Discharge each obligation on every managed exit, including failed propagation and loop edges. Neither stage emits owner flags or implicit destruction. Python assumes valid paths.

### Unconditional and conditional transfer

By-value transfers use ordinary value or indirect snapshot passing. An unconditional consuming reference passes the original writable address. Prepare arguments left to right, reserving pending move sources against conflicting uses. Evaluate all arguments before committing transfers. If argument preparation fails, the outer callee never acquires anything. Bind a fresh result to a local when a later argument could strand it. Conditional acceptance requires a recoverable source. Unmanaged inputs remain the programmer’s responsibility.

| Point | `&owned` | `&owned(success)` |
|---|---|---|
| Call entry | Callee takes responsibility | Caller remains responsible. Callee has provisional access |
| Success | Callee accounts for resource even if it did not move it onward | Commit all transfers together on the success edge |
| Failure | Callee cleans up anything it still owns | Caller retains original resources for retry or cleanup |

Restrict `&owned(success)` initially to explicitly fallible calls with handled status. A provisional parameter may be inspected or forwarded to another conditional consumer. Do all fallible preparation before irreversibly consuming or publishing it. Do not destroy, mutate the resource through aliases or pass it to an unrestricted writer while failure remains possible. Require successful paths to account for every provisional value. All transfers commit together. A descriptor copy cannot reverse side effects. The Python bootstrap supports unconditional concrete consumers. Native validation rejects failure after commitment and identifies the earlier move.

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
		; After a second rejection the caller still owns the buffer.
		&if ~backup.append(&move ~buf) { &ret }
		~buf.destroy()
		&fail
	}
}
```

Assume `append` returns `!void` and accepts `&owned(success) T`. Creation failure runs neither cleanup. Either successful insertion leaves the accepting collection responsible. Two rejections run the buffer destructor then the log exactly once. With an `&owned` consumer there is no retry after failure. Verify these paths with observable counters, including failed preparation of a later argument.

### Collection policy

Keep the two-scalar layout ABI. An array of arena-owned record pointers releases its backing allocation only. Owning a descriptor does not imply ownership of referenced bytes. Require an explicit destruction-aware API for elements transferred into a collection. A plain array destructor can operate on the erased base. A generic `@array.destroy_owned` constrained by `T: &hook destroy` walks live elements in descending current index order, then frees storage. Call that operation explicitly or schedule it with `&defer`. Never also register a second backing-store cleanup.

For a scalar or pointer element the [destruction table](hook-bounds.md#passing-the-table) is null. A collection of pointers leaves all pointees alive, even when their named type has a hook. The collection still needs to release its own storage.

A dedicated `%OwnedArray(T)` wrapping `%Array(T)` is an illustrative library option. Its append takes ownership on success, get borrows, pop returns an owned optional, and removal, truncation and clearing must account for each live element. Destroy or transfer each successful loop binding before the iteration ends. Keep element policy out of transparent aliases. Decide the public wrapper versus explicit operations from a real resource-bearing workload.

Use [contextual implementation tables](extensions.md#contextual-implementation-tables) for nested generic destruction. An explicitly registered generic destructor can be called directly with its inferred layout and constraints. A slot adapter is needed when passing that operation as behaviour. See the [working generic example](language.md#generic-implementations). Call the registered destructor explicitly or defer it. For an owned binding the compiler checks that the call or a transfer accounts for every path. See the [nested collection implementation](../tests/suite/lifetime/ownership/owned_array_library.xlls).

## Binding responsibility and storage lifetime

A live owner is responsible for the value currently in its slot. A destructor capability alone does not create an owner. Reject direct copies of tracked owners, unchecked replacement, moves through borrowed references and ordinary returns claiming an independent owner without an acquisition. Explicit local adoption of an external resource is an author assertion. It cannot bypass known duplication. Keep direct references borrowed. An ordinary writable reference must preserve valid resources on return. The compiler cannot prove that arbitrary library writes or escaping shallow descriptors obey this rule.

Defer `&ref &owned`, owning pointer annotations, general borrowing, partial moves and exclusive alias analysis. Ordinary swap, reverse and sorting can permute initialized objects with compatible ownership policies without invoking destruction or cloning. Swap supports identical or disjoint objects. Sorting may require an ordering trait. Keep every comparison or potential failure outside an incomplete permutation.

### Initialization and extraction

The native compiler supports [external slot lifetimes](language.md#external-slot-lifetimes). Use explicit dereference even for annotated SSA pointers. Restrict lifetime assertions to writable, externally managed storage such as pointer-addressed backing slots. Reject read-only paths, direct tracked bindings and embedded fields of tracked owners. Use ordinary reinitialization of moved bindings. A borrowed pointer alone gives no proof of ownership.

```llvm
; Install an owner, recover it, or relocate between distinct slots.
&init %destination[] = &move ~value
~removed = &extract %source[]
~removed.destroy()
&init ~items/data[~hole] = &extract ~items/data[~last]
```

These are independent examples. Resolve the destination before the source and each address once. The author guarantees available uninitialized destination storage, a live owned source for extraction, compatible layouts, valid lifetimes and independent slots. The compiler checks known access, types and transfer eligibility. Initialization invokes no old destructor. Ordinary values can initialize storage without acquiring ownership. Extraction leaves the old bytes logically dead and delivers an owner to a fresh binding, owning return or direct relocation. Defer arbitrary nested extractions. Preserve an independent temporary for a fallible producer targeting an arbitrary slot. On failure publish nothing. Keep the target valid during evaluation.

```llvm
; Publish the new element only after reserve succeeds.
&generic T: &hook destroy
define internal !void @ownedarray.append(&ref %OwnedArray(T) ~items, &owned(success) T ~value) {
    ; Complete all fallible work before accepting the provisional resource.
    &try ~items.reserve(1)
    &init ~items/data[~items/len] = &move ~value
    ~items/len = add i64 ~items/len, 1
    &ret
}

; Transfer the last live element to the caller.
&generic T: &hook destroy
define internal &owned ?T @ownedarray.pop(&ref %OwnedArray(T) ~items) {
    ; An empty collection transfers nothing.
    &if icmp eq i64 ~items/len, 0 {
        &none
    }
    ~items/len = sub i64 ~items/len, 1
    &ret &extract ~items/data[~items/len]
}
```

An accepted provisional resource commits the callee to success. Diagnose reachable failures after acceptance and require all provisional transfers to be accounted for. The caller transfers all of them together on success. A library may need to finish fallible work even earlier, before leaving its representation temporarily inconsistent.

### Relocation and collection invariants

Ordinary values must tolerate bitwise relocation. Use indirection for stable-address or self-referential objects. Relocation transfers the live representation without running a destructor on abandoned bytes. Keep live elements in [0, len) and spare capacity uninitialized. Successful growth invalidates old element addresses. Reacquire them even if the allocator reused the address. Preserve pointer, capacity, length and ownership on rejection. Validate byte arithmetic and alignment. Snapshot an aliased append input before growth. Never free referenced resources when only replacing backing storage.

| Operation | Library obligation |
|---|---|
| Ordered removal at i | Extract i. Move len − i − 1 elements from i + 1 to i. Reduce length. Never destroy the stale last slot. |
| Ordered insertion at i | Reserve first. Move len − i elements right one slot. Initialize the hole and publish length. |
| Swap removal | Extract i. Unless it was last, relocate the last element into the hole. Reduce length. |
| Clear or destroy | Destroy live elements from the current last index down to zero, even after reordering. Release backing storage once when appropriate. |

Skip empty tails. Use an ordinary library `@memory.relocate` with checked or proven count × allocation stride and LLVM memmove for overlap. Only source positions outside the new live range become dead. Leave stale bytes untouched. No callbacks, failure exits or cleanup observing the collection while a hole exists. No relocation primitive, implicit element walk, bitmap or %Copy requirement.

### Deliberate duplication

```llvm
%Clone = &trait {
    &owned !Self @clone(&const Self)
}

; Reserve once and publish only completed clones.
&generic T: %Clone + &hook destroy
define internal &owned !%OwnedArray(T) @ownedarray.clone(&const %OwnedArray(T) ~source) {
    &owned ~result: %OwnedArray(T) = zeroinitializer
    &defer(failure) ~result.destroy()
    &try ~result.reserve(~source/len)
    ; The ordinary destructor rolls back exactly this initialized prefix.
    &while icmp ult i64 ~result/len, ~source/len {
        &init ~result/data[~result/len] = &try ~source/data[~result/len].clone()
        ~result/len = add i64 ~result/len, 1
    }
    &ret &move ~result
}
```

Assume a destructible zero state and the registered collection destructor. Clone is an ordinary explicit library trait. A successful result carries independent responsibility, possibly through reference counting. Preserve the source on either outcome. For a prefix built in increasing index order, rollback follows reverse initialization order. If element three fails, clean up the partial producer, destroy two then one and free the backing storage. Nested clones apply the same rule at each level. An alternative pilot uses a named pending clone and conditional append so a rejected append first destroys the pending owner. No implicit cloning, allocator requirement or trait inheritance. Request destruction explicitly where cleanup is needed. Keep arena-directed duplication a separate library operation.
