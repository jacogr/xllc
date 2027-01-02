<!--
Copyright (c) 2026, 2027 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Built-in `&` identifiers

Look up one of the 31 named operations by role. For complete, runnable
examples, see the [XLLC cheat sheet](../CHEATSHEET.md).

[Files](#files-and-interfaces) · [Declarations](#declarations-and-access) · [Queries](#queries-and-operands) · [Control](#structured-control-and-outcomes) · [Ownership](#experimental-ownership) · [Other forms](#other-ampersand-forms)

## Files and interfaces

| Name | Example and effect |
|---|---|
| `&cfg` | `&cfg(arch = "wasm32") { … }` selects [target-specific code](inputs.md#host-guards). Also accepts `target`, `os`, `pointer_width`, `define`, `feature` and bare `test`. |
| `&test` | `&test "description" { … }` defines a [test](language.md#named-test-bodies) in the selected root. Reaching the end passes. |
| `&include` | `&include "types.xlls"` composes a relative file. `&include <lib:types>` uses a [module root](language.md#source-inclusion). |
| `&import` | `&import <stdio.h> { @puts }` selects names from `stdio.h.xlls`. Use `&import <stdio.h> as io` for namespace access. |
| `&embed` | `&embed "data.bin"` supplies file bytes as a slice. Use `&embed z"data.bin"` for a terminated pointer. |

See [source inclusion](language.md#source-inclusion), [names and exports](bindings.md#names-and-exports) and [embedded bytes](inputs.md#named-bytes).

## Declarations and access

| Name | Example and effect |
|---|---|
| `&macro` | `&macro &stop() { &ret }` declares a [statement macro](language.md#statement-macros). Invoke it with `&stop()` in a void function. |
| `&const` | `&const Limit = 64` defines a literal. See also [named bytes](inputs.md#named-bytes). Use `&const T ~x` or `ptr(&const T)` for read-only access and `<T: &const>` to preserve element access. |
| `&enum` | `&enum State { Ready, Done }` defines integer members such as `&State::Ready`. `%Opcode = &enum i8 { Trap }` gives `&Opcode::Trap` the distinct type `%Opcode`. |
| `&struct` | `%Pair = &struct { left: i32, right: i32 }` declares fields. |
| `&alias` | `%Word = &alias i32` names a type. `%Slot = &alias(distinct) i32` creates an integer domain. `@go = &alias @physical` adds a local and public function name. |
| `&trait` | `%Key = &trait { … }` declares required operations. Select one explicitly with `%Key::hash(~slot)`. |
| `&impl` | `&impl %Key for i64 { hash = @custom }` provides a trait implementation. Named receivers can use a unique reachable method when conventional lookup misses. Explicit overrides may delegate read-only `Self` inputs to a domain’s underlying integer. |
| `&ref` | `&ref T ~x` borrows writable storage in a parameter. [`&ref(out) T ~out`](language.md#output-parameters) ends backing guarantees on completion and promises initialization on success. `&ref ~x: T = %p` binds a local reference. [`&ref(invalidate)`](language.md#reference-invalidation) ends backing guarantees on every outcome. `&ref(invalidate = success)` ends them only on success. |

See [constants](language.md#compile-time-constants), [types and fields](language.md#types-fields-and-indexing), [borrowing](language.md#annotation-propagation-and-compatibility) and [traits](language.md#traits-and-constrained-calls).

Generic parameters attach to `define`, `declare`, `&struct`, `&alias` or `&impl`. See [generics and receivers](../CHEATSHEET.md#generics).

## Queries and operands

| Name | Example and effect |
|---|---|
| `&sizeof` | `&sizeof(%Pair)` yields the allocation stride in bytes, including padding. |
| `&alignof` | `&alignof(%Pair)` yields the ABI alignment in bytes. |
| `&countof` | `&countof(~array)` yields a fixed element count. For literal or embedded bytes it excludes the added terminator. |
| `&typeof` | `&typeof(%Pair)` substitutes a type. Also accepts values such as `&typeof(~x)` without reading them. |
| `&addr` | `&addr(~pair/left)` computes a storage address without loading the final field. Access checks preserve [address origins](language.md#address-origins) through managed SSA captures. |

Layout, count and type queries do not evaluate their operands. A bare `%Name` must resolve uniquely across visible types and in-scope SSA values.

In an address, computing the path can evaluate an index. In a typed operand, evaluating the value can also load storage.

## Structured control and outcomes

| Name | Example and effect |
|---|---|
| `&scope` | `&scope { … }` executes once in the current block and runs local cleanup on exit. |
| `&if` | `&if !%valid { … }` branches. `&if %x = @read() { … }` binds a present [optional result](language.md#fallible-and-optional-producers). |
| `&else` | `&else { … }` handles the remaining path. Use `&else &if %ready { … }` for another test in the same chain. Typed failures require `&else %err { … }`. |
| `&while` | `&while %more { … }` tests before each iteration. |
| `&break` | Exit the nearest loop. |
| `&continue` | Return to the nearest loop test. |
| `&ret` | `&ret ~result` returns a value or publishes a successful payload. Use `&ret` alone for void, `&ret(failure)` for failure and `&ret(none)` for absence. `!(E)T` requires `&ret(failure) code`. |
| `&try` | `&try %ok` propagates a false guard. `~v = &try @read()` propagates failure and binds the successful payload. Optional producers can propagate absence. Typed failures propagate within the same error domain. `&try(code)` maps absence or a false guard to a [typed failure](language.md#typed-failure). [Expectations](language.md#native-try-expectations) select success, failure or absence and can compare a scalar payload. |
| `&defer` | `&defer @close(%fd)` schedules a scope-exit call. `&defer(success)` and `&defer(failure)` filter by outcome. |

See [control flow](language.md#structured-control-flow), [fallible and optional results](language.md#fallible-and-optional-producers) and [lexical cleanup](language.md#lexical-cleanup). In particular, a successful false payload differs from a failed call.

## Experimental ownership

Schedule cleanup explicitly, for example with `&defer ~r.destroy()`. Ownership tracking never inserts a destructor.

| Name | Example and effect |
|---|---|
| `&borrowed` | `&borrowed(~r/input/data[])` relates a [borrowed result](language.md#borrowed-results) to storage behind a pointer. Omit `[]` for the field itself. The bare qualifier selects the first parameter. |
| `&owned` | `&owned ~r: %Resource = zeroinitializer` tracks responsibility. An [owning result](language.md#external-failure-sentinels) can infer it. `&owned T` consumes a value, `&owned &ref T` consumes through caller storage and `&owned(success)` transfers only on success. |
| `&disown` | After manual cleanup or publication, `&disown ~r` ends responsibility without generating code. `&disown ~r = zeroinitializer` stores first. `&disown %fd` accepts no reset. |
| `&move` | `~next = &move ~r` transfers an owner. Use `&ret &move %fd` to return one or `~r = &move %slot[]` to take one from an [external slot](language.md#external-slot-lifetimes). |

See [owned bindings](language.md#owned-bindings), [transferring arguments](language.md#transferring-arguments) and [external slots](language.md#external-slot-lifetimes).

## Other ampersand forms

| Form | Meaning |
|---|---|
| `&(add i32 %x, 1)`, `&(@read())` | Materialize a nested instruction or call once. There is no keyword between the sigil and the opening parenthesis. |
| `&"hi"`, `&z"hi"`, `&s"hi"` | The default is a slice. Write `s` for an explicit slice or `z` for a terminated pointer. The [same prefixes](compiler/syntax.md#byte-literals-and-files) follow `&embed`, as in `&embed s"file"`. |
| `&stop()`, `&twice() { @tick() }` | User-defined statement macro names can start with either case. The trailing block supplies the final argument. Invocation names do not add built-ins. |
| `&Limit`, `&Buffer.InitialCapacity`, `&State::Ready` | User-defined constants and enum members start with an uppercase letter. A namespace can qualify the entire reference, as in `lexer::&Token::Identifier`. |
