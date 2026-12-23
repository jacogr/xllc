# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

COMPILER ?= build/xllc
PREFIX ?= /usr/local
export COMPILER LLVM_BIN TEST

CLANG ?= $(if $(LLVM_BIN),$(LLVM_BIN)/)clang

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

# Keep a root with spaces as one explicit prerequisite before either graph exists.
empty :=
space := $(empty) $(empty)
prerequisite = $(subst $(space),\$(space),$(1))
ROOT_PREREQUISITE := $(call prerequisite,$(XLLC_ROOT))

# Track the actual executables when available, including tool replacements on PATH.
# Resolve one file per call so paths containing spaces stay together.
tool_path = $(shell path=$$(command -v "$(1)" 2>/dev/null) && test -f "$$path" && printf '%s' "$$path")
PYTHON_TOOL := $(call tool_path,python3)
ASSEMBLER_TOOL := $(call tool_path,$(if $(LLVM_BIN),$(LLVM_BIN)/)llvm-as)
CLANG_TOOL := $(call tool_path,$(firstword $(CLANG)))

# The first target owns the three translations and links, even under parallel Make.
INTERMEDIATES := build/stage-1/xllc.bc build/stage-1/xllc build/stage-2/xllc.bc build/stage-2/xllc build/xllc.bc
NATIVE_STATS = $(if $(filter 1,$(STATS)), --stats)
build/xllc: Makefile bootstrap/xllc.py $(ROOT_PREREQUISITE) build/version.txt build/bindings.xlls \
		$(call prerequisite,$(PYTHON_TOOL)) $(call prerequisite,$(ASSEMBLER_TOOL)) $(call prerequisite,$(CLANG_TOOL))
	@mkdir -p build/stage-1 build/stage-2
	@$(RM) build/settings
	python3 bootstrap/xllc.py build "$$XLLC_ROOT" -o build/stage-1/xllc.bc
	$(CLANG) $(LDFLAGS) build/stage-1/xllc.bc -o build/stage-1/xllc
	XLLC_BINDINGS_DIR="$$PWD/bindings" build/stage-1/xllc build "$$XLLC_ROOT" -o build/stage-2/xllc.bc --depfile build/xllc.d --dep-target build/xllc$(NATIVE_STATS)
	$(CLANG) $(LDFLAGS) build/stage-2/xllc.bc -o build/stage-2/xllc
	env -u XLLC_BINDINGS_DIR build/stage-2/xllc build "$$XLLC_ROOT" -o build/xllc.bc$(NATIVE_STATS)
	# Publish a complete executable first and mark the generation current last.
	set -e; \
	settings=; binary=$$(mktemp build/xllc.XXXXXX); \
	trap 'rm -f "$$binary" "$$settings"' EXIT; \
	trap 'exit 1' HUP INT TERM; \
	settings=$$(mktemp build/settings.XXXXXX); \
	$(CLANG) $(LDFLAGS) build/xllc.bc -o "$$binary"; \
	$(WRITE_SETTINGS) > "$$settings"; \
	test ! -d build/xllc && test ! -d build/settings || exit 1; \
	mv -f "$$binary" build/xllc; \
	mv -f "$$settings" build/settings

# Preserve the last complete binary on interruption. Direct requests share its recipe.
.PRECIOUS: build/xllc
$(INTERMEDIATES): | build/xllc

# Use identical shell quoting for the read-only comparison and atomic publication.
quote = '$(subst ','"'"',$(1))'
HOST_ARCH := $(shell uname -m)
WRITE_SETTINGS := printf '%s\n' $(call quote,host=$(HOST_OS)) $(call quote,arch=$(HOST_ARCH)) \
	$(call quote,checkout=$(CURDIR)) $(call quote,root=$(XLLC_ROOT)) $(call quote,LLVM_BIN=$(LLVM_BIN)) \
	$(call quote,CLANG=$(CLANG)) $(call quote,LDFLAGS=$(LDFLAGS)) $(call quote,python=$(PYTHON_TOOL)) \
	$(call quote,assembler=$(ASSEMBLER_TOOL)) $(call quote,clang=$(CLANG_TOOL))

# Never load absolute prerequisites from a different checkout or incomplete build.
# Verification and cleanup work even if the previous graph is unreadable.
PREPARE := $(filter-out clean verify,$(or $(MAKECMDGOALS),build))
ifneq ($(PREPARE),)
ifeq ($(shell test -s build/xllc.d && test -f build/settings && \
	for file in $(INTERMEDIATES) build/xllc; do test -s "$$file" || exit 1; done && \
	$(WRITE_SETTINGS) | cmp -s build/settings - && echo current),current)
include build/xllc.d
else
build/xllc: FORCE
endif
endif

.PHONY: FORCE build verify bootstrap bench test clean install package
build: build/xllc

# Compare the existing artifacts without rebuilding away a discrepancy.
verify:
	cmp build/stage-2/xllc.bc build/xllc.bc

# The linked compiler carries its own host bindings.
install: build/xllc
	install -d "$(DESTDIR)$(PREFIX)/bin"
	install -m 755 build/xllc "$(DESTDIR)$(PREFIX)/bin/xllc"

# Stage the same final executable as install, reusing an up-to-date build.
package: build/xllc
	python3 tools/package.py

