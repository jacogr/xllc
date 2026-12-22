<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native xllc archives

Extract the archive for your host and keep the `bin` and `share` directories together in the extracted prefix. Run `bin/xllc --version` there. The compiler finds the bundled libc bindings relative to its executable. Leave `XLLC_BINDINGS_DIR` unset to use them.

## Host requirements

Use a matching LLVM toolchain with `llvm-as` for bitcode and Clang for code generation and linking. Put the tools on `PATH` or set `LLVM_BIN` to their directory.

- Linux x86-64 and arm64 require glibc. Install the system linker and libc development files for executable builds.
- macOS on Apple silicon requires an active macOS SDK and linker for executable builds. If needed, run `export SDKROOT="$(xcrun --show-sdk-path)"`.

## Build a local archive

From a source checkout with GNU Make, Python 3 and the host toolchain, run `make package`. This builds or reuses the final compiler and runs `make install` in a temporary directory under `build/`. No system installation is needed.

The two outputs under `build/dist/` are `xllc-<version>-<platform>.tar.gz` and its `.sha256` file. Platform names are `linux-x86_64`, `linux-arm64` and `darwin-arm64`. From the output directory, verify the selected checksum with `sha256sum -c FILE.sha256` on Linux or `shasum -a 256 -c FILE.sha256` on macOS, then extract with `tar -xzf FILE`. Replace `FILE` with the archive name.

The top-level directory matches the archive name without `.tar.gz`. Its `manifest.json` records the compiler version, platform and source revision. A Git checkout supplies the full commit. A source tree without Git metadata uses the seven-character revision from `XLLC_BUILD_VERSION`.
