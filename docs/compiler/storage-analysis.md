<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Storage paths, borrowed lifetimes and definite initialization

**Implementation plan.** The [language reference](../language.md) defines current behaviour.
The examples here describe proposed checks after [EO10](https://github.com/jacogr/xllc/issues/1041).
XLLC tracks the consequences of explicit operations. It never inserts runtime
checks, copies, initialization, pointer repairs, cleanup or allocation for this analysis.
Ownership obligations remain independent of address validity and initialization.

## Reporting first

Keep errors in `%Context/diagnostics`. Several stages use its length as a failure
gate. Collect pilot findings separately in another `%Diagnostics`, reusing the
existing text arena, stable codes, help, eight facts and location rendering.
The primary span marks the use. Prefer acquisition and invalidation for the
two related locations, or declaration and the relevant exit for incomplete output.
Prioritize actionable evidence for a deferred use. Suggest refreshing a view,
copying before mutation, repairing a field or completing a missing assignment.

| Surface | Pilot behaviour |
| --- | --- |
| Ordinary build, check and expand | Quiet. Preserve success, exit codes, existing errors and check JSON. |
| `--report` | Optional top-level `findings` in the existing diagnostic shape for analysed bodies. Keep real failures visible. |
| `--stats` | Summarize coverage, findings, unknowns and costs. Keep detailed traversal counters in the report. |
| `inspect --symbol` | Only for a selected body, show significant acquisitions, invalidations, redirection, lost tracking and findings in text and JSON. Keep ordinary inventories unchanged. |

Use facts such as function, value, source, reason and operation. Start with
`borrow_invalidated`, `borrow_transferred`, `borrow_expired`, `borrow_escape`,
`borrow_conflict`, `init_uninitialized` and `init_incomplete`. Keep codes stable
if promoted. A finding never suppresses publication or replaces a real error.
Invalid syntax and incompatible declarations still use ordinary diagnostics.

Run the compiler as its own pilot. Compare the same sources and toolchain before
and after each gate. Keep the report and baseline under build/.

```sh
build/xllc check stage-2/xllc.xlls -I vendor/xllc-bindings/bindings/libc -I lib=vendor/xllc-lib/lib -I llvm=vendor/xllc-bindings/bindings/llvm --report build/memory.json --stats
build/xllc inspect stage-2/xllc.xlls -I vendor/xllc-bindings/bindings/libc -I lib=vendor/xllc-lib/lib -I llvm=vendor/xllc-bindings/bindings/llvm --symbol @literal.unsigned --json
```

Record tracked roots, fields, acquisitions, invalidations, redirects, partial
initializations, loop uses and backedges. Separate unknown origins, native
escapes, dynamic indexing and changed loop sources from findings. Measure
changes, peak live log, visits per query, expansion time and function arena
peaks. Compare representative generated IR for unchanged source behaviour.
Retain event history only for focused inspection. No new switches.

## SP — Shared storage paths

Use stable function-arena identities for participating SSA definitions, mutable
bindings and named field projections. Keep the printable identity and declaration
site even when a binding leaves scope. A child belongs to its destination's
lifetime even if first discovered inside a branch. Reuse managed operand
resolution. A shared origin marker, alias union or address inside a growable
collection cannot identify a unique path.

| Record | Contents |
| --- | --- |
| StoragePath | Parent, field ordinal, current PathState and sparse list link |
| PathState | Immutable arena slice of dependencies and inherited initialization override |
| Dependency | Source path, storage vs backing, acquisition span, invalidation span and reason byte |
| PathChange | Path, before and after states, definite replacement bit and previous link |
| LoopUse | Path, first incoming use span and next link |

Share slices on simple copies. Flatten known reborrows to their backing
sources. Scan active participating paths on invalidation and replace only
affected slices. No reverse index, generation counters or separate Borrow
records. Keep unknown coverage distinct from known independent/static storage.
Unknown alternatives cannot erase known invalid evidence.

Mark the log before alternatives, restore before siblings and replay merged
effects into the enclosing log. Reuse branch-local changes as accumulators,
preserving ancestor prefixes. An unchanged reaching arm contributes its incoming
state. Exclude terminated arms. Union dependencies by source and storage kind,
preferring the first deterministic stale witness with acquisition and reason
from the same reaching state. Intersect effective initialization. Definite
replacement combines by OR in sequence and AND across reaching alternatives.
Record even same-state assignments. Invalidation alone never replaces a value.
Evaluate RHS reads before recording the destination write.

### Level 1 loops

Mark before evaluating the condition. For each participating read walk changes
backwards, registering the first incoming use at each enclosing entry reached
before a definite replacement of the path or an ancestor. Handle coincident
marks and retain observations across sibling rewinds. A child write cannot
replace its parent. Check whole records through their relevant fields.

Accumulate `&continue` and fallthrough after applicable cleanup. Validate
backedges only after discovering all reads, including those after an early
continue. Keep breaks separate. Combine them with possible false-condition
exits including zero trips and later iterations. A return or propagated failure
leaves the loop. Summarize inner exits for the outer log.

```llvm
&while %running {
    @print(~text)
    &try ~buf.append(%suffix)
    &if %skip { &continue }
    ~text = ~buf.view()
}
```

The continue bypasses refresh. Moving refresh before the continue repairs
both backedges. Refresh before every read also permits a stale value at the
backedge. If a later iteration can read from a different backing source,
a valid end state alone proves too little. Count lost precision, including
mutation before the next read. Defer iterative propagation and CFG reconstruction.

## BL — Borrowed lifetimes

```llvm
define &borrowed %Str @buffer.view(&const %Buffer ~buf) { ... }
declare &borrowed(%dst, failure = null) ptr(&const i8) @inet_ntop(i32, ptr(&const), ptr(i8) %dst, i32)
define &borrowed(~reader/input) ?%Bytes @reader.take(&ref %Reader ~reader, i64 %count) { ... }
define i1 @buffer.append(&ref(invalidate = success) %Buffer ~buf, %Str %part) { ... }
```

Bare `&borrowed` selects the first source parameter. Explicit lists use declared
SSA or mutable names such as `&borrowed(~a, ~b)`. Resolve to zero-based indices
in the shared signature, report them through inspection and map actual receivers.
Reject missing, duplicate and unknown sources. Keep external failure sentinels
inside the result qualifier, reusing EO8. Failure supplies no borrowed payload.
Bootstrap accepts valid metadata and erases it, lowering invalidating references
as ordinary writable references.

`&ref(invalidate)` ends backing guarantees on completion. The success form
applies on the successful edge, including inverted tests, `&try` and loop
conditions. Preserve on failure only when promised. Be conservative for saved
statuses. Ordinary `&ref` carries no declared invalidation. An overwrite such
as fgets changes contents. Advancing a reader need not invalidate earlier
slices. Append and reserve can invalidate even if the allocator stayed put.
Check overlapping input views during the same invalidating call. Trust declared
effects at boundaries. Never recognize a function by name.

BL6 adds nested named embedded fields and one optional terminal `[]`.
Resolve ordinals once and compose with the actual argument path.
`~buf/data` denotes the field itself, `~buf/data[]` the pointed-to storage.
An address of the descriptor or field survives backing replacement. A pointer
element follows backing storage. Inline arrays remain embedded. Preserve
known underlying dependencies, including pointers into the descriptor.
Dereferencing provides no relocation guarantee. Keep dynamic indices,
intermediate dereferences and fine-grained parameter effects for later.

### Invalidate on change, diagnose at first use

Keep the first relevant invalidation per dependency. Reasons are None,
Release, Move, Replace, Mutate and Scope. Explicit release ends an obligation.
Consumption or transfer can lose proof without proving deallocation. Mutation
can invalidate a contract without proving movement. Never invent allocator facts.

```llvm
~buf/data = &addr(~buf/inline[0])
&owned ~other = &move ~buf
~other/data = &addr(~other/inline[0])
```

Rebase destinations on aggregate transfer. Shallow copies retain their original
sources. Redirect independently proven stable backing on local transfers only.
Carry stale self-references through managed transfers until repaired or used.
Whole replacement or a direct field write repairs that destination. Addressing
the slot is allowed. Reading the pointer, writing through it, exposing the
aggregate or returning it checks validity. One unrepaired reaching arm suffices
for a finding. Preserve unrelated siblings. Check known local escapes and
contradictory return sources. Check selected deferred uses at their actual
exit, distinguishing a captured view from a fresh call.

Pilot Buffer views first, then Array growth, reader slices and diagnostic
message records. Verify that deep copying a diagnostic before publication
does not create spurious stale reads. Keep unknown helper effects, raw LLVM
aliases, arbitrary phi/select propagation and general interprocedural inference
outside the proof.

## DI — Definite initialization

Use Inherit, Uninitialized, Initialized and Unknown. A tracked root supplies a
default. Inherit follows the parent. Unknown records a writable escape that
could have supplied a value. At a join, any reaching Uninitialized arm is a
witness. All reaching arms must prove initialization to yield Initialized.
Otherwise retain the gap. A loop read or exit after an escape retains that
gap even when an earlier continue skipped the escape. This does not establish
a replacement for borrowed views.
Override individual paths sparsely. Verify whole managed struct uses against
declared fields recursively, including missing paths. Whole assignment resets
descendant overrides. A valid field may be read before its siblings. Taking a
slot address requires no prior read. Dereferencing a pointer consumes it.
Record unknown writable escapes as gaps. Handle whole-array initializers first.
Leave constant indices to DI6 and dynamic coverage proofs for later.

```llvm
define i1 @point.init(&ref(out) %Point ~point, i32 %x, i32 %y) {
    ~point/x = %x
    ~point/y = %y
    &ret true
}
```

DI4 tracks output parameters marked `&ref(out)`. Pass a writable
address using ordinary reference lowering in both compilers. The callee starts
without prior initialization knowledge and must complete every output on every
successful exit. Existing unmanaged values may be overwritten. Protect live
ownership obligations and reject obvious overlapping outputs. No ownership
transfer, automatic rollback or guarantee about nested borrowed fields.

Normal void completion, true i1, successful fallible results and present
optionals establish outputs. Preserve the edge through guards, negation, local
handling and propagation. Failure may leave partial writes and confers no
initialization guarantee, even for a previously initialized destination.
Every completed call invalidates views backed by the selected output. Check
all captured inputs first. Preserve physical addresses and independent
siblings. On success discard the replaced descriptor's old dependencies.
Existing hidden `!T` output publication still leaves its slot untouched on
failure. Defer arbitrary integer statuses. Evaluate @literal.unsigned as an
output producer. Keep @file.read_stream as &ref because it appends and preserves
partial progress.

## Delivery and review

EO10 adoption review precedes integration. SP1 and SP5 can proceed independently.
BL1–2 can prepare signatures alongside SP work. Review shared state, control
flow, reporting and overhead after SP4 and SP5 before BL3 or DI1. Coordinate
changes to shared emitter files. DI can then progress independently of BL
until the status-effect integration in DI4.

Pause after BL3, BL6, BL9, DI2, DI3 and DI5. Record examples, false positives,
missed cases, costs and go/adjust/stop decisions on the closing issue before
continuing. Review code clarity and the built-in inventory. Require explicit
per-code approval before enforcement. Keep DI6 contingent on DI5. Each syntax
change updates the live language, bootstrap, inspection and built-in references
when implemented. Use small declarative fixtures and existing verification.

| Issue | Scope | Requires |
| --- | --- | --- |
| [SP1](https://github.com/jacogr/xllc/issues/1053) | Give tracked storage stable identities and sparse field paths | EO10 |
| [SP2](https://github.com/jacogr/xllc/issues/1054) | Record immutable state and reversible path changes | SP1 |
| [SP3](https://github.com/jacogr/xllc/issues/1055) | Merge reaching alternatives with the change log | SP2 |
| [SP4](https://github.com/jacogr/xllc/issues/1056) | Check loop entry uses and separate backedges from exits | SP3 |
| [SP5](https://github.com/jacogr/xllc/issues/1057) | Reuse diagnostics for non-fatal findings and pilot metrics | EO10 |
| [BL1](https://github.com/jacogr/xllc/issues/1058) | Resolve borrowed result contracts and external failure sentinels | EO10 |
| [BL2](https://github.com/jacogr/xllc/issues/1059) | Describe unconditional and success-sensitive invalidation | BL1 |
| [BL3](https://github.com/jacogr/xllc/issues/1060) | Report first-use invalidation and pilot Buffer views | BL2, SP4, SP5 |
| [BL4](https://github.com/jacogr/xllc/issues/1061) | Track reassignment, conditional refresh and loop-carried views | BL3 |
| [BL5](https://github.com/jacogr/xllc/issues/1062) | Track borrowed aggregate fields and shallow copies | BL4 |
| [BL6](https://github.com/jacogr/xllc/issues/1063) | Resolve borrowed field paths and terminal dereference | BL5 |
| [BL7](https://github.com/jacogr/xllc/issues/1064) | Follow proven local transfers and allow explicit self-reference repair | BL6 |
| [BL8](https://github.com/jacogr/xllc/issues/1065) | Check scope expiry, escaping views and deferred consumption | BL7 |
| [BL9](https://github.com/jacogr/xllc/issues/1066) | Assess compiler borrowing adoption and gate enforcement | BL8 |
| [DI1](https://github.com/jacogr/xllc/issues/1067) | Report first reads of uninitialized scalar and pointer locals | SP4, SP5 |
| [DI2](https://github.com/jacogr/xllc/issues/1068) | Intersect definite initialization at branches and loop exits | DI1 |
| [DI3](https://github.com/jacogr/xllc/issues/1069) | Check partial initialization of named aggregates | DI2 |
| [DI4](https://github.com/jacogr/xllc/issues/1070) | Track `&ref(out)` initialization on success | DI3, BL2 |
| [DI5](https://github.com/jacogr/xllc/issues/1071) | Review compiler output contracts and initialization findings | DI4 |
| [DI6](https://github.com/jacogr/xllc/issues/1072) | Evaluate fixed-array constant-index initialization after review | DI5 |

[Web bindings #16](https://github.com/jacogr/xllc-bindings-web/issues/16)
can audit current handle contracts independently. Keep callback lifetimes and
synchronous byte access distinct from owned host handles. Require a verified
supporting nightly before adopting future annotations in external catalogues.
