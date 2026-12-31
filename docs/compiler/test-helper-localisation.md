<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Localising failures in test helpers

This plan extends [native inline tests](inline-tests.md). In Ragnaröx PVM tests,
a rejection at `&try @check.results(...)` previously reported only a false
result. The [native consumer results](#native-consumer-results) show the
failed predicate, its evaluated operands and the path back to the selected
test. Test identity, execution order, stdout/stderr handling, interrupted
case accounting and exit status stay the same. No
automatic rerun, debug information, new syntax or switches are required.

```llvm
define private i1 @check.value(i64 %value) {
    &ret icmp eq i64 %value, 42
}

define internal i1 @check.results(i64 %value) {
    &ret @check.value(%value)
}

&test "results match" {
    &try @check.results(41)
}
```

The test heading keeps its own location. The first detailed location points
to the comparison in `@check.value` with actual 41 and expected 42. Follow
with the return in `@check.results` and the test's expectation. Resolve files
and excerpts from the original spans. Add structured JSON evidence for the
predicate, typed operands, indices, forwarding sites and omitted counts.
Keep passing output and existing direct expectation data compatible.

## One record per active case

Keep a single compiler-owned `%Array(%TestSite)` per module. The ID is the
array position plus one. Zero means absent. Store the owning declaration
index and stable metadata. Never keep pointers into a growing array or
worker-local storage. Only the numeric record crosses descriptor 3. Keep
the start and completion messages and reset the record before each case.

| 64-bit words | Meaning |
| --- | --- |
| 0, 1 | Selected case ID and status |
| 2 | Original failure site |
| 3 | Total forwarding count, excluding the original failure |
| 4–7 | First three forwarding sites and latest site |
| 8 onward | Actual, expected, then captured indices |

Reserve at least two payload words (80 bytes total). Size each executable's
fixed stride for the maximum per-site sum of both scalar widths rounded
individually to words plus retained indices. Preserve wide integer bits.
Check bounds before decoding. The failure site determines the payload shape.

Use one compiler `@test.record` and an internal generated
`@.xllc.test.claim(record, success, site)`. Success or a null record returns
null without writes. The first rejection stores its site and returns a pointer
to word 8. Each later rejection appends its own site at slot
`min(previous_count, 3)`, increments the count and returns null. Only emit
payload stores behind a non-null check. Discard the pointer for sites with
no payload. Keep successful `&try` edges free of recording calls.

With no forwarding, the failure must belong to the selected test. Otherwise
the failure and intermediate locations belong to eligible helpers and the
last retained location belongs to the test. Repeated IDs are valid during
recursion. For six forwarding sites E, D, C, B, A, test, retain E, D, C,
test and report two omitted between C and test. Reject malformed complete
records. Never infer a completed failure from a partial record.

## Discover helpers while lowering native tests

Use normal visibility and resolved physical definitions. Defer eligible
private or internal ordinary `i1` definitions across files. Internal names
follow includes and private names remain file-local. An import grants no
extra access. Public, external, variadic, incompatible ABI, mandatory tail
calls and unsupported attributes retain ordinary behaviour. Exclude optional,
fallible and erased-result functions even when a caller substitutes `i1`.

While lowering tests and requested helpers, mark each requested physical
definition once before processing it. Queue declaration indices and drain
iteratively, including newly discovered entries. Emit remaining deferred
definitions normally, retaining checks on unused bodies. Release each
worker's sections after commit. Keep declarations, site IDs, mapped output
ranges and literal numbering deterministic. Verify preamble, layout and
native LLVM ordering, diagnostic recovery and pending assets. Keep ordinary
commands and stage 1 unchanged.

Emit one collision-safe implementation with a hidden record pointer after
the lowered arguments, including layout pairs and bound tables. Preserve
the original symbol and ABI through a small adapter passing null. Explicit
and inferred generic calls share the definition. Do not copy the full body
or build a second call graph. Check aliases, receivers, address-taking,
mutual recursion and unsupported call forms.

Forward the live record only through whole positive direct `&try` and
ordinary boolean `&ret` calls that necessarily propagate rejection. Calls
used as arguments, saved, ignored, conditional, inverted or deferred, and
indirect callbacks and trait dispatch cannot claim the caller's record.
Keep a local failure at the boundary when propagation stops. Capture a
validated false return before any cleanup using its existing SSA value.
Preserve success/failure filters and cleanup order. Give observed rejection
edges distinct sites even where plain status returns could share a block.

## Observe evaluated operands once

Borrow a stack-local `%TestComparison` through a nullable emitter pointer
only while lowering an eligible predicate. Initialise the added fields,
restore the previous pointer on every exit before cleanup and keep the
completed pair alive through emission. Reuse `predicate` and `boolean_return`
with exact file and expression-origin boundaries. Nested instructions never
replace the owning comparison. For supported integer and pointer `icmp`
predicates retain existing evaluated values before replacement storage is
reset. Respect signedness and inversion. Fall back to the boolean result for
ambiguous, unsupported or unsafe values, including undef and poison.

At `@path.index`, observe validated dynamic indices before offset scaling.
Match each span by file and containment within the left or right operand.
Preserve evaluation order, including repeated spellings. In
`~a[~indices[~i]]`, capture the inner index then the selected outer index.
A call inside an index contributes its result once. Do not inspect the
callee's body for indices. Keep the first three and latest, plus total
count, original spans, widths and values. Skip implicit dereferences,
literal indices and widths above 64 bits. Only use values available on the
rejection edge. No rereads after cleanup.

## Delivery and review

| Issue | Work | Requires |
| --- | --- | --- |
| [TL1](https://github.com/jacogr/xllc/issues/1352) | Share test sites across a module and migrate the failure record | — |
| [TL2](https://github.com/jacogr/xllc/issues/1353) | Claim the first failure and bound forwarding evidence | TL1 |
| [TL3](https://github.com/jacogr/xllc/issues/1354) | Schedule eligible test helpers on demand and preserve their ABI | TL2 |
| [TL4](https://github.com/jacogr/xllc/issues/1355) | Propagate evidence through direct helper calls before cleanup | TL3 |
| [TL5](https://github.com/jacogr/xllc/issues/1356) | Capture scalar icmp operands at test failure sites | TL2 |
| [TL6](https://github.com/jacogr/xllc/issues/1357) | Report dynamic indices from evaluated comparison operands | TL5 |
| [TL7](https://github.com/jacogr/xllc/issues/1358) | Render helper failures and forwarding sites in text and JSON | TL4, TL6 |
| [TL8](https://github.com/jacogr/xllc/issues/1359) | Validate test localisation on consumers and publish a verified nightly | TL7 |

- After TL2 review record validation, payload bounds and direct regression
  fixtures. Then run TL3–4 and TL5–6 in parallel with a shared return hook.
- After TL4 review ABI, recursion, cleanup and scheduling against eager
  instrumentation. Compare eligible and requested counts. Investigate any
  reordering that affects valid inputs before adopting the scheduler.
- After TL6 review single evaluation with side effects, nested comparisons
  and truncation at both optimisation levels. Both reviews precede TL7.
- At TL8 compare O0 and O3 on library tests and an isolated Ragnaröx PVM
  root with a controlled failing helper. Record IR and executable sizes,
  compilation and passing execution times and peak RSS. Check fixed-version
  ordinary IR and bitcode parity, full fixtures, self-hosting and
  `make verify`. Review the evidence before publishing a verified nightly
  and checking the downloaded compiler with the consumer reproducer.

## Native consumer results

At `e050cd5a`, the failing PVM test identifies the comparison in
`@check.width` and both callers. All 68 unmodified PVM cases and 12 JSON reader
cases produced identical passing case arrays before and after at O0 and O3.
The full `vendor/xllc-lib/lib` directory passed all 22 tests in each
configuration. The extra evidence costs space. Keep the queue to limit
instrumentation to requested helpers. These measurements do not establish
a speedup.

### Reproducing the failure

Use Ragnaröx `6c4f7a2c` with its pinned xllc-lib `91d4e156` and
xllc-bindings `93d89d9c`. Pass the 21 roots from its `xllc.jsonc` as
absolute paths with repeated `-I`, preserving names and order. In a separate
copy of `tests/pvm/pairs.xlls`, change only the default continuation in
`@check.width` from `add i32 %slot, 1` to `add i32 %slot, 2`. Leave fusion
off. Run `xllc test --no-config COPY --filter "upper and lower products" --json`
with those roots at each optimisation level.

Both versions exited 1 with one failed case at line 142. Each compiler
gave byte-identical failure JSON across O0 and O3. At `e511e392` the
expectation was true and the result false at line 149. At `e050cd5a`
the [failure record](../tooling.md#failures-inside-test-helpers) showed
`&ret icmp eq i32 %next, ~expected` at line 109 in `@check.width`, with
actual 2 and expected 3. It retained the call in `@check.results` at line
122 and the test call at line 149, with no omitted frames.

### Passing native tests

Use Darwin arm64, LLVM 22.1.8 and `FINAL_FLAGS=-O3` for both compilers.
Each measurement gives `e511e392` followed by `e050cd5a`. PVM uses the unmodified
pairs root. JSON uses `lib/encoding/json_reader.xlls` in xllc-lib
`34472d31` with bindings `40a12abd` and the
[three compiler roots](../tooling.md#compiler-checkout).

| Root | Level | IR bytes | Executable bytes | Compile and link ms | Execute ms | Peak RSS MiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| PVM | O0 | 968711 → 1054444 | 386368 → 419440 | 602 → 617 | 173 → 160 | 57.7 → 58.9 |
| PVM | O3 | 968711 → 1054444 | 203984 → 270048 | 3495 → 3686 | 388 → 218 | 101.7 → 109.2 |
| JSON | O0 | 135321 → 148245 | 53536 → 70064 | 260 → 311 | 153 → 119 | 45.4 → 45.3 |
| JSON | O3 | 135321 → 148245 | 53488 → 53472 | 1137 → 1151 | 117 → 100 | 55.5 → 57.0 |

Run `test --no-config ROOT --json --stats --report REPORT` with the
corresponding roots and level. Read the staged linked file size during
warm-up. Take medians of three more runs, alternating compiler order.
Use the report's expansion output bytes, sum load through link, and time
execution separately. RSS is Darwin `wait4`'s peak for the command.
Timing varied substantially. For example, baseline PVM O0 execution
ranged from 115 to 1061 ms, including process startup.

A separate O0 probe logged queue capacity and length after draining the
queue and checked the function arena head after each non-global
`@emitter.release` in `@emit.item`. PVM requested 9 of 24 eligible helpers
and JSON requested 2 of 24. All 495 PVM and 114 JSON releases left null
arena heads, matching committed function counts. Peak function arena use
stayed at 31328 bytes for PVM and rose from 27848 to 27976 bytes for JSON.

### Ordinary compilation

Both compilers used `XLLC_BUILD_VERSION=261231.1607-e050cd5` and
passed `make verify`. Use the same `e050cd5a` source paths and version
file as input to both. Without test mode, `expand -o OUT.ll` and
`build -o OUT.bc` produced byte-identical files across compilers on all
three roots. The compiler root also reproduced the verified self-host
bitcode.

LLVM 22.1.8 `opt -passes='default<O3>' -S` on the compiler bitcode
retained stores and multiple memset calls for `~pair` in `@call.return`
before branching on observation. Ordinary returns reaching this block
still pay for initialisation. In a separate scratch build, declaring
`~pair` without an initializer and assigning `zeroinitializer` under
`&if %observe` moved those writes into the guarded block. This variant
also produced identical ordinary files.

Each timing gives baseline, current and scratch guard in that order.
Measure wall time including startup, rotating the three binaries over
nine runs after warm-up. Values are medians.

| Ordinary input | IR bytes | Bitcode bytes | Expand ms | Build bitcode ms |
| --- | ---: | ---: | ---: | ---: |
| `stage-2/xllc.xlls` | 5877065 | 1896784 | 229 / 234 / 212 | 692 / 636 / 555 |
| PVM | 530734 | 165776 | 44 / 54 / 47 | 145 / 156 / 200 |
| JSON | 85599 | 33120 | 16 / 15 / 16 | 123 / 132 / 139 |

The timings overlap and the direction changes by input. Keep the guard
as a separate performance question. The ordinary output comparison and
the diagnostic improvement stand independently of these timings.
