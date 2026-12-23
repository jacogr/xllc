<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Built-in `&` identifiers

XLLC has **38 named operations**. The first column lists each spelling once. The native compiler recognizes all of them. The [Python bootstrap](bootstrap.md) recognizes 26 in a smaller set of contexts. **Both** identifies a shared spelling. Python may support only some of the examples. **Native** means Stage 2 only.

Count a word once even when it has several uses. [Literal prefixes, nesting and user-defined names](#other-ampersand-forms) are separate. A comment or quoted LLVM string containing an ampersand does not invoke an operation.

## Files and interfaces

| Name | Stages | Example and effect |
|---|---|---|
| `&binding` | Both | `&binding c <stdio.h>` identifies a catalogue on its first meaningful line. See the [registration plan](bindings-plan.md#user-binding-registration) for changes to lookup. |
| `&cfg` | Both | `&cfg(os = "linux") { … }` selects module statements by host. A single include can follow the guard directly. |
| `&include` | Both | `&include "types.xlls"` composes a source relative to its requester. |
| `&import` | Both | `&import <stdio.h> { @puts }` selects names. Native code also supports `as io` for namespace access. |
| `&export` | Both | `&export @foo_create as @create` changes the public spelling and preserves the physical symbol. |
| `&embed` | Both | `&embed "data.bin"` supplies file bytes as a slice. Use `&embed z"data.bin"` for a terminated pointer. |

See [source inclusion](language.md#source-inclusion), [names and exports](bindings.md#names-and-exports) and [embedded bytes](inputs.md#named-bytes).

## Declarations and access

| Name | Stages | Example and effect |
|---|---|---|
| `&const` | Both | `&const Limit = 64` defines a literal. Native code also uses `&const T ~x` for a read-only borrow and `ptr(&const T)` for a protected pointee. |
| `&enum` | Both | `&enum State { Ready, Done }` defines integer members such as `&State::Ready`. |
| `&struct` | Both | `%Pair = &struct { left: i32, right: i32 }` declares fields. |
| `&type` | Both | `&type(%Pair)` inserts an LLVM type spelling. |
| `&alias` | Both | `%Word = &alias i32` names a type at module scope in both stages and at function scope in the native compiler. |
| `&generic` | Both | `&generic T, U` introduces type parameters for the following declaration. Native bounds can name traits. |
| `&trait` | Native | `%Key = &trait { … }` declares required operations. |
| `&impl` | Native | `&impl %Key for i64 { hash = @custom }` provides a trait implementation. |
| `&ref` | Both | `&ref T ~x` borrows writable storage in a parameter. `&ref ~x: T = %p` binds a local reference. |

See [constants](language.md#compile-time-constants), [types and fields](language.md#types-fields-and-indexing), [borrowing](language.md#annotation-propagation-and-compatibility) and [traits](language.md#traits-and-constrained-calls).

## Queries and operands

| Name | Stages | Example and effect |
|---|---|---|
| `&sizeof` | Both | `&sizeof(%Pair)` yields the allocation stride in bytes, including padding. |
| `&alignof` | Both | `&alignof(%Pair)` yields the ABI alignment in bytes. |
| `&len` | Native | `&len(~array)` yields a fixed element count. For literal or embedded bytes it excludes the added terminator. |
| `&typeof` | Native | `&typeof(~x)` resolves the source type without reading the value. |
| `&operand` | Native | `&operand(~x)` evaluates once and emits the LLVM type and operand together. |
| `&addr` | Both | `&addr(~pair/left)` computes a storage address without loading the final field. |

[Queries](queries.md) do not execute their operands. In an address, computing the path can evaluate an index. In a typed operand, evaluating the value can also load storage. Use `&type(T)` when the input is a type and `&typeof(value)` when the input is a value.

## Structured control and outcomes

| Name | Stages | Example and effect |
|---|---|---|
| `&if` | Both | `&if !%valid { … }` branches on a condition. Native code can also bind an outcome. |
| `&elif` | Both | `&elif %ready { … }` tests another condition in the same chain. |
| `&else` | Both | `&else { … }` handles the remaining path. |
| `&while` | Both | `&while %more { … }` tests before each iteration. |
| `&break` | Both | Exit the nearest loop. |
| `&continue` | Both | Return to the nearest loop test. |
| `&ret` | Both | `&ret ~result` returns a value or publishes a successful payload. Use `&ret` alone for void. |
| `&try` | Both | `&try %ok` propagates a false guard. `~v = &try @read()` propagates failure and binds the successful payload. |
| `&fail` | Both | Return failure from a fallible producer. |
| `&none` | Native | Return absence from an optional producer. |
| `&defer` | Both | `&defer @close(%fd)` schedules a scope-exit call. `&defer(success)` and `&defer(failure)` filter by outcome. |

See [control flow](language.md#structured-control-flow), [fallible and optional results](language.md#fallible-and-optional-producers) and [lexical cleanup](language.md#lexical-cleanup). In particular, a successful false payload differs from a failed call.

## Experimental ownership

These six native operations belong to the [ownership validation effort](native-plan.md#ownership-validation). Ordinary lexical cleanup can be used independently.

| Name | Stages | Example and effect |
|---|---|---|
| `&builtin` | Native | `&builtin destroy` registers the destruction role on a callable or trait method. |
| `&own` | Native | `&own %Resource ~r` transfers ownership at function entry. Also marks owning locals and results. |
| `&take` | Native | `&take %Resource ~r` transfers ownership on success. |
| `&move` | Native | `&move ~r` transfers a whole owner according to the receiving contract. |
| `&init` | Native | `&init %slot[] = &move ~r` starts a lifetime in external storage. |
| `&extract` | Native | `~r = &extract %slot[]` removes the live owner from external storage. |

See [owned bindings](language.md#owned-bindings), [transferring arguments](language.md#transferring-arguments) and [external slots](language.md#external-slot-lifetimes).

## Other ampersand forms

| Form | Meaning |
|---|---|
| `&(add i32 %x, 1)`, `&(@read())` | Materialize a nested instruction or call once. There is no keyword between the sigil and the opening parenthesis. |
| `&"hi"`, `&z"hi"`, `&s"hi"` | Inline bytes default to a terminated pointer. The attached prefixes select a terminated pointer or a slice. File bytes default to a slice, so write `&embed s"file"` or `&embed z"file"` to make the representation explicit. |
| `&Limit`, `&Buffer.InitialCapacity`, `&State::Ready` | User-defined constants and enum members start with an uppercase letter. A namespace can qualify the entire reference, as in `lexer::&Token::Identifier`. |

## Consistency checks for changes

- Keep lowercase words for built-ins and uppercase starts for user substitutions. Check both the declaration and use sites before adding a spelling.
- Prefer an operand in parentheses for a query or explicit conversion to LLVM text. Keep statements readable as a keyword followed by their arguments. In `&defer(failure) @close(%fd)` the parentheses filter the exit, and the following call supplies the action.
- Check whether a change needs a new word at all. Locals use `~n: i32 = 0`, assignment uses `~n = 1`, calls use `@f()` and fields use `%pair/left`. None requires a directive.
- When changing a form, update its row, stage coverage and matching language section. Check the [bootstrap subset](bootstrap.md) and a native example. Keep retired spellings such as `&in`, `&unpack`, `&link` and `&~x` out of the active count.
