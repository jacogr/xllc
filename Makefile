# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

COMPILER ?= bootstrap/xllc.py
export COMPILER LLVM_BIN TEST

.PHONY: test clean

test:
	python3 tests/run.py

clean:
	rm -rf build
