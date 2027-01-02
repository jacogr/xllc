<!--
Copyright (c) 2026, 2027 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# XLLC cheat sheet

| I need to… | Jump to |
|---|---|
| Read a function | [Names](#names) · [Math](#math) · [Loops](#loops) |
| Work with data | [Records](#records) · [Arrays](#arrays) · [Pointers](#pointers) |
| Handle an outcome | [Options](#options) · [Errors](#errors) · [Cleanup](#cleanup) |
| Reuse code | [Generics](#generics) · [Slices](#slices) · [Receivers and traits](#receivers-and-traits) · [Macros](#macros) |
| Call libc | [Imports](#imports) · [Ownership](#ownership) |

Paste any example through **Macros** into `demo.xlls`, or put them all in one file.
Run `xllc test demo.xlls`. In a [test](docs/language.md#named-test-bodies),
`&try` checks a condition and reaching the closing brace means success.

## Names

Read `define i32 @score(i32 %points)` as “take one 32-bit integer and return a 32-bit integer.”

```llvm
&const Bonus = 2

define i32 @score(i32 %points) {
    ~total: i32 = %points
    ~total = add i32 ~total, &Bonus
    &ret ~total
}

&test "add the bonus" {
    %result = @score(40)
    &try icmp eq i32 %result, 42
}
```

| Read | As |
|---|---|
| `@score` | Function name here. Globals also use `@` |
| `%points`, `%result` | Value assigned once (SSA) |
| `%Point` in a type position | Named type |
| `~total` | Mutable storage. Read it or assign to it |
| `&Bonus`, `&ret` | Named constant or XLLC operation |
| `; comment` | Ignore the rest of the line |

```sh
xllc check demo.xlls
xllc expand demo.xlls                  # See the LLVM IR
xllc inspect demo.xlls --symbol @score
xllc inspect demo.xlls --refs '*' --tests
```

## Math

```llvm
&test "double, then add" {
    %answer = add i32 &(mul i32 20, 2), 2
    &try icmp eq i32 %answer, 42
}
```

`&(...)` evaluates a nested instruction once. [Integer types](docs/language.md#declarations-and-values)
give the width in bits. The instruction chooses signed or unsigned arithmetic.

| Intent | LLVM spelling |
|---|---|
| Add, subtract, multiply | `add`, `sub`, `mul` |
| Divide, remainder | `sdiv`, `srem` or `udiv`, `urem` |
| Equal, unequal | `icmp eq`, `icmp ne` |
| Less than, at most | `icmp slt`, `icmp sle` or `icmp ult`, `icmp ule` |
| Widen a byte | `zext i8 %x to i32` or `sext i8 %x to i32` |
| Choose by an `i1` condition | `select i1 %ok, i32 42, i32 0` |

## Loops

```llvm
define i32 @sum(i32 %n) {
    ~total: i32 = 0
    ~i: i32 = %n
    &while icmp sgt i32 ~i, 0 {
        ~total = add i32 ~total, ~i
        ~i = sub i32 ~i, 1
    }
    &ret ~total
}

&test "include the upper bound" {
    &try icmp eq i32 &(@sum(3)), 6
}
```

[`&continue`](docs/language.md#structured-control-flow) jumps to the loop test. `&break` leaves the loop.

## Records

```llvm
%Point = &struct { x: i32, y: i32 }

&test "move right" {
    ~p: %Point = zeroinitializer { x = 40 }
    ~p/x = add i32 ~p/x, 2
    &try icmp eq i32 ~p/x, 42
    &try icmp eq i32 ~p/y, 0
}
```

[`zeroinitializer`](docs/language.md#trailing-field-assignments) clears the whole record before the field writes.
`~p: %Point { x = 40 }` leaves `y` uninitialized.

## Arrays

```llvm
&test "count elements, then read the last" {
    ~values: [3 x i32] = zeroinitializer
    ~values[2] = 42
    %last = sub i64 &countof(~values), 1
    &try icmp eq i32 ~values[%last], 42
}
```

[`&countof`](docs/builtins.md#queries-and-operands) counts elements. `&sizeof` measures bytes, including padding.
`&alignof` gives alignment in bytes.

## Pointers

```llvm
define void @bump(&ref i32 ~n) {
    ~n = add i32 ~n, 1
    &ret
}

define i32 @read(ptr(&const i32) %p) {
    &ret %p[]
}

&test "borrow the same storage" {
    ~n: i32 = 41
    @bump(~n)
    %value = @read(&addr(~n))
    &try icmp eq i32 %value, 42
}
```

| [Parameter](docs/language.md#annotation-propagation-and-compatibility) | Caller passes | Callee uses |
|---|---|---|
| `i32 %x` | A value | `%x` |
| `&const i32 ~x` | Storage to read | `~x` |
| `&ref i32 ~x` | Storage to update | `~x = 42` |
| `ptr(i32) %p` | A pointer | `%p[]` |

## Options

```llvm
define ?i32 @half(i32 %n) {
    %odd = and i32 %n, 1
    &if icmp ne i32 %odd, 0 { &ret(none) }
    &ret sdiv i32 %n, 2
}

&test "zero is present" {
    &if %value = @half(0) {
        &try icmp eq i32 %value, 0
    } &else {
        &try false
    }
    &try(none) @half(3)
}
```

A [present value](docs/language.md#binding-a-local-outcome) can be zero or false. Only absence takes the `&else` branch here.

## Errors

```llvm
%MathError = &enum i8 { Zero }

define !(%MathError)i32 @divide(i32 %n, i32 %d) {
    &try(&MathError::Zero) icmp ne i32 %d, 0
    &ret sdiv i32 %n, %d
}

&test "divide by zero" {
    &try(failure = &MathError::Zero) @divide(42, 0)
}
```

| [Result](docs/language.md#fallible-and-optional-producers) | Return a value | Reject |
|---|---|---|
| `?T` | `&ret %x` | `&ret(none)` |
| `!T` | `&ret %x` | `&ret(failure)` |
| `!(%Error)T` | `&ret %x` | `&ret(failure) &Error::Code` |

`%x = &try @read_value()` unwraps success and propagates a compatible failure.
`&try(failure)` expects the call to fail.

See [typed failures](docs/language.md#typed-failure) and [test expectations](docs/language.md#native-try-expectations).

## Cleanup

```llvm
define void @clear(&ref i32 ~n) {
    ~n = 0
    &ret
}

&test "clean up at scope exit" {
    ~n: i32 = 42
    &scope {
        &defer @clear(~n)
        &try icmp eq i32 ~n, 42
    }
    &try icmp eq i32 ~n, 0
}
```

[Deferred calls](docs/language.md#lexical-cleanup) run in reverse order.
Use `&defer(failure)` for rollback or `&defer(success)` for success only.

## Generics

```llvm
define<T> i64 @stride(&const T ~value) {
    &ret &sizeof(T)
}

&test "infer T from storage" {
    ~word: i32 = 42
    &try icmp eq i64 &(@stride(~word)), 4
}
```

Here `T` becomes `i32`. [Generic parameters](docs/language.md#functions-and-direct-calls) use single letters from `A` to `Z`.

## Slices

```llvm
%Slice = &struct<T> {
    data: ptr(T),
    len: i64
}

&test "borrow an array" {
    ~data: [3 x i8] = zeroinitializer
    ~data[1] = 42

    ~view: %Slice(i8) {
        data = &addr(~data[0]),
        len = &countof(~data),
    }

    &try icmp eq i64 ~view/len, 3
    &try icmp eq i8 ~view/data[1], 42
}
```

The slice stores a pointer and an element count. It borrows the array without
copying its elements. Keep the array alive while using the view.

## Receivers and traits

```llvm
%Box = &struct { value: i32 }
%Read = &trait { i32 @read(&const Self) }

define i32 @box.read(&const %Box ~box) {
    &ret ~box/value
}

&impl %Read for %Box { read = @box.read }

define<T: %Read> i32 @unbox(&const T ~item) {
    &ret ~item.read()
}

&test "three ways to read" {
    ~box: %Box { value = 42 }
    &try icmp eq i32 &(~box.read()), 42
    &try icmp eq i32 &(%Read::read(~box)), 42
    &try icmp eq i32 &(@unbox(~box)), 42
}
```

For a concrete `~box`, `~box.read()` looks for `@box.read` first.
`%Read::read(~box)` names the [trait](docs/language.md#traits-and-constrained-calls) explicitly.
Inside `@unbox`, the bound `T: %Read` supplies the method.

## Macros

```llvm
&macro &twice($body) {
    $body
    $body
}

&test "expand the block twice" {
    ~n: i32 = 0
    &twice() { ~n = add i32 ~n, 1 }
    &try icmp eq i32 ~n, 2
}
```

[Statement macros](docs/language.md#statement-macros) substitute source. Here the block runs twice.

## Imports

Run the last two examples from a [checkout with submodules](docs/getting-started.md).
Its [xllc.jsonc](xllc.jsonc) supplies the import roots. Save each example separately.

**hello.xlls** uses the [libc bindings](docs/bindings.md).

```llvm
&import <stdio.h> { @puts }

define i32 @main() {
    @puts(&z"Hello, XLLC!")
    &ret 0
}
```

```sh
xllc build hello.xlls -o hello
./hello
```

| Intent | Spelling |
|---|---|
| Select a name | `&import "math.xlls" { @sum }` |
| Qualify a call | `&import "math.xlls" as m` then `m::@sum(3)` |
| Share internal helpers | `&include "helpers.xlls"` |
| Pass a byte slice or a terminated pointer | `&"hello"` or `&z"hello"` |
| Compile only for a target | `&cfg(arch = "aarch64") { … }` |
| Enable with `-Dtrace` | `&cfg(define = "trace") { … }` |

See [module roots](docs/bindings.md#logical-binding-keys) and [conditional compilation](docs/inputs.md#host-guards).

## Ownership

**alloc.xlls** · `xllc test alloc.xlls`

```llvm
&import <stdlib.h> { @malloc, @free }

&test "release on every exit after acquisition" {
    &if %data = @malloc(16) {
        &defer @free(%data)
        store i8 42, ptr %data
        %n = load i8, ptr %data
        &try icmp eq i8 %n, 42
    } &else {
        &try false
    }
}
```

The [owning result](docs/language.md#external-failure-sentinels) of `@malloc` makes
`%data` an owner only on success. `&defer` schedules the call to `@free`.
XLLC checks the obligation. It never inserts a cleanup call on its own.

See [xllc-lib](https://github.com/jacogr/xllc-lib) for reusable slices, collections, readers, writers and hashing.

[All built-ins](docs/builtins.md) · [Worked examples](docs/examples.md) · [Explicit memory management](docs/explicit-memory.md) · [Language specification](docs/language.md)
