<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Domain types and optional libraries

This is a delivery plan. Examples combine proposed features. Check the [language reference](../language.md) and [bootstrap subset](bootstrap.md) for current support. The compiler provides typing and control flow. [xllc-lib](https://github.com/jacogr/xllc-lib) provides optional helpers through ordinary quoted file imports. Applications own protocol rules, instruction sets and error domains.

## Integer domains

```llvm
%Slot = &alias(distinct) i32
%Height = &alias %Slot
%Opcode = &enum i8 { Trap, Fallthrough, Ecalli = 10 }
%DecodeError = &enum i32 { Truncated, InvalidLength }
```

D1 gives each module-level distinct integer declaration an identity. Preserve it in managed calls, generic evidence, receiver lookup, diagnostics and inspection. Transparent aliases retain the same identity. Keep LLVM layout and ABI unchanged. D2 adds typed constant groups. Keep existing untyped `&enum Type` independent of an unrelated `%Type`. Preserve numbering, explicit values, duplicate numeric codes and selective imports. Check representability even on automatic increments. Aliasing a domain creates no extra member names.

Fitting untyped literals take their context. Typed members carry their domain before substitution. A known scalar crosses one immediate boundary explicitly, as in `%Opcode ~byte` or `i8 ~opcode`. Cross sibling domains through the underlying integer. Width changes use LLVM. A changed scalar interpretation yields a value. A matching assertion retains storage. The enum is open, so an interpreter can dispatch unknown bytes to a default block. Validation belongs to the application.

```llvm
define %Opcode @fetch(ptr(&const i8) %bytes, i64 %pc) {
    &ret (ptr(&const %Opcode) %bytes)[%pc]
}
```

Explicit pointer views keep address space and nested protection. An explicitly reinterpreted writable address may supply a writable borrow, as in `&ref ~op: %Opcode = ptr(%Opcode) &addr(~byte)`. Reinterpreting a loaded value cannot grant a writable reference. Callers remain responsible for bounds, lifetime, alignment and byte order. Raw LLVM retains its spelling. Use `&typeof` for the lowered type and existing operand expansion for members.

## Qualified views

Q1 opts a binder into qualification preservation with `<T: &const>`. Keep exact access evidence through aliases, nested records, forwarded calls and receivers. Permit by-value weakening from `%Slice(T)` to `%Slice(&const T)` only when the declaration safely preserves that access. Reject paths through writable slots that could replace a protected descriptor or strengthen access. Keep ordinary owning collections invariant. A read-only slot holding a pointer still has the existing shallow semantics.

Use a borrowed pointer and an i64 element count. A writable view uses `%Slice(T)` and a read-only view uses `%Slice(&const T)`. Expose byte-oriented `%Bytes` and `%Str` spellings over the read-only byte view. Paths and slices may contain arbitrary bytes. No UTF-8 validation or termination is implied. Pointer/count and array constructors preserve access and lifetime. Checked indexing and subslicing return absence on invalid ranges. Check the start before subtracting and compare the requested count with the remainder.

## Absence, failure and ownership

F1 propagates absence from `?U` into `?T` using `&try`. Present false and zero remain successful. F2 adds `!(E)T` with a separate status so code zero can be a failure. Propagate matching error identities directly. Require a local handler for translating a different error domain. Finalize error binding syntax and error storage at the F2 ABI review. F3 translates absence or a false guard into a specified failure. Evaluate the replacement only on the negative path. Never silently discard an existing typed error.

```llvm
define !(%DecodeError)%Slot @slot.decode(&ref %Reader ~r) {
    %word = &try(&DecodeError::Truncated) ~r.le32()
    &ret %Slot %word
}
```

A guard can use `&try(&DecodeError::InvalidLength) icmp ule i64 ~len, 1024`. Bounded reads return absence without advancing. A successful read commits its own cursor change. To make a sequence atomic, decode through a copied borrowed reader and assign it back only after all fields succeed. Cleanup alone never rewinds the reader.

### Existing bootstrap boundary

Python already supports the following concrete pattern inside a fallible owning producer with a matching consumer.

```llvm
~item = &try @acquire()
&try @finish(~item)
&ret &move ~item
```

The existing `&owned !T` ABI returns i1 and receives independent success storage. Acquire once, activate only on success and clean up any active partial owner in the producer on failure. A later failure destroys the acquired local. Moving captures the value and disarms that local before cleanup. Publish only on success. A fresh receiving binding owns the result exactly once. Preserve that order on forwarded and typed paths. Avoid forwarding the caller's output directly through work that may still fail.

Keep the [MS5b trace](../../tests/suite/lifetime/bootstrap/results.xlls) as a cross-stage check. Native optional owners can exercise F1. Python needs no optional owners, typed error ABI, generic owners or direct owning forwarding for this library rollout. Revisit only when compiler sources need them. Keep library-only facilities independent of the source bootstrap.

## Trait dispatch

TR1 permits explicit overrides such as `&impl %Key for %Slot { hash = @i32.hash, equal = @i32.equal }`. Adapt only read-only Self parameters to the immediate underlying scalar by value or read-only borrow. Check callers against the trait with Self bound to the domain. Preserve exact writable parameters and ordinary method discovery. Destruction remains independent.

TR2 uses conventional lookup first. An incompatible visible conventional function is an error. On a miss for a concrete named owner, select a unique reachable trait operation. Two traits are ambiguous even with identical targets. Neither arguments nor import order break ties. An empty import can bring behaviour, including private implementation targets, without exposing names. Generic receivers use declared bounds alone. A concrete call and a bound call may deliberately select different functions.

TR3 makes `%Key::hash(~slot)` explicit on both paths. Require a visible trait name and reachable implementation or matching bound. Record trait, implementation and target in inspection and reference reporting. Preserve native SSA syntax. Avoid automatic inheritance, writable delegation and overload resolution.

## Delivery and review

Start D1, F1 and LIB0 independently. Sequence type matcher edits behind the D1 review. Each compiler change includes focused fixtures, actionable diagnostics and relevant inspection results. Keep examples and expected outputs in files. Update the shipped reference when a feature lands.

| Compiler work | Dependency and review |
|---|---|
| [D1](https://github.com/jacogr/xllc/issues/979) and [D2](https://github.com/jacogr/xllc/issues/982) | Review nominal identity under [#978](https://github.com/jacogr/xllc/issues/978) before typed enums |
| [Q1](https://github.com/jacogr/xllc/issues/981) | Review mutable and nested counterexamples before adopting library views |
| [F1](https://github.com/jacogr/xllc/issues/980), [F2](https://github.com/jacogr/xllc/issues/983), [F3](https://github.com/jacogr/xllc/issues/984) | F2 follows F1 and D2. Review ABI and cleanup before F3 |
| [TR1](https://github.com/jacogr/xllc/issues/985), [TR2](https://github.com/jacogr/xllc/issues/986), [TR3](https://github.com/jacogr/xllc/issues/987) | Sequence after D1. Exercise D2 and review combined lookup before adoption |

| Library work | Dependency and review |
|---|---|
| [LIB0](https://github.com/jacogr/xllc-lib/issues/1) | Review minimal Make, fixture and nightly workflow with a local override |
| [LIB1](https://github.com/jacogr/xllc-lib/issues/2) | After LIB0. Verify explicit-width LE and BE reads and writes at offset one, using align 1 and byte swaps as needed |
| [LIB2](https://github.com/jacogr/xllc-lib/issues/3) | After LIB0 and a Q1 nightly. Check aliases, constructors, ranges and protection |
| [LIB3](https://github.com/jacogr/xllc-lib/issues/4) | After LIB1, LIB2 and an F1 nightly. Check optional byte, peek, take and fixed-width reads, including truncated retries |
| [LIB4](https://github.com/jacogr/xllc-lib/issues/5) | After LIB1 and LIB2. Check capacity before changing bytes or position. Review reader and writer together |
| [LIB5](https://github.com/jacogr/xllc-lib/issues/6) | After LIB0 and a nightly with domains and TR1–TR3. Pilot integer operations with a real consumer |

Keep helpers in lib/ with slice, str, endian, read, write, reader and writer files. Width is explicit on the wire even if a domain changes representation. Avoid arbitrary generic deserialization. Keep compiler-local helpers until the external API is stable. Then review individual migrations against a pinned submodule, including bootstrap compatibility and bitcode verification. Logical library imports remain separate.

## Compiler adoption

The bootstrap must build from pinned sources with no previous compiler. The library can develop against a nightly. Only modules reached from the compiler root constrain the Python subset. The installed compiler needs neither checkout at runtime.

| Work | Gate |
|---|---|
| [LA1](https://github.com/jacogr/xllc/issues/1001), [LA2 / LIB6](https://github.com/jacogr/xllc-lib/issues/13), [LA3](https://github.com/jacogr/xllc/issues/1005) | Pin the merged helper revision and import counted byte operations from `vendor/xllc-lib`. Keep the current string API. Verify the depfile, offline build, lookup behaviour and fixpoint before replacing storage types. |
| [LA4](https://github.com/jacogr/xllc/issues/1004), [LA5](https://github.com/jacogr/xllc/issues/1006) | Support the qualified view declarations and optional results used in the slice module. Review Python growth against actual library imports. Native XLLC remains responsible for access checking. |
| [LA6](https://github.com/jacogr/xllc/issues/1002), [LA6b](https://github.com/jacogr/xllc/issues/1003) | Move typed allocation and growth forward in parallel. Keep fresh storage distinct from replacement of a live pointer slot. Test failed growth and rejection of writes through protected data. |
| [LA7](https://github.com/jacogr/xllc/issues/1007), [LA8](https://github.com/jacogr/xllc/issues/1008) | Audit heap and libc interfaces. Write into writable buffers before borrowing them. Use `&typeof(%Str)` where native LLVM needs a physical type. |
| [LA9](https://github.com/jacogr/xllc/issues/1009), [LA10](https://github.com/jacogr/xllc/issues/1010) | After those gates, adopt library slices and strings. Preserve the compiler's start/end slicing contract when calling start/count operations. Review bitcode identity, tests, build cost and remaining wrappers. |

The initial migration keeps compiler-specific UTF-8 processing and linear-probing indexing local. A library primitive accepts a pointer and a byte count, including zero bytes with a null pointer. Use `build/xllc inspect stage-2/xllc.xlls -I vendor/xllc-bindings/bindings/libc -I lib=vendor/xllc-lib/lib -I llvm=vendor/xllc-bindings/bindings/llvm --refs @bytes.equal` to check the actual call edge. See [source bootstrap](../tooling.md#source-bootstrap) for offline layout.
