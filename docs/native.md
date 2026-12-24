<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native extension architecture

This design record covers implemented mechanisms and proposals. See the [native language](language.md) for supported syntax and [ownership](ownership.md) for experimental features.

The [delivery plan](native-plan.md) tracks adoption across the [two compiler passes](architecture.md#pass-1--collect-interfaces) and the library.

| Responsibility | Boundary |
|---|---|
| Pass 1 | Collect declarations, modifiers, parameter modes, alias targets, constraints and spans. Resolve interfaces, destruction hooks, implementation membership and adapter plans. A balanced body summary suffices. |
| Pass 2 | Resolve uses, infer and substitute types, select receivers and implementations, emit calls, storage, structured exits and generated support on demand. |
| Library | Choose representation, allocation policy, checked growth, initialized ranges, indexing behaviour, hashing, equality, duplication and resource release. |
| LLVM | Apply target layout, validate native instructions and optimize. No mandatory XLLC startup, heap or runtime registry. Library choices and target lowering may require external symbols. |

For `~items.append(~item)`, pass 1 knows the declared receiver, arguments and status ABI. Pass 2 resolves the canonical receiver, snapshots the argument before growth and checks the status. The library decides when to grow and publishes length after initialization. The same separation applies to maps, arenas and strings. Keep compiler support code in its existing tree during E. Extract reusable library code only with adoption evidence.

## Source types and identity

Keep the ordered declaration collection, stable arena payloads and shared module name index. Index the source constructor once. Applications, instantiations and generic parameters need no module entries. Store an ordered array of generic parameters on each function or type definition. A stable parameter record has name, span and ordinal. Linear lookup suffices. A variable refers to its record, so identically spelled caller and callee variables remain distinct.

Keep inline roots and arena-backed children. The proposed records use the following field order.

```llvm
%Type = &struct {
    kind: i32, has_variables: i1, scalable: i1, readonly: i1,
    span: %Span, llvm: %Str,
    identity: ptr(%TypeDef), variable: ptr(%Generic),
    canonical: ptr(%Type),
    children: ptr(%Type), len: i64,
    sequence: ptr(%TypeSequence)
}
%TypeSequence = &struct { count: %Span, extent: %Str }
```

Add Variable. Named applications reuse Named with ordered children. Opaque pointers have zero children, annotated pointers, views and fixed arrays have one. Keep packed wrappers distinguishable from ordinary one-member aggregates, for example with a distinct wrapper kind. Only counted sequences need the extra record. Preserve the source base-name span when parsing applications before lookup. Compare extents by normalized resolved value. On arm64 Darwin, LLVM 22.1.8 measured the inline root at 128 bytes before L0 and 80 bytes after L0 using `&sizeof(%Type)`. Counted sequences use a separate 40-byte record. The proposed root above includes future fields and measured 96 bytes. These measurements describe compiler records on this host. LLVM determines target layout.

Use Native, Struct and Alias variants of the existing type definition. An alias owns its target occurrence. During existing resolution use pending, resolving and resolved states. Resolve supplied arguments before entering an alias template. Stop expansion at named struct identity. Canonicalize templates once even if they contain variables. Keep the written tree for inspect. A null canonical pointer means already canonical. A replacement points directly to an alias-free root.

Freeze resolved trees. Substitute simultaneously by parameter identity and ordinal. Return a bound subtree immediately. Shallow-copy unchanged roots and share immutable descendants, rebuilding only affected child arrays and refreshing flags and spellings. Use permanent storage for interfaces and the function arena for local results. No result may borrow a shorter-lived inference array. Bound expansion depth and work with a located diagnostic. Start without interning, lazy environments or a field cache.

## Matching and completion

One structural walk handles exact comparison, directional compatibility (expected receives actual), nested access weakening and inference. Normalize aliases first. Preserve native spellings, named identity, variable identity, qualifiers, sequence shape and ordered children. For declaration/definition comparison only, pair corresponding generic variables by ordinal. Keep unknown SSA handling at the operand boundary.

Apply opaque refinement and direct erased-base exceptions only at the permitted boundary. Writable destination pointers otherwise require exact children. Read-only destinations permit recursive safe weakening without more erasure. Applications stay invariant. Refuse loss of protected nested annotations. See [access cases](ownership.md#access-through-a-binding).

Use the [evidence ordering](extensions.md#bounded-inference) per callee variable. Retain the strongest candidate, span and same-strength conflict, plus provisional fallback and its origin. Stronger evidence clears a weaker conflict. Report both origins and a concrete correction after collection. Validate every argument after simultaneous substitution. For results check the destination against the produced type.

1. Discover independent evidence bottom-up without emitting instructions, consuming names, moving owners or evaluating indices. An ordinary call with a fixed result can answer immediately. Unknown native values supply no evidence. Retain partial bindings locally. Propagate only established results or complete unambiguous provisional results, preserving fallback strength even through invariant children.
2. Complete top-down from the immediate consumer, then defaults. Supply substituted expectations to nested calls. Validate remaining uses before emission. No retries, solver, speculative execution or later-statement lookahead.
3. Materialize once in source order. A consumer can constrain the use of an opaque LLVM value without adding an annotation to its definition. Never pass an instruction result expectation to native operands.

Keep only generic call decisions requiring resolution. A statement-local linear collection keyed by the original call span holds stable `%ResolvedCall` records with selected function, inference entries, result, receiver mode and state (deferred, provisional, known, complete). Collect independent evidence once per site. Rescan immediate argument spans as needed. Clear the lookup range after the statement. Inferred binding types survive in the function arena. Retain the existing replacement stack for generated argument text. No retained operand tree, separate argument array or path-step collection.

Use one iterative path walker in discovery and emission modes. Both look up the root, substitute fields, check pointer levels and propagate access. Discovery skips balanced index contents and returns type and access only. Emission captures a stored base pointer before each corresponding index, evaluates that index once, then advances the address. Only the consumer requests a final read. An annotated SSA root already holds its first pointer. Save actual addresses for assignment and local references. Walk once when no earlier type query is needed. A path through an index that calls a mutating function must still use the captured base.

## Layout, ABI and materialization

Ask canonical types whether they are direct LLVM values, runtime-sized, or storable. A bare variable is dynamic and storable. A generic header and annotated pointer are direct. Void, views and unknown results do not supply standalone object storage. Use `@type.layout` as the shared operand formatter for size and alignment with pair and single-component queries. Use [LLVM constant expressions](extensions.md#uniform-calling-convention) for fixed types, including globals. For bare variables retrieve two incoming i64 spellings by ordinal from the function environment. A compiler-side layout is two strings. It contains no behaviour pointer. Cache concrete expressions only if measurements justify it.

Finalize passing on the declared template in pass 1. Retain source mode, expected annotation, ABI spelling and Direct, Reference or Indirect passing on parameters. Retain successful payload, ordinary/fallible/optional outcome, indirect-result flag and LLVM return spelling on functions. Ownership is independent. A concrete call to `@identity<i32>` still uses independent pointers for a declared bare T argument and result. A callee can bind the caller’s private by-value snapshot directly. Concrete mutable parameters still get local copies.

Keep typed storage (address and access) separate from a value (direct operand or indirect independent snapshot). Convert a snapshot to SSA only for a direct-capable type. Convert a direct value by storing into a fresh slot. Copy existing objects at the argument’s evaluation point. Never cache a load on a mutable binding. Preserve a value before later arguments mutate its source, including append from the same array.

The materializer takes a span, optional expected type, requested SSA name when needed and optional independent construction storage. Only supply a physical destination when fresh, unexposed and disjoint from live inputs. The caller guarantees independent hidden result storage, unobservable until success. A failing producer cleans partial resources. No inferred LLVM alias attributes. Fresh locals, branch bindings and argument snapshots can receive results directly. A compatible enclosing output can forward to a producer after accounting for cleanup and transfer. Existing targets and arbitrary indexed slots get a separate result followed by a success-only commit. Capture the target before the RHS. Reuse an independent temporary as an argument only through its final use. Never let a temporary escape.

## Entry storage and temporary reuse

One slot allocator returns typed writable storage with a stable generated address and maps the allocation to its requesting site. Use typed alloca for fixed types and [aligned entry bytes](extensions.md#storage-indexing-and-copies) for bare variables. Keep initializers at the original execution point, including each iteration. Borrow incoming references and hidden outputs directly. Flags can use the fixed allocator. Keep named locals, captured references, flags and contextual tables out of the expression pool.

Use one growable per-function array of slot descriptors. An active prefix holds live slots. Search the inactive suffix linearly for equal lowered fixed storage types or the identical runtime generic parameter. Exchange the selected descriptor with the active boundary, allocating on a miss, then advance. Return a stable address with the requested annotation and fresh access. Never retain array element pointers across growth. Pool selection runs only in the compiler.

Save replacement length and active count together. Acquire a surviving result below the producer’s mark. In `@consume(@combine(@create(), @create()))`, reserve A for the outer argument, use B and C for combine inputs, emit into A, then release B and C. Release A after consume. Restore marks on compiler errors. Generated failure edges emit their cleanup without disturbing successful-continuation state. Preserve return slots below nested cleanup marks. Settle temporary ownership before reuse. Reuse across branches or iterations only after all uses end. Test sequential reuse, simultaneous K/V, surviving returns and failed later arguments. Defer lifetime intrinsics, pooling named locals and packing dynamic slots into a single block.
