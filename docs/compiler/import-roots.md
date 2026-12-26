<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Unified module roots

This plan supersedes the exact-filename proposal in #1156. See the [language reference](../language.md#source-inclusion) for shipped behavior.

## One lookup rule for source modules

```sh
xllc build app.xlls -I vendor/ll-libc/bindings -I lib=vendor/xllc-lib/lib -Icodecs=codecs
```

```llvm
&import <lib:array> { %Array, @array.reserve }
&import <stdlib.h> { @free }
&include <codecs:common>
```

Moving the codecs into a submodule changes one argument to `-Icodecs=vendor/jam-codecs`. A quoted path inside the library remains relative to the containing file. The library need not know which name its consumer chose.

| Request | Resolution |
|---|---|
| `"../slice.xlls"` | Exact physical path relative to the containing file |
| `<lib:memory/arena>` | `memory/arena.xlls` under the named root |
| `<sys/stat.h>` | `sys/stat.h.xlls` under each unnamed root |
| `<web/dom>` | `web/dom.xlls` under each unnamed root |

Accept joined and separate `-I` arguments. Split at the first `=` when the prefix matches `[A-Za-z][A-Za-z0-9_-]*`. Use `./a=b` for a literal directory named `a=b`. Resolve directories from the invocation working directory. Repeated equivalent mappings are harmless. Reject conflicting mappings for the same case-sensitive name. Freeze the roots before loading sources.

For active `&include` and `&import`, split an angled name on the first colon. Require a nonempty relative module path. Append the literal suffix `.xlls` once without stripping extensions or trying alternatives. Reject absolute suffixes. Ordinary parent components work, so `<lib:../sibling>` selects `sibling.xlls` in the parent directory. Leave `&embed` unchanged.

An unknown named root should suggest `-I name=directory`. Search all unnamed roots for an unqualified request. Count distinct canonical files, not paths to the same file. Diagnose ambiguity only on use, listing the competing paths. Report access errors separately from missing files. Keep the authored span and attempted paths for diagnostics. Skip inactive guards.

## Cached resolution and dependencies

Keep one ordered `%Array(%ImportRoot)` of names and directories. An empty name identifies an unnamed root. No registration walk or ecosystem-specific parsing is needed. Use a simple map in the bootstrap.

- Cache successful angled spellings in `%Inputs.modules`, a borrowed-key `%Index` mapping the full logical name to an input ID for this compilation. Keep source bytes alive until index teardown. Leave quoted requests on the physical path.
- Reuse the canonical path index across all spellings. Register every import and include edge even on a hit. Preserve selections, namespaces, visibility, diagnostics and inspection provenance. Report root, request, resolution and hit counts separately from physical inputs.
- Record canonical matches and relevant alias spellings in the ordered dependency set. When emitting a depfile, record the nearest existing parent directory of each missing competitor. Never list a missing candidate as a permanent prerequisite.
- For example, if `a/sys/stat.h.xlls` matches but `b/sys` is absent, track `b`. When `b/sys` appears, rebuild and track it instead. Creating `b/sys/stat.h.xlls` then triggers the ambiguity diagnostic. Accept an occasional rebuild on unrelated directory changes. No negative cache is required.

## Public interfaces

Use an embedded `%Index exports` and an `imported` flag on each source. Mark providers during discovery and keep source IDs across array growth. Empty interfaces require no slots. Destroy the indexes in source cleanup before releasing their borrowed keys. Remove the isolated catalogue path, linked catalogue cache, projected declaration copies and provider-local numbering.

After closing the include graph, publish during existing candidate and literal visibility projection. For each imported provider containing the author's source, index only public spellings. Use candidate IDs for declarations and symbol IDs for literal keys beginning with `&`. Resolve original records through the existing inventories. Internal names remain available through includes and private names stay local. Imports never re-export selections. Preserve deterministic conflicts, compatible repeats and selective external activation.

Validate each function alias against its author's public include closure after physical names are known. Publish both names where applicable. The alias follows its own declaring source, even when its target is shared with a sibling. Use the existing mapping spans to locate conflicts. Validate aliases even if nobody imports the source. Keep [module visibility](modules.md) and shared test-directory helpers intact.

## Delivery and release gates

U1–U3 run in parallel on the existing verified compiler. Keep every merged compiler revision buildable from source. Retain the old provider markers until nightly A. The transitional compiler skips a complete marker directive without interpreting it. Only filesystem resolution supplies modules after U5.

| Step | Work and evidence |
|---|---|
| [U1](https://github.com/jacogr/xllc/issues/1159) | Simplify export publication independently of file resolution. Compare diagnostics, references, usage, generated IR and memory. |
| [U2](https://github.com/jacogr/xllc-bindings-libc/issues/24) | Rename libc files to `*.h.xlls` while keeping markers. Derive the inventory from filenames. Preserve ABI checks. |
| [U3](https://github.com/jacogr/xllc-bindings-web/issues/20) | Keep web paths and markers. Update generator and browser checks. Both binding projects stop depending on `inspect --bindings`. |
| [U4](https://github.com/jacogr/xllc/issues/1160) | After U1–U3, pin the renamed libc revision in the compiler and [library CI](https://github.com/jacogr/xllc-lib/issues/53). Require green consumers and a clean archive rehearsal. |
| [U5](https://github.com/jacogr/xllc/issues/1162) | Integrate [NR1 bootstrap](https://github.com/jacogr/xllc/issues/1153) and [NR2 native](https://github.com/jacogr/xllc/issues/1154) in one cutover. Retire marker discovery, `-I FILE`, marked-include registration and `inspect --bindings`. Update docs, skills, stats, tests and relocated package smoke checks. Verify marked and unmarked inputs. |
| [U6 / NR3](https://github.com/jacogr/xllc/issues/1155) | Adopt `<lib:…>` throughout the compiler. Default `LIB_DIR` to `vendor/xllc-lib/lib`. Track it in Make settings independently of `BINDINGS_DIR`. Test relocation outside the checkout, all three generations and bitcode identity. Publish and verify **nightly A** after green master CI. |
| [U7](https://github.com/jacogr/xllc/issues/1163) | Use nightly A to remove markers from [libc](https://github.com/jacogr/xllc-bindings-libc/issues/25) and [web](https://github.com/jacogr/xllc-bindings-web/issues/21), including generators. Refresh both libc pins and check downstream builds. |
| [U8](https://github.com/jacogr/xllc/issues/1161) | Remove the temporary skip in both stages. Verify a clean build, tests and packages, measure the change, then publish **nightly B** and validate all consumers. |

Nightly A `0.0.261226.1146-a27e60c` verified the marker-free providers from
[libc #29](https://github.com/jacogr/xllc-bindings-libc/pull/29) and
[web #23](https://github.com/jacogr/xllc-bindings-web/pull/23).
[Libc CI](https://github.com/jacogr/xllc-bindings-libc/actions/runs/51944723815)
passed on all three native hosts and
[web CI](https://github.com/jacogr/xllc-bindings-web/actions/runs/51944175534)
passed the Chrome checks at `4cf1d155`.
The compiler submodule and [library CI](https://github.com/jacogr/xllc-lib/pull/55)
both select libc `23946a97b9c669dd03e8da684b5883e0f80ddd6b`.

Keep the [stage directory move](https://github.com/jacogr/xllc/issues/1147) last, after this sequence and all other active work including the [storage and testing review](https://github.com/jacogr/xllc/issues/1118).
