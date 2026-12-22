<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Getting started with xllc

[Build the compiler](#build-the-compiler) · [Stage an installation](#stage-an-installation) · [Run a program](#run-a-program)

The [README loop](../README.md#a-loop-in-xllc) imports `@printf` from the compiler’s embedded bindings. Here you’ll use the same bindings to print the length of a string from a separate project.

## Build the compiler

Start in the root of a clean Git checkout. You need Git, GNU Make, Python 3 and a matching pair of `llvm-as` and `clang`. CI covers Linux with glibc on x86-64 and arm64, and macOS on Apple silicon.

Choose the setup for your host. Keep the same shell open for the rest of the guide.

On Linux, point `LLVM_BIN` at your LLVM installation. This example uses LLVM 21.

```sh
export LLVM_BIN=/usr/lib/llvm-21/bin
```

On macOS, use Homebrew LLVM and the SDK from your active developer tools.

```sh
export LLVM_BIN="$(brew --prefix llvm)/bin"
export SDKROOT="$(xcrun --show-sdk-path)"
```

Check both tools, then build. The [Python bootstrap](bootstrap.md) gets you started without a previous copy of xllc.

```sh
"$LLVM_BIN/llvm-as" --version
"$LLVM_BIN/clang" --version
make build
build/xllc --version
```

## Stage an installation

Install under `build/stage` so you can try the compiler without writing to the system's `/opt` directory.

```sh
make install DESTDIR="$PWD/build/stage" PREFIX=/opt/xllc
export PATH="$PWD/build/stage/opt/xllc/bin:$PATH"
unset XLLC_BINDINGS_DIR
command -v xllc
```

The path should end in `build/stage/opt/xllc/bin/xllc`. With `XLLC_BINDINGS_DIR` unset, xllc uses its embedded bindings, so you can move the executable on its own. To use the staged files instead, set `XLLC_BINDINGS_DIR` to the absolute path of the installed `share/xllc/bindings` directory. This [override](bindings.md#installation-and-lookup) replaces the entire embedded set.

## Run a program

Create a fresh directory outside the checkout.

```sh
work=$(mktemp -d)
cd "$work"
```

Save this as `length.xlls`.

```llvm
&import <string.h> as text
&import <stdio.h> as io

; Print the byte length of the string.
define i32 @main() {
    %length = text::@strlen(&"hello")
    call i32 (ptr, ...) io::@printf(ptr &"%zu\0A", i64 %length)
    ret i32 0
}
```

`text` and `io` are local names for the imported declarations. The C library supplies both functions. `strlen` counts the five bytes in `hello` and leaves out the terminating zero.

```sh
xllc check length.xlls
xllc build length.xlls
./length
# 5
```

Run `xllc expand length.xlls` to see the LLVM declarations and calls to `@strlen` and `@printf` without the local names.

## Read further

- [Installed libc bindings](bindings.md#installed-libc-bindings) lists the available functions and explains lookup.
- [Worked examples](examples.md) show more programs alongside their LLVM IR.
- [Command reference](tooling.md) covers inspection, diagnostics and output formats.
