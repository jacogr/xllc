<!--
Copyright (c) 2026, 2027 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Statement macros

This is a stage 2 implementation plan. The examples describe proposed syntax.
Keep the public feature unavailable through review 2. Use internal fixtures
during development. Stage 1 and the sources needed to bootstrap it stay unchanged.

## What the caller writes

```llvm
&macro &twice($body) {
    $body
    $body
}

&macro &add_to($dst, $value) {
    %increment = add i32 $value, 0
    $dst = add i32 $dst, %increment
}

define i32 @example(i32 %increment) {
    ~total: i32 = 0
    &twice() {
        &add_to(~total, %increment)
    }
    &ret ~total
}
```

The two additions read the caller's parameter. Each expansion defines a
different private SSA temporary. The caller's storage remains the destination.
The trailing block supplies the final parameter. Expand statements in order,
with no implicit scope, evaluation, cleanup or temporary for arguments.
Repeating an argument repeats its evaluation. An unused argument does no
runtime work. Normal control flow, ownership and defer rules apply to the
result, including early exits.

## Delivery order

| Issue | Deliverable | Requires |
| --- | --- | --- |
| [M1 #1382](https://github.com/jacogr/xllc/issues/1382) | Collect statement macros and validate invocation syntax | Independent |
| [M2 #1383](https://github.com/jacogr/xllc/issues/1383) | Share mapped sections and add a function-local source view | Independent |
| [M3 #1384](https://github.com/jacogr/xllc/issues/1384) | Expand nested statement fragments into one mapped function body | M1 and M2 |
| [M4 #1385](https://github.com/jacogr/xllc/issues/1385) | Give macro-authored SSA and mutable bindings hygienic identities | Review 1 |
| [M5 #1386](https://github.com/jacogr/xllc/issues/1386) | Resolve imported macro names, private helpers and receiver operations by origin | M4 |
| [M6 #1387](https://github.com/jacogr/xllc/issues/1387) | Translate expansion diagnostics and retain per-location call chains | Review 1 (M2 and M3) |
| [M7 #1388](https://github.com/jacogr/xllc/issues/1388) | Expose macro provenance through inspect, expand and reports | Review 2 (M5 and M6) |
| [M8 #1389](https://github.com/jacogr/xllc/issues/1389) | Evaluate statement macros in real consumers and decide adoption | M7 |

Record each decision and its evidence on the corresponding issue before
starting dependent work. Each change also goes through ordinary PR review.

1. **After M3**, compare ordinary builds with the parent, including fixed-version
   IR and bitcode. Measure expansion time, peak memory and mapping counts for
   repeated, nested, empty and duplicating calls. Record limits and failure
   behaviour. Decide whether to proceed with M4 and M6 in parallel.
2. **After M5 and M6**, review hygiene, private visibility, generic calls,
   ownership, initialization, cleanup replay and recovery together. Require
   correct physical locations through worker teardown. Decide whether M7
   may expose the feature. An incomplete implementation stays gated.
3. **After M8**, decide separately for each pilot whether to adopt, revise or
   decline. Compare handwritten and expanded code for clarity, evaluation
   order, inspect output and behaviour at O0 and O3. Record time and memory
   with commands, versions and inputs. No automatic downstream or pin changes.

## M1 and M2. Discovery and source views

Collect top-level declarations and statement uses in active source. Keep
authored ranges for parameters, body fragments and complete qualified names.
Respect comments, quoted tokens and balanced LLVM groups. Diagnose duplicate
names, reserved built-ins, malformed groups and argument count mismatches.
Discover qualified references in definitions and supplied fragments before
lowering. Reuse existing import selection and visibility rules.

Move reusable `%Section` operations to the source layer. Share a binary search
between offset and range lookup. Coalesce only compatible adjacent origins.
A worker borrows physical descriptors and edges through a shallow `%Sources`
copy with an optional expansion. Redirect only its copy of `%Emission.sources`.
Never grow or destroy borrowed storage. Preserve the physical module, source
IDs, visibility rows, reports and depfiles.

Use a distinguished expanded range after checking sentinel conventions.
Centralise scanner and span byte selection, including adjacent-byte reads
in edits. Derive the effective body including braces from the view. Keep the
signature physical. Check entry handling, tracking, query indexing, native
checks and managed lowering even if the original body only invokes a macro.
Exercise sibling workers and nested lowering without changing shared state.

## M3 and M4. Expansion and hygiene

Walk fragments recursively and materialise one contiguous body per expanded
function. Preserve two facts independently, the lexical origin of a supplied
token and the chain of calls that placed it here. Forwarding through another
macro preserves both. Reject token pasting and qualified names assembled
across substitutions. Bound nesting and total expansion work, including
zero-byte results. Check arithmetic before reserving buffers.

Freshen authored mutable names per invocation. Use an optional function-local
name inventory shared with query indexing. Track one provisional identity per
distinct authored SSA name per invocation, including forward uses, typed
assignments and conditional bindings. Preserve supplied destinations and
caller aliases. Resolve visible types in the defining source without allocating
SSA identities for them. Reject type/value ambiguity, unknown free locals and
accidental capture. Initially exclude macro-authored numeric SSA names, labels
and local alias declarations.

Scan tokens forwards with fragment boundaries respected. Use the mapping
runs as the edit list for confirmed private names. Reserve once, rewrite
backwards and split only affected runs. Check quoted spellings, partial
fragments, generated-name collisions and repeated calls. Preserve display
names for diagnostics.

## M5. Resolution by origin

```llvm
&import "writer.xlls" as io

&macro &trace($text) {
    io::@write($text)
}
```

A caller importing a different module as `io` can write
`&trace(io::@message())`. Resolve the two references by their original file
and start offset. Reuse the qualified index and provider evidence. Keep the
selected signature and its contracts through lowering to the physical symbol.
A private helper is legal where authored. A caller-supplied reference gains
no access through substitution. Keep existing module-wide linkage rules.

Infer generics and hidden operands from the actual arguments as usual.
For `$reader.advance()`, retain the actual receiver's provider and resolve the
operation using the origin of the suffix. Preserve conventional lookup and
trait fallback. A supplied complete expression retains caller resolution.

## M6. Diagnostics that outlive the worker

Keep expanded coordinates for analysis, deduplication and deferred replay.
Save both collection lengths before expansion. Translate only newly retained
errors and findings on every exit before releasing the view, including failed
expansion, lowering and commit. Leave physical and absent locations alone.
For mixed spans select the offending operand or operation. Resolve early line
formatting and authored display names before building messages.

- **C1** copies only the referenced invocation chains into the owning
  diagnostic arena. Walk from the innermost invocation to the caller.
  Retain physical invocation name spans and parent links. Release the
  function's inventory and mappings. Measure before adding interning.
- **D1** adds one nullable pointer to `%Diagnostic`.
- **E2** allocates its target only when needed. It has independent chains for
  primary, related and secondary evidence. Keep acquisition and invalidation
  notes even when the primary is outside the expansion.

Show ancestry beside each affected text location and in an optional
`expansions` array on the corresponding JSON location. Preserve existing
ordinary output. If optional note retention fails, still translate all
locations and preserve the original error. Stats-only runs retain no new
finding details. Test invalidation inside a macro, caller reads of uninitialized
storage, repeated invocations, selected cleanup, focused/report parity and
recovery into a second erroneous function.

## M7 and M8. Publication and pilots

Compose copied LLVM ranges with exact mapping runs and map generated
instructions to their authored sites. Stabilise inspect records, borrowed
strings and test sites before worker release. Check mapped backend errors
after teardown. Document the approved syntax in user guides and the agent
skill using the existing commands. Run the full suite and `make verify`.

Use isolated library and consumer examples plus a compiler-shaped fixture.
Capture handwritten controls and compare source clarity alongside measured
costs. Keep production bootstrap sources independent of this stage 2 feature.

## Review 1 measurements

M3 is internal. The [worker fixture](../../tests/suite/macros/expansion.xlls)
uses ordinary prepared function signatures and loads the templates separately.
The expansion retains exact physical ranges and a separate invocation ID per
run. Two copies of the same caller block have different IDs and the same
forwarding parent. The lowered function returns 42 from two additions of 21,
uses storage introduced by an earlier call and omits the unused argument.
Public check, expand and worker commit remain gated.

### Reproduce the expansion workload

Use Darwin arm64, LLVM 22.1.8 and the compiler built with
`FINAL_FLAGS=-O3`. Run from the checkout root with the usual LLVM and SDK
environment. The [measurement probe](../../tests/suite/macros/measure.xlls)
times collection after loading and expansion of the first body before
lowering. It accepts a file in its working directory. For example, this
measures 1,024 nested calls that each duplicate their block.

```sh
mkdir -p build/m3
build/xllc build tests/suite/macros/measure.xlls -O3 -o build/m3/measure
(
  cd build/m3
  {
    echo 'define void @f() {'
    yes '&pair() { &put(1) }' | head -n 1024
    echo '}'
    echo '&macro &put($x) { use $x }'
    echo '&macro &pair($b) { $b'
    echo '$b }'
    echo '&macro &nil() {}'
  } > input.xlls
  ./measure
)
```

Use one warm-up and five fresh processes per input. The table gives
independent medians. Peak RSS is Darwin `wait4` for the whole probe,
including loading and teardown. Bytes and runs describe the worker section.
These synthetic statements measure expansion only. Use `make test TEST=macros`
for execution and error checks.

| Input | Rows or depth | Calls | Bytes | Runs | Collect µs | Expand µs | RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Ordinary | 8192 | 0 | 0 | 0 | 804 | <1 | 2.0 |
| Repeated | 64 | 64 | 515 | 257 | 29 | 17 | 1.8 |
| Repeated | 1024 | 1024 | 8195 | 4097 | 294 | 178 | 2.2 |
| Repeated | 8192 | 8192 | 65539 | 32769 | 2368 | 1557 | 6.7 |
| Nested | 64 | 192 | 1411 | 897 | 53 | 49 | 1.9 |
| Nested | 1024 | 3072 | 22531 | 14337 | 656 | 526 | 2.9 |
| Nested | 8192 | 24576 | 180227 | 114689 | 5275 | 4271 | 11.0 |
| Empty | 1024 | 1024 | 1027 | 1025 | 223 | 76 | 2.0 |
| Empty | 8192 | 8192 | 8195 | 8193 | 1726 | 490 | 3.4 |
| Duplicating | 6 | 127 | 893 | 635 | 13 | 40 | 1.8 |
| Duplicating | 10 | 2047 | 14333 | 10235 | 18 | 382 | 2.3 |
| Duplicating | 14 | 32767 | 229373 | 163835 | 25 | 5996 | 10.9 |

Keep the three declarations fixed. Replace the repeated input line with
`use 1`, `&put(1)` or `&nil()` for ordinary, repeated or empty rows.
For duplication use one line with `&pair() { ` repeated by depth, then
`&put(1)`, then the same number of ` }` closers. Spaces and newlines count.
A zero clock sample means the interval was below the timer's resolution.

### Cost and failure boundaries

A frame at depth 64 fails with `macro_depth_limit`. The braced function
starts at zero and both calls and argument walks descend. A chain of 63
nullary calls succeeded and 64 failed. Each function starts with 8,388,608
work units. Charge each visited fragment by byte length, each invocation
128, each substitution 16, each parameter comparison by key length and
each skipped nested call one. Check before subtracting. A call to an empty
template still allocates a trace and consumes budget. The empty workload
above succeeded with 62,137 rows and failed at 62,138. Duplication failed
at depth 15 with the same `macro_work_limit`. These internal limits bound
expansion independently of the size of the original include graph.

The main scaling risk is emitted work. Four extra levels of duplication
grew 10,235 runs to 163,835. The worker releases its section and trace
arena even after a partial expansion. The failure fixture checks recovery
in a sibling after recursion, token joins, constructed qualifications,
an unknown binding and excessive duplication.

Before installing the view, scan the final bytes and advance a cursor
through the mapping runs. Every token must fit one exact run. This rejects
a supplied `io::` next to authored `@write`, even after forwarding.
Delimiter pairs may enclose several runs. The measurement includes this
pass. M5 must handle the receiver suffix in `$reader.advance()` explicitly
while retaining the ban on assembled names.

### Ordinary compilation

Without a possible `&macro` spelling, collection skips the body inventory.
With only `&include "../../stage-2/xllc.xlls"` in the probe input the
additional collection pass took 1.13 ms versus 20.8 ms before this check.
Comments and strings can trigger a full scan but cannot register a macro.
An ordinary body in a module with macros allocates no expansion section.

The public compiler does not yet include this pass. Against parent
`c0534ea2` at fixed `XLLC_BUILD_VERSION=270101.1051-c0534ea`, ordinary
`expand -o OUT.ll` and `build -o OUT.bc` matched byte for byte with the
same three explicit import roots and `--no-config`. The compiler root
produced 5,893,105 IR bytes and 1,902,256 bitcode bytes. The JSON reader
produced 85,599 and 33,120, and the M2 source-view probe produced
4,896,847 and 1,554,336. Repeat this comparison when wiring public use.
