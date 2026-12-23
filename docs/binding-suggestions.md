<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Clang-assisted binding suggestions

This [development tool](https://github.com/jacogr/xllc/issues/482) builds on the [string.h audit pilot](libc-coverage.md#b0-pilot-for-stringh). The maintained `.xlls` files remain authoritative. Suggestion generation runs separately from compiler startup, ordinary builds and routine CI. The native master jobs run only the [default string.h audit](libc-coverage.md#b0-pilot-for-stringh).

[S1](https://github.com/jacogr/xllc/pull/496) delivered recursive Clang type recovery. Examples use the [Y9 spelling](callable-plan.md#y9-read-only-access). The [callback pilot](#callback-pilot) checks structural types before LLVM removes their annotations.

## Review a draft

```sh
make build
python3 tools/bindings-audit.py --suggest
python3 tools/bindings-audit.py --suggest --json
```

Run from the repository root. Use `--clang /path/to/clang` or `--binding path/to/string.xlls` to change the host compiler or the standalone pilot binding. With no `--suggest`, the audit continues to print its usual JSON and write `build/bindings-audit/report.json`.

Both suggestion commands save `build/bindings-audit/suggestions.json`. The text draft groups missing declarations separately from possible annotation changes to existing declarations. Comments explain withheld candidates and list active skips. Compare the sections separately to avoid declaring a symbol twice. Neither command changes maintained bindings.

For example, the initial pilot at `cb34500` proposed annotating `strlen` and adding `memmove`. The maintained header now includes `memmove`. Run the audit against the current revision for live counts.

```llvm
; Existing declaration to review
declare i64 @strlen(ptr(&const i8))

; Missing declaration
declare ptr @memmove(ptr, ptr(&const), i64)
```

The JSON adds `suggestions` keyed by public name. Each row records the recursive C `type`, `clang_symbol`, `clang_signature`, `current` source, proposed `declaration`, `predicted_signature`, `verification`, `category` and `reasons`. The shared `host` gives the target and SDK or libc profile. Only `missing` and `annotation` rows appear as declarations in text. The other categories are `review`, `skipped` and `unchanged`. A review row can retain a partial spelling, including a plain pointer for a callback whose signature is retained in the tree. Preserve available nullability evidence during review.

Only proposals that pass the source, ABI and object checks below appear as declarations. The `counts.verified` field and exit status still refer to the original binding audit. A successful command leaves ownership, buffer relationships, access restrictions, aliases and lifetime decisions to the reviewer. For example, `strchr` may return a writable alias into protected input, and some profiles expose `restrict` on `memcpy`. Review the selected headers before adopting a declaration.

## Recover source types

The audit now accepts an empty dictionary through its internal `probe(clang, types=evidence)` call. It fills that dictionary by public name and saves the batch in `build/bindings-audit/types.c`. The default command skips this step and keeps its existing JSON output. Run `python3 -B tests/bindings_audit.py` to check recovery and compare sample signatures with Clang IR. Set `CLANG` to select another compiler.

Reuse the audit's reviewed surface and exact target settings. Generate temporary C probes under `build/` with a common prefix, for example `typedef __typeof__(strtol) Probe_strtol;`. Request filtered JSON AST output from Clang. Handle multiple top-level JSON objects and repeated SDK declarations. Walk function prototype, pointer, qualifier, typedef, builtin and record nodes recursively. Preserve both the authored typedef and its underlying type where available. Mark incomplete or unfamiliar forms for review.

| C spelling | Proposed XLLC | Constraint |
|---|---|---|
| Scalar `float` or `double` result or fixed argument | `float` or `double` | Require 32 or 64 bits respectively and the matching LLVM type. Keep `long double` under review. |
| `size_t` | `i64` | Confirm width on the selected target and retain signedness in evidence |
| `float *`, `double *` | `ptr(float)`, `ptr(double)` | Check the element type before LLVM erases it |
| `void *`, `const void *` | `ptr`, `ptr(&const)` | No invented element type |
| `char *`, `const char *` | `ptr(i8)`, `ptr(&const i8)` | No inferred length or termination |
| `char **` | `ptr(ptr(i8))` | Preserve both levels |
| `const char **` | `ptr(ptr(&const i8))` | Protect the bytes |
| `char *const *` | `ptr(&const ptr(i8))` | Protect the pointer slot |
| `const char *const *` | `ptr(&const ptr(&const i8))` | Protect both |
| `FILE **` | `ptr(ptr(%FILE))` | Require an approved public handle mapping |
| Fixed C comparator | `ptr(i32 (ptr(&const), ptr(&const)))` | Check the result and both access modes before erasure |
| Unknown record pointer or unsupported callback | `ptr` with review hint | Preserve known restrictions and the original signature |

Apply qualifiers at the correct depth. Ignore only top-level qualifiers on by-value parameters for the proposed interface. Flag volatile, atomic, restrict and unrepresentable conventions for review. Avoid dropping a known access restriction merely to make a suggestion compile. Preserve variadic status.

Consult a small reviewed mapping of public C names to [opaque handles](opaque-handles.md). SDK-private record layouts do not establish a portable interface. Emit the public opaque declaration once per self-contained header where needed. Require independent layout evidence for concrete records. Never invent a by-value record ABI.

## Check the result independently

The suggestion commands require the local compiler, a host Clang with LLVM IR support and `nm`. The tool writes eligible declarations unchanged to `build/bindings-audit/candidates.xlls`. It inspects their source types, expands them, appends address references to the LLVM IR in `candidates.ll` and assembles it with Clang. It compiles the original C address probes separately. Compare undefined symbols with `nm -u build/bindings-audit/{reference,candidates}.o`.

The per-row `evidence` records object names, normalized ABI descriptions and `source_matches`. The ABI comparison checks the C calling convention, result, ordered fixed arguments, variadic marker and supported ABI attributes. Unknown conventions, unsupported attributes, missing symbols and assembly failures withhold candidates. Inspection checks access at each pointer depth because `ptr(i8)` and `ptr(ptr(i8))` both lower to `ptr`.

The top-level `verification` reports `verified_missing` over **all** `missing` names and counts `verified_annotations` separately. Its `platform_reviews` compares the active Darwin `realpath` or glibc `sscanf` binding to the same Clang profile outside that denominator. Darwin may reference `_realpath$DARWIN_EXTSN` while the binding references `_realpath`. glibc can select `__isoc99_sscanf` under C11. A redirect needs semantic review even when the ABI matches. These checks do not execute the functions or establish equivalent behavior.

## Stream pilot and adoption comparison

The default remains `string.h`. Select `--header stdio.h` for a 16-function C11 stream sample. The tool selects the corresponding maintained header unless `--binding` overrides it. Each standalone draft defines every required opaque identity once. When incorporating selected declarations into an existing header, retain its existing opaque definition.

```sh
python3 tools/bindings-audit.py --header stdio.h --suggest
python3 tools/bindings-audit.py --header stdio.h --suggest --json >build/streams.json
python3 tools/bindings-audit.py --compare build/streams.json
```

The reviewed public typedefs `FILE` and `DIR` map to `%FILE` and `%DIR` behind pointers. The underlying SDK record name and layout do not determine identity. A concrete type collision, unknown record, by-value handle or unsupported callback requires review. The directory mapping is exercised in a fixture. The separate `dirent.h` audit retains the existing raw stream handles.

Run each pilot natively on each host. Save each JSON report separately, then pass the three files for one header to `--compare`. The output separates verified missing names, annotation candidates, unchanged declarations, review reasons, skips and missing evidence for each target. Only identical verified missing declarations contribute to `common_verified`. With fewer than three hosts, that field is `null` and `missing_targets` lists the gaps. Duplicate hosts and mixed inventories are rejected.

### Callback pilot

Run `python3 tools/bindings-audit.py --header stdlib.h --suggest --json` for the C11 searching and sorting sample. Omit `--json` for a draft. The header audit also covers maintained numeric conversions and `aligned_alloc`. The S6 callback sample remains limited to `qsort` and `bsearch`, which are fixture-only.

Both comparators take two opaque read-only pointers. The audit compares Clang's fixed C prototype against the inspected function result, ordered parameters, modes and access at each pointer depth. The separate ABI and object checks see only `ptr` for the comparator. A changed result width, missing argument or typed element assumption can therefore produce `source mismatch` with a matched ABI. A pointer nullability annotation remains in the evidence and never establishes a [borrow](callable-plan.md#callback-storage-guarantees).

The supported callback slots are ordinary pointers and 32-bit or 64-bit integers. A callback can also return `void`. A pointer result needs an explicit element or access annotation. A bare `ptr` would consume the parameter group as its own annotation, so the audit keeps that callback opaque. Variadic callbacks, unfamiliar conventions, narrow integer extensions and unsupported qualifiers keep an opaque address and a review note. Even when both checks pass, `bsearch` stays under review because its writable result can alias protected input. Review the element layout and relocation requirements before adopting a `qsort` declaration.

Run `python3 -B tests/bindings_audit.py CallbackSuggestions` for the focused examples.

### Pilot review on Darwin arm64

Apple Clang 21 and LLVM 22 on macOS SDK 27.2 produced the following results with the maintained headers at `cb34500`. Neither pilot had explicit skips or missing object evidence.

| Header | Bound | Verified missing | Annotation changes | Already matched | Review |
|---|---:|---:|---:|---:|---:|
| `string.h` | 3 | 14 / 19 | 3 | 0 | 5 |
| `stdio.h` stream sample | 8 | 6 / 8 | 0 | 5 | 5 |

The string draft adds access annotations to `memcpy`, `strcmp` and `strlen`. Five possible writable aliases remain for review. The stream draft matches the existing `ferror`, `fclose`, `tmpfile`, `fseek` and `fflush` declarations. It proposes `fgetc`, `fputc`, `feof`, `clearerr`, `ftell` and `rewind`. The existing `fopen`, `fread` and `fwrite` and missing `fgets` and `fputs` retain `restrict` review hints.

LLVM 22 cross-checks against Debian headers matched the six stream declarations on Linux arm64 and x86_64. Native Linux reports are still needed to establish the common count. Review those reports and the remaining semantic questions before expanding the pilot. Generated declarations do not count as shipped coverage.

## S6 native measurement

The [measurement driver](../tools/measure_bindings.py) freezes five disjoint samples before comparing hosts. It counts public function names once. Each row retains its sample even when two samples use the same header.

| Sample | Names | Boundary |
|---|---:|---|
| Strings | 22 | C11 7.24, excluding Annex K and POSIX extensions |
| Streams | 16 | Existing stream pilot, excluding formatted I/O and other stdio operations |
| Callbacks | 2 | Only `qsort` and `bsearch` |
| Allocation and conversion | 16 | All C11 7.22.3 and 7.22.1 functions, including floating conversions. Exclude multibyte conversions, `inttypes.h` and extensions |
| Characters | 14 | C11 7.4 function addresses, excluding macro expansions, wide characters and locale extensions |

Run `python3 tools/measure_bindings.py "$LLVM_BIN/clang"` after `make build`. The driver writes five full reports under `build/bindings-audit/`. The [one-time master run](https://github.com/jacogr/xllc/actions/runs/51141960689) logged compact summaries in the three default native Test jobs. The temporary step has been removed. Use Darwin arm64 and glibc Linux arm64 and x86-64 on the same revision. Exclude the extra LLVM 23 compatibility job and local trials. A missing host leaves the common count unknown.

Test the 80% hypothesis against all missing names. Count an addition only when the exact declaration verifies unchanged on all three hosts. Separate platform guards, symbol redirects, manual decisions, unsupported types and explicit skips. Track missing evidence even when a draft exists. Count existing bindings and possible annotation upgrades separately. No proposal changes shipped coverage.

### Results at 2a15149

**29 of 51 missing declarations (56.9%) verified unchanged on all three hosts.** The 80% hypothesis would require 41. This sample measures the audit's ability to propose declarations. It leaves 19 of 70 names shipped and adds none.

The [measurement revision](https://github.com/jacogr/xllc/commit/2a151497acf995cd6193cee9d82f680d13488a1d) used `-std=c11 -O0 -fno-builtin` and the selected SDK on Darwin. Read the five `S6` JSON lines in **Measure binding suggestions once** in each linked job. Match each sample's complete name set, shipped names and skips before intersecting the verified `missing` maps by both public name and exact declaration. Compare `annotation` separately. The two Linux profiles gave identical results.

| Native job | Target | Compiler and headers | Ready / missing | Manual | Unsupported | Incomplete ABI evidence |
|---|---|---|---:|---:|---:|---:|
| [Darwin arm64](https://github.com/jacogr/xllc/actions/runs/51141960689/job/157939964081) | `arm64-apple-macosx16.0.0` | Homebrew Clang 20.1.8, macOS SDK 26.5 | 39 / 51 | 7 | 4 | 1 |
| [Linux arm64](https://github.com/jacogr/xllc/actions/runs/51141960689/job/157939963925) | `aarch64-unknown-linux-gnu` | Ubuntu Clang 21.1.8 (6ubuntu1), glibc 2.43 | 30 / 51 | 17 | 4 | 0 |
| [Linux x86-64](https://github.com/jacogr/xllc/actions/runs/51141960689/job/157939963645) | `x86_64-pc-linux-gnu` | Ubuntu Clang 21.1.8 (6ubuntu1), glibc 2.43 | 30 / 51 | 17 | 4 | 0 |
| All three | | | **29 / 51** | **17** | **4** | **1** |

| Sample | Shipped | Missing | Darwin | Linux arm64 | Linux x86-64 | Common verified additions |
|---|---:|---:|---:|---:|---:|---|
| Strings | 7 | 15 | 11 | 5 | 5 | `strcoll`, `strcspn`, `strerror`, `strncmp`, `strspn` |
| Streams | 8 | 8 | 6 | 6 | 6 | `clearerr`, `feof`, `fgetc`, `fputc`, `ftell`, `rewind` |
| Callbacks | 0 | 2 | 1 | 1 | 1 | `qsort` |
| Allocation and conversion | 4 | 12 | 7 | 4 | 4 | `atoi`, `atol`, `atoll` |
| Characters | 0 | 14 | 14 | 14 | 14 | All 12 classification predicates plus `tolower` and `toupper` |

No sample contained explicit skips, physical symbol aliases or verified alternatives requiring platform guards. A qualifier review or incomplete evidence on one platform does not establish a need for a guard. The 22 withheld additions break down as follows.

- **17 manual decisions.** Writable results can alias protected inputs for `strchr`, `strpbrk`, `strrchr`, `strstr` and `bsearch`. Both profiles retained `restrict` concerns for `fgets` and `fputs`. Linux also withheld `strcat`, `strcpy`, `strncat`, `strncpy`, `strtok`, `strxfrm`, `strtol`, `strtoll`, `strtoul` and `strtoull` for `restrict`.
- **4 unsupported signatures.** Count `atof`, `strtod`, `strtof` and `strtold` once under floating-point ABI support even where a qualifier also needs review. The later [B2 review](libc-coverage.md#floating-conversions) covers the three ordinary scalar results.
- **1 evidence gap.** Darwin lacked a complete ABI comparison for `aligned_alloc`. Both Linux jobs verified the draft. No candidate reported missing object symbols. The [B2 allocation review](libc-coverage.md#aligned-allocation) subsequently resolved the Darwin gap.

All 19 shipped names passed the simple binding ABI check on each host. Twelve matched the draft unchanged. Darwin verified three annotation upgrades and retained four manual reviews. Both Linux hosts verified two upgrades and retained five reviews. Only `strcmp` and `strlen` were common upgrades. Linux withheld `memcpy` for `restrict`. All hosts retained `memchr` for result aliasing and `fopen`, `fread` and `fwrite` for qualifier review.

See the [batch recommendations](libc-coverage.md#s6-batch-recommendations) before adopting any drafts.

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
