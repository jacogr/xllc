<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Localising failures in test helpers

This plan extends [native inline tests](inline-tests.md). In Ragnaröx PVM tests,
a rejection at `&try @check.results(...)` currently reports only a false
result. Show the predicate that failed, its evaluated operands and the path
back to the selected test. Keep the existing test identity, execution order,
stdout/stderr handling, interrupted case accounting and exit status. No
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
