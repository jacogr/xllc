<!--
Copyright (c) 2026, 2027 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Reference inventory delivery record

The [inspection reference](../tooling.md#auditing-callers-and-function-addresses) describes the released command.
Use it to audit calls and address uses across one resolved source graph.
It adds no caller policy, linkage rule, escape analysis or call graph.

## Query and identity

```sh
xllc inspect node/main.xlls --refs '*' --json
xllc inspect node/main.xlls --refs '*' -Dnode_public_tiny
```

Quote the star to prevent shell expansion. Resolve each site once. Wildcard
JSON has no single target. Each reference carries its target candidate and
optional zero-based enum member, plus the existing source, half-open byte
range, spelling, kind and optional enclosing declaration. For macro sites,
interpret the optional `expansion` within `enclosing`. Two invocations in
one function can share the same source range. Shared opaque types have a
common identity, so qualified lookups of the same opaque type can return
the same sites even when the named targets differ. Text shows the
location, enclosing name when known, kind and target in the same source
order. Keep named lookups and grouped usage distinct. A failed resolution
returns diagnostics and available settings but omits the inventory and sites.
Never present an incomplete collection as a successful audit.

Every mode returning declarations uses the same authored candidate order
for the same graph and settings. The breaking change removes the redundant
declaration index from usage and reference targets. Use
`declarations[candidate]` and `declarations[enclosing]` directly. Indices
are local to a result. Focused symbol and function queries stay focused.

Include private and internal definitions, ordinary, dormant and shared
prototypes, globals, types, aliases, constants, enums, traits and anonymous
`&impl` rows with their source and header ranges. Preserve the separate
macro inventory. Only selected tests enter under `--tests`. Exclude inactive
branches, unloaded files, generated helpers and anonymous raw fragments
without candidate identity. Absence says nothing about other configurations.

## Physical symbols

For participating functions and globals, expose the existing numeric
`owner` candidate, including self and index zero. A prototype can point
forward to its definition. Two providers can claim the same physical
symbol while retaining different source sites. Follow one hop to the
self-owned row. A global alias owns its own symbol. Omit the field for
inactive prototypes and other namespaces. Preserve the existing string
owner on focused enum members. Physical ownership neither grants access
nor guarantees that LLVM receives exactly one header.

## Delivery and review

The compiler changes shipped in [nightly 0.0.270102.1320-3488f68](https://github.com/jacogr/xllc/releases/tag/nightly-0.0.270102.1320-3488f68).
R2 and R3 followed the R1 review in parallel. R5 joined the reviewed R2
and R4 changes. The bindings migration followed verification of the nightly.

| Issue | Merged change | Review evidence |
|---|---|---|
| [R1](https://github.com/jacogr/xllc/issues/1400) | [Established IDs before signature resolution](https://github.com/jacogr/xllc/pull/1407) | Visibility, activation, diagnostic order, spans and generated code matched the baseline. |
| [R2](https://github.com/jacogr/xllc/issues/1401) | [Rendered candidates directly and removed the compact mapping](https://github.com/jacogr/xllc/pull/1408) | Identical inventories across modes, including dormant imports and shared owners. |
| [R3](https://github.com/jacogr/xllc/issues/1402) | [Captured enclosing identity during collection](https://github.com/jacogr/xllc/pull/1409) | Repeated macro calls retained their distinct invocation and enclosing IDs. |
| [R4](https://github.com/jacogr/xllc/issues/1403) | [Sorted compact rows and removed exact duplicates in place](https://github.com/jacogr/xllc/pull/1410) | Same-range targets, members, callers, roles and expansions remained distinct. |
| [R5](https://github.com/jacogr/xllc/issues/1404) | [Added wildcard JSON and text](https://github.com/jacogr/xllc/pull/1411) | Both formats agreed across 26,443 Ragnaröx sites. Named queries retained their output. |
| [R6](https://github.com/jacogr/xllc/issues/1405) | [Updated help and migration guidance](https://github.com/jacogr/xllc/pull/1412) | Measured both Ragnaröx configurations, checked calls separately from addresses and verified the downloaded release. |
| [R7](https://github.com/jacogr/xllc-bindings/issues/71) | [Updated the libc harness](https://github.com/jacogr/xllc-bindings/pull/72) | Checked active origins and self-owned ABI rows separately. Removing the malloc reference failed the activation check on all three platforms. |
