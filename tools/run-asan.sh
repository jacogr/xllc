#!/bin/sh
# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

# Execute one host bitcode file in the runner's private case directory.
set -eu
input=${1:?expected a bitcode file}
# XLLC emits plain LLVM functions. Mark them before inserting address checks.
"${LLVM_BIN:+$LLVM_BIN/}opt" -passes=forceattrs,asan -force-attribute=sanitize_address \
	-S "$input" -o "$input.asan.ll"
# Older opt versions silently ignore the module-wide attribute spelling.
if ! grep -q '^attributes .* sanitize_address ' "$input.asan.ll"; then
	echo "No sanitize_address functions. Use opt with module-wide -force-attribute support." >&2
	exit 1
fi
# Compile the instrumented module once. Link the runtime in a separate step.
"$CLANG" -isysroot "${SDKROOT:-/}" -c "$input.asan.ll" -o "$input.o"
"$CLANG" -isysroot "${SDKROOT:-/}" --sysroot="${SDKROOT:-/}" -fsanitize=address "$input.o" -o "$input.exe"
# Use a distinct status for sanitizer failures, including leaks on supported hosts.
export ASAN_OPTIONS="detect_leaks=${ASAN_LEAKS:-0}:exitcode=86:abort_on_error=0:halt_on_error=1"
export LSAN_OPTIONS=exitcode=86
exec "./$input.exe"
