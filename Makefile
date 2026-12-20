# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

COMPILER ?= build/xllc
export COMPILER LLVM_BIN TEST

CLANG ?= $(if $(LLVM_BIN),$(LLVM_BIN)/)clang
SOURCES := $(sort $(shell find src -type f))

# Select the platform once for both the compiler and its reproduction tests.
HOST_OS := $(shell uname -s)
XLLC_ROOT := src/xllc.xlls
ifeq ($(HOST_OS),Darwin)
# Homebrew clang can point at a stale Command Line Tools SDK.
SDKROOT ?= $(shell xcrun --show-sdk-path)
LDFLAGS += -isysroot "$(SDKROOT)" --sysroot="$(SDKROOT)"
else ifeq ($(HOST_OS),Linux)
# The Linux platform implementation targets glibc.
else
# Do not link the wrong errno accessor on an unknown host.
$(error Unsupported compiler host $(HOST_OS))
endif

# Both native generations use the same driver and SDK flags as Make.
export CLANG LDFLAGS XLLC_ROOT

# Include sorted source membership so a removed file still invalidates the build.
DEVELOPMENT_SETTINGS := $(HOST_OS)|$(XLLC_ROOT)|$(LLVM_BIN)|$(CLANG)|$(LDFLAGS)|$(SOURCES)

# The default executable is final B. Record settings only after both links succeed.
build/xllc: build/xllc.bc
	$(CLANG) $(LDFLAGS) $< -o $@
	@printf '%s\n' "$$XLLC_SETTINGS" > build/intermediate/settings

build/xllc: export XLLC_SETTINGS := $(DEVELOPMENT_SETTINGS)

build/xllc.bc: build/intermediate/a
	$< build "$(XLLC_ROOT)" -o $@

build/intermediate/a: build/intermediate/a.bc
	$(CLANG) $(LDFLAGS) $< -o $@

build/intermediate/a.bc: Makefile bootstrap/xllc.py $(SOURCES)
	@mkdir -p build/intermediate
	@$(RM) build/intermediate/settings
	python3 bootstrap/xllc.py build "$(XLLC_ROOT)" -o $@

# Force the entire chain on a settings change even with second-resolution Make.
ifneq ($(DEVELOPMENT_SETTINGS),$(shell cat build/intermediate/settings 2>/dev/null))
build/intermediate/a.bc build/intermediate/a build/xllc.bc build/xllc: FORCE
endif

.PHONY: FORCE bootstrap bench test clean
FORCE:

# Rebuild both generations together so stale binaries or flags cannot seed a bootstrap.
bootstrap: Makefile bootstrap/xllc.py $(SOURCES)
	# Invalidate the previous comparison before any generation can change or fail.
	$(RM) build/bootstrap/record.json
	mkdir -p build/bootstrap
	python3 bootstrap/xllc.py build "$(XLLC_ROOT)" -o build/bootstrap/a.bc
	$(CLANG) $(LDFLAGS) build/bootstrap/a.bc -o build/bootstrap/a
	build/bootstrap/a build "$(XLLC_ROOT)" -o build/bootstrap/b.bc
	$(CLANG) $(LDFLAGS) build/bootstrap/b.bc -o build/bootstrap/b

# Benchmark only a fresh final compiler. The runner verifies A/B/C first.
bench: bootstrap
	python3 -B tests/bench.py

# The fixpoint always consumes freshly linked A and B, including in the full suite.
ifeq ($(findstring $(TEST),native_fixpoint),$(TEST))
test: bootstrap
endif

# CLI tests always exercise the local native executable. Shared builds respect COMPILER.
DRIVER_TESTS := native_cli native_stats native_machine_report native_check native_depfile native_build native_inspect native_inspect_json native_expand native_expand_module native_expand_sections native_expand_bindings native_expand_scalar native_expand_operands native_expand_paths native_expand_fields native_expand_calls native_expand_conditionals native_expand_loops native_expand_literals native_generic_abi native_generic_calls native_generic_evidence native_generic_paths native_generic_headers native_aliases native_slots native_allocation
ifeq ($(COMPILER),build/xllc)
DRIVER_TESTS += generic_allocation generic_aliases generic_reserve generic_collections generic_inference plain headers variables storage control literals sizeof calls skip buffer try_condition include include_missing constants constants_errors
DRIVER_TESTS += native_str native_storage native_process native_assembler native_source native_fmt native_json native_diagnostic native_scanner native_index native_include native_module native_types native_functions native_resolve
endif

# Match the runner's substring filters without linking for Python-only tests.
ifeq ($(findstring $(TEST),$(DRIVER_TESTS)),$(TEST))
test: build/xllc
endif

test:
	python3 -B tests/run.py

clean:
	rm -rf build
