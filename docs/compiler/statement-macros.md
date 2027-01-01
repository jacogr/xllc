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
