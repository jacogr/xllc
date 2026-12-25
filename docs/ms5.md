<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Ownership spelling and the MS5 bootstrap pilot

This plan uses the new spelling throughout. See the [language reference](language.md#owned-bindings) and [bootstrap subset](bootstrap.md#ms4a-local-cleanup) for implemented support.

## Y24 · Qualify the binding and mark the transfer

[Y24 #951](https://github.com/jacogr/xllc/issues/951) replaces `&own` with `&owned` in local declarations, conditional bindings, results and parameters. Replace `&take` with `&owned(success)` on provisional parameters only. Retire both old tokens with migration diagnostics. Update both compilers, compiler sources, current examples and fixtures together. Preserve LLVM passthrough, quoted text, comments and historical reports.

| Parameter | When transfer commits | Failure |
|---|---|---|
| `&owned T ~value` | On entry after all arguments are prepared | The callee accounts for the value |
| `&owned(success) T ~value` | On acceptance by a successful call | The caller retains the value and can retry |

Both accept a named owner via `&move ~value`. A failure preparing later arguments precedes entry, so the caller still owns it. Preserve the existing rules for fresh arguments, status handling and committing all provisional arguments together. No new filters, ownership states or ABI parameters. The bootstrap continues to reject owning parameters throughout MS5.

## How a local acquires cleanup

A hook selects the destructor. A result signature tells the caller whether it receives ownership. There is no constructor list or naming convention. These independent native examples use a concrete type with a registered hook.

```llvm
declare &owned %Buffer @create()
declare %Buffer @ordinary()

; Each initializer below has a fresh destination.
~a = @create()
~b: %Buffer = @create()
&owned ~c = @create()
~d = @ordinary()
&owned ~e: %Buffer = zeroinitializer
~f = &move ~a
```

The first three calls each establish one obligation. A type annotation does not suppress it and an explicit marker does not double it. The fourth registers nothing. The fifth adopts a value whose empty state is safe to destroy. The last transfers responsibility from `~a` to `~f`. An ordinary result may be a borrowed view or a shallow copy. Adopt one explicitly only when its API actually transfers a valid, independently releasable value. An annotation cannot establish that fact. Changing a producer's ownership contract requires auditing its callers, even if its LLVM signature is unchanged.

## MS5a · Local moves

After Y24, [#952](https://github.com/jacogr/xllc/issues/952) extends Python to accept a whole concrete owner as the source of a fresh local initializer. Preserve native type equality and reject unsupported forms. Do not infer moves from last use.

Use one runtime activity bit per owning slot in the bootstrap. Activate after initialization. Capture the value, deactivate the source, then activate the destination without a fallible step between them. Register the destination at its own lexical position. Keep the source registration for sibling paths. Test its bit at cleanup and skip inactive entries. Fresh loop iterations establish their own active state. Ordinary deferred calls keep their existing order and behavior.

Clearing the source bytes would still run a destructor on a potentially meaningful zero value. Do not require a safe moved-from representation. Preserve the native rules for pending borrows, invalid moves and loop joins. Python may rely on controlled source for full path-sensitive validation. Test observable identity and order across straight-line moves, sibling exits, failed propagation and repeated scopes.

## MS5b · Concrete owning results

After MS5a, [#953](https://github.com/jacogr/xllc/issues/953) adds concrete `&owned %Type` and `&owned !%Type` results. A successful `&ret &move ~local` captures the payload before deactivating the source and running older cleanups. Use the existing direct result or status and hidden output pointer. Preserve private result staging on failure. The caller registers a fresh destination only on success. A later caller failure destroys the acquired value there.

Keep inferred and explicitly typed locals, with an optional redundant ownership marker for an owning result. No general adoption of ordinary call results in Python. Leave optional or erased results, reinitialization, partial moves and parameter transfers outside this pilot.

## MS5c · One producer and a review

After MS5b, [#954](https://github.com/jacogr/xllc/issues/954) exercises the path builder in an isolated fixture with a fallible caller.

```llvm
define private &owned !%Buffer @include.join(%Str %directory, %Str %path) {
    &owned ~name: %Buffer = zeroinitializer
    &try ~name.append(%directory)
    &try ~name.append(%path)
    &try ~name.append_byte(0)
    &ret &move ~name
}

define internal !void @check_join(%Str %directory, %Str %path) {
    ~name = &try @include.join(%directory, %path)
    &try icmp ne ptr ~name/data, null
    &ret
}
```

A failed append releases the partial path in the producer. On success the caller owns the terminated buffer. Verify its contents and cleanup on both subsequent success and failure.

The compiler's actual `@include.input` returns `i1`. Propagating a `!%Buffer` from that caller with `&try` produces `invalid_try_result`. Preserve its contract, diagnostics and dependency spelling. Keep this pilot in fixtures unless an existing compatible site clearly benefits without further language changes. Keep `@buffer.replace` for replacing live destinations and `@buffer.detach` for transferring an allocation separately from its descriptor.

Review the pair against the existing explicit defer. Compare readability, bootstrap complexity, success and failure traces, diagnostics, expansion and object size, and matched build timings. Build all three generations, run the suite and compare stage 2 with final bitcode using `make verify`. Record whether to keep, revise or revert before wider adoption. Owning parameters and borrow checking require separate decisions.
