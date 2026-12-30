<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# External bindings and libc extraction

[Track X1–X14](https://github.com/jacogr/xllc/issues/728) records the original migration. The [module roots plan](import-roots.md) supersedes marker discovery and standalone binding inspection. [Using bindings today](../bindings.md) describes the shipped interface. The [embedded catalogue plan](bindings-plan.md) records the earlier design.

Keep the existing `.xlls` files under `bindings/` through X12. Prove that the compiler can build, test and reproduce against an arbitrary directory before moving a single header. The final executable and its release archive contain no libc catalogue. Programs without angle imports need no binding directory. A project supplies its own interfaces and any required link inputs.

## Delivery order

Each row is a separately reviewable change. Every commit must bootstrap from clean source without a previous XLLC binary. Keep documentation, fixtures and agent commands in step with the behaviour that actually ships.

| Issue | Requires | Change |
|---|---|---|
| [X1](https://github.com/jacogr/xllc/issues/729) | Independent | Introduce a borrowed ordered string set |
| [X2](https://github.com/jacogr/xllc/issues/730) | X1 | Record Make prerequisites in encounter order |
| [X3](https://github.com/jacogr/xllc/issues/731) | X2 | Discover explicit bindings lazily and coalesce physical paths |
| [X4](https://github.com/jacogr/xllc/issues/732) | X3 | Support recursive native -I directories |
| [X5](https://github.com/jacogr/xllc/issues/733) | Independent | Register files and directories in bootstrap build |
| [X6](https://github.com/jacogr/xllc/issues/734) | X4, X5 after review | Build all three generations with explicit bindings |
| [X7](https://github.com/jacogr/xllc/issues/735) | X6 | Reproduce compiler builds against relocated bindings |
| [X8](https://github.com/jacogr/xllc/issues/736) | X6 | Opt test groups and fixture cases into project bindings |
| [X9](https://github.com/jacogr/xllc/issues/737) | X6 | Verify relocated packages with a synthetic binding |
| [X10](https://github.com/jacogr/xllc/issues/738) | X7, X8, X9 after review | Remove implicit providers and replacement semantics |
| [X11](https://github.com/jacogr/xllc/issues/739) | X10 | Delete generated catalogue and obsolete build machinery |
| [X12](https://github.com/jacogr/xllc/issues/740) | X11 | Prove the entire toolchain works outside the catalogue tree |
| [X13](https://github.com/jacogr/xllc/issues/741) | X12 after review | Establish independent xllc-bindings-libc sources and verification |
| [X14](https://github.com/jacogr/xllc/issues/742) | X13 | Pin xllc-bindings-libc and retire the in-tree catalogue |

## Review points

- **After X5, before X6** compare Python and native discovery on the same catalogue and small conflicting fixtures. Require identical keys, canonical identities, overlap handling and dependency coverage. X5 can proceed alongside X1–X4.
- **After X9, before X10** require X6–X9 together. Check all three compiler invocations, clean reproduction, tests, installation and the nightly download smoke test. Use provenance to show the intended provider was used even while the old fallback exists. X7, X8 and X9 can proceed independently after X6.
- **After X12, before X13** review the external-only rehearsal on Darwin arm64 and Linux arm64 and x86-64. Hold X13 and X14 until that evidence is accepted. Keep the two repositories independently buildable throughout extraction.

## X1–X5 · Registration without eager loading

### Ordered paths and lifetimes

Use a small `%StringSet` containing `%Array(%Str)` and the existing `%Index`. Reuse checked array growth. The array stores insertion order and the index maps exact bytes to stable positions. Never retain addresses into the growable array. The set borrows immutable bytes and owns only the two container allocations. Intern temporary path or key bytes in the permanent arena before recycling a scan buffer. Destroy borrowing collections before their backing storage.

Look up duplicates before any required growth. Reserve descriptor capacity before inserting a new key into the index. Publish the descriptor and length only after success. No fallible work follows publication. Duplicate inserts preserve the first backing bytes and ID even at capacity.

[The string set](../../vendor/xllc-lib/lib/collections/string_set.xlls) starts zero-initialized.
Use `@string_set.insert` for immutable bytes and `@string_set.intern` for
a temporary view with caller-supplied arena storage. Both return the first
zero-based ID or -1 on failure. Iterate `items/data` up to `items/len`.
Failure can leave spare capacity or consume arena space without adding a key.
Call `@string_set.destroy` before releasing the arena or borrowed storage.

For depfile builds, record prerequisites once in encounter order in a dedicated set. Retire positional merging of symlink requests. Keep separate instances for linker reporting and Make dependencies. A file discovered, imported and linked contributes one canonical prerequisite. The report still lists explicit canonical link inputs in first argument order. The actual linker receives all arguments, including repeats, in command order. Preserve existing output collision checks, including candidate paths.

1. Keep the requested root first and mandatory, followed by its canonical target if symlinked.
2. Walk explicit registrations in CLI order. Record visited directories and **every candidate**, including empty, unmarked and unused files, without reading their bodies. Retain distinct symlink spellings, including meaningful `..` components.
3. Add remaining source and asset dependencies on first encounter, then explicit link files and their aliases. Use existing Make escaping and empty fallback rules for every prerequisite after the first.

Directory mtimes detect new entries, including files with older timestamps. Candidate mtimes detect a helper gaining a marker. A removed file can trigger rediscovery through its fallback rule. Accept conservative rebuilds on unrelated directory changes and the usual limitations of timestamp-preserving edits and symlink retargeting. No separate discovery fingerprint or pre-build walk.

### Discovery contract

Accept repeated `-I PATH` and `-IPATH` on native module commands, standalone `inspect --bindings` and Python's sole command, `build`. A path denotes a local file or directory. Relative arguments use the invocation directory. Keys come exclusively from the first meaningful directive, for example `&binding c <sys/socket.h>`.

| Encounter | Behaviour |
|---|---|
| Explicit file, any extension | Require a valid marker, including when a previous directory scan cached an unmarked result |
| Explicit directory | Recurse in deterministic relative path byte order, including empty directories in dependencies |
| Nested entry | Consider regular `*.xlls` files. Skip hidden entries, other extensions, nested directory symlinks, sockets and FIFOs |
| Explicit directory symlink or candidate file symlink | Follow the explicit root or regular file target. Preserve requested spellings for Make |
| Empty, comment-only or unmarked directory candidate | Remember the canonical path as unmarked and skip it |
| Unreadable candidate, malformed initial marker or unknown ecosystem | Diagnose during discovery, including unused providers |
| Same canonical path through multiple flags, overlapping directories or active marked includes | Reuse the registration and loaded source if present. Walk each canonical directory once |
| Distinct canonical paths claiming one ecosystem and key | Reject even if unused, identical in content or hard-linked. Never choose by flag order |

Use a reusable buffered reader. Skip whitespace and ordinary comments across chunk boundaries, with no arbitrary licence length limit. Stop at the first other token or after validating the complete marker line. Stabilize the key and canonical path before reuse. Repeated or misplaced markers later in a file belong to full source validation. Python can iterate over lines. It only needs the existing bootstrap language subset.

Active marked includes still register without granting names or trait reachability. Preserve their source edges and ordinary include behaviour. Resolve angle imports after registration, then collect interfaces and activate declarations as today. Quoted paths retain their existing resolution rules. Keep explicit registrations ahead of the old base during transition only.

### Registration state and inspection

Reuse `%BindingIdentity` with its ecosystem, key and marker span. A permanent `%BindingFile` needs only the canonical path and identity. Use ordered stable record pointers with separate indices for physical paths and logical keys. Keep unmarked scan results distinct from providers. No first-discovery origin enum is needed.

| State | Marker span | Permitted operations |
|---|---|---|
| Discovered | `file = -1`, original half-open byte offsets | Compare keys, list paths, render ranges |
| Loaded | Actual source ID and validated marker offsets | Read bytes, calculate line and column, render diagnostics, collect declarations |

Set the sentinel explicitly because zero is a valid source ID. One registry routine resolves a file through the canonical input inventory, checks that the key still matches and adopts the loaded identity including current offsets. Diagnose a changed binding and reuse an existing immutable source thereafter. A binding marker and the include that requested it have separate locations.

Never pass an unresolved span to a source accessor or located diagnostic. On duplicate keys load just the two conflicting files for primary and related locations. Reuse normal validation for a bad marker. If loading fails, report the path and read failure without dereferencing a sentinel. Missing imports use the requester's span. Preserve existing error codes where applicable and give a concrete correction.

After X10, standalone `inspect --bindings` has an empty inventory without registrations. Preserve deterministic listing and key filtering. A row needs the ecosystem, key, canonical path and marker range. Retain the existing JSON `origin` path spelling independently of the dropped internal origin flag. Retire provider, shadow status, registration route and payload length from the final listing. Document response changes at cutover. Never expose the sentinel. `--source` retrieves exact bytes of the selected file. Module inspection still shows actual source IDs and provider edges, including marked includes. Prefix scans alone create no full source IDs or content hashes. Count candidates, registrations and loads separately in stats.

## X6–X9 · Migrate consumers first

Make records three module roots in the build settings. Pass the same libc directory and named library and LLVM roots to all three translations. The following commands show the translation steps with linking omitted.

```sh
python3 stage-1/xllc.py build "$XLLC_ROOT" -I "$BINDINGS_DIR" -I "lib=$LIB_DIR" -I "llvm=$LLVM_BINDINGS_DIR" -o build/stage-1/xllc.bc
build/stage-1/xllc build --no-config "$XLLC_ROOT" -I "$BINDINGS_DIR" -I "lib=$LIB_DIR" -I "llvm=$LLVM_BINDINGS_DIR" -o build/stage-2/xllc.bc \
    --depfile build/xllc.d --dep-target build/xllc
build/stage-2/xllc build --no-config "$XLLC_ROOT" -I "$BINDINGS_DIR" -I "lib=$LIB_DIR" -I "llvm=$LLVM_BINDINGS_DIR" -o build/xllc.bc
```

Preserve optional stats, the single build recipe, failed-build recovery and comparison-only `make verify`. Keep generating the embedded table while the compiler source still includes it. Verify the selected header paths through inspection and the depfile. Keep independent assembly, expansion and fixpoint comparisons against the same external input set. Migrate benchmarks, examples and [agent instructions](../../AGENTS.md) alongside each command change.

### Test selection

Building the compiler needs its bindings. Running the compiler has no implicit project inventory after cutover. Following the [runner plan](testing-plan.md), opt Python groups in with `bindings=True`. A declarative case opts in with a single optional row, shown with literal tabs.

```tsv
basic	bindings
basic	exit	42
```

Only selected compiler operations get the configured absolute directory. Apply it consistently to shared and native operations, replay commands and preparation keys. Keep raw driver arguments exact. Isolated registration tests supply their own files. Preserve discovery-only listing and bootstrap-only runs without linking a native compiler. No import scanning or retry with additional flags. Hold the libc-specific portions of T4 (#664 and #665) for the X8 ownership split. Preserve coverage until its new home runs it.

### Distribution

Use the same relocated smoke test for native archives and downloaded nightlies. Create a small synthetic provider in the test workspace, use an explicit path, inspect provenance, compile, link and check the executable result. The package supplies only the compiler and normal release metadata. Keep pinned revision selection, archive verification, three-host download checks, pointer publication and retention unchanged. Older revisions retain their own verifier.

## X10–X14 · Cutover and extraction

The [migration record](https://github.com/jacogr/xllc-bindings-libc/blob/63fba4032c8e957dca7db03f38758150ccec2e83/docs/migration.md) maps the former `native_c_bindings` group, both native consumers, 22 audit cases, repeat string audit, suggestion and measurement tools to their independent checks. The compiler retains registration, metadata, process, package and installation tests. Its callback pilot compares qsort and bsearch with the host C declarations directly. The [source build](../tooling.md#source-bootstrap) works with the pinned gitlink or a separate catalogue.

1. **X10** removes implicit resolution in both stages. Retire `XLLC_BINDINGS_DIR`, disk overrides and embedded fallback. Update diagnostics, snapshots, help, README, agent commands, references and release guidance together. An unregistered header suggests `-I FILE`, `-I DIRECTORY` or a marked include. Show a missing export against the selected provider.
2. **X11** removes the generated include and its Make prerequisite together, plus compaction, virtual catalogue support and obsolete tests. Preserve ordinary `&embed`, version information and independent compiler coverage.
3. **X12** rehearses extraction with no in-tree catalogue or generated leftovers in an isolated source tree. Run clean Make, verification, tests, reproduction and package checks against a separate directory with spaces. Check an installed compiler with zero registrations and an ordinary standalone input. Compare bitcode at a fixed version after editing an unused declaration.
4. **X13** populates [jacogr/xllc-bindings-libc](https://github.com/jacogr/xllc-bindings-libc) with the reviewed files, licences, coverage evidence, ABI probes, suggestions and library tests. Verify the same keys and bytes and run independent CI before removing duplicates from XLLC.
5. **X14** pins the tested revision under `vendor/ll-libc`. Change the default to `BINDINGS_DIR ?= vendor/ll-libc/bindings`. Update source checkout, CI and archive instructions. Support an explicit local override and offline builds after checkout. The compiler implementation remains unchanged.

Remote fetching, manifests, override precedence and [comment annotations](https://github.com/jacogr/xllc/issues/288) are outside this migration.
