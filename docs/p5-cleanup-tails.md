<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# P5 · Ordinary cleanup tails

**Retain [P4](p4-failure-returns.md) after the [P5 review](https://github.com/jacogr/xllc/issues/339).** Repeated ordinary cleanup now occurs in the compiler. Sharing saved 620 bytes of unoptimized object text in a self-build, but added 192 bytes at direct `-O2` and increased the size of every cleanup entry. Revisit only if ordinary cleanup volume or generated code costs change materially.

## Remeasurement at 927de96

Of 1,050 definitions, 23 contained both `&defer` and `&try`. We grouped nonempty `try_failure` events in symbol inspection by function and ordered cleanup action IDs. Thirteen functions had repeated stacks across 53 failures. Each stack held one unconditional defer. The largest groups were `@include.guard` (11), `@callback.match` (8), `@operations.collect` (7) and `@inspect.json.specialized` (7). Only those 13 functions changed in the matched IR. Sharing removed 40 duplicate calls and labels. No compiler function needed a branch to a shorter shared tail.

Two clean builds from `927de96` used Python 3.14.2 and LLVM/Clang 22.1.8 on macOS arm64. One used P4. A private native prototype repeated the [pilot algorithm](#what-the-pilot-tested), keeping filtered chains, owners and inspection inline. Both passed `make verify`. Both ran [the benchmark](bench.md) with `BENCH_RUNS=3` on one shared source archive and on the same [fixture](../tests/fixtures/bench/cleanup_tails.xlls). All three trees used `XLLC_BUILD_VERSION=261224.1547-927de96` and the same absolute `BINDINGS_DIR` at libc revision `9de636f`. Ordered paths and hashes matched for all 133 compiler inputs, including nine binding files, and for the one-file fixture.

| Matched workload, P4 → P5 | Calls | Labels | Conditional branches | Unconditional branches | Mappings | IR bytes |
|---|---:|---:|---:|---:|---:|---:|
| Compiler | 6,456 → 6,416 | 11,955 → 11,915 | 6,515 | 2,991 | 169,339 → 169,059 | 4,165,690 → 4,162,937 |
| Fixture | 43 → 31 | 54 → 50 | 27 | 4 → 5 | 659 → 570 | 8,616 → 7,725 |

### Separating output savings from implementation cost

Rows pair the emitter with the source it compiled. Sizes are bytes. Direct object columns measure Mach-O `__TEXT` after compiling the indicated bitcode with Clang. Compare rows 1 and 2 for the same workload, 1 and 3 for the gross cost of implementing the cache, and 1 and 4 for the net self-build result.

| Emitter | Compiler source | IR | Bitcode | Direct `-O0` | Direct `-O2` |
|---|---|---:|---:|---:|---:|
| P4 | P4 | 4,165,690 | 1,334,704 | 632,407 | 613,737 |
| P5 | P4 | 4,162,937 | 1,333,760 | 631,255 | 613,685 |
| P4 | P5 | 4,171,413 | 1,336,160 | 632,939 | 613,981 |
| P5 | P5 | 4,168,660 | 1,335,216 | 631,787 | 613,929 |

Direct `-O2` saved 52 bytes on identical inputs. The cache implementation cost 244 bytes before sharing, leaving a net increase of 192 bytes. Adding a label and definition flag before the filter grew `%Cleanup` from 432 to 448 bytes, measured by compiling a one-entry GEP with the arm64 target layout. The benchmark’s separate optimized IR and `-O0` backend path reduced matched compiler text from 1,091,249 to 1,090,961 bytes. Its optimized IR fell from 11,099,171 to 11,096,629 bytes and bitcode from 2,533,712 to 2,533,120 bytes.

Fixture bitcode fell from 4,416 to 4,160 bytes and raw text from 1,916 to 1,676 bytes. Optimized text stayed at 8 bytes. Exposing the three cleanup functions as in the original pilot reduced direct `-O2` text from 296 to 264 bytes. A separate port of the experiment to `7277a88` reproduced identical 2,873,650-byte compiler IR across 98 matched inputs. Each historical fixture expansion matched its current counterpart byte for byte.

### Checks and timing

All raw and optimized fixture runs returned 42. The raw and optimized compilers built from the common source reproduced P4 IR. Cleanup inspection matched for all 23 candidates. Focused checks covered nested propagation into a pending target, owner fallback, conditional defers, result publication and source mappings for a deferred operand and a later guard.

Separate wall-time samples replayed the benchmark’s expand and build commands six times per emitter, alternating which ran first and checking each output against the benchmark bytes. Medians and ranges in milliseconds overlap. These measurements establish no speed advantage.

| Input | P4 expand | P5 expand | P4 build | P5 build |
|---|---:|---:|---:|---:|
| Compiler | 361.99 (346.70–423.29) | 404.73 (345.83–548.54) | 678.50 (565.67–732.77) | 676.20 (568.93–808.11) |
| Fixture | 14.67 (9.30–27.40) | 17.19 (14.10–30.66) | 103.83 (72.97–126.15) | 117.73 (100.88–245.52) |

## Original pilot at 7277a88

The [R7 review](r7-pilot.md) retained only `@edits.incoming` for clarity. Its one `&try` and successful return provide no repeated failure exit. Broader cleanup conversion, ownership changes and one-block-per-registration lowering remain deferred.

### What the pilot tested

The private native prototype reserved a failure label on the newest ordinary registration only when a propagation needed it. A nested call could define the target before the enclosing guard. Repeated exits with the same registration reused that block. On a miss it emitted newer calls in reverse order, then jumped to the nearest already emitted suffix or returned false. An inner-first exit ran the whole stack inline. Any owner in the chain disabled sharing. Every edge still split flow and validated transfers. The prototype left Python, successful returns, loop exits and explicit failures alone.

The fixture checks the status and sentinel on failure, late mutable reads, nested argument effects, a saved SSA value local to an arm, reverse order and exactly-once calls. In `@outer`, the newer pair jumped to the earlier outer block. In `@inner`, an exit after the arm could never use its saved SSA value. In `@single`, three registrations and one failing guard still generated one straight-line failure block. Separate pilot tests covered nested propagation while a target was pending, an ordinary defer above an owner, and LLVM diagnostics mapped to a deferred argument and a later guard.

### Matched inputs

The baseline was `7277a88`. On macOS arm64 with Python 3.14.2 and Homebrew LLVM/Clang 16.0.6 and 22.1.8, each revision built its own compiler from clean source. Each final B compiled the same 98 baseline inputs and the same one-file fixture in separate [benchmark](bench.md) runs. Ordered input paths and hashes matched. Both toolchains passed fixpoint and reproduction for the pilot. All raw and optimized fixture executables returned 42.

Counts are for complete raw modules. Arrows run from P4 to the pilot. Calls include nested arguments and the observer. Branches separate conditional and unconditional transfers.

| Input | Calls | Labels | Conditional | Unconditional | Mappings | IR bytes |
|---|---:|---:|---:|---:|---:|---:|
| Compiler, both | 4,497 | 8,214 | 4,485 | 2,001 | 116,811 | 2,873,650 |
| Fixture | 43 → 31 | 54 → 50 | 27 → 27 | 4 → 5 | 659 → 570 | 8,616 → 7,725 |

The three cleanup functions emitted 25 → 17 calls to `@record` and 6 → 2 calls to `@late`. The extra unconditional branch connects the newer pair to the outer cleanup. The single-exit function still had six static calls across its success and failure paths.

### Artifact sizes

All values are bytes. Object text is the Mach-O `__TEXT` column from `size`. Optimized benchmark objects use the harness's Clang `-O2` IR followed by assembly and `-O0` code generation.

| Input | LLVM | Raw bitcode | Raw object text | Optimized IR | Optimized bitcode | Optimized object text |
|---|---:|---:|---:|---:|---:|---:|
| Compiler, both | 16 | 830,528 | 464,739 | 8,427,672 | 1,969,552 | 878,907 |
| Compiler, both | 22 | 812,140 | 446,999 | 7,877,387 | 1,813,520 | 785,967 |
| Fixture | 16 | 3,732 → 3,480 | 2,032 → 1,792 | 352 → 352 | 1,600 → 1,600 | 8 → 8 |
| Fixture | 22 | 3,896 → 3,640 | 1,916 → 1,676 | 463 → 463 | 1,952 → 1,952 | 8 → 8 |

Clang folded the closed fixture to a constant return. A separate direct `-O2` check exported `@outer`, `@inner` and `@single` to keep their bodies observable. Object text then fell from 281 to 257 bytes on LLVM 16 and from 296 to 264 on LLVM 22. Those modest savings depend on the fixture's repeated exits.

### Compiler implementation cost

Building each revision from **its own sources** increased fixpoint IR from 2,873,650 to 2,878,799 bytes. The cached label and flags increased `%Cleanup` from 392 to 416 bytes on this target, including registrations that never shared an exit.

| LLVM | B bitcode | Direct `-O0` object text | Direct `-O2` object text |
|---|---:|---:|---:|
| 16 | 830,528 → 831,752 | 464,739 → 465,207 | 462,115 → 462,207 |
| 22 | 812,140 → 813,324 | 446,999 → 447,443 | 445,515 → 445,727 |

### Timing variation

External wall time in milliseconds, median (minimum–maximum) across three consecutive samples per input and revision. Native build includes assembly. The observed ranges and inconsistent changes across toolchains give no reliable overall speedup.

| Input | LLVM | P4 expand | Pilot expand | P4 build | Pilot build |
|---|---:|---:|---:|---:|---:|
| Compiler | 16 | 216.38 (212.33–281.91) | 212.72 (208.11–215.55) | 339.22 (338.50–357.70) | 335.69 (329.80–340.22) |
| Compiler | 22 | 215.65 (209.91–223.56) | 215.29 (207.42–219.62) | 364.37 (337.94–434.03) | 341.04 (332.31–350.83) |
| Fixture | 16 | 7.68 (6.29–7.87) | 6.26 (5.92–6.54) | 31.50 (29.76–45.32) | 28.92 (28.71–29.15) |
| Fixture | 22 | 6.43 (6.27–7.02) | 6.88 (6.72–7.02) | 31.95 (31.45–32.47) | 32.48 (31.30–32.51) |

## Repeating the historical comparison

The repository retains the fixture and measurements. The private prototype was not adopted. The historical compiler requires the original address shorthand. Use a candidate based on `7277a88` for this comparison. Use a fresh source archive for each compiler, a separate common baseline archive and the same absolute fixture path. Set `LLVM_BIN` to the chosen LLVM bin directory. From the repository root, run the following once for each toolchain in a fresh directory under `build`.

```sh
mkdir -p build
work=$(mktemp -d "$PWD/build/p5.XXXXXX")
fixture="$work/cleanup_tails.xlls"
git show 0f81401:tests/fixtures/bench/cleanup_tails.xlls >"$fixture"
export XLLC_BUILD_VERSION=261221.1511-7277a88
mkdir "$work/common"
git archive 7277a88 | tar -xf - -C "$work/common"
(cd "$work/common" && sh tools/build-info.sh)
# Optionally set CANDIDATE to a revision using the historical syntax.
for rev in 7277a88 ${CANDIDATE:+"$CANDIDATE"}; do
    mkdir -p "$work/$rev"
    git archive "$rev" | tar -xf - -C "$work/$rev"
    (cd "$work/$rev" && make bench BENCH_RUNS=3 BENCH_ROOT="$work/common/src/xllc.xlls")
    (cd "$work/$rev" && make bench BENCH_RUNS=3 BENCH_ROOT="$fixture")
done
```

Compare ordered `sources` in the printed `record.json` files. Use the per-sample `expand.json` expansion counters, count call and branch instructions in `raw.ll`, and run `size` on `raw.o` and `optimized.o`. Check the fixture executables for exit status 42. For the external-linkage check, change only `define internal i1` to `define i1` on the three named functions in a copy of `raw.ll`. Compile that copy with the recorded Clang and SDK flags and `-O2 -c`. Measure implementation overhead separately by compiling the disk-built compiler bitcode directly with `-O0 -c` and `-O2 -c`. Use `build/bootstrap/b.bc` for baseline `7277a88` and `build/stage-2/xllc.bc` for current candidates.
