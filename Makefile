# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

COMPILER ?= bootstrap/xllc.py
export COMPILER LLVM_BIN TEST

CLANG ?= $(if $(LLVM_BIN),$(LLVM_BIN)/)clang
SOURCES := $(shell find src -type f)

# Select the platform once for both the compiler and its reproduction tests.
HOST_OS := $(shell uname -s)
ifeq ($(HOST_OS),Darwin)
XLLC_ROOT := src/xllc-darwin.xlls
# Homebrew clang can point at a stale Command Line Tools SDK.
SDKROOT ?= $(shell xcrun --show-sdk-path)
LDFLAGS += -isysroot "$(SDKROOT)" --sysroot="$(SDKROOT)"
else ifeq ($(HOST_OS),Linux)
# The Linux platform implementation targets glibc.
XLLC_ROOT := src/xllc-linux.xlls
else
# Do not link the wrong errno accessor on an unknown host.
$(error Unsupported compiler host $(HOST_OS))
endif

# Both native generations use the same driver and SDK flags as Make.
export CLANG LDFLAGS XLLC_ROOT

build/xllc: build/xllc.bc
	$(CLANG) $(LDFLAGS) $< -o $@

build/xllc.bc: Makefile bootstrap/xllc.py $(SOURCES)
	mkdir -p build
	python3 bootstrap/xllc.py build $(XLLC_ROOT) -o $@

.PHONY: bootstrap test clean

# Rebuild both generations together so stale binaries or flags cannot seed a bootstrap.
bootstrap: Makefile bootstrap/xllc.py $(SOURCES)
	# Invalidate the previous comparison before any generation can change or fail.
	$(RM) build/bootstrap/record.json
	mkdir -p build/bootstrap
	python3 bootstrap/xllc.py build "$(XLLC_ROOT)" -o build/bootstrap/a.bc
	$(CLANG) $(LDFLAGS) build/bootstrap/a.bc -o build/bootstrap/a
	build/bootstrap/a build "$(XLLC_ROOT)" -o build/bootstrap/b.bc
	$(CLANG) $(LDFLAGS) build/bootstrap/b.bc -o build/bootstrap/b

# The fixpoint always consumes freshly linked A and B, including in the full suite.
ifeq ($(findstring $(TEST),native_fixpoint),$(TEST))
test: bootstrap
endif

# Bootstrap-only filters should not require a native linker.
ifeq ($(findstring $(TEST),native_cli native_check native_build native_inspect native_inspect_json native_expand native_expand_module native_expand_sections native_expand_bindings native_expand_scalar native_expand_operands native_expand_paths native_expand_fields native_expand_calls native_expand_conditionals native_expand_loops native_expand_literals native_generic_abi native_generic_calls),$(TEST))
test: build/xllc
endif

test:
	python3 -B tests/run.py

clean:
	rm -rf build
