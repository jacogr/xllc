<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# From LLVM IR to XLLC

[Documentation](README.md) · [Quick reference](#quick-reference) · [Calling C](#calling-c)

Use the [getting started guide](getting-started.md) to put `xllc` and the matching LLVM tools on your path. Work in a fresh directory. This example keeps the entry point in LLVM and changes a single helper.

## Start with LLVM IR

Save this as `answer.ll`.

```llvm
; Add two to the input.
define i32 @answer(i32 %n) {
entry:
    %slot = alloca i32
    store i32 %n, ptr %slot
    %old = load i32, ptr %slot
    %next = add i32 %old, 2
    store i32 %next, ptr %slot
    %result = load i32, ptr %slot
    ret i32 %result
}

; Return the result as the process exit status.
define i32 @main() {
    %result = call i32 @answer(i32 40)
    ret i32 %result
}
```

Check the original and compare its expansion byte for byte.

```sh
xllc check answer.ll
xllc expand answer.ll -o plain.ll
cmp answer.ll plain.ll
cp answer.ll answer.xlls
```

## Replace one function

In `answer.xlls`, replace only the definition of `@answer`. Leave `@main` unchanged.

```llvm
; Keep the arithmetic in LLVM and give the mutable slot a name.
define i32 @answer(i32 %n) {
entry:
    ~value: i32 = %n
    ~value = add i32 ~value, 2
    &ret ~value
}
```

The `add i32` still specifies the operation and its width. Reading `~value` supplies a load. Assigning to it stores the result. The ordinary LLVM call in `@main` still sees the same signature.

```sh
xllc check answer.xlls
xllc expand answer.xlls -o expanded.ll
xllc inspect answer.xlls --refs @answer
xllc build answer.xlls -O2 -o answer
./answer
echo "$?"
```

The program prints nothing and exits with **42**. Run the last two lines in a shell that continues after a nonzero exit. Look in `expanded.ll` for the slot, loads and stores. To examine optimized host IR, run `xllc build answer.xlls -O2 -o optimized.ll`. For an existing LLVM pipeline, feed `expanded.ll` to your own assembler.

## Quick reference

See [all built-in `&` identifiers](builtins.md) for a complete list by role and compiler stage.

| Intent | Spelling | Details |
|---|---|---|
| Keep an SSA value or declare a mutable local | `%n`, `~n: i32 = 0` | [Declarations and values](language.md#declarations-and-values) |
| Use a constant or enum member | `&Buffer.InitialCapacity`, `&Exit::Success` | [Compile-time constants](language.md#compile-time-constants) |
| Access a field, element or pointee | `~buf/len`, `~buf/data[~i]`, `%p[]` | [Fields and indexing](language.md#types-fields-and-indexing) |
| Borrow or take an address | `&ref i32 ~n`, `&const i32 ~n`, `&addr(~n)` | [Pointer compatibility](language.md#annotation-propagation-and-compatibility) |
| Call a function or receiver | `@answer(40)`, `~buf.append(%ch)` | [Calls](language.md#functions-and-direct-calls) |
| Test, loop or leave a loop | `&if !%valid`, `&while %more`, `&break`, `&continue` | [Control flow](language.md#structured-control-flow) |
| Propagate failure or schedule cleanup | `&try @write()`, `&defer @close(%fd)` | [Propagation](language.md#boolean-propagation) and [cleanup](language.md#lexical-cleanup) |
| Pass bytes | `&z"hello"` for a terminated pointer, `&s"hello"` for a slice | [Strings](language.md#strings-and-characters) |
| Compose a module or select names | `&include "types.xlls"`, `&import "io.xlls" { @write }` | [Visibility](compiler/modules.md#visibility-of-spellings) |

The examples in the table are fragments. For complete loops and aggregate accesses see [worked examples](examples.md). Keep native SSA names and use explicit LLVM where an extension would insert instructions at an invalid position, such as a [phi input](language.md#native-llvm-compatibility).

## Calling C

From the checkout, run `xllc inspect --bindings -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}"` to list registered headers and `xllc inspect --bindings stdio.h -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}" --source` to read the declarations. Pass the same `-I "${BINDINGS_DIR:-vendor/ll-libc/bindings}"` when compiling. Select just the names your file uses. The host linker supplies the implementation.

```llvm
&import <stdio.h> { @printf }

; Supply the promoted C argument explicitly for the variadic call.
define i32 @main() {
    call i32 (ptr, ...) @printf(ptr &z"%d\0A", i32 42)
    ret i32 0
}
```

- **Pointers.** `ptr(T)` gives the front end element information and lowers to LLVM `ptr`. The caller must supply valid storage with suitable lifetime and alignment. Keep opaque handles behind pointers.
- **Calls.** Use native LLVM for variadic calls, calling conventions and ABI attributes that shorthand cannot express. A typed callback describes the function actually invoked. For generic implementations, use a [concrete wrapper](language.md#generic-callback-aliases).
- **Layout.** `&sizeof` includes ABI padding. Raw expansion can leave layout symbolic. Use the [host-aware build path](driver.md#output-and-tool-selection) for optimization. Running a layout-dependent pass on targetless IR can fold a different stride.
- **Linking.** Supply objects and libraries in dependency order. See [using a library](bindings.md#using-a-library) for declarations, local names and `-L` or `-l` options.

## Feature status

| Scope | What to rely on |
|---|---|
| Native compiler | The [language reference](language.md) covers ordinary LLVM, storage, structured control flow, calls, generics, traits, imports and explicit lexical cleanup. Use [check](tooling.md#native-verification) for LLVM verification. |
| Compiler sources | Follow the smaller [Python bootstrap contract](compiler/bootstrap.md). Ordinary direct and receiver defers run during bootstrapping. |
| Experimental | Checked transfers and explicit destruction remain under [validation](compiler/native-plan.md#ownership-validation). Use explicit cleanup in new code. Read-only access through one path gives no general lifetime guarantee. |
| Planned | [Delivery plans](compiler/README.md#plans-and-pilot-reports) record proposed changes. Check the installed compiler's `--help` for its available commands. |
