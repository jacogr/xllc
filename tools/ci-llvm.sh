#!/bin/sh
# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

# Install the selected upstream toolchain on Ubuntu 24.04 GitHub runners.
set -eu
case "$1" in
	21|23) version=$1 ;;
	*) exit 1 ;;
esac
bin=/usr/lib/llvm-$version/bin
if [ ! -x "$bin/clang" ] || [ ! -x "$bin/llvm-readelf" ]; then
	cd "$RUNNER_TEMP"
	curl -fsSL --retry 3 https://apt.llvm.org/llvm-snapshot.gpg.key -o llvm.asc
	echo '8b2a587ffd672c4687e7581dad4b2f6c1bb2ad6b480cd9771ba2ff48e0b8c75d  llvm.asc' | sha256sum --check
	sudo install -m 0644 llvm.asc /etc/apt/keyrings/llvm.asc
	echo "deb [signed-by=/etc/apt/keyrings/llvm.asc] https://apt.llvm.org/noble/ llvm-toolchain-noble-$version main" |
		sudo tee "/etc/apt/sources.list.d/llvm-$version.list"
	sudo apt-get -o Acquire::Retries=3 update -qq
	sudo apt-get install -y --no-install-recommends "llvm-$version" "clang-$version"
fi
# Also select the same tools for consumers invoking clang by name.
echo "$bin" >> "$GITHUB_PATH"
"$bin/clang" --version
