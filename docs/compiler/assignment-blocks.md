<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Local assignment blocks and later zero stores

Proposed work. The two changes can ship independently. The examples below
show the intended spelling once assignment blocks land.

## Assignment blocks

An ordinary explicitly typed mutable declaration can end with a list of
relative writes. Read the declaration up to the block exactly as today.

```llvm
~s: %State {
    count = 3,
    capacity = mul i64 ~s/count, 2,
    history/services = ~view,
    list[@index()]/value = @read(),
}
```

The long form defines the semantics.

```llvm
~s: %State
~s/count = 3
~s/capacity = mul i64 ~s/count, 2
~s/history/services = ~view
~s/list[@index()]/value = @read()
```

Omitted fields retain their ordinary initialization state. Write
`~s: %State = %previous { ... }` to start from a copy. Evaluate the base
initializer once under the normal visibility rules. Publish the binding
before the first write. Each entry sees earlier writes, including repeated
writes to the same field. Resolve its destination once before evaluating its
right-hand side. The prefix applies only to the destination. Index expressions
and operands use ordinary name lookup.

To start from zero, say so explicitly. This example assumes a compatible
enclosing result for propagation.

```llvm
~out: %AssuranceOutcome = zeroinitializer {
    assignments = &try @slice.sub(%slots/assignments, 0, %n),
    available = &try @slice.sub(%slots/available, 0, ~count)
}
```

This means exactly the following.

```llvm
~out: %AssuranceOutcome = zeroinitializer
~out/assignments = &try @slice.sub(%slots/assignments, 0, %n)
~out/available = &try @slice.sub(%slots/available, 0, ~count)
```

A failed first call skips the second. A failed second call leaves the first
store in place. Both propagate through ordinary selected cleanup. The braces
introduce no scope, implicit cleanup, transaction or temporary aggregate.
The first version excludes inferred declarations, reference and owner
declarations, updates to existing roots, nested shorthand and free statements.

## Delivery and review

### [Z1](https://github.com/jacogr/xllc/issues/1312) — Reuse bulk zeroing for later whole-local assignments

Independent of AB1–AB3. Follow up on #1310 and #1311 in the native compiler.
Before Z1, the declaration annotation gate in `@scalar.bulk_zero` excluded this case.

```llvm
~data: [5 x [343730 x i8]]
~data = zeroinitializer
```

Recognize a bare, already declared, ordinary mutable local with its own
storage and an exact zero initializer. Reuse the declaration eligibility
checks and `@scalar.zero` with the resolved destination. Preserve shape,
size, layout, traversal budget and alignment safeguards. Keep ordinary
assignment checks, initialization and borrow updates, and the assignment
source span. Leave fields, indices, aliases through references, ownership
transitions, raw LLVM stores and unsupported layouts on their existing paths.

Compare declaration and later writes for both the example and
`[1023 x [144 x i8]]`, plus an array of nested managed records. Check emitted
IR, repeated clearing after nonzero writes and observable zero contents.
Keep small, unsupported and indirect controls. Record Clang O0/O3 timings
with an escaping destination and bounded runs. Review before widening scope.

### [AB1](https://github.com/jacogr/xllc/issues/1313) — Recognize the trailing block and preserve operand commas

Start independently. Establish the native scanner boundary with focused
fixtures or a scanner probe before enabling lowering. Use the existing
logical statement and balanced groups. Only consider a final top-level
brace group following a complete typed declaration or initializer on the
same logical statement. Require a relative assignment at the start of the
group. Preserve LLVM aggregate types, constants, empty aggregates and nested
braces. In `= { i32 1, i32 2 } { tag = 42 }` only the second group qualifies.
Do not reinterpret `= { tag = 42 }` as implicit zeroing.

Within the block, a top-level comma separates entries only when the next
significant tokens form a field-first destination with an ordinary assignment
`=`, or the block ends. Keep other commas in the operand span. Scan forward
over tokens and balanced groups, skipping comments and respecting strings.
Avoid rescanning the entire remaining operand at every comma.

```llvm
capacity = mul i64 ~s/count, 2, list[~i]/value = @read(),
```

The first comma belongs to `mul`, the second starts the next entry and the
last is optional. Cover this on one line and across lines, plus nested calls,
aggregate operands, comments, quoted punctuation, missing separators and
empty right-hand sides. Preserve malformed operand diagnostics through the
ordinary parser where possible. Review the split and LLVM passthrough before AB2.

### [AB2](https://github.com/jacogr/xllc/issues/1314) — Lower native entries through ordinary assignments

Depends on AB1 review. Implement both examples above. Carry the declaration
name span separately from the written destination. Resolve the binding afresh
per entry. Accept the bare first field and continue normal field and index
resolution. A single field always means a write to that field. Avoid inferred
binding creation, owner restoration, synthetic source and fabricated offsets.

Reuse assignment preparation, lifetime capture, access checks, propagation
and store completion in order. Preserve the final destination shape for
`list[i]` versus `list[i]/value`. Check first and nested field errors, unknown
indices, read-only writes and operand failures against real text and JSON
ranges. Keep suggested edits within the entry. Compare initialization and
borrow findings with handwritten writes.

Use fixture pairs for the multiply and both slice calls. Check success,
first failure and second failure with observable call order and deferred
cleanup. Include repeated destinations, earlier-field reads, use before
initialization and a side-effecting index. Compare expanded instructions
and runtime behavior at O0/O3. Review before bootstrap adoption.

### [AB3](https://github.com/jacogr/xllc/issues/1315) — Match the bootstrap subset and document availability

Depends on AB2 review. Mirror the scanner boundary with the bootstrap's
balanced units. Pass a separate destination root through `resolve` and
`assign`. Flush each store before resolving the next entry. Preserve the
existing supported operand and propagation subset and LLVM passthrough.

Run shared handwritten and shorthand fixtures in both stages, including
the two-comma multiply, indexed order and both failure edges using supported
signatures. Check ordinary declarations and aggregate constants unchanged.
Keep tests in fixture data. Update the language reference and bootstrap
coverage, run the full suite and `make verify`, then review before migrating
compiler sources.
