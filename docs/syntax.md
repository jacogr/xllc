<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Y · Syntax migrations

This record covers the syntax migration that preceded [module visibility](modules.md). The [language reference](language.md) describes the current spellings. Earlier forms below document the migration only. Both compilers use the same field and enum spellings. There is no compatibility mode.

See [Y17–Y23](#y17y23) for the next migration of declarations, queries and byte literals.

## Reading the syntax

| Spelling | Meaning |
|---|---|
| `%parser.token`, `@buffer.append` | One LLVM identifier each |
| `~parser/token/kind` | Select nested fields in storage |
| `%token/span/start` | Select a field of an aggregate SSA value |
| `%p[]/len`, `~items[~i][]/slot` | Explicit pointer dereference followed by field selection |
| `~parser/output.append(~text)` | Select storage, then call a receiver operation |
| `&len(~array)`, `~buffer/len` | Fixed length query and declared field respectively |
| `&Token::Identifier`, `&Diagnostic.MaxFacts` | Enum member and standalone dotted constant respectively |
| `libc::@malloc` | Namespace followed by a complete function name |
| `lexer::%Token`, `lexer::&Token::Identifier` | Namespace-qualified references to a type and an enum member |

Only the boundary before a selected field changes. Keep LLVM dots inside names, the final receiver dot before an operation, and existing explicit indexing and dereference. A dot never implicitly extracts an SSA field. A receiver call still uses the canonical receiver type and existing passing rules. No special fields such as a built-in `len` property.

```llvm
%Span = &struct { start: i64, end: i64 }
%Token = &struct { kind: i32, span: %Span }
&enum Token { Identifier, Eof }

; Return the length of an identifier, or zero for other tokens.
define i64 @token.identifier_length(%Token %token) {
    ; Only identifiers contribute to the length.
    &if icmp eq i32 %token/kind, &Token::Identifier {
        %length = sub i64 %token/span/end, %token/span/start
        ret i64 %length
    }
    ret i64 0
}
```

## Paths and materialization

Recognize `/` as a path separator after a binding, SSA root or path step. Read one restricted field name per step. Keep the final receiver suffix separate even when the scanner groups dots. Shield comments, strings and quoted identifier contents. A slash path alone must trigger expansion in an otherwise native function. Use the same traversal for discovery, queries, calls, addresses, assignments and operand rewriting. Discovery resolves field types without emitting instructions or evaluating indices.

1. For storage, reuse the existing field lookup, substitution, address calculation and deferred load. Preserve ownership, read-only views and explicit dereference. `&addr(~buf/len)` takes the selected address.
2. For a known aggregate SSA value, follow the canonical managed field layouts and substitute generic arguments at each step. Collect consecutive field ordinals. Emit one `extractvalue` from the original aggregate for that run. Preserve the final type for downstream operations. Never spill merely to produce an address.
3. At a pointer boundary, extract the pointer and resume existing path handling. For `%token/text/data[~i]`, extract `data`, index the pointer and load only if required. Evaluate indices once in source order. Keep explicit `[]` for pointer-to-record selection. Dynamic indexing of an SSA array would require different lowering and is outside Y.
4. An SSA-only field is a value. Reject writes and address-taking such as `&addr(%token/kind)`. A pointer obtained from a field may still refer to writable storage under the existing qualifier rules. For unknown SSA roots suggest annotating the definition. Native structs without a field table keep native LLVM operations.
5. Apply the existing native operand policy. Never inject extraction instructions into a phi group. Suggest binding the field on its incoming path. Preserve the source span of the selection in generated output and diagnostics.

For the example above, a direct binding `%start = %token/span/start` lowers to

```llvm
%start = extractvalue %Token %token, 1, 0
```

Use a fresh named temporary for each implicit read. Repeated accesses may repeat an extraction. Explicit SSA bindings allow deliberate reuse. Leave elimination of redundant extractions to LLVM. No dominance analysis, function-wide extraction cache or speculative movement across branches.

## Replacing unpack

Change `&unpack %Str %text` in a signature to `%Str %text`. Remove standalone unpack statements and migrate references to the fields they actually introduced. For example, `%text.len` becomes `%text/len` only if the former came from unpack. Preserve other dotted SSA definitions verbatim. Where an explicit unpack supplied the only type information, move the annotation to the producing definition. Check for uses on phi edges before deleting an eager extraction.

Both compilers reject `&unpack` in signatures and statements. Passing an aggregate creates no field definitions and reserves no dotted names. Ordinary SSA annotations, generated-name hygiene and explicit LLVM `extractvalue` remain.

## Enum and namespace resolution

Keep `&enum Token { Identifier, Eof }` and its compile-time integer semantics. Resolve `&Token::Identifier` to the existing member record. Preserve the existing uniqueness rules for member keys and standalone constants. Use declaration ownership to tell them apart. A dotted constant such as `&const Status.Success = 0` still uses `&Status.Success`. A constant cannot acquire enum syntax merely because it contains a dot. No enum type, wildcard or whole-enum import is introduced.

A namespace precedes the complete sigil-bearing symbol. Recognize this boundary syntactically before lookup so an unknown provider gets a useful diagnostic. The [C catalogue](bindings.md) uses this boundary for imported functions.

```llvm
&import <stdlib.h> as libc
@release = internal constant ptr libc::@free
```

Change `@libc::free` to `libc::@free` for direct calls, addresses and native operands. Resolve it to the same physical `@free`. Keep file-local registration, declaration selection, inspection and original source locations. Ordinary `@libc.free`, `@"libc::free"` and strings stay intact.

M will use the same boundary for `lexer::%Token` and `lexer::&Token::Identifier`. The latter selects namespace `lexer`, then member `Identifier` of enum `Token`. Compiler sources will favour selective imports such as `&import "lexer.xlls" { %Token, &Token::Identifier, @token.read }` when M lands. Y adds no source-module imports, visibility matrices or symbol mangling.

## Delivery and gates

See [Y9](callable-plan.md#y9-read-only-access) for the read-only spelling migration following this original sequence. [Y10–Y16](storage-operands.md#delivery-and-migration) then migrate addresses, borrowing and typed storage before FP1.

| Issue | Needs | Deliverable |
|---|---|---|
| [Y1 #289](https://github.com/jacogr/xllc/issues/289) | Independent | Minimal Python paths, aggregate reads and enum uses in controlled fixtures. |
| [Y2 #290](https://github.com/jacogr/xllc/issues/290) | Independent | Native storage paths and receiver boundaries. |
| [Y3 #291](https://github.com/jacogr/xllc/issues/291) | Y2 | Native SSA field discovery and extraction, pointer transitions and diagnostics. |
| [Y4 #292](https://github.com/jacogr/xllc/issues/292) | Independent | Native enum member references and literal tests. |
| [Y5 #293](https://github.com/jacogr/xllc/issues/293) | Y2, Y4 | Catalogue namespace migration including tests and examples. |
| [Y6 #294](https://github.com/jacogr/xllc/issues/294) | Y1–Y5 | Migrate live compiler sources, then check reproduction. |
| [Y7 #295](https://github.com/jacogr/xllc/issues/295) | Y6 | Convert remaining fixtures, generators and active reference material. |
| [Y8 #296](https://github.com/jacogr/xllc/issues/296) | Y7 | Remove transitional support and unpack-only machinery. Verify before M. |

Python remains build-only and needs no catalogue implementation. The compiler builds from clean source with Python and LLVM. Compare A and B expanding the same migrated inputs, reproduce C from B and run the existing tests. Check both host roots through CI. No prior binary is required.

## Y17–Y23

[Migration tracker](https://github.com/jacogr/xllc/issues/697). Y17 through Y21 have landed. The remaining migrations describe upcoming changes. Use the [language reference](language.md) for the forms accepted by the current compiler. Update that reference and the built-in index as each step lands.

### Declarations and operands

| Before | After | Meaning |
|---|---|---|
| `&alias %Word = i32` inside a function | `%Word = &alias i32` | Same spelling as a module alias, with local scope |
| `%Pair = &type { left: i32, right: i32 }` | `%Pair = &struct { left: i32, right: i32 }` | Named fields with unchanged layout |
| `store &typed(~n), ptr %p` | `store &operand(~n), ptr %p` | Materialize the LLVM type and value together |
| `@size = constant &type(%Word) 42` | `@size = constant &typeof(%Word) 42` | Resolve a supplied type to its LLVM spelling |
| `~copy: &typeof(~n)` | Unchanged | Discover the type of a value without reading it |

Recognize a local alias by the keyword immediately after `=`. Resolve its right-hand side before installing the new binding so an inner alias can refer to an outer one. A type alias creates no SSA definition or storage. Continue to accept ordinary LLVM `%Pair = type { i32, i32 }` and `%Handle = type opaque` unchanged.

```llvm
%Word = &alias i32
%Pair = &struct { left: %Word, right: %Word }

define void @write(&ref %Pair ~pair, ptr %out) {
    %Element = &alias &typeof(~pair/left)
    ~value: %Element = ~pair/left
    store &operand(~value), ptr %out
    &ret
}
```

Use the same evaluation and temporary handling for materialized values wherever possible. `&operand(~items[@next()])` evaluates the index once and supplies both the type and the loaded value. `&(instruction)` and `&(call)` still supply just a value. In `store i32 &(mul i32 %a, %b), ptr %out` the author supplies the result type. Do not infer native opcode results, insert prerequisites on phi edges or invent a direct representation for an erased value. Use `&operand(&addr(~item))` when a pointer is intended.

### One query input rule

| Query | Result |
|---|---|
| `&typeof(X)` | Resolved source type in managed positions, LLVM spelling in native text |
| `&sizeof(X)` | Allocation stride in bytes |
| `&alignof(X)` | ABI alignment in bytes |
| `&len(X)` | Outer fixed array extent or known logical byte count |

Accept a type or discoverable value wherever that kind of input is available. Preserve existing context limits, including named byte queries, local annotations and generic layout arguments. Determine the input before applying query-specific restrictions. A pointer has a size but no array extent. A bare generic parameter can supply layout from incoming arguments even when there is no concrete LLVM spelling for it. No query emits a load, executes an index, calls a function or moves an owner to find its input type.

For a bare `%Name`, consider the visible type and in-scope SSA namespaces. If both match, reject the query even when the underlying types agree. Show the query site and both declarations where available. Suggest renaming the SSA value or using a distinct type alias for the intended type. If only a value matches but its type is unknown, request an annotation. Preserve ordinary LLVM outside query sites.

```llvm
%Index = &alias i64
%Offset = &alias %Index

define void @example(i32 %Index) {
    ; &typeof(%Index) would be ambiguous here.
    ~offset: &typeof(%Offset) = 0
    &ret
}
```

This retires both the type-first preference and the old `&typeof(%Name)` escape. Keep Python build-only. It must handle type substitutions used by the compiler, including aggregate initializers. General value discovery and comprehensive diagnostics remain native responsibilities.

### Byte literals and files

The table shows the Y22 target. At Y21 the bare inline form still produces a terminated pointer.

| Representation | Inline | File |
|---|---|---|
| Default slice | `&"hello"` | `&embed "file"` |
| Explicit slice | `&s"hello"` | `&embed s"file"` |
| Terminated pointer | `&z"hello"` | `&embed z"file"` |

Only the bare inline form changes meaning. Slice lengths count decoded or embedded bytes, including authored zeroes and excluding the extra backing terminator. Keep the existing contextual slice representation. A pointer destination never changes the default. Write `@strlen(&z"hello")` for a pointer, including in generated examples and smoke tests.

Migrate pointer uses while the old default is still active. At `cdf4d7b` a token scan found 90 bare inline literals in compiler sources and 61 in checked-in `.xlls` tests. These counts exclude generated inputs such as the installed consumer in `tools/verify_package.py`. Classify remaining sites by intent before switching the default. Preserve comments, quoted LLVM text and deliberately invalid fixtures.

#### Y21 pointer audit

At `2b52aba` the bootstrap token scanner found 90 bare inline literals in `src/`, 62 in checked-in XLLC tests and none in maintained bindings. Y21 made all 90 compiler pointers and 59 test pointers explicit. It also updated ten generated test operands, the two installed smoke operands, the bootstrap rewrite of terminated file requests and nine examples in the README and guides. Neither generated host inventory needs an implicit inline pointer.

| Remaining bare source | Intent at Y21 | Action at Y22 |
|---|---|---|
| `tests/run/generic_locals.xlls`, inferred `~text` | Tests the current pointer default by dereferencing the byte | Test inferred slice length and data instead |
| `tests/fixtures/expand/cases.xlls` and `tests/fixtures/expand_literals/cases.xlls` | Invalid hex and short escapes | Keep the escape diagnostics |
| `tests/asset_tests.py`, `native_byte_lengths` | Count two decoded bytes through `&len` without creating a backing global | Keep the representation-independent count |
| `tests/run.py`, `native_diagnostic` | Two UTF-8 input samples and their expected excerpts pin byte offsets | Preserve the bytes |
| `tests/run.py`, inactive host guard | Deliberately unterminated quoted input | Keep the scanner error |
| `bootstrap/xllc.py` | Five token recognition and lowering checks, including pointer inference | Switch the inline default in both translators |
| [Built-ins](builtins.md), [language](language.md#strings-and-characters), [inputs](inputs.md#named-bytes) and the Y22 table above | Describe the current default or the planned change | Align the references with the new default |

Quoted LLVM text, comments and ampersands at the end of slice payloads are data. The generator check includes decoded Python strings, so it covers escaped quotes and adjacent source fragments.

### Delivery and dependencies

Follow [the completed storage migration](storage-operands.md#delivery-and-migration) and [callable work](callable-plan.md). Use [the inventory](https://github.com/jacogr/xllc/pull/695) as the baseline. Schedule this track after the [UB5 installed consumer](https://github.com/jacogr/xllc/issues/680) to avoid two concurrent migrations of the binding catalogue. That sequencing is a coordination choice. The syntax itself has no dependency on registration flags.

[Libc coverage](https://github.com/jacogr/xllc-bindings-libc/blob/63fba4032c8e957dca7db03f38758150ccec2e83/docs/libc-coverage.md) and [test runner work](testing-plan.md) can continue. Coordinate changes to the same header, generator or fixture with its current owner. Refresh open batches after the record and string changes. Keep one owner for each test as it moves out of Python. Neither track needs to finish first. Preserve existing ownership gates and deferred work.

| Step | Needs | Deliverable |
|---|---|---|
| [Y17](https://github.com/jacogr/xllc/issues/698) | Inventory | Unify local and module aliases. |
| [Y18](https://github.com/jacogr/xllc/issues/699) | Y17 | Migrate managed records in both stages, compiler sources, bindings and generators. Keep type substitutions intact. |
| [Y19](https://github.com/jacogr/xllc/issues/700) | Y18 | Rename the native typed operand form and preserve evaluation order. |
| [Y20](https://github.com/jacogr/xllc/issues/701) | Y19 | Consolidate type substitution and discovery. Review all four queries with type-only, value-only and ambiguous inputs. |
| [Y21](https://github.com/jacogr/xllc/issues/702) | Y20 review | Spell existing pointer literals explicitly. Review the remaining bare sites and installed consumer before Y22. |
| [Y22](https://github.com/jacogr/xllc/issues/703) | Y21 review | Switch inline defaults in both stages and check all six byte forms. |
| [Y23](https://github.com/jacogr/xllc/issues/704) | Y22 | Retire transitional spellings and review the single-page reference, diagnostics and reproduction evidence. |

Each step must build from clean source with Python and LLVM and pass `make verify` for stage-2 and final bitcode. Migrate affected live examples and producers with their consumers. Preserve explicit diagnostics for old syntax where practical. No permanent compatibility aliases. Check native passthrough, `native_fixpoint`, `native_reproduction` and the supported host matrix before closure.

The final index still has **37 named built-ins**. Adding `&struct` and retiring `&type` cancel out. `&operand` replaces `&typed`. Keep both roles of `&const`, ordinary and filtered `&defer`, nested materialization and the explicit slice prefix.
