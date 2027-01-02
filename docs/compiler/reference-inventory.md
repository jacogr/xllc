<!--
Copyright (c) 2026, 2027 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Reference inventory delivery plan

This plan describes a proposed change to [inspection](../tooling.md#inspection-json).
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
range, spelling, kind and optional enclosing declaration. Text shows the
location, enclosing name when known, kind and target in the same source
order. Keep named lookups and grouped usage distinct. A failed resolution
must fail the command and retain diagnostics, sources and available settings.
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

1. [R1](https://github.com/jacogr/xllc/issues/1400) establishes IDs before
   signature resolution. Review visibility, activation, diagnostic order,
   source ranges and unchanged IR and bitcode before R2 and R3 start.
2. [R2](https://github.com/jacogr/xllc/issues/1401) renders candidates directly
   and removes the compact mapping. Review cross-mode parity, forward and
   shared owners, dormant imports and downstream consumers.
3. [R3](https://github.com/jacogr/xllc/issues/1402) runs alongside R2 after R1.
   Record enclosing identity at collection, including signature extents,
   initializers and nested expansions. Do not infer it from ranges.
4. [R4](https://github.com/jacogr/xllc/issues/1403) follows R3. Sort compact
   records deterministically and collapse exact duplicates in place without
   a hash index. Review same-range ties across targets, members, callers,
   kinds and macro provenance. Compare named results, peak memory and time.
5. [R5](https://github.com/jacogr/xllc/issues/1404) joins reviewed R2 and R4.
   Integrate wildcard text and JSON. Review CLI errors, ordering, aliases,
   tests and parity against named queries on real inputs.
6. [R6](https://github.com/jacogr/xllc/issues/1405) follows R5 review. Measure
   both Ragnaröx configurations above, including output size and peak memory.
   Demonstrate a caller and address-use audit. Update help, tooling and agent
   guidance. Verify a downloaded nightly after green master CI.
7. [R7](https://github.com/jacogr/xllc-bindings/issues/71) follows that nightly.
   In the libc harness check all active authored origins by owner presence.
   Build the physical ABI dictionary only for self-owned rows using original
   indices. Retain duplicate checks. Remove a generated malloc reference as
   a negative control and test shared prototypes separately. Review Darwin
   arm64 and Linux arm64 and x86-64 results plus LLVM and web catalogues.
