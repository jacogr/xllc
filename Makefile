# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

COMPILER ?= bootstrap/xllc.py
export COMPILER LLVM_BIN TEST

CLANG ?= $(if $(LLVM_BIN),$(LLVM_BIN)/)clang
SOURCES := $(shell find src -type f)

# Homebrew clang can point at a stale Command Line Tools SDK.
ifeq ($(shell uname -s),Darwin)
SDKROOT ?= $(shell xcrun --show-sdk-path)
LDFLAGS += -isysroot "$(SDKROOT)" --sysroot="$(SDKROOT)"
endif

# Both native generations use the same driver and SDK flags as Make.
export CLANG LDFLAGS

build/xllc: build/xllc.bc
	$(CLANG) $(LDFLAGS) $< -o $@

build/xllc.bc: bootstrap/xllc.py $(SOURCES)
	mkdir -p build
	python3 bootstrap/xllc.py build src/xllc.xlls -o $@

.PHONY: test clean

# Bootstrap-only filters should not require a native linker.
ifeq ($(findstring $(TEST),native_cli native_inspect native_inspect_json native_expand native_expand_module native_expand_sections native_expand_bindings native_expand_scalar native_expand_operands native_expand_paths native_expand_fields native_expand_calls native_expand_conditionals native_expand_loops native_expand_literals),$(TEST))
test: build/xllc
endif

test:
	python3 -B tests/run.py

clean:
	rm -rf build
