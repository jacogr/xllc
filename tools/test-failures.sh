#!/bin/sh
# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

# Package only retained failures. Preparation can fail before any case starts.
set -eu
archive=build/test-failures.tar
rm -f "$archive"
set --
for report in build/tests/*/*/failure.txt; do
	if [ -f "$report" ]; then
		set -- "$@" "${report%/failure.txt}"
	fi
done
if [ "$#" -gt 0 ]; then
	# Preserve hidden files, modes and symlinks without copying linked toolchains.
	# Suppress macOS AppleDouble metadata alongside the actual evidence.
	COPYFILE_DISABLE=1 tar -cf "$archive" "$@"
fi
