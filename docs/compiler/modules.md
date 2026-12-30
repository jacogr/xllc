<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# M · Module composition and visibility

The [language reference](../language.md#source-inclusion) describes current source composition. This note explains visibility and resolution. See [binding lookup](../bindings.md) for module roots and the [module delivery plan](module-plan.md) for adoption history.

## One compilation, explicit dependencies

Compose one textual LLVM module. Resolve quoted paths relative to their containing physical source. Use canonical paths and dense source IDs for identity within this compilation, irrespective of suffix. An angled request selects a source through an explicit directory root. After that selection the same rules apply to both kinds of source. Keep every active dependency edge, including repeated directives, back edges and different aliases of one physical source. Process that source once. Keep source inventory distinct from binary assets. Apply OS guards before discovery.

```llvm
&include "parser/state.xlls"
&import "lexer.xlls" {
    %Token,
    &Token::Identifier,
    @token.read
}
&import "str-key.xlls" {}
&import <stdlib.h> as libc
&import "other.xlls" as other
```

- An include gives directional access to eligible declarations in the included source and its transitive includes. A child gains no access to its parent or siblings merely by being included. Cycles are allowed.
- An import consumes a provider's public interface, including public declarations in its include closure. It never implicitly re-exports what that provider imported. Registrations belong to the importing physical file, including before the directive.
- Selective entries retain sigils. Select enum members individually. Empty braces bring the source and its registered behaviour into the dependency graph without introducing names. No individual rename, grouped methods or wildcard selection.
- A namespace precedes a complete spelling, as in `libc::@malloc`, `other::%Token`, `other::&Token::Identifier` and `other::%Key::hash(~slot)`. No implicit unqualified lookup. Several providers can contribute to one namespace. Repeating an identical registration is harmless. Reject a use with incompatible or different physical targets and cite the competing providers.
- The compiler's own sources use explicit selections for public dependencies. Retain includes for intentional internal sharing. Namespace imports remain available to users.

Keep LLVM physical names unchanged. No mangling, reserved module prefixes, new numbering scheme or extension-specific naming policy. Distinct definitions with the same physical name conflict even through different namespaces and even when private. Suggest distinct LLVM names. Preserve ordinary native text outside extension sites. Composition requires mutually compatible native LLVM fragments, including metadata and attribute numbering. This front end does not replace the LLVM linker.

## Visibility of spellings

| Visibility | Same file | Include closure | Public interface |
|---|---|---|---|
| private | yes | no | no |
| internal | yes | yes | no |
| public (default) | yes | yes | yes |

Derive function and global visibility from LLVM linkage, retaining the actual linkage for emission and inspection. Add one optional leading modifier to managed declarations. Consume it during expansion.

```llvm
private %ParserState = &struct { position: i64 }
internal %Offset = &alias i64
private &const MaxDepth = 32
internal &enum State { Initial, Complete }
private %Key = &trait {
    i64 @hash(&const Self)
}
```

No new modifier on plain native types. Enum members inherit the owner's visibility. Trait slots form one contract. Fields and slots have no independent import bits. Each alias has its own visibility. Validate its target at the declaration site.

Check names the author spells. A caller importing only `@buffer.create` can infer its return type, select its fields, use `&typeof` or name that inferred type through a local alias. Explicitly writing `%Buffer` requires access to that spelling. This policy allows private return types and carries no promise of field encapsulation.

Importing a type alone never imports ordinary receiver operations. For `%Buffer` selected explicitly, also select `@buffer.append` to call it by receiver. For namespace-derived receivers try that provider's public operation first, then eligible explicitly visible extensions. Preserve receiver provenance through inference and transparent aliases, independently of canonical type equality. Keep existing generic bound dispatch rules. Never search arbitrary namespaces. No overload selection based on result context.

## Discovery and resolution

Keep the existing two passes. Separate authored lookup, legal source access and physical emission.

1. Collect the graph, declarations and literal symbols in deterministic order. Resolve all forward registrations after discovery. Preserve occurrence spans and the include/import sites separately.
2. Build one candidate index by canonical name. Retain every authored occurrence in the ordered declaration collection with a chain for repeated keys. Keep the existing separate literal key index. Physical lookup must never grant visibility.
3. Compute the two source closures, eligible names and source-local mappings. Resolve explicit imports against each provider's include closure. Register all physical definitions before external candidates. Resolve interfaces and check duplicates and activation against those definitions.
4. Resolve implementations, then validate owning interfaces before freezing the module. Discovery must cover references in retained definitions, headers, initializers and raw spans. Retain existing mapped edits for qualified uses. Verify any late generated dependencies before final output.
5. During emission validate body references and lower extensions. For composed managed layouts emit the module preamble first, then the required named struct definitions ahead of layout-dependent uses. Preserve native type ordering constraints, authored inspection order and original spans. Avoid wholesale reordering of native fragments or independent sorting of bodies.

### Bitsets

Allocate three fixed, zero-initialized arena-backed rows per source after collection. Check dimensions for overflow. Use direct ordered edges for provenance, never hash iteration order.

| Row | Width | Initial contents and closure |
|---|---|---|
| includes | source count | Self and active include edges, transitively closed |
| reachable | source count | Self and all active include/import edges, transitively closed |
| visible | declaration count + literal symbol count | Own names, eligible included names, then explicit local selections |

For each intermediate source k, union row k into every row containing k. Repeat separately for each source matrix. Cycles require no special traversal. Freeze the declaration count before computing offsets. Use the declaration ID for ordinary names and that count plus symbol ID for constants and enum members. Unused declaration bits are harmless. Keep individual enum names distinct from standalone dotted constants. Use original IDs in diagnostics and inspection.

Ordinary candidate visibility costs a bit test. Namespace lookup checks the provider's include row and public eligibility. Imports and the consumer's own aliases never leak via inclusion. Retain small explicit export or alias mappings only where exposed and physical spellings differ.

## Shared opaque types

Distinct files composed through includes, quoted imports or angle catalogues may each declare the same public `%FILE = type opaque`. The declarations share one named type and emit one LLVM definition. A caller that imports only a maker and a consumer can pass an inferred `ptr(%FILE)` between them. To spell `%FILE`, include or select the type from either provider, or qualify the name through a namespace. Each file retains its own access checks.

A `ptr(%FILE)` can be stored, passed, compared and measured. With `ptr(ptr(%FILE)) %p`, the expression `%p[]` reads a pointer slot. A second dereference requires the unknown layout of `%FILE`. Managed storage, indexing, layout queries and generic arguments that need this layout report `unsized_type` at the operation and identify the opaque declaration. Use the provider’s handle operations to access the object. Ordinary LLVM instructions remain subject to LLVM validation.

A different name such as `%DIR` remains a distinct type. Repeating the declaration in one file of a composed module or mixing it with a concrete or managed definition is an error. Standalone raw IR retains LLVM validation.

## Mixed sources and external declarations

Sources can contain declarations, definitions, types and behaviours together. Definitions always participate. There is no call graph pruning. Use `@create = &alias @foo_create` to add a name for a public function. Both names work before or after the alias, in local calls and addresses, in explicit selections and through namespaces. Several aliases can target one physical function. Repeating the same mapping keeps its first site. The target must be an actual function declared in the author's source or include closure. Reject alias chains, imported targets, private or internal functions, storage and name collisions.

Each provider exposes both spellings while sharing one physical declaration and ABI. Selecting a name grants that spelling alone. The alias itself never activates a prototype. Inspection records the exposed name and its source site separately from the canonical function. Native LLVM `alias` remains a separate storage definition.

Activate an external declaration when any of these applies.

- It belongs to the root's include closure, preserving explicit native composition.
- A selective import requests it, even without a later use.
- A namespace reference resolves to it, including an address-only use.
- A retained definition, initializer or other emitted source needs it.

An empty import selects no external directly. A definition in that source can still require one. An unused external candidate from an imported provider reserves no physical name. Keep the authored inventory complete. Represent inactive, canonical and reused occurrences with a physical owner ID (negative, self or other). Emit one compatible physical target deterministically. Keep source identity for type inference, provenance and diagnostics even when physical emission is shared.

```llvm
; memory.xlls
declare ptr @malloc(i64)
declare void @free(ptr)
declare void @exit(i32)

; Allocate bytes through the host allocator.
define ptr @memory.allocate(i64 %size) {
    %p = call ptr @malloc(i64 %size)
    ret ptr %p
}
```

Importing only `@memory.allocate` emits the definition and activates `@malloc`. Neither `@free` nor `@exit` activates through this import alone.

### Compatibility

The [opaque handle plan](opaque-handles.md) describes the narrow extension for public native opaque types repeated across distinct sources.

Keep exact managed interface comparison for one exposed spelling in the same scope or namespace and for managed definitions. Ignore parameter names and harmless local binding differences. Respect canonical aliases, generic constraints, passing modes, ownership transfers and outcomes. Reject ambiguous imports instead of choosing by order. Suggest a single selection or distinct namespaces.

Separate providers may offer plain external declarations returning `ptr`, `ptr(i8)` and `ptr(%Buffer)` for the same LLVM function. Preserve each interface, including nested pointer annotations. Relax comparison only for ordinary pointer values with identical lowered address space and provably identical physical ABI. Keep ordinary operand checks unchanged. Reject uncertain compatibility, different scalar widths, unrelated by-value aggregates, reference or view differences, different calling conventions, variadic tails, ABI attributes, outcomes, ownership or generic contracts. Reject unrelated private/internal definitions and function/global conflicts. Keep opaque native cases under LLVM verification where XLLC lacks a supported declaration model.

### Build inputs

Retire `&link` and `&link file` including provider-driven argument injection and implicit link requirements. Diagnose obsolete directives with concrete driver alternatives. Document the report schema transition. Preserve explicit invocation and link input reporting and file dependencies. Library layout belongs to the build. Keep ordered, repeatable options on executable builds.

```sh
xllc build main.xlls -Lvendor/lib -lfoo -o app
xllc build main.xlls --link-input build/foo.o -o app
```

Retain `--link-arg=ARG` and the existing driver checks. No new build system or project manifest.

## Body validation

Check all known global references through their originating source, including quoted names, callbacks, native operands, initializers and spans otherwise copied directly. Never interpret strings, inline assembly contents or comments. Apply strict resolution to managed syntax and known type positions. Preserve unknown native constructs for LLVM.

For ambiguous native `%` references, keep a temporary function-local collection only for spellings matching inaccessible named types. Skip numbered slots. Record the first possible use or a persistent local marker, whichever arrives first. A local definition clears any possible use and keeps the marker until function completion. Seed parameters and recognize SSA destinations, labels and annotated results. Account for forward references, including phi operands, and avoid treating another function's blockaddress label as a type. Diagnose only outstanding uses. Local wins in opaque contexts, so a same-spelled SSA name can mask an inaccessible native type. Explicit managed type uses stay strict. No general LLVM instruction parser or permanent SSA inventory.

Distinguish unknown managed symbols, missing imports, private access, internal access and physical conflicts. Report symbolic codes, use and declaration locations, and a legal remedy. For internal access suggest an include. For private access suggest a public operation or a deliberate linkage change. Never suggest importing an inaccessible name.

## Behaviour and owning APIs

Keep a single registration per canonical trait/type association across the compilation, including third-party implementations. Reject duplicate or overlapping patterns globally. Validate trait, type and method names (including convention-selected targets) in the implementation's declaring source. Retain the physical targets. A private target can participate through a validated registration without becoming directly callable.

```llvm
&import "str.xlls" { %Str }
&import "map.xlls" { %Map, @map.insert }
&import "str-key.xlls" {}
```

The empty import makes a separately declared implementation reachable. An unrelated sibling cannot satisfy the requirement. Check the requesting source's reachable row whenever choosing a concrete registration, even for cached tables. Recurse from that same requester for concrete nested requirements. A supplied generic bound forwards its existing table. A generic function never has to discover all concrete callers' element types. Diagnose an unreachable provider separately from a missing registration and suggest an empty import where appropriate.

An owning signature introduces no implicit dependency on a cleanup provider. This holds for dormant declarations, imported results and nested generic owners. Callers import consuming functions by name or use an ordinary visible receiver operation. Only explicitly declared trait bounds require evidence at the call site.

## Inspection and migration assistance

Keep ordinary `inspect` shallow. Report ordered direct edges against the source inventory with directive ranges, including duplicate edges and empty selections. Retain exposed and physical identity, declaration origin, activation and qualified first-use provenance. Distinguish an authored declaration from its emitted owner. Keep reported source and member IDs independent of internal bit offsets.

Run `xllc inspect stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" --usage --json` for the whole discovered graph. Reuse body resolution and discard generated sections. Do not invoke LLVM or the linker. The extra mode may diagnose incomplete bodies. M16a must work before visibility enforcement, recording resolvable sibling uses even when the new policy would reject them. Never rely on successfully checking a file in isolation to find its missing dependencies.

- Group by referencing source, authored target and usage kind. Retain the first original half-open byte range and optional enum member ordinal. Counts can wait. Avoid double counting discovery and replay.
- Identify direct includes, transitive includes, selective and namespace uses and inaccessible candidates. Preserve the target's originating declaration even when the physical owner differs. Direct edges suffice for reconstructing paths. Do not serialize closure matrices.
- Record explicit references, including resolved ordinary receiver operations. Keep inferred types, layout lookups, generated adapters and forwarded tables out of named import suggestions. M16b reports actual implementation evidence dependencies separately.
- Group suggested public selections deterministically by legal provider with relative paths and exposed names. Retain namespace intent. For incompatible views suggest separate namespaces. Offer include guidance for internal access and no illegal selection for private access. Avoid fabricating a fix when provenance is uncertain.
- Report absent explicit uses as such. Imports can supply behaviour and includes may intentionally re-export names. Never promise that an edge can be deleted. Ambiguous native identifiers and opaque strings limit coverage.

Illustrative usage rows, with declaration and member positions referring to the ordered inventory, could look like this.

```json
{
  "dependencies": [
    {"source": 0, "target": 1, "kind": "include", "range": [0, 23]},
    {"source": 1, "target": 2, "kind": "include", "range": [0, 21]}
  ],
  "usage": [
    {"source": 0, "declaration": 17, "kind": "transitive", "range": [312, 318]},
    {"source": 0, "declaration": 22, "member": 3, "kind": "transitive", "range": [426, 444]}
  ]
}
```

### Reference queries

Use `inspect --refs` to find uses of a function, global, type, trait or symbolic literal before editing its declaration. Use the root that selects the relevant files and OS guards.

```sh
build/xllc inspect stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" --refs @cli.usage
build/xllc inspect stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" --refs @usage.describe --json
build/xllc inspect stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" --refs %Buffer
build/xllc inspect stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" --refs '&Status.Success'
build/xllc inspect stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" --refs '&Token::Word'
```

With `--refs NAME --tests`, start the source walk in test mode for the selected physical root, as for `test FILE`. Descend into dependencies in production mode. Resolve the active graph without constructing a test harness. Keep each authored test in declaration order so references can identify its enclosing declaration even when descriptions repeat.

Keep ordinary inspection shallow and `--usage` grouped by dependency. Choose either `--refs NAME [--tests]` or `--usage`, with optional `--json` last. Resolve the sigil-bearing target once using authored identity. Use the root's registrations for exposed and qualified spellings. Allow a unique authored name elsewhere in the graph for private helper searches. Diagnose unknown or ambiguous targets with actionable locations where available. A known target with no observed sites succeeds with an empty list.

Reuse the second pass and scanner replay without invoking LLVM or a linker. Observe uses before the cross-file filter and earliest-use grouping, including receiver resolution. Filter by target before storing sites. Keep the enclosing declaration and original half-open byte range. Deduplicate observations of the same target at the same physical span. Order by source inventory position and byte offset. Exclude declarations of the target, import registrations, comments, strings and generated uses.

- **M17a functions.** Include recursion, repeated calls, same-file uses, qualified and selective calls, receiver and deferred calls, explicit native calls and address uses such as callback initializers. A reference to a function pointer does not establish who calls it indirectly.
- **Globals.** Replay explicit LLVM operands by resolved declaration identity. Include repeated sites in one initializer and the full namespace prefix on qualified operands. A global target always yields `reference` rows and zero callers.
- **M17b types.** Include explicitly written resolved names in signatures, fields, nested annotations and generic arguments. Preserve the written alias identity. Skip inferred types and ambiguous native SSA spellings.
- **M17c literals.** Match a standalone constant or one enum member by resolved identity. Keep a dotted constant distinct from a double-colon member and preserve its member ordinal where applicable.

Text shows the target location, each file, line, column and enclosing name, then totals for sites, distinct calling functions and files. Only confirmed calls contribute to the caller count. JSON retains the source and declaration inventories. Add a `target` object using the authored identity fields from `--usage` and a `references` array. Each row has `source`, `range`, `spelling`, `kind` and, when available, `enclosing` indexing the declaration inventory. Render `spelling` directly from the source range so distinct aliases retain their written names under one target. Use `call` or `address` when established and `reference` otherwise. A global initializer can enclose a reference without being a caller.

Check the result against the original signature-change question. At revision `1789398`, `@usage.describe` had two same-file calls hidden by the dependency audit. The 34 calls to `@cli.usage` in six functions collapsed to two usage groups. Use small stable fixtures for regression assertions and cross-check the current compiler separately.

### Symbol inspection

Use `inspect --symbol` to explore a single declaration. Use ordinary inspection for the module inventory, `--usage` for dependencies and `--refs` for inbound references. Select one mode per invocation.

```sh
build/xllc inspect stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" --symbol @edits.incoming --json
build/xllc inspect stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" --symbol %Buffer
build/xllc inspect stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" --symbol '&Token::Word'
```

**Selection and output.** Share authored target selection with `--refs`. Keep the query spelling, candidate identity and optional member separate from usage collection. Leave reference-specific observations with that mode. Respect root registrations, qualified names, unique private helpers and ambiguity diagnostics. Looking up a declaration never activates it or substitutes a physical name.

Return `success`, `diagnostics`, `sources` and, on successful selection, one `symbol` with its kind and existing declaration fields. Keep original source indices and half-open byte ranges. Omit graph edges and the module-wide declaration inventory. Make text and JSON self-contained. Include inline signatures with parameter names, modes and types, generic parameters, return contract, linkage and declaration location where available. Do not follow signatures into bodies recursively.

- **Declarations.** Show globals, constants, enum owners and individual members with their owner. Keep dotted constants distinct from members. External functions have a signature only.
- **Definitions.** Add scoped parameters and locals, outgoing calls and cleanup to the same report. Preserve inferred bindings, shadowing and sparse SSA annotations. Report direct, receiver, trait, deferred and propagated calls at their original sites. Use bounded recognition for native calls. Keep indirect targets unknown when unresolved. Taking an address alone is never a call. Explain [cleanup](native-plan.md) with ordered action IDs, exit sites and live guards. Distinguish possible cleanup from guaranteed execution.
- **Types and aliases.** Preserve the immediate alias target and canonical type. Show canonical fields with indices where known. Stop recursion at named references and leave target byte offsets to LLVM. Scan ordered candidates once for associated operations. Separate prefix-only helpers from compatible receivers using the canonical naming convention, and first parameter. Include each signature inline once. A matching first parameter alone does not establish association. Substitute known generic arguments, retain free parameters and explain eligibility in the root context. Selecting a type never imports its operations.

**One body.** Start with interface-only results. For a selected definition reuse `@module.prepare`, normal module emitter and asset setup, then invoke `@emit.item` only for the selected authored origin. Check diagnostics after recovery. Keep preparation errors such as broken delimiters or missing imports and errors in the selected body. An invalid local in a sibling or callee with a valid signature should have no effect. Skip whole-module replay, publication and LLVM tools. Serialize before function teardown or retain stable identities and copied facts. Ordinary builds need no observation buffers.

Review on `@edits.incoming` and `%Buffer`. Check one committed function, compare observed calls with source and measure response size. Keep separate projection flags and any changes to the existing `--refs` envelope out of this round.

## Bootstrap and boundaries

Python remains a build-only translator for controlled sources. Process selective and empty file imports as include-once composition. [Controlled header imports](bootstrap.md#controlled-imports) additionally substitute selected provider aliases in their own importing file. Consume managed linkage modifiers and order required record layouts before their uses. No general namespace support, visibility checking, physical ABI coalescing or automatic ownership cleanup is needed in Python for M. [G11](bootstrap.md#g11-ordinary-lexical-cleanup) separately covers explicit deferred calls. Compiler sources must stay within the intersection until both implementations support a change.

Track [declaration-only imports and selective activation of definitions](bindings-plan.md#later-module-work) separately. Defer declaration-only includes, explicit re-export, individual import aliases, wildcard selection, explicit implementation selection, orphan restrictions, private fields, project manifests, independent module linking, mangling and automatic removal of dependencies. Preserve the [gradual adoption follow-up](https://github.com/jacogr/xllc/issues/288) separately.
