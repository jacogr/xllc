<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Commands, diagnostics and build workflow

## Stage 1

The [Python bootstrap](bootstrap.md) has **one command**.

```sh
python3 bootstrap/xllc.py build src/xllc.xlls -o build/xllc.bc
```

Expand one root and its included sources into a single module and assemble it with `llvm-as`. Success produces verified bitcode. Return a nonzero status on detected translation, tool or I/O failure and preserve the assembler's error output. Stage 1 exposes no text output mode, validation command, inspection API, test discovery, optimizer or linker. Make owns the native build.

## Stage 2

The native compiler keeps the same bitcode build contract. The following commands are the initial user and agent interface.

| Invocation | Contract |
|---|---|
| `xllc build input.xlls -o build/output.bc` | Expand and assemble verified bitcode |
| `xllc check input.xlls` | Expand and verify through LLVM, silent on success, no persistent output |
| `xllc expand input.xlls` | Write readable LLVM IR to stdout without requiring LLVM tools. Support `-o build/output.ll` |
| `xllc inspect input.xlls` | List constants, enums, types, fields, source globals, functions and external declarations from the declaration scan |
| `xllc check input.xlls --json` | Emit a machine-readable diagnostic report and retain the normal exit status |
| `xllc inspect input.xlls --json` | Emit the declaration inventory with source locations |

