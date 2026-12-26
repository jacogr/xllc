<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# G4 review — typed creation and growth

Historical record. Paths and commands below refer to the suite at the time. For current cases, see the [fixture guide](../tooling.md#shared-tests).

This historical report preserves the syntax and measurements from the pilot. See the [language reference](../language.md) for current spellings.

## Native review for [L4](https://github.com/jacogr/xllc/issues/144)

**Keep the wrappers isolated pending [R1 review](https://github.com/jacogr/xllc/issues/197).** Native expansion now handles both calls. The [reserve wrapper](https://github.com/jacogr/xllc/blob/a3139ef7e0ebe9bbffe09731d1edc9ac57e1c1ca/tests/suite/library/typed.xlls) needs one explicit local `&ref ~raw: ptr = &~data` at the raw allocator boundary. Passing the typed slot directly there would erase a nested pointee annotation. This view preserves the address of the original slot, so successful growth still updates its owner.

Run `make test TEST=library/allocation` with `LLVM_BIN` set to the toolchain directory. This exercises both `stage-1/xllc.py` and the native compiler. The [reproduction harness](../tooling.md#native-expansion-reproduction) compares the exit status and both output streams from Python and native generations A and B.

- With compiler sources at `60ece99` on arm64 macOS, Python 3.14.2 and native B produced programs that exited zero with empty output. Both passed LLVM 16.0.6 and 22.1.8 under `lli` and after linking with Clang `-O2`. Both also passed LLVM 22 AddressSanitizer.
- All nine inferred size and alignment pairs agreed across translators. Supplying `<%Type>` at the descriptor site and `<%Binding>` at the four binding sites gave byte-identical IR to inference within each translator. Python emitted 456,620 bytes and native B emitted 464,086 bytes.
- Each rejected creation preserved the output pointer, its child link, the arena head and its cursor. Each rejected reserve preserved data, capacity, length and the first live record. The [fixture](../../tests/suite/library/allocation.xlls) covers zero stride, excessive alignment and checked arithmetic failures. A separate mismatched explicit type produced `invalid_reference_argument` at `&~out` and left an existing expansion file intact.
- This pilot assumes 64-bit pointers and alignment up to eight bytes. It does not force allocator exhaustion or relocation, or measure performance. Keep explicit initialization, cleanup and address reacquisition after growth.

The live [function interface](../../stage-2/module/functions.xlls) now delegates descriptor creation to [`@type.address`](../../stage-2/module/type.xlls), which also handles views and variable flags. R1 should preserve that logic and review failure publication at its callers. The [bindings table](../../stage-2/module/bindings.xlls) already uses a local opaque slot view. The pilot moves that conversion into the wrapper and leaves the live sites unchanged.

## Original Python pilot at `92a675c`

**Recommendation for the scope review.** Keep the G1–G3 implementation and the two [pilot wrappers](https://github.com/jacogr/xllc/blob/a3139ef7e0ebe9bbffe09731d1edc9ac57e1c1ca/tests/suite/library/typed.xlls) as tested examples. Prefer inference where the caller already supplies a typed output slot. Keep explicit type arguments for calls that lack evidence. Leave the live compiler on its existing raw helpers until native expansion can translate the same calls.

The pilot uses the compiler at `92a675c`. It changes neither the translator nor production sources. The [executable fixture](../../tests/suite/library/allocation.xlls) includes the real parameter and binding definitions, the arena and the realloc-based array implementation. Run it with `make test TEST=generic_allocation LLVM_BIN=/path/to/llvm/bin`.

### What changes at the two sites

The reference path in [function.interface](../../stage-2/module/functions.xlls#L81) currently stores the allocation result before testing it.

```llvm
~arg.expected = @arena.alloc(~parser.arena, 1, &sizeof(%Type))
; Abort before initializing a null descriptor.
&try icmp ne ptr ~arg.expected, null
~arg.expected[] = zeroinitializer
```

With a typed output slot the caller still owns initialization. The wrapper leaves the old pointer intact on failure. This differs from the original assignment of null. The surrounding function already returns immediately on failure.

```llvm
; Publish the new descriptor only after allocation succeeds.
&try @arena.create(~parser.arena, &~arg.expected)
~arg.expected[] = zeroinitializer
```

[bindings.add](../../stage-2/module/bindings.xlls#L44) supplies the stride separately from the pointer. The pilot takes it from the type of the same field. These are alternative calls.

```llvm
; Current call supplies a stride that must agree with the data field.
&try @array.reserve(&~bindings.data, &~bindings.cap, ~bindings.len, 1, &sizeof(%Binding))

; The typed wrapper obtains the stride and alignment from the data slot.
&try @array.reserve_typed(&~bindings.data, &~bindings.cap, ~bindings.len, 1)
```

The explicit G2 forms are `@arena.create<%Type>` and `@array.reserve_typed<%Binding>` with the same value arguments. Substituting these spellings at the typed production-shaped sites in the fixture yielded identical expanded IR (389,889 bytes). Both forms pass two extra i64 values to the wrapper. The raw helpers still perform the allocation. Inference removes a repeated type name and keeps an unrelated type from being selected accidentally at these sites.

### Helper bodies and invariants

The following bodies show the complete calls into [arena.alloc](../../vendor/xllc-lib/lib/memory/arena.xlls) and [array.reserve](../../vendor/xllc-lib/lib/array.xlls). Distinct names allow both interfaces in one module.

```llvm
; Allocate one object without claiming to know its initial value.
define<T> internal i1 @arena.create(&ref %Arena ~arena, &ref ptr(T) ~out) {
	; Empty objects have no distinct slot.
	&try icmp ne i64 &sizeof(T), 0
	; The arena advances in multiples of eight.
	&try icmp ule i64 &alignof(T), 8
	%slot = @arena.alloc(&~arena, 1, &sizeof(T))
	; Keep the old output on failure.
	&try icmp ne ptr %slot, null
	~out = %slot
	&ret true
}

; Validate the layout before the raw spare-capacity shortcut.
define<T> internal i1 @array.reserve_typed(&ref ptr(T) ~data, &ref i64 ~cap, i64 %len, i64 %extra) {
	; Use the same conservative ceiling for realloc storage.
	&try icmp ule i64 &alignof(T), 8
	~bytes: i64
	; Check zero stride and current capacity in bytes even without growth.
	&try @array.bytes(~cap, &sizeof(T), &~bytes)
	&ret @array.reserve(&~data, &~cap, %len, %extra, &sizeof(T))
}
```

The arena checks payload size, rounding and block growth. Reserve retains the existing doubling policy, checked addition, checked byte multiplication and commit after successful realloc. The wrapper adds an alignment check and a checked conversion of existing capacity on every call. This extra work also applies when storage is reused. Callers must reacquire addresses after growth and publish length separately.

### Evidence and limits

- LLVM 16.0.6 and 22.1.8 ran the unoptimized pilot successfully on arm64 macOS. LLVM 22.1.8 passed all 47 test groups with `make test`. The fixture uses the host layout for libc calls and checks that the vector used for rejection requires more than eight-byte alignment.
- The fixture allocates a descriptor that the caller zero-initializes, grows a binding table beyond its initial capacity and checks records on both sides of that boundary. It checks zero stride and unsupported alignment for creation and for reserve with spare capacity and forced growth. It checks arena padding overflow, impossible existing capacity in bytes, length addition overflow and growth byte overflow. Each rejection preserves the live output or pointer and capacity. The overflow probes for arena rounding and impossible capacity inject extreme strides through the raw LLVM calling convention.
- This tests arithmetic rejection and successful allocation. It does not force system allocator exhaustion or require realloc to move. The pilot assumes ordinary 64-bit host pointers, LLVM-provided ABI alignments and storage supporting up to eight bytes of alignment. It supplies no over-aligned allocator, erased value initialization or ownership policy.
- Comparing `bootstrap/xllc.py` at `7d394d1` (before G1) and `92a675c` gives 342 added and 117 removed lines, from 1,060 to 1,285 lines including comments. G4 adds zero translator lines. The two wrappers alone would be a weak reason to grow the translator further.
- On the same current compiler sources, Python 3.14.2 took median 334 ms before and 333 ms after for `read_module` plus `expand`. Ten warm in-process runs per version alternated order. Ranges were 331–360 ms and 329–402 ms. These overlapping measurements give no evidence of a speedup. They exclude assembly, linking and program execution.
- The compiler root expanded identically (865,307 bytes) with both translator revisions. All 13 pre-G1 run/pass modules also matched byte for byte. Linking both compiler builds with LLVM 22 and running `inspect src/xllc.xlls` with and without `--json` yielded identical text (168,784 bytes) and JSON (257,048 bytes). Native self-rebuild remains unavailable at this revision. These checks cover the intermediate compiler only.

### Scope decision requested

There are nine single-record arena allocations using `&sizeof` and fourteen reserve calls in `src/` at this revision. They offer concrete targets for typed slots once native support exists. Keep raw byte and variable-count allocation available. Defer G5 collection headers and G6 aliases until repeated header operations justify them. The concrete headers already supply both required types. Neither wrapper needs G7 erased copies, G8 receivers, G9 destination inference or G10 value-returning error propagation. Revisit those separately with a caller that needs them.

Keep explicit release in the fixtures and production code. Only resource release safe to defer until process exit is a candidate for omission in intermediate A. File completion, diagnostics, child status and failure propagation remain observable. This pilot does not establish a safe bound for omitting any specific cleanup. The scope decision remains with the project before G5.
