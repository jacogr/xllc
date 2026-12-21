<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Y · Field selection, enum members and namespaces

This is the migration contract ahead of module visibility (M). The [language reference](language.md) describes the current spellings. Earlier forms below document the migration only. During the transition both compilers must still build the checked-in compiler from source. There is no permanent compatibility mode.

## Reading the target syntax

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
| `lexer::%Token`, `lexer::&Token::Identifier` | Future M references to a type and an enum member |

Only the boundary before a selected field changes. Keep LLVM dots inside names, the final receiver dot before an operation, and existing explicit indexing and dereference. A dot never implicitly extracts an SSA field. A receiver call still uses the canonical receiver type and existing passing rules. No special fields such as a built-in `len` property.

```llvm
%Span = &type { start: i64, end: i64 }
%Token = &type { kind: i32, span: %Span }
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

1. For storage, reuse the existing field lookup, substitution, address calculation and deferred load. Preserve ownership, read-only views and explicit dereference. `&~buf/len` takes the selected address.
2. For a known aggregate SSA value, follow the canonical managed field layouts and substitute generic arguments at each step. Collect consecutive field ordinals. Emit one `extractvalue` from the original aggregate for that run. Preserve the final type for downstream operations. Never spill merely to produce an address.
3. At a pointer boundary, extract the pointer and resume existing path handling. For `%token/text/data[~i]`, extract `data`, index the pointer and load only if required. Evaluate indices once in source order. Keep explicit `[]` for pointer-to-record selection. Dynamic indexing of an SSA array would require different lowering and is outside Y.
4. An SSA-only field is a value. Reject writes and address-taking such as `&%token/kind`. A pointer obtained from a field may still refer to writable storage under the existing qualifier rules. For unknown SSA roots suggest annotating the definition. Native structs without a field table keep native LLVM operations.
5. Apply the existing native operand policy. Never inject extraction instructions into a phi group. Suggest binding the field on its incoming path. Preserve the source span of the selection in generated output and diagnostics.

For the example above, a direct binding `%start = %token/span/start` lowers to

```llvm
%start = extractvalue %Token %token, 1, 0
```

Use a fresh named temporary for each implicit read. Repeated accesses may repeat an extraction. Explicit SSA bindings allow deliberate reuse. Leave elimination of redundant extractions to LLVM. No dominance analysis, function-wide extraction cache or speculative movement across branches.

## Replacing unpack

Change `&unpack %Str %text` in a signature to `%Str %text`. Remove standalone unpack statements and migrate references to the fields they actually introduced. For example, `%text.len` becomes `%text/len` only if the former came from unpack. Preserve other dotted SSA definitions verbatim. Where an explicit unpack supplied the only type information, move the annotation to the producing definition. Check for uses on phi edges before deleting an eager extraction.

Once all consumers have migrated, remove the unpack passing mode, statement, eager parameter extractions and unpack-specific collision machinery. Ordinary SSA annotations, generated-name hygiene and explicit LLVM `extractvalue` remain.

## Enum and namespace resolution

Keep `&enum Token { Identifier, Eof }` and its compile-time integer semantics. Resolve `&Token::Identifier` to the existing member record. Preserve the existing uniqueness rules for member keys and standalone constants. Use declaration ownership to tell them apart. A dotted constant such as `&const Status.Success = 0` still uses `&Status.Success`. A constant cannot acquire enum syntax merely because it contains a dot. No enum type, wildcard or whole-enum import is introduced.

A namespace precedes the complete sigil-bearing symbol. Recognize this boundary syntactically before lookup so an unknown provider gets a useful diagnostic. In Y, migrate the [C catalogue](bindings.md) consumers together with their parser.

```llvm
&import <stdlib.h> as libc
@release = internal constant ptr libc::@free
```

Change `@libc::free` to `libc::@free` for direct calls, addresses and native operands. Resolve it to the same physical `@free`. Keep file-local registration, link activation, inspection and original source locations. Ordinary `@libc.free`, `@"libc::free"` and strings stay intact.

M will use the same boundary for `lexer::%Token` and `lexer::&Token::Identifier`. The latter selects namespace `lexer`, then member `Identifier` of enum `Token`. Compiler sources will favour selective imports such as `&import "lexer.xlls" { %Token, &Token::Identifier, @token.read }` when M lands. Y adds no source-module imports, visibility matrices or symbol mangling.

## Delivery and gates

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

Start with disjoint Python and native fixtures. Keep existing compiler inputs valid through Y5. Python remains build-only and needs no catalogue implementation. Coordinate any common scanner changes between Y2 and Y4. Y3 and Y5 can overlap if their emitter edits stay separate.

At adoption and removal, build from clean source with Python and LLVM, compare A and B expanding the same migrated inputs, reproduce C from B and run the existing tests. Check both host roots through CI. No prior binary is required. The previous revision's eager extractions do not define the new IR baseline.
