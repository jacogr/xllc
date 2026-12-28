<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Native compile flags and statement selection

This is the stage-2 implementation plan. See [source selection](../inputs.md#host-guards)
for the shipped syntax. The Python bootstrap keeps its existing guards. Keep
the compiler's own sources within that bootstrap subset.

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

- Accept repeatable `-Dname` and `--define=name`. Use case-sensitive names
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

At module level, retain braced groups and guarded inline includes.
Within functions and selected test bodies, allow braced groups of complete
statements. Start the guard at a statement boundary and put its opening
brace on the same line. Reject split instructions, trailing tokens and
attached `&else` arms. Imports and includes remain module-level constructs.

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

Reuse the structural scanner and one predicate evaluator. Select body
guards before the loader visits embedded paths and before pass 1 gathers
body facts. Preserve test filtering and module-level selection. Keep the
emitter unaware of guards.

Prefer a working copy on the first body guard that needs masking. In the
selected source view, replace disabled regions and enabled guard wrappers
with spaces, retaining every CR and LF and the exact byte count. Preserve
token separation. Keep ordinary sources on the existing borrowed path.
Retain original input bytes for diagnostics, hashes and embedding, including
when a file serves as both source and data. Release working copies with the
source inventory, including on errors.

## Delivery and review

Merge each step after review. Update command help and the user references
as the corresponding behavior ships.

| Step | Depends on | Review focus |
| --- | --- | --- |
| [CFG1](https://github.com/jacogr/xllc/issues/1237) | Existing native driver | Option validation, invocation lifetime, ordered reports and child arguments |
| [CFG2](https://github.com/jacogr/xllc/issues/1238) | CFG1 | Shared predicates, module blocks, inline includes and conditional dependencies |
| [CFG3](https://github.com/jacogr/xllc/issues/1239) | CFG2 | Body selection, original spans, ownership, nested control flow and inactive input handling |
| [CFG4](https://github.com/jacogr/xllc/issues/1240) | CFG3 | Cross-command fixture coverage, IR equivalence, dependency and inspection parity, normal-build cost |

Use declarative fixtures. Compare the selected function with handwritten
IR for the same statements. Include negative controls for malformed guards
and structural errors, plus an inactive missing asset and an unchanged
native input. At the final review, run the full suite, verify the bootstrap
fixpoint and compare compiler bitcode and build statistics at a fixed version.
