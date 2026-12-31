<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Inputs, dependencies and embedded assets

OS guards, input ownership, command reports and both build depfile writers are implemented. Native compilation discovers literal assets in pass 1 and emits shared backing globals. Native named byte constants share that storage. Length queries are planned. Keep the existing source IDs, scanner and independently navigable diagnostics. The input inventory covers files actually read by the front end. Track explicit link objects and archives separately by path without loading their bytes. System libraries, implicit SDK inputs and tool binaries are outside this inventory.

## Project roots

Native `inspect`, `expand`, `check`, `build` and `test` start in the invocation working directory and search its parents for `xllc.jsonc`. The nearest file supplies the whole configuration, even for sources elsewhere. An unreadable or invalid entry stops the search. A directory test shares one snapshot across all roots. Use `--no-config` to skip discovery. Without a file, only explicit roots apply. Help, version and the Python bootstrap skip discovery.

```jsonc
{
    // One string per -I operand
    "roots": [
        "lib=vendor/xllc-lib/lib",
        "vendor/xllc-bindings/bindings/libc",
        "llvm=vendor/xllc-bindings/bindings/llvm",
    ],
}
```

The UTF-8 object accepts line and block comments and a single trailing comma after a nonempty list of elements or members. Both `{}` and `{"roots":[]}` supply no roots. Each of `roots`, `defaults` and `targets` is optional and can appear once. Unknown keys, other value types, NUL bytes and decoded NULs are errors. Paths are literal after JSON decoding. Relative paths start at the directory containing the discovered file, including for a symlink. CLI paths still start at the working directory.

