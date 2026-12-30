<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native diagnostics plan

A useful finding tells the reader what value is at risk, where it came from,
which operation matters and how to repair it. The current [storage analysis](../driver.md#reading-the-aggregate-counters)
keeps non-fatal findings in reports and focused inspection. This plan leaves
the language, bootstrap, emitted IR and runtime cleanup unchanged.

## Delivery order

| Work | Start after | Deliverable |
| --- | --- | --- |
| [D1](https://github.com/jacogr/xllc/issues/1279) | Now | Ranked audit of missing or misleading diagnostics |
| [D2](https://github.com/jacogr/xllc/issues/1280) | Alongside D1 | Reduced cleanup and capture cases, then review of feasible fixes |
| [D3](https://github.com/jacogr/xllc/issues/1281) | D2 review | Detect local backing left in named caller fields |
| [D4](https://github.com/jacogr/xllc/issues/1282) | D3 | Distinguish certain and possible escapes |
| [D5](https://github.com/jacogr/xllc/issues/1283) | Explicit review of D1–D4 | Only approved findings in ordinary `check` |
| [D6](https://github.com/jacogr/xllc/issues/1284) | D5 decision, even if deferred | Consistent evidence and navigation across structured output and `inspect` |

D1 samples CLI and import failures, inference and calls, ownership, initialization,
borrowing, LLVM diagnostics with and without locations, and focused inspection.
Pair each failure with a corrected control. Record the command, source spans,
expected repair and what text or JSON left the reader to discover manually.
Rank by impact and reproducibility. Link existing issues before opening follow-ups.

## Two different observations at return

The [publication assessment](https://github.com/jacogr/xllc/issues/1264) starts
with a local descriptor that points into caller storage. That descriptor can
safely leave the function when its backing outlives the result. Swapping the
backing for a local array changes the answer.

For D2 and D3, put a view of local array `~b` in caller field `~s/bytes`.
Assume the example helper `@clear(~s)` zeroes that field.

| Operation | Evidence to look for |
| --- | --- |
| Return void with the field still set | The caller retains a dangling view even without a returned value. |
| Overwrite the field or its parent with zero before exit | The write no longer reaches the caller. |
| Run a nested scope's deferred clear, then return the field | The load sees the cleared field. Check whether the analysis can establish that effect. |
| Defer the clear until function exit and return the field | The return captures the view before cleanup. Clearing the caller field cannot repair that copy. |
| Store the view in only one reaching arm | Identify the arm and describe the escape as possible. |

D2 compares actual load and call order with focused findings. A helper's
mutable parameter, invalidation or output initialization alone cannot establish
that the helper replaced the backing. Compare a no-op helper and a direct
overwrite before deciding which repairs can be proved.

D3 checks changed caller paths after the selected defers on every reachable
function exit, including early `&try` failures. Keep the return snapshot
separate. Carry the write location with the local origin through the existing
change log. Preserve path identity through shadowing and nested fields. Show
the surviving write, local backing and exit together. Suggest using backing
that outlives the call or replacing the view on the affected path.

D4 examines early exits, zero-iteration loops and success or failure cleanups.
Only claim certainty when every reaching path supports it. A known unsafe arm
can support a possible finding. Unknown provenance alone supports neither
conclusion. Leave arbitrary indices, alias inference and undeclared helper
effects outside this pass. Use explicit borrowed result contracts across calls.

## Review required before D5

Stop after D1–D4. Record the eligible codes and confidence levels, if any,
on [D5](https://github.com/jacogr/xllc/issues/1283). Closing D4 alone does
not authorize changing defaults. Compare compiler, library and Ragnaröx
examples for false positives, missed cases, duplicates, actionable repairs,
time and memory. Verify unchanged IR and keep regression cases in fixtures.

If approved, start with non-fatal native `check` output. Preserve successful
exit status, machine-readable JSON and real errors. Test clean, warning-only,
mixed and excluded cases. All unapproved findings retain their existing visibility.

D6 follows the same case through `inspect --symbol`, `--report` and applicable
`check` output. Reuse stable codes, named facts, related ranges and help.
Verify that a reader can locate the responsible write and backing without
parsing prose. Document the workflow and the limits of an empty findings list.
