<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native xllc archives

Extract the archive for your host and run `bin/xllc --version`. You can move the executable by itself. Leave `XLLC_BINDINGS_DIR` unset to use the embedded libc bindings. For development, set it to the absolute path of a separate bindings directory. This replaces the entire embedded set. Missing files in that directory cause an error.

## Host requirements

Use a matching LLVM toolchain with `llvm-as` for bitcode and Clang for code generation and linking. Put the tools on `PATH` or set `LLVM_BIN` to their directory.

- Linux x86-64 and arm64 require glibc. Install the system linker and libc development files for executable builds.
- macOS on Apple silicon requires an active macOS SDK and linker for executable builds. If needed, run `export SDKROOT="$(xcrun --show-sdk-path)"`.

## Build a local archive

From a source checkout with GNU Make, Python 3 and the host toolchain, run `make package`. This builds or reuses the final compiler and runs `make install` in a temporary directory under `build/`. No system installation is needed.

The two outputs under `build/dist/` are `xllc-<version>-<platform>.tar.gz` and its `.sha256` file. Platform names are `linux-x86_64`, `linux-arm64` and `darwin-arm64`. From the output directory, verify the selected checksum with `sha256sum -c FILE.sha256` on Linux or `shasum -a 256 -c FILE.sha256` on macOS, then extract with `tar -xzf FILE`. Replace `FILE` with the archive name.

The top-level directory matches the archive name without `.tar.gz`. It contains `bin/xllc`, `README.md`, `LICENSE-APACHE`, `LICENSE-MIT` and `manifest.json`. Its `manifest.json` records the compiler version, platform and source revision. A Git checkout supplies the full commit. A source tree without Git metadata uses the seven-character revision from `XLLC_BUILD_VERSION`.

## Verify a master build

Each successful master Test job packages its existing final compiler, checks the archive against the tested files and extracts it outside the checkout. The job copies only `bin/xllc` to a separate directory and clears binding overrides. That copy must report the expected version, resolve embedded libc bindings and build a program that prints `5`. The job uploads the archive and checksum together for one day.

Use a successful **Verify native package set** job from the same CI run. It checks all three downloads against one commit and version without compiling again. A single green platform or a partial download does not establish a complete set. These are temporary CI artifacts. There is no scheduled build or release publication.

To download with the GitHub CLI, select the numeric run ID from the master push in Actions. From the corresponding source checkout, set `RUN_ID` to that number. The commands below require that the checkout matches the run and use a fresh directory.

```sh
(
    set -e
    revision=$(gh run view "$RUN_ID" --json headSha --jq .headSha)
    test "$(git rev-parse HEAD)" = "$revision"
    mkdir -p build
    artifacts=$(mktemp -d build/artifacts.XXXXXXXX)
    gh run download "$RUN_ID" --pattern 'xllc-*' --dir "$artifacts"
    sh tools/build-info.sh
    python3 tools/verify_package.py "$revision" --set "$artifacts"
)
```

The download contains `xllc-linux-x86_64`, `xllc-linux-arm64` and `xllc-darwin-arm64`. Extract the archive in the matching directory for your host. Keep each run separate.
