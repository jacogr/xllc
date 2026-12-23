<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Extending libc coverage

The [libc backlog](https://github.com/jacogr/xllc/issues/452) extends the [bindings track](bindings-plan.md) beyond the compiler's own dependencies. These are planned batches. See the [catalogue reference](bindings.md) for what ships today.

Pick up one batch when capacity permits. No batch gates publication. The libc B numbers below are local to this backlog and separate from the bootstrap milestones.

## Entry points

- After [C9](https://github.com/jacogr/xllc/issues/437), record the baseline and pilot the audit on a small header.
- After [C12](https://github.com/jacogr/xllc/issues/441), start with strings, conversions, character handling or I/O. Exercise the embedded provider as well as the disk override.
- After [C14](https://github.com/jacogr/xllc/issues/443), choose the remaining groups by demand. Split large groups into reviewable changes when their ABI requirements are clear.

The numbers suggest an order. Batches can proceed independently once their entry point is reached. The audit tool can grow alongside the declarations.

| Batch | Area | Headers or scope |
|---|---|---|
| [B0](https://github.com/jacogr/xllc/issues/453) | Audit the C9 baseline | C9 inventory |
| [B1](https://github.com/jacogr/xllc/issues/454) | Strings and memory | `string.h`, `strings.h` |
| [B2](https://github.com/jacogr/xllc/issues/455) | Allocation and conversions | `stdlib.h`, `inttypes.h` |
| [B3](https://github.com/jacogr/xllc/issues/456) | Character classification | `ctype.h`, `wctype.h` |
| [B4](https://github.com/jacogr/xllc/issues/457) | Standard I/O | `stdio.h` |
| [B5](https://github.com/jacogr/xllc/issues/458) | Mathematics | `math.h` |
| [B6](https://github.com/jacogr/xllc/issues/459) | Errors and limits | `errno.h`, `limits.h`, `float.h` |
| [B7](https://github.com/jacogr/xllc/issues/460) | Files and descriptors | `unistd.h`, `fcntl.h` |
| [B8](https://github.com/jacogr/xllc/issues/461) | Time and dates | `time.h`, `sys/time.h` |
| [B9](https://github.com/jacogr/xllc/issues/462) | Filesystem and directories | `sys/stat.h`, `dirent.h` |
| [B10](https://github.com/jacogr/xllc/issues/463) | Processes and signals | `sys/wait.h`, `spawn.h`, `signal.h` |
| [B11](https://github.com/jacogr/xllc/issues/464) | Wide strings and locales | `wchar.h`, `locale.h` |
| [B12](https://github.com/jacogr/xllc/issues/465) | Networking | `sys/socket.h`, `netinet/*`, `arpa/*`, `netdb.h` |
| [B13](https://github.com/jacogr/xllc/issues/466) | Threads and synchronization | `pthread.h`, `semaphore.h` |
| [B14](https://github.com/jacogr/xllc/issues/467) | Memory mapping and dynamic loading | `sys/mman.h`, `dlfcn.h` |
| [B15](https://github.com/jacogr/xllc/issues/468) | Platform extensions | `Darwin and Linux-specific headers` |

## One catalogue, three targets

Check Darwin arm64, Linux arm64 with glibc and Linux x86-64 with glibc independently. Treat each host SDK and its feature settings as evidence for that target only.

| Finding | Action |
|---|---|
| Same symbol and lowered ABI | Share one declaration. |
| Same contract, different symbol | Select the physical declaration with an OS guard and expose the common spelling through `&export`. |
| Different constant values | Guard the values in the header. Check each against a native probe. |
| Different semantics under one spelling | Choose and document the supported interface or record the omission. An alias cannot reconcile incompatible contracts. |
| Platform-only entry | Expose it only where supported. Document its availability. |
| Different layouts | Keep records opaque where possible. Measure size, alignment and accessed field offsets before exposing storage. |

At the first verified difference between the two Linux architectures, pause only the affected entries. Compare build-time selection with extending guard syntax. Never infer a layout from pointer width alone. Preserve the existing library boundary for computed macros and wrappers. Document any extra link flags alongside the affected functions.

## S6 batch recommendations

The [three-host measurement](binding-suggestions.md#results-at-2a15149) supports small, independently reviewed additions to [#452](https://github.com/jacogr/xllc/issues/452). Keep the existing implementation checks for each batch.

- B3 covers the [narrow character functions](#b3-narrow-characters). The [wide character review](#b3-wide-characters) covers the descriptor differences.
- Split B1's five common string drafts from writable aliases and `restrict` contracts. Check the lifetime of `strerror` results. Review existing pointer annotations separately.
- Take B4's six stream drafts together with their `%FILE` identity checks. Leave buffer contracts and formatted I/O for separate review.
- For B2, review the three simple integer conversions separately from end pointers and signedness. Obtain Darwin ABI evidence for `aligned_alloc` before adoption. Keep floating conversions and `inttypes.h` separate.
- Review `qsort` with element relocation and comparator requirements. Resolve `bsearch` result access independently. Neither callback belongs in the B2 conversion counts.

## B1 common string functions

The [S6 native jobs](binding-suggestions.md#results-at-2a15149) independently verified the same physical names and lowered signatures for `strcoll`, `strcspn`, `strerror`, `strncmp` and `strspn` on Darwin arm64, glibc Linux arm64 and glibc Linux x86-64. The existing [native ABI check](#b0-pilot-for-stringh) covers the maintained declarations. All three profiles agree without a guard.

The C prototype for `strerror` returns `char *`. The [maintained binding](bindings.md#installed-libc-bindings) protects the borrowed message. The suggestion audit can therefore flag an existing source annotation for review even when the physical ABI matches. Keep this protection when reviewing drafts. The shared consumer finds the terminator of the message with `strchr` and passes the result to `strcspn` without assuming locale-dependent text.

### Search results

S6 withheld `strchr`, `strpbrk`, `strrchr` and `strstr` because their C result types could expose writes through a protected input. Like `memchr`, the maintained declarations preserve read-only access on a hit. They retain the C pointer ABI. The native Darwin arm64 check and glibc 2.36 cross-target probes for Linux arm64 and x86-64 agreed on the public symbols and lowered signatures. The source permission check covers each protected input and result independently of LLVM pointer erasure.

### Restricted string operations

The [S6 review](binding-suggestions.md#results-at-2a15149) withheld six Linux drafts for `restrict`. The maintained declarations keep the destination writable and the second string read-only. The [caller contracts](bindings.md#installed-libc-bindings) cover non-overlap, capacity and token lifetime. No LLVM alias attributes are added. The shared consumer copies a separate literal with `strcpy` before using `memmove` for the overlapping move.

The Darwin arm64 native probe and glibc 2.36 cross-target probes for Linux arm64 and x86-64 agreed on the symbols and lowered signatures. This completes the reviewed C11 `string.h` function inventory. The separate `strings.h` inventory is outside that denominator.

## B1 strings header

The [`strings.h` catalogue](../bindings/strings.xlls) covers the common callable surface exposed under `-std=c11 -O0 -fno-builtin`. This is a separate header from ISO C `string.h`. It includes `ffs`, `strcasecmp` and `strncasecmp` plus the legacy byte operations and string searches. The selected SDK can define function-like macros for `bcopy` and `bzero`. The C probe takes the addresses and the native test links the underlying functions. No reviewed name was macro-only.

| Target | Clang 22.1.8 evidence | Result |
|---|---|---|
| Darwin arm64 | Native, macOS SDK 27.2 | All common symbols and signatures matched |
| Linux arm64 | Cross-target, glibc 2.36 headers | Same symbols and signatures |
| Linux x86-64 | Cross-target, glibc 2.36 headers | Same symbols and signatures |

Run `python3 tools/bindings-audit.py --header strings.h --clang "$LLVM_BIN/clang"` on each host. The shared consumer uses the source-first `bcopy` call. Source checks cover the argument order and read-only search results that disappear in LLVM IR.

The selected Darwin profile also exposes `ffsl`, `ffsll`, `fls`, `flsl` and `flsll`. Leave these outside the common inventory for [B15](https://github.com/jacogr/xllc/issues/468). Locale-specific variants require separate feature settings and locale types. Transitive declarations from `string.h` do not count twice.

## B2 decimal conversions

The [S6 native jobs](binding-suggestions.md#results-at-2a15149) identified three shared drafts. The maintained declarations take a read-only byte pointer. The shared consumer passes a literal to `atoi` and uses the C `int` result for `strerror`. The [native ABI check](#b0-pilot-for-stringh) compares each public symbol and lowered prototype with Clang.

| Target | C11 address and type probes with Clang 22 |
|---|---|
| Darwin arm64, SDK 27.2 | Native, unchanged symbols. Signed `int` lowers to `i32`, signed `long` and `long long` to `i64`. |
| Linux arm64, glibc 2.36 | Cross-target, same symbols, signed result types and widths. |
| Linux x86-64, glibc 2.36 | Cross-target, same symbols, signed result types and widths. |

### Signed conversions with end pointers

Clang 22 C11 address and prototype probes matched the public names `strtol` and `strtoll` on native Darwin arm64 (SDK 27.2), cross-target Linux arm64 (glibc 2.36) and cross-target Linux x86-64 (glibc 2.36). The signed C `long` and `long long` results both lower to `i64(ptr, ptr, i32)` on these profiles.

The [end slot](bindings.md#installed-libc-bindings) is writable but the stored pointer borrows protected bytes. The source checks cover both levels because LLVM erases their access. The suggestion tool withholds the C `char **` draft even on SDKs without explicit `restrict`. The shared consumer passes a signed prefix with trailing text and forwards the suffix to a read-only parameter.

### Unsigned conversions with end pointers

Clang 22 C11 prototype checks distinguished `unsigned long` for `strtoul` from `unsigned long long` for `strtoull`. Native Darwin arm64 (SDK 27.2), cross-target Linux arm64 (glibc 2.36) and cross-target Linux x86-64 (glibc 2.36) each preserved both public names and lowered both signatures to `i64(ptr, ptr, i32)`. The ABI alone cannot distinguish signedness. A native Darwin XLLC consumer parsed 2⁶³ with both functions and confirmed that each result exceeded the largest signed 64-bit value using unsigned comparison.

The four `stdlib.h` integer conversions with end pointers share the same access checks and draft review rule. The comparator fixtures remain outside B2.

### Narrow inttypes.h conversions

The [inttypes.h catalogue](../bindings/inttypes.xlls) covers `strtoimax` and `strtoumax`. Both use the same end-slot protection as the `stdlib.h` conversions. The reviewed scope excludes wide-character conversions, integer arithmetic and formatting macros. A native Darwin consumer passed the suffix of a signed conversion to the unsigned import.

| Clang 22 C11 profile | C types and symbol evidence |
|---|---|
| Darwin arm64, SDK 27.2 | Native signed and unsigned `long`. Both public names linked with the ordinary Darwin prefix. |
| Linux arm64, glibc 2.36 | Cross-target signed and unsigned `long`. The consumer object references both public names directly. |
| Linux x86-64, glibc 2.36 | Cross-target signed and unsigned `long`. The consumer object references both public names directly. |

All three profiles lowered both prototypes to `i64(ptr, ptr, i32)`. The source checks protect the borrowed bytes independently of this ABI.

### Aligned allocation

The Darwin arm64 SDK 27.2 declaration for `aligned_alloc` includes [LLVM’s `allocsize(1)` function attribute](https://llvm.org/docs/LangRef.html#function-attributes). It identifies the second argument as the byte count. The S6 audit withheld the draft because it could not interpret that attribute group. The audit now recognizes the single-index form for ABI comparison. It still checks calling conventions and parameter attributes and leaves unknown group facts unverified.

Clang 22 C11 probes confirmed `void *(size_t, size_t)` with 64-bit sizes on each profile. Native Darwin arm64 produced matching C and XLLC references to `_aligned_alloc` and the same `ptr(i64, i64)` signature. Cross-target glibc 2.36 probes on Linux arm64 and Linux x86-64 each selected `aligned_alloc` with that signature. The [shared consumer](../tests/native/c_bindings.xlls) passes the result to `free`.

### Floating conversions

The [stdlib.h catalogue](../bindings/stdlib.xlls) exposes `atof` as `double(ptr)`, `strtod` as `double(ptr, ptr)` and `strtof` as `float(ptr, ptr)`. The audit checks the scalar return type against Clang independently of its storage width. Both end pointers require the same access checks as the integer conversions. The shared consumer reuses the slot after parsing a signed integer prefix.

| Clang 22 C11 profile | Evidence for the three imports | Deferred `strtold` result |
|---|---|---|
| Darwin arm64, SDK 27.2 | Native prototypes and linked calls matched. Explicit prefixes on `strtod` and `strtof` resolve to the ordinary Darwin symbols. | `double` |
| Linux arm64, glibc 2.36 | Cross-target prototypes and consumer object references matched the public names. | `fp128` |
| Linux x86-64, glibc 2.36 | Cross-target prototypes and consumer object references matched the public names. | `x86_fp80` |

The two Linux return types require more than an OS guard. [Follow-up #589](https://github.com/jacogr/xllc/issues/589) records the address probes and required native confirmation. Keep the explicit skip until target selection and ABI support are resolved.

## B3 narrow characters

The [C11 7.4 catalogue](../bindings/ctype.xlls) uses the public function addresses. Taking each address with `&name` bypasses function-like macros. Every reviewed name had a callable symbol with C `int` input and result, so the narrow inventory has no macro-only omissions or redirects.

| S6 native evidence at `2a15149` | Compiler and headers | Result |
|---|---|---|
| [Darwin arm64](https://github.com/jacogr/xllc/actions/runs/51141960689/job/157939964081) | Clang 20.1.8, macOS SDK 26.5 | All narrow declarations matched |
| [Linux arm64](https://github.com/jacogr/xllc/actions/runs/51141960689/job/157939963925) | Clang 21.1.8, glibc 2.43 | All narrow declarations matched |
| [Linux x86-64](https://github.com/jacogr/xllc/actions/runs/51141960689/job/157939963645) | Clang 21.1.8, glibc 2.43 | All narrow declarations matched |

The [S6 counts](binding-suggestions.md#results-at-2a15149) describe proposals before adoption. Run `python3 tools/bindings-audit.py --header ctype.h --clang "$LLVM_BIN/clang"` to check the maintained header. The native binding test links every address and checks an import in the startup C locale. Wide types and locale-specific extensions are outside this narrow inventory.

## B3 wide characters

The [wide catalogue](../bindings/wctype.xlls) covers C11 7.30. Every function in the reviewed inventory had an addressable public symbol. The macro `WEOF` has the same all-ones `i32` representation on each target. Compare it at that width. The sign of `wint_t` matters when widening a value.

| Target | Clang 22.1.8 evidence | `wint_t` | `wctype_t` | `wctrans_t` |
|---|---|---|---|---|
| Darwin arm64 | Native, macOS SDK 27.2 | signed 32-bit | `i32` | `i32` |
| Linux arm64 | Cross-target, glibc 2.36 headers | unsigned 32-bit | `i64` | read-only pointer |
| Linux x86-64 | Cross-target, glibc 2.36 headers | unsigned 32-bit | `i64` | read-only pointer |

Only the descriptor producers and consumers need OS guards. On glibc the transformation pointer is borrowed and opaque. Pass it back unchanged. The two Linux targets agreed on the physical symbols and signatures.

Run `python3 tools/bindings-audit.py --header wctype.h --clang "$LLVM_BIN/clang"` to compare active declarations with the host header. The C probe checks the width and sentinel independently. The [native import test](../tests/native/c_bindings.xlls) passes both descriptor kinds between calls and checks the wide sentinel. Cross-target checks establish signatures, while each master Test job links and runs the consumer on its own host.

## Development audit

Pilot a standalone `tools/bindings-audit.py` using host Clang and the selected SDK. Keep it outside compiler startup, ordinary builds and the default test suite. Start with one reproducible host probe and one reviewed public header inventory. Store probe output under `build/`.

Record the target triple, compiler, SDK or libc version, language mode, feature macros and include paths. Limit comparisons to the chosen header's public surface. Avoid counting transitive declarations, private names or duplicate physical aliases as extra public coverage.

1. Compare public names against active exports and maintained skip comments before compaction. Report missing names, stale skips and contradictory entries.
2. Check emitted C references against the physical symbols and LLVM signatures. Exercise actual calls so redirects, argument promotions and ABI attributes are visible.
3. Add constant and layout probes when a batch first needs them. Use a small native fixture and a matching XLLC use site to check observable behavior.

For each reviewed header and target, partition the inventory into **bound**, **deliberately skipped** and **missing**. Count unsupported work awaiting implementation as missing. Show ABI mismatches and unverified entries separately and keep affected entries out of the verified total. A fully accounted header can still have deliberate omissions. Report unreviewed headers separately without extrapolating a libc-wide percentage.

## Finishing a batch

Update maintained sources, the public catalogue reference and any relevant skip reasons together. Preserve previously supported declarations and names. Check a representative success and boundary case, confirm the shipped header can be imported and report which targets actually ran. Keep the tests proportional to the ABI risk. Reuse existing platform jobs and leave broader LLVM version coverage for its own rollout.

## B4 stream functions

The [S6 native jobs](binding-suggestions.md#results-at-2a15149) identified six common stream drafts. The maintained [stdio.h catalogue](../bindings/stdio.xlls) keeps the stream opaque. Source checks cover the position of each `ptr(%FILE)` because LLVM erases the handle identity. The shared consumer sends its existing value through a temporary stream before printing it.

| Clang 22 C11 profile | Address and prototype evidence |
|---|---|
| Darwin arm64, SDK 27.2 | All six public names and lowered signatures matched. A native consumer distinguished a promoted byte from EOF. |
| Linux arm64, glibc 2.36 | Cross-target prototypes matched and the consumer object references the public names directly. |
| Linux x86-64, glibc 2.36 | Cross-target prototypes matched and the consumer object references the public names directly. |

On all three targets `ftell` returns a signed 64-bit `long`. The byte operations and `feof` return C `int`. Both `clearerr` and `rewind` return `void`.

### Stream buffers

S6 withheld `fgets` and `fputs` for C `restrict`. The [buffer contracts](bindings.md#installed-libc-bindings) leave non-overlap and capacity with the caller. Source checks cover the writable input buffer and result of `fgets`, the protected string passed to `fputs` and both opaque stream arguments. The shared consumer reads into a separate buffer and passes the returned pointer to the scanner after closing the stream.

Native Darwin arm64 (SDK 27.2) selected `fgets` and an explicitly prefixed `_fputs` that resolves to the ordinary Darwin symbol. Cross-target Linux arm64 and Linux x86-64 (glibc 2.36) each selected both public names directly. Clang 22 C11 probes agreed on `ptr(ptr, i32, ptr)` and `i32(ptr, ptr)` respectively on all three profiles.

### Formatted I/O

The [ordinary variadic bindings](bindings.md#installed-libc-bindings) add stream output, bounded formatting and input from standard input or a stream. The extended audit checks the fixed arguments and trailing ellipsis. The original C9 declarations remain unchanged. The S6 measurement keeps its original stream sample. The shared consumer promotes a byte and a float, formats into a three-byte buffer and forwards the digits to the existing stream and scanner calls.

| Clang 22 C11 profile | Symbols and call evidence |
|---|---|
| Darwin arm64, SDK 27.2 | All four names link directly. A native consumer exercised both promotions and passed the formatted string through `fprintf`, `fscanf` and a separate standard input scan. |
| Linux arm64, glibc 2.36 | Cross-target C prototypes and the Linux-selected XLLC object matched `fprintf`, `snprintf`, `__isoc99_scanf` and `__isoc99_fscanf`. |
| Linux x86-64, glibc 2.36 | Independent cross-target probes and the XLLC object matched the same four symbols and variadic signatures. |

The initial catalogue omits unbounded `sprintf` because the Darwin SDK deprecates it. This is a coverage choice. The seven `va_list` variants are deferred for a separate [argument forwarding review](https://github.com/jacogr/xllc/issues/601). Although all three profiles lower the final argument to a pointer, Linux arm64 copies a structure before forwarding it. Linux x86-64 adjusts an array parameter to a pointer and Darwin arm64 passes a pointer value.

## B5 scalar math

The [math.h bindings](bindings.md#installed-libc-bindings) use fixed scalar parameters. Run `python3 tools/bindings-audit.py --header math.h` after building the compiler. The native test checks the consumer object for undefined references to `hypot` and `sinf` before linking the separate address inventory. The input comes from a runtime conversion. This checks call lowering without testing mathematical accuracy.

| Clang 22 C11 profile | Evidence and link inputs |
|---|---|
| Darwin arm64, SDK 27.2 | Native prototypes and symbols matched. The consumer linked through libSystem and ran without an extra library argument. |
| Linux arm64, glibc 2.36 | Cross-target prototypes and object references matched. The sysroot’s libm exports the reviewed functions. Link with `-lm`. |
| Linux x86-64, glibc 2.36 | Independent cross-target probes and object references matched. The sysroot’s libm exports the reviewed functions. Link with `-lm`. |

The corresponding long double functions use `double` on Darwin arm64, `fp128` on Linux arm64 and `x86_fp80` on Linux x86-64 for both arguments and results. The catalogue defers those signatures under [#589](https://github.com/jacogr/xllc/issues/589).

### Scalar operations and integer slots

The same three profiles matched the scalar trigonometric, hyperbolic, exponential, rounding, remainder, special function and fused multiply-add declarations. C11 prototype probes checked the C integer types separately from their LLVM widths. The native Darwin consumer passed a runtime value through `fmaf`, `ilogbf`, `ldexp`, `llround` and `scalbln`. The Linux arm64 and x86-64 objects each retained all five references and the corresponding glibc 2.36 libraries exported the reviewed names.

The [integer slots](bindings.md#installed-libc-bindings) keep their own widths when a function has an `f` suffix. The long double variants remain deferred under [#589](https://github.com/jacogr/xllc/issues/589), including operations that return an integer but take a long double parameter.

### Math pointer arguments and omissions

The [pointer contracts](bindings.md#installed-libc-bindings) preserve the element type and access of each output slot and input tag. Native Darwin arm64 (Clang 22, SDK 27.2) linked and ran the eight pointer-based imports. Cross-target Linux arm64 and Linux x86-64 (glibc 2.36) each matched the C prototypes, retained all eight object references and exported the symbols from libm.

Every `nexttoward` variant takes a `long double` direction, including `nexttowardf`. The direction lowers to `double` on Darwin arm64, `fp128` on Linux arm64 and `x86_fp80` on Linux x86-64. These calls join the long double variants deferred under [#589](https://github.com/jacogr/xllc/issues/589).

All three C11 profiles expose the classification and comparison operations as function-like macros. Their argument types select the operation. The catalogue records reasoned omissions, and the audit checks the preprocessor output for those names without treating them as callable symbols. The reviewed scope covers C11 real functions, excluding constants, types and host extensions.

## B6 error numbers

The errno binding covers error codes common to the Darwin and glibc C11 header
profiles. OS guards select differing values, including the distinct Darwin
values for ENOTSUP and EOPNOTSUPP. The two Linux targets agree. Platform-only
extensions are outside this shared set. The errno macro still uses
`@errno_location` for thread-local access.

The native binding test checks both OS selections against the reviewed
public names in `tools/binding_abi.py`. It imports each number as an i32 and
compiles C11 assertions against the host header for both value and int type.
The same consumer must produce identical disk and embedded bitcode.

## B6 integer limits

The [limits.h binding](../bindings/limits.xlls) covers C11 integer limits
except CHAR_MIN and CHAR_MAX. Darwin arm64 and glibc x86-64 use signed plain
char, while glibc arm64 uses unsigned plain char. The shared binding defers
both names until target selection can distinguish those Linux architectures.
MB_LEN_MAX uses OS guards for Darwin (6) and glibc (16).

The native C probe checks the promoted expression type and width, then widens
both operands to signed 128-bit integers for comparison. This distinguishes
an unsigned maximum from a negative literal with the same bit pattern. The
XLLC consumer compares the two long long maxima using unsigned ordering.

## B6 floating limits

The [float.h binding](../bindings/float.xlls) supplies the C11 float and
double bounds, epsilon, radix, evaluation method, precision, exponent limits
and subnormal support. The integer probe checks the metadata. For real values
the test compares the type and operand in disassembled XLLC bitcode with
Clang's LLVM output for the native macro. The consumer widens FLT_TRUE_MIN
before comparing it with DBL_TRUE_MIN.

Clang evaluates FLT_ROUNDS at runtime. A constant would freeze the rounding
mode. Long double has 53 significand bits on Darwin arm64, 113 on glibc arm64
and 64 on glibc x86-64. The binding defers DECIMAL_DIG, the long double
precision macros and the long double operands until target selection can
distinguish the [long double formats](https://github.com/jacogr/xllc/issues/589).
Both Linux profiles agree on the exponent limits, so existing OS guards
suffice for those integers. All three profiles support subnormals.

## B7 fixed descriptor operations

Run `python3 tools/bindings-audit.py --header unistd.h` to check the fixed
descriptor imports. The native address probe checks the linker spelling and
lowered signature. Darwin arm64 Clang explicitly supplies the leading
underscore for read, write, close and fsync. Both glibc Linux arm64 and
x86-64 use the public spellings directly. All three profiles agree on the
signed 64-bit transfer results and file offset.

The [native consumer](../tests/native/c_bindings.xlls) duplicates the temporary
stream's descriptor before closing the stream, seeks the duplicate to the
start, reads the prefix into writable storage and closes the duplicate.

## B7 file opening and flags

Run `python3 tools/bindings-audit.py --header fcntl.h` for the fixed arguments
and variadic declarations of open and fcntl. Darwin arm64 uses explicit
underscore prefixes. Both glibc Linux architectures use the public names.
The native integer probe enables POSIX.1-2008 on glibc to expose close-on-exec
flags and compares each selected value with the host header.

The access mode and close-on-exec combination was checked separately on
Darwin arm64 and on glibc arm64 and x86-64. O_DIRECTORY and O_NOFOLLOW have
different values on the two Linux architectures and are deferred in
[#622](https://github.com/jacogr/xllc/issues/622). The Darwin-only F_GETPATH
remains available under its original guard.

### Creation modes

The binding supplies the read, write, execute and combined permission masks
for owner, group and other. The integer probe checks each mask against
`<fcntl.h>`. A separate C probe casts the owner read/write mask to `mode_t`
before passing it through the ellipsis. Darwin arm64 promotes unsigned
16-bit `mode_t` to `int`. Both glibc Linux arm64 and x86-64 pass unsigned
32-bit `mode_t` directly. All three lower the operand to `i32`.

The test compares both calls with Clang after folding the XLLC flag
expressions. It also runs the original consumer in a child with a known
umask. The consumer exclusively creates a file in the runner's private
directory, writes a byte, closes, reopens without a mode, reads and closes.
The runner removes the directory on exit.

## B8 clocks

Run `python3 tools/bindings-audit.py --header time.h` for clock symbols and
lowered signatures. Darwin arm64 uses an explicit underscore prefix for
clock and unsigned 64-bit clock_t. Both glibc Linux arm64 and x86-64 use
the public spelling and signed 64-bit clock_t. CLOCKS_PER_SEC is one million
on all three profiles. The 32-bit clock identifiers differ by OS.

The layout probe compares the compiled XLLC record size, alignment, field
widths and field offsets with the native header. All three profiles use
a 16-byte timespec aligned to 8 bytes with signed long fields at offsets
0 and 8. The existing compiler timer still passes two adjacent i64 slots.
The [consumer](../tests/native/c_bindings.xlls) uses a named record and checks
a monotonic read without requiring the clock to advance.

### Calendar conversions

Darwin arm64 and glibc Linux arm64 and x86-64 use signed 64-bit time_t.
All three have a 56-byte struct tm aligned to 8 bytes. The layout probe
checks all eleven fields against the SDK, including tm_gmtoff at offset 40
and tm_zone at 48. The glibc probe enables `_DEFAULT_SOURCE` to see these
extension names. The binding protects the zone string on both hosts even
though the Darwin header spells the pointer as `char *`.

Darwin Clang emits explicit underscore prefixes for mktime and strftime.
Both glibc architectures use the public names. The consumer converts zero
epoch seconds with gmtime_r and passes the returned alias to strftime.
The static and reentrant asctime and ctime variants are omitted in favor
of bounded formatting.

### Wall time and interval timers

Run `python3 tools/bindings-audit.py --header sys/time.h` to check the four
native entry points. Darwin arm64 and both glibc Linux profiles use the
public symbols with the target's normal linker prefix. The smoke test
reads wall time without checking the date or assuming a clock resolution.

All three profiles place tv_sec and tv_usec at offsets 0 and 8 in a 16-byte
timeval aligned to 8 bytes. Darwin arm64 uses signed 32-bit microseconds
and trailing padding. Linux arm64 and x86-64 use signed 64-bit microseconds.
The layout probe also checks both nested timeval fields in itimerval at
offsets 0 and 16, with total size 32 and alignment 8. The integer probe
checks the timer identifiers without installing a process timer.

## B9 directory streams

Run `python3 tools/bindings-audit.py --header dirent.h` to check the native
symbols and lowered signatures for eight stream functions. Three skips cover
deprecated caller storage and the separate selection and sorting interfaces.

`make test TEST=native_c_bindings` checks the native record size and alignment,
compares the two imported byte offsets with C `offsetof` and checks four
`DT_*` values before reading a borrowed name in a temporary directory.
Darwin arm64 uses size 1048, alignment 8 and offsets 20 and 21 for `d_type`
and `d_name`. Both glibc targets use size 280, alignment 8 and offsets 18
and 19. The binding keeps the original opaque stream and byte pointer.

### File timestamps

Run `python3 tools/bindings-audit.py --header sys/stat.h` to check the two
timestamp functions and fourteen deferrals. The C probe checks the const
pointers before LLVM erases their pointee types. The native test checks the
size and alignment of a pair of `%Timespec` records against C, exercises a
null argument and checks distinct access and modification times on a file.

The [stat layout review](https://github.com/jacogr/xllc/issues/631) tracks
different Linux record sizes and field offsets. The
[fixed argument review](https://github.com/jacogr/xllc/issues/632) tracks
Darwin's `i16 zeroext` mode arguments and the `umask` return attribute.
The variadic creation mode used by `open` has different promotion rules.

## B10 processes and child status

The unistd.h and sys/wait.h probes check signed 32-bit pid_t, the selected
process calls and the wait options. Darwin arm64 uses explicit linker
prefixes for wait and waitpid and a WCONTINUED value of 16. Both glibc
Linux architectures use direct names and a value of 8. The binding defers
waitid until siginfo_t storage is verified. Computed wait macros remain
outside the declaration catalogue.

Run `make test TEST=native_process` to launch the [fixture](../tests/native/process.xlls),
collect normal and signal status through the process library and check
descriptor cleanup. The final nonblocking wait must report ECHILD in
the isolated parent, catching both running and unreaped children.

### Signal handlers

The signal.h probe checks the C handler type on both sides of signal.
The binding test checks the corresponding XLLC callback types before LLVM
erases them. Darwin arm64 uses an explicit linker prefix for kill and
assigns SIGUSR1 the value 30. Both glibc Linux arm64 and x86-64 use direct
symbols and assign SIGUSR1 the value 10. The Linux probe selects
`_DEFAULT_SOURCE` to match the public signal symbol. Strict POSIX headers
alone redirect it to `__sysv_signal`.

SIG_DFL, SIG_IGN and SIG_ERR require pointer sentinels. The binding
defers sigaction pending verification of its record and signal mask.
The process fixture distinguishes a handler exiting with the signal
number from a child terminated by an unhandled signal.

### Spawn storage and launch

The spawn.h probe checks the launch, initialization, destruction and
descriptor action symbols and lowered signatures. The layout test compares
XLLC storage with C `sizeof` and `_Alignof` for each opaque typedef.
The table gives size and alignment in bytes.

| Target | posix_spawnattr_t | posix_spawn_file_actions_t |
| --- | --- | --- |
| Darwin arm64 | 8 / 8 | 8 / 8 |
| glibc Linux arm64 | 336 / 8 | 80 / 8 |
| glibc Linux x86-64 | 336 / 8 | 80 / 8 |

Darwin stores opaque pointers. Both glibc targets use inline records.
The process fixture passes initialized objects to posix_spawn, destroys
both and waits for the child by ID. The final ECHILD check covers this
launch too.

The binding defers addopen and flag setters pending narrow argument
support. Process group and scheduling changes need their enabling flags.
Signal sets and scheduling parameters need separate layout checks.
Darwin disables the scheduling declarations in its SDK.

## B11 locale selection

The `locale.h` inventory covers both C11 functions. Run
`python3 tools/bindings-audit.py --header locale.h --suggest` to compare
the C prototypes with the bindings. Keep the read-only borrowed returns
and opaque conventions record when reviewing suggestions.

`make test TEST=native_c_bindings` checks both symbols, C pointer types
and all six category values. In the order `LC_ALL`, `LC_COLLATE`, `LC_CTYPE`,
`LC_MONETARY`, `LC_NUMERIC`, `LC_TIME`, Darwin arm64 uses 0, 1, 2, 3, 4, 5.
Both glibc targets use 6, 3, 0, 4, 1, 2. The consumer selects and queries
the C locale without depending on installed locale data.

### Wide strings and conversions

Run `python3 tools/bindings-audit.py --header wchar.h --suggest` to review
the 59 C11 functions. The bindings cover 21 string and memory operations,
six numeric parsers and eight conversion functions. The 24 skips cover
wide I/O, `wcsftime` and `wcstold`. The latter returns `double` on Darwin
arm64, `fp128` on Linux arm64 and `x86_fp80` on Linux x86-64.
The three macro skips are separate from the function count.

| Profile | wchar_t | mbstate_t size / alignment |
|---|---|---|
| Darwin arm64 | signed 32-bit | 128 / 8 |
| glibc Linux arm64 | unsigned 32-bit | 8 / 4 |
| glibc Linux x86-64 | signed 32-bit | 8 / 4 |

All three align wide characters to four bytes. Keep conversion state opaque.
The signedness difference prevents choosing both wide limits with the
current OS selection ([#622](https://github.com/jacogr/xllc/issues/622)).
`make test TEST=native_c_bindings` checks symbols, signatures, pointer
permissions and a one-byte conversion followed by a wide length query in
the C locale.

## B12 numeric addresses

`python3 tools/bindings-audit.py --header arpa/inet.h --suggest` reviews
four address functions. The bindings expose `inet_pton` and `inet_ntop`.
The legacy `inet_addr` has an ambiguous failure value. The by-value
`inet_ntoa` argument lowers to `i64` on arm64 and `i32` on Linux x86-64.
Four separate skips cover byte-order functions exposed as macros on Darwin.

`make test TEST=native_c_bindings` verifies C storage, pointer types,
symbols and constants before converting `127.0.0.1` and `::1` in memory.
The consumer checks the network bytes, returned alias and terminated text.

| Target | AF_INET / AF_INET6 | IPv4 / IPv6 bytes | Alignment | Text capacities |
|---|---|---|---|---|
| Darwin arm64 | 2 / 30 | 4 / 16 | 4 | 16 / 46 |
| glibc Linux arm64 and x86-64 | 2 / 10 | 4 / 16 | 4 | 16 / 46 |

### Socket interfaces

`python3 tools/bindings-audit.py --header sys/socket.h --suggest` reviews 18
functions. The two message-vector calls await control data layout checks.
`make test TEST=native_c_bindings` measures the imported address records
against C, creates a local socket pair, checks its type and closes both
descriptors. No connection to another process is required.

Both records have four-byte alignment. IPv4 uses 16 bytes with the port at
offset 2 and address at 4. IPv6 uses 28 bytes with the port at 2, flow
information at 4, address at 8 and scope identifier at 24. Darwin places a
length byte before its one-byte family. Both glibc targets place a two-byte
family at offset zero. All three profiles use unsigned 32-bit socket lengths.

### Address lists

`python3 tools/bindings-audit.py --header netdb.h --suggest` reviews four
address list functions and two legacy hostent skips. Both Darwin and
glibc use a 48-byte `struct addrinfo` with eight-byte alignment. Darwin
places the canonical name at offset 24 and the address at 32. Both Linux
targets reverse those two fields. The next pointer is at offset 40.

`make test TEST=native_c_bindings` checks each imported field, twelve
flags and ten error numbers. The consumer uses numeric flags in both
directions, formats the port of a loopback address, releases the result
list and checks the caller-owned service string.

## B13 threads and synchronization

`python3 tools/bindings-audit.py --header pthread.h --suggest` compares
the active thread interfaces. Darwin arm64 uses a pointer for `pthread_t`.
Both glibc targets use unsigned long. Each handle is eight bytes with
eight-byte alignment. `pthread_attr_t` takes 64 bytes on Darwin and Linux
arm64 and 56 bytes on Linux x86-64, so it remains opaque.

`make test TEST=native_c_bindings` checks the native callback type and
join output pointer before LLVM erases their pointees. A worker writes to
caller storage and returns its address. The caller checks both after join.

### Reader-writer locks

Darwin arm64 requires 200 bytes for a reader-writer lock and 24 bytes for
its attributes. Both glibc targets require 56 and 8 bytes respectively.
All four storage types require eight-byte alignment. The layout checks
compare imported size and alignment with the native typedefs before
the consumer initializes, acquires, releases and destroys a private lock.

The glibc mutex takes 48 bytes on arm64 and 40 on x86-64. Defer the mutex
and associated condition operations until the catalogue can select a
verified layout for each architecture.

### Semaphores

`python3 tools/bindings-audit.py --header semaphore.h --suggest` reviews
six shared operations. Darwin arm64 deprecates the other three and uses
opaque handles. Both glibc targets also support initialization, destruction
and count queries. Their `sem_t` takes 32 bytes with eight-byte alignment.
The Linux timed wait needs a shared declaration of `struct timespec`.

`make test TEST=native_c_bindings` compares the failure pointer and
variadic creation arguments with Clang. It creates a unique named semaphore,
unlinks it immediately and closes it after a post and nonblocking acquisition.
The glibc consumer also initializes private storage, reads the count and
destroys the semaphore.

## B14 memory mapping

`python3 tools/bindings-audit.py --header sys/mman.h --suggest` checks
eight mapping and page operations. The C probe checks the pointer value of
`MAP_FAILED` and the prototypes of `mmap`, `mlock` and `munlock`.
Darwin arm64 and both glibc targets use 64-bit lengths and file offsets.
Darwin uses 4096 for `MAP_ANONYMOUS` and 16 for `MS_SYNC`. Both glibc
targets use 32 and 4 respectively.

`make test TEST=native_c_bindings` compares the types and values of 21
constants with the host header. The XLLC consumer maps a private anonymous
region, checks for failure, writes and reads a byte, then unmaps the region
before checking the saved value. No extra link library is needed.

Named shared memory remains separate. Darwin declares a variadic
`shm_open` and glibc takes a fixed mode argument. Its matching
`shm_unlink` operation is deferred with it.

## B14 dynamic loading

`python3 tools/bindings-audit.py --header dlfcn.h --suggest` compares the
four loader functions. C prototype checks preserve the difference between
names, handles, symbol addresses and error text. XLLC models a live handle
as `ptr(%DlHandle)` and the loader-owned message as `ptr(&const i8)`.
The special pointer macros `RTLD_NEXT` and `RTLD_DEFAULT` remain omitted.

| Flag | Darwin arm64 | glibc arm64 and x86-64 |
|---|---:|---:|
| RTLD_LAZY | 1 | 1 |
| RTLD_NOW | 2 | 2 |
| RTLD_LOCAL | 4 | 0 |
| RTLD_GLOBAL | 8 | 256 |
| RTLD_NOLOAD | 16 | 4 |
| RTLD_NODELETE | 128 | 4096 |

`make test TEST=native_c_bindings` verifies the six constants and builds
a temporary shared library. The consumer opens it by absolute path, checks
the lookup error, reads the exported integer and closes the handle before
comparing the saved value. The executable links with `-ldl` on Linux.
Darwin uses libSystem.

## B0 pilot for string.h

See the [suggestion plan](binding-suggestions.md) for proposed declaration generation and independent ABI checks.

Run `make build` first, then `python3 tools/bindings-audit.py`. Use `--clang /path/to/clang` to select another host compiler. The development command writes the C address probes, emitted LLVM and deterministic JSON report in `build/bindings-audit/`. It also prints the report. After `make test`, the three native package jobs on master run the default audit twice with `--clang "$LLVM_BIN/clang"` and compare the JSON byte for byte. The **Compare two native string.h audits** step logs the target, SDK or libc, compiler, counts, verified signatures, skips and missing names. Ordinary builds, PR Build and the additional LLVM test job do not run the audit.

The binding tests and development audit share the reviewed inventories and simple C address probes in [binding_abi.py](../tools/binding_abi.py). `make test TEST=native_c_bindings` checks the native compiler against Clang on reviewed names and checks the remaining declarations against independent source contracts. The development audit and its suggestion tests remain separate commands. An ordinary addition within a reviewed inventory requires no runner changes. Promote reviewed names into `REQUIRED` when establishing a new coverage baseline. Include checks for any new access or identity rules that disappear in LLVM IR.

The reviewed inventory is the 22 functions in ISO C11 §7.24. Optional Annex K, types, constants, macros and extensions are outside this pilot. Other visible functions can come from transitive includes and appear under `unreviewed`. The report lists other maintained headers separately. Only the reviewed functions contribute to the three coverage counts.

The tool reads active declarations with `inspect`, retains guarded exports and skip reasons from the original source and compares `expand` output with Clang. Each C address reveals a physical symbol and a prototype. For ordinary pointer, i32 and i64 signatures the check compares the linker name, result and ordered parameter types. It leaves unsupported signatures unverified. It does not test linking, call behavior, variadic promotions, ABI attributes or layouts.

A missing binding is backlog. A stale skip names no reviewed or visible function. A declaration with a skip is contradictory and stays out of the verified count. Stale skips, contradictions, mismatches and unverified bindings produce a nonzero exit. Try the following negative control after a baseline run.

```sh
cat >build/bindings-audit/example.xlls <<'EOF_PROBE'
declare ptr @memcpy(ptr, ptr, i64)
declare i32 @strlen(ptr)
declare void @"line
declare i64 @strlen(ptr)
; @skip strcmp — inert inside this quoted name
end"()
; @skip memmove — omitted for this demonstration
; @skip old_name — removed from the header
EOF_PROBE
python3 tools/bindings-audit.py --binding build/bindings-audit/example.xlls
```

Expect exit 1. The quoted name contributes neither a declaration for `strlen` nor a skip for `strcmp`. The report verifies `memcpy`, flags the i32 return of `strlen` against Clang's i64, retains the `memmove` reason, lists `strcmp` among 19 missing functions and flags `old_name` as stale. Run the default command again to restore the baseline report.

| C9 baseline at `9bdaeeb` | Host evidence |
|---|---|
| Darwin arm64 | Apple Clang 21.0.0, macOS SDK 27.2, `arm64-apple-macosx27.0.0`, C11 with builtins disabled. Verified all three bindings (`memcpy`, `strcmp`, `strlen`), zero skips, 19 missing. |
| Linux arm64, glibc | Awaiting a native run. |
| Linux x86-64, glibc | Awaiting a native run. |
