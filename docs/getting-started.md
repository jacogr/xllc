<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Getting started with xllc

[Build the compiler](#build-the-compiler) · [Stage an installation](#stage-an-installation) · [Run a program](#run-a-program)

The [README loop](../README.md#a-loop-in-xllc) imports `@printf` from the checkout’s libc bindings. Here you’ll use the same bindings to print the length of a string from a separate project.

## Hosts and tools

The [CI workflow](../.github/workflows/ci.yml) uses these toolchains on master. Check the [accepted Clang versions](tooling.md#clang-ir-verification) before selecting a toolchain.

| Host | Active CI jobs | Host requirements for linking |
|---|---|---|
| Linux x86-64 | Build and Test with LLVM 21, additional Test with LLVM 23 | glibc development files and system linker |
| Linux arm64 | Build and Test with LLVM 21 | glibc development files and system linker |
| macOS Apple silicon | Build and Test with Homebrew LLVM 22 | Active developer tools and macOS SDK |

Master pushes run the full test matrix. Pull requests run only `Build / Verify`.

This example uses the checkout’s [libc declarations](bindings.md#installed-libc-bindings). Inspection and expansion warm the [feature cache](driver.md#target-feature-cache) and can run without Clang for this example. The Python bootstrap and [native verification](tooling.md#native-verification) require [Clang 21+ or a verified Apple build](tooling.md#clang-ir-verification). All native builds use Clang directly. Executables add a separate link invocation. To use a packaged executable, see [native archives](distribution.md).

## Build the compiler

Use `git clone --recurse-submodules https://github.com/jacogr/xllc.git` and `cd xllc`. In an existing checkout, run `git submodule update --init --recursive` to restore both pinned dependencies. A [separate catalogue](tooling.md#source-bootstrap) can replace the libc bindings. You need Git, GNU Make, Python 3 and a supported Clang. The [test suite](tooling.md#tool-requirements) uses additional LLVM tools.

Choose the setup for your host. Keep the same shell open for the rest of the guide.

On Linux, point `LLVM_BIN` at your LLVM installation. This example uses LLVM 21.

```sh
export LLVM_BIN=/usr/lib/llvm-21/bin
```

On macOS, use Homebrew LLVM and the SDK from your active developer tools.

```sh
export LLVM_BIN="$(brew --prefix llvm@22)/bin"
export SDKROOT="$(xcrun --show-sdk-path)"
```

Check the Clang version, then build. To use an external catalogue, export its absolute path as `BINDINGS_DIR` before running these commands. Set `LIB_DIR` to use a separate xllc-lib `lib` directory. The [Python bootstrap](compiler/bootstrap.md) gets you started without a previous copy of xllc.

```sh
"$LLVM_BIN/clang" --version
export BINDINGS_DIR="${BINDINGS_DIR:-$PWD/vendor/xllc-bindings/bindings/libc}"
make build
build/xllc --version
```

## Stage an installation

Install under `build/stage` so you can try the compiler without writing to the system's `/opt` directory.

```sh
make install DESTDIR="$PWD/build/stage" PREFIX=/opt/xllc
export PATH="$PWD/build/stage/opt/xllc/bin:$PATH"
command -v xllc
```

The path should end in `build/stage/opt/xllc/bin/xllc`. Keep the absolute path to the bindings when you change directories. The executable can move independently. The [checkout configuration](tooling.md#compiler-checkout) stays in the source tree. Use explicit roots for the standalone example below.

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
    %length = text::@strlen(&z"hello")
    call i32 (ptr, ...) io::@printf(ptr &z"%zu\0A", i64 %length)
    ret i32 0
}
```

`text` and `io` are local names for the imported declarations. The C library supplies both functions. `strlen` counts the five bytes in `hello` and leaves out the terminating zero.

```sh
xllc check length.xlls --no-config -I "$BINDINGS_DIR"
xllc build length.xlls --no-config -I "$BINDINGS_DIR"
./length
# 5
```

Run `xllc expand length.xlls --no-config -I "$BINDINGS_DIR"` to see the LLVM declarations and calls to `@strlen` and `@printf` without the local names.

## Read further

- [From LLVM IR to XLLC](from-llvm.md) walks through a small migration and the C calling conventions.
- [Installed libc bindings](bindings.md#installed-libc-bindings) lists the available functions and explains lookup.
- [Worked examples](examples.md) show more programs alongside their LLVM IR.
- [Command reference](tooling.md) covers inspection, diagnostics and output formats.
