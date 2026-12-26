<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# P4 · Sharing failure returns

**Retain one cleanup-free failure block per native function.** On the matched compiler input this removed 1,224 labels across 286 of 755 functions. Unoptimized Mach-O object `__TEXT` fell 5.30% with LLVM 16 and 5.50% with LLVM 22. Optimized text changed by at most 48 bytes. The timing samples do not establish an overall speedup.

## Which edges share a block

A boolean guard reserves its failure target before evaluating its condition. A nested fallible argument may emit the branch and define the target first. The [native emitter](../../stage-2/module/loops.xlls) records the name and whether it has been defined separately. Both live in the zero-initialized function emitter. Every success continuation remains distinct.

Each branch retains its own source location. Every propagation still splits flow and checks provisional transfers. The first failure block supplies the location for the shared return. A nonempty cleanup stack always gets a fresh target and inline cleanup. Explicit failure, ordinary returns and loop transfers keep their existing paths. Python is unchanged.

The [execution fixture](../../tests/suite/lifetime/results/shared_failure.xlls) distinguishes nested failure, enclosing comparison failure, two exits with a pending defer, a negated guard after that scope and success. Counters check evaluation and cleanup. The caller checks that failures preserve an output sentinel. The expansion test also checks the number of returns in a second function. LLVM assembly verifies label definitions and SSA dominance.

## Matched measurement

Compared `d0b5abe` with the same revision plus the P4 emitter change, before rebasing onto #350. Used [make bench](bench.md) on macOS arm64 with Python 3.14.2 and Homebrew LLVM/Clang 16.0.6 and 22.1.8. Each clean source archive built its own A and B and passed its own fixpoint. Each final B processed one common copy of the baseline compiler with the same embedded version. All four records agreed on the ordered 98 source paths and hashes. The table uses the common input, separate from the compilers' own fixpoint sizes.

The earlier [pre-Y6 comparison](native-plan.md#statistics-and-performance) removed 1,267 labels and 2,534 mappings. On this input generated labels went from 9,428 to 8,204 and source mappings from 119,161 to 116,713. The 2,448 fewer mappings correspond to two per removed block. The number of temporaries stayed at 29,624. Comparing all 755 raw function definitions on each toolchain found exactly one fewer `ret i1 false` per removed label in each changed function. The R7 helper `@edits.incoming` stayed byte-identical.

### Output bytes

Each cell gives baseline → P4. Object text uses the `__TEXT` column from macOS `size` on the benchmark objects. The optimized rows use Clang `-O2 -S -emit-llvm` followed by assembly and the same `-O0` object generation as the raw rows.

| LLVM | Form | Text IR | Bitcode | Object | Object `__TEXT` | Executable |
|---|---|---:|---:|---:|---:|---:|
| 16 | Raw | 2,904,165 → 2,871,336 | 844,392 → 829,944 | 713,760 → 687,760 | 490,355 → 464,367 | 529,296 → 512,768 |
| 16 | Optimized | 8,422,703 → 8,422,667 | 1,968,512 → 1,968,560 | 1,043,648 → 1,043,648 | 878,439 → 878,439 | 917,816 → 917,816 |
| 22 | Raw | 2,904,165 → 2,871,336 | 826,176 → 811,592 | 695,864 → 669,880 | 472,647 → 446,659 | 512,768 → 496,256 |
| 22 | Optimized | 7,873,109 → 7,872,302 | 1,812,544 → 1,812,448 | 949,056 → 949,008 | 785,603 → 785,555 | 835,496 → 835,496 |

Both revisions produced the same instruction counts for the following operations.

| Form | Fixed allocas | Dynamic allocas | Copies | Loads | Stores |
|---|---:|---:|---:|---:|---:|
| Raw, both versions | 1,138 | 0 | 18 | 9,132 | 3,265 |
| Optimized, LLVM 16 | 926 | 0 | 242 | 13,542 | 9,695 |
| Optimized, LLVM 22 | 890 | 0 | 240 | 13,417 | 9,235 |

### Wall time

Each column shows the median and observed range in milliseconds over three consecutive samples. Native build includes assembly. The independent assembly measurement checks identical bitcode. Times include process startup and normal filesystem caches.

| Step | LLVM 16 baseline | LLVM 16 P4 | LLVM 22 baseline | LLVM 22 P4 |
|---|---:|---:|---:|---:|
| Python build | 1386.4 (1342.0–1427.4) | 1346.3 (1336.9–1654.2) | 1383.8 (1366.2–1415.5) | 1410.1 (1408.4–1561.7) |
| Python code generation | 317.7 (308.3–318.9) | 307.3 (306.0–393.9) | 409.9 (395.4–420.2) | 417.7 (394.5–453.2) |
| Python link | 118.7 (118.2–149.2) | 122.2 (108.7–132.1) | 156.2 (142.5–160.1) | 139.3 (138.1–140.4) |
| Inspect | 78.8 (77.2–93.1) | 78.9 (78.1–105.6) | 79.5 (79.3–94.4) | 90.7 (80.8–96.5) |
| Expand | 219.3 (215.5–221.9) | 210.5 (208.9–217.3) | 217.7 (211.7–229.8) | 215.5 (213.7–224.4) |
| Check | 356.0 (333.9–436.5) | 373.1 (359.1–489.4) | 349.6 (347.7–350.1) | 353.6 (346.9–452.7) |
| Build | 350.8 (345.9–358.6) | 349.5 (327.4–385.4) | 349.9 (346.6–349.9) | 357.7 (349.2–375.5) |
| Assemble | 120.3 (119.6–125.9) | 115.1 (111.8–116.4) | 136.2 (134.0–137.5) | 125.5 (125.0–126.6) |
| Raw code generation | 318.0 (310.7–326.1) | 309.9 (300.5–316.0) | 409.0 (397.2–467.7) | 389.4 (386.3–411.1) |
| Raw link | 122.4 (110.4–134.7) | 119.3 (114.8–136.9) | 137.5 (135.1–153.9) | 137.5 (131.3–138.0) |
| Optimize | 3980.9 (3939.7–4521.8) | 3920.0 (3803.8–3937.3) | 4057.2 (4038.0–4201.1) | 3952.1 (3950.7–4846.3) |
| Optimized assemble | 259.3 (256.1–261.7) | 257.3 (255.2–266.8) | 249.4 (246.2–251.3) | 246.8 (235.5–330.3) |
| Optimized code generation | 548.9 (537.1–582.5) | 547.4 (547.0–551.8) | 572.5 (565.0–577.0) | 655.7 (612.6–740.7) |
| Optimized link | 122.8 (118.9–123.7) | 118.7 (117.8–124.1) | 139.2 (132.6–145.4) | 135.2 (133.0–229.2) |

Median peak RSS for native expansion went from 17,661,952 to 17,514,496 bytes on LLVM 16 and 17,645,568 to 17,547,264 on LLVM 22. Native build went from 46,235,648 to 45,498,368 bytes and 47,169,536 to 46,415,872 respectively. These are external high-water marks.

Independent assembly took less time in these runs, while LLVM 22 optimized code generation took longer. Native build ranges overlapped on both toolchains. This evidence supports shrinking the unoptimized output. Reusing any cleanup-bearing tail remains a separate [P5 review](https://github.com/jacogr/xllc/issues/339).
