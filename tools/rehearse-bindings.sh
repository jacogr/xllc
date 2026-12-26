#!/bin/sh
# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

# Rehearse extraction at one commit. Never edit the checkout or a caller's catalogue.
set -eu
dest=${1:?expected a new working directory}
jobs=${2:-1}
# A filtered run or a preselected compiler cannot establish full source coverage.
unset TEST LIST PLAN COMPILER XLLC_ROOT MAKEFLAGS MFLAGS MAKEOVERRIDES GNUMAKEFLAGS
revision=$(git rev-parse HEAD)
XLLC_BUILD_VERSION=$(TZ=UTC git log -1 --date=format-local:%y%m%d.%H%M --format=%ad "$revision")-$(printf '%.7s' "$revision")
export XLLC_BUILD_VERSION
mkdir -p "$(dirname "$dest")"
mkdir "$dest"
work=$(cd "$dest" && pwd -P)
export BINDINGS_DIR="$work/external headers"
mkdir "$work/source" "$BINDINGS_DIR"
# Export both pinned revisions even if the submodule trees have local edits.
helpers=$(git rev-parse "$revision:vendor/xllc-lib")
pin=$(git rev-parse "$revision:vendor/ll-libc")
git archive "$revision" -- . ':(exclude)vendor/ll-libc' | tar xf - -C "$work/source"
mkdir -p "$work/source/vendor/xllc-lib"
git -C vendor/xllc-lib archive "$helpers" lib | tar xf - -C "$work/source/vendor/xllc-lib"
git -C vendor/ll-libc archive "$pin:bindings" | tar xf - -C "$BINDINGS_DIR"
cd "$work/source"
test ! -e bindings
test ! -e vendor/ll-libc
test ! -e build
# A compiler archive without the dependency should explain both recovery paths.
if (unset BINDINGS_DIR; make build) > "$work/missing.log" 2>&1; then
    echo "Unexpected build without project headers" >&2
    exit 1
fi
grep -F 'git submodule update --init --recursive' "$work/missing.log"
grep -F 'BINDINGS_DIR' "$work/missing.log"
echo "External rehearsal $revision with BINDINGS_DIR=$BINDINGS_DIR"

# Change one unselected declaration in a header the compiler actually imports.
# Build the modified copy first so the full suite sees the original reviewed bytes.
python3 - <<'PYTHON'
import os
from pathlib import Path
import runpy

root = Path(os.environ["BINDINGS_DIR"])
# Check every renamed module independently against the configured external root.
modules = runpy.run_path("bootstrap/xllc.py")["ModuleRoots"]([root], None)
for path in root.rglob("*.xlls"):
    key = path.relative_to(root).with_suffix("").as_posix().encode()
    if modules.resolve(key, root, 0) != path:
        raise ValueError(f"unexpected module path for {key!r}")
path = root / "string.h.xlls"
data = path.read_bytes()
if data.count(b"@strcoll(") != 1:
    # Never accept an unchanged input as evidence of declaration selection.
    raise ValueError("expected one strcoll declaration")
(root.parent / "original").write_bytes(data)
path.write_bytes(data.replace(b"@strcoll(", b"@unused_strcoll("))
PYTHON
make build
make verify
mv build/xllc.bc "$work/edited.bc"
cp build/version.txt "$work/version"
# Restoring the original declaration and missing bitcode requires a fresh translation.
mv "$work/original" "$BINDINGS_DIR/string.h.xlls"
make build
make verify
make -q
cmp "$work/version" build/version.txt
cmp "$work/edited.bc" build/xllc.bc
echo "Identical compiler bitcode with and without the strcoll edit at $XLLC_BUILD_VERSION"

# Run the same command fixtures against the external module root.
make test JOBS="$jobs"
make verify
test ! -e bindings
test ! -e vendor/ll-libc
test ! -e build/bindings.xlls
test ! -e build/bindings.skips
test ! -e build/bindings
