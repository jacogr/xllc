# Copyright (c) 2026, 2027 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

COMPILER ?= build/xllc
PREFIX ?= /usr/local
export COMPILER LLVM_BIN TEST LIST PLAN MAKE STATS

# Apply release optimization only when turning final bitcode into an executable.
FINAL_FLAGS ?=
CLANG ?= $(if $(LLVM_BIN),$(LLVM_BIN)/)clang

# Select the platform once for both the compiler and its reproduction tests.
HOST_OS := $(shell uname -s)
XLLC_ROOT := stage-2/xllc.xlls
BINDINGS_DIR ?= vendor/xllc-bindings/bindings/libc
LLVM_BINDINGS_DIR ?= vendor/xllc-bindings/bindings/llvm
LIB_DIR ?= vendor/xllc-lib/lib
ifeq ($(HOST_OS),Darwin)
# Homebrew clang can point at a stale Command Line Tools SDK.
export SDKROOT ?= $(shell xcrun --show-sdk-path)
LDFLAGS += -isysroot "$(SDKROOT)" --sysroot="$(SDKROOT)"
else ifeq ($(HOST_OS),Linux)
# The Linux platform implementation targets glibc.
else
# Do not link the wrong errno accessor on an unknown host.
$(error Unsupported compiler host $(HOST_OS))
endif

# Both native generations use the same driver and SDK flags as Make.
export CLANG LDFLAGS XLLC_ROOT BINDINGS_DIR LLVM_BINDINGS_DIR LIB_DIR

# Keep a root with spaces as one explicit prerequisite before either graph exists.
empty :=
space := $(empty) $(empty)
prerequisite = $(subst $(space),\$(space),$(1))
ROOT_PREREQUISITE := $(call prerequisite,$(XLLC_ROOT))

# Track the actual executables when available, including tool replacements on PATH.
# Resolve one file per call so paths containing spaces stay together.
tool_path = $(shell path=$$(command -v "$(1)" 2>/dev/null) && test -f "$$path" && printf '%s' "$$path")
PYTHON_TOOL := $(call tool_path,python3)
CLANG_TOOL := $(call tool_path,$(CLANG))

# The first target owns the three translations and links, even under parallel Make.
# All three translations use the same two module roots.
INTERMEDIATES := build/stage-1/xllc.bc build/stage-1/xllc build/stage-2/xllc.bc build/stage-2/xllc build/xllc.bc
NATIVE_STATS = $(if $(filter 1,$(STATS)), --stats)
build/xllc: Makefile stage-1/xllc.py $(ROOT_PREREQUISITE) build/version.txt \
		$(call prerequisite,$(PYTHON_TOOL)) $(call prerequisite,$(CLANG_TOOL))
	@# A source archive or nonrecursive clone may have an empty gitlink directory.
	@test -d "$$BINDINGS_DIR" || { echo "Missing bindings at $$BINDINGS_DIR. Run git submodule update --init --recursive or set BINDINGS_DIR to an existing catalogue." >&2; exit 1; }
	@test -f "$$LLVM_BINDINGS_DIR/bit.xlls" || { echo "Missing LLVM bindings. Run git submodule update --init --recursive or set LLVM_BINDINGS_DIR." >&2; exit 1; }
	@test -f "$$LIB_DIR/array.xlls" && \
	test -f "$$LIB_DIR/array_type.xlls" && \
	test -f "$$LIB_DIR/buffer.xlls" && \
	test -f "$$LIB_DIR/bytes.xlls" && \
	test -f "$$LIB_DIR/collections/index.xlls" && \
	test -f "$$LIB_DIR/collections/index_slot.xlls" && \
	test -f "$$LIB_DIR/collections/index_type.xlls" && \
	test -f "$$LIB_DIR/collections/string_set.xlls" && \
	test -f "$$LIB_DIR/encoding/decimal.xlls" && \
	test -f "$$LIB_DIR/encoding/hex.xlls" && \
	test -f "$$LIB_DIR/encoding/json_reader.xlls" && \
	test -f "$$LIB_DIR/reader.xlls" && \
	test -f "$$LIB_DIR/endian.xlls" && \
	test -f "$$LIB_DIR/encoding/json.xlls" && \
	test -f "$$LIB_DIR/encoding/utf8.xlls" && \
	test -f "$$LIB_DIR/fmt.xlls" && \
	test -f "$$LIB_DIR/hashing/fnv1a.xlls" && \
	test -f "$$LIB_DIR/memory/arena.xlls" && \
	test -f "$$LIB_DIR/memory/heap.xlls" && \
	test -f "$$LIB_DIR/size.xlls" && \
	test -f "$$LIB_DIR/slice.xlls" && \
	test -f "$$LIB_DIR/str.xlls" || { echo "Missing xllc-lib sources. Run git submodule update --init --recursive or set LIB_DIR to the lib directory from the pinned archive."; exit 1; }
	@mkdir -p build/stage-1 build/stage-2
	@$(RM) build/settings build/fixpoint/record.json build/reproduction/record.json
	python3 stage-1/xllc.py build "$$XLLC_ROOT" -I "$$BINDINGS_DIR" -I "lib=$$LIB_DIR" -I "llvm=$$LLVM_BINDINGS_DIR" -o build/stage-1/xllc.bc
	"$$CLANG" $(LDFLAGS) build/stage-1/xllc.bc -o build/stage-1/xllc
	build/stage-1/xllc build --no-config "$$XLLC_ROOT" -I "$$BINDINGS_DIR" -I "lib=$$LIB_DIR" -I "llvm=$$LLVM_BINDINGS_DIR" -o build/stage-2/xllc.bc --depfile build/xllc.d --dep-target build/xllc$(NATIVE_STATS)
	"$$CLANG" $(LDFLAGS) build/stage-2/xllc.bc -o build/stage-2/xllc
	build/stage-2/xllc build --no-config "$$XLLC_ROOT" -I "$$BINDINGS_DIR" -I "lib=$$LIB_DIR" -I "llvm=$$LLVM_BINDINGS_DIR" -o build/xllc.bc$(NATIVE_STATS)
	# Publish a complete executable first and mark the generation current last.
	set -e; \
	settings=; binary=$$(mktemp build/xllc.XXXXXX); \
	trap 'rm -f "$$binary" "$$settings"' EXIT; \
	trap 'exit 1' HUP INT TERM; \
	settings=$$(mktemp build/settings.XXXXXX); \
	"$$CLANG" $(LDFLAGS) $(FINAL_FLAGS) build/xllc.bc -o "$$binary"; \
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
	$(call quote,LLVM_BINDINGS_DIR=$(LLVM_BINDINGS_DIR)) $(call quote,LIB_DIR=$(LIB_DIR)) $(call quote,LLVM_BIN=$(LLVM_BIN)) \
	$(call quote,CLANG=$(CLANG)) $(call quote,LDFLAGS=$(LDFLAGS)) $(call quote,python=$(PYTHON_TOOL)) \
	$(call quote,FINAL_FLAGS=$(FINAL_FLAGS)) bootstrap=clang native=clang $(call quote,clang=$(CLANG_TOOL))

