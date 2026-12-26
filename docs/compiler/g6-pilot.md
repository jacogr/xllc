<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# G6 review — shared collection headers

Historical record. Paths and commands below refer to the suite at the time. For current cases, see the [fixture guide](../tooling.md#shared-tests).

This historical report preserves the syntax and measurements from the pilot. See the [language reference](../language.md) for current spellings.

**Recommendation.** Keep fixed headers and transparent aliases for repeated operations on collections. The shared reserve call takes one owner and a count. It removes the opportunity to pair one table's data with another table's capacity or length. Keep G4 for independent pointer slots. Leave production unchanged until native expansion supports these forms. Neither reserve nor the concrete field writes in this pilot require G7 erased copies. Decide that scope separately on [#104](https://github.com/jacogr/xllc/issues/104).

## Two tables and three interfaces

The [executable comparison](../../tests/suite/library/collections.xlls) imports the actual [binding and definition records](../../stage-2/module/bindings.xlls), the [G4 wrapper](https://github.com/jacogr/xllc/blob/a3139ef7e0ebe9bbffe09731d1edc9ac57e1c1ca/tests/suite/library/typed.xlls) and the [raw allocator](../../vendor/xllc-lib/lib/array.xlls). Production uses these two headers and five-argument calls.

```llvm
%Bindings = &struct { data: ptr(%Binding), len: i64, cap: i64 }
%Definitions = &struct { data: ptr(%Definition), len: i64, cap: i64 }

; Each stride must agree with the corresponding pointer field.
&try @array.reserve(&~bindings.data, &~bindings.cap, ~bindings.len, 1, &sizeof(%Binding))
; The second table stores a different record.
&try @array.reserve(&~defs.data, &~defs.cap, ~defs.len, 1, &sizeof(%Definition))
```

[G4](g4-pilot.md#helper-bodies-and-invariants) keeps these headers and infers the layout from the pointer slot. The caller still selects three fields per table. In the pilot, `%b` and `%d` hold the initial capacities. With one live record, each request forces growth.

```llvm
; The binding data slot selects the stride.
&try @array.reserve_typed(&~bindings.data, &~bindings.cap, ~bindings.len, %b)
; The definition data slot supplies its own stride.
&try @array.reserve_typed(&~defs.data, &~defs.cap, ~defs.len, %d)
```

The alternative uses descriptive aliases with a pilot prefix so both versions coexist. The only new helper forwards the inferred size and alignment to G4.

```llvm
%Array = &struct<T> { data: ptr(T), len: i64, cap: i64 }
%Pilot.Bindings = &alias %Array(%Binding)
%Pilot.Definitions = &alias %Array(%Definition)

; Obtain all three fields from the same owner.
define<T> internal i1 @array.grow(&ref %Array(T) ~items, i64 %extra) {
	&ret @array.reserve_typed(&~items.data, &~items.cap, ~items.len, %extra)
}

; Both empty arrays already carry enough evidence for the first reservation.
&try @array.grow(&~bindings, 1)
; Select the definition layout through the second alias.
&try @array.grow(&~defs, 1)
```

The raw call passes five LLVM operands. G4 passes six including its layout pair. G6 passes four including the pair, then calls G4. The unoptimized pilot adds a call layer. It emits one shared header and one grow body, with no alias symbols or per-instance layout fields. Six single-line headers in the pinned compiler use this data, length and capacity shape. The two tested tables show where sharing helps. A common shape alone does not establish interchangeable ownership or growth policies.

## Evidence and limits

The comparison pins all compiler inputs to `c41cf0d`. Counts include comments and blank lines in `bootstrap/xllc.py` and use endpoint diffs.

| Change | Baseline | Added | Removed | Net | Lines before → after |
|---|---|---:|---:|---:|---:|
| G6 | `c41cf0d` | 56 | 17 | +39 | 1,347 → 1,386 |
| G5–G6 | `1b8e060` | 125 | 24 | +101 | 1,285 → 1,386 |
| G1–G6 | `7d394d1` | 459 | 133 | +326 | 1,060 → 1,386 |

- Run `make test TEST=generic_aliases` and `make test TEST=generic_reserve` with `LLVM_BIN` set to the toolchain's bin directory. Both passed on LLVM 16.0.6 and 22.1.8 on arm64 macOS. The full `make test` run passed all 52 groups on LLVM 22.1.8. The final stride and shared-body assertions also passed in focused runs on both versions.
- The concrete path allocates with raw reserve and grows with G4. The shared path uses G6 for both steps. Both verify larger capacities and intact first records. G6 also checks unchanged lengths, writes and reads slots beyond the old capacity, and checks both strides in the emitted calls. The caller reacquires addresses after growth and frees all four buffers on either outcome.
- The pre-G1, G4 and G6 translators expanded the same compiler root to byte-identical IR (944,042 bytes). After assembly and linking with LLVM 22.1.8, the three intermediate compilers produced identical `inspect src/xllc.xlls` text (179,431 bytes) and `--json` output (273,185 bytes). These comparisons cover the existing compiler source only. They do not establish native support for aliases or a self-rebuild.
- The helper inherits the G4 alignment ceiling of eight bytes and checked capacity arithmetic. The pilot neither forces realloc to move nor measures optimized performance. It establishes no new cleanup omissions. Aliases are transparent and grant no separate type identity or access protection.

## Native reserve comparison

Run `make test TEST=generic_reserve` with the native compiler selected. [The reserve fixture](../../tests/suite/library/reserve.xlls) compares the concrete tables and aliased headers using the same [growth checks](../../tests/suite/library/growth.xlls) as the Python append pilot. Direct calls keep reserve independent of receiver syntax. Only the raw allocator calls need opaque slot views. Production collections remain unchanged.

`make test TEST=native_aliases` checks the native IR for one header, one grow body and two calls with each record's stride. The reproduction suite compares both the reserve result and the recursive [alias example](../../tests/suite/generics/calls/aliases.xlls) against the bootstrap.
