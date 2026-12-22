<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Clang-assisted binding suggestions

This [development tool](https://github.com/jacogr/xllc/issues/482) builds on the [string.h audit pilot](libc-coverage.md#b0-pilot-for-stringh). The maintained `.xlls` files remain authoritative. The audit runs separately from compiler startup, ordinary builds and CI.

[S1](https://github.com/jacogr/xllc/pull/496) delivered recursive Clang type recovery. Examples use the [Y9 spelling](callable-plan.md#y9-read-only-access). Keep callback types in the audit evidence until FP4 enables the S5 structural checks.

## Review a draft

```sh
make build
python3 tools/bindings-audit.py --suggest
python3 tools/bindings-audit.py --suggest --json
```

Run from the repository root. Use `--clang /path/to/clang` or `--binding path/to/string.xlls` to change the host compiler or the standalone pilot binding. With no `--suggest`, the audit continues to print its usual JSON and write `build/bindings-audit/report.json`.

Both suggestion commands save `build/bindings-audit/suggestions.json`. The text draft groups missing declarations separately from possible annotation changes to existing declarations. Comments explain withheld candidates and list active skips. Compare the sections separately to avoid declaring a symbol twice. Neither command changes maintained bindings.

For example, the existing `strlen` could gain an annotation while `memmove` could be added.

```llvm
; Existing declaration to review
declare i64 @strlen(ptr(&const i8))

; Missing declaration
declare ptr @memmove(ptr, ptr(&const), i64)
```

The JSON adds `suggestions` keyed by public name. Each row records the recursive C `type`, `clang_symbol`, `clang_signature`, `current` source, proposed `declaration`, `predicted_signature`, `verification`, `category` and `reasons`. The shared `host` gives the target and SDK or libc profile. Only `missing` and `annotation` rows appear as declarations in text. The other categories are `review`, `skipped` and `unchanged`. A review row can retain a partial spelling, including a plain pointer for a callback whose signature is retained in the tree. Preserve available nullability evidence during review.

All proposals remain **unverified** until independent assembly and platform checks. The `counts.verified` field and exit status still refer to the original binding audit. A successful command leaves ownership, buffer relationships, access restrictions, aliases and lifetime decisions to the reviewer. For example, `strchr` may return a writable alias into protected input, and some profiles expose `restrict` on `memcpy`. Review the selected headers before adopting a declaration.

## Recover source types

The audit now accepts an empty dictionary through its internal `probe(clang, types=evidence)` call. It fills that dictionary by public name and saves the batch in `build/bindings-audit/types.c`. The default command skips this step and keeps its existing JSON output. Run `python3 -B tests/bindings_audit.py` to check recovery and compare sample signatures with Clang IR. Set `CLANG` to select another compiler.

Reuse the audit's reviewed surface and exact target settings. Generate temporary C probes under `build/` with a common prefix, for example `typedef __typeof__(strtol) Probe_strtol;`. Request filtered JSON AST output from Clang. Handle multiple top-level JSON objects and repeated SDK declarations. Walk function prototype, pointer, qualifier, typedef, builtin and record nodes recursively. Preserve both the authored typedef and its underlying type where available. Mark incomplete or unfamiliar forms for review.

| C spelling | Proposed XLLC | Constraint |
|---|---|---|
| `size_t` | `i64` | Confirm width on the selected target and retain signedness in evidence |
| `void *`, `const void *` | `ptr`, `ptr(&const)` | No invented element type |
| `char *`, `const char *` | `ptr(i8)`, `ptr(&const i8)` | No inferred length or termination |
| `char **` | `ptr(ptr(i8))` | Preserve both levels |
| `const char **` | `ptr(ptr(&const i8))` | Protect the bytes |
| `char *const *` | `ptr(&const ptr(i8))` | Protect the pointer slot |
| `const char *const *` | `ptr(&const ptr(&const i8))` | Protect both |
| `FILE **` | `ptr(ptr(%FILE))` | Require an approved public handle mapping |
| Unknown record pointer or callback | `ptr` with review hint | Preserve known restrictions and the original signature |

Apply qualifiers at the correct depth. Ignore only top-level qualifiers on by-value parameters for the proposed interface. Flag volatile, atomic, restrict and unrepresentable conventions for review. Avoid dropping a known access restriction merely to make a suggestion compile. Preserve variadic status.

Consult a small reviewed mapping of public C names to [opaque handles](opaque-handles.md). SDK-private record layouts do not establish a portable interface. Emit the public opaque declaration once per self-contained header where needed. Require independent layout evidence for concrete records. Never invent a by-value record ABI.

## Check the result independently

1. Retain the C source interface alongside the emitted LLVM signature. Generate references and, when needed, actual calls with the same SDK, language mode, feature macros and architecture. Capture physical linker spellings from the object file.
2. Expand and assemble the temporary XLLC proposal. Compare lowered types, calling convention, variadic tails and ABI-sensitive attributes. Use the existing inspection output to check annotations separately. Both `ptr(i8)` and `ptr(ptr(i8))` lower to `ptr`.
3. Review physical redirects before proposing a guarded declaration and `&export`. Darwin's SDK selected `_realpath$DARWIN_EXTSN` in the pilot while the compiler referenced `_realpath`. Matching samples cannot prove semantic equivalence. Check glibc's `sscanf` against the configured C profile, including version-specific redirects.
4. Keep ownership, lifetime, cleanup, buffer relationships and writable aliases for human review. For example, `strdup` and `getenv` can have the same pointer shape with different cleanup rules. Flag results or output pointers that can refer back into protected input, such as `strchr` and `strtol`. No automatic `&own`, `&take`, `&ref` or destructor inference.

## Measurement and review

Report the reviewed public inventory, already bound names, deliberate skips and remaining missing names on each target. Measure unchanged, independently verified proposals against the missing names in that scope. Distinguish partial candidates, mismatches and untested targets. Report the intersection across all three hosts only once all have run. Keep annotation upgrades separate. Generated proposals do not count as shipped coverage.

Review the string and stream pilots before expanding to more headers. There is no assumed percentage or automatic bulk import.

## Delivery

The S labels here refer to suggestion issues only, independent of the historical self-hosting milestones.

| Issue | Requires | Scope |
|---|---|---|
| [S1](https://github.com/jacogr/xllc/issues/483) | Independent | Recover recursive Clang types for the string.h pilot |
| [S2](https://github.com/jacogr/xllc/issues/484) | S1, Y9 | Emit reviewable --suggest declarations and JSON |
| [S3](https://github.com/jacogr/xllc/issues/485) | S2 | Verify suggested ABI and platform aliases independently |
| [S4](https://github.com/jacogr/xllc/issues/486) | S3, H1 | Suggest reviewed opaque handles and measure adoption |
| [S5](https://github.com/jacogr/xllc/issues/507) | S3, FP4 | Render verified structural callback suggestions |
| [S6](https://github.com/jacogr/xllc/issues/508) | S4, S5 | Measure bulk suggestion coverage across the three hosts |
