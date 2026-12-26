<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Explicit memory management

**Ownership is an obligation. Cleanup is an instruction.**

[EO1](https://github.com/jacogr/xllc/issues/1029) makes each release explicit.
The [language reference](language.md#owned-bindings) describes how to discharge
a tracked obligation. Native XLLC checks the paths. The Python bootstrap
translates the valid subset.

Read the [ownership contract plan](compiler/ownership-contracts.md) for the next steps after EO1.
The [storage analysis plan](compiler/storage-analysis.md) covers proposed borrowing and
initialization checks, pilot reporting and review gates after EO10.

## Rules for extensions

- Start with the explicit code a programmer would naturally write. Add
  annotations to expose mistakes. Avoid new machinery solely to satisfy the
  ownership model.
- Keep acquisition, resource duplication, transfer and release visible in
  source. An extension must not silently allocate on the heap or call a
  resource operation. A shallow descriptor copy still shares backing storage.
- Keep expansion predictable. Storage, loads, stores, ABI temporaries and
  branches implement the requested operations. Every emitted cleanup call
  must trace back to a source call, including one scheduled by a defer.
- Track managed obligations at compile time. Reject an unaccounted owner on
  a reachable managed exit. Never insert a repair, a hidden cleanup guard or
  an implicit release on a failed operation.
- Keep ordinary LLVM and unmanaged bindings available. Access checks through
  a managed path cannot prove the lifetime or exclusivity of arbitrary aliases.

## Accounting for a resource

An explicit owner, an accepted owning parameter or a successful owned result
creates a responsibility. Inferring ownership from a signature carries the
same obligation. A failed acquisition creates none.

```llvm
&owned ~buf: %Buffer = zeroinitializer
&defer ~buf.destroy()
&try ~buf.append(%text)
```

The defer requests the call. The owner lets the compiler check it. An explicit
call to a consuming function at the last use is equally valid. Its parameter
contract transfers the whole owner. A name ending in `.destroy` alone proves nothing.

```llvm
; Inside a producer returning &owned !%Buffer.
&owned ~buf: %Buffer = zeroinitializer
&defer(failure) ~buf.destroy()
&try ~buf.append(%text)
&ret &move ~buf
```

Here failure releases the buffer and success transfers it. An unconditional
defer would still need the moved value. Reject that conflict. Never silently
cancel a defer. Preserve ordinary reverse ordering, lexical boundaries and
evaluation at exit. A defer counts when it runs, only on the exits it covers.
Check the order of deferred uses as well as the release.

Check each managed exit and loop edge. A move ends responsibility in the
source and starts it in the recipient. Reacquisition creates a fresh obligation.
For `&owned(success)`, rejection leaves the caller responsible. A failure
before call entry also leaves named arguments with the caller. If an unnamed
intermediate could need cleanup, require a named local and explicit handling.
Reject unprovable paths instead of guessing at runtime.

## Foreign resources

Resource lifetime and operation status are separate. A valid C stream is
consumed by [fclose](https://man7.org/linux/man-pages/man3/fclose.3.html)
even when the final flush fails. Keep the status visible. Never retry
destruction just because a call reported failure.

An ordinary cleanup function can take `&owned &ref %Buffer` for mutable storage.
The libc declaration `declare i32 @fclose(ptr(%FILE))` takes the handle
by value. Leave that ABI intact. The [planned foreign contracts](compiler/ownership-contracts.md#acquisition-at-the-abi-boundary)
use consuming parameters. Avoid hard-coded libc names and type-wide ownership
of ordinary pointers or integers.

## Transition and review

1. [EO1](https://github.com/jacogr/xllc/issues/1029) changes both lowerers,
   compiler callers, inspection, fixtures and the live reference together.
   Bootstrap translates the valid subset. Native XLLC enforces obligations.
   Review expanded IR, release order, failures and three-generation verification.
2. [EO2](https://github.com/jacogr/xllc/issues/1030) improves diagnostics after
   that review. Show the acquisition, uncovered exit and a legal repair.
   Suggest a defer only when it preserves transfers and release order.
