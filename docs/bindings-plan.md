<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Embedded bindings and compiler adoption

This is the delivery plan for [the bindings track](https://github.com/jacogr/xllc/issues/435). The [installed catalogue reference](bindings.md) describes the embedded provider and disk override. The goal is to move just the executable, import a header and build. LLVM and the target libraries remain external prerequisites.

The [X1–X14 extraction plan](extraction.md) supersedes the embedded distribution goal for future work. Keep the existing catalogue in place through X12.

## Delivery

| Step | Requires | Deliverable |
|---|---|---|
| [C8](https://github.com/jacogr/xllc/issues/436) | Independent | Support module-level OS guard blocks in both stages |
| [C9](https://github.com/jacogr/xllc/issues/437) | C8 | Consolidate shipped .xlls headers and cover compiler libc and POSIX needs |
| [C10a](https://github.com/jacogr/xllc/issues/438) | C8 | Bootstrap explicit header imports and provider aliases |
| [C10b](https://github.com/jacogr/xllc/issues/439) | Independent | Bootstrap slice embedding and marked aggregate types |
| [C11a](https://github.com/jacogr/xllc/issues/433) | C10b | Prove the static slice inventory and canonical receiver lookup |
| [C11b](https://github.com/jacogr/xllc/issues/440) | C9, C11a | Generate a deterministic host-specific inventory |
| [C12](https://github.com/jacogr/xllc/issues/441) | C11b | Load embedded bindings lazily and preserve explicit overrides |
| [C13](https://github.com/jacogr/xllc/issues/442) | C12, C10a | Build the compiler through its own selective header imports |
| [C14](https://github.com/jacogr/xllc/issues/443) | C13 | Ship and test a standalone executable |
| [C15](https://github.com/jacogr/xllc/issues/444) | C12 | Expose catalogue inventory and exact source through inspect |

Keep each intermediate checkout buildable from source. C8 and C10b can start together. C9 and C10a can use independent fixtures once guards land. C11a proves the representation with a small constant table before C11b generates it. C15 can proceed alongside compiler adoption.

## One maintained file per header

Map the relative path under `bindings/` to a header key by replacing the final `.xlls` with `.h`. For example, `bindings/sys/wait.xlls` supplies `<sys/wait.h>`. Reject absolute paths, empty components, traversal, invalid keys and collisions. Derive discovery, staging and inventory from the same rule. Avoid a second list of headers.

Each shipped file stands alone. Keep physical declarations, named types, aliases, enums, usable constants and export mappings together. No includes, imports, embedded assets or helper bodies inside shipped bindings. User catalogues retain their existing module semantics.

```llvm
&cfg(os = "darwin") {
  declare ptr(i32) @__error()
  &export @__error as @errno_location
}
&cfg(os = "linux") {
  declare ptr(i32) @__errno_location()
  &export @__errno_location as @errno_location
}
```

The same pattern exposes glibc's `@__isoc99_sscanf` as `@sscanf`. Darwin already uses that public spelling. Preserve the native variadic signature. An export changes only the name used for lookup.

```llvm
&import <errno.h> { @errno_location, &EINTR }

define i1 @interrupted() {
  %slot = @errno_location()
  &ret icmp eq i32 %slot[], &EINTR
}
```

The binding provides the host accessor and the verified constant. The library decides when to read the thread's current error. Keep wait-status decoding and other computations in ordinary library code. Never represent errno as a shared integer global.

### Coverage review

Inventory every declaration already maintained, including the former libc umbrella, platform files and disk bindings. Check physical names, signatures, layouts, constants and host availability against each supported ABI. Preserve the existing surface and cover the compiler's dependencies first. Record unsupported entries beside the relevant declarations.

```llvm
; @skip assert — depends on source location and build configuration
; @skip WIFEXITED — wait-status decoding lives in the platform library
```

Use one comment per omission with a concrete reason or replacement. Group host-specific omissions under their guard. Collect the active list before stripping comments so maintainers can review it by header and host. Keep deliberate exclusions separate from unimplemented declarations and unreviewed headers. No coverage percentage without a defined inventory. No compiler syntax for skips.

## Guard selection and bootstrap

Both stages retain the [inline guarded include](inputs.md#host-guards). A module-level OS block contains complete statements in the enclosing scope. Balance nested delimiters while respecting comments, quoted identifiers and literals. Bound nesting. Re-enter the selected body using its original source ID and absolute range, including for diagnostics after a nested block.

Check structural balance even in inactive text. Skip semantic processing there, including nested predicates, symbol registration, path resolution, visited sets, input edges and dependencies. Select before opening includes, imports or embeds. Keep the two OS values and omit function-local guards, architecture selectors and else branches.

Python resolves explicit brace imports against the checkout. Collect active export mappings before translating uses. Rewrite selected tokens only in the importing file, including forward references, native calls, globals and function addresses. Leave strings, comments, longer names and sibling sources intact. Reuse include-once processing. Full namespace lookup, visibility validation and declaration activation stay native.

Extend Python's existing terminated embed support with default and explicit slice forms through byte literal lowering. Handle marked closed types in aggregate initializers. Preserve bare LLVM function type syntax. Verify both stages with nested aggregates, empty assets, embedded zero bytes and dependency tracking.

## Static inventory

```llvm
&generic T
%Slice = &struct { data: ptr(T), len: i64 }
%Binding = &struct { key: %Str, source: %Str }
%Bindings = &alias %Slice(%Binding)
```

A slice borrows its elements. Copying the header leaves their lifetime unchanged. Use canonical `@slice.*` receiver lookup and a concrete first parameter for byte-specific operations. Keep the existing named `%Str` through the pilot. Review conversion to `%Str = &alias %Slice(i8)` against explicit LLVM positions, literals, imports, direct and inferred receiver calls and inspection before adopting it. No receiver registration or second string implementation.

### String adoption review

At `6a43179`, `inspect src/xllc.xlls --symbol %Str` lists six eligible operations. Their individual `--refs` queries report 581 calls across `@str.equal` (400), `@str.slice` (90), `@str.find_byte` (85), `@str.hash` (3), `@str.utf8_next` (2) and `@str.utf8` (1). A byte alias would use `@slice.*` for receiver lookup. Review the direct names and the explicit import in `src/lib/buffer.xlls` before changing the type.

The type query `--refs %Str` finds 679 managed references in 96 files. A separate search for `select .*%Str` finds 58 explicit LLVM operand types on 28 lines in 15 files. These raw positions need marked substitutions if the named layout goes away. Recheck both counts against the adoption base. The pilot keeps `%Str` intact and exercises literals, imports, inferred receivers and rejection of non-byte elements in `make test TEST=native_slice_inventory`.

### Generated inventory

Make runs the [inventory generator](../tools/generate_bindings.py) before bootstrap. See [generated inputs](tooling.md#generated-binding-inventory) for the developer commands. Enumerate keys in stable order, reuse guard selection for the build host and write compacted files under `build/bindings/`. Remove comments, blank lines and horizontal margins outside literals. Preserve internal spacing, token boundaries, escapes and statement boundaries. Retain notices in maintained files and licenses in distributions.

The [static pilot](../tests/fixtures/inventory/table.xlls) includes the layouts it uses. Keep entries private and use internal linkage for the view read by a separate including file. Include the layout dependencies before the embedded assets so Python and native traversal agree on depfile order. Selective imports can be visited after the assets in native builds.

The compiler already uses `%Binding` and `%Bindings` for lexical storage. The generated table uses `%HeaderBinding` and `%HeaderBindings` for the pilot layouts. For an inventory containing just one header, `build/bindings.xlls` would contain these two globals after its layout dependencies.

```llvm
@bindings.entries = private constant [1 x %HeaderBinding] [
  %HeaderBinding { %Str &s"stdlib.h", %Str &embed "bindings/stdlib.xlls" }
]
@bindings.inventory = internal constant &typeof(%HeaderBindings) { ptr @bindings.entries, i64 1 }
```

Include the generated file in the compiler. Read the immutable view with `%items: %HeaderBindings = load %Slice, ptr @bindings.inventory`. There is no runtime registration or directory embed operation. Test changes to host, tool, contents and file membership including renames and deletions. Retire stale outputs, preserve unchanged timestamps and verify a clean build and an incremental no-op.

## Native provider and inspection

With no override, look up the key in the static table. A linear search suffices initially. Borrow the bytes, create a source only on demand and cache it across importers. Explicit selection activates the named external declarations even when unused. Namespace imports activate resolved uses. Preserve existing duplicate and ABI checks.

Use stable names such as `builtin/stdio.xlls` and ranges into the exact compacted document. Record embedded provenance and compiler version in reports. Only real disk inputs belong in consumer depfiles. The compiler build itself depends on the generated assets and their maintained inputs.

An absolute `XLLC_BINDINGS_DIR` replaces the whole provider. Keep errors for empty or relative overrides and missing files. Never silently fall back. Distinguish an unknown header from an unknown export. Quoted paths continue to resolve relative to their importer.

Use [`inspect --bindings`](tooling.md#inspect-the-active-bindings) to list ordered keys, the active provider, byte lengths and origins without parsing catalogues. Select a key with `inspect --bindings stdio.h --json` or retrieve its exact diagnostic bytes with `inspect --bindings stdio.h --source`.

## Adoption and distribution review

1. Compiler callers use explicit brace imports and one errno wrapper. The C9 audit remains the independent signature baseline.
2. Python builds stage 1, stage 1 builds stage 2 and stage 2 builds the final executable. Each translation registers the same explicit `BINDINGS_DIR` tree. The generated inventory remains available for unregistered keys. Run `make verify` to compare bitcode and `make test TEST=native_fixpoint` to compare expansions and runtime behavior.
3. Install only the executable under the selected prefix. Keep both licenses in the archive. Exercise a lone relocated executable outside the checkout with and without overrides on Darwin arm64 and Linux arm64 and x86-64. Keep nightly publication separate.

## Beyond compiler dependencies

The [libc coverage backlog](libc-coverage.md) starts with a C9 audit and stages additional headers after C12 and C14. These batches are independent of compiler adoption and publication.

## Later module work

[Declaration-only imports](https://github.com/jacogr/xllc/issues/445) concern which interfaces cross a dependency edge. [Selective activation of definitions](https://github.com/jacogr/xllc/issues/446) concerns which bodies and transitive helpers reach LLVM. Neither blocks the rollout. Today even an empty import can bring in definitions. Keep executable helpers out of shipped headers so catalogue lookup can stay lazy without changing that rule.

## User binding registration

See the [delivery tracker](https://github.com/jacogr/xllc/issues/675) and the [installed consumer guide](bindings.md#registering-application-headers) for the native interface.

### Supply a binding in source

A library author can ship a file named `vendor/acme.xlls` with these contents.

```llvm
&binding c <funky.h>

declare i32 @funky(i32)
declare void @funky_reset()
```

A consumer can register it in the source itself. No compiler flag or Makefile is needed for discovery.

```llvm
&include "vendor/acme.xlls"
&import <funky.h> { @funky }

define i32 @main() {
    %result = @funky(42)
    ret i32 %result
}
```

The marker changes how inclusion works for this file. The include registers the header. It does not splice the body into the module or expose either function. The import selects `@funky` in the requesting file. The unused external declaration stays inactive. An unmarked include still composes ordinary source. Quoted imports remain direct source imports.

### Supply a binding at build time

Omit the include and keep the import unchanged. Each native `-I PATH` or `-IPATH` registers one file or recursively discovers a directory relative to the invocation directory or by absolute path. Repeat the flag to supply more paths. Both stages follow the [discovery contract](extraction.md#discovery-contract). There is no implicit search of the working directory.

```sh
xllc inspect main.xlls -I vendor/acme.xlls --symbol @main
xllc expand main.xlls -Ivendor/acme.xlls
xllc check main.xlls -I vendor/acme.xlls
xllc build main.xlls -I vendor/acme.xlls -Llib -lfunky -o app
```

The binding describes an interface. The application still supplies the implementation through [ordinary link inputs](driver.md). The driver consumes the registration flags itself. No header parser, ABI inference or linker flags follow from the marker.

### Identity and selection

1. A registered file starts with exactly one unconditional `&binding c <name.h>` line after comments and blank lines. Use the existing header-key grammar, including nested keys such as `<sys/socket.h>`. The required ecosystem token and key form the identity. Angle imports imply `c`, the only supported ecosystem initially. Diagnose unsupported ecosystems and misplaced or repeated metadata at the source. Never emit the marker into LLVM.
2. Collect explicit files and marked targets encountered through the root's active ordinary include graph before resolving angle imports. Resolve includes relative to the including file. Respect host guards and existing cycle handling. The registry applies to the whole compilation, including uses earlier in source order. Names still require a local import. Loading a catalogue on demand cannot change registrations retroactively.
3. Read identity metadata during registration. Defer declaration parsing until import. An explicit file must be readable and marked even when unused. Coalesce repeated CLI paths and active includes of the same canonical source. Reject two different providers for one user identity and report both registration sites. Order never decides a winner.
4. Use the registered file for the entire identity. Otherwise use the existing base provider, either embedded or the complete disk replacement selected by `XLLC_BINDINGS_DIR`. Preserve validation of the override. No merging, extension or retry against the base on error. Keep existing namespace activation, explicit selections, `&export` names and LLVM symbols.
5. For example, a user `<stdio.h>` declaring only `@printf` makes `@puts` unavailable. A missing-export diagnostic should name the requested key, missing name, selected file and replacement of the base header. An unrelated `<stdlib.h>` still comes from the base.

### Inspection and dependencies

Record every registration file in Make dependencies, including unused files whose identity could change. Only fully loaded files enter the input inventory and receive hashes in reports. Reuse canonical file identities and keep requesting sites. Use the selected source's actual bytes for locations and edits. Module inspection should show how a selected declaration resolves through a registered file.

```sh
xllc inspect --bindings -I vendor/acme.xlls --json
xllc inspect --bindings funky.h -I vendor/acme.xlls --source
```

Standalone inventory inspection has no source root. It sees explicit CLI registrations and the base inventory. Show a single sorted entry per effective identity, including user additions. Preserve existing key, byte length and origin fields. Expose ecosystem and registration provenance, distinguish a shadowed base entry and return the selected bytes verbatim with `--source`. Use module inspection for source-level registrations.

### Migration and review

Deliver in order. Each row depends on the preceding row. Keep the three-generation source build working throughout.

| Step | Scope | Evidence |
|---|---|---|
| [UB1](https://github.com/jacogr/xllc/issues/676) | Recognize metadata in both stages. Python consumes it without adding user registration flags. | Existing unmarked sources still build. Markers produce no IR. |
| [UB2](https://github.com/jacogr/xllc/issues/677) | Mark every maintained header recursively, including new libc batches. Generate the inventory from declared identities. | Compare keys, exports, guards and omission records. Review clean bootstrap, disk and embedded fixpoint and native CI before UB3. |
| [UB3](https://github.com/jacogr/xllc/issues/678) | Register CLI files and share one lookup across commands. | Test new and replaced headers, duplicate origins, lazy parsing and dependency invalidation. |
| [UB3a](https://github.com/jacogr/xllc/issues/682) | Register marked includes through the same lookup. | Exercise nested, inactive, repeated and forward cases, CLI overlap and ordinary include behavior. |
| [UB4](https://github.com/jacogr/xllc/issues/679) | Expose the effective inventory and module origins. | Compare exact selected bytes, text and JSON. Update agent guidance. |
| [UB5](https://github.com/jacogr/xllc/issues/680) | Publish the user guide and run a relocated consumer with both registration methods. | Review explicit linking, missing exports and untouched embedded headers on all three native hosts. |

For the maintained tree only, check that declared identities agree with the paths still used by the bootstrap and disk comparison. Reject duplicate and case-folded collisions. Keep the marker in compacted source. Preserve existing unmarked external disk trees. A file supplied by flag or marked include can have any filename. Keep the installed executable self-contained.