# Never load absolute prerequisites from a different checkout or incomplete build.
# Verification and cleanup work even if the previous graph is unreadable.
SELECT_ONLY := $(strip $(LIST) $(filter 1,$(PLAN)))
PREPARE := $(filter-out clean verify $(if $(SELECT_ONLY),test),$(or $(MAKECMDGOALS),build))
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

# Install only the compiler. Applications supply their own bindings.
install: build/xllc
	install -d "$(DESTDIR)$(PREFIX)/bin"
	install -m 755 build/xllc "$(DESTDIR)$(PREFIX)/bin/xllc"

# Stage the same final executable as install, reusing an up-to-date build.
package: build/xllc
	python3 tools/package.py

# Skip the version probe for cleanup, comparison and test selection.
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

endif

# Standalone asset refreshes can share a timestamp with the previous compiler.
build/version.txt:
	@$(RM) build/settings
	sh tools/build-info.sh

FORCE:

# Verify the ordinary compiler generations inside each benchmark run.
bench: build/xllc
	python3 -B tools/bench.py

# Provide project tools as data. Selection and previews need no built artifacts.
JOBS ?= 1
tool_bin = $(if $(LLVM_BIN),$(LLVM_BIN)/)
# Make's abspath splits a single path containing spaces into separate words.
test_path = $(if $(filter /%,$(firstword $(1))),,$(CURDIR)/)$(1)
export TEST_XLLC := $(call test_path,$(COMPILER))
test: $(if $(SELECT_ONLY),,build/xllc)
	@python3 -B tests/run.py tests/suite --artifacts build/tests --jobs "$(JOBS)" \
		-D host_os="$(HOST_OS)" -D root="$(CURDIR)" -D xllc="$(CURDIR)/tests/isolated-xllc.sh" -D raw_xllc="$(TEST_XLLC)" -D bootstrap="$(CURDIR)/stage-1/xllc.py" \
		-D llvm_bindings="$(call test_path,$(LLVM_BINDINGS_DIR))" -D bindings="$(call test_path,$(BINDINGS_DIR))" -D lib="$(call test_path,$(LIB_DIR))" \
		-D clang="$(or $(CLANG_TOOL),$(CLANG))" -D lli="$(tool_bin)lli" -D opt="$(tool_bin)opt" -D dis="$(tool_bin)llvm-dis" \
		--filter "$(TEST)" $(if $(LIST),--list) $(if $(filter 1,$(PLAN)),--plan) $(if $(filter 1,$(KEEP)),--keep)

# Opt in explicitly. The normal suite neither discovers nor runs the failing controls.
.PHONY: test-asan test-asan-leaks
asan_suite = ASAN_LEAKS=$(if $(filter test-asan-leaks,$@),1,0) python3 -B tests/run.py $(1) \
	--artifacts build/tests --jobs "$(JOBS)" $(if $(filter 1,$(KEEP)),--keep) \
	-D xllc="$(CURDIR)/tests/isolated-xllc.sh" -D raw_xllc="$(TEST_XLLC)" -D llvm_bindings="$(call test_path,$(LLVM_BINDINGS_DIR))" -D bindings="$(call test_path,$(BINDINGS_DIR))" -D lib="$(call test_path,$(LIB_DIR))" \
	-D opt="$(tool_bin)opt" -D lli="$(CURDIR)/tools/run-asan.sh"

# Require the selected runtime to diagnose each known error before accepting traces.
test-asan test-asan-leaks: build/xllc
	@$(call asan_suite,tests/sanitizers/controls)
	@$(if $(filter test-asan-leaks,$@),$(call asan_suite,tests/sanitizers/leaks))
	@$(call asan_suite,tests/suite/lifetime/ownership)

clean:
	rm -rf build .xllc-cache
