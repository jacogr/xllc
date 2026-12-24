<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Clang migration and target selection

This is a delivery plan. See [tooling](tooling.md) for the current CLI and
[driver](driver.md) for the existing build and publication contracts.

K replaces assembly and code generation with one Clang driver. W2c uses it
with the explicit Wasm profile already delivered by [W2a](https://github.com/jacogr/xllc/pull/792)
and [W2b](https://github.com/jacogr/xllc/pull/794). GT generalizes target
selection independently. Neither the general profile registry nor root header
discovery blocks Wasm.

## Delivery order

Review each gate before starting its dependants. Keep every intermediate
revision buildable from source. Update the tests, reports and user guidance
for each changed command in the same PR.

| Issue | Requires | Delivery and review |
|---|---|---|
| [K1](https://github.com/jacogr/xllc/issues/800) | — | Establish toolchain contract and baseline. Review verification evidence on all three hosts. |
| [K2](https://github.com/jacogr/xllc/issues/801) | K1 | Move both Python output paths to Clang. |
| [K3](https://github.com/jacogr/xllc/issues/802) | K1 | Introduce shared IR invocation and diagnostics through native check. |
| [K4](https://github.com/jacogr/xllc/issues/803) | K2, K3 | Switch O0 bitcode. Review three-generation fixpoint on all hosts. |
| [K5](https://github.com/jacogr/xllc/issues/804) | K4 | Move remaining outputs. Review invocation counts, SDK isolation and publication. |
| [K6](https://github.com/jacogr/xllc/issues/805) | K5 | Remove assembler dependencies in build, tests, CI and packaging. |
| [K7](https://github.com/jacogr/xllc/issues/806) | K6 | Review compatibility, timings and release requirements. |
| [W2c](https://github.com/jacogr/xllc/issues/762) | K5, W2b | Check and compile explicit Wasm. Review object and ABI evidence. |
| [W3](https://github.com/jacogr/xllc/issues/763) | W2c, external recipe | Freestanding Wasm linking with explicit imports and exports. |
| [GT1](https://github.com/jacogr/xllc/issues/807) | K5 | Static profiles and aliases. Review layout evidence and normalization. |
| [GT2](https://github.com/jacogr/xllc/issues/808) | GT1 | Root discovery. Review passthrough and source conflicts. |
| [GT3](https://github.com/jacogr/xllc/issues/809) | GT2 | Exact target guards and opaque expansion. |
| [GT4](https://github.com/jacogr/xllc/issues/810) | GT3 | Forward general targets. Review host linking, failures and foreign isolation. |

After the K5 review, **K6, W2c and GT1 can run in parallel**. Keep the
shared invocation and SDK arguments in K5. W2c owns the explicit Wasm
command path. GT1 starts with profile data and tests. Coordinate changes to
shared driver fixtures with [T](testing-plan.md). If GT lands first, keep the
Wasm command gate until W2c. If W2c lands first, preserve its behavior in GT.

## K · One Clang path

Use upstream Clang 21+ and tested Apple Clang families. Establish support
with real verification tests, including malformed syntax and parseable IR
with a dominance violation. Do not equate Apple product numbering with an
upstream LLVM release. Identify the compiler from the real invocation where
needed (for example via `-Xclang -v`). Admit newer upstream versions under
the same contract. Fail clearly on unsupported or unidentifiable tools before
publication. No separate version, capability or layout query, cache, backend
switch or previous XLLC binary.

Resolve one executable via `CLANG`, then `LLVM_BIN/clang`, then PATH. Reuse
the process, workspace and mapping machinery. Feed expanded text through
stdin with `-x ir -`. Confirm these forms in K1 on supported hosts.

| Request | Driver work |
|---|---|
| Inspect or expand | No external tool |
| Check | One verification, `-O0 -c -emit-llvm -Xclang -emit-llvm-only -Xclang -disable-llvm-passes`, no published artifact |
| Unoptimized bitcode | One compilation, `-O0 -c -emit-llvm -Xclang -disable-llvm-passes -o -` |
| Optimized bitcode or LLVM text | One compilation with requested level, `-emit-llvm` and `-c` or `-S` |
| Object or assembly | One compilation with `-c` or `-S` |
| Native executable | Compile object once, then link separately |

Raw expansion retains ordinary LLVM bytes. Compiled artifacts are target
specific even at O0. The reproducibility check compares stage-2 and final
bitcode from identical toolchain settings. Retire the universal byte comparison
against llvm-as. Keep independent direct Clang reproduction, negative controls,
provenance and expansion checks.

Python stays native and build-only. Migrate direct output, stdout and depfile
publication together. During K2 the two native generations still share their
old path. Switch both at K4. Keep `make` building stage-1, stage-2 and final
from source and `make verify` comparing the last two. Before general target
support, reject authored targets or layouts that a compiled route cannot honor
safely. Never silently compile foreign IR as native.

Preserve stderr in full. Find the first real diagnostic even after banners or
SDK warnings. Translate mapped byte positions, preserve unlocated verifier
errors as `llvm_rejected_ir` and distinguish launch, toolchain, backend and
link failures. Keep successful checks quiet. Stage outputs until tool success
and stream finalization. Retain the previous output on failure. Report real
check or compile timing and separate linking. Keep expanded IR, actual products
and stderr under `--save-temps`. Remove fictitious assembly phases and files.

Keep one fixture preparation per program and reuse products across modes.
Remove obsolete assembler handoff assertions with reasons. Keep independent
test tools where they exercise real contracts. Test clean builds, verification
and packages without llvm-as. CI Build remains bootstrap plus verification.
Functional tests stay in CI Test. Compare K1 and K7 timings on equivalent
inputs without expanding the CI matrix.

## W2c · Explicit Wasm

Keep the existing `--target=wasm32-unknown-unknown` selection, mapped header,
guard and report semantics. Use the same Clang 21+ contract for check, O0 and
optimized bitcode, LLVM text, assembly and object generation where supported.
Forward the exact triple. Isolate host SDK, deployment flags, startup objects
and libc. Preserve diagnostic mapping and failed destinations. Reject executable
output before a tool launch until W3 handles it.

Reuse W2b's 4-byte pointer, 16-byte i128 alignment, 32-byte struct stride
and 64-byte pair checks across text and bitcode. Check indexing, generic
layout forwarding and unchanged i64 slice lengths. Inspect a real Wasm object
and compare with the [external consumer](https://github.com/jacogr/xllc-bindings-web/issues/1).
Review before freestanding linking. Browser tests stay in the web repository.

## GT · General targets

### GT1 · One profile, three states

Reuse `triple`, `os`, `arch`, `pointer_width` and `layout`. Implicit native
keeps an empty triple and known host properties. Registered explicit profiles
have a normalized triple and known properties. Opaque profiles retain their
triple and leave the other fields empty. An empty OS alone must never trigger
native defaults. Wasm's literal OS value `unknown` is a known value.

The internal registry uses one static layout per supported ABI. Run
`make test TEST=native_profiles` to compare the three native layouts below
and W2b's Wasm layout against the selected Clang. Apple Clang 21 and upstream
Clang 22 agreed on all four. Only the test queries layouts. Review any drift
before changing a profile. A static comparison cannot attest to an arbitrary
vendor backend.

| Profile | LLVM layout |
|---|---|
| Darwin arm64 | `e-m:o-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-n32:64-S128-Fn32` |
| Linux GNU aarch64 | `e-m:e-p270:32:32-p271:32:32-p272:64:64-i8:8:32-i16:16:32-i64:64-i128:128-n32:64-S128-Fn32` |
| Linux GNU x86_64 | `e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128` |

Normalize CLI, source and guard spellings with one small routine.

- For x86_64 and aarch64, expand omitted vendors in Linux GNU and musl
  spellings to `unknown`. Preserve `pc`. GNU profiles can share a layout
  without making distinct normalized triples equal. Keep musl and unspecified
  Linux environments opaque to avoid silently choosing glibc declarations.
- For versioned Apple macOS ARM64, normalize `aarch64` to `arm64` and
  `macos` to `macosx`. Pad one to three decimal components to three.
  Thus `aarch64-apple-macos14.4` becomes `arm64-apple-macosx14.4.0`.
  Never guess a deployment version or translate Darwin kernel numbers.
- Forward other triples unchanged as opaque. Keep the original spelling
  for diagnostics. There is no `--target=native` shortcut.

### GT2 · Select once at the root

In `@module.load`, scan the loaded root bytes before registry discovery and
include descent. Reuse scanner tokens and temporary spans. Accept comments,
LLVM whitespace, adjacent or multiline assignments and any order of
`source_filename`, `target triple` and `target datalayout`. Skip the filename
for selection. Stop at the first other construct, including any XLLC directive.
Use the final assignment of each kind in a standalone LLVM header. Discovery
does not consume output bytes or register duplicate sites in collection.

1. Prefer the CLI triple, then the effective root triple, then implicit native.
   Two explicit selections must agree after normalization.
2. A layout alone never selects a target. Compare authored layouts exactly
   against known layouts. For opaque targets preserve authored layouts in
   inspect and expand, and reject check/build when the layout cannot be
   validated. Never silently replace a conflicting layout.
3. Freeze selection before guards. Inactive branches have no effect. Late
   directives and active dependencies cannot select or change the target.
   Retain W2b's matching relocation, conflict locations and duplicate rejection
   for composed sources. Do not silently retarget an implicit native build.

Preserve untouched standalone LLVM bytes, comments, line endings and mappings.
Use the selected spelling for compilation when normalization is necessary.
Never emit an empty layout or inject native defaults into raw expansion.
Keep existing module sites, fragments and omissions. No persistent source
header, second whole-module walk or per-dependency discovery scan. Defer
cross-source header coalescing and filename reconciliation. Includes still
require compatible fragments.

### GT3 · Exact guards

`&cfg(target = "x86_64-linux-musl")` matches the explicit normalized triple
`x86_64-unknown-linux-musl` from the CLI or root. Implicit native matches
no target string, even on a similar host. Accept syntactically valid nonempty
opaque names. No wildcards or version comparisons. Python only needs to
recognize the guard and take the implicit native result.

On opaque profiles, diagnose an evaluated guard that needs unavailable OS,
architecture or pointer width at the guard. Keep ordinary LLVM lowering,
including GEP-based size and alignment expressions, independent of those
queries. Inspect and expand remain tool-free.

### GT4 · Compilation and linking

Forward explicit normalized triples through every relevant invocation.
Diagnose unsupported backends and unexpected triple overrides without rejecting
ordinary triple-less modules. Keep target and deployment overrides out of
generic flags. Support check, bitcode, LLVM text, assembly and object output
as the backend permits.

Derive native link eligibility from implicit native selection or a registered
profile matching host OS and architecture under the current GNU/macOS registry.
Revisit this test before registering other ABIs on those hosts. Apply the
Darwin SDK only to compatible Darwin targets. Pass the same explicit version
to compilation and linking and verify both artifacts. With no explicit triple,
leave deployment defaults to Clang. Reject unsupported executable requests
before launching tools and suggest object output. W3 owns its separate
freestanding link route. Shared and static library packaging remain future work.
