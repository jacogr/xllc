# Level 1 owner cleanup

Historical measurements before [explicit memory management](../explicit-memory.md). Current compilers emit no owner guards.

Keep the [Level 1 change](https://github.com/jacogr/xllc/issues/404) for smaller unoptimized programs. It removes 439 of 444 guard sites in the measured inputs.

Use the existing state at each exit. Skip provisional parameters first. A possibly moved owner retains a move site for diagnostics, so test for ambiguity before interpreting that site. Keep the guard at such joins. Otherwise skip moved owners and reset and destroy live ones directly. Retain the flag allocation, activation and transfer stores. Reserve the guard temporary before selecting the path to preserve subsequent inspected flag names.

## Matched inputs

On Darwin arm64 with LLVM 22, compare the default three-generation compiler at `afd4d6e` with the same build changing only `src/module/owners.xlls`. Use the four [ownership fixtures](../../tests/suite/lifetime/ownership) below and a separate copy of the baseline compiler sources. In that copy mark `@buffer.destroy` with the then-current `&builtin destroy` and replace the local declaration and defer in `@include.guard` with `&own ~normalized: %Buffer = zeroinitializer`. Give both compilers the same version file, libc catalogue and source paths. This isolates guard selection from the choice between explicit and automatic cleanup.

For each input use `expand` for raw IR and `build` for bitcode. Compare `llc -O0 -filetype=obj` on that bitcode with `opt -O2` followed by `llc -O2 -filetype=obj`. Object sizes are bytes. The last two columns give the common counts of named SSA definitions in disassembled optimized IR and the common optimized object sizes.

| Input | Guards before → after | Raw IR bytes before → after | O0 object before → after | O2 definitions | O2 object |
|---|---:|---:|---:|---:|---:|
| owned_bindings | 18 → 0 | 25,476 → 23,115 | 8,472 → 8,280 | 424 | 6,872 |
| owner_moves | 26 → 0 | 30,787 → 26,629 | 10,136 → 9,488 | 383 | 7,168 |
| owner_parameters | 52 → 4 | 51,438 → 43,694 | 16,528 → 15,360 | 989 | 15,992 |
| owner_slots | 335 → 1 | 213,828 → 153,695 | 49,952 → 39,944 | 3,410 | 42,272 |
| Compiler copy | 13 → 0 | 4,179,381 → 4,177,624 | 938,360 → 938,200 | 85,497 | 812,992 |

After one warmup pair, alternate compiler order for ten pairs. Median wall time for expanding the compiler copy went from 365 to 363 ms. Building `owner_slots` in batches of five went from 105 to 102 ms per build. Ranges overlapped in both comparisons. Claim no speedup or optimized size benefit. For [MS4c](https://github.com/jacogr/xllc/issues/930), the single scratch buffer saves only 160 bytes at O0. Judge adoption separately on safety and readability.

## Exit checks

Match each baseline guard by function, live flag and branch destination through LLVM `mem2reg`. Compare its condition with the ordered inspection steps for that flag. All 237 available steps folded true and 202 moved steps folded false. The four tests in `@joined` and one in the slot fixture's `@generic` stayed dynamic. Compare the resulting loads and resets in order, including releases at entry and on acceptance. In `@prepare` failure evaluating the second argument still destroys the first source. Failure after entry skips it. In `@retry` the caller destroys both sources only if both attempts reject them.

Symbol inspection matched byte for byte for 69 symbols. All 79 owner rejection cases matched on exit status, streams and structured diagnostics. Each trace program returned 42 with raw and optimized bitcode from both compilers, including loop retries, replacement identities and acceptance followed by failure. Run `make test TEST=lifetime/guards` for the emission checks and `make test TEST=lifetime/ownership` for the traces. These checks cover the sampled control flow. They do not prove alias safety or justify removing the flags.
