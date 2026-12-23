#!/bin/sh
# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

# Package only retained failures. Preparation can fail before any group starts.
set -eu
archive=build/test-failures.tar
rm -f "$archive"
set --
for report in build/tests/*/*/failure.txt; do
	# Successful KEEP=1 records also have a failure.txt for local replay.
	if [ -f "$report" ] && ! head -n 1 "$report" | grep -q '^[^:]*: passed (KEEP=1)$'; then
		set -- "$@" "${report%/failure.txt}"
	fi
done
if [ "$#" -gt 0 ]; then
	# Preserve hidden files, modes and symlinks without copying linked toolchains.
	# Suppress macOS AppleDouble metadata alongside the actual evidence.
	COPYFILE_DISABLE=1 tar -cf "$archive" "$@"
fi