The compiler validates both layers using the [`-I` rules](bindings.md#installation-and-lookup) before applying overrides. Every directory must exist. If `xllc.jsonc` contains `lib=missing`, even a valid `-I lib=../alt` fails until you fix the configured path or use `--no-config -I lib=../alt`. Equivalent canonical directories coalesce under the same name. Conflicting named directories within either layer fail even when overridden. An explicit name replaces the configured mapping. Unnamed directories combine across layers and distinct matches remain ambiguous. Quoted includes, imports and embedded assets keep their containing-file semantics.

With a loaded configuration, `expand -o` rejects the configuration path and symlinks to it. Replacing an existing regular file uses a sibling rename so writing to another hard link leaves the configuration intact.

The loaded file appears first in report `inputs` with its canonical path, size and hash. Successful parsing leaves source zero for the command root. Configuration errors use the file's line, byte column and half-open byte range in diagnostics. Make prerequisites keep the source root first and include the loaded configuration and any symlink spelling. Creating a nearer configuration requires rerunning the command to refresh the graph.

### Project options

Use `defaults` for all roots and `targets` for exact OS and architecture pairs.
Both can coexist with `roots`. Each array element is one argument. XLLC
decodes JSON strings without shell expansion or word splitting.

```jsonc
{
    "defaults": ["-O2", "-Dcommon"],
    "targets": {
        "linux-x86_64": ["-march=x86-64-v3", "-mtune=generic", "-Dsimd"],
        "linux-aarch64": ["-march=armv8.2-a+sha3"],
        "darwin-aarch64": ["-O1"],
        "unknown-wasm32": ["-Os"]
    }
}
```

These four keys are the complete set. Each root uses its final target after
the CLI and source header agree. Implicit hosts use the same keys as explicit
targets. Linux GNU and musl share option keys. This leaves musl OS and
architecture guards unavailable so glibc declarations stay excluded.
Registered Darwin versions share a key. An opaque or unmatched target uses
the defaults. Cross-compilation settings never authorize foreign execution.

Apply the builtin settings, project defaults, matching target and CLI in that
order. Each family resolves independently.

- Choose one of `-O0`, `-O1`, `-O2`, `-O3`, `-Os` or `-Oz` per layer.
  The builtin is `-O0`. An explicit `-O0` overrides an optimized project.
  Only build and test use the level for optimization.
- Supply each of `-march=`, `-mcpu=` and `-mtune=` at most once per layer.
  A higher layer with any machine option replaces the entire previous group.
  For example, CLI `-mtune=generic` alone drops a configured `-march=`.
  Supported forwarded CLI machine flags join that group in encounter order.
  Other forwarded flags leave it intact. Use `native` only on the CLI.
- Add definitions with `-Dname` using the usual identifier rules. The first
  occurrence determines the position of each name, including across layers.

The compiler validates every array, even if a later option overrides it or
the current host cannot select it. Duplicate keys, arbitrary forwarding and
empty machine values are errors. Clang checks CPU model support for the
selected group. See [feature caching](driver.md#target-feature-cache) and
[bitcode consumers](tooling.md#native-bitcode-builds).

## Host guards

[F0](https://github.com/jacogr/xllc/issues/225) replaces the [V1 host selection](compiler/architecture.md#v1-host-selection) with a single `stage-2/xllc.xlls` root. For a project with separate platform files, put guarded includes before the common includes.

```llvm
&cfg(os = "darwin") &include "host/darwin.xlls"
&cfg(os = "linux") &include "host/linux.xlls"
```

Both compilers default to the native host. The bootstrap only builds for
its host. The native compiler selects the source profile once, before module
lookup and guard evaluation. It prefers `--target=TRIPLE`,
then the root LLVM `target triple`, then the host. An explicit option and a
root triple must agree after normalization. Includes, quoted imports and
angled imports use this same profile and cannot change it.

Only the initial sequence of `source_filename`, `target triple` and
`target datalayout` assignments participates. Comments and LLVM whitespace
can separate tokens, even across lines. Any other construct, including an
XLLC directive, ends selection. In a standalone LLVM header the last triple
and last layout count independently. A filename or layout alone never selects
a target. Inactive branches contribute no target directives.

An implicit native expansion can carry the registered host data layout
without a triple. Check and build accept that exact layout in an intact
initial root header. A different layout, a late layout or an opaque triple
with a layout still fails validation. See [explicit targets](tooling.md#explicit-targets).

Inspect and expand accept opaque triples without inheriting host properties.
Check and non-linking build pass the normalized triple to Clang. A target
without a registered layout can compile only without an authored layout.
Executables require implicit native selection or a registered profile matching
the host OS and architecture. See [target handling](tooling.md#explicit-targets).

| Profile | `os` | `arch` | `pointer_width` |
| --- | --- | --- | --- |
| Apple silicon | `darwin` | `aarch64` | `64` |
| Linux | `linux` | `x86_64` or `aarch64` | `64` |
| Freestanding Wasm | `unknown` | `wasm32` | `32` |

The bare predicate `&cfg(test)` selects a block or inline include only in a
selected test root. Dependencies use the same target profile with `test`
false, even when an include cycle leads back to the root. Ordinary commands
and bootstrap always use false. A module-level `&test "description" { … }`
is also inactive outside a selected root, even without an enclosing guard.
Both compilers check delimiter balance before skipping inactive bodies.
Their imports, includes and embedded files never enter the dependency graph.

The native compiler checks membership in the invocation's
[definition set](driver.md#compile-definitions) with `define`.
For example, `-Dtrace` selects the include below. Omitting it selects
the fallback. The same case-sensitive names apply in imports and includes.

```llvm
&cfg(define = "trace") &include "trace.xlls"
&cfg(define != "trace") {
  define void @trace() { ret void }
}
```

Use `=` or `!=` with `define`, `feature`, `os`, `arch`, `pointer_width` or `target`.
Both operators validate the quoted value before comparison. Definition and feature names
must match `[A-Za-z_][A-Za-z0-9_]*`. An absent name satisfies `!=`.
The bare `test` predicate takes no operator and is independent of `-Dtest`.
The Python bootstrap accepts only bare `test` and target property equality.

Native `feature` checks whether Clang predefines the exact macro name. Even a
macro defined as zero is present. For example, select one include per target.

```llvm
&cfg(feature = "__ARM_FEATURE_SHA2") &include "arm-sha2.xlls"
&cfg(feature != "__ARM_FEATURE_SHA2") &include "portable.xlls"
```

The same comparison works around complete statements inside functions and
tests. A missing [feature inventory](driver.md#target-feature-cache) produces
`feature_query_failed` at an evaluated guard, even with `!=`. An inactive
outer block skips the comparison. A macro describes the C frontend for this
target. It does not check the runtime CPU or guarantee that a later bitcode
consumer will use compatible flags.

Use one selector per target guard with a quoted value. Nest blocks to combine
tests. Invalid selector names and values produce an error. For example,
`&cfg(arch = "wasm32")` selects Wasm on either host. Both native OS
branches are inactive for that target.

Use `target` to match a complete explicit triple. For example, this block
is active for a root triple of `x86_64-unknown-linux-musl`.

```llvm
&cfg(target = "x86_64-linux-musl") {
  declare i32 @musl_only()
}
```

The quoted name starts with an ASCII letter, digit or underscore. Subsequent
characters may also include `-`, `.` and `+`. The comparison is case-sensitive
after [normalization](compiler/clang-plan.md#gt1--one-profile-three-states). An omitted
vendor in a supported Linux GNU or musl spelling means `unknown`. An explicit
`pc` stays distinct. On Apple ARM64, `aarch64-apple-macos14.4` matches
`arm64-apple-macosx14.4.0`. There are no wildcard or version comparisons.
Implicit native selection and the Python bootstrap match no exact target.
Consequently a native invocation without an explicit triple satisfies
`target !=` for every valid triple.

Opaque profiles support exact guards. Evaluating `os`, `arch` or
`pointer_width` on one produces `unavailable_target_property` at the guard.
A nested guard inside an inactive block is never evaluated. Inspection and
expansion still preserve authored layouts and leave `&sizeof` and `&alignof`
as LLVM expressions without consulting host properties.

Put the selector and the include or opening brace on one physical line. An inline include must have a valid relative path even when inactive.

Use a block for complete module statements. Active declarations belong to the enclosing scope and retain their original source locations.

```llvm
&cfg(os = "darwin") {
  declare ptr(i32) @__error()
}
&cfg(os = "linux") {
  declare ptr(i32) @__errno_location()
}
```

Both loaders balance delimiters outside comments and literals. They skip nested predicates, symbols and all file access inside inactive blocks. An inactive visit cannot suppress a later active include. Only active files enter inspection, reports and generated dependencies. Selection supports up to 64 nested blocks per source. Guards have no `&else`. Use a second guard with the opposite comparison.

### Guarded statements

In the native compiler, a braced guard can also select complete statements
inside a function or a selected `&test` body. The same predicates apply.
Put the opening brace on the guard line. Start at a statement boundary,
outside operands and aggregates. Finish the group before starting another
statement on a new line. Imports and includes remain at module level.

```llvm
define i32 @step(i32 %n) {
  &cfg(define = "fast") { %next = add i32 %n, 2 }
  &cfg(define != "fast") { %next = add i32 %n, 1 }
  &ret %next
}
```

With `-Dfast`, `@step` adds two. Without it, the function adds one.
Each invocation sees a single definition of `%next`. A guard adds no
branch or lexical scope. A selected `&break` exits the enclosing loop
and a selected `&defer` runs when the enclosing scope exits. Use `&scope`
when a separate lifetime is needed.

Guard boundaries are lexical. Keep entire instructions inside or outside
the guard, including continued operands, return values and aggregate data.
The loader checks statement separators, enclosing groups and native return
continuations. LLVM checks the validity of the selected native IR.

Selection precedes embedded file reads and name resolution. Skipped text
must still have balanced delimiters and terminated quotes. Diagnostics keep
the original line and byte positions. Embedding the source itself reads the
original file. The Python bootstrap does not support statement guards.

Use the same root for all commands, tests and generations. The compiler shares one [platform wrapper](../stage-2/lib/platform.xlls) and selects the physical errno accessor in the header. Keep the SDK flags and unsupported-host checks. Record host identity in Make settings independently of the shared filename. Verify Python and native parity, standalone include fixtures and clean and incremental self-reproduction on macOS and Linux/glibc.

## Ownership and discovery

```llvm
%Input = &struct {
    path: %Str, bytes: %Str, path_owner: ptr(i8), bytes_owner: ptr(i8),
    site: %Span, source: i64, graph_slot: i64, embedded: i1, catalogue: i1
}
%Inputs = &struct {
    target: %TargetProfile, requests: %Requests, embeds: %Embeds, data: ptr(%Input), len: i64, cap: i64, graph_len: i64, paths: %Index,
    roots: %Array(%ImportRoot), modules: %Index, module_requests: i64, module_hits: i64
}
%Source = &struct {
    input: i64, path: %Str, bytes: %Str, starts: ptr(i64), lines: i64, site: %Span, scanned: i1, imported: i1, exports: %Index
}
%SourceEdge = &struct { site: %Span, target: i32, kind: i32 }
```

The context stores [inputs](../stage-2/source/input.xlls) beside [sources](../stage-2/source/source.xlls). Resolve relative to the containing file. Canonicalize and deduplicate by path, retaining first-request order. Reuse the binary reader. Publish a descriptor and index key only after a complete read. Keep stable owned bytes including embedded zeroes, arbitrary non-UTF-8 data and empty files. Avoid retaining array element pointers across growth. Release borrowed views and the path index before input storage.

An input retains the two allocation bases in `path_owner` and `bytes_owner`. Its `path` and `bytes` views borrow them until input destruction. A failed read releases any transferred allocations before returning. Its site is the first request. Source ID −1 means no source yet. A source borrows the path and bytes and owns the line index. Record its first inclusion site separately. Register a source before recursive descent to break cycles. Keep `%Span.file` and inspection indices source-only. Include then embed, embed then include and repeated requests all share one snapshot. Only sources incur scanning and line indexing.

The native source inventory also owns the ordered direct edges. Each active directive contributes a site whose file identifies the requester, a target source ID and a kind (include or import). Record ordinary includes in depth-first discovery order, then resolve imports in registration order, descending into each new provider. Repeated requests and cycle edges have their own sites even when the target already has a body. Imported modules share the same scanned sources and nested includes. Inactive guards, command roots and binary asset requests contribute no edges.

The [module resolver](tooling.md#inspect-the-active-bindings) caches successful angled spellings separately from canonical file identities. Cache hits retain the requesting directive and source edge. A quoted path to the same module shares the physical source. Exact lookup requires search permission on the directories and a readable regular file. It does not list the root or the file’s parent. Both compilers reject devices and FIFOs before opening them.

Recognize literal-path `&embed` during pass 1 even in bodies, skipping comments and quoted text. Retain the use span and input ID for pass 2. Report missing assets at the directive, including unused declarations. No expression expansion in paths. Inspection can discover dependencies without evaluating bodies. Keep `inspect --json` source paths and ranges compatible.

## Reports and Make

A [version 2 report](driver.md#version-2-command-reports) exposes ordered `inputs` with canonical path, bytes, optional source index and indexed lines, embedded flag when applicable, first request and inclusion sites as source index plus byte range. Include `sources_complete` for load failures. Exclude unread bytes and retain the attempted spelling in the diagnostic. Under `stats.sources`, `input_bytes` counts unique input bytes once. The source `bytes` and optional `embedded_bytes` subtotals may overlap.

Use existing `@str.hash` over exact original bytes on report request only. Emit `hash_algorithm` as `fnv1a64` and each hash as 16 lowercase hex digits. No decoding, reread or hash work for ordinary builds or depfiles. Fingerprints aid comparisons. Defer module hashes, checkout-independent path identity and caching. Build identity would also need toolchain, flags, target, external inputs and environment.

An example input entry for a source also embedded as bytes follows. Source indices still refer to the inspection inventory. Omit source fields for binary-only inputs.

```json
{
  "path": "/work/src/help.xlls",
  "bytes": 4821,
  "hash": "e64e3234473b2114",
  "source": 2,
  "lines": 123,
  "embedded": true,
  "site": {"source": 0, "range": [31, 56]},
  "include_site": {"source": 1, "range": [90, 110]}
}
```

```sh
make build
build/xllc build stage-2/xllc.xlls -o build/main.bc --depfile build/main.d
python3 stage-1/xllc.py build stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" -o build/a.bc --depfile build/a.d
```

Native and Python `build` each accept one `--depfile PATH` before or after its source and output arguments. By default the first Make rule uses the literal `-o` destination.

Native `build` also accepts one `--dep-target TARGET` with `--depfile PATH` in either order. Pass one nonempty, unescaped Make word as a single argument. The compiler escapes it as the primary rule's target. It never opens the logical target or uses it for collision checks. Publication, rollback and reports still use the real paths. The prerequisite list and empty fallback rules stay the same.

Native depfiles record the main root first. In `stats.sources`, `module_roots` counts distinct mappings, `module_requests` counts active angled requests, `module_resolutions` counts unique successful lookups and `module_hits` counts lookups served from the successful spelling cache. Canonical files appear once in discovery order. A symlinked root keeps its requested spelling first, followed by its canonical path. Other distinct symlink spellings follow the canonical inputs visited so far, in encounter order. Relative includes use the canonical containing directory. Preserve a directory symlink followed by `..` because collapsing that pair can change the referent. Pure dot aliases without links add no extra entry. Inactive guards contribute nothing. Both compilers record embedded inputs in this inventory. Native executable builds append explicit `--link-input` paths to Make prerequisites after the source walk, retaining symlink spellings. Reports list distinct canonical paths separately in `link_inputs` in first argument order, even when a file already appeared as an embedded asset. Link entries omit payload bytes and hashes. A repeated file contributes one canonical dependency and remains in every requested position in the link command. The driver leaves library discovery through `-L` and `-l` to Clang.

Both compilers record the nearest existing parent directory of each missing competitor. For example, when `a/sys/stat.h.xlls` exists and `b/sys` is absent, `-Ia -Ib` tracks `b`. Creating `b/sys` triggers a rebuild and changes the prerequisite to `b/sys`. Adding `stat.h.xlls` there now triggers an ambiguity diagnostic. Unrelated directory edits may also cause a rebuild. Unused roots and unrelated files are never enumerated as prerequisites.

Both compilers reject a dangling symlink anywhere in an active module candidate, even if another root matches and even without a depfile. The target could appear elsewhere without changing the watched directory. Repair or remove the link before building.

All prerequisites except the first have empty fallback rules, including a former root link target. Make can then rerun the recipe when an obsolete include disappears. Timestamp checks alone cannot detect every symlink retarget or timestamp-preserving edit.

GNU Make words escape spaces and hashes with a backslash and double dollar signs. Percent signs are quoted on the target side. GNU Make 3.81 does not reliably match tabbed targets or preserve final prerequisite spaces. The writer rejects trailing spaces, ASCII control bytes below 32 (including tabs and newlines), backslashes, leading tildes, trailing ampersands and operators that could change rule interpretation, including colons, semicolons, pipes, equals signs, wildcards, brackets and parentheses. The depfile destination itself never enters the rule. Use a separate path from the primary output, inputs and any JSON report.

The [development build](tooling.md#source-bootstrap) uses a single native graph. All three translations take `-I "$BINDINGS_DIR" -I "lib=$LIB_DIR" -I "llvm=$LLVM_BINDINGS_DIR"`. Stage 1 writes `build/xllc.d` with `--dep-target build/xllc` while emitting stage-2 bitcode. This captures active dependencies in the selected tree and the version asset. Make includes the graph only for a complete build with matching `build/settings`. The Makefile, selected root, bootstrap, resolved tools and version file remain explicit prerequisites. The development test generates a separate Python depfile and compares the active inventories independently of import order.

Stage depfiles only for successful full builds. Protect existing output on failure. Two independent renames cannot commit atomically together. Stage both first, retain the previous dependency file for rollback and publish the primary output last. If rollback fails invalidate the sidecar and force regeneration. Reject colliding output and sidecar paths.

A missing module reports the original spelling and attempted paths. An unknown named root suggests the matching `-I name=directory`. See [module lookup](bindings.md#logical-binding-keys).

Native [imports](bindings.md#discovery-and-lowering) add every on-disk catalogue and transitive declaration fragment to the hashed inputs and Make prerequisites, even if the module uses none of its exports. A file shared with an ordinary include keeps its first inclusion site and source index. The report marks the shared snapshot with `catalogue: true`. Header keys and quoted paths share a source ID and declaration index when they select the same physical root. Distinct imported roots index their own public exports.

## Literal assets

Native global initializers and function operands accept `&embed "path"` and `&embed s"path"` for a contextual slice or `&embed z"path"` for a terminated pointer. For example, a three-byte file containing A, zero and B yields a slice of length three. All uses share one private four-byte array with a final zero. An empty file yields a zero-length slice and a one-byte array.

The [asset emitter](../stage-2/module/assets.xlls) looks up requests by source ID and byte offset. It uses the pass 1 snapshot and records backing storage only when a function or initializer commits. At module finalization it writes each required array once in input order. Python bootstrap sources continue to use inline strings.

## Named bytes

```llvm
&const Schema = &embed "assets/schema.json"
&const SchemaZ = &embed z"assets/schema.json"
&const Logo = &embed s"assets/logo.png"
&const Program = &s"xllc"
&const Caption = &z"XLLC"

@default_schema = private constant %Str &Schema

; Return the same immutable bytes used by the global.
define %Str @schema.source() {
    &ret &Schema
}
```

Inline `&"..."` and embedded `&embed "file"` bytes default to slices. The optional `s` prefix preserves that representation. Write `&z"..."` or `&embed z"file"` for pointer consumers, including named constants. Keep b reserved and qualified names unchanged. No .z or .len selectors. Include embedded zeroes in the logical length. Append one backing zero even for empty assets, with termination guaranteed to consumers only for `z`. Keep named slice types contextual.

Native `&const` accepts a single inline byte string or literal embed request. Forward references use the same qualified symbol table as scalar constants and enum members. The [collector](../stage-2/module/collect.xlls) retains the authored right-hand side for inspection. Its arena-backed descriptor holds a borrowed snapshot or decoded inline bytes, the original range, representation and input ID (−1 for inline bytes). A byte constant cannot supply an integer array extent directly.

### Byte lengths

Use `&countof` to count the decoded bytes of a named constant, an inline byte string or a literal embed request. Each escape counts once. UTF-8 characters can span several bytes. Count all authored zero bytes, including a final zero in the file or string. Exclude the zero added by the compiler for backing storage.

```llvm
%Packet = &struct { bytes: [&Size x i8] }
&const Size = &countof(&Schema)
&const Schema = &z"A\00B"
@size = constant i64 &countof(&Schema)
```

The example resolves to a three-element array and an `i64` constant of 3. It emits no string storage. The scalar initializer can refer forward to bytes because resolution runs after symbol collection and before array counts. Use a separate scalar name for the extent. General expressions, array type queries in constant initializers and nested queries in array count syntax remain outside this form.

A length-only `&countof(&embed "data.bin")` still loads the file relative to the containing source and records it in the report and Make prerequisites. Its length comes from the same snapshot as a later value use. See [length rules](compiler/queries.md#length) for fixed arrays and storage paths.

At use, return a pointer or a constant aggregate operand. Emit no independent LLVM variable for the XLLC name. Assign backing names in source graph order. Project discovery adds a report input without consuming a graph slot. An explicit embed of the configuration reuses its snapshot and takes a slot at the first source request. Inline constants follow the graph slots. Track required globals in module emission and escape bytes once at finalization through the literal machinery. Share one backing array across functions, global initializers and both representations of the same input. A three-byte file A, zero, B uses `[4 x i8] c"A\00B\00"` and a slice length of three. No emission for unused or length-only assets. Preserve successful function commit semantics and withhold unsuccessful module output.
