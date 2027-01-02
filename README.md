<!--
Copyright (c) 2026, 2027 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# xllc

**LLVM IR made pleasant.**

xllc is a superset of textual LLVM IR. It's an explicit memory-management language with optional contracts and compiler-assisted diagnostics.

- **Start with plain LLVM.** Use the same opaque-pointer `.ll` files you compile with `clang -x ir`.
- **Adopt extensions gradually.** Mix as much or as little XLLC as you like with ordinary LLVM IR.
- **Keep your toolchain.** Expand XLLC to readable LLVM IR at any time.

XLLC adds mutable locals, structured loops, named fields, simplified calls, generics, traits, deferred cleanup, includes and named imports (including supported libc functions).

[Cheat sheet](CHEATSHEET.md) · [Built-in operations](docs/builtins.md) · [Language specification](docs/language.md)

Working with a coding agent? Point it to the [XLLC skill](skills/xllc/SKILL.md) for a runnable example and guidance on inspecting, changing and checking a program.

## A loop in XLLC

Save this as `sum.xlls`. It prints the sum of the integers from 1 through 10.

```llvm
&import <stdio.h> { @printf }

; Add the integers from 1 through n.
define i32 @sum(i32 %n) {
    ~total: i32 = 0
    ~i: i32 = 1

    ; Include the upper bound.
    &while icmp sle i32 ~i, %n {
        ~total = add i32 ~total, ~i
        ~i = add i32 ~i, 1
    }
    &ret ~total
}

; Print the sum of the first ten positive integers.
define i32 @main() {
    %result = @sum(10)
    call i32 (ptr, ...) @printf(ptr &z"%d\0A", i32 %result)
    ret i32 0
}
```

`%n` is an LLVM SSA value. The `~` marks a mutable local, and `&while` supplies the labels and branches. The comparison and addition are still LLVM instructions.

<details>
<summary>See what <code>~total = add i32 ~total, ~i</code> expands to</summary>

The compiler allocates both locals in the entry block. Each iteration loads the two values and stores the sum back into `~total`.

```llvm
%xllc.6 = load i32, ptr %xllc.1
%xllc.7 = load i32, ptr %xllc.2
%xllc.5 = add i32 %xllc.6, %xllc.7
store i32 %xllc.5, ptr %xllc.1
```

LLVM can promote these locals to SSA during optimization. Run `xllc expand sum.xlls --no-config -I "$BINDINGS_DIR"` to see the full module before optimization.

</details>

Download a [verified nightly](docs/distribution.md#nightly-downloads) for Linux x86-64 (v3 or newer), Linux arm64 or Apple silicon.

## Build from source

To install xllc and use its C library bindings in a separate project, follow [Getting started](docs/getting-started.md).

You need Git, GNU Make, Python 3 and [a supported Clang](docs/tooling.md#clang-ir-verification). Executable builds also need the host SDK or development files and linker. See [developer tools](docs/tooling.md#tool-requirements) for test dependencies. CI builds on Linux x86-64 and arm64 with glibc and on macOS Apple silicon. The full suite runs on both Linux hosts.

Set `LLVM_BIN` to your LLVM tools directory. Choose the example that matches your system and adjust the version as needed.

```sh
# Linux with LLVM 21
export LLVM_BIN=/usr/lib/llvm-21/bin
```

```sh
# macOS with Homebrew LLVM and the active developer SDK
export LLVM_BIN="$(brew --prefix llvm@22)/bin"
export SDKROOT="$(xcrun --show-sdk-path)"
```

Clone with `git clone --recurse-submodules https://github.com/jacogr/xllc.git` or run `git submodule update --init --recursive` in an existing checkout. See [source archives and offline builds](docs/tooling.md#source-bootstrap).

From the repository root, build the compiler and add it to your current shell. If you keep the bindings elsewhere, export their absolute path as `BINDINGS_DIR` first.

```sh
export BINDINGS_DIR="${BINDINGS_DIR:-$PWD/vendor/xllc-bindings/bindings/libc}"
make build
export PATH="$PWD/build:$PATH"
xllc --version
```

The [checkout configuration](xllc.jsonc) lets you run `build/xllc check stage-2/xllc.xlls` directly. See [compiler checkout commands](docs/tooling.md#compiler-checkout) for focused tests and external roots.

The example imports `<stdio.h>`. Pass the selected [libc bindings](docs/bindings.md#installation-and-lookup) with `--no-config -I "$BINDINGS_DIR"`. The compiler looks for `stdio.h.xlls` under the supplied directory. Programs without angled imports or includes need no module roots.

xllc is [self-hosting](docs/compiler/bootstrap.md). The two source trees contain the [Python bootstrap](stage-1/xllc.py) and the [native compiler](stage-2/xllc.xlls). Make compiles the native source three times. Python produces `build/stage-1/xllc`, which produces `build/stage-2/xllc`. That executable builds the final `build/xllc`. Run `make verify` to compare the last two bitcode files. You can start from a clean Git checkout without a previous compiler binary.

## Run the example

In the directory containing `sum.xlls`, check the program, build an optimized executable and run it.

```sh
xllc check sum.xlls --no-config -I "$BINDINGS_DIR"
xllc build sum.xlls --no-config -I "$BINDINGS_DIR" -O2
./sum
# 55
```

For an existing LLVM pipeline, choose an output by its extension.

```sh
xllc expand sum.xlls --no-config -I "$BINDINGS_DIR" -o sum.ll
xllc build sum.xlls --no-config -I "$BINDINGS_DIR" -o sum.bc
xllc build sum.xlls --no-config -I "$BINDINGS_DIR" -O2 -o sum.o
```

## Explore a program

`inspect` answers questions about source code. Add `--json` for structured output with source locations.

| Question | Command |
| --- | --- |
| What does this module declare? | `xllc inspect sum.xlls --no-config -I "$BINDINGS_DIR"` |
| What are the locals and outgoing calls in this function? | `xllc inspect sum.xlls --no-config -I "$BINDINGS_DIR" --symbol @sum` |
| Where is this function used? | `xllc inspect sum.xlls --no-config -I "$BINDINGS_DIR" --refs @sum` |
| Which files does the compiler use? | `xllc inspect stage-2/xllc.xlls --usage` |

Try the last command from the repository root. Add `--stats` to a build for phase timings, or run `make test` to exercise the compiler and verify that it can rebuild itself.

## Read further

- [From LLVM IR to XLLC](docs/from-llvm.md) changes one function at a time.
- [Worked examples](docs/examples.md) pair XLLC programs with their LLVM IR.
- [Language reference](docs/language.md) covers syntax, types and control flow.
- [Command reference](docs/tooling.md) covers diagnostics, inspection and build options.
- [Compiler architecture](docs/compiler/architecture.md) explains how source becomes LLVM IR.

Browse the [user guides](docs/README.md) or the [compiler contributor guide](docs/compiler/README.md).

## License

Choose either [MIT](LICENSE-MIT) or [Apache-2.0](LICENSE-APACHE).
