<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native alignment plan

These changes target stage 2. Keep the compiler and shared library within
the existing bootstrap subset. Update the [language reference](../language.md)
as each feature ships.

## Storage must satisfy the type

[AL1](https://github.com/jacogr/xllc/issues/1248) covers ordinary storage.
On Darwin arm64, a record ending in `[0 x i128]` reported 16-byte alignment
but its stack address had remainder 8 modulo 16 at both O0 and O3. The
same reproducer with the macOS profile's data layout yielded remainder 0.

Check when the LLVM reader assigns omitted alignments. Compare implicit and
explicit targets, including the layout presented to the reader before
optimization. Preserve authored layouts and ordinary LLVM passthrough.
Verify actual addresses, loads and stores for scalars, arrays and nested
records. A caller should never have to request the type's natural alignment.

## Align one allocation

[AL2](https://github.com/jacogr/xllc/issues/1249) follows the AL1 review.

```llvm
~thread: %Thread align 64 = zeroinitializer
~counters: [8 x i64] align 32
```

A positive power-of-two decimal value in bytes requests a minimum for the
allocation. Keep the natural alignment as a floor. Reject a request if the
compiler cannot guarantee it. Preserve LLVM's explicit `alloca` form and
the existing type, stride and `&alignof` result. In the example, the array
starts on a 32-byte boundary and its elements remain eight bytes apart.

Start with explicitly typed, fixed-layout mutable locals, including
`&owned` bindings. Exclude inferred bindings, borrowed addresses and
runtime-sized generic slots. Verify address and initialization behavior
before starting AL3.

## Align every instance

[AL3](https://github.com/jacogr/xllc/issues/1250) follows the AL2 review.

```llvm
%Counter = &struct align 64 {
    value: i64
}
```

The type carries the minimum into every containing record, array element
and generic layout argument. An array of these counters has a 64-byte
stride. Check both size and alignment with LLVM on each supported target.

Evaluate a trailing zero-length vector field for verified powers of two
through 64 bytes. LLVM must produce the promised layout. Reject unsupported
combinations. Keep synthetic fields out of source field lists and indexes.
Check aggregate constants, initialization, global storage, native ABI and
inspection explicitly. Document any physical representation changes for
native LLVM consumers. Review the evidence before library adoption.

## Allocate and grow aligned collections

[AL4](https://github.com/jacogr/xllc-lib/issues/65) follows AL3 and a
verified compiler nightly. The current arena and growable array reject
alignments above eight bytes. Keep that protection until each path can
honor the requested alignment. Check base addresses, padding arithmetic,
block changes, element stride and matching release operations. On failed
growth retain the original pointer, capacity and live elements.

Verify the library on Darwin and Linux before updating the compiler pin.
Review allocation costs and run the compiler bootstrap and full suite.
