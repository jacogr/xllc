---
# Copyright (c) 2026, 2027 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0
name: xllc
description: Write, inspect, debug or review XLLC (.xlls) programs, add XLLC extensions to handwritten LLVM IR, and trace generated IR with the xllc CLI. Use for XLLC applications and libraries, including bindings and explicit memory management.
---

# Working in XLLC

Use the project's compiler and build flags. Check `xllc --version` before adapting examples from a different revision. A source checkout builds `build/xllc` with `make build`. For toolchain prerequisites or a verified binary, see the [project README](https://github.com/jacogr/xllc#build-from-source).

For the compiler itself, `stage-1/xllc.py` bootstraps the native implementation in `stage-2/`. Run `build/xllc inspect stage-2/xllc.xlls --usage` from the checkout. The executables under `build/stage-1/` and `build/stage-2/` are successive native builds.

## Start with the program root

Put the command first. Keep each option and value together, then arrange the source and option groups in any order. Long value options accept `--name=value` and `--name value`. Use one `--json` anywhere after `inspect`, `check` or `test`. A path or filter consumes the next word even if it looks like a switch.

Use the root passed to the build, even when editing an included file. Repeat its `-I` and `--target` options on every source command so bindings and conditional declarations agree.

- Find the declaration and its local context with `xllc inspect main.xlls --symbol @sum --json`. For a function, check parameters, locals, outgoing calls and cleanup paths.
- To distinguish repeated shorthand calls in `symbol.calls`, slice the source bytes with each half-open `argument_ranges` pair. A dotted receiver has its own `receiver_range`. An empty list means no written arguments. A missing list means the operands were not split.
- Before changing a signature, run `xllc inspect main.xlls --refs @sum --json`. Check same-file uses and function addresses as well as direct calls. For an alias such as `api::@sum`, check each reference’s `spelling` because all aliases share a target. Search text for unresolved uses, other roots and native IR outside the reported references.
- For native `&cfg(feature = "__AVX2__")`, repeat the build target and machine options during inspection. Source commands populate `.xllc-cache/features/` in the working directory. Clear it after replacing Clang in place or moving a native build between CPUs.
- To audit all targets in one pass, run `xllc inspect main.xlls --refs '*' --json`. Quote the star. Check success, then look up each target in `declarations` by `candidate` and its context by `enclosing` when present. Zero is valid. Keep anonymous rows. Use the target’s numeric `owner` when present to group calls to the same physical symbol. Track `address` separately. Preserve `member`, `kind` and `expansion` when comparing sites at the same range.
- To include tests, run `xllc inspect --json --tests --refs=@sum main.xlls`. Only the root activates its tests and `&cfg(test)` helpers. Follow each `enclosing` index to distinguish tests with matching descriptions.
- For a named global, use `xllc inspect main.xlls --refs @counter --json`. Read the enclosing function or initializer at each reported range to distinguish reads, writes and address uses.
- For visibility problems, run `xllc inspect main.xlls --usage --json`. Trace the provider and import path before adding a declaration. Quote shell arguments containing `&`.
- Treat source ranges as half-open byte offsets into the indicated file. Slice the original bytes before decoding.

## Run library tests

- Use `xllc test path/to/file.xlls` for one library root or `xllc test --json --filter="short read" lib/` for a recursive selection. Supply the same `-I` providers as a normal build. Only the root activates its own test helpers.
- Match descriptions by case-sensitive literal substring. For duplicate descriptions, identify the declaration by `location.path` and `location.range`. Reproduce with that file and the matching substring.
- Parse stdout for `cases`, `summary` and `success`. Keep stderr for diagnostics and program output. Empty selections, incomplete executions and tool failures exit nonzero even with zero failed expectations.
- For a failed case, read `failure.location` and the evaluated operands first. When `failure.helper` is present, trace `failure.forwarding` back to the test. The gap before the last entry contains `forwarding_omitted` callers. In the compiler checkout, `build/xllc test tests/suite/test-helpers/forward.xlls --filter recursive --json` intentionally exits 1 with 130 forwarding sites and 126 omitted.

## Write a small executable

Save as `main.xlls`. This example needs no bindings. It exits with status zero when the sum is 55.

```llvm
; Sum the positive integers through n.
define i32 @sum(i32 %n) {
    ~total: i32 = 0
    ~i: i32 = 1
    ; Include the upper bound.
    &while icmp sle i32 ~i, %n {
        ~total = add i32 ~total, ~i
        ~i = add i32 ~i, 1
    }
    &ret ~total
}

; Return a failing status if the result differs.
define i32 @main() {
    %actual = @sum(10)
    %failed = icmp ne i32 %actual, 55
    %status = zext i1 %failed to i32
    ret i32 %status
}
```

```sh
xllc check main.xlls --json
xllc build main.xlls -o ./sum-check
./sum-check
```

## Choose the spelling that matches the operation

