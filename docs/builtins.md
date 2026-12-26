<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Built-in `&` identifiers

XLLC has **37 named operations**. The first column lists each spelling once. **Both** marks the 33 spellings shared with the [Python bootstrap](bootstrap.md), which accepts a smaller set of contexts. **Native** marks the 4 additional operations available in the native compiler.

Count a word once even when it has several uses. [Literal prefixes, nesting and user-defined names](#other-ampersand-forms) are separate. A comment or quoted LLVM string containing an ampersand does not invoke an operation.

## Files and interfaces

| Name | Stages | Example and effect |
|---|---|---|
| `&binding` | Both | Use `&binding c <stdio.h>` or `&binding web <web/dom>` on a catalogue’s first meaningful line. See [logical binding keys](bindings.md#logical-binding-keys). |
| `&cfg` | Both | `&cfg(arch = "wasm32") { … }` selects module statements by [target](inputs.md#host-guards). Test `target`, `os`, `arch` or `pointer_width` on a block or one inline include. |
| `&include` | Both | `&include "types.xlls"` composes a source relative to its requester. |
| `&import` | Both | `&import <stdio.h> { @puts }` selects names. Native code also supports `as io` for namespace access. |
| `&export` | Both | `&export @foo_create as @create` changes the public spelling and preserves the physical symbol. |
| `&embed` | Both | `&embed "data.bin"` supplies file bytes as a slice. Use `&embed z"data.bin"` for a terminated pointer. |

See [source inclusion](language.md#source-inclusion), [names and exports](bindings.md#names-and-exports) and [embedded bytes](inputs.md#named-bytes).

## Declarations and access

| Name | Stages | Example and effect |
|---|---|---|
| `&const` | Both | `&const Limit = 64` defines a literal. Native code also accepts [named bytes](inputs.md#named-bytes) and their lengths. Both stages lower [read-only inputs](bootstrap.md#read-only-inputs) such as `&const T ~x` and `ptr(&const T)`. Native XLLC checks access and accepts `&const` on arguments to preserving type parameters. |
| `&enum` | Both | `&enum State { Ready, Done }` defines integer members such as `&State::Ready`. Native `%Opcode = &enum i8 { Trap }` gives `&Opcode::Trap` the distinct type `%Opcode`. |
| `&struct` | Both | `%Pair = &struct { left: i32, right: i32 }` declares fields. |
| `&alias` | Both | `%Word = &alias i32` names a type at module scope in both stages and at function scope in the native compiler. `%Slot = &alias(distinct) i32` introduces a module-level integer domain in native code. Bootstrap erases it. |
| `&generic` | Both | `&generic T, U` introduces type parameters for the following declaration. Native bounds can name traits. Both stages translate `&generic T: &const` for slices. Native checking [enforces element access](language.md#types-fields-and-indexing). |
| `&trait` | Native | `%Key = &trait { … }` declares required operations. Select one explicitly with `%Key::hash(~slot)`. |
| `&impl` | Native | `&impl %Key for i64 { hash = @custom }` provides a trait implementation. Named receivers can use a unique reachable method when conventional lookup misses. Explicit overrides may delegate read-only `Self` inputs to a domain’s underlying integer. |
| `&ref` | Both | `&ref T ~x` borrows writable storage in a parameter. `&ref ~x: T = %p` binds a local reference. [`&ref(invalidate)`](language.md#reference-invalidation) ends backing guarantees on every outcome. `&ref(invalidate = success)` ends them only on success. |

See [constants](language.md#compile-time-constants), [types and fields](language.md#types-fields-and-indexing), [borrowing](language.md#annotation-propagation-and-compatibility) and [traits](language.md#traits-and-constrained-calls).

## Queries and operands

| Name | Stages | Example and effect |
|---|---|---|
| `&sizeof` | Both | `&sizeof(%Pair)` yields the allocation stride in bytes, including padding. |
| `&alignof` | Both | `&alignof(%Pair)` yields the ABI alignment in bytes. |
| `&len` | Native | `&len(~array)` yields a fixed element count. For literal or embedded bytes it excludes the added terminator. |
| `&typeof` | Both | `&typeof(%Pair)` substitutes a type. Native code also accepts values such as `&typeof(~x)` without reading them. |
| `&operand` | Native | `&operand(~x)` evaluates once and emits the LLVM type and operand together. |
| `&addr` | Both | `&addr(~pair/left)` computes a storage address without loading the final field. Native checks preserve [address origins](language.md#address-origins) through managed SSA captures. |

Python accepts type inputs for layout and closed types for substitution. Native [queries](queries.md) also accept values without executing them. For a bare `%Name`, all four native queries require a unique match across visible types and in-scope SSA values.

In an address, computing the path can evaluate an index. In a typed operand, evaluating the value can also load storage.

## Structured control and outcomes

| Name | Stages | Example and effect |
|---|---|---|
| `&scope` | Both | `&scope { … }` executes once in the current block and runs local cleanup on exit. |
| `&if` | Both | `&if !%valid { … }` branches on a condition. Both stages can bind a present [optional result](bootstrap.md#optional-results). |
| `&elif` | Both | `&elif %ready { … }` tests another condition in the same chain. |
| `&else` | Both | `&else { … }` handles the remaining path. Native typed failures require `&else %err { … }`. |
| `&while` | Both | `&while %more { … }` tests before each iteration. |
| `&break` | Both | Exit the nearest loop. |
| `&continue` | Both | Return to the nearest loop test. |
| `&ret` | Both | `&ret ~result` returns a value or publishes a successful payload. Use `&ret` alone for void. |
| `&try` | Both | `&try %ok` propagates a false guard. `~v = &try @read()` propagates failure and binds the successful payload. Optional producers can propagate absence. Typed failures propagate within the same error domain. Native `&try(code)` maps absence or a false guard to a [typed failure](language.md#typed-failure). |
| `&fail` | Both | Return failure from a fallible producer. Native `!(E)T` requires `&fail code`. |
| `&none` | Both | Return absence from an optional producer. |
| `&defer` | Both | `&defer @close(%fd)` schedules a scope-exit call. `&defer(success)` and `&defer(failure)` filter by outcome in [both stages](bootstrap.md#conditional-cleanup). |

See [control flow](language.md#structured-control-flow), [fallible and optional results](language.md#fallible-and-optional-producers) and [lexical cleanup](language.md#lexical-cleanup). In particular, a successful false payload differs from a failed call.

## Experimental ownership

The [bootstrap subset](bootstrap.md#ms4a-local-cleanup) supports explicitly typed, zero-initialized owning locals that can move into fresh locals or [concrete owning results](bootstrap.md#ms5b-concrete-owning-results). Ordinary lexical cleanup can be used independently.

| Name | Stages | Example and effect |
|---|---|---|
| `&borrowed` | Both | `&borrowed(~r/input/data[])` relates a [borrowed result](language.md#borrowed-results) to storage behind a pointer. Omit `[]` for the field itself. The bare qualifier selects the first parameter. |
| `&owned` | Both | `&owned ~r: %Resource = zeroinitializer` creates an obligation to account for the local. Schedule cleanup explicitly with `&defer ~r.destroy()`. Both stages infer ownership from a concrete owning result and support [external failure sentinels](language.md#external-failure-sentinels) such as `declare &owned(failure = null) ptr @allocate(i64)` with a fresh mutable `&try` binding or a guarded `&if %data = @allocate(%size)`. Native [SSA owners](language.md#local-ssa-owners) also support `&owned %fd: i32 = %valid`. Both accept concrete `&owned T` by value and `&owned &ref T` through caller storage. Native value parameters and success bindings can use `%fd`. Both `&owned(success) i32 %fd` and `&owned(success) %Resource ~r` transfer only on success. |
| `&release` | Both | After manual cleanup or publication, `&release ~r` ends responsibility without generating code. `&release ~r = zeroinitializer` stores first. `&release %fd` accepts no reset. Python supports this for guarded external handles. |
| `&move` | Both | `~next = &move ~r` transfers a whole owner to a fresh local. Both stages support returning a whole local owner and asserting ownership of a consuming argument. Native also supports mutable reactivation, [conditional replacement](language.md#conditional-replacement) and SSA sources such as `&ret &move %fd`. Native `~r = &move %slot[]` removes a live owner from an [external slot](language.md#external-slot-lifetimes). |
| `&init` | Both | [`&init T ~out`](language.md#output-parameters) passes writable storage with a success guarantee. The native-only statement `&init %slot[] = &move ~r` starts a lifetime in external storage. |

See [owned bindings](language.md#owned-bindings), [transferring arguments](language.md#transferring-arguments) and [external slots](language.md#external-slot-lifetimes).

## Other ampersand forms

| Form | Meaning |
|---|---|
| `&(add i32 %x, 1)`, `&(@read())` | Materialize a nested instruction or call once. There is no keyword between the sigil and the opening parenthesis. |
| `&"hi"`, `&z"hi"`, `&s"hi"` | Both stages default to a slice. Write `s` for an explicit slice or `z` for a terminated pointer. The [same prefixes](syntax.md#byte-literals-and-files) follow `&embed`, as in `&embed s"file"`. |
| `&Limit`, `&Buffer.InitialCapacity`, `&State::Ready` | User-defined constants and enum members start with an uppercase letter. A namespace can qualify the entire reference, as in `lexer::&Token::Identifier`. |

## Consistency checks for changes

- Keep lowercase words for built-ins and uppercase starts for user substitutions. Check both the declaration and use sites before adding a spelling.
- Prefer an operand in parentheses for a query or explicit conversion to LLVM text. Keep statements readable as a keyword followed by their arguments. In `&defer(failure) @close(%fd)` the parentheses filter the exit, and the following call supplies the action.
- Check whether a change needs a new word at all. Locals use `~n: i32 = 0`, assignment uses `~n = 1`, calls use `@f()` and fields use `%pair/left`. None requires a directive.
- When changing a form, update its row, stage coverage and matching language section. Check the [bootstrap subset](bootstrap.md) and a native example. Keep retired spellings such as `&in`, `&unpack`, `&link` and `&~x` out of the active count.
