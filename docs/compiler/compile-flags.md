<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native compile flags and statement selection

Stage 2 selects [module items and statements](../inputs.md#host-guards)
using [command-line definitions](../driver.md#compile-definitions).
The Python bootstrap retains its existing target equality and bare test
guards. The compiler's own sources must stay within that subset.

## Using a flag

Run `xllc build main.xlls -Dtrace --define=stats` to select both features.
Use the same options with `inspect`, `expand`, `check` and `test` to work
with the same program.

```llvm
&cfg(define = "trace") {
    &import "trace.xlls" { @trace.tick }
}

define i32 @step(i32 %pc) {
    &cfg(define = "trace") {
        @trace.tick(%pc)
    }
    &cfg(define = "stats") {
        %next = add i32 %pc, 2
    }
    &cfg(define != "stats") {
        %next = add i32 %pc, 1
    }
    &ret %next
}
```

With neither flag, the compiler never opens `trace.xlls` and sees only
the second definition of `%next`. Both versions return the same SSA name.
The flags select source before either compiler pass.

## Invocation and predicates

- Accept repeatable `-Dname`, `--define=name` and `--define name`. Use case-sensitive names
  matching `[A-Za-z_][A-Za-z0-9_]*` in both the CLI and quoted predicates.
  Reject empty names and assignments such as `-Dtrace=0`. Flags have no
  values, introduce no constants and never reach Clang.
- Share one ordered set across the invocation, including all imports,
  includes, test discovery and selected roots. Report unique names in first
  occurrence order in the `defines` array of `--report` and retained
  `build.json`. A build system must account for flag changes as settings
  even if the selected files stay the same.
- Equality tests membership. An absent name is false. Support `!=` on
  `define`, `os`, `arch`, `pointer_width` and `target`. Validate and
  normalize before negating. An implicit native triple matches no explicit
  target. An unavailable property on an opaque profile remains an error.
- Keep `&cfg(test)` bare and true only in a selected test root. Defining
  `-Dtest` affects only `&cfg(define = "test")`. Nest guards to combine
  conditions. Keep the existing 64-level guard limit.

## Statement boundaries

Module guards accept braced groups and inline includes. Functions and
selected test bodies accept braced groups of complete statements.
Start the guard at a statement boundary and put its opening brace on the
same line. Keep instructions whole. The loader checks statement
separators, enclosing groups and native return continuations. It rejects
trailing tokens and attached `&else` arms. LLVM validates the selected IR.
Imports and includes remain module-level constructs.

An active guard contributes its statements to the enclosing scope. A
guard introduces no labels, branches, lifetime boundary or cleanup.
A guarded `&break` targets the enclosing loop. A guarded `&defer` runs
when the enclosing scope exits. Use `&scope` explicitly for a shorter
lifetime. Existing control flow and ownership rules apply after selection.

Inactive text still needs balanced delimiters and terminated quoted tokens.
Skip nested predicate evaluation, names, types, ownership analysis, literals
and file reads. Keep the existing syntax check for an inactive inline
include. Diagnostics after a skipped region retain their original file,
line, byte column and range.

## Loader design

[The loader](../../stage-2/source/include.xlls) evaluates module and body
predicates with the same parser. Test discovery scans balanced bodies
without loading assets. The selected walk skips inactive text before
visiting embedded paths, collecting references or gathering body facts.
The emitter sees ordinary statements.

[Each source](../../stage-2/source/source.xlls) borrows its input until the
first body guard needs masking. That source then owns one working copy.
The loader replaces inactive regions and active wrappers with spaces,
preserving every CR and LF, byte count and token separation. Diagnostics,
hashes and embedded data use the original bytes. Source destruction frees
the copy on success or failure.

For adjacent guards in one block, the loader checks return continuation
from the end of the last complete guard. Closing the containing block
clears that position. Entering a different group requires its own boundary
check. Nested control and aggregate checks can still revisit earlier text.

## Delivery and review

| Step | Depends on | Review focus |
| --- | --- | --- |
| [CFG1](https://github.com/jacogr/xllc/issues/1237) | Existing native driver | Option validation, invocation lifetime, ordered reports and child arguments |
| [CFG2](https://github.com/jacogr/xllc/issues/1238) | CFG1 | Shared predicates, module blocks, inline includes and conditional dependencies |
| [CFG3](https://github.com/jacogr/xllc/issues/1239) | CFG2 | Body selection, original spans, ownership, nested control flow and inactive input handling |
| [CFG4](https://github.com/jacogr/xllc/issues/1240) | CFG3 | Cross-command fixture coverage, IR equivalence, dependency and inspection parity, normal-build cost |

Run `make test TEST=driver/selection` to compare inspection, execution,
reports and dependencies with definitions enabled and disabled. The cleanup
case compares selected and handwritten modules after LLVM verification and
printing, then executes the selected IR. `make test TEST=driver/body-guards`
covers structural errors, split operands and unguarded byte passthrough.
