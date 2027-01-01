<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Built-in `&` identifiers

XLLC has **31 named operations**. The first column lists each spelling once. **Both** marks the 27 spellings shared with the [Python bootstrap](compiler/bootstrap.md), which accepts a smaller set of contexts. **Native** marks the 4 additional operations available in the native compiler.

Count a word once even when it has several uses. [Literal prefixes, nesting and user-defined names](#other-ampersand-forms) are separate. A comment or quoted LLVM string containing an ampersand does not invoke an operation.

Generic parameters attach to `define`, `declare`, `&struct`, `&alias` or `&impl`. Both stages translate `<T: &const>` for slices. Native checking [enforces element access](language.md#types-fields-and-indexing) and supports trait bounds.

## Files and interfaces

| Name | Stages | Example and effect |
|---|---|---|
| `&cfg` | Both | `&cfg(arch = "wasm32") { … }` selects module statements by [target](inputs.md#host-guards). Use `target`, `os`, `arch`, `pointer_width` or bare `test` on a block or one inline include. Native also accepts `define` and `feature`, inequality and guarded body statements. |
| `&test` | Both | In a selected native root, `&test "description" { … }` defines a [private test](language.md#named-test-bodies) with implicit success on fallthrough. Rejection records the test site before cleanup. Ordinary commands and bootstrap skip its balanced body before loading dependencies. |
| `&include` | Both | `&include "types.xlls"` composes a relative file. `&include <lib:types>` uses a [module root](language.md#source-inclusion). |
| `&import` | Both | `&import <stdio.h> { @puts }` selects names from `stdio.h.xlls`. Native code also supports `as io` for namespace access. |
| `&embed` | Both | `&embed "data.bin"` supplies file bytes as a slice. Use `&embed z"data.bin"` for a terminated pointer. |

See [source inclusion](language.md#source-inclusion), [names and exports](bindings.md#names-and-exports) and [embedded bytes](inputs.md#named-bytes).

## Declarations and access

| Name | Stages | Example and effect |
|---|---|---|
| `&macro` | Native | `&macro &stop() { &ret }` declares a [statement macro](language.md#statement-macros). Invoke it with `&stop()` in a void function. |
| `&const` | Both | `&const Limit = 64` defines a literal. Native code also accepts [named bytes](inputs.md#named-bytes) and their lengths. Both stages lower [read-only inputs](compiler/bootstrap.md#read-only-inputs) such as `&const T ~x` and `ptr(&const T)`. Native XLLC checks access and accepts `&const` on arguments to preserving type parameters. |
| `&enum` | Both | `&enum State { Ready, Done }` defines integer members such as `&State::Ready`. Native `%Opcode = &enum i8 { Trap }` gives `&Opcode::Trap` the distinct type `%Opcode`. |
| `&struct` | Both | `%Pair = &struct { left: i32, right: i32 }` declares fields. |
| `&alias` | Both | `%Word = &alias i32` names a type at module scope in both stages and at function scope in the native compiler. `%Slot = &alias(distinct) i32` introduces a module-level integer domain in native code. Bootstrap erases it. `@go = &alias @physical` adds a local and public name for a function. |
| `&trait` | Native | `%Key = &trait { … }` declares required operations. Select one explicitly with `%Key::hash(~slot)`. |
| `&impl` | Native | `&impl %Key for i64 { hash = @custom }` provides a trait implementation. Named receivers can use a unique reachable method when conventional lookup misses. Explicit overrides may delegate read-only `Self` inputs to a domain’s underlying integer. |
| `&ref` | Both | `&ref T ~x` borrows writable storage in a parameter. [`&ref(out) T ~out`](language.md#output-parameters) ends backing guarantees on completion and promises initialization on success. `&ref ~x: T = %p` binds a local reference. [`&ref(invalidate)`](language.md#reference-invalidation) ends backing guarantees on every outcome. `&ref(invalidate = success)` ends them only on success. |

See [constants](language.md#compile-time-constants), [types and fields](language.md#types-fields-and-indexing), [borrowing](language.md#annotation-propagation-and-compatibility) and [traits](language.md#traits-and-constrained-calls).

## Queries and operands

| Name | Stages | Example and effect |
|---|---|---|
| `&sizeof` | Both | `&sizeof(%Pair)` yields the allocation stride in bytes, including padding. |
| `&alignof` | Both | `&alignof(%Pair)` yields the ABI alignment in bytes. |
| `&countof` | Native | `&countof(~array)` yields a fixed element count. For literal or embedded bytes it excludes the added terminator. |
| `&typeof` | Both | `&typeof(%Pair)` substitutes a type. Native code also accepts values such as `&typeof(~x)` without reading them. |
| `&addr` | Both | `&addr(~pair/left)` computes a storage address without loading the final field. Native checks preserve [address origins](language.md#address-origins) through managed SSA captures. |

Python accepts type inputs for layout and closed types for substitution. Native [queries](compiler/queries.md) also accept values without executing them. For a bare `%Name`, all four native queries require a unique match across visible types and in-scope SSA values.

In an address, computing the path can evaluate an index. In a typed operand, evaluating the value can also load storage.

## Structured control and outcomes

| Name | Stages | Example and effect |
|---|---|---|
| `&scope` | Both | `&scope { … }` executes once in the current block and runs local cleanup on exit. |
| `&if` | Both | `&if !%valid { … }` branches on a condition. Both stages can bind a present [optional result](compiler/bootstrap.md#optional-results). |
| `&else` | Both | `&else { … }` handles the remaining path. Use `&else &if %ready { … }` for another test in the same chain. Native typed failures require `&else %err { … }`. |
| `&while` | Both | `&while %more { … }` tests before each iteration. |
| `&break` | Both | Exit the nearest loop. |
| `&continue` | Both | Return to the nearest loop test. |
| `&ret` | Both | `&ret ~result` returns a value or publishes a successful payload. Use `&ret` alone for void, `&ret(failure)` for failure and `&ret(none)` for absence. Native `!(E)T` requires `&ret(failure) code`. |
| `&try` | Both | `&try %ok` propagates a false guard. `~v = &try @read()` propagates failure and binds the successful payload. Optional producers can propagate absence. Typed failures propagate within the same error domain. Native `&try(code)` maps absence or a false guard to a [typed failure](language.md#typed-failure). Native [expectations](language.md#native-try-expectations) select success, failure or absence and can compare a scalar payload. |
| `&defer` | Both | `&defer @close(%fd)` schedules a scope-exit call. `&defer(success)` and `&defer(failure)` filter by outcome in [both stages](compiler/bootstrap.md#conditional-cleanup). |

See [control flow](language.md#structured-control-flow), [fallible and optional results](language.md#fallible-and-optional-producers) and [lexical cleanup](language.md#lexical-cleanup). In particular, a successful false payload differs from a failed call.

## Experimental ownership

The [bootstrap subset](compiler/bootstrap.md#ms4a-local-cleanup) supports explicitly typed, zero-initialized owning locals that can move into fresh locals or [concrete owning results](compiler/bootstrap.md#ms5b-concrete-owning-results). Ordinary lexical cleanup can be used independently.

| Name | Stages | Example and effect |
|---|---|---|
| `&borrowed` | Both | `&borrowed(~r/input/data[])` relates a [borrowed result](language.md#borrowed-results) to storage behind a pointer. Omit `[]` for the field itself. The bare qualifier selects the first parameter. |
| `&owned` | Both | `&owned ~r: %Resource = zeroinitializer` creates an obligation to account for the local. Schedule cleanup explicitly with `&defer ~r.destroy()`. Both stages infer ownership from a concrete owning result and support [external failure sentinels](language.md#external-failure-sentinels) such as `declare &owned(failure = null) ptr @allocate(i64)` with a fresh mutable `&try` binding or a guarded `&if %data = @allocate(%size)`. Native [SSA owners](language.md#local-ssa-owners) also support `&owned %fd: i32 = %valid`. Both accept concrete `&owned T` by value and `&owned &ref T` through caller storage. Native value parameters and success bindings can use `%fd`. Both `&owned(success) i32 %fd` and `&owned(success) %Resource ~r` transfer only on success. |
| `&disown` | Both | After manual cleanup or publication, `&disown ~r` ends responsibility without generating code. `&disown ~r = zeroinitializer` stores first. `&disown %fd` accepts no reset. Python supports this for guarded external handles. |
| `&move` | Both | `~next = &move ~r` transfers a whole owner to a fresh local. Both stages support returning a whole local owner and asserting ownership of a consuming argument. Native also supports mutable reactivation, [conditional replacement](language.md#conditional-replacement) and SSA sources such as `&ret &move %fd`. Native `~r = &move %slot[]` removes a live owner from an [external slot](language.md#external-slot-lifetimes). |

See [owned bindings](language.md#owned-bindings), [transferring arguments](language.md#transferring-arguments) and [external slots](language.md#external-slot-lifetimes).

## Other ampersand forms

| Form | Meaning |
|---|---|
| `&(add i32 %x, 1)`, `&(@read())` | Materialize a nested instruction or call once. There is no keyword between the sigil and the opening parenthesis. |
| `&"hi"`, `&z"hi"`, `&s"hi"` | Both stages default to a slice. Write `s` for an explicit slice or `z` for a terminated pointer. The [same prefixes](compiler/syntax.md#byte-literals-and-files) follow `&embed`, as in `&embed s"file"`. |
| `&stop()`, `&twice() { @tick() }` | User-defined statement macro names can start with either case. The trailing block supplies the final argument. Invocation names do not add built-ins. |
| `&Limit`, `&Buffer.InitialCapacity`, `&State::Ready` | User-defined constants and enum members start with an uppercase letter. A namespace can qualify the entire reference, as in `lexer::&Token::Identifier`. |

## Consistency checks for changes

- Use lowercase for built-ins and an uppercase initial for constants and enum members. A single import can select both a macro and a constant. For example, `&Run()` invokes a macro as a statement and `&Run` supplies a constant as an operand. Check both the declaration and use sites before adding a spelling.
- Prefer an operand in parentheses for a query or explicit conversion to LLVM text. Keep statements readable as a keyword followed by their arguments. In `&defer(failure) @close(%fd)` the parentheses filter the exit, and the following call supplies the action.
- Check whether a change needs a new word at all. Locals use `~n: i32 = 0`, assignment uses `~n = 1`, calls use `@f()` and fields use `%pair/left`. None requires a directive.
- When changing a form, update its row, stage coverage and matching language section. Check the [bootstrap subset](compiler/bootstrap.md) and a native example. Keep retired spellings such as `&in`, `&unpack`, `&link` and `&~x` out of the active count.
