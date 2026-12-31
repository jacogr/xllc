<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Inline tests and the xllc test command

This document describes the native inline test command. See the [language reference](../language.md) and [tooling guide](../tooling.md) for shipped behavior.

Libraries and applications share one native command. Keep compiler rejection cases, IR comparisons and CLI tests in external fixtures. Put executable examples of library behavior beside the implementation.

## CLI contract

From the compiler checkout, put the built compiler on `PATH` and enter the
pinned library. Reader and Writer import the LLVM bit module through endian.
Arena uses libc. Register both roots when testing the whole directory.

```sh
export PATH="$PWD/build:$PATH"
cd vendor/xllc-lib
xllc test lib/reader.xlls -I llvm=../xllc-bindings/bindings/llvm --json
xllc test lib/reader.xlls -I llvm=../xllc-bindings/bindings/llvm --filter "short read" --json
xllc test lib/memory -I ../xllc-bindings/bindings/libc --json
xllc test lib -I ../xllc-bindings/bindings/libc -I llvm=../xllc-bindings/bindings/llvm -O2 --json
```

Select one file or recursively discover physical `.xlls` roots in stable path order. Apply the filter to test descriptions before building. Use file and declaration location as identity so equal descriptions in different files remain distinguishable. Skip roots with no selected tests. Report an empty selection explicitly. An entirely empty selection exits nonzero, including with `--json`.

Process one root at a time in discovery order. Reuse the synchronous executable build with separate Clang compile and link steps, existing flags, IR source mapping and stage timings. Time execution separately. Run cases in source order in one executable per root. Finish reporting and release the root's context and workspace before starting the next root.

Continue after ordinary expectation failures. A crash or tool error fails the run. Never count unfinished cases as passes. For the first release, diagnose a conflicting authored `@main` with a suggestion to select a library root. Do not silently rename user symbols.

The compiler owns discovery, diagnostics and the summary. Generated code calls test functions and returns status and failure data through a channel separate from user output. Human reports include the test name, source location, excerpt and available expected and actual outcomes. Keep stdout machine-readable with `--json`. Reuse existing source ranges, diagnostic conventions and per-case identities. A failed test or incomplete run exits nonzero. No separately installed runner is required.

## Result transport

Keep the synchronous process wrapper. Internally, pass a borrowed `%Slice(&const i32)` of parent descriptors. Each position is the destination descriptor in the child.

| Launch | 0 | 1 | 2 | 3 |
| --- | --- | --- | --- | --- |
| Ordinary tool | Input | Output | Error capture | Unused |
| Test executable | Input | Stdout capture | Stderr capture | Results |

Protect sources that overlap the destination range before remapping. Allow repeated sources, preserve launch-error reporting and release temporary duplicates once. Only the child reserves descriptor 3. Keep unrelated descriptors out of the executable.

Create an anonymous temporary file just before execution. Write fixed-size start and completion records through descriptor 3, retrying interruptions and handling short writes. Capture stdout and stderr separately for the whole executable. Neither stream carries test records.

After waiting, rewind and validate the records against the selected tests. Even a zero exit cannot excuse a missing or partial record. On a crash, retain completed results and identify the last started, unfinished case if known.