- Continue a conditional with `} &else &if condition {` on the same line. Use `&else { … }` for the final alternative. A typed failure requires `&else %err { … }` immediately after its success arm.
- Preserve valid LLVM instructions and ABI details. Write `add i32 ~i, 1` for arithmetic and `&(mul i32 %a, %b)` for a nested instruction. A fixed-signature shorthand call such as `@sum(10)` gets its types from the declaration. Write variadic calls in LLVM syntax.
- Keep SSA values in `%name`. Declare mutable storage with `~name: T = value` and update it with `~name = value`. Use `~buf/len` for fields, `~items[~i]` for indexing and `~p[]` for explicit dereference. A dot can be part of a symbol like `@buffer.append`.
- For `missing_element_annotation` on the first brackets of `%p[][0] = i32 42`, use `ptr(ptr(i32)) %p` if the data is a pointer to an i32 pointer. A typed write supplies only the final element type.
- Annotate an opaque pointer with `ptr(T)` when the element matters. Pass matching storage directly to `&ref` or `&const` parameters. Use `&addr(~value)` when the pointer itself is required.
- To diagnose guard selection, compare `settings` in `xllc inspect main.xlls --json` and the build report with matching options. Check `machine.args` and the first origin of each definition. Focused JSON also includes settings. Use `settings.target` for the profile. Read `target.candidate` for named references and `references[].candidate` for wildcard references. The old `declaration` field is gone.
- Native source commands discover roots from the nearest `xllc.jsonc` in the working directory or its parents. The file can also set `defaults` and exact OS-architecture `targets` with ordered definition, optimization and machine arguments. CLI machine arguments replace the whole configured machine group. Use `--no-config` to isolate explicit roots and options. Run `xllc inspect main.xlls --json` and compare `config` and `roots` with the failing import. Each effective root gives its canonical `path`, `name` and `origin` (`cli` or `config`). For a missing name, check `diagnostics[0].data.root`. For ambiguity, compare the paths with every empty-name entry.
- Select dependencies explicitly with `&import "math.xlls" { @sum }`. For `&import <stdio.h> { @printf }`, supply the external [libc bindings](https://github.com/jacogr/xllc-bindings) with `-I "$BINDINGS_DIR"`. Use `xllc inspect main.xlls --no-config -I "$BINDINGS_DIR" --json` and follow `provider_source` into `sources` to check `stdio.h.xlls`. Pass `-I lib=helpers` for `<lib:array>` in `helpers/array.xlls`. The compiler checkout supplies libc, lib and LLVM via `xllc.jsonc`. For an isolated native compiler invocation use `--no-config -I "$BINDINGS_DIR" -I "lib=$LIB_DIR" -I "llvm=$LLVM_BINDINGS_DIR"`. Make defaults to `vendor/xllc-bindings/bindings/libc`, `vendor/xllc-lib/lib` and `vendor/xllc-bindings/bindings/llvm`, respectively. Each directory must exist. Derive a provider’s key from its relative filename by removing only the final `.xlls`.
- Check the matching revision's [builtins](https://github.com/jacogr/xllc/blob/master/docs/builtins.md) and [language reference](https://github.com/jacogr/xllc/blob/master/docs/language.md) for unfamiliar syntax. Prefer local docs when the installed compiler predates master.

## Expand a statement macro

Use stage 2 for statement macros. For example, declare `&macro &assign($dst, $value) { $dst = add i32 $value, 0 }` at top level and write `&assign(%copy, %input)` as a statement. Across files select it with `&import "ops.xlls" { &assign }`. Keep names unique across active files. Template helpers use the defining file's imports. Supply caller locals explicitly. Private named SSA and mutable locals are fresh per invocation.

A trailing block supplies the last parameter, as in `&twice() { @tick() }`. Repeated uses repeat side effects. Expansion creates no scope, so check early returns and deferred calls at the invocation. Avoid numeric SSA definitions, labels, local aliases and token pasting. Keep bootstrap sources macro-free.

Use `inspect FILE --json` for declarations and `inspect FILE --symbol @main --json` for the expansion tree. Match call and argument ranges to their own source indices, then check `expand FILE --function @main --mappings --report map.json -o main.ll`. See [statement macros](https://github.com/jacogr/xllc/blob/master/docs/language.md#statement-macros).

## Check lifetimes and results

Use plain `&try` to propagate absence from `?U` to `?T` or to propagate matching failures. For `try_optional` in a native unowned `i1` predicate, write `%queues = &try(success) @state.queues.read(~r, ~cfg)` if absence should run failure cleanup and return `false`. The call runs once and a present `false` binds normally. The reader handles any rollback. Use `&if` for custom handling.

Trace acquisition, failure, transfer and release on each exit. An `&owned` contract tracks responsibility. Write the cleanup call explicitly or schedule it with `&defer`. Register cleanup after successful acquisition and avoid leaving it armed after transfer. Use `&scope` to end a temporary lifetime early. Check the destination contract before passing an owner to a consuming parameter.

For a borrowed view, identify its backing storage. Reacquire the view after growth, replacement or release of that storage if a live source still exists. Use `xllc check main.xlls --report report.json` to examine advisory findings even on success. A clean check does not prove lifetime safety.

## Diagnose the smallest failing case

Use `xllc expand main.xlls --function @sum` to isolate one body when an unrelated body fails. All interfaces must still resolve. The fragment may reference globals and declarations elsewhere. Use `xllc expand main.xlls -o main.ll` for a complete module. Inspect the generated loads, branch targets and cleanup calls around the failing operation, then fix the source. Recheck the root and exercise the changed behavior, including a relevant failure path.
