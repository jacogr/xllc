<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# G9 review — append and local inference

Historical record. Paths and commands below refer to the suite at the time. For current cases, see the [fixture guide](../tooling.md#shared-tests).

This historical report preserves the syntax and measurements from the pilot. See the [language reference](../language.md) for current spellings.

**Recommendation.** Keep G7 for the independent snapshot that makes same-array append safe across growth. Keep G8 for operations on a known owner and G9 for locals whose type is clear from their source. Keep direct calls for other namespaces and explicit types at ambiguous boundaries. This pilot still propagates failure with an ordinary boolean. It provides no evidence that append needs G10. The [G9 decision](https://github.com/jacogr/xllc/issues/107) retained these features. See the [native comparison](#native-g9-comparison) for the evidence before production adoption.

## What changed at the call site

The [collection pilot](../../tests/suite/library/collections.xlls) uses the compiler's binding records. G7 called the shared append helper directly, including when its source was inside the same array.

```llvm
; G7 passes both addresses explicitly.
&try @array.append(&~items, &~items.data[1])

; G8 borrows the receiver for the first reference parameter.
&try ~items.append(&~items.data[1])
```

Inside the helper the first two operations evolved as follows. Each pair is an alternative.

```llvm
; G7 copies one erased element before calling reserve.
~snapshot: T = ~source
&try @array.grow(&~items, 1)

; G8 uses the canonical Array owner behind the descriptive alias.
~snapshot: T = ~source
&try ~items.grow(1)

; G9 infers T from the referenced object and retains the independent copy.
~snapshot = ~source
&try ~items.grow(1)
```

All three finish with the same code. The destination address must come from the updated header. Only a successful copy publishes another live record.

```llvm
~items.data[~items.len] = ~snapshot
~items.len = add i64 ~items.len, 1
&ret true
```

G8's checked-in fixture used receivers for reserve in the shared table test and kept direct calls in append. The [G8 receiver comparison](../../tests/suite/library/receiver.xlls) restores just `~snapshot: T` in the G9 fixture. Expanding the G7 fixture at `6de9ce6`, the G8 fixture and this receiver variant with `d4e1738`, and the inferred fixture with G9 produced identical IR (402,540 bytes each) using the same included sources. The shorter forms add no runtime work in this example. The aligned stack slot, two shallow copies and checked grow call remain.

## Where inference stops

The [focused cases](../../tests/suite/generics/calls/locals.xlls) use a producer whose only generic evidence is its result. These two examples have different sources of evidence.

```llvm
; The field annotation ptr(i32) supplies the result layout.
~result.out = @obtain(~front, &~trace)

; The later argument returns ptr(i32) and completes the earlier producer.
~selected = @first(@obtain(~slot, &~trace), @later(~slot, &~trace))
```

Discovery reads annotations without running expressions. Completion uses the immediate destination or a resolved outer parameter. Literal defaults stay provisional through nested calls. In a pair result, a known first component still supplies its layout when the second defaults or awaits context. Starting from zero, the second example records 49. The producer records the four-byte stride before the later argument appends nine. An indexed destination similarly records 84, with the index first. A new local initialized only by a result-only call still needs an annotation or explicit type argument.

An inferred reference selects one typed object. Use annotations for views, reinterpretation, named string records, numbers, null, zero initialization and unknown native results. A misspelled bare name can introduce a local. No later statement supplies evidence, no native opcode supplies a type and no iterative solver resolves mutually unknown calls. The bootstrap assumes consistent annotations.

## Cost and verification

Endpoint diffs for `bootstrap/xllc.py` include comments and blank lines. G7 added 83 net lines, G8 added 63 and G9 added 73.

| Range | Baseline | Added | Removed | Net | Lines before → after |
|---|---|---:|---:|---:|---:|
| G7–G9 | `cb8926b` | 283 | 64 | +219 | 1,386 → 1,605 |
| G1–G9 | `7d394d1` | 705 | 160 | +545 | 1,060 → 1,605 |

- The pre-G1, G6, G7, G8 and G9 translators all expanded the same `src/xllc.xlls` root and dependencies at `29a7e40` to identical IR (1,034,973 bytes). Assembling and linking each with LLVM 22.1.8 yielded intermediate compilers with byte-identical `inspect src/xllc.xlls` text (193,237 bytes) and `--json` output (293,154 bytes). Use the same checkout path because inspection includes file paths. This checks existing compiler behavior, leaving native support for these extensions and self-rebuild unverified.
- Run `make test` with `LLVM_BIN` pointing to the chosen toolchain. All 58 groups passed on LLVM 22.1.8. The focused `TEST=generic_locals` and `TEST=generic_reserve` cases passed on LLVM 16.0.6 and 22.1.8 on arm64 macOS.
- The append test checks spare capacity, forced growth, header and live record preservation on failure, and retry. The IR check verifies the snapshot before reserve and a fresh destination load before copying and publishing length. Failure uses an unsupported alignment through the raw ABI. Realloc may grow in place and the test does not force allocator exhaustion.
- Padding and object size must fit the available stack. A snapshot grants no ownership of referenced data. Explicit releases remain in the pilot. No cleanup omission or performance improvement is assumed.

## Native G7 comparison

The [direct-call fixture](../../tests/suite/library/append.xlls) and the [receiver and inference fixture](../../tests/suite/library/collections.xlls) use the same [append checks](../../tests/suite/library/append_checks.xlls). Both now run through Python and native expansion. Each supplies its own append helper and a small adapter for the binding records.

Run `make test TEST=native_erased` to check the native copy order and execute the G7 fixture. The test follows the snapshot from the original source through growth, checks that the destination uses the reloaded data pointer, and requires the length store to follow the copy. A rejected alignment at full capacity must preserve the data pointer, capacity, length and live contents before a successful retry.

## Native G8 comparison

Run `make test TEST=native_receivers` to compare the native LLVM output for the direct and receiver forms byte for byte. Both use the same binding records and append checks. The receiver form borrows the array for both append and growth, with the element layout inferred from the collection.

## Native G9 comparison

Run `make test TEST=native_append_parity` to compare the [direct](../../tests/suite/library/append.xlls), [receiver](../../tests/suite/library/receiver.xlls) and [inferred](../../tests/suite/library/collections.xlls) forms. Each includes the same [append checks](../../tests/suite/library/append_checks.xlls) and [reserve comparison](../../tests/suite/library/growth.xlls). The test assembles and executes the exact IR it compared.

### Results before R4

On arm64 macOS at `0fc2a99`, LLVM 16.0.6 and 22.1.8 each passed all six executions under `lli` and again after compiling the same bitcode with Clang `-O2`. These sizes describe this revision and its includes.

| Expansion path | Direct | Receiver | Inferred |
| --- | ---: | ---: | ---: |
| Python bootstrap | 588,901 bytes | 588,901 bytes | 588,901 bytes |
| Native compiler | 597,969 bytes | 597,969 bytes | 597,969 bytes |

**IR.** Each row was byte-identical across all three forms. Across rows, Python names hidden layouts by binder (`%xllc.size.T`) and native expansion uses ordinals (`%xllc.size.0`). Temporary and block numbering differ, as do the indices of generated string globals. After consistently renaming generated registers, labels and layouts, `@pilot.push`, `@array.append`, `@array.grow` and `@array.reserve_typed` matched exactly. The comparison keeps argument order, constants, branch targets and def-use relationships intact.

**Inspection.** Python has no inspection command. For each physical input, the Python-built compiler A and its native rebuild B produced byte-identical text, JSON and expanded IR. Inspection covered 351 declarations in 34 files. Across variants the text differed only in the root path. JSON retained that path and the byte ranges of the changed bodies and subsequent declarations. Selecting those ranges recovers the original snapshot and call spellings.

**Execution.** Every run exited zero with empty stdout and stderr. Mutating the first binding left the spare-capacity copy unchanged. At full capacity, the rejected alignment preserved the pointer, capacity, length and live records. Retrying from the same array grew capacity and published one record. Both paths copied the source before growth, reloaded the data pointer afterward and copied the snapshot before updating the length. The test allows in-place reallocation. It exercises alignment rejection without simulating allocator exhaustion.

This comparison supports reviewing receiver and inference choices at [R4](https://github.com/jacogr/xllc/issues/200). Production collections and the bootstrap language remain unchanged.

Run `make test TEST=native_nested_inference` to compare nested calls with explicit type arguments. The [native fixture](../../tests/suite/generics/calls/nested.xlls) uses numeric defaults to exercise width selection. The Python pilot in `generic_locals.xlls` assumes consistent annotations and passes byte strings to wider pointer parameters. Native validation rejects that pointer mismatch.