BINDINGS_GENERATOR = python3 -B tools/generate_bindings.py
# Skip generator probes for standalone cleanup and comparison goals.
ifneq ($(PREPARE),)
# Make 3.81 does not export command-line variables to $(shell ...).
ifneq ($(origin XLLC_BUILD_VERSION),undefined)
VERSION_ENV := XLLC_BUILD_VERSION='$(subst ','"'"',$(XLLC_BUILD_VERSION))'
endif

# Check content even across worktree switches, without dirtying make -q.
ifneq ($(shell $(VERSION_ENV) sh tools/build-info.sh --check 2>/dev/null && echo current),current)
# Same-second updates must reach all three executables even with coarse timestamps.
build/version.txt build/xllc: FORCE
endif

# Compare generated bytes without writing during make -q. This also sees removals
# and changes in the generator or the shared bootstrap selector.
ifneq ($(shell $(BINDINGS_GENERATOR) --check 2>/dev/null && echo current),current)
build/bindings.xlls build/xllc: FORCE
endif
endif

# Standalone asset refreshes can share a timestamp with the previous compiler.
build/version.txt:
	@$(RM) build/settings
	sh tools/build-info.sh

build/bindings.xlls:
	@$(RM) build/settings
	$(BINDINGS_GENERATOR)

# Independent reproduction also needs both generated assets.
bootstrap: build/version.txt build/bindings.xlls

FORCE:

# Rebuild both generations together so stale binaries or flags cannot seed a bootstrap.
bootstrap: Makefile bootstrap/xllc.py $(ROOT_PREREQUISITE)
	# Invalidate the previous comparison before any generation can change or fail.
	$(RM) build/bootstrap/record.json
	mkdir -p build/bootstrap
	python3 bootstrap/xllc.py build "$$XLLC_ROOT" -o build/bootstrap/a.bc
	$(CLANG) $(LDFLAGS) build/bootstrap/a.bc -o build/bootstrap/a
	XLLC_BINDINGS_DIR="$$PWD/bindings" build/bootstrap/a build "$$XLLC_ROOT" -o build/bootstrap/b.bc
	$(CLANG) $(LDFLAGS) build/bootstrap/b.bc -o build/bootstrap/b

# Benchmark only a fresh final compiler. The runner verifies A/B/C first.
bench: bootstrap
	python3 -B tests/bench.py

# The fixpoint always consumes freshly linked A and B, including in the full suite.
ifeq ($(findstring $(TEST),native_fixpoint),$(TEST))
test: bootstrap
endif

# These tests load the compiler source even with a separately selected compiler.
ifeq ($(findstring $(TEST),native_reproduction native_module native_resolve),$(TEST))
test: build/version.txt build/bindings.xlls
endif

# Shared module probes include the header loader even when built by the bootstrap.
ifeq ($(findstring $(TEST),native_candidates native_visibility native_external_views),$(TEST))
test: build/bindings.xlls
endif

# CLI tests always exercise the local native executable. Shared builds respect COMPILER.
DRIVER_TESTS := native_header_inventory native_cli native_c_bindings native_inspect_bindings native_embedded_bindings native_installed_bindings native_package native_catalogue native_imports native_opaque_types native_import_calls native_inspect_imports native_edges native_stats native_machine_report native_standalone native_check native_depfile native_embed native_assets native_named_bytes native_byte_lengths native_driver native_workspace native_optimized native_codegen native_link native_catalogue_link native_catalogue_report native_provider native_forward native_saved_reports native_build native_inspect native_inspect_usage native_inspect_symbol native_inspect_refs native_inspect_type_refs native_inspect_literal_refs native_callable_types native_callback_contracts native_callback_calls native_callback_inference native_callback_paths native_callback_pilot native_inspect_json native_expand native_expand_function native_expand_module native_record_order native_expand_sections native_expand_bindings native_expand_scalar native_expand_operands native_expand_paths native_expand_fields native_expand_calls native_expand_conditionals native_expand_loops native_expand_literals native_generic_abi native_generic_calls native_generic_evidence native_generic_paths native_generic_headers native_aliases native_slots native_erased native_result_producers native_result_propagation native_result_bindings native_nested_propagation native_defer native_conditional_defer native_owned_bindings native_owner_contracts native_owner_moves native_owner_parameters native_owner_slots native_indirect native_receivers native_input_access native_builtin_destroy native_traits native_witness_access native_contexts native_typed_operands native_inferred_bindings native_append_parity native_nested_inference native_local_queries native_local_aliases native_type_substitution native_materialized_operands native_allocation
ifeq ($(COMPILER),build/xllc)
DRIVER_TESTS += generic_allocation generic_aliases generic_reserve generic_storage generic_receivers generic_collections generic_inference plain headers variables storage control literals sizeof calls skip buffer try_condition include include_missing constants constants_errors
DRIVER_TESTS += native_str native_storage native_process native_assembler native_source native_fmt native_json native_diagnostic native_scanner native_bitrows native_index native_include native_module native_types native_functions native_candidates native_visibility native_managed_visibility native_managed_access native_operand_access native_selective native_mixed native_mixed_headers native_external_views native_physical native_resolve
endif

# Match the runner's substring filters without linking for Python-only tests.
ifeq ($(findstring $(TEST),$(DRIVER_TESTS)),$(TEST))
test: build/xllc
endif

test:
	python3 -B tests/run.py

clean:
	rm -rf build
