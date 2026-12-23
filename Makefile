# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

COMPILER ?= build/xllc
PREFIX ?= /usr/local
export COMPILER LLVM_BIN TEST LIST PLAN MAKE STATS

CLANG ?= $(if $(LLVM_BIN),$(LLVM_BIN)/)clang

# Select the platform once for both the compiler and its reproduction tests.
HOST_OS := $(shell uname -s)
XLLC_ROOT := src/xllc.xlls
BINDINGS_DIR ?= bindings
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
export CLANG LDFLAGS XLLC_ROOT BINDINGS_DIR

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
# Explicit registrations select the same tree regardless of the runtime override.
INTERMEDIATES := build/stage-1/xllc.bc build/stage-1/xllc build/stage-2/xllc.bc build/stage-2/xllc build/xllc.bc
NATIVE_STATS = $(if $(filter 1,$(STATS)), --stats)
build/xllc: Makefile bootstrap/xllc.py $(ROOT_PREREQUISITE) build/version.txt build/bindings.xlls \
		$(call prerequisite,$(PYTHON_TOOL)) $(call prerequisite,$(ASSEMBLER_TOOL)) $(call prerequisite,$(CLANG_TOOL))
	@mkdir -p build/stage-1 build/stage-2
	@$(RM) build/settings build/fixpoint/record.json build/reproduction/record.json
	python3 bootstrap/xllc.py build "$$XLLC_ROOT" -I "$$BINDINGS_DIR" -o build/stage-1/xllc.bc
	$(CLANG) $(LDFLAGS) build/stage-1/xllc.bc -o build/stage-1/xllc
	env -u XLLC_BINDINGS_DIR build/stage-1/xllc build "$$XLLC_ROOT" -I "$$BINDINGS_DIR" -o build/stage-2/xllc.bc --depfile build/xllc.d --dep-target build/xllc$(NATIVE_STATS)
	$(CLANG) $(LDFLAGS) build/stage-2/xllc.bc -o build/stage-2/xllc
	env -u XLLC_BINDINGS_DIR build/stage-2/xllc build "$$XLLC_ROOT" -I "$$BINDINGS_DIR" -o build/xllc.bc$(NATIVE_STATS)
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
	$(call quote,checkout=$(CURDIR)) $(call quote,root=$(XLLC_ROOT)) $(call quote,BINDINGS_DIR=$(BINDINGS_DIR)) \
	$(call quote,LLVM_BIN=$(LLVM_BIN)) \
	$(call quote,CLANG=$(CLANG)) $(call quote,LDFLAGS=$(LDFLAGS)) $(call quote,python=$(PYTHON_TOOL)) \
	$(call quote,assembler=$(ASSEMBLER_TOOL)) $(call quote,clang=$(CLANG_TOOL))

# Never load absolute prerequisites from a different checkout or incomplete build.
# Verification and cleanup work even if the previous graph is unreadable.
PREPARE := $(filter-out clean verify test,$(or $(MAKECMDGOALS),build))
ifneq ($(PREPARE),)
ifeq ($(shell test -s build/xllc.d && test -f build/settings && \
	for file in $(INTERMEDIATES) build/xllc; do test -s "$$file" || exit 1; done && \
	$(WRITE_SETTINGS) | cmp -s build/settings - && echo current),current)
include build/xllc.d
else
build/xllc: FORCE
endif
endif

.PHONY: FORCE build verify bench test clean install package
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
# Skip generator probes for cleanup, comparison and test selection.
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

FORCE:

# Verify the ordinary compiler generations inside each benchmark run.
bench: build/xllc
	python3 -B tests/bench.py

# The runner requests its prerequisites once. Finish explicitly requested
# builds first so parallel mixed goals cannot race a nested compiler recipe.
test: | $(filter build build/% bench install package,$(MAKECMDGOALS))
	python3 -B tests/run.py

clean:
	rm -rf build
