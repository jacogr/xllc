<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# XLLC language specification

This document defines the user-facing Stage 2 language. The [Python bootstrap](compiler/bootstrap.md) translates the controlled subset needed by Stage 2 and can assume valid input. Validation and general native LLVM compatibility rules below apply to Stage 2. The [LLVM Language Reference](https://llvm.org/docs/LangRef.html) governs ordinary instructions, types, constants, linkage, attributes and validity of the expanded module.

See [native queries and substitutions](compiler/queries.md), [named embedded assets](inputs.md#named-bytes) and [extension design](compiler/extensions.md). The grammar includes experimental native [access and ownership](compiler/ownership.md) facilities. The [bootstrap contract](compiler/bootstrap.md) defines the smaller subset available to compiler sources.

See the [built-in identifier index](builtins.md) for all `&` forms and their bootstrap coverage. For a first edit, see [From LLVM IR to XLLC](from-llvm.md). See the [storage migration](compiler/storage-operands.md) for the design and migration examples.

## Source and compatibility

The unit of expansion is one textual LLVM module using opaque pointers. Collect named types and function signatures before expanding bodies. Forward references and mutual recursion through direct calls work within the module.

Preserve ordinary LLVM text outside extension sites. In particular, do not interpret extensions inside `;` comments, quoted identifiers, LLVM strings, inline assembly strings or metadata strings. Recognize character and XLLC string literals before treating their contents as comments or delimiters. Ignore trailing comments when identifying structural syntax. Split on delimiters only at the depth being parsed and outside quotes.

| Spelling | Meaning |
|---|---|
| `@f`, `%x`, `%T` | LLVM global, local SSA name or named type as appropriate to the context |
| `~x` | Mutable storage binding |
| `&keyword` | XLLC operation |
| `&Name`, `&Type::Pointer` | Compile-time literal substitution |
| `&addr(~x)`, `&addr(%p[i64 2])` | Address of the final storage selected by the path |
| `&(instruction)` | Materialize an LLVM instruction as an operand |
| `@f(...)` | Direct call in an extended expression or statement position |

Use ordinary unquoted named LLVM identifiers for annotated SSA names and shorthand function names. Preserve numeric and quoted identifiers in native LLVM. Mutable names start with an ASCII letter or underscore, followed by letters, digits or underscores. Use the same restricted spelling for field names. Use a slash before each selected field on storage or a typed SSA aggregate. A final dot before a receiver operation separates the method name. `%a.b` remains a single LLVM name. `%a` and `~a` may coexist.

### Source inclusion

Both stages use [module roots](bindings.md#logical-binding-keys) for angled imports and includes. Pass an existing directory with `-I DIR` or give it a name with `-I lib=DIR`. A directory may be empty. With `-I lib=helpers`, `&import <lib:array> { %Array }` loads `helpers/array.xlls`. A named lookup uses only that root. An unnamed request such as `&include <types>` checks every unnamed root for `types.xlls`. Distinct canonical matches are ambiguous. Only an absent colon selects unnamed roots, so `<:types>` is invalid.

Append `.xlls` once to the complete nonempty relative suffix. Thus `<stdio.h>` requests `stdio.h.xlls` and `<lib:array.xlls>` requests `array.xlls.xlls`. Absolute suffixes are invalid. Ordinary parent components work, including `<lib:../sibling>`. Quoted paths such as `&import "dom.xlls" { @dom_text }` stay relative to the containing file and use the exact filename. Bare names are invalid. `&embed` continues to require a quoted physical path.

`&include` composes one module from a root file and its dependencies. By convention each file lists its own dependencies at the top.

```llvm
; stage-2/xllc.xlls
&include "cli.xlls"
&include "context.xlls"
```

```llvm
; stage-2/cli.xlls
&include "context.xlls" ; shared with the entry point
```

- Place the directive on its own physical line at module scope between complete constructs. Allow surrounding whitespace and a trailing `;` comment. Text in comments and strings is inert. A file cannot supply part of a function or declaration.
- Prefix an include or a braced group of module statements with a [target guard](inputs.md#host-guards) such as `&cfg(target = "x86_64-linux-musl")`, `&cfg(os = "darwin")`, `&cfg(arch = "wasm32")` or `&cfg(pointer_width = "32")` on the same line. An inactive inline include still requires a valid directive. An inactive block requires only lexical balance. Active blocks keep the surrounding scope.
- In native source, `&cfg(feature = "__AVX2__")` checks [Clang macro presence](inputs.md#host-guards). Use `!=` to select the fallback.
- In native functions and selected tests, use [guarded statements](inputs.md#guarded-statements) such as `&cfg(define = "trace") { @trace() }`. The selected statements share the enclosing scope.
- Use `&cfg(test)` for test-only declarations or includes. The bare predicate is true only in a selected test root. Ordinary commands and bootstrap skip balanced module-level `&test "description" { … }` blocks, including those outside guards. See [source selection](inputs.md#host-guards).
- For physical includes, write a nonempty relative UTF-8 path in double quotes. Spaces, `.` and `..` are allowed. Read the path literally without escapes or interpolation. Resolve it from the containing file's directory, independent of the working directory. Supply the exact filename, including any suffix. Plain `.ll` files work too. Quoted paths use no search paths, globs or implicit extensions.
- Visit files depth first at the directive in source order. The first visit to a canonical resolved path wins for this build. Mark the root and every included file before descending. Silently skip subsequent visits, including cycles. In the example, the buffer appears once at the directive in `inspect.xlls`. Preserve line boundaries even if a file ends in a comment without a newline.
- Collect types and signatures across the entire module before expanding bodies. Forward calls and mutual recursion work across files. Ordinary inclusion introduces no namespaces or linkage changes. An import grants only the selected spellings or namespace in its physical source file. Managed uses follow the [visibility of spellings](compiler/modules.md#visibility-of-spellings). Only the declaring file can use a private name, but all files emit into one LLVM module. Even if selective imports expose only `@a` and `@b`, their two private `@helper` definitions collide. Rename one helper and its uses, for example to `@b.helper`. Internal names follow includes. An inferred result retains its type and fields even when the caller cannot spell that type. Selecting a type does not select receiver operations. Select the operation separately or use a namespace-derived receiver. Native calls, callbacks and global initializers follow the same visibility rules, even in unchanged LLVM text. Unknown native names remain for LLVM to resolve. In opaque function operands a matching local parameter, label or SSA definition wins over an inaccessible type, including forward references. Explicit managed type annotations still require access. Authors must keep globals, metadata and module settings compatible. An unreadable dependency fails the build.

### Compile-time constants

Declare named constants with `&const Name = literal` and enumerations with `&enum` at module scope between complete constructs. In a parameter, local borrow or pointer annotation, `&const` instead marks read-only access. Include the `&` at the use site. A name starts with an uppercase ASCII letter. Use letters, digits and underscores for the remainder. Qualified constants join such names with dots. Matching is case-sensitive. Dots in a constant name carry no field lookup semantics.

```llvm
&const Buffer.InitialCapacity = 64
&const InvalidIndex = -1
&const Enabled = true
&const Char.Newline = '\0A'

&enum Type {
	Unknown,
	Native,
	Pointer,
	Array,
}

&enum Exit { Success, Failure, Usage = 64, Data }

@initial = internal constant i64 &Buffer.InitialCapacity

; Check the source type discriminator.
define internal i1 @is_pointer(i32 %kind) {
	&ret icmp eq i32 %kind, &Type::Pointer
}
```

`&Type::Pointer` expands to `2`. `&Exit::Usage` and `&Exit::Data` expand to `64` and `65`. The emitted comparison is `icmp eq i32 %kind, 2`. The directives themselves emit no LLVM declarations, storage or instructions.

- A constant holds one decimal integer with optional leading minus, `true`, `false` or a [byte character](#strings-and-characters). Use its byte value for a character. Native compilation also accepts decimal floating literals and [named inline strings and embedded files](inputs.md#named-bytes). Use `&const Size = &countof(&Asset)` to name the logical byte count of a byte constant. Native code also accepts a literal string or embed request directly inside this query. Other expressions, aliases to constants and layout queries are excluded.
- Use `&Owner::Member` for an enum member. Its internal key `Owner.Member` shares the constant table. Writing `&Owner.Member` for that member is an error. Standalone constants such as `&Buffer.InitialCapacity` keep their dots. Start at zero. An explicit decimal integer resets the current value. The next implicit member takes the preceding value plus one. Allow a trailing comma, multiline member lists and repeated numeric values. Reject duplicate symbolic keys, including collisions between a member and a qualified constant.
- Resolve includes first. Collect definitions across the entire module before expanding references, including forward uses in other files. Include paths remain literal. Neither enum form creates an LLVM type. With `&enum Type { Pointer }`, the surrounding context supplies the member's type. An unrelated `%Type` can coexist.
- Native code can declare `%Opcode = &enum i8 { Trap, Load = 10, Store }`. This introduces a distinct integer domain and typed members. Every value must fit the declared width, including implicit successors. Negative values use the signed range and nonnegative values may use every bit. Fitting literals can still supply unnamed values. There is no runtime membership check.
- `&Opcode::Store` has type `%Opcode` in managed calls, generic inference and `&typeof`. In raw LLVM such as `icmp eq i8 %op, &Opcode::Store`, it expands to `11`. Use `i8 &Opcode::Store` for explicit extraction in a managed operand. Selecting the member from a module grants neither its siblings nor the type name. An ordinary alias of `%Opcode` retains its identity and introduces no additional member names.
- Substitute a complete token wherever the resulting literal is valid, including `~kind = &Type::Pointer`, `@f(&Exit::Data)`, `[&Buffer.InitialCapacity x i8]`, globals and ordinary LLVM instructions. This includes unquoted numeric positions in metadata and attributes such as `!0 = !{i32 &Answer}` and `call void @consume(ptr align &Alignment %p)`. Preserve whitespace around the replacement. Leave quoted identifiers, strings, characters and comments untouched. No recursive substitution occurs.
- Unknown names and duplicate definitions are errors. Stage 2 points at the reference or duplicate, cites the original definition for a collision and offers a correction when supported. Inspection resolves interface uses while continuing to skip function bodies.

### Logical statements

A physical newline ends an extended statement except inside balanced expression delimiters `()`, `[]`, `<>` or aggregate `{}`, or after a significant `,` or `=`. Ignore intervening comments and blank lines. Indentation has no meaning. The structural `{` of a function or control header ends the header and opens a scope. Keep it on the final line of the logical header. Read a complete `&struct` body as a field list.

Allow multiline definitions, declarations, argument lists, calls, conditions, assignments, nested instructions and aggregate constants under these rules. Permit a single trailing comma in an XLLC-managed parameter list, shorthand call or named field list. Reject missing elements between commas. Native LLVM lists retain their own grammar. Do not join lines solely because an opcode looks incomplete. Extended strings stay on one physical line.

```llvm
; Forward the slice to the caller’s buffer.
define void @write(
	&ref %Buffer ~out,
	%Str %text,
) {
	@append(
		&addr(~out),     ; caller's storage
		%text,
	)
	ret void
}
```

Preserve unextended LLVM even where its punctuation resembles an extension. For instance `switch i32 %x, label %fallback[]` has an empty case list. Do not parse the label as a dereference. Interpret brackets only in a supported path context.

### Extension grammar

The following grammar sketches the extension boundaries. `type` and `instruction` admit ordinary LLVM text. Square brackets in quotes are source punctuation. A definition or ordinary instruction can also contain expanded operands.

```ebnf
include     = [ targetGuard ] "&include" ( quotedRelativePath | modulePath )
modulePath  = "<" [ rootName ":" ] relativeModuleName ">"
guardBlock  = targetGuard "{" { moduleStatement } "}"
targetGuard = "&cfg" "(" selector ")"
selector    = "test" | ( "feature" | "define" ) comparison quotedIdentifier
            | "target" comparison quotedTargetName
            | "os" comparison ( '"darwin"' | '"linux"' | '"unknown"' )
            | "arch" comparison ( '"aarch64"' | '"x86_64"' | '"wasm32"' )
            | "pointer_width" comparison ( '"32"' | '"64"' )
comparison  = "=" | "!="
constant    = "&const" symbol "=" (decimal | decimalFloat | "true" | "false" | character | bytes | byteLength)
bytes       = "&" [ "s" | "z" ] quotedString | "&embed" [ "s" | "z" ] quotedRelativePath
byteLength  = "&countof" "(" (bytes | "&" symbol) ")"
enumeration = ( "&enum" upperName | "%" upperName "=" "&enum" integerType ) "{" [ member { "," member } [ "," ] ] "}"
member      = upperName [ "=" decimal ]
symbol      = upperName { "." upperName }
constantUse = "&" (symbol | upperName "::" upperName)
qualified   = name "::" global
typeDef     = namedType "=" "&struct" [ alignment ] "{" fields "}"
fields      = [ field { "," field } [ "," ] ]
field       = name ":" type
result      = [ "&owned" ] [ "!" [ "(" type ")" ] | "?" ] type
            | "&owned" "(" "failure" "=" ("null" | decimal) ")" type
parameters  = [ parameter { "," parameter } [ "," ] ]
parameter   = [ "&owned" [ "(" "success" ")" ] ] type (local | mutable)
            | ("&ref" [ "(" ("out" | "invalidate" [ "=" "success" ]) ")" ] | "&const" | "&owned" "&ref") type mutable
declaration = mutable (":" type [ alignment ] [ "=" (rhs | arrayInit) ] [ writes ] | "=" rhs)
            | "&owned" (mutable [ ":" type [ alignment ] ] | local [ ":" type ]) "=" rhs
writes      = "{" write { "," write } [ "," ] "}"
write       = name { access } "=" rhs
alignment   = "align" decimal
arrayInit   = "[" [ arrayValue { "," arrayValue } [ "," ] ] "]"
arrayValue  = operand | call
reference   = ("&ref" | "&const") mutable [ ":" type ] "=" operand
ssaDef      = local [ ":" type ] "=" (instruction | [ type ] ([ tryMarker ] call | path | address | size | nested))
size        = ("&sizeof" | "&alignof" | "&countof") "(" (type | queryValue) ")"
nativeType  = "&typeof" "(" (type | queryValue) ")"
functionAlias = globalName "=" "&alias" globalName
localAlias  = namedType "=" "&alias" type
queryValue  = local | path | address | literal | constantUse
nested      = "&(" (instruction | [ tryMarker ] call) ")"
assignment  = storage "=" rhs
access      = "/" name | "[" [ [integerType] operand ] "]"
namedPath   = mutable { access } | local access { access }
path        = namedPath | "(" type (local | namedPath) ")" access { access }
address     = "&addr" "(" storage ")"
typeArg     = [ "&const" ] type
typeArgs    = "<" typeArg { "," typeArg } [ "," ] ">"
receiver    = (namedPath | local) "." name
callHead    = (global | qualified | receiver) [ typeArgs ] | local | mutable
call        = callHead "(" [ argument { "," argument } [ "," ] ] ")"
argument    = [ type ] (operand | [ tryMarker ] call) | "&move" (local | mutable)
rhs         = argument | instruction | "&move" path
condition   = [ "!" ] rhs | [ "&owned" ] (local | mutable) "=" call
tryMarker   = "&try" [ "(" rhs ")" ]
propagate   = tryMarker [ "!" ] rhs
return      = "&ret" ( [ rhs ] | "(" "failure" ")" [ rhs ] | "(" "none" ")" )
scope       = "&scope" block
conditional = "&if" condition block { "&else" "&if" condition block } [ "&else" [ local ] block ]
loop        = "&while" condition block
defer       = "&defer" [ "(" ( "success" | "failure" ) ")" ] call
loopExit    = "&break" | "&continue"
block       = "{" { statement } "}"
statement   = localAlias | declaration | reference | ssaDef | assignment | call
            | return | propagate | defer | scope | conditional | loop | loopExit | nativeStatement
```

`storage` is a path resolving to an addressable object. An operand includes a supported LLVM value, a readable path, an address, a literal, `size` or `nested`. The parameter production covers managed definitions. External declarations may omit names. A bare SSA name is an ordinary value. A [catalogue](bindings.md) namespace precedes the global sigil, as in `libc::@malloc`. In raw LLVM operand positions use `&(@f(...))` or a preceding SSA definition for a shorthand call. A native `call ... @f(...)` always stays a native call.

## Declarations and values

```llvm
%a = add i32 %x, 1
%p: ptr(i8) = call ptr @malloc(i64 64)
~i: i32 = 0
~scratch: [64 x i8]
~words: [3 x i32] = [%a, ~i, 42]
~bytes: ptr(i8) = %p
%before = ~i
~i = add i32 ~i, 1
~bytes[~i] = 'A'
```

- `~x: T` allocates a slot of the lowered type in the function entry block. No initializer means no store. A declaration inside a loop reuses its slot and executes any initializer on each visit. Do not read uninitialized values.
- In Stage 2, `~thread: %Thread align 64 = zeroinitializer` and `~data: [4096 x i8] align 32` request a minimum byte alignment for one entry slot. Use a decimal power of two from 1 through 64. A weaker request keeps the natural alignment. This also works for explicitly typed `&owned` mutable locals. Inferred bindings, references, SSA values and runtime-sized generic locals cannot request slot alignment.
- Use the default host layout or a registered target profile. Supported types are `i1`, `i8`, `i16`, `i32`, `i64`, `i128`, `float`, `double`, ordinary pointers, fixed arrays and non-generic `&struct` records of these types. The compiler rejects unknown layouts and bounds the alignment check to 1,024 type visits, counting repeated fields separately and visiting an array element type once.
- Slot alignment leaves the type, `&sizeof`, `&alignof`, element stride and access through aliases unchanged. A record returned by value carries no slot alignment guarantee to its caller. Use explicit LLVM `alloca` for direct control in raw IR.
- A local declared with an explicit fixed-array type `[N x T]` accepts exactly N values in brackets. For example, `~args: [3 x %Str] = [%a, %b, %c]` stores each value once, from left to right, as if by successive indexed assignments with expected type `%Str`. The new name stays hidden until the last store. Lists can span lines and contain comments, nested calls and one trailing comma. An array element can itself use a list. Each element follows the same ownership checks as an indexed store, so neither an SSA owner nor its borrowed address view can be copied into an array. Only a zero-length array accepts `[]`.
- Omit element types in this shorthand. A fully typed LLVM aggregate such as `[i32 1, i32 2]` remains a single value. Mixing the two forms is an error. The shorthand is limited to declarations. For later assignments, use indexed stores or copy an entire array.
- If no `~x` is visible, `~x = rhs` declares a slot with the type of the initializer. For example, `~word = ~record/word` copies the field with its declared type. Resolve and evaluate the initializer once before making the binding visible. If the initializer has no known type or literal default, use an annotation such as `~x: i32 = %raw`. Later uses cannot supply a missing type.
- If `~x` is visible, `~x = rhs` updates that binding even inside a nested scope. Field and index assignments always require an existing root. As with `~x: T = rhs`, the destination determines the store type. There are no implicit conversions.
- `&addr(path)` takes the address of a local, field, indexed element or dereferenced pointer. Indices run once. A bare SSA value or extracted SSA field has no address. A pointer read from an SSA field can still select storage. Use `&addr(~x)` for a slot and `&addr(%p[])` for the object pointed to by an SSA value.
- `&ref ~x: T = operand` captures the selected address once, with no allocation or copy. Assigning to `~x` writes into that storage. In `&ref ~x = operand`, a path supplies its object type and an address value supplies its pointee type. An opaque SSA pointer needs an independent type.
- `&const ~x = operand` and `&const ~x: T = operand` borrow read-only storage. Fields and array elements inherit this restriction. Loading a pointer starts a new path with that pointer's own access. See [shallow input access](compiler/ownership.md#access-through-a-binding). The [bootstrap](compiler/bootstrap.md#read-only-inputs) translates valid borrows and leaves access checking to native XLLC.
- Mutable names are visible after declaration until the enclosing function, arm, loop body or `&scope` ends. Parameters are in the function scope. A binding is invisible in its own initializer. Reject duplicate active bindings and use outside scope. A hoisted slot does not extend source visibility. SSA definitions retain LLVM's function-wide naming and dominance rules.
- `%p: T = instruction` records a source annotation and emits `%p = instruction`. An annotation is an author assertion for expansion. It need not be derivable from the opcode and does not guarantee validity. No general SSA aliases, constant assignments or implicit allocation for SSA names.
- `%words: ptr(i32) = %bytes` accepts opaque `ptr` and checks any known element type. Use `%words = ptr(i32) %bytes` to interpret a known byte pointer as a pointer to words. Both forms define a usable pointer without reading through it. The original definition keeps its own stride.
- `%v = ~x` or `%v = %p[]` captures a load directly into `%v`. `%v = &addr(~buf/data[~i])` can name the final GEP. If a named address result requires no computation, use a zero-index identity GEP, for example `%v = getelementptr i32, ptr %slot, i64 0`. Never emit `%v = %other`.
- Ordinary operands read storage at each use. Evaluate extended operands left to right, nested operands before their containing instruction. For an assignment, resolve the destination address before evaluating the RHS, then perform one store. Use explicit LLVM for volatile or atomic accesses.

An explicit type on a managed operand applies to that use alone. Examples include `ptr(%Decl) null`, `%Buffer zeroinitializer`, `%Bytes &s"abc"`, `i32 %value`, `i32 ~item` and `i64 &(add i64 %a, 1)`. Check known types before accepting the assertion. An unannotated native SSA result stays unknown at subsequent uses. To assert the type of an unwrapped instruction, annotate its destination. Native LLVM instructions retain their own typed operands.

An explicit pointer interpretation reads a pointer slot once and leaves the slot type unchanged. Preserve the address space, read-only access and nested protection. Conflicting arguments of the same generic header remain invalid. An explicit type argument on a call cannot reinterpret an operand. For a runtime-sized binder, `T ~value` supplies the original storage for a copy of the same `T`.

Classify direct values by syntax. Support numeric and byte constants, `true`, `false`, `null`, `undef`, `poison`, `zeroinitializer`, applicable `none`, globals, locals, paths, addresses and balanced aggregate constants. Recognize calls before bare globals. In an RHS position treat remaining instruction-shaped text as an LLVM instruction producing a result. LLVM constant expressions beginning with an opcode are outside this shorthand. Use native typed LLVM operands for those cases.

```llvm
~n = 42
~n = %input
~n = ~other
~n = mul i64 ~n, 2
%sum = add i64 ~n, &(mul i64 %x, %y)
```

`&(@strlen(%p))` materializes a shorthand call exactly once, including inside a native operand such as `%size = add i64 &(@strlen(%p)), 1`. Nested instructions must be ordinary value-producing instructions legal immediately before the containing instruction. Do not insert loads or temporaries ahead of a `phi`, in edge-specific operands or between instructions with mandatory adjacency. Placement-sensitive code should use explicit LLVM. The prototype's `&var`, `&set` and `&load` are superseded.

### Trailing field assignments

In both stages, an explicitly typed mutable local can end with relative
assignments on the same logical statement. For example, given a struct
with two `i64` fields, these writes run in order.

```llvm
~s: %State {
    count = 3,
    capacity = mul i64 ~s/count, 2,
}
```

This declares `~s: %State`, then writes `~s/count` and `~s/capacity`.
A comma starts another entry only before a field path followed by `=`.
The comma before `2` belongs to the multiply. A final comma is optional.

An initializer such as `~s: %State = %previous { count = 3 }` runs once
before the name becomes visible. Omitted fields keep their prior state.
Use `= zeroinitializer { ... }` to start from zero. A brace group directly
after `=` belongs to the initializer.

Only destinations are relative. Each index runs once before its right-hand
side. Repeated writes and `&try` follow ordinary assignment rules. Failure
skips later entries and runs the enclosing cleanup without undoing completed
stores. The braces introduce no scope. Inferred locals, owners, references
and updates to existing roots cannot use this form. The
[bootstrap subset](compiler/bootstrap.md#trailing-field-assignments)
keeps the existing limits on types, paths and propagation.

## Types, fields and indexing

```llvm
%Str = &struct {
	data: ptr(i8),
	len: i64
}

%Buffer = &struct {
	data: ptr(i8),
	len: i64,
	cap: i64
}
```

A `&struct` definition emits an ordinary unpacked named LLVM struct in field order. Record field names, zero-based indices and type spellings. Reject duplicate fields. Separate fields with commas on one or more lines. Plain LLVM types remain available without named access. LLVM determines offsets, alignment and allocation size.

In Stage 2, `%Counter = &struct align 64 { value: i64 }` sets a minimum for every instance. Use a decimal power of two from 1 through 64 with the default host layout or a registered target profile. Write the clause after any type parameters. A stricter field still determines the natural alignment. Here `&sizeof(%Counter)` and `&alignof(%Counter)` both yield 64. Array elements are 64 bytes apart and a containing record pads a preceding byte to place the counter at offset 64. Erased generic calls pass the same size and alignment. Use a local request such as `~counter: %Counter align 64` on an ordinary record instead when only one stack address needs the stronger alignment.

LLVM sees `%Counter = type { i64, [0 x <64 x i8>] }`. The zero-length array adds alignment without adding elements. Named fields, their indices and inspection omit this final member. Use `zeroinitializer` and assign `~counter/value` normally. A positional LLVM constant requires the full physical type, as in `@seed = global %Counter { i64 40, [0 x <64 x i8>] zeroinitializer }`. A two-element byte literal cannot initialize an aligned record directly.

By-value callers and callees must agree on this LLVM representation. Rebuild consumers when adding or changing the clause. Equal size and alignment alone do not guarantee C calling convention compatibility. Foreign storage must satisfy the full type alignment. The pinned xllc-lib arena, heap and growable array support power-of-two alignments through 64 bytes and reject larger alignments.

Attach a list of type parameters directly to `define`, `declare`, `&struct`, `&alias` or `&impl`. Each name is a single ASCII capital letter from `A` to `Z`, unique within the declaration. For example, `%Array = &struct<T> { data: ptr(T) }` declares a fixed generic header. An application such as `%Array(ptr(i32))` supplies one type per binder. All applications share the same named LLVM struct. Fields may contain `ptr(T)`, `[2 x ptr(T)]` or another fixed header such as `%Array(T)`. A bare `T` or `[2 x T]` would make the layout depend on the caller and is invalid.

Native XLLC preserves element access on a marked generic header, alias or function. The [bootstrap subset](compiler/bootstrap.md#read-only-inputs) translates slice uses without checking access. Mark each participating binder with `<T: &const>`. The [slice fixture](../tests/suite/generics/views/slice.xlls) uses these declarations.

```llvm
%Slice = &struct<T: &const> { data: ptr(T), len: i64 }
%View = &alias<T: &const> %Slice(T)
```

A `%Slice(i32)` has a `ptr(i32)` field. A `%Slice(&const i32)` has a `ptr(&const i32)` field. The LLVM layout stays the same. A call such as `@view(%p)` infers the access of the incoming pointer. Repeated arguments must agree. Use `@view<&const i32>(%p)` to request a protected view of writable elements. Forward the marked binder through aliases, nested headers and receiver calls. A generic body may read an element or forward its address with the same access. It cannot write through a potentially protected pointer or bind the element as a writable reference.

Copying a descriptor by value can weaken access from `%Slice(T)` to `%Slice(&const T)`. Writable references and pointer slots keep the exact descriptor type. A header such as `%Array(T)` with an ordinary binder stays invariant. A preserving declaration cannot expose `ptr(ptr(T))` or `ptr(%Slice(T))` because those slots could accept a protected replacement. A `%Slice(&const ptr(i32))` protects the slot itself. A pointer read from that slot can still write its integer.

Here `globalName` denotes a named LLVM global identifier. At module scope, `@go = &alias @physical` adds a name for a public function in the same source or its includes. Both names work locally and through [imports](compiler/modules.md#mixed-sources-and-external-declarations). They share the original signature, address and LLVM symbol. This form replaces `&export @physical as @go`, which hid the physical spelling from importers.

A module-level `%Word = &alias i32` gives a type another spelling. Use `&alias<T>` to declare a template. Supply all template arguments, even when the target is a header that supports bare use.

```llvm
%Links = &alias %Array(%Link(%Node))
%Link = &alias<T> ptr(T)
%Node = &struct { next: %Link(%Node), value: i32 }
```

Module aliases may refer to later declarations. They introduce no LLVM layout or symbol. Type checking, field access and layout queries use the resolved target. A recursive field can point to its named struct as above. An alias chain that returns to itself, even through a pointer, is invalid.

A module alias can label every field of a literal aggregate. The labels belong to that alias and add no LLVM type or conversion.

```llvm
%Overflow = &alias<T> { value: T, overflow: i1 }
declare %Overflow(i64) @llvm.sadd.with.overflow.i64(i64, i64)
```

The result is still `{ i64, i1 }`. Read `%pair/value` and `%pair/overflow` on an SSA result, or update `~slot/value` in writable storage. Native `extractvalue` uses the same ordinals. Another alias can label those positions differently. An [unlabelled aggregate](../tests/suite/generics/labelled/use.xlls) has no field names, even with an identical layout. Keep all members labelled or all unlabelled. Use `&struct` for a separate nominal type.

A [generic aggregate alias](../tests/suite/generics/inline/overflow.xlls) can also omit labels, as in `%Raw = &alias<T> { T, i1 }`. Each application must give every inline member a fixed layout. For example, `%Overflow(i32)` lowers directly to `{ i32, i1 }`. An erased function with parameter `T` cannot use `%Overflow(T)` while `T` is unresolved. A field of type `ptr(T)` already has a fixed layout. Generic `&struct` declarations still require one shared layout. Applying an alias creates no specialized function or hidden pointer.

When a generic call infers the same type from several inputs, each aggregate keeps its field names only if every contributing input uses the same declaring alias at that level. For example, `%Pair(i64, i1)` and `%Overflow(i64)` both supply `{ i64, i1 }`. Neither argument order gives that result names, and a third `%Pair(i64, i1)` cannot restore them. In `%Box(%Pair(i64, i1))` and `%Box(%Overflow(i64))`, the shared `%Box` fields remain available.

To [choose a field view](../tests/suite/generics/field-views/recover.xlls), pass an explicit type argument such as `@first<%Overflow(i64)>(%a, %b)`, declare the function result with that alias or bind the result to a typed local. This choice leaves the layout and access checks unchanged. A destination still fills only missing or provisional evidence.

Use `%Slot = &alias(distinct) i32` at module scope to give an integer its own identity in the native compiler. Write a literal integer type as the target. A domain cannot take generic parameters. An ordinary alias such as `%Key = &alias %Slot` keeps the identity of `%Slot`, including for generic inference, pointer annotations and receiver lookup (`@slot.read`). LLVM sees only `i32`. The Python bootstrap accepts the declaration for erasure only.

A fitting integer literal takes its domain from the destination. For a known value, cross one boundary at a time with an explicit operand type.

```llvm
~slot: %Slot = %Slot %word
~word: i32 = i32 ~slot
```

Here `%word` has type `i32`. The converted value cannot supply writable storage. Even a domain over `i1` needs explicit extraction for a condition. An ordinary result in that domain cannot signal guard failure or select conditional cleanup. Extract the integer before constructing a sibling domain. Use an LLVM instruction for width changes. Explicit pointer views retain their existing address-space and access rules. Raw LLVM instructions remain under LLVM type checking.

Inside a function, `%Name = &alias Type` creates a type name without defining an SSA value or allocating storage. It resolves the target immediately using the types and values visible at that statement. A local alias can use an enclosing generic parameter or an applied module template. It cannot declare type parameters, refer to a later local alias or reuse a module type name. Bare `T` and the local name `%T` are distinct.

```llvm
%Element = &alias &typeof(~items/data[0])
%Address = &alias ptr(%Element)
~slot: %Element
~address: %Address = &addr(~slot)
```

A function, conditional arm, loop body or `&scope` can declare a name once. An inner scope can shadow an outer alias. In `%Element = &alias ptr(%Element)`, the right-hand side uses the outer meaning. Leaving the scope restores that meaning. Sibling arms are independent and native labels keep the current scope. Local aliases expand in managed type positions and layout queries. A bare SSA operand or native LLVM identifier retains its original spelling.

Field selections substitute arguments in declaration order. On a bare receiver, `ptr(T)` becomes `ptr` and `%Map(i32, T)` loses its entire argument list. A concrete field such as `%Array(i64)` keeps its arguments.

| Source type | LLVM representation | Indexing rule |
|---|---|---|
| `ptr` | `ptr` | Use context for a final unknown element or write explicit LLVM |
| `ptr(&const)` | `ptr` | Opaque read-only address |
| `ptr(&const T)` | `ptr` | Read a `T` through this pointer, including by indexing |
| `ptr(i32 (ptr, ptr))` | `ptr` | Function pointer with no element stride |
| `ptr(T)` | `ptr` | Use the pointer value as the base, advancing by elements of lowered `T` |
| `[N x T]` | `[N x lowered(T)]` | GEP through the array object with leading zero and element index |
| `%T` | `%T` | Named fields if declared with `&struct` |
| `%Box(T)` | `%Box` | Select fields with the supplied argument substituted |

Annotations are legal in managed type positions. Erase them recursively, including arrays containing annotated pointers. Every array requires a count, including in reference parameters. For a sequence of unknown length use `ptr(T)` and a separate length or a library slice. A pointer alone carries no bounds or lifetime guarantee.

```llvm
&ref ~first: ptr(i8) = %argv
~cursor: ptr(ptr(i8)) = %argv
```

| Expression | Result |
|---|---|
| `~first` | Load the first pointer in the caller's array |
| `~first[1]` | Second byte of the first argument |
| `%argv[1]` | Second pointer in the caller's array |
| `%argv[1][0]` | First byte of the second argument |
| `~cursor = %other` | Replace the local pointer |
| `~first = %other` | Replace the caller's first pointer |

Access paths evaluate from left to right. `[]` dereferences one annotated pointer and selects the same storage as `[0]`. It never implicitly traverses a second pointer. Use `/field` for a declared field of a managed record. Use `~p[]/len` or `%p[]/len` for a struct pointer. `~items[~i][]/slot` indexes an array of pointers and dereferences the selected pointer. A single scalar reference is not an array.

In native expansion, only a final unknown index or dereference can take its element type from a local or SSA annotation, parameter, reference, return, typed address or explicit operand. For example, `&ref ~n: i32 = %opaque[1]` binds the second word directly. A `ptr(ptr)` base can support `%v: i32 = %p[][1]`. A plain `ptr` lacks the intermediate stride. Each use leaves the base unchanged.

A write through an unknown element requires an explicit RHS type, even for known values. Write `%p[~i] = i32 42` or `%dst[~i] = T %src[~j]`. Capture the destination once before evaluating the RHS. A known `ptr(i8)` always indexes bytes. For a possibly unaligned byte offset, use explicit LLVM such as `load i32, ptr &addr(%bytes[~offset]), align 1` with sufficient accessible storage.

The final object determines the operation. Read it for a value, store into it for assignment or wrap the entire path in `&addr(...)` for an address. `&addr(%p)` alone is invalid. An SSA pointer is immutable but `%p[0] = 42` can write to writable memory. Use plain GEP without inferred `inbounds`. Indexing performs no checks. Use a known integer index type when available, otherwise `i64` for literals and unknown SSA indices. An explicit width such as `[i32 %i]` overrides the default and performs no cast. LLVM's [index semantics](https://llvm.org/docs/LangRef.html#getelementptr-instruction) apply.

Pass an aggregate as `%Token %token` and select fields at the point of use. Both compilers reject the former `&unpack` parameter marker and statement. A name such as `%token.span` always denotes a single LLVM identifier.

A typed aggregate SSA value supports field reads. Given `%Token = &struct { span: %Span }` and `%Span = &struct { file: i32, start: i32 }`, the definition `%n = %token/span/start` emits `%n = extractvalue %Token %token, 0, 1`. Each use extracts its own value. Bind the result on its incoming path before using it in a phi node. A native instruction with an unknown result type needs an annotation on the definition.

At a managed operand boundary a parenthesized type and name or path can take a field or index suffix. For example, `(%Cell %opaque[~i])/n` selects the field in storage without loading a complete record. Write through it with `(ptr(%Cell) %opaque)[~i]/n = 42`. A pointer slot supplies its value once before the next index runs. A grouped SSA aggregate such as `(%Cell %result)/n` still uses extraction. The group requires an explicit type and a suffix. Calls and instructions cannot serve as grouped roots.

A field of an SSA aggregate has no storage address. Reject `&addr(%token/span)` and assignment to `%token/span/start`. An extracted pointer can select storage with `[]` or an index, preserving its access permissions. For instance, `%view/data[~i]/start` extracts the pointer, evaluates the index once and then selects a field in the pointed-to record. Indexing a fixed array held directly in SSA is outside this path syntax.

### Function types

A function type consists of a result followed by a parenthesized list of unnamed parameters. A function pointer stores an address. The function itself has no object layout, so a bare function type cannot be a field, a value parameter, an array element or the operand of `&sizeof`. Indexing or dereferencing a pointer to a function as data also fails with `unsized_type`.

```llvm
%Compare = &alias i32 (ptr, ptr)
%Comparator = &alias ptr(%Compare)
%Hooks = &struct { compare: %Comparator, flush: ptr(void ()) }
```

Repeated declarations compare the result, the ordered parameter types and passing modes, and the variadic tail. For instance `ptr(i32(ptr,ptr))` agrees with `%Comparator`. Preserve `&const` and `&ref` on unnamed parameters, including nested annotations. A final `...` denotes a variadic tail. Use `()` for zero arguments.

Scalar and aggregate results can precede a parameter group directly. An annotated pointer result takes a second group, as in `ptr(i8) (i32)`. A single `ptr(T)` still describes a pointer to `T`, and `%Box(T)` retains its existing application rules.

Inside a pointer annotation, separate a bare `ptr` result from the parameter list with whitespace. For example, `ptr(ptr (ptr))` points to a function taking and returning an opaque pointer. Removing the space gives `ptr(ptr(ptr))`, three nested data pointers.

Inside a pointer annotation, the visible declaration determines how to read a single group after a [named result](../tests/suite/callbacks/named_results.xlls). For a non-generic alias, enum or record, `ptr(%Reply(i64))` describes a callback taking `i64` and returning `%Reply`. Spaces before the group make no difference. For a generic `%Box`, `ptr(%Box(i32))` points to the applied type. Write `ptr(%Box(i32) (i64))` for a callback returning that type.

### Generic callback aliases

An alias can use its own type parameters in a callback. Keep the callback ABI fixed during forwarding by using explicit borrows, pointers or fixed-layout wrappers. A bare variable passed or returned by value reports `generic_callback`. Use a concrete signature for that case.

```llvm
%Compare = &alias<T> ptr(i32 (&const T, &const T))

; Only the enclosing function needs the size and alignment of T.
define<T> i32 @compare(&const T ~a, &const T ~b, %Compare(T) %cmp) {
    &ret %cmp(~a, ~b)
}
```

A known function address or a typed callback can establish `T`. For example, an implementation with two `ptr(&const i32)` arguments supplies `i32`. If an ordinary argument establishes `i64` instead, `conflicting_type_arguments` points to both arguments. A destination such as `~slot: %Compare(i32) = @empty()` can complete an otherwise unknown callback result. Opaque pointers supply no element evidence. After substitution the [callback contract](#callback-contracts) still controls argument and result permissions.

The callback receives only its declared operands. A generic implementation needs hidden layout arguments and may also need trait tables. Supply its address through a [concrete wrapper](../tests/suite/callbacks/callback_inference.xlls) that calls the generic function with known types.

### Indirect calls

Call a typed SSA value with `%callback(...)` or a local binding with `~callback(...)`. The immediate pointee must be a fixed function signature with an ordinary ABI. Use [explicit LLVM calls](../tests/suite/callbacks/callable_types.xlls) for opaque pointers, variadic calls, unsupported calling conventions and address spaces. The compiler does not insert a null check.

```llvm
%Update = &alias ptr(void (&ref i32))

; Invoke the same callback through an SSA name and a local binding.
define void @twice(%Update %update, &ref i32 ~n) {
    %update(~n)
    ~slot: %Update = %update
    ~slot(&addr(~n))
    &ret
}
```

The compiler checks arity and argument types using the callback signature. Reference parameters accept the same automatic borrows and explicit addresses as direct calls. A void call is a statement. Use a value call as an operand or wrap it in `&(...)` inside an LLVM instruction.

A field or indexed path rooted at a local or SSA name can supply the target directly. For example, `~table/events[1]/handle(40)` calls a stored function pointer and `%table/initial/handle(0)` extracts one from an SSA aggregate. A final dot selects a receiver operation. A dot inside an index belongs to the index expression.

Each invocation captures its target once before evaluating arguments from left to right. In `%callbacks[@next.index()](@create_event(%callbacks[1]))`, the index runs once, then the compiler loads the selected callback before calling `@create_event`. Even if that argument replaces the selected slot, the original callback receives the event. See the executable examples for [local bindings](../tests/suite/callbacks/callback_calls.xlls) and [computed targets](../tests/suite/callbacks/callback_paths.xlls).

### Callback contracts

In managed assignments, initializers, shorthand arguments and `&ret`, a known function address must implement the destination signature. The compiler checks the selected import's declaration before lowering its name. In global or aggregate constants, write `&typeof(%Callback) @target` to check the address. A global definition may place the address on the next line, including after comments. External declarations end at the type. Native `ptr @target` and explicit LLVM calls and returns remain available for raw interfaces.

```llvm
%Read = &alias ptr(i32 (&ref i32))
@initial = constant &typeof(%Read) @read

; Consume the offered storage through a read-only pointer.
define internal i32 @read(ptr(&const i32) %p) {
    &ret %p[]
}
```

Arguments flow from the contract into the implementation. Results flow back. Only an explicit borrow promises live storage. A contract offering `&ref i32` can feed `&const i32` or `ptr(&const i32)`. A contract offering `ptr(i32)` cannot feed a borrow, even if the pointer is nonnull. An opaque pointer cannot supply a more specific element type. Writable nested slots keep their exact child types. Ordinary direct-call borrowing is unchanged.

Stage 2 preserves explicit pointer attributes between a parameter type and its binding. For example, [the handler fixture](../tests/suite/callbacks/contracts/handler.xlls) passes `&ref %Thread nonnull ~t` as `ptr nonnull`. Only the authored parameter carries the promise. A bare borrow stays a plain pointer in LLVM, and generated call arguments receive no inferred attributes.

| Implementation parameter | Direct shorthand | Checked callback |
| --- | --- | --- |
| Ordinary pointer, `&ref` or `&const` with `nonnull` | Caller must supply a non-null address | Requires a compatible live borrow in the callback contract |
| Same with `noalias`, `dereferenceable(N)` or `align N` | Caller must uphold every written promise | Rejected even with a borrow |
| `byval`, `sret`, `inreg` or unknown attributes | Use a native call | Use a compatible wrapper |

Each supported attribute may appear once in any order. Numeric operands are decimal and LLVM validates their values. Use ordinary fixed signatures and plain borrows without additional effects. The compiler does not prove direct callers meet these obligations. A live borrow alone cannot establish disjoint access, an explicit byte extent or an alignment promise. A callback accepting a possibly null pointer cannot target a `nonnull` parameter. These attributes do not extend function pointer type syntax or authorize prototype coalescing.

Stage 2 accepts `memory(...)`, `nounwind`, `alwaysinline`, `noinline`, `cold`, `hot` and decimal `align N` together after the parameter list of an otherwise callable definition. For example, [a deferred save](../tests/suite/callbacks/attributes/save.xlls) can declare `memory(argmem: readwrite) nounwind`. Direct shorthand, receiver calls, deferred calls and checked callback addresses use the same classification. The definition retains the authored text. Generated calls add none of these attributes. LLVM validates the combination and the author must uphold its promises.

These optimization attributes do not enable shorthand on declarations or permit merging an attributed definition with a plain prototype. Attribute groups such as `#0`, other unsupported suffixes and non-default calling conventions still require a native LLVM call or a wrapper. The separate Wasm import and export forms retain their exact attribute lists.

A data address, hidden generic operands, ownership transfers, status results or incompatible ABI details cannot silently replace a plain signature. The `incompatible_callback` diagnostic reports the expected and actual contracts and relates the address to its declaration. See [the callback storage rules](compiler/callable-plan.md#callback-storage-guarantees) and [the executable examples](../tests/suite/callbacks/callback_contracts.xlls).

### Annotation propagation and compatibility

Retain the source type of a parameter, annotated definition, shorthand call result, extracted field or XLLC-generated storage read. This includes snapshots of fields, indexed elements and dereferences. A protected object has address type `ptr(&const T)`. A writable object has address type `ptr(T)`. Taking `&addr(~scratch)` for `[16 x i8]` yields `ptr([16 x i8])`. Use `&addr(~scratch[0])` for a pointer to the first element. There is no implicit fixed-array decay.

Apply the same checks to XLLC initializers, assignments, explicit annotations, shorthand arguments, conditions and extended returns. Preserve raw LLVM instructions without inferring their results. Convert no values implicitly.

| Relationship | Rule |
|---|---|
| Known equal types | Accept after normalizing supported type syntax. Named structs match by identity and ordered arguments |
| Applied header to its bare base | Accept by value or through one direct pointer or reference only when no protected argument would be lost. Never infer arguments from the bare base or erase inside a deeper pointer, array or application |
| Known incompatible types | Reject, including unequal integer widths and pointer versus non-pointer |
| Top-level `ptr` and any pointer | Refine only when permissions permit. Opaque conversions cannot discard protected access or conceal protected children |
| Two annotated pointers | A writable pointer requires equal children. A read-only pointer permits recursive weakening through read-only layers. `ptr(ptr)` and `ptr(ptr(i8))` conflict |
| Unknown SSA result or unrecognized raw spelling | Defer what cannot be established to LLVM. An unknown value cannot be indexed without a suitable annotation |
| Literal | Use compatible context for numeric and character widths. Require pointer context for `null` and leave native LLVM operands to the assembler |

Local references and reference parameters check the same address type. Borrow matching storage directly. For a pointer slot `~p: ptr(i32)`, `&ref ~slot = ~p` selects the pointer itself and `&ref ~word = ~p[]` selects its current pointee. Replacing the slot leaves the captured word address unchanged. A matching prefix such as `i32 ~word` preserves storage and permissions. An explicit change of pointer interpretation produces a pointer value.

An SSA pointer, returned pointer or explicit address already supplies the address. Reject known mismatches, scalars and aggregates without storage, and direct `null`, `undef`, `poison` and `zeroinitializer`. The caller remains responsible for alignment, object size, lifetime and permitted access.

```llvm
declare ptr @malloc(i64)
%bytes: ptr(i8) = @malloc(4096)
%words = ptr(i32) %bytes
&ref ~first: i32 = %words
```

The annotated call result refines the allocator's opaque pointer. The explicit pointer interpretation selects words. A direct checked assignment of `%bytes` to `ptr(i32)` would fail.

### Explicit native types

Use `&typeof(Type)` to insert a resolved LLVM spelling into an instruction, global initializer or parsed type position. Inside a function, `&typeof(value)` can supply that spelling from a value without evaluating it. Neither form inserts instructions, even on a phi edge. Bare LLVM names, comments and quoted text retain their original spelling.

```llvm
%Index = &alias i32
@limit = constant &typeof(%Index) 42

; The SSA annotation supplies the return instruction's type.
define &typeof(%Index) @read() {
    %n: %Index = load &typeof(%Index), ptr @limit
    ret &typeof(%n) %n
}
```

A bare generic variable has no fixed LLVM representation. Use `&typeof(ptr(T))` for a pointer or a managed call for a by-value transfer. Fixed headers and arrays of pointers retain their static representation. Arrays of bare variables cannot supply a native type.

### Typed native operands

Write the LLVM type separately from its operand. Use a known type or an unevaluated `&typeof` query. The former `&operand` and `&typed` markers are rejected.

```llvm
store i32 ~items[@next()], ptr %destination
%result = call i32 %callback(&typeof(~count) ~count, ptr &addr(~entry), ptr nonnull %context)
```

Evaluate operands once in left-to-right order. A path captures its base before evaluating the index. Taking the address skips the final load. Keep effectful indices outside type queries. A nested instruction or call written as `&(...)` supplies only the value, as in `store i32 &(mul i32 %a, %b), ptr %out`.

Write explicit widths for variadic arguments and supply attributes between the type and value. For an erased object, use `ptr &addr(~item)` or a managed by-value call. The [native operand policy](#native-llvm-compatibility) limits where prerequisite instructions can run.

### Local type and length queries

In a function body, `&typeof(value)` supplies the resolved source type of an annotated SSA value, storage path, address or known literal. Use it in local declarations, references, SSA annotations, nested types and explicit type arguments. It preserves generic identity and pointer annotations. A new slot has its own storage and initialization.

In functions, `&typeof`, `&sizeof`, `&alignof` and `&countof` resolve a type or discoverable value before applying their own restrictions. A bare `%Name` is ambiguous if both a type and an in-scope SSA value have that name, even when their types agree. Ordinary SSA names participate across the function even when the defining block appears later in the file. Condition bindings participate only inside their successful arm. Rename the SSA value or introduce a distinct alias for the intended type. An unannotated LLVM result needs an explicit type before a query can use it. Ordinary LLVM references keep their usual meaning.

Outside a function, supply a type for type and layout queries. The [known byte length rules](inputs.md#named-bytes) also allow length queries on byte literals and named bytes.

```llvm
; Query a field and its elements without reading the pointer or the index.
~matrix: ptr([3 x [4 x i16]])
~index: i32
~rows = &countof(~matrix[])
~columns = &countof(~matrix[][~index])
~cell: &typeof(~matrix[][~index][0])
```

`&countof` yields the outer fixed array count as `i64`, here 3 and 4 respectively. Dereference a pointer to an array explicitly with `[]`. Views, pointers, materialized slices and bare generic variables have no fixed count. Read an explicit length field for a slice.

Queries check names and index types without reading storage or evaluating the operand. Calls and nested instructions, including those in indices, require a separate binding. Native opcodes supply no inferred annotations.

### Allocation size

For a fixed type, `&sizeof(T)` gives the allocation stride in bytes, including ABI padding. `&alignof(T)` gives its ABI alignment in bytes. Both produce `i64` LLVM constant expressions in operand positions. Accept a fixed-size type, lower its annotations and leave layout to LLVM. `&sizeof(ptr(%Node))` measures a pointer. At module scope, supply a type such as `&sizeof(i32)` or `&alignof(i32)`. Inside a function, a value operand such as the literal in `&sizeof(42)` uses its source type. Unbounded arrays, unsized types and scalable types have no fixed layout. Reject known unsupported forms and leave opaque native type validity to LLVM.

```llvm
@node_size = constant i64 &sizeof(%Node)
%nodes: ptr(%Node) = @calloc(~count, &sizeof(%Node))
```

For `%Node` substitute `ptrtoint (ptr getelementptr (%Node, ptr null, i32 1) to i64)`, without `inbounds`. A named result uses the equivalent GEP and `ptrtoint` instructions. Initial support assumes ordinary integral address-space-zero pointers and sizes representable in the target index range and `i64`. Use the intended target layout before optimization. No allocation or overflow checks are implied.

Native generic functions take both values for each declared type variable in [declaration order](compiler/extensions.md#uniform-calling-convention). Querying a bare variable reads the corresponding incoming scalar. A pointer to that variable still uses the fixed pointer layout.

A bare generic local such as `~tmp: T` reserves aligned bytes once per function invocation. Use `&addr(~tmp)` to take its address or pass it by reference. Even zero-sized locals have distinct addresses. A bare variable has no direct LLVM value for a load or literal initializer. To initialize or assign a bare generic object, supply storage of the same type variable. For example, `~tmp: T = ~source` takes a shallow snapshot and `~tmp = %p[]` copies from a `ptr(T)`. Each copy evaluates the destination first and uses `llvm.memmove` for exactly the incoming allocation size, so overlapping ranges and self-assignment work. Both fixed and generic initializers execute at the declaration on every visit.

When the immediate element of a pointer is a bare variable, sign-extend narrow indices or truncate wide indices to `i64` before multiplying by the incoming stride. Empty brackets on a pointer select byte offset zero. A fixed element such as `ptr(T)` still uses ordinary typed indexing.

Native callers must supply a nonzero power-of-two alignment. The [padded size](compiler/extensions.md#storage-indexing-and-copies) must fit the target and the available stack. Use explicit allocation for large objects.

## Strings and characters

| Source | Expansion |
|---|---|
| `'A'`, `'\0A'` | Untyped decimal byte constants `65`, `10` |
| `&z"hello"` | Pointer to a private, zero-terminated byte constant |
| `&"hello"`, `&s"hello"` | Slice value `{ ptr @.xllc.str.0, i64 5 }` with the enclosing LLVM type supplied by context |

Both compilers use the same [byte forms](compiler/syntax.md#byte-literals-and-files) for inline and embedded data. A bare inline literal now produces a slice even in a pointer context. When migrating pointer arguments, format strings and pointer initializers, add the explicit `z` prefix. For example, `@strlen(&z"hello")` receives a pointer to six bytes including the trailing zero.

Decode bytes using [LLVM string escapes](https://llvm.org/docs/LangRef.html#string-constants). Two hex digits after a backslash denote one byte. `\\` denotes a backslash. Use `\22` for a double quote and `\27` for an apostrophe in a character literal. A character must decode to exactly one byte. Extended literals are single-line. Count encoded bytes, preserving embedded zeroes.

Emit backing storage such as `@.xllc.str.0 = private unnamed_addr constant [6 x i8] c"hello\00"`. Append one trailing zero even for empty strings and slices. The slice count excludes only that added byte. `&"a\00b"` has length three and four backing bytes. Do not rely on literal pointer identity. Other slices need not be terminated. No built-in named string type, interning requirement or implicit string runtime. Reserve `&b` for later.

At module scope allow constant literal and size substitutions in ordinary LLVM global initializers, for example `@message = private constant %Str &s"hello"`. No `~` globals, dynamic initializers or shorthand global declarations.

## Functions and direct calls

Use type-first parameters in signatures and name-first declarations in bodies. The following table describes definition-time behaviour. At a call site only the lowered ABI and any reference requirement matter.

| Parameter | LLVM argument | Inside the function |
|---|---|---|
| `i32 %n` | `i32` | Ordinary SSA parameter |
| `ptr(i8) %p` | `ptr` | Annotated SSA pointer, so `%p[%n]` is storage |
| `i32 ~x` | `i32` | Mutable local initialized from the incoming value |
| Bare generic `T ~x` | `ptr` | Independent caller snapshot, writable by the callee |
| `ptr(T) ~p` | `ptr` | Mutable pointer copy. Rebinding it leaves the caller's pointer alone |
| `&ref T ~x` | `ptr` | Direct binding to the caller's storage, including whole fixed arrays |

`define ptr(%Node) @new_node()` and `declare ptr(i8) @get_filename(ptr)` both have LLVM return type `ptr`. Keep the source return type for caller annotations and `&ret`. Accept unnamed parameters in external declarations. Preserve unextended LLVM headers. Mark signatures the shorthand cannot reproduce faithfully as unavailable for shorthand calls.

```llvm
%p: ptr(i8) = @malloc(4096)
%p[0] = 'A'
@append(&addr(~buf), &s"hello")
%len = @strlen(@get_filename(&addr(~ctx)))
&ret @find_variable(&addr(~ctx), %name)
```

Native direct calls can supply a complete type list, for example `@check<%Item, i16>(&addr(~item), &addr(~word))`. Supply one type per variable in declaration order, even for unused variables. The compiler checks the substituted annotations and appends the [layout pairs](compiler/extensions.md#uniform-calling-convention) after the ordinary arguments. Substitution permits up to 64 nested dependent wrappers and 65,536 rebuilt child slots per call. Nested callback results and parameters share these limits.

The declaration determines the calling convention even when a caller knows the concrete type. For a bare generic by-value parameter, the caller copies the argument into a private slot before evaluating the next argument. A later write to the original object cannot change the captured value. A reference parameter still borrows the original address.

A function returning a bare type variable receives a separate output pointer before the ordinary arguments and returns LLVM `void`. Its `&ret` copies the value into that output. Each nested call has its own output slot, including calls whose result is discarded. A concrete caller can load the result as an SSA value. A caller that still sees a bare variable can use the result to initialize or assign storage, supply another by-value argument or return it with `&ret`.

Omit the list when arguments and the immediate destination determine every variable. The native compiler uses annotated SSA values, storage paths, their addresses and the results of nested direct calls. A plain `ptr`, `null` or unannotated SSA value cannot establish a pointee. Given `ptr(T)` and an argument of type `ptr(ptr)`, the binding is `T = ptr`. Repeated known evidence must agree exactly. A known destination such as an annotated local, a typed field, an annotated SSA result or a function return supplies missing types and takes precedence over provisional literal defaults. For example, if `@make()` returns `ptr(T)`, then `~p: ptr(i32) = @make()` supplies `T = i32`. A fresh `~p = @make()` has no destination type, so use `@make<i32>()` or annotate the slot. A destination cannot override known argument types or an explicit type list.

For nested calls, first collect independent argument types without executing any expressions. Keep each known component of a result such as `%Pair(T, U)` even if its sibling has only a literal default or no evidence. Then pass the resolved parameter types inward. For example, `~n: i32 = @id(@id(42))` uses `i32` twice, while `~n = @id(@id(42))` defaults to `i64`. A later argument can supply a missing type for an earlier call. Both arguments still run once in source order. Two result-only calls with no other evidence need an annotation or explicit type arguments. An LLVM instruction never passes its result type to its operands.

For a managed argument without a known type, decimal integers and untyped enum members default to `i64`, byte characters to `i8`, booleans to `i1` and decimal floating literals to `double`. Named constants retain their category. Terminated strings supply `ptr(i8)`. Counted byte slices default to `{ ptr(i8), i64 }` and can use a compatible named record. A known argument overrides provisional defaults in either order. If only incompatible defaults remain, supply an explicit type. A bare `null`, `zeroinitializer`, `undef`, `poison` or aggregate constant supplies no default.

Integer and character literals can use the requested integer width. For `iN`, accept negative values down to `-2^(N-1)` and nonnegative values through `2^N - 1`. Reject overflow and changes of numeric category. Booleans require `i1`. LLVM validates the spelling and precision of floating operands.

For example, in `@keep(@choose(null, &addr(~items[@next()])))`, the array element determines the missing pointee type. The compiler discovers the element type without evaluating the index. It retains the nested call decision for this statement and evaluates `@next()` once, in argument order.

The compiler substitutes all parameters simultaneously. A caller variable forwards its incoming layout pair. A pointer to a caller variable uses the fixed pointer layout. Swapping the arguments to `@sizes(ptr(K), ptr(V))` swaps the corresponding pairs, even when both declarations use the same parameter names.

Bare calls are supported as standalone statements, initializers, assignments, conditions, returns and nested arguments. Lookup determines the return type and each argument's LLVM type, including integer width, character width and the named type for a slice. Evaluate arguments left to right. Calls may consume an ordinary SSA value with no local annotation. Bind a named SSA result to the callee's return annotation. A standalone call can discard an ordinary unowned non-void result while preserving its true call type. Assign every discarded direct non-void result a fresh named temporary so it consumes no numeric SSA ID.

In direct and typed indirect calls, reference parameters borrow matching storage such as `~buf` or accept its address, including `&addr(~buf)`. Ordinary pointer parameters read pointer values. Ordinary parameters do not implicitly transfer ownership. [Consuming parameters](#transferring-arguments) transfer a whole owner according to their contract. Calls add no implicit integer conversions, alias promises or nullability checks. Report wrong arity, void used as a value, unknown shorthand targets and known incompatible types. Unknown SSA types are not inferred. LLVM verification cannot prove that memory behind an opaque pointer matches an annotation.

In a managed call, the final dot separates the operation from a typed path or known SSA value. In `~parser/output.append(%text)` the receiver is the selected output field. For example, `%cell.value.read()` calls `@data.cell.read(%cell.value)` when the entire SSA name `%cell.value` has type `%Data.Cell`. Resolve transparent aliases, use the named type or its immediate named pointee, drop the percent sign, lowercase ASCII letters in the owner and preserve dots and operation case. Check the conventional function in the receiver’s provider and the caller’s visible names. A signature or borrow error ends lookup. Native calls and dotted SSA operands retain their LLVM meaning.

`destroy` is an ordinary operation name. To migrate a former `&hook destroy` function, remove the directive, use `&owned &ref` for a consuming receiver and finish manual cleanup with `&disown`. Use the function’s actual name or the receiver convention. Rebuild both sides of any generic interface that lost a bound.

The receiver supplies the first parameter and participates in ordinary generic inference. Evaluate it once before the written arguments. For a reference, borrow storage as in `~items.append(~source)` for `@array.append(~items, ~source)`, or pass an existing SSA pointer. Use `~p[].operation()` to borrow the pointee of a mutable pointer slot. Value parameters read the receiver normally. Use explicit `[]` for pointer-to-value conversion or extra pointer levels. Opaque pointers supply no owner. Bind an intermediate result before another operation. Use direct calls for other namespaces.

For `wasm32-unknown-unknown`, a fixed-arity declaration can carry the two LLVM string attributes `"wasm-import-module"="env" "wasm-import-name"="inc"` in either order. A definition can carry `"wasm-export-name"="result"`. Keep the attributes on the same logical declaration. A newline immediately after `)` ends the declaration. These exact suffixes with nonempty names preserve direct shorthand eligibility. Other ABI restrictions still apply. The attributes remain in LLVM IR. A function alias adds a source name without changing either Wasm attribute.

A direct fixed-arity call can carry one explicit `zeroext` or `signext` per narrow integer slot. Write the attribute before the return type and after each ordinary by-value parameter type. Use literal `i1`, `i8` or `i16` types and omit the parameter name or use an SSA name. The declaration supplies the ABI even through an imported alias.

```llvm
declare zeroext i16 @adjust(i16 zeroext, i8 signext)

; Emit call zeroext i16 @adjust(i16 zeroext 448, i8 signext -1).
define zeroext i16 @example() {
    %result = @adjust(448, -1)
    &ret %result
}
```

The value and the `ret` instruction still use `i16`. No promotion or signedness is inferred. Match the target's C ABI explicitly. Repeated declarations must agree on each extension. A plain function pointer cannot carry these attributes. Use a wrapper for callbacks. Keep extensions separate from generics, status or owned results, trait methods and Wasm interface suffixes.

Limit shorthand to fixed-arity signatures with an ordinary calling convention and no unsupported ABI attributes. Use raw LLVM for variadics, opaque indirect targets, special conventions, tail calls and other ABI attributes. Preserve unsupported native constructs and reject shorthand attempts that would lose ABI information. No `&call` keyword.

`&ret rhs` materializes a value and emits `ret` with the enclosing function's lowered return type. `&ret` alone emits `ret void` in a void function. Reject a missing or surplus return value. Native typed `ret` remains available with expanded operands. A void call is a statement, never a return value.

### Traits and constrained calls

The native compiler accepts ordered method signatures in a named `&trait`. Use `&const Self` or `&ref Self` for the first parameter. Additional parameters can be borrowed whole `Self` objects or fixed types. Results are independent of `Self`. Ordinary traits require explicit membership for each canonical type. Transparent aliases share membership.

```llvm
%Key = &trait {
    i64 @hash(&const Self),
    i1 @equal(&const Self, &const Self)
}

&impl %Key for i64 { hash = @custom }

; The override receives a scalar value.
declare i64 @custom(i64)

; Convention supplies the second slot, with one address and one value.
declare i1 @i64.equal(&const i64, i64)

; Both references borrow their original objects.
define<K: %Key> i1 @same(&const K ~a, &const K ~b) {
    &ret ~a.equal(~b)
}
```

If no visible conventional function supplies an operation on a named receiver, native XLLC searches reachable implementations for that receiver. For example, [`~box.read()`](../tests/suite/lifetime/traits/concrete/client.xlls) uses the single matching `%Read` implementation. An empty import can supply the implementation while its target stays private. The compiler checks the public method with the receiver substituted for every `Self` before adapting arguments. Two matching traits are ambiguous even when they use the same target. Write `%Read::read(~box)` to select the trait explicitly.

A receiver whose type is a generic variable uses only its declared bounds. Thus `~box.hash()` can select a visible `@box.hash` while the same value passed to a [generic helper](../tests/suite/lifetime/traits/concrete/shadow.xlls) uses the override in `%Key`.

**Qualified trait calls.** Write `%Key::hash(~slot)` or `%Key::equal(~slot, ~other)` to select a method of a visible trait. The first argument supplies `Self` through addressable storage or a typed pointer. The compiler evaluates it once and checks the public signature, including access permissions, before applying the adapter. A concrete receiver needs a reachable implementation. A generic variable needs that exact bound. A method of the same name in another trait cannot satisfy it.

| Call | How the compiler selects the operation |
|---|---|
| `~slot.hash()` on a named type | A visible conventional function, then a unique reachable trait method |
| `~slot.hash()` on a generic variable | Unique method among the declared bounds |
| `%Key::hash(~slot)` | Only the named trait, even when a conventional function has the same operation |
| `@slot.hash(~slot)` | Direct call to the visible function |

See the [qualified example](../tests/suite/lifetime/traits/qualified/client.xlls) for two traits and a conventional function sharing one method name. An empty import supplies behaviour only. To name the trait, include it, select it explicitly or use a namespace such as `api::%Key::hash(~slot)`. Qualification grants no direct access to private targets.

For a distinct integer or typed enum, an explicit override may delegate each `&const Self` input to the immediate underlying integer. For example, with `%Slot = &alias(distinct) i32`, write `&impl %Key for %Slot { hash = @i32.hash, equal = @i32.equal }`. The target can take `i32` by value or borrow `&const i32`. The [delegation fixture](../tests/suite/lifetime/traits/delegation/keys.xlls) mixes these choices in one equality method.

Callers still pass the original domain for every `Self` argument. A writable `&ref Self` must borrow that exact domain. Fixed parameters and results keep their declared types. A sibling domain with the same width cannot substitute for the underlying integer. Omitted methods use the domain’s own receiver names. The domain inherits no trait implementations from its scalar.

Resolve overrides and omitted slots in the file containing the implementation. Look up omitted slots under the lowercase owner name. A private target in that file remains callable through the registration. Each concrete caller must reach the implementation through includes or imports, including the implementations needed by nested arguments. Use an empty import such as `&import "str-key.xlls" {}` to bring in behaviour without adding names. Forwarding a received bound requires no new lookup. Reject invalid overrides, duplicate associations, mismatched signatures and ambiguous operations. An adapter may load a read-only argument once for a value parameter, including a mutable copy or a by-value aggregate. A writable reference must reach the original object. Calls to physical functions keep their ordinary ABI.

Write bounds in source order. For `define<T: %Bump + %Key, V>` the hidden arguments are size and alignment for T, size and alignment for V, then the tables for `%Bump` and `%Key`. The [dispatch fixture](../tests/suite/lifetime/traits/traits.xlls) exercises both slots and forwards only `%Key` to a helper.

#### Generic implementations

Attach the binder list to `&impl`. For example, the [shared-library client](../tests/suite/lifetime/traits/client.xlls) uses these declarations with its [contracts](../tests/suite/lifetime/traits/contracts.xlls).

```llvm
&impl<T: %Read> %Read for %Box(T) { read = @read_box }

; The target can rename the implementation binder.
define<V: %Read> internal !i64 @read_box(&const %Box(V) ~box, i1 %ready) {
    &ret &try ~box/child[].read(%ready)
}
```

Every binder must occur in the canonical receiver. Declare bounds explicitly. A method's binders correspond by position and its bounds may be a reordered subset of the implementation's bounds. Reject overlapping receiver patterns, including aliases. A request for the same trait on the same variable through a blanket implementation cannot make progress. In contrast, the obligations for `%Box(%Box(%Buffer))` shrink to `%Box(%Buffer)` and then `%Buffer`. The last step requires a leaf implementation.

The method pointers form the common prefix of an unpacked record. The private payload contains layout pairs followed by bound tables. Each adapter loads the hidden operands for its target from the final context pointer. An incoming bound is forwarded unchanged. Constant captures share immutable globals. If an operand depends on the invocation, initialize one entry-block record per trait and canonical receiver and borrow it only during calls. The receiver layout is unchanged.

Run `make test TEST=lifetime/traits/contexts` to compile the [provider](../tests/suite/lifetime/traits/provider.xlls) separately and exercise both lifetimes from the client.

### Fallible and optional producers

Use `&ret(failure)` in place of `&fail` and `&ret(none)` in place of `&none`. Ordinary `&ret` still means success. Only the two outcome keywords select a negative exit.

Declare `!void` for status alone, `!R` for a fallible value or `?R` for an optional value. Both value forms require a storable payload. Use `&ret` for successful void completion and `&ret value` to publish a payload, including `false`. Use `&ret(failure)` for failure or `&ret(none)` for absence. A failed boolean `&try` guard can exit a bare `!R` or `!void` function without publishing. Native `ret` is invalid in these producers.

The physical result is an LLVM `i1`. For value results, pass an independent output pointer first, then the source arguments and any generic layout pairs. A successful return stores the value or copies the erased bytes before returning true. A negative exit returns false and leaves the output untouched. Raw LLVM callers must check status before consuming the output. Unchecked shorthand calls are rejected.

### Typed failure

With the native compiler, write `!(%Error)R` or `!(%Error)void` to return a code on failure. Use a typed enum or a distinct integer alias for the error domain. A transparent alias of that domain keeps its identity. The domain must be fixed even in a generic function. A successful `&ret` leaves the code untouched. A failing `&ret(failure) code` evaluates its operand once before cleanup. Zero is a valid failure code.

```llvm
%ReadError = &enum i8 { End, Broken }
%ParseError = &enum i16 { Missing, Invalid }
declare !(%ReadError)i32 @read()
declare %ParseError @map(%ReadError)

; Translate failures at the boundary between the two domains.
define !(%ParseError)i32 @parse() {
	; The two bindings are visible in their respective arms.
	&if %value = @read() { &ret %value } &else %err { &ret(failure) @map(%err) }
}
```

For local handling, write an immediate `&else %err { ... }` with one fresh SSA name. Omit the success binding for void. Use `&try` to propagate between producers of the same error domain, including through a nested call. Use a local handler to translate a different domain or a bare failure.

In a native typed producer, `&try(code)` turns optional absence or a false boolean guard into `&ret(failure) code`. The compiler checks the expression against the enclosing error domain. It evaluates the expression exactly once on rejection, after the test and before failure cleanup. A present `false` is a successful optional value. A standalone optional call tests presence alone. An ordinary boolean guard supplies no value for an assignment. A fallible call cannot take a replacement code, even within the same domain.

```llvm
; Read through a snapshot so the caller sees progress only after both fields.
define !(%DecodeError)i32 @decode(&ref %Reader ~r) {
	~snapshot: %Reader = ~r
	%length = &try(&DecodeError::Truncated) ~snapshot.byte()
	&try(&DecodeError::InvalidLength) icmp ule i32 %length, 20
	%value = &try(&DecodeError::Truncated) ~snapshot.byte()
	~r = ~snapshot
	&ret %value
}
```

Cleanup does not rewind a reader. The [complete reader test](../tests/suite/coded-try/reader.xlls) checks the cursor, call count, prior owner and both output slots when the second read fails.

| Source result | LLVM signature |
| --- | --- |
| `!void` | `i1(args)` |
| `!R`, `?R` | `i1(ptr out, args)` |
| `!(E)void` | `i1(ptr err, args)` |
| `!(E)R` | `i1(ptr out, ptr err, args)` |

Each call gets independent storage for each output, including during forwarding. The error slot holds the integer width of `E`. Source arguments, generic layout pairs, witnesses and the dispatch context keep their order after the outputs. Branch on the status before reading either slot. Only true initializes the payload and transfers an owning result. Only false initializes the code. On failure, partial owners unwind in reverse order and a pending `&owned(success)` transfer stays with its caller. See the [raw caller](../tests/suite/typed-failure/sentinel.xlls) and [ownership example](../tests/suite/typed-failure/ownership.xlls).

### Native try expectations

Use an explicit expectation on a complete direct or receiver call. A rejected
expectation runs failure cleanup and returns false from an unowned `i1`
predicate or signals failure from `!void` or `!T`. The call runs once.

| Form | Continues when |
| --- | --- |
| `&try(success) @read()` | A fallible call succeeds, an optional is present or an ordinary predicate is true |
| `&try(success = value) ~reader.get()` | The success payload or ordinary scalar result equals `value` |
| `&try(failure) @read()` | A fallible call fails |
| `%err = &try(failure) @read()` | A typed fallible call fails, binding its error |
| `&try(failure = code) @read()` | A typed fallible call fails with that code, including zero |
| `&try(none) ~reader.get()` | An optional is absent |

A present or successful `false` passes the status test. Compare with
`success = false` to check the payload as well. Equality accepts integers,
distinct integers, typed enums and pointers. The expected operand is
evaluated once, only after the selected output is available. It must match
the output type. Equality never supplies a replacement error.

Plain `&try`, negated guards and `&try(code)` retain their existing rules.
Explicit `success` alone can forward a matching typed failure or optional
absence. For other expectations in a typed or optional producer, use
`&if` / `&else` to choose the rejection result explicitly.

The callee's actual success commits `&owned(success)` arguments even when
the expectation rejects. An actual failure leaves them with the caller.
Bind successful owners or handle them with `&if`. An expectation cannot
discard an owned result. See the [transfer fixture](../tests/suite/try-expectations/transfer.xlls).

### Named test bodies

In a selected native test root, put a named test at module scope or inside
an active guard. Each block has its own private `!void` function. Two tests
with the same description remain distinct by source location.

```llvm
&cfg(test) {
    define ?i1 @sample() { &ret false }
}

&test "present false" {
    %value = &try @sample()
    &try !%value
}
```

An open final block succeeds as if it ended with `&ret`. Use `&ret` to
succeed early or `&ret(failure)` to reject. Both explicit and implicit exits
apply normal ownership checks and [defer filters](#lexical-cleanup).

Within a test, bare `&try` rejects any unexpected typed failure or absence.
Status determines the outcome, so error code zero still fails and a present
`false` still supplies a payload. Helpers declared under `&cfg(test)` retain
their ordinary return, error domain and terminator rules. Ordinary commands
and bootstrap [skip test bodies](inputs.md#host-guards).

A failed test records the rejecting expression in the test itself. If a
helper propagates a failure, the location is the call in the test. Nested
calls can reject independently. A failed comparison saves the original
scalar values before cleanup, without re-evaluating the expected expression.
A status mismatch records only a published error code when available.
See the [failure record](compiler/inline-tests.md#failure-record) for the internal ABI.

## Statement macros

A top-level `&macro` declares a reusable sequence of statements. Invoke it at the start of a statement in a function, test or another macro. Put parentheses after the name even for an empty list. A trailing braced block supplies the final parameter.

```llvm
&macro &twice($body) {
    $body
    $body
}

&macro &add_to($dst, $value) {
    %increment = add i32 $value, 0
    $dst = add i32 $dst, %increment
}

define i32 @example(i32 %increment) {
    ~total: i32 = 0
    &twice() {
        &add_to(~total, %increment)
    }
    &ret ~total
}
```

Here both additions read the caller's `%increment`. The two private SSA definitions get distinct names. The supplied destination updates the same caller storage twice. Substitution preserves balanced token groups and removes the trailing block's outer braces. Each use evaluates the supplied code again. An unused argument does no runtime work. Bind a side effect to a local first if it should run once. Expansion adds no implicit scope. Ordinary control flow, ownership and cleanup rules apply, including early exits.

Use simple identifiers for names and parameters. Active macro names must be unique across the module and cannot use reserved directives. An include makes definitions visible directly. To select a macro from another file, write `&import "provider.xlls" { &step }` and invoke `&step(%answer, 41)`. A namespace alias alone does not select macros. See the [caller](../tests/suite/macros/public/main.xlls) and [provider](../tests/suite/macros/public/provider.xlls). A helper written in the template resolves in its defining file. Supplied arguments retain the caller's imports and access rights.

Pass caller locals explicitly. Template-local mutable and named SSA definitions are private to each invocation. Macro bodies cannot introduce numeric SSA names, labels or local aliases. Keep qualified names and individual tokens intact across substitutions. Nesting and expansion work are bounded, including forwarded blocks and empty calls. Reduce duplication or factor code into a function if you hit `macro_depth_limit` or `macro_work_limit`. The Python bootstrap does not support statement macros.

Use `inspect FILE --json` for `macros` and authored `macro_calls`. Use `inspect FILE --symbol @main --json` to follow the function's `expansions` by ID and parent. Zero denotes the caller. Read each range with its source index, including `argument_sources` for calls that mix files. A range crossing substitutions identifies its first contiguous origin. For the complete output mapping use `expand FILE --function @main --mappings --report map.json -o main.ll`.

## Lexical cleanup

Use `&defer` with one ordinary direct, callback or receiver call. Reaching the statement registers the call in the current function, conditional arm, loop body or `&scope`. The compiler resolves names there. It evaluates the target or receiver and then the arguments when leaving that scope, in reverse order of registration.

```llvm
~n: i32 = 1
%saved = ~n
&defer @record(%saved)
&defer @record(~n)
~n = 2
; Capture 2 for the return, then record 2 followed by 1.
&ret ~n
```

In native `i1`, `!T`, `!void` and `?T` functions, use `&defer(success)` or `&defer(failure)` to select calls by exit status. Run selected calls in reverse registration order, including deferred consumers. Only selected calls evaluate their arguments, including borrowed indices and explicit addresses. Bind a local reference before registration to capture an address early. Each registration requires valid bindings. A pending borrow prevents moving its owner except when a successful terminal [owning return](#owned-bindings) excludes the failure-only defer that holds the borrow.

A normal scope end selects success for that scope. Each loop iteration starts fresh. `&break` and `&continue` select success through the nearest loop body, leaving outer registrations active. A plain `i1` return evaluates its operand once before cleanup. The saved bit selects success for `true` and failure for `false`, even if cleanup changes the source. In fallible and optional functions, `&ret` selects success even for a `false` payload. Keep any referenced storage alive for the caller. `&ret(failure)`, `&ret(none)` and failed `&try` operands, including nested arguments, select failure for all scopes being left without publishing a result. Handling a rejection locally leaves the outer scope active. A later failure cannot replay cleanup from a completed scope.

Use `&defer ~object.destroy()` to schedule a receiver operation explicitly. Deferred blocks, control transfers and propagation inside a cleanup call are unsupported. Handle errors inside an ordinary helper if needed. See [ordinary lexical cleanup](compiler/ownership.md#ordinary-lexical-cleanup).

### Owned bindings

**Experimental native support.** The next three sections cover explicit destruction, transfer and external storage. The [Python bootstrap](compiler/bootstrap.md#ms4a-local-cleanup) supports explicitly typed `&owned` locals initialized with `zeroinitializer`, [whole moves into fresh locals](compiler/bootstrap.md#ms5a-local-moves), [concrete owning results](compiler/bootstrap.md#ms5b-concrete-owning-results) and unconditional concrete consuming parameters. Write [cleanup](#lexical-cleanup) explicitly in both stages. See the [ownership design](compiler/ownership.md) for validation limits.

Use `&owned ~resource: %Resource = zeroinitializer` to adopt a fresh mutable value when the zero state is safe to destroy. An inferred initializer also works. A producer can declare an owning result with `&owned %Resource`, `&owned !%Resource` or `&owned ?%Resource`. A fresh mutable binding or a native SSA local infers ownership from the successful result. An owning function can forward a fresh result directly. Ownership adds no ABI parameter.

```llvm
; A failed acquisition runs only the earlier defer.
&defer @record(1)
~resource = &try @acquire()
&defer ~resource.destroy()
&defer @record(2)
; Success records 2, destroys the resource and records 1.
&ret
```

A successful `&if ~r = @acquire()` or `&while ~r = @next()` binds the owner in the body. For an ordinary unowned result, use `&if &owned ~r = @lookup()` to adopt it explicitly. Account for the owner on every path leaving that body, including break, continue and fallthrough. Failure and absence create no obligation.

Ownership requires no destructor. Integer handles, pointers and unconstrained generic values can carry an obligation. An ordinary generic forwarder needs no destruction bound or extra witness argument.

After manual cleanup or publication, write `&disown ~resource` to acknowledge that responsibility has ended. The compiler trusts the external operation. The acknowledgement emits no instruction. Use `&disown ~resource = zeroinitializer` or another suitable final value to request an ordinary checked store before release. If the expression fails, the failure path still owes cleanup. The compiler cannot prove that the stored value is inert.

The old `&release` spelling is rejected. Use `&disown` only on a live whole owner. A borrow, a field, a provisional parameter and an owner needed by a pending defer cannot be disowned. Even after a reset, reading the binding is invalid. A fresh acquisition can reuse the mutable slot.

Ordinary bindings of the same type retain their existing copy semantics. Borrow an owner with `&const` or `&ref` and update fields in place. Do not copy or overwrite a live owner. The native compiler supports [conditional replacement](#conditional-replacement) in the original slot. Call a consuming function on the whole owner, directly or through `&defer`, transfer it elsewhere or finish manual cleanup with `&disown`. A method name alone cannot discharge it. Discarded owning results are unsupported. Native LLVM calls remain responsible for their own resource contracts.

Ownership tracking emits no cleanup calls, flags or conditional branches. Native checking rejects a live or ambiguous owner at a managed exit. A defer counts when it runs, in reverse lexical order. Finish all uses before destruction, including those in older defers. See [explicit memory management](explicit-memory.md).

Use `&move ~name` as a complete initializer, external slot assignment source or owning return value to transfer a whole local owner. The source becomes unavailable, including for field access and borrowing. A pending defer that needs the source prevents the move, except for a failure-only defer on a terminal successful owning return. A binding move requires a whole tracked owner and a consuming destination. Borrowed bindings, individual fields and inline array elements cannot supply a move. The native compiler also accepts [moves from external slots](#external-slot-lifetimes).

```llvm
~first = @create(1)
~second = &move ~first
&defer(failure) ~second.destroy()
~first = &try @acquire(%ok, 2)
~first.destroy()
&ret &move ~second
```

A moved binding can receive another owned result or move. Successful reinitialization creates a fresh obligation. Here failure destroys only `~second`. Success destroys the new `~first` and transfers `~second` to the caller.

After a conditional, only arms reaching the continuation contribute to availability. A missing else contributes the unchanged state. If only some paths moved a binding, restore it on those paths before the join. A loop must preserve the availability of outer owners on every continue and fallthrough edge. Breaks contribute to the exit along with possible condition failure.

### Conditional replacement

A native assignment can replace a live mutable owner when the outer call takes that same whole binding with `&owned(success)` and returns a compatible owned value. Use the call as the entire propagated right-hand side.

```llvm
; This provider rejects zero before asking the allocator for storage.
declare &owned(failure = null) ptr @resize(&owned(success) ptr, i64)
declare void @drop(&owned ptr)

; Both paths discharge the current allocation exactly once.
define i1 @renew(&owned ptr ~p, i64 %size) {
	&defer @drop(~p)
	~p = &try @resize(~p, %size)
	&ret true
}
```

If argument preparation or the call fails, the defer reads the original value. On success the store publishes the new value immediately, even when its address is unchanged. The same defer reads the updated slot. Finish competing borrows before the call. Discard addresses into the old allocation on success. A field, local alias or nested transfer cannot establish this replacement.

A writable `&ref ptr(T) ~data` parameter can also receive the replacement of its own pointer. The caller retains cleanup responsibility. Update dependent metadata only after the store succeeds. See the [growth comparison](../tests/suite/lifetime/replacement/growth.xlls). Keep raw `realloc` unmanaged because a zero-size request need not preserve the old allocation on a null return.

### Output parameters

Use `&ref(out) T ~out` for writable storage that a function promises to initialize on every successful return. Both compilers pass the same pointer as `&ref T ~out`. No copy, zeroing, rollback or ownership transfer occurs. Use `&ref` for an operation that needs the previous value, such as appending to a buffer.

```llvm
%Pair = &struct { a: i32, b: i32 }

define i1 @pair.make(&ref(out) %Pair ~out, i32 %value) {
    ~out/a = %value
    &if icmp eq i32 %value, 0 { &ret false }
    ~out/b = 1
    &ret true
}
```

Normal `void` completion, a true `i1`, fallible success and optional presence establish the output. A successful `!i1` with payload `false` still succeeds. The native compiler rejects other result conventions, overlapping named outputs and writes over a live tracked owner. Separate siblings may be outputs of the same call. Signatures must agree on the output mode.

The callee starts without proof for any output field. A caller may reuse unmanaged storage, but the call discards its previous initialization guarantee. In the example a zero input leaves the write to `a` in place. The caller must establish a new value before relying on either field after failure. The separate hidden result slot of a fallible call still receives its payload only on success.

A completed output call ends backing guarantees on both success and failure. Check overlapping input views before applying that effect. A saved view into the old backing is stale even if the pointer bits happen to be unchanged. The descriptor and its fields retain their physical addresses. Those addresses alone give no proof of initialized contents. Copied scalars, independent sources and unrelated sibling fields keep their evidence. Deferred calls apply these effects when the selected cleanup runs.

The old `&init` parameter is rejected. Use the single selector `out` without any other modifier.

Native analysis follows direct tests, negation, local result handling and `&try`. Saving or ignoring a predicate does not prove success. An ordinary writable escape cannot prove completion. Analysis of reads and successful exits remains [nonfatal](tooling.md) and does not guarantee per-element coverage, arbitrary pointer aliasing or the lifetime of borrowed fields.

### Reference invalidation

Use `&ref(invalidate)` when a call can replace the backing storage
of its argument. Existing views lose their guarantee on completion,
including failure. Use `&ref(invalidate = success)` when failure
preserves the old backing.

```xllc
declare void @reset(&ref(invalidate) %Buffer ~buffer)
declare i1 @reserve(&ref(invalidate = success) %Buffer ~buffer, i64 %capacity)
```

Success means true for an ordinary unowned `i1`, success for a fallible
call and presence for an optional result or external failure sentinel.
Follow the producer's success edge through inverted tests, loop conditions
and `&try`. A saved, nested or ignored predicate can already have invalidated
the backing by the time the caller uses it. Deferred calls apply their
effects only when the selected cleanup executes.

An ordinary `&ref` declares no invalidation. Overwriting bytes can change
contents while preserving views. A successful reserve can invalidate views
even when the address stays the same. The declaration is trusted and the
pointer ABI stays unchanged. An input view overlapping the invalidated
backing is a potential conflict during the same call, even if the caller
never uses it afterward. The pilot exposes [call effects](tooling.md#inspection-json)
and reports known overlaps as non-fatal `borrow_conflict` findings.

### Borrowed results

`&borrowed` relates the successful result to one or more fixed source
parameters. The pilot checks the declaration and exposes the relationship
through [inspection](tooling.md#inspection-json). For known local views, the
native compiler reports a non-fatal `borrow_invalidated` finding at the first
managed use after a declared invalidation. The [Buffer examples](../tests/suite/lifetime/buffer-views/client.xlls)
show acquisition, refresh and failure preservation. This pilot does not
prove the lifetime of a returned view or follow arbitrary pointer aliases.

Reassigning a view replaces its dependencies on the paths that reach the
assignment. Earlier copies and declared reborrows retain their original
backing sources. A [conditional refresh](../tests/suite/lifetime/borrow-refresh/refresh.xlls)
can leave a stale view if an unrefreshed path reaches the read.

A shallow copy of a record keeps the backing sources of its named fields.
Replacing the original message leaves a copied message dependent on the
old bytes. Passing or returning the whole record consumes those fields.
A read of an unrelated sibling leaves the message untouched. The
[diagnostic publication example](../tests/suite/lifetime/borrow-fields/publication.xlls)
checks that the published bytes survive mutation and release of the original
buffer. The analysis does not infer deep copies from arbitrary helper calls.

```llvm
declare &borrowed ptr @first(ptr)
declare &borrowed(%dst, failure = null) ptr @lookup(i1, ptr %dst)
define &borrowed(~b, %a) ptr @choose(ptr %a, ptr ~b) {
    &ret ~b
}
```

The bare form selects the first parameter, even if unnamed. A receiver call
uses the receiver as that argument. An explicit list must name at least one
source. Start each path with its declared `%` or `~` parameter name.
A source may select embedded fields and end with one `[]` on a pointer.
Write each path without spaces. Unknown fields, indices, intermediate
dereferences and repeated paths are errors. Corresponding declarations
must agree on parameter positions, paths and their order. Parameter names
may differ.

```llvm
declare &borrowed(~r/input) ptr @descriptor(&const %Reader ~r)
declare &borrowed(~r/input/data[]) %View @reader.view(&const %Reader ~r)
```

In this [reader example](../tests/suite/lifetime/borrow-projections/reader.xlls),
`~r/input` names the field's physical storage, including its inline fields
and array elements. A pointer field's slot lies inside that storage. The
bytes behind the pointer require a backing projection. Replacing backing storage
leaves that address intact. The terminal `[]` selects the storage behind
`data`. It emits no load and promises no stability across relocation.
A declared invalidation of `~r/input` affects that backing even if the
pointer happened to point inside the reader. Both forms retain known
dependencies along the selected path. The compiler does not infer a view
from a record's shape.

Reading a length through a stale whole view consumes the view. A length
or byte copied beforehand remains usable independently. A saved data
pointer still depends on the backing.

A direct local move of an owned pointer preserves existing dependencies
on its pointee. An address of the pointer slot still names the old slot.
For a moved record, the compiler makes no general assumption that backing
storage moves with it. A pointer into its own inline array retains the old
address. Repair it explicitly before using the field or exposing the record.

```llvm
~b/data = &addr(~b/inline[0])
~other = &move ~b
~other/data = &addr(~other/inline[0])
```

The [move examples](../tests/suite/lifetime/borrow-moves/local.xlls)
show repairs on one or both branches. A stale dependency on any reaching
branch can produce a non-fatal `borrow_transferred` finding. The compiler
emits no implicit pointer repair. A shallow copy retains its original sources.

A selected deferred call reads its arguments when cleanup runs. In the
[exit examples](../tests/suite/lifetime/borrow-exits/client.xlls), `@early`
reads a saved view on failure before the repair. `@fresh` acquires a new view
inside the deferred call. A block's own storage remains live through its
selected cleanups. An enclosing defer can observe that storage after expiry.

An explicit `&disown` ends the owner's backing guarantee. A consuming call
transfers responsibility at entry or, for `&owned(success)`, on acceptance.
Neither event ends the lexical lifetime of the descriptor slot. A managed
return captures the value before cleanup, including tracked fields. The
compiler checks whether its sources survive cleanup and whether known
parameter sources agree with an explicit `&borrowed` promise. These checks
are non-fatal and cannot establish the lifetime of an arbitrary raw pointer.

Put the qualifier before the result type or status marker, as in
`&borrowed(%value) ?ptr`. A fixed external declaration may instead end
its source list with a [failure sentinel](#external-failure-sentinels).
The physical result stays direct. In `&if %view = @lookup(%ok, %p)` the
present arm receives the borrowed pointer without a cleanup obligation.
Null supplies no payload. Borrowing and owning results are mutually exclusive.

### External failure sentinels

On a fixed, nongeneric external declaration, `&owned(failure = ...)` identifies a single result value that means no resource was acquired. Write `null` for a pointer or a decimal integer that fits the return width. An `i8` accepts -128 through 255. Repeated declarations must agree on the sentinel spelling. Omit the `!` and `?` markers. A managed call evaluates the arguments and call once, then compares the direct ABI result once. Native LLVM calls retain the original value and require manual handling.

```llvm
declare &owned(failure = -1) i32 @acquire(i32)
declare i32 @finish(&owned i32)

; Descriptor zero succeeds. Return the consumer's status unchanged.
define i32 @status(i32 %n) {
	&if %fd = @acquire(%n) {
		&ret @finish(%fd)
	}
	&ret 99
}
```

Bind a fresh owner with `&if` or `&while` to handle rejection locally. Only the successful arm or iteration owns the result and accepts any `&owned(success)` arguments. Rejection leaves those arguments with the caller. A discarded or unchecked shorthand call is invalid. No cleanup or errno read is implicit.

For `%fd = &try @acquire(%n)`, absence propagates as `&ret(none)` in a `?T` function and returns `false` in a plain `i1` function. This boolean guard requires an unowned predicate. An unconditional `&owned i1` would publish a handle even on rejection. Native `&owned ?i1` can propagate absence through its separate status bit. Both paths run earlier failure cleanup and skip subsequent defers. In a typed fallible function, write `&try(code)` to choose the error. In an untyped fallible function, use `&if` and explicitly return `&ret(failure)` on rejection. The bootstrap supports [mutable acquisition with bare `&try` and local `&if` register bindings](compiler/bootstrap.md#external-failure-sentinels).

### Local SSA owners

Native XLLC can hold a directly representable owner in an immutable register. Adopt a checked ordinary value with `&owned %handle: i32 = %valid` or name an owning call result directly. A successful `&try` acquires its handle only after the status check. Keep runtime-sized erased values in mutable storage.

```llvm
declare &owned i32 @open()
declare void @close(&owned i32)
declare void @observe(i32)

define void @run() {
    %fd = @open()
    &defer @close(%fd)
    @observe(%fd)
    &ret
}
```

A direct producer defines the requested LLVM name. Adoption of a bare operand uses a constant-true `select` to define a real register. Neither requires an ownership slot or activation flag. A fallible call still uses its ordinary output ABI. See the [unoptimized IR checks](../tests/suite/lifetime/ssa-owners/cases.tsv).

After manual cleanup or publication, `&disown %handle` ends the obligation without emitting instructions. A register cannot be reset, reactivated, copied into another owner or borrowed as a writable slot. An owned pointer can still designate writable storage. Use `%p[]` according to the pointee's access, or pass the address to a matching borrowing parameter. Managed uses, including deferred reads and dereferences, require a live handle in its lexical scope. Native LLVM operands keep their original names and remain the programmer's responsibility.

Name a direct by-value parameter with `&owned i32 %fd` or `&owned(success) i32 %fd`. Pass the handle to a consuming call as `%fd` or `&move %fd`. An owning return of an existing handle requires an explicit move.

```llvm
; Rejection leaves the caller responsible for the original handle.
define &owned !i32 @accept(&owned(success) i32 %fd, i1 %ready) {
	&try %ready
	&ret &move %fd
}
```

With `&if %result = @accept(%fd, %ready)`, success transfers the obligation to `%result` inside the arm. Rejection leaves `%fd` available. A successful `&while` binding acquires a new obligation on each iteration. For an ordinary status result, use `&owned %item = @next()` in the condition to adopt the payload explicitly.

Use `~saved = &move %fd` to transfer into mutable storage. Keep `&owned &ref` parameters mutable. A move alone cannot define a new register, so `%other = &move %fd` is rejected. See the [transfer and rejection examples](../tests/suite/lifetime/ssa-transfer/trace.xlls).

### Transferring arguments

A resolved call prepares arguments from left to right. A whole tracked owner passed to a consuming parameter transfers automatically, including as a receiver. Write `&move ~name` or `&move %name` to require a tracked owner explicitly. Later arguments cannot use that source, and earlier arguments cannot keep a borrow of it. An assignment also borrows its destination owner until the store completes, including while evaluating indices and nested calls. If preparation fails before entry, the caller remains responsible for named owners. If a later argument could fail and strand a fresh result, bind that result to a named local and handle failure explicitly before passing it on.

| Parameter | At entry | On failure | On success |
|---|---|---|---|
| `&owned %Resource ~r` | Callee owns the value | Callee accounts for it | Callee accounts for it |
| `&owned &ref %Resource ~r` | Callee owns the object in caller storage | Callee accounts for it | Callee accounts for it |
| `&owned(success) %Resource ~r` | Caller retains ownership | Caller can retry | All accepted transfers commit together |

Only by-value parameters of fallible functions and [external declarations with a failure sentinel](#external-failure-sentinels) accept the `(success)` qualifier. Locals and condition bindings use the unqualified form.

By-value parameters keep the normal value or generic snapshot ABI. An unconditional parameter can accept a fresh owned result. Conditional transfer needs a recoverable source and explicit handling of rejection. An unmanaged input creates no caller obligation. A known borrow or [non-owning address](#address-origins) cannot supply ownership. A borrowed object stays borrowed through inline fields, array elements, captured addresses and managed SSA loads. A pointer loaded from a slot can still be an independent handle. Following that pointer starts a new path.

Use `&owned &ref T` for unconditional consumption through writable caller storage. The argument lowers to one pointer. For a live local owner `~buf`, pass `~buf` to this parameter. Passing `&addr(~buf)` to `&owned ptr` would offer a stack address as an allocation and is rejected, including through a managed SSA capture. Foreign declarations may omit parameter names. In a definition, consuming references and erased values require `~name`. A directly representable by-value owner can use `%name` or `~name`.

A [deferred call](#lexical-cleanup) consumes only when it executes. Earlier statements can still update the object. Preserve the owner for the scheduled call and check other deferred uses in reverse registration order. A consumer returning an ordinary status takes responsibility on entry regardless of the status value. Raw LLVM calls retain their explicit accounting requirements.

```llvm
; A rejection leaves the original resource available to the caller.
define internal !void @accept(&owned(success) %Resource ~r, i1 %ready) {
	; Complete fallible work before consuming the provisional parameter.
	&try %ready
	~accepted = &move ~r
	~accepted.destroy()
	&ret
}
```

A provisional parameter permits inspection and conditional forwarding. It cannot be written through a mutable reference. Consume each provisional parameter on every successful path by moving it into an owner, returning it as an owned result or transferring it onward. After any commitment the function cannot fail. See [conditional transfer](compiler/ownership.md#unconditional-and-conditional-transfer) for a retry example.

### Address origins

Native checking rejects `&owned` adoption of a known non-owning address with `borrowed_owner`. This includes the address of a local or borrowed binding, a field or inline array element, and the backing pointer of a terminated byte literal, named constant or embed. Capturing the address in a managed SSA value or reinterpreting its pointer type preserves this check. Read-only access is checked separately.

For a pointer slot, `&addr(~slot)` names the slot itself. Loading `~slot` yields the stored pointer and carries no ownership guarantee from the slot. The compiler does not infer ownership through arbitrary LLVM instructions or memory round trips. External lifetime assertions retain their separate alias checks.

### External slot lifetimes

Assign a moved owner or an owned call result directly to a vacant backing slot. Use `&move` to remove its live owner. Both require a final pointer dereference or pointer index. A bare pointer, a borrowed object, a tracked local, an embedded field or an inline array element cannot serve as the slot. A pointer field such as `~items/data` can select an independent slot with `~items/data[0]`.

```llvm
; The two pointers designate distinct uninitialized slots.
%first[] = &move ~resource
%second[] = &move %first[]
~removed = &move %second[]
~removed.destroy()
```

Initialization evaluates the destination once before the source and never destroys the previous bytes. An ordinary store such as `%slot[] = zeroinitializer` makes no lifetime assertion. The former `&init` statement is rejected. For output parameters use [`&ref(out)`](#output-parameters). A fallible producer writes to an independent result slot and publishes only on success. An external move of a named object or generic payload can initialize a fresh mutable owner, supply an owning return or relocate directly into another vacant slot. The source bytes stay in place and become logically dead. For a call argument, move the object into a fresh binding first. An existing local binding cannot receive an external move. A return captures the value before running deferred cleanup.

The author guarantees valid addresses, compatible layouts, independent live source and uninitialized destination storage. The compiler checks the path, write access, known local borrows and object types. It follows pointer chains and descriptor fields and rechecks possible borrows across loop backedges. These checks conservatively combine possible targets, including different dynamic indices. It does not track the live range behind arbitrary pointers. For overlapping ranges see the [relocation rules](compiler/ownership.md#relocation-and-collection-invariants) and the [isolated library example](../tests/suite/lifetime/ownership/owner_slots_library.xlls).

## Native branches and lexical regions

A native label starts a basic block and leaves lexical visibility unchanged. In a function with managed scope boundaries, a native branch and each of its destinations must occupy the same lexical region. This applies to every `br` target and every `switch` case and default, including forward and backward references.

- Each conditional arm, loop body and `&scope` begins a distinct region. Leaving the body restores the enclosing region unless a change in outer ownership requires a fresh region. A branch may skip an entire structured construct if both endpoints remain in the same enclosing region.
- A local mutable declaration or `&ref` binding starts a new region in that scope, including a declaration without an initializer. A native jump cannot bypass the declaration or jump back across it. Ordinary instructions, SSA definitions and labels leave the region unchanged.
- Use `&break`, `&continue`, `&ret` and `&try` for structured exits. Each `&defer` starts a new region. A native jump cannot skip or repeat registration. Native `ret` and `resume` require an empty cleanup stack. Reject mixed indirect or exceptional transfers when their scope safety cannot be established. Preserve entirely native functions unchanged.

```llvm
; Dispatch within one loop body. The read handler advances the operation.
&while %running {
	switch i32 ~kind, label %done [
		i32 &Kind::Read, label %read
	]
read:
	@read_next(&addr(~kind))
	&continue
done:
	&break
}
```

All dispatch targets above belong to the same loop region. Inserting a local binding between `read:` and `done:` would make the direct switch edge to `done` cross that declaration. Declare shared storage before dispatch or isolate case-specific work in a helper.

## Structured control flow

```llvm
; Stay within the source bounds while scanning whitespace.
&while icmp ult i64 ~pos, %length {
	%ch = %data[~pos]
	; Leave the first non-space byte unconsumed.
	&if !@is_space(%ch) {
		&break
	} &else &if icmp eq i8 %ch, ' ' {
		; Plain spaces take the fast path back to the condition.
		~pos = add i64 ~pos, 1
		&continue
	} &else {
		; Other whitespace falls through to the loop back edge.
		~pos = add i64 ~pos, 1
	}
}
```

- Use `&scope { … }` to end local lifetimes without introducing a branch. Put the opening brace on the same logical line. The body can be empty, nested or multiline. It takes no condition, alternate or trailing tokens. The native compiler counts these bodies, conditionals and loops against one nesting limit of 64.
- The body runs once when reached. The wrapper emits no test, label or jump. Entry allocations and LLVM SSA dominance rules stay unchanged. Writes and moves of outer bindings survive the closing brace. Fallthrough runs only this scope’s cleanup in reverse order with a success outcome. A structured exit keeps its usual outcome and unwinds the scopes it leaves, including any intervening `&scope` bodies.
- Replace the retired `&elif` with the two keywords `&else &if`. Use `&if`, zero or more `&else &if` arms and an optional final `&else`. Put `} &else &if ... {` and `} &else {` on one line. Each arm has its own scope. Only evaluate a later condition if preceding ones were false.
- A condition takes a value, ordinary instruction or direct call and must produce `i1`. An explicit operand type must be `i1`. Omit outer parentheses. Load mutable booleans just as in other operand positions. A single leading `!` swaps destinations, including for `&else &if` and `&while`. It is not a general negation operator. LLVM `and` and `or` are eager.
- `&while` evaluates the entire condition on every visit to the header. `&while true` expresses an unconditional loop. `&break` exits the nearest enclosing loop. `&continue` returns to its condition. Both require a loop and terminate the current block.
- Emit a fallthrough branch only from an open block. If every arm including a final else terminates, leave the region terminated. Do not invent a dangling merge label or a dead continuation. A missing else always leaves a false continuation. Terminate every emitted block, even an unreachable loop exit. After a final `&while true` with no later return, write `unreachable`.
- Track native labels and terminators in transformed functions. No branch into a structured scope from outside. See [native LLVM compatibility](#native-llvm-compatibility).

### Binding a local outcome

Use `&if %id = @lookup(...)` or `&while ~item = @next(...)` to bind a present optional result. A false payload is present. Absence takes the next arm or exits the loop. Each iteration, including one reached by `&continue`, evaluates the call once before entering the body.

A binding declares a fresh name visible only inside its own arm. Mutable names cannot shadow active storage. Sibling arms can reuse a mutable name. SSA names must be unique across the entire function. Use `~name` for an erased payload.

A fallible call requires an immediate, explicit `&else` arm. For example, `&if %token = @scan(...) { ... } &else { &ret(failure) }` can handle EOF as a successful token and propagate malformed input separately. Omit the binding for a `!void` call. Use an explicit conditional inside a loop to handle failure separately from the normal exit.

### Propagating failure or absence

In a fallible function, use `&try @check()` to propagate failure and discard any successful payload. Use `~target = &try @read()`, `%value = &try @read()` or `&ret &try @read()` to consume a successful payload. Each marker applies to one complete direct or receiver call. A `!void` function can forward a `!void` call. Optional absence and ordinary boolean results are distinct from failure.

In a `?T` function, use `&try` on a `?U` call to propagate absence. For example, `%index = &try @lookup(%key)` binds a present index, including zero. Absence takes the same cleanup path as `&ret(none)` and leaves the caller’s output untouched. A standalone `&try @lookup(%key)` tests only presence, even for a present `false`. Native code can acquire an owning `?U` result in a fresh mutable or SSA binding on presence. Each nested optional call needs its own marker. Use `&if` when absence needs custom handling.

In a native unowned `i1` predicate, plain `&try` cannot propagate an optional result. Use [explicit success](#native-try-expectations) when absence should return `false`. For example, a predicate can bind the result of an optional queue read in one statement.

```llvm
%queues = &try(success) @state.queues.read(~r, ~cfg)
```

The read runs once. A present value binds to `%queues`, even when the payload is `false`. Absence runs failure cleanup and returns `false`. Any cursor movement remains visible. The reader must implement rollback if needed.

Capture the destination before evaluating arguments. Call once with independent result storage. On failure, return false immediately without reading or committing that storage. Earlier side effects remain visible. On success, use the payload even if it is false. Use mutable storage for erased values.

Nested calls require their own markers. In `&ret &try @combine(~first, &try @read(), @last())`, capture the first argument before calling `@read`. If it fails, return false without executing `@last` or `@combine`. An outer guard or local failure arm handles only its own call. A nested failure propagates from the enclosing fallible function. For an untyped fallible call in a native plain `i1` return expression such as `&ret @operation(&try @read())`, rejection skips `@operation`, runs failure cleanup and returns `false`. A successful read lets the result of `@operation` select the outcome.

In a native instruction, write the result type before the value, as in `i32 &(&try @read())`. The [native operand policy](#native-llvm-compatibility) must allow prerequisite instructions. For a phi input, bind the result on its incoming path. Propagation splits the block. After the last propagation, branch through a fresh explicit label such as `%incoming` before jumping to the phi block. Use `%incoming` as the predecessor in the phi pair.

### Boolean propagation

Boolean guards remain available in functions returning `i1` or a fallible result. Evaluate the same condition accepted by `&if` exactly once. True continues in the current scope. False immediately returns `i1 false` from the enclosing function, even inside a loop. A leading `!` swaps the destinations. For example, `&try !%failed` returns false when `%failed` is true.

```llvm
; Publish the count only after the reader succeeds.
define i1 @read_count(ptr %reader, &ref i64 ~count) {
	~value: i64 = 0
	; Propagate the reader's failure before touching the caller's slot.
	&try @read_u64(%reader, &addr(~value))
	~count = ~value
	&ret true
}
```

`&try` creates no binding or scope. Failure runs active deferred calls before returning false. It performs no diagnostic reporting or exception handling. Use explicit control flow when failure needs additional work.

## Native LLVM compatibility

Stage 2 preserves ordinary LLVM functions byte for byte. In mixed functions preserve native syntax outside extension sites. Recognize instructions at structural boundaries and diagnose unsupported mixtures at the extension that requires an illegal insertion.

| Operand policy | Permitted expansion |
|---|---|
| Constant | Substitute a literal or supported constant expression with no prerequisite instructions |
| Direct | Also allow an existing operand such as a bound storage address, provided no instruction is needed |
| Materialize | Also emit prerequisite instructions in left-to-right order before the consumer |

| Native context | Stage 2 handling |
|---|---|
| Ordinary instructions, native call arguments, loads, stores and atomics | Materialize ordinary operands. Preserve flags, ABI, ordering and volatility. Generated prerequisite loads are ordinary loads. Both operands of `select` are eager. |
| `ret`, `br`, `unreachable` | Materialize value operands where applicable. Preserve label references and close the block. |
| `switch` | Materialize the selector. Require constant integer cases. Preserve destinations and close the block after the balanced case list, including an adjacent empty `[]`. |
| `phi` | Direct incoming operands only. Never insert prerequisite instructions in the phi group or rewrite predecessor edges. Suggest an explicit SSA value on the appropriate incoming path. |
| `musttail` | Preserve the native return sequence. Argument prerequisites may precede the call. Reject extension-generated instructions that would split the required sequence. |
| `invoke`, `callbr`, `indirectbr`, exception pads and exceptional transfers | Preserve native structure. Limit substitution to known safe literal sites. Respect pad placement and recognize complete terminators. Reject unsupported combinations when boundaries or placement are uncertain. |
| Global initializers | Constant expansion only |
| Metadata and attributes | Apply [compile-time constants](#compile-time-constants) to unquoted tokens wherever the resulting literal is valid. Preserve the surrounding native syntax. Never insert prerequisites for metadata or attributes. |
| Assembly strings, quoted names and other quoted contents | Copy verbatim, including apparent constant names. Eligible ordinary operands outside the quotes retain their own policy. |

LLVM validates native operand types, constant requirements, dominance and ABI restrictions. `expand` alone does not certify valid LLVM. These policies bound what XLLC introduces. For example, `phi i32 [ &Status::Ok, %ok ], [ 1, %failed ]` can substitute an integer, while `~value` in the same position would require a load.

## Diagnostics

Report the offending source span. For an unfinished block report the opener. Include the original declaration site when reporting a duplicate. Reject malformed escapes, directives outside a function where inappropriate, unmatched or duplicate arms, invalid storage paths, unknown fields, wrong reference operands and unsupported shorthand signatures.

Python reports the first translation or Clang failure. Native located errors use `file:line:column: error[code]: message` with source context and corrective guidance. See [diagnostics](tooling.md#diagnostics) and [diagnostic codes](tooling.md#diagnostic-codes).