Provide `--help` and `--version` on the native driver. Keep stdout suitable for pipelines, send human diagnostics to stderr and return zero only on success. A JSON command writes one JSON document to stdout without progress messages. Preserve source order. I13 documents the inspection JSON schema. Use the same [diagnostic codes](#diagnostic-codes) in both formats.

Inspection reads the same interface table used by calls. Include constant and enum member names, values and locations in both formats. Retain original type annotations, field order, parameter names and modes, return types and declaration locations. Distinguish declarations from definitions. Report effective LLVM function linkage in text and JSON, including default `external` when omitted. Preserve source order and include `private` helpers. For source globals, show the original name and location plus the storage kind, linkage and declaration status when known. Omit initializers and generated backing globals. A well-delimited body containing an invalid expression should not prevent inspection. Report structural or header errors that prevent collecting interfaces. Inspection does not certify that the module builds.

## Diagnostics

Stage 1 needs only a short explanation with a source location when available, with fail-fast behaviour. Avoid implementing the native diagnostic renderer in Python.

Stage 2 must make the first reported error actionable **from the first native milestone**. Record source spans for declarations, fields, parameters, delimiter openers, arguments and individual path accesses. Keep diagnostic creation separate from text and JSON rendering.

- Identify the file, line, column and smallest useful span. Render the relevant source with a caret or underline.
- Explain the failed rule and show expected and actual types, arity or tokens when known. Point back to the relevant declaration or opening delimiter.
- Give a concrete correction when supported by the evidence. List available fields or missing parameters where helpful. Do not recommend an unchecked reinterpretation just to silence an error.
- Recover at reliable statement or block boundaries where practical. Suppress errors caused by an earlier invalid construct.
- Test diagnostic content and locations alongside functionality. Preserve origin spans so include chains and downstream LLVM diagnostics can be mapped to source. Until accurate remapping exists, label LLVM locations as generated IR.

For example, given `~node: ptr(%Node)` and a known field `slot`, the missing dereference should be apparent without opening the compiler source.

```text
lookup.xlls:12:12: error[missing_dereference]: member access requires struct storage
  12 | %id = ~node.slot
     |            ^^^^^
note: '~node' has type 'ptr(%Node)' (declared at lookup.xlls:8:1)
help: dereference the pointer first with '~node[].slot'
```

### Diagnostic codes

Starting in [I12a](https://github.com/jacogr/xllc/issues/78), give every native primary diagnostic a stable, nonempty lower snake_case identifier. Render `error[duplicate_field]: ...` in text and `"code": "duplicate_field"` in JSON. Unlocated failures follow the same rule. Attached notes and help belong to their parent.

Choose a code by the failed rule and likely correction. Reuse `missing_return_type` across equivalent sites. Distinguish `unknown_field` from `missing_dereference`. Keep names independent of wording, severity, command, source values and internal phase. Once published, preserve each code’s meaning and never recycle it. Consumers should accept unfamiliar codes and use the message, severity and available location.

Store `code: %Str` as a borrowed static literal in `%Diagnostic`. Require it in `@diagnostics.error` and direct record construction. Avoid numeric translation tables. Check representative codes alongside actionable text, locations and exit status. I13 validates the spelling of returned codes and parity across renderers.

The following examples identify existing conditions. The source location, attached notes and help remain part of the same diagnostic.

| Code | Condition | Optional facts |
|---|---|---|
| `duplicate_field` | A managed type repeats a field name | `field` (string), `first_ordinal` (zero-based integer) |
| `missing_return_type` | A function header omits its result type | |
| `unreadable_source` | The root or an included file cannot be read | `path` (attempted path string) |
| `unknown_named_type` | A source annotation refers to an undeclared type | |

An unreadable root has no source span. Its message starts with `xllc: error[unreadable_source]:`. Usage errors exit with status 2. Source errors exit with status 1.

## Structured diagnostic data

I12a adds optional facts to primary diagnostics. I13 serializes them in a `data` object, using `{}` when there are none. Each key is a unique lower snake_case identifier within that diagnostic. Strings and signed 64-bit integers become JSON strings and numbers. E8 adds ordered arrays of strings. Keep each key’s meaning and value type stable for a given code. Consumers must tolerate missing and unfamiliar keys.

Store up to eight facts. On duplicate keys or overflow, keep the first values, preserve the original diagnostic and emit `data_truncated: true` alongside `data`. Omit the flag otherwise. A list counts as one fact regardless of length. For example, E8 can report `unknown_field` with `type`, `field` and `available` in declaration order. Preserve human guidance even when facts are present.

Producers supply typed values. The shared diagnostic renderer for `inspect` and `check` escapes and formats them by value kind without dispatching on diagnostic codes. See [fact storage](architecture.md#diagnostic-facts).

## Keep Make small

Use one Makefile, the Python standard library, a matched LLVM toolchain and a native linker driver such as `clang`. Let `LLVM_BIN` select the tool directory, for example `make test LLVM_BIN=/opt/homebrew/opt/llvm@22/bin`. Keep output under `build/`. No automatic installs, package manager or second build system.

| Target | Responsibility |
|---|---|
| `make` | Build native A from the Stage 2 source through Python `build` and link the bitcode |
| `make check` | Validate compiler source without native linking. With Python, build bitcode under `build/`. With an explicitly selected native compiler use its `check` command |
| `make test` | Run the applicable fixtures for the selected compiler. Use `TEST=buffer` for a subset and `COMPILER=build/xllc` to select the native compiler |
| `make bootstrap` | Rebuild with the native compiler and verify the [self-hosting comparison](implementation.md#stage-2--native-compiler) |
| `make clean` | Remove generated artifacts under `build/` |

These are planned targets. Bring up `make test` with the first Python build path. Native targets depend on the existence of the Stage 2 source. Keep `make check` and the compiler CLI distinct. No Python `check` subcommand is needed.

Pass only the root to `build`. When native sources arrive, make the bitcode depend on the translator and all compiler source files, including included `.ll` files. A conservative rebuild is sufficient without dependency-file generation.

## Shared tests

One dependency-free `tests/run.py` invokes the selected compiler's `build` command. Use a small set of ordinary `.xlls` modules. Keep include-only helpers outside fixture discovery. No language-level `&test` or `&assert` is required.

| Directory | Expected result |
|---|---|
| `tests/pass/` | Successful assembly, with focused structural checks only where useful |
| `tests/fail/` | Stage 2 only. Require a nonzero exit, relevant source location, clear reason and actionable guidance |
| `tests/run/` | Execute bitcode with `lli` and check the expected exit status or output |

Share valid bootstrap programs and execution checks. Test basic driver and assembler failure propagation separately. Do not require Python to validate arbitrary native LLVM mixtures or reject every invalid XLLC input. Stage 2 owns broader compatibility and negative cases. Follow the [comment requirements](architecture.md#code-comments) in the runner and fixtures.

Routine tests cover the contract and observed regressions. Use selected disassembly, optimization and cross-version checks when they address a specific risk. Keep the self-hosting comparison separate. Avoid snapshots of unrelated formatting or incidental temporary names.
