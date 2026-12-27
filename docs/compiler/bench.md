<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Compiler benchmark

Run from the repository root with the same LLVM, Clang and SDK settings used by Make.

```sh
make bench LLVM_BIN=/path/to/llvm/bin
make bench BENCH_RUNS=5 BENCH_ROOT=/path/to/common/stage-2/xllc.xlls BINDINGS_DIR=/path/to/common/bindings LIB_DIR=/path/to/common/lib
```

Make passes both `BINDINGS_DIR` (default `vendor/xllc-bindings/bindings/libc`) and `LIB_DIR` (default `vendor/xllc-lib/lib`) to all compiler generations. The benchmark uses the same explicit paths for workload inspection, translation and expansion checks. It compares each angled provider’s canonical path against its expected filename under the selected root, including the final `.xlls` suffix. The default is three consecutive samples of the compiler root. Use at least two. To compare revisions, keep one common workload and its includes fixed outside the changing source tree. Choose a linkable program supported by both Python and native translators. Run each revision on the same host with the same flags and tools. Make brings the ordinary compiler build up to date. Before timing, the runner verifies the [three shipping generations](../tooling.md#native-fixpoint) and fingerprints the final executable. Avoid concurrent compiler rebuilds in that checkout.

Each run prints a private directory under `build/bench/`. Its `fixpoint/` subdirectory retains the verification record, all three expansions against the selected binding directory and generation fingerprints. Sample directories hold individual tool logs, native reports, IR, bitcode, objects and executables. The final `record.json` includes the fixpoint record, revision when available, input hashes in visit order, target, tool versions, flags, commands, measurements and medians. Check the ordered source hashes and settings before comparing runs. Keep local paths and diagnostics private. A failed comparison leaves its artifacts for diagnosis. No speed threshold applies.

## Reading the results

- `wall_ns` measures each subprocess from launch through exit. Python build includes its Clang bitcode compilation. Native inspect and check write JSON, expand writes IR, and build writes verified bitcode. Each native command runs `build/xllc` with a separate report. Wall time includes report writing. The report's `phases_ns` measurements stop before that work. Medians are computed independently for every field.
- `peak_rss_bytes` converts each wait4 result to bytes using the host convention. This OS high-water mark can reflect descendants and is not a sum of simultaneous process memory. The native structural records separately include arena use and peak worker storage.
- `compile` independently feeds expanded IR to Clang with LLVM passes disabled. Its bitcode must match native build exactly. The native build timing already includes this work.
- `optimize` uses target-aware Clang `-O2 -S -emit-llvm` on native bitcode. `optimized_compile` feeds the optimized text back to Clang with LLVM passes disabled. Both raw and optimized bitcode go through the same Clang `-O0 -c` backend and separate link with `-Wl,-v`. This isolates the IR transformation from backend optimization. Python bitcode uses the same backend and link. For the default compiler workload, both resulting native executables must reproduce the verified IR. Custom workload programs are linked and left unexecuted.
- The [runner](../../tools/bench.py) counts static instructions in line-oriented LLVM IR. An SSA element count makes an alloca dynamic. Copies are direct memcpy and memmove calls including LLVM intrinsics. Scalarized operations contribute loads and stores instead. These counts do not measure executed instructions, bytes moved or runtime performance.

## Clang migration

The [K1 baseline](https://github.com/jacogr/xllc/issues/800) used `770370c`. For [K7](https://github.com/jacogr/xllc/issues/806), the compiler at `f058307` processed the same `src/xllc.xlls`, includes, version asset and libc catalogue at `63fba40`. Both compilers expanded the root to the same 4,055,443 bytes. Replaying the original assembler on that IR reproduced the saved K1 bitcode byte for byte.

These are separate native CLI processes on Darwin arm64 with Homebrew LLVM 22.1.8 and the active Xcode SDK. Run `check`, then `build` with a `.bc` destination, then `build` with a suffixless destination. Use `-I vendor/xllc-bindings/bindings/libc`, default O0, one warmup and five timed runs per command. Values are median wall milliseconds with the observed range in parentheses. Counts come from separate `--report` runs and include the tools directly invoked by xllc.

| Command | K1 tools → K7 tools | K1 ms | K7 ms | Median change |
|---|---|---:|---:|---:|
| Check | 1 → 1 | 492 (480–565) | 492 (483–517) | <1% |
| O0 bitcode | 1 → 1 | 489 (485–845) | 543 (536–554) | +11% |
| Executable | 3 → 2 | 1,126 (1,120–1,144) | 1,039 (1,027–1,324) | −8% |

**O0 bitcode regressed.** A separate comparison alternating the two binaries on the same host also showed a slowdown, from 522 to 543 ms (+4%). Replaying the reported O0 tool commands directly on identical IR took 163 ms for the old assembler and 191 ms for Clang. Clang check took 149 ms. Each tool ran once to warm up and nine more times in rotating order. The target-specific bitcode grew from 1,128,472 to 1,293,152 bytes. Check skips bitcode emission. Executables now compile IR straight to an object before linking. The small samples and variable host load limit the precision of these estimates.

[Baseline CI](https://github.com/jacogr/xllc/actions/runs/51534517454) and [post-migration CI](https://github.com/jacogr/xllc/actions/runs/51566491808) used the sources and tests of their respective revisions. These single runs include setup and scheduling differences. Use the fixed workload above for compiler comparisons.

| Host | Build job, seconds | Three generations, seconds | Test job, seconds | External bindings test step, seconds |
|---|---:|---:|---:|---:|
| Linux x86-64 | 16 → 10 | 5 → 4 | 149 → 187 | 143 → 171 |
| Linux arm64 | 18 → 15 | 6 → 5 | 171 → 182 | 165 → 173 |
| Darwin arm64 | 21 → 70 | 9 → 14 | paused | paused |

The Darwin job switched from Homebrew LLVM 20 to Homebrew LLVM 22, with 40 seconds in the install step. Both Linux hosts used Ubuntu Clang 21.1.8. All three builds passed bitcode verification and both [relocated package checks](../distribution.md#verify-a-master-build). Both Linux suites passed. Darwin functional checks ran locally. The additional Linux LLVM 23 job remained paused.

## Pre-adoption baseline

Three samples of `src/xllc.xlls` at [b44c702](https://github.com/jacogr/xllc/commit/b44c70210ee821000fd4bef28c1bc594ca9b05c1) on arm64 macOS 27.0.1. The 63 inputs totaled 541,715 bytes. A, B, C and both linked native variants reproduced 1,503,203 IR bytes with SHA-256 `1857e6fd131f4c1affc9fc03be5fba20176a371ce93fc9f00081409db255b66c`.

Python 3.14.2, Homebrew LLVM and Clang 22.1.8, Apple ld 27106.1, target `arm64-apple-darwin27.0.0`. Make supplied `-L/opt/homebrew/opt/ruby/lib` and both `-isysroot` and `--sysroot` pointing to the Xcode MacOSX.sdk. The optimized module recorded `arm64-apple-macosx27.2.0`. The bootstrap used the default Clang optimization level. The comparison used the explicit flags above.

| Operation | Median wall ms | Median peak RSS bytes |
|---|---:|---:|
| Python build including assembly | 698.05 | 41,566,208 |
| Native inspect | 41.68 | 4,407,296 |
| Native expand | 100.65 | 10,813,440 |
| Native check | 177.58 | 34,078,720 |
| Native build | 178.87 | 34,095,104 |
| Independent assembly | 73.80 | 34,144,256 |
| Raw code generation | 235.93 | 53,002,240 |
| Raw link | 130.15 | 49,217,536 |
| Clang IR optimization | 2,400.42 | 72,007,680 |
| Optimized assembly | 132.60 | 50,757,632 |
| Optimized code generation | 325.21 | 63,488,000 |
| Optimized link | 136.12 | 49,119,232 |

Native build spent a median 20.99 ms loading, 10.08 ms collecting, 0.12 ms resolving, 62.07 ms expanding, 75.68 ms assembling and 0.32 ms publishing. Its internal total was 169.47 ms. Permanent arena use was 557,936 of 598,016 reserved bytes. The largest observed worker used 12,736 arena bytes. Peak scratch capacity was 1,558 bytes.

| Static measure | Raw | After Clang O2 |
|---|---:|---:|
| Fixed allocas | 591 | 419 |
| Dynamic allocas | 0 | 0 |
| Block copy calls | 8 | 138 |
| Loads | 4,416 | 7,016 |
| Stores | 1,758 | 4,535 |
| IR bytes | 1,503,203 | 4,181,669 |
| Bitcode bytes | 422,296 | 949,520 |
| Object bytes | 358,552 | 485,504 |
| Executable bytes | 274,576 | 451,128 |

The compiler workload had no dynamic allocas. Use an isolated fixture before drawing conclusions about dynamic storage. These three samples capture one host and toolchain with normal filesystem caches. They provide no runtime comparison between the linked executables.
