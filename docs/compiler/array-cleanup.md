<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Array cleanup with trivial elements

**Historical measurements from before [EO6](https://github.com/jacogr/xllc/issues/1036).** Use [the original sources](https://github.com/jacogr/xllc/tree/3874124ddf0786e389a9971ca5fec2684913d89d) to reproduce them. The current array fixture uses an ordinary trait with an explicit method for every element type.

On Darwin arm64, LLVM 22.1.8 removed the integer element loop at `-O1` when the caller supplied a known null table. With a runtime table, the separately compiled provider still took a branch per element at `-O1`. At `-O3` it tested the table before the loop and skipped the entire traversal for null. All paths retained the backing release.

These are [TD3](https://github.com/jacogr/xllc/issues/940) observations from the emitted bitcode. The [table protocol](hook-bounds.md#passing-the-table) guarantees cleanup behavior independently of those optimizations.

## Correctness checks

The [client](https://github.com/jacogr/xllc/blob/3874124ddf0786e389a9971ca5fec2684913d89d/tests/suite/lifetime/array-evidence/client.xlls) uses the library's `%Array` and allocator, a fixture `%Buffer` with tracked bytes, and the [ownership ledger](https://github.com/jacogr/xllc/blob/3874124ddf0786e389a9971ca5fec2684913d89d/tests/suite/lifetime/ownership/owner_registry.xlls). The client and [provider](https://github.com/jacogr/xllc/blob/3874124ddf0786e389a9971ca5fec2684913d89d/tests/suite/lifetime/array-evidence/provider.xlls) compile the [same reverse traversal](https://github.com/jacogr/xllc/blob/3874124ddf0786e389a9971ca5fec2684913d89d/tests/suite/lifetime/array-evidence/cleanup.xlls) independently. The provider has no concrete element declarations from the client.

At each level, four shapes run through four routes. Mode 0 passes concrete evidence. Mode 1 forwards an incoming table locally. Mode 2 sends it to the provider. Mode 3 captures it in an array context, reads the length through an ordinary `%Length` table and destroys the array through the other table. The length must be three.

Each scenario issues IDs from 1, with all allocations live before cleanup. The ledger checks the address and live bit before each free, rejects duplicates, checks the release sequence and requires no remaining allocations. The four shapes account for 44 releases across 16 scenarios per level.

| Element | Expected releases per scenario |
|---|---|
| `i32` | Array backing 1 only |
| `%Buffer` | Byte allocations 4, 3, 2, then array backing 1 |
| `%Array(i32)` | Inner backings 4, 3, 2, then outer backing 1 |
| `ptr(%Buffer)` | Array backing 2 only during collection cleanup. The caller verifies the live buffer and byte 42 before releasing allocation 1 |

All scenarios passed at all three levels. A deliberate forward-order expectation failed on the buffer case. Restoring reverse order passed. The fixture also checks the unoptimized null operand, nested capture and forwarding ABI. No test requires a particular optimization.

## Loop and guard observations

Measured with the default three-generation XLLC build `0.0.261224.2141-fc75fb6` and Homebrew Clang, llvm-dis and lli 22.1.8. The table follows the exported functions and their callees, so the length is a runtime input. Only element traversal counts here. Inlined ledger searches and allocation checks are separate work.

| Entry point | `-O0` | `-O1` | `-O3` |
|---|---|---|---|
| `@integers` | Loop with per-element null test | No element loop or guard | No element loop or guard |
| `@buffers` | Loop with per-element test and indirect call | Reverse loop with inlined buffer cleanup, no table test | Same as O1 |
| `@nested` | Outer loop dispatches each inner array. Inner loop tests null per integer | Outer loop calls the shared array adapter directly. Its inner loop still branches per integer | Outer loop releases each inner backing. No integer loop or table guard |
| `@forward` and separate `@provider` | Loop compares and branches per element | Comparison before loop, branch per element | Null or zero length bypasses loop. Non-null loop retains indirect calls |
| `@context` | Mixed calls use two tables. Array adapter forwards the captured pointer | Direct array adapter call. Captured table comparison before loop, branch per element | Inlined array traversal with null or zero length bypass |

At O0 the loop computes the element address before the guard. On null it skips the slot address, load and call. At O1 the provider moves the element address calculation onto the non-null arm, but its countdown still runs on null. At O3 the provider combines the empty and null conditions on entry. The shared adapter likewise accepts dynamic captures even when one caller passes a constant inner context.

For the three-by-three nested input the O1 shared adapter still visits nine trivial leaves. The observed residual work is traversal at lower optimization levels. These results establish neither a timing benefit nor a general guarantee of elimination for other loop bodies, targets or LLVM versions.

## Reproduction

Select matching LLVM tools with `LLVM_BIN` and run `make build`, `make verify` and `make test TEST=lifetime/array-evidence KEEP=1`. In each printed case directory disassemble `work/client.bc` and `work/provider.bc` with `"$LLVM_BIN/llvm-dis" -o -` followed by the bitcode path. Inspect the entries above and follow `@array.release` and the generated array adapter where they remain out of line. Trace the length load, decrement, loop backedge, table comparison and both successors. Check which edge reaches the slot load and which reaches the backing release. The cases run the two bitcode files together with `lli --extra-module=provider.bc client.bc` without link-time optimization.
