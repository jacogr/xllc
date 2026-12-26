<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Ownership spelling and the MS5 bootstrap pilot

This historical pilot predates [explicit memory management](../explicit-memory.md). Its activity bits and implicit releases are retired. Current scanner callers explicitly defer `@scanner.destroy`. See the [language reference](../language.md#owned-bindings) and [bootstrap subset](bootstrap.md#ms4a-local-cleanup) for implemented support.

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

[MS5c #954](https://github.com/jacogr/xllc/issues/954) uses an ordinary owning result in the compiler and exercises fallible transfer separately.

### Scanner ownership

[`@scanner.init`](../../stage-2/source/scanner.xlls) moves a zero-initialized `%Scanner` into its result. The scanner owns only its delimiter stack. The source bytes and diagnostic collector remain borrowed. No operation between initialization and return can fail. Every caller binds a fresh local and gets one automatic registration.

Before the change, `inspect --refs` found 35 calls each to `@scanner.init` and `@scanner.destroy` across 34 functions in 23 files. Three releases used explicit defers. The rest were manual. After sharing the parameter scanner between function types and declarations, 34 initialization sites remain and there are no explicit releases. A wrapper such as `@include.range` can now return the scan result directly.

Entry scanning ends before body lowering. The single-operand scan ends before type discovery and materialization. Argument discovery ends before recursive completion. Loop-local scanners unwind on each iteration. In the [direct scanner fixture](../../tests/suite/internals/native_scanner.xlls), the child releases before the parent resumes and the parent releases before the context closes. Some releases now follow short bookkeeping or replay steps, including restoring control depth and finishing an emitted call. These paths retain the stack until lexical exit. Each iteration releases its local scanners before the next iteration starts.

### Fallible path fixture

The [isolated path builder](../../tests/suite/library/include_join.xlls) uses the compiler's buffer operations with a `!void` caller. The producer starts with `&owned ~name: %Buffer = zeroinitializer`, appends the directory, path and NUL, then returns `&move ~name`. The caller infers ownership through `~name = &try @include.join(...)`. A checked length overflow rejects the second append before any path bytes are read. The other cases check the complete terminated spelling before caller failure or success.

Run `make test TEST=library/include-join` for both stages and the native cleanup plans. In scratch builds, tracing entry to the actual buffer destructor showed exactly three releases in each program, one four-byte directory and two nine-byte terminated paths. Both programs also passed AddressSanitizer on Darwin with leak detection disabled.

Production `@include.input` still returns `i1`. Propagating a fallible payload there would change the error contract. Keep partial file bytes and status, dependency spelling, `@buffer.replace` and `@buffer.take` unchanged.

### Pilot measurements

Compared with `243ecd5` on Darwin arm64, LLVM 22, using the same bootstrap, version bytes and libc bindings. Three runs per tree ran in pairs with starting order reversed for the middle pair. Times are medians of separate source builds, including all three links. The total ranges overlapped (6.04–6.36 s and 6.13–6.48 s). These short runs do not establish a speed change.

| Measure | Explicit releases | Owned result |
|---|---:|---:|
| Python translation to A | 2.657 s | 2.665 s |
| Three-generation build | 6.075 s | 6.223 s |
| Peak RSS in Python / A / B translations, MiB | 78.3 / 71.3 / 72.1 | 78.9 / 72.2 / 70.3 |
| Bootstrap bitcode, bytes | 1,354,752 | 1,358,432 |
| Native bitcode, bytes | 1,351,968 | 1,353,808 |
| Native textual IR, bytes | 4,213,677 | 4,219,092 |
| Static calls to scanner destruction in native IR | 53 | 71 |
| Clang object at O0, bytes | 949,464 | 952,528 |
| Clang object at O2, bytes | 820,416 | 820,784 |

Static calls include separate exits. To measure execution, scratch IR probes counted scanner initialization and destruction, checked stack identity and nesting at reservation and release, and summed live capacities. Both compilers expanded each tree to identical IR for that input. Each initialized and released 139,922 scanners on the original input and 139,708 on the revised input. Both peaked at 23 simultaneous scanners and 120 reserved delimiter entries in aggregate. The malformed 257-opener probe grew a stack to 512 entries and left none allocated. The direct scanner fixture released both allocated stacks in reverse order. All 45 matched rejection probes preserved status and both output streams across A, B and final.

**Review decision** — Retain MS5b and the MS5c scanner pilot. The compiler loses 40 source lines and the manual release pairs while preserving measured cleanup behavior. The optimized object grew by 368 bytes. Keep the fallible example isolated. The [SC2 review](implementation.md#sc2-adoption-and-review) retained all three lexical scope pilots and opened selective cleanup adoption.
