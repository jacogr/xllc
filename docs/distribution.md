<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native xllc archives

Extract the archive for your host and run `bin/xllc --version`. You can move the executable by itself. Supply existing [module directories](bindings.md#logical-binding-keys) with `-I DIR` or `-I name=DIR`. For the libc examples, initialize the matching source revision’s submodule and pass `-I /path/to/xllc/vendor/xllc-bindings/bindings/libc`. Check the selected paths in `bin/xllc inspect main.xlls -I /path/to/xllc/vendor/xllc-bindings/bindings/libc --json`.

## Nightly downloads

The `linux-x86_64` nightly compiler requires **x86-64-v2** or newer. Earlier nightlies may require x86-64-v3. This requirement applies to the compiler executable only. Your programs use the selected Clang toolchain and your own [compiler and linker arguments](driver.md#forwarding-arguments-and-inspecting-invocations). For an older host, build xllc from source with a compatible toolchain and system libraries.

Read [version.txt](https://github.com/jacogr/xllc/releases/download/nightly/version.txt) once per downstream build. It contains the full version, for example `0.0.261223.0811-3318284`. Use that value for both the release tag and filenames so a publication during the download cannot mix versions. The rolling `nightly` tag anchors the pointer file. Its Git commit does not track the latest compiler.

Run this example in an empty directory. Choose `linux-x86_64`, `linux-arm64` or `darwin-arm64` and use the matching host tools.

```sh
set -eu
platform=darwin-arm64
base=https://github.com/jacogr/xllc/releases/download
version=$(curl -fsSL --retry 4 --retry-all-errors "$base/nightly/version.txt")
archive="xllc-$version-$platform.tar.gz"
for file in "$archive" "$archive.sha256"; do
    curl -fsSL --retry 4 --retry-all-errors "$base/nightly-$version/$file" -o "$file"
done
shasum -a 256 -c "$archive.sha256"
tar -xzf "$archive"
"./${archive%.tar.gz}/bin/xllc" --version
```

On Linux use `sha256sum -c "$archive.sha256"` if `shasum` is unavailable. For rollback, select an earlier **Nightly <version>** on [GitHub Releases](https://github.com/jacogr/xllc/releases) and set `version` directly. Cache the archive and checksum if you need it beyond the 14 verified builds retained. The manifest contains the full source commit.

### Publication and recovery

[Nightly](https://github.com/jacogr/xllc/actions/workflows/nightly.yml) runs daily at 03:17 UTC and supports **Run workflow** on `master`. Leave `maintenance_only` unchecked to publish. The first job pins the triggering master commit and passes that exact revision to each native runner and finalization. Later merges have no effect on the selection. The workflow first repairs any stale pointer to the newest verified release by Git ancestry. It skips a superseded request and rejects a divergent one.

For a new publication, the workflow waits up to 30 minutes for the matching master push CI run and reuses its three tested packages. Missing artifacts or failed CI block publication. A draft holds all six files until their digests match CI. A **Pending native checks** prerelease allows anonymous downloads on each host. Each runner compares the public files with CI and runs the installed compiler check.

After all three checks pass, the workflow confirms the pinned checkout, the tag and all six digests, promotes the title to **Nightly <version>** and updates the pointer. The pointer replacement can briefly interrupt downloads, so retry reads. Only after reading back the new version does cleanup retire superseded pending candidates and old verified releases with their tags. It keeps the pointer target and the 13 most recently published predecessors. Stable releases and unrelated tags are untouched.

Dispatch again on master after an interruption. An already verified revision retries pointer maintenance and cleanup without CI artifacts. A private draft can resume uploads. A pending public set must match the original CI bytes. Retrying a snapshot older than the already published version skips publication. If the selected CI artifacts expired, rerun the complete master CI run before dispatching. Investigate any public asset mismatch before publishing a corrected revision.

To repair selection or finish cleanup alone, check `maintenance_only` on **Run workflow**. This uses the same serialized lane and skips publication and the native matrix. Preview the decision with `python3 tools/nightly.py maintain --dry-run --repo jacogr/xllc`. See [nightly recovery](https://github.com/jacogr/xllc/blob/master/docs/compiler/nightly-recovery.md) for offline planning and interrupted uploads.

## Host requirements

The installed executable runs `--version` and `--help` without Clang. Inspection and expansion attempt [feature discovery](driver.md#target-feature-cache) and can continue without Clang unless an evaluated feature needs an uncached inventory. It needs no Python, Make or standalone LLVM utilities.

For `check` and `build`, install upstream Clang 21 or later or the verified Apple Clang build `clang-2100.4.1.1`. The compiler checks the frontend identity during compilation. An unsupported or unrecognized frontend cannot publish output. Set `CLANG` to one executable, set `LLVM_BIN` to its directory or put `clang` on `PATH`, in that order of precedence. Executables add a separate link step.

- Linux x86-64 and arm64 require glibc. Install the system linker and libc development files for executable builds.
- macOS on Apple silicon requires an active macOS SDK and linker for executable builds. If needed, run `export SDKROOT="$(xcrun --show-sdk-path)"`.

## Build a local archive

From a source checkout with GNU Make, Python 3 and the host toolchain, run `make package`. This builds or reuses the final compiler and runs `make install` in a temporary directory under `build/`. No system installation is needed.

The two outputs under `build/dist/` are `xllc-<version>-<platform>.tar.gz` and its `.sha256` file. Platform names are `linux-x86_64`, `linux-arm64` and `darwin-arm64`. From the output directory, verify the selected checksum with `sha256sum -c FILE.sha256` on Linux or `shasum -a 256 -c FILE.sha256` on macOS, then extract with `tar -xzf FILE`. Replace `FILE` with the archive name.

The top-level directory matches the archive name without `.tar.gz`. It contains `bin/xllc`, `README.md`, `LICENSE-APACHE`, `LICENSE-MIT` and `manifest.json`. Its `manifest.json` records the compiler version, platform and source revision. A Git checkout supplies the full commit. A source tree without Git metadata uses the seven-character revision from `XLLC_BUILD_VERSION`.

## Verify a master build

On master, `Build / Verify` compares stage-2 and final bitcode. Each `Build / Release` job packages the final compiler built with `-O3`, checks the archive against the build outputs and extracts it outside the checkout. The job copies only `bin/xllc` to a separate directory and clears all three module directory overrides. The relocated consumer passes `--no-config` with its own roots. The source tree’s `tools/verify_package.py` selects `clang` from `LLVM_BIN` or `PATH` for the C object. It checks the version and creates an application outside the extracted tree. It passes an unnamed directory for `<package_probe.h>` and a named library directory for `<lib:seed>`. It checks that inspection selects `package_probe.h.xlls` and `seed.xlls` from their respective directories and supplies a separate C object with `--link-input`. The program must exit with status 42 and no output. The test providers and object stay outside the archive.

Each native job repeats the check with `--downloaded` on the verified pair before uploading the archive and checksum for three days. This exercises the same consumer as the pinned nightly. During publication, the nightly checks the anonymous downloads against CI digests before running that mode.

Use a successful **Verify native package set** job from the same CI run. It checks all three downloads against one commit and version without compiling again. A single green platform or a partial download does not establish a complete set. Test runs independently. The nightly workflow reuses these temporary CI artifacts only after the entire CI run succeeds.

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