The validated prefix contains completed pairs and at most one outstanding
start. Only that start can identify the active test. Derive the number
of unstarted cases by subtracting completed and active cases from the
selection. Keep the wait status independent of protocol validity. For
example, a shutdown signal can follow a complete stream. Record the
active case index relative to all earlier roots before adding the current
root to the totals. Retain the rendered rerun hint through summary output
without retaining the root context. See [interrupted test executables](../tooling.md#interrupted-test-executables)
for the text and JSON contracts.

For parallel runs, let Make schedule disjoint directories such as `lib/foo/` and `lib/bar/` as independent targets. Keep each invocation's JSON separate. The measured experiments with [internal jobs](https://github.com/jacogr/xllc/issues/1135) and [one Clang invocation](https://github.com/jacogr/xllc/issues/1136) are deferred.

## Source selection

```llvm
; The helper is available only when this file is the selected test root.
&cfg(test) {
    &import "../str.xlls" { %Str }

    ; Hash the exact byte range.
    define private i64 @hash(%Str %text) {
        &ret @fnv1a64(%text/data, %text/len)
    }

    &test "empty input" {
        &try(success = 14695981039346656037) @hash(&"")
    }
}
```

A named test can also stand alone at module scope. Active guards use the enclosing module's ordinary scope. Nested platform guards still apply. Only the selected root sees `test` as true. Imported or included dependencies contribute ordinary code, even when they are tested separately in the same directory run.

Bootstrap and ordinary native commands skip balanced test bodies and inactive guarded contents before registering dependencies. Test-only imports, includes and assets must never become prerequisites of a regular build. Preserve original spans and diagnose broken delimiter structure. Python needs no test execution support.

## Outcome expectations

Evaluate the call once. Match its status before reading any payload. A successful comparison continues the current scope. Rejection uses the enclosing failure path. Keep ordinary boolean negation and the existing `&try(code)` error translation rules.

| Expression | Required outcome |
| --- | --- |
| `&try @f()` or `&try(success) @f()` | Success or presence. An ordinary boolean guard must be true |
| `&try(success = 42) @f()` | Success or presence with a matching payload |
| `&try(failure) @f()` | Failure. Bind a typed error with `%err = &try(failure) @f()` |
| `&try(failure = &DecodeError::Truncated) @f()` | Failure with that specific error code |
| `&try(none) @f()` | Optional absence |
| `%byte = &try(&DecodeError::Truncated) @f()` | Translate optional absence to the supplied error in a matching typed function |

An equals sign always compares. Zero is a valid error code. Present false differs from absence. Start with complete direct and receiver calls and scalar equality on integers, typed enums, distinct integer aliases and pointers. Reject missing payloads, incompatible outcomes and discarded owning results. Apply transfers and invalidations according to the actual call result, even if the expectation rejects it.

**IT1 review decision.** Start with ordinary `i1` and untyped fallible functions for new rejection paths. Keep existing typed propagation when an appropriate error is available. If an expectation can reject without a compatible code, propose a diagnostic pointing to explicit `&if` and `&else` handling. Confirm this boundary from fixtures before implementing test-specific behavior.

## Test bodies and failures

The following illustrative decoder returns `!(%DecodeError)i32` and reads a single integer from a reader.

```llvm
&test "one integer followed by EOF" {
    ~reader = @reader.from(&"\2A")
    &try(success = 42) @decode(~reader)
    &try(none) ~reader.byte()
}

&test "truncated integer" {
    ~reader = @reader.from(&"")
    &try(failure = &DecodeError::Truncated) @decode(~reader)
}
```

Lower each test as a private `!void` body. Insert a successful `&ret` only at reachable open fallthrough. Explicit `&ret` and `&ret(failure)` work normally. A test can receive unexpected absence or typed failures from different domains through bare `&try`. Helpers retain ordinary function rules. The first failing expectation exits the test. An expected failure that matches is a successful check.

Retain static site IDs with source spans, expected outcomes and error domains. Capture the failing ID and required dynamic scalar values before unwinding once through normal cleanup. Preserve the width of observed values. Distinguish shared return sites in test code without changing ordinary lowering. Report the propagating test call when a helper fails. Do not infer the original helper line from a returned status.

## Helper scheduling

In native tests the emitter defers eligible private and internal ordinary
`i1` definitions. It queues a resolved physical definition once when a test
or another requested body uses it as a whole positive guard or boolean
return. The queue grows during lowering. Remaining definitions still go
through the ordinary worker in declaration order, including diagnostics,
literal commits and section release.

A requested definition keeps its original symbol as a null-record adapter.
Its collision-safe implementation takes the record after the ordinary
arguments, generic layout pairs and bound tables. Native block references
and mandatory tail calls require the body to stay at its original symbol.
Modules containing `uselistorder` or `uselistorder_bb` keep all bodies in
place because a directive can depend on uses in unrelated functions.
Public, indirect and unsupported ABI calls retain their original contract.
Ordinary compilation skips scheduling.

Only whole positive direct `&try` calls and whole ordinary boolean `&ret`
calls pass the active record to the implementation. A helper observes its
validated return value before cleanup and never reevaluates the operand.
A false result from a saved, nested, inverted, ignored or deferred call
cannot claim the record. A rejection at a public or indirect boundary
remains local to the observing guard or return.

## Failure record

Each private test returns `i1` and takes a pointer to a zeroed, eight-byte
aligned record. After module emission, use `@test.record_words(~ctx/module)`
to get the fixed size for every invocation in this executable. The minimum
is ten 64-bit words. Reserve eight header words and the largest per-site
payload. Each site needs twice its rounded scalar word count plus one word
per retained index. Native hosts use little-endian words.

| Word offset | Owner | Meaning |
| --- | --- | --- |
| 0 | Driver | One-based selected test ID |
| 1 | Driver | Start (0), pass (1) or fail (2) |
| 2 | Test | One-based rejection site within the module, zero on success |
| 3 | Test | Total forwarding count, zero for direct failures |
| 4–7 | Test | First three forwarding sites and the latest, zero when unused |
| 8 | Test | Observed scalar when the site has a nonzero bit width |
| 8 + site words | Test | Expected scalar on comparison mismatch only |
| 8 + 2 × site words | Test | Up to four dynamic index values in evaluation order |

Look up word 2 with `@test.site(~module, %id)`. A null result means the ID is
unknown. The module owns a growable array of sites. Resolve IDs only after
emission and check the owner declaration index against the selected test for
direct failures. The compiler retains the source spans, callee, error domain, expected
outcome and rejection kind in `%TestSite`. Use the site's `words` to read
each value and `bits` for its original width. Integers are zero-extended to
whole words. Pointers use their native address bits. A typed error with code
zero has a nonzero bit width. Missing optionals and unexpected successes
leave both value slots untouched. The test stores live values and the site
before running any failure cleanup.

For a direct scalar `icmp` guard, retain the two evaluated operands before
the instruction's pending replacements are discarded. The left operand is
`actual` and the right is `expected`. The report includes the LLVM predicate,
whether the guard was inverted, the bit width and the pointer flag. Signed
predicates display signed decimal through 64 bits. Wider values and pointers
retain their hexadecimal bit patterns. A nested instruction cannot replace
the outer predicate. If either operand is unavailable or unsafe to repeat
(such as `undef` or `poison`), report the boolean outcome alone.

For dynamic selections in either operand, capture the validated SSA index
before byte scaling. In `~values[~indices[@next()]]` the call result comes
first, followed by the value loaded from `~indices`. Skip literal indices,
empty dereferences and widths above 64 bits. Keep the first three and
the latest index. The JSON failure reports `index_count`, `indices_omitted`
and `indices` when present. Each entry gives the operand side, expression,
location, bit width and signed decimal value. Source spans distinguish
repeated spellings. Only the values occupy the runtime record.

Each rejection calls the module's internal `@.xllc.test.claim` routine.
A null record or a successful observation returns null without touching
the record. The first rejection writes word 2 and returns the address of
word 8. Only that caller may store values. Later rejections increment
word 3 and write their ID at word `4 + min(previous count, 3)`. They return
null. A successful `&try` skips the call entirely.

The reader checks at most four forwarding IDs. The last must belong to the
selected test. Earlier IDs and the original failure must belong to helpers
when forwarding is present. Recursion may repeat an ID. Missing, unknown
or misplaced IDs and nonzero unused slots invalidate the completion.

## Delivery and review

| Step | Dependency and evidence |
| --- | --- |
| [IT1 Outcome expectations](https://github.com/jacogr/xllc/issues/1123) | Exercise ordinary functions first. Review error domains, cleanup, ownership and generated IR |
| [IT2 Source selection](https://github.com/jacogr/xllc/issues/1124) | After IT1 review, prove ordinary builds and bootstrap ignore inactive dependencies |
| [IT3 Test bodies](https://github.com/jacogr/xllc/issues/1125) | After IT2, check early exits, implicit success and conditional cleanup |
| [IT4 Failure sites](https://github.com/jacogr/xllc/issues/1126) | After IT3, distinguish two failure sites with and without optimization |
| [IT5 File command](https://github.com/jacogr/xllc/issues/1127) | After IT4, check positional descriptor mappings, output isolation, incomplete records and crashes |
| [IT6 Directory and reporting](https://github.com/jacogr/xllc/issues/1128) | After IT5, check serial root order, shared dependencies, filtering and JSON. Review before publishing a supporting nightly |
| [IT7 Library adoption](https://github.com/jacogr/xllc-lib/issues/39) | After that nightly, pilot one core and one libc-backed module. Compare coverage and retain negative compiler fixtures |

The [JAM readiness review](https://github.com/jacogr/xllc/issues/1118) requires storage adoption and this test workflow. Record a maintainer decision before starting codec implementation.

## Library pilot

[Library revision 3a9d8644](https://github.com/jacogr/xllc-lib/pull/52)
ran on [verified nightly 0.0.261226.0951-b798406](https://github.com/jacogr/xllc/actions/runs/51930724041).
[Library CI](https://github.com/jacogr/xllc-lib/actions/runs/51931728888)
passed on macOS arm64, Linux arm64 and Linux x86-64. See the
[current commands](#cli-contract) for the roots required today.

In the pilot, five Reader cases passed without bindings and two Arena cases passed with
libc. The optimized directory run passed all seven. The short-read case
checks optional absence, typed truncation code zero and cursor rollback.
Temporarily changing the little-endian 16-bit expectation to `0x9280`
produced one failure at `lib/reader.xlls:146:26`, expected 37504 and actual
37505. The other four Reader cases passed. Restoring `0x9281` passed.

Bootstrap built both modules and omitted Reader’s test-only string import.
The library retained all 22 external consumer runs with stdout comparisons
and eight ordered diagnostic checks. This supplies the testing evidence for
[the readiness review](https://github.com/jacogr/xllc/issues/1118).
