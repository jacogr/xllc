<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Generic destruction and trivial elements

This native implementation plan extends [destruction hooks](ownership.md#destruction-hooks-and-ms4). See the [language reference](language.md#traits-and-constrained-calls) for current support. The Python bootstrap keeps its concrete subset.

## One registration, one requirement

A function decorated with `&hook destroy` registers the destructor for its canonical receiver. In a generic bound the same words require the caller to supply destruction for a type. No prelude is required.

```llvm
&generic T: &hook destroy
define internal void @release(&ref T ~item) {
    ~item.destroy()
    &ret
}

&generic U: %Read + &hook destroy
define internal void @forward(&ref U ~item) {
    @release(~item)
    &ret
}
```

[H2 #927](https://github.com/jacogr/xllc/issues/927) uses one compiler-owned trait identity with a single method, `void @destroy(&ref Self)`. The compiler matches the requested bound by identity. In the example it forwards the second incoming table to the sole bound on `@release`. A concrete caller supplies the table derived from a reachable hook. Preserve canonical matching, overlap checks, adapter reuse and recursive proof of the hook's own bounds.

The internal identity never appears as an authored declaration, import, source index or user-visible name. Inspection reports the real hook, bound and call sites. An ordinary trait named `%Destroy` has no special privileges. An unrelated method named `destroy` can make an explicit receiver call ambiguous. Implicit cleanup selects only the destruction hook.

When migrating, decorate the actual destructor function and retain its required generic constraints. Replace the old destruction-role bound with `&hook destroy`. Remove the old trait method decoration and corresponding destruction-only implementation. Reject the obsolete decoration with migration guidance. Ordinary traits and implementations remain available.

## Which elements need work?

Native callers classify the canonical argument before looking for a registration. Run `make test TEST=lifetime/trivial` for [concrete arguments](../tests/suite/lifetime/trivial/values.xlls) and [observable receiver effects](../tests/suite/lifetime/trivial/effects.xlls).

| Canonical element type | Evidence supplied by the caller |
|---|---|
| Supported scalar LLVM integer or floating-point type | Proven trivial, pass `ptr null` |
| Raw or annotated pointer | Proven trivial for the pointer value only. Never release its pointee |
| Transparent alias | Follow the target type |
| Named resource, including an integer-only file handle | Require a reachable hook. An explicit empty hook still supplies a real table |
| Generic parameter | Require the bound and forward the incoming pointer unchanged |

A failed lookup is an error. Never turn missing, inaccessible, conflicting or unsatisfied registrations into null. Do not infer triviality by examining fields, aggregate layouts, fixed arrays, vectors or opaque storage. Element eligibility does not authorize direct ownership of a bare pointer or change what ordinary bindings own.

## Passing the table

Keep size and alignment arguments and one pointer per bound in source order. The destruction adapter still receives the object address and the original table as context. Only the internal destruction bound admits null. A non-null table always has a callable first slot. Ordinary trait dispatch retains its existing requirements.

- For known trivial destruction, preserve type checks and observable receiver evaluation, including index effects. Omit the destructor call.
- For a forwarded bound, pass or capture the pointer unchanged. At invocation, branch on the table before computing the method address or loading the slot. Null skips only this operation. Continue through older cleanup entries.
- Keep ownership availability independent. A moved owner owes nothing, a definitely live owner needs no activation test, and an ambiguous owner still needs its guard. Preserve provisional transfer rules and inspection events.

For `%Array(%Array(i32))`, both array levels have real destructors. The outer adapter captures the inner array's layout and its non-null destruction table. The inner adapter captures the integer layout and null element table. Each array releases its own backing allocation. The same chain for `%Array(%Buffer)` reaches a real buffer hook for every live element. The library chooses which elements it owns and in what order to release them.

The physical argument list stays the same, but an older callee may dereference a null table. Rebuild separately compiled consumers with null-aware dispatch before supplying trivial evidence across that boundary.

## Delivery and review

1. [TD1 #939](https://github.com/jacogr/xllc/issues/939) guards explicit and automatic indirect destruction. The [erased boundary fixture](../tests/suite/lifetime/nullable/boundary.xlls) supplies null and non-null tables through raw LLVM calls. Run `make test TEST=lifetime/nullable` to check the protocol.
2. [TD2 #303](https://github.com/jacogr/xllc/issues/303) supplies null arguments for proven trivial values. Check aliases, pointers, missing handle hooks, empty hooks and mixed bounds.
3. [TD3 #940](https://github.com/jacogr/xllc/issues/940) verifies forwarded and separately compiled contexts, element order, surviving pointees and exactly-once backing releases. Compare integer, buffer and nested integer arrays at `-O0`, `-O1` and `-O3`.

A null table avoids an indirect call. A loop may still visit every element. Record whether the branch or loop survives under each optimization level without making optimizer behavior a test requirement. Review those results before considering further changes. No source predicate, extra flag, bulk ABI or specialization is required.
