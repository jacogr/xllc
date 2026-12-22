<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Proposed language extensions

See the [delivery index](native-plan.md), [local queries and aliases](queries.md) and [named bytes](inputs.md#named-bytes) for the planned native extensions. The [current language](language.md) and [bootstrap contract](bootstrap.md) still govern builds. The [three implementation groups](implementation.md#extension-plan-for-review) separate computational translation, simplified bootstrap semantics and features for later evaluation. Examples below use proposed syntax and illustrative library interfaces. They are design cases, not runnable fixtures.

## One implementation for every layout

Start with allocator and collection routines. Keep the LLVM type and calling convention fixed across instantiations. A single body can use the size and alignment of an unknown element without knowing how to load it into a register.

```llvm
&generic T
%Array = &type {
	data: ptr(T),
	len: i64,
	cap: i64
}

&generic K, V
%Map = &type {
	keys: ptr(K),
	values: ptr(V),
	hashes: ptr(i64),
	len: i64,
	cap: i64
}

%DeclPtr = &alias ptr(%Declaration)
%Declarations = &alias %Array(%DeclPtr)

&generic V
%StringMap = &alias %Map(%Str, V)
%Symbols = &alias %StringMap(%DeclPtr)
```

These declarations emit one LLVM `%Array` and one `%Map`. The latter illustrates type matching only. A real open-addressed map also needs a vacancy representation. Neither header stores element layouts. Type arguments and aliases emit no symbols. A pointer to an application erases to `ptr`. A by-value application erases to its named base. An inline field of type `T` or `[16 x T]` would change the struct layout and is unsupported. Fields such as `ptr(T)`, `[16 x ptr(T)]` and `%Array(T)` have fixed layouts.

Use `&generic K, V` immediately before a managed function, named struct or alias. Variables are local to that declaration, unique, and match `[A-Z][A-Za-z0-9_]*`. Reserve bare uppercase identifiers in managed type positions for declared variables. `T` and `%T` are distinct. Leave LLVM instructions, quoted tokens and unfamiliar native type spellings alone. Interpret a named application only for a registered constructor in a managed type position.

### Aliases and erased bases

Resolve transparent aliases in managed type positions, including nested annotations, fields, signatures, layout queries and call arguments. At module scope use `%Name = &alias T` and allow forward references and chains. Function-local [lexical aliases](queries.md#lexical-aliases) use `&alias %Name = T` and resolve immediately. Require all arguments of a generic alias. Resolve arguments before entering the alias template. Detect cycles among alias definitions, including through pointers, and stop at named struct identity. This accepts `%Identity(%Identity(%Str))` for an identity alias and ordinary recursive structs. Reject `%A = &alias ptr(%A)`. Never blindly replace a `%Name` in native text where it might name an SSA value. A native instruction such as `alloca %Array` uses the real LLVM name. Use [explicit substitutions](queries.md#native-substitutions) for a managed spelling.

An applied type may pass to its bare base, including a direct reference or pointer parameter. The caller retains its annotation. Keep deeper levels invariant. Inside a bare `%Map`, fields `ptr(K)` and `ptr(V)` become `ptr`. A field `%Array(K)` becomes `%Array`, while `%Array(i64)` remains typed. Erase the entire application if any required argument is unavailable. An undeclared variable or failed inference is an error.

```llvm
; An erased operation needs no layouts.
define internal void @array.clear(&ref %Array ~items) {
	~items/len = 0
	ret void
}
```

This clear operation assumes trivial or separately managed elements. Erased operations must preserve the caller's element and access invariants. A local `&ref %Array(%Str) ~names = &addr(~items)` can explicitly assert the actual instantiation of writable storage. There is no runtime check. The author is responsible for type, lifetime, alignment and access. Evidence from another argument never proves what an erased collection contains. Never regain writes by erasing protected annotations. See [access rules](ownership.md#access-through-a-binding).

## Type representation and passes

1. Reuse the balanced scanner. Pass 1 collects names, generic parameter lists, alias targets, fields, function interfaces and source spans before resolving references. Establish the complete ABI without inspecting function bodies. Resolve trait registrations after signatures are available.
2. In Python use a small immutable recursive type with spelling or constructor name, ordered children, optional array count and, when needed, immediate read-only access. `ptr` with no child is opaque. A fixed array retains its count, including zero. Preserve existing aggregate and vector wrapper handling. Recognize variables by declaration membership. Cache parsed syntax within a compilation independently of bindings. No instruction AST or native type catalogue.
3. Stage 2 keeps its [inline type roots and arena-backed children](inspect.md#source-type-occurrences), explicit kinds, declaration identities and original spans. Add ordered application arguments. Separate source occurrence, resolved meaning and LLVM spelling. Keep caller and callee variables distinct even when identically spelled. No requirement to allocate three strings per occurrence.
4. Pass 2 resolves storage paths before loading. A field uses its original ordinal and the declared field type with the receiver's arguments substituted. Calls use the same substitution on the successful result type. Protect outer call bindings during recursion using stack marks and stable references. Preserve expression origins in mapped output.

For `~decls: %Declarations`, the path `~decls/data[~i][]/kind` selects `ptr(ptr(%Declaration))`, then `ptr(%Declaration)`, then the record and finally its field. A pointer load consumes one annotation. There is no implicit traversal through a second pointer.

## Inference and forwarding

Use parentheses for type applications and angle brackets on direct or receiver calls. Explicit function arguments are complete and in declaration order. Omit the list to infer all variables. This selects layouts for the shared body and generates no specialized symbol.

```llvm
; Equivalent ways to supply T for an allocator returning !ptr(T).
~a = &try @arena.create<%Declaration>(&addr(~arena))
~b: ptr(%Declaration) = &try ~arena.create()
%p: ptr(%Declaration) = &try ~arena.create()
~ctx/module = &try ~arena.create()
```

- Collect evidence from explicit types, the receiver, any ordinary argument and an immediate known destination. Match the successful result against typed locals, annotated SSA definitions, existing storage including fields and indices, typed condition bindings or the enclosing return type. A concrete or already resolved outer parameter may supply an expected type to a nested call.
- Resolve aliases and normalize reference modes to address shapes. Match constructors and children in order. A variable captures the entire actual subtree. Plain `ptr` against `ptr(T)`, untyped `null` and unknown SSA results give no evidence. Matching `ptr(ptr)` against `ptr(T)` gives `T = ptr`. Later arguments can complete missing bindings. Preserve access qualifiers inside captured types.
- Discover types without emitting effects. Evaluate receiver and arguments exactly once from left to right, snapshotting by-value arguments at their evaluation point. For `@insert(42, &addr(~numbers))`, the second argument may establish the width of the first. Never look ahead to later statements, infer raw opcodes or solve mutually unknown calls. Require explicit arguments if evidence runs out.
- Python can assume consistent controlled inputs after checking arity, duplicate names and missing layouts. Stage 2 validates every known binding and reports conflicting origins and a specific correction. Explicit type arguments do not authorize reinterpretation.

| Callee shape | Caller evidence | Binding |
|---|---|---|
| `ptr(%Map(K, V))` | `ptr(%Symbols)` | `K = %Str`, `V = ptr(%Declaration)` |
| `ptr(V), ptr(K)` | Caller `ptr(K), ptr(V)` | Callee K gets caller V and vice versa |
| `ptr(K), ptr(V)` | `ptr(%Str), ptr(T)` | Compute the string layout and forward caller T |
| `ptr(K), ptr(V)` | `ptr(i64), ptr(i64)` | Supply two independent identical pairs |

Substitute simultaneously. Returning a bound subtree ends substitution at that occurrence. The swapped call above forwards `size.V, align.V, size.K, align.K` in that order. Forwarding `T` passes its runtime pair. Forwarding `ptr(T)` or `%Array(T)` computes the layout of a pointer or a header.

### Bounded inference

Use the [shared matcher](native.md#matching-and-completion). Complete explicit lists fix the bindings. Otherwise choose each binding independently, in this order.

1. Exact argument evidence from writable pointees and invariant positions, including arguments of a borrowed collection.
2. Known values and read-only borrows. Capture a whole subtree with its qualifiers. Matching `ptr(&const T)` to `ptr(i64)` captures i64, while T against `ptr(&const i64)` captures the protected pointer.
3. An immediate expected successful result fills missing bindings only. It cannot resolve conflicting established arguments.
4. Literal defaults remain provisional until completion. Context can resolve conflicting defaults. Otherwise require an explicit choice.

Require exact agreement at the strongest established level. Validate every weaker input against the chosen signature. No common-type synthesis. For an array of protected pointers, a writable pointer value may be safely weakened on append. The reverse fails. Evidence from a value cannot recover an erased collection.

| Proposed expression | Result |
|---|---|
| `~x = @id(@id(42))` | Both calls default to i64 |
| `~x: i32 = @id(@id(42))` | Both calls use i32 |
| `~x: i32 = @id(@id(i16 42))` | Reject the established i16 result |
| `@insert(@create(), &addr(~items))` | Discover the collection first if needed, execute create first |
| `@pair(@create(), @create())` | Require an annotation if neither call has evidence or a destination |

## Uniform calling convention

| Position | Lowering |
|---|---|
| First, when needed | Independent hidden result address in address space zero |
| Next | Ordinary parameters in source order, including a receiver and any indirect values |
| Next | Two `i64` arguments per declared variable, allocation size then ABI alignment, in declaration order |
| Last | One implementation pointer per constraint in variable order, then constraint order. Indirect trait methods additionally receive their own context last |

Always pass both scalars, including across shared libraries and when unused. A body change must not change the external ABI. Keep layout-independent routines on erased bases when possible. LLVM can inline or eliminate unused internal arguments. External calls still incur argument preparation and may use stack slots. There is no implicit destructor scalar, type registry, collection-header layout descriptor or body-dependent ABI. Foreign functions need the exact interface or a wrapper.

For concrete sized U use LLVM's target layout. For example, the constant expressions for `%Item` are

```llvm
ptrtoint (ptr getelementptr (%Item, ptr null, i32 1) to i64)
ptrtoint (ptr getelementptr ({ i8, %Item }, ptr null, i32 0, i32 1) to i64)
```

The first is `&sizeof(%Item)`, including tail padding. The second is `&alignof(%Item)` from the offset of the second field. For a variable use its incoming values. Use ordinary integral address-space-zero pointers and representable sizes, strides and offsets. Set the intended target layout before optimization, as in [verification](implementation.md#verification-and-self-hosting).

### Storage, indexing and copies

Represent an ordinary value, an existing typed address and a fresh independent result temporary separately. A bare erased T is addressable only. For `ptr(T)`, sign-extend or truncate the index to the supported `i64` arithmetic width, multiply by the allocation stride and use a plain byte GEP. Empty brackets on a pointer select offset zero. Avoid inferred bounds and overflow promises. For fixed representations such as `ptr(T)` elements use ordinary typed GEP and loads. An identity GEP naming an erased address uses `i8` and retains its source annotation.

```llvm
; Swap two addressable objects with one snapshot.
&generic T
define internal void @swap(&ref T ~a, &ref T ~b) {
	~tmp: T = ~a
	~a = ~b
	~b = ~tmp
	ret void
}
```

An erased assignment resolves the destination before the source and copies compatible storage with `llvm.memmove.p0.p0.i64` for exactly the allocation size, including self-assignment and overlapping ranges. Declare it once on demand. Keep ordinary concrete stores. Copies are shallow. They grant no ownership. Reject arbitrary loads into SSA, arithmetic, field access, literal initialization and generic zero-fill of bare T. Overlap handling cannot repair a pointer invalidated by growing a collection.

For a generic local allocate and align once in the entry section. The following uses a nonzero power-of-two alignment and assumes the padded size fits the target and the available stack. The extra byte leaves storage even for zero size.

```llvm
%total = add i64 %size, %align
%raw = alloca i8, i64 %total
%mask = sub i64 %align, 1
%bits = ptrtoint ptr %raw to i64
%neg = sub i64 0, %bits
%pad = and i64 %neg, %mask
%tmp = getelementptr i8, ptr %raw, i64 %pad
```

Keep initializer effects at the declaration on every iteration. Use one slot per local per invocation. Leave large allocations to explicit APIs.

### Indirect values and results

A bare `T ~value` parameter receives a pointer to an independent caller snapshot. Copy immediately, before later arguments can mutate the source. This also handles appending an element from the same array across reallocation. Spill a known concrete SSA value or literal using the inferred type. `&ref T` and `&const T` use the original address. Defer immutable erased SSA parameters. Keep `ptr(T)` and fixed headers by value.

| Declared result | LLVM result | Output pointer |
|---|---|---|
| Ordinary concrete value, pointer, fixed header or void | Lowered type | No |
| Bare T | `void` | Yes |
| `!void` | `i1` | No |
| `!R` or `?R` with a value, including T | `i1` | Yes |

The signature decides the ABI even if a caller knows T. Start with independent output storage. Copy into an existing destination only after successful completion. A concrete caller may load an SSA result. An erased caller must retain storage. Nested calls can consume a fresh temporary directly as a by-value argument. Later allow direct initialization of fresh independent locals or direct result forwarding when inputs, cleanup order and aliasing permit. Never allow a temporary address to escape its lifetime.

## Calls, bindings and control flow

### Limited local inference

Use `=` throughout. An existing visible mutable binding receives an assignment. A new bare `~name` with a known initializer type declares storage in the current scope. Never invent a root for an unknown field or indexed path. Keep an explicit `~name: T` for uninitialized storage, ambiguous values and intentional type assertions. Evaluate once before registering the new binding. A typo can create a new local, so a native unused-binding diagnostic is useful.

Infer from known calls and successful results, typed storage, address extraction, annotated SSA and layout queries (i64). Spell pointer reinterpretations explicitly. A typed initializer such as `~count = i32 42` fixes the operand. In `~count: i32 = 42` the binding supplies context. Both yield the same storage. A materialized value never changes integer width implicitly.

| Managed literal | Without context | With context |
|---|---|---|
| Decimal integer, including negative | i64 | Requested integer width |
| Ordinary decimal floating literal | double | Supported floating type with valid LLVM spelling |
| Byte character | i8 | Requested integer width |
| Boolean | i1 | i1 |
| Zero-terminated string | Read-only byte pointer once access support lands | Compatible byte pointer |
| Slice | Structural pointer and i64 with protected backing bytes | Compatible named or structural slice |
| `null`, `zeroinitializer`, `undef`, `poison`, aggregate constants | Require context | Valid destination type, including pointer annotation for null |

Preserve literal categories through constants. Enum members use the integer fallback. Do not privilege %Str, switch numeric categories, automatically widen overflow or invent a zero representation for bare T. Explicit managed operands include `ptr(%Decl) null`, `%Buffer zeroinitializer`, `%Str &s"hello"`, `i32 %value`, `i32 ~item` and `i64 &(add i64 %a, 1)`. Check known types and access. A single-use annotation of an unknown SSA operand does not register a definition. Use `~n: i64 = add i64 %a, %b` for raw instructions. Preserve native typed text. These are native targets, with the bootstrap subset gated separately.

### Receiver shorthand

Resolve a final operation on a typed storage path or known SSA value in managed call position. Resolve aliases, take the base named type or immediate named pointee, drop the percent sign, lowercase ASCII and preserve dots. Look up exactly one function, e.g. `%Type.Parser` and `next` select `@type.parser.next`. Generic collection arguments supply ordinary inference evidence. Transparent aliases share the canonical namespace. Keep native dotted SSA names and native calls unchanged.

| Proposed call | Ordinary call | Rule |
|---|---|---|
| `~buf.append(%text)` | `@buffer.append(&addr(~buf), %text)` | Take storage address for a reference formal |
| `%name.hash()` | `@str.hash(%name)` | Pass an SSA value or initialize a mutable copy |
| `%decl.resolve()` | `@declaration.resolve(%decl)` | An exact typed pointer can supply an object reference |
| `~ctx/items[~i].clear()` | `@buffer.clear(&addr(~ctx/items[~i]))` | Select a buffer once before ordinary arguments |

Do not silently take an address for an arbitrary pointer formal. Require explicit dereference for a pointer-to-value conversion or further pointer levels. A writable reference requires writable storage. A read-only input may spill a concrete SSA aggregate for the call. A raw opaque pointer has no owner. No overload search, automatic call chaining or new method declarations. Direct calls remain available for other namespaces.

Later, standalone `&receiver %Buffer.append_hex = @hex.encode` may register a compatible first parameter without changing the ABI. Require the canonical owner, one registration per owner and operation, no conflicts with conventional names, no argument permutation and no specialization by generic arguments. Keep registrations module-wide for a composed module. Future selective imports should expose chosen associations and respect function visibility. Use wrappers for ABI changes. Expose targets and origins in native inspection.

### Absence and failure

`!R` denotes a fallible return and `?R` denotes optional presence. Both use a status bit. `&ret value` publishes success, `&fail` signals failure and `&none` signals absence. `&ret` succeeds for `!void`. For `!i1`, returning false is a successful false payload. Preserve ordinary `i1` conditions, negation and boolean propagation.

```llvm
; A missing element is an ordinary lookup outcome.
&generic T
define internal ?T @array.get(&const %Array(T) ~items, i64 %index) {
	; Never read beyond the sequence.
	&if icmp uge i64 %index, ~items/len { &none }
	&ret ~items/data[%index]
}

; Use a successful result only in its branch.
&if ~decl = ~decls.get(~i) {
	@inspect_record(&addr(~decl))
}
```

| Use | Behaviour |
|---|---|
| `~span = &try @scanner.statement(&addr(~scan))` | Proposed value-returning scanner. Call once, propagate false, bind only on success |
| `&if %id = @lookup(...) { ... }` | Enter on presence. Absence may take an optional else |
| `&while ~item = @next(...) { ... }` | Repeat on presence. Continue retries the call, absence exits normally |
| `&if %n = @parse(...) { ... } &else { ... }` | Local handling of a fallible result requires an explicit failure arm |
| `&ret &try @next_required(...)` | Propagate failure or return the successful result |

Bindings in condition headers always declare a branch-local name. Reject collisions with visible mutable bindings and preserve function-wide SSA uniqueness. Use mutable storage for erased values. A fallible void operation can branch on status without binding a result. Never silently terminate a loop on failure. Reject unchecked value results, `&try` on absence and propagation to an incompatible enclosing return convention. Start with whole managed right-hand sides, statements and direct return forwarding. Nested fallible expressions require continuation-aware operand emission. Do not insert branches into placement-sensitive native operands.

Keep EOF as a successful token with a source location. The existing statement scanner uses an empty span at EOF. Structural errors propagate and retain their diagnostics. Missing keys are ordinary absence. Propagation emits no diagnostic by itself and does not undo other side effects. Defer combined `!?T` until a workload needs all three outcomes. A possible lowering uses an output address and `i8` statuses 0 failure, 1 absent, 2 present, with `&while ~token = &try @next(...)` propagating only failure.

## Behaviour and implementations

Keep behaviour separate from layout. The current index's borrowed immutable keys use content-based FNV-1a, cached hashes, linear probing and equality after hash matches. Equal keys must hash equally. A collision never proves equality. Do not compare arbitrary padding or string addresses. An ordinary constant table of two function pointers plus address-based adapters works today. Per-instance tables remain useful for alternative policies. Never silently change policy for a populated map.

```llvm
%Key = &trait {
	i64 @hash(&const Self),
	i1 @equal(&const Self, &const Self)
}

&impl %Key for %Str

; An explicit association overrides just the named slot.
&impl %Key for i64 {
	hash = @numbers.hash64
}
```

Require explicit implementation membership for ordinary traits. See the [builtin exception](#builtin-callables). Match missing operations in declaration order by the receiver convention, including `@i64.equal` for the example. No fallback on invalid overrides. Require a single coherent implementation for a canonical type and trait in the compilation. Resolve after collecting interfaces, with both origins on conflicts. Reject missing methods, wrong arity, mismatched source types, return conventions and unsupported ABIs. Start with concrete functions and address-based Self. Allow ordered constraints such as `T: %Clone + %Destroy`. Reject duplicates and ambiguous method selection. Defer inheritance, associated types, blanket implementations, escaping trait objects and overloads.

A constrained `&generic K: %Key, V` receives one pointer to an ordered immutable function table after both layout pairs. `~key.hash()` loads the matching slot and calls it with the key address. A caller with concrete K supplies the selected table. An erased caller forwards its own constraint or diagnoses the missing bound. Never infer constraints by scanning bodies. Generic reserve can omit the bound if it redistributes cached hashes without comparing keys.

Prefer direct calls where the implementation is statically known. For a table slot use the contextual ABI below. Load each value argument once and pass it to the ordinary function. Mutable copies and SSA parameters have the ordinary value ABI. The callee handles its prologue. A mixed signature may pass an exact input address directly and load the other argument. Never discard writes by adapting a writable reference to a copy, or grant mutable access to a read-only input. Reuse each generated adapter per implementation slot. No implicit casts or fallibility changes.

### Builtin callables

[Direct registration and receiver calls](language.md#functions-and-direct-calls) are available in the native compiler. The [single-method trait mapping](language.md#traits-and-constrained-calls) is available for concrete and generic implementations.

Attach a closed compiler role to the callable. Ordinary receiver methods alone never establish membership. The initial role is `destroy`. Validate a void, writable Self reference with no extra source arguments. Reject unknown roles, invalid targets, duplicate registrations and overlapping receiver patterns with both origins where applicable.

```llvm
%Destroy = &trait {
    &builtin destroy
    void @destroy(&ref Self)
}

; This function can also stand alone without a trait import.
&builtin destroy
define internal void @buffer.destroy(&ref %Buffer ~buf) {
    @free(~buf/data)
    &ret
}
```

A direct registration supplies concrete cleanup even without a prelude. If a single-method capability trait declares that role, derive the compatible implementation from the explicit registration. Alternatively use `&impl %Destroy for %Buffer` with convention lookup or an override. Reject registration through both routes. Never derive a whole multi-method trait from one operation. Keep `%Clone`, hashing, allocation and ordering ordinary library contracts.

For later indexing, consider `&builtin index` and `&builtin index_mut` on ordinary receiver functions returning protected and writable annotated element pointers respectively. Require one operation per role and canonical receiver base with result discoverable from the receiver. Preserve native indexing and explicit `[]`. Evaluate receiver then index once, resume ordinary storage traversal, and leave bounds policy to the library. Defer access selection through nested pointer paths and implicit fallible indexing. Use explicit methods until those roles are introduced.

### Contextual implementation tables

The native compiler supports [generic implementations](language.md#generic-implementations) with constant and invocation-local contexts. The [shared-library fixture](../tests/native/contexts/client.xlls) exercises both forms against a separately compiled provider.

A method table is an ordered, immutable prefix. Every indirect method receives the implementation pointer itself as the final opaque context after the usual ABI operands. Do not change the ordinary function ABI when adding an implementation. Pass 1 validates adaptation. Pass 2 emits internal tables and adapters only on demand. Reuse an adapter per method and capture layout. Only exact contextual signatures can occupy slots directly. A concrete adapter can ignore context. A generic adapter recovers the target’s hidden layout pairs and behaviour pointers from an unpacked record with the common prefix at offset zero, then calls the shared ordinary function. Preserve status, output, access, calling convention and transfer semantics. No registry or third layout scalar.

For `%Destroy` the method ABI is `void(ptr self, ptr context)`. An implementation for `%OwnedArray(T)` can store that slot followed by size.T, align.T and destroy.T. For `%OwnedArray(%OwnedArray(%Buffer))` the outer destructor receives the inner header layout and the table for an array of buffers. Its adapter recovers the buffer layout and buffer table. No object header grows. Use receiver-inferable generic implementations, reject cycles without structural progress and defer overlapping specialization.

Forward an enclosing variable’s table unchanged. Emit constant tables for fully concrete captures. For runtime-dependent captures initialize a dedicated entry slot once per invocation from incoming hidden arguments. Reuse by trait and canonical type within that lifetime. Contexts are borrowed through calls and cleanup. Never let a local table escape into returned objects, globals, callbacks or surviving heap storage. A caller acquiring a result supplies its own behaviour. Reject losing information required for destruction through erasure.

Across shared libraries freeze slot order and contextual signatures. The provider owns its private payload layout. An importing module may adapt an ordinary external symbol locally. Verify direct and indirect calls with a separately built provider. Defer optional ABI inspection until useful.

## Inspection and diagnostics

Keep original alias names and targets, application arguments, parameter modes, result ownership, optionality, fallibility, generic constraints and implementation origins available to `inspect`. Use declaration identities for references and retain the compact source inventory. Hide synthetic result pointers, layout arguments, tables and adapters from the source parameter list. Stage 2 diagnostics should cite both the declaration and offending use where relevant, give a concrete fix and use stable symbolic codes and typed facts. For example, show both inferred bindings on conflict, or suggest `~item` for a bare T that cannot be loaded into SSA. Python can assume controlled input but must never omit required runtime effects.
