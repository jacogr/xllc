<!--
Copyright (c) 2026, 2027 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Stage 1 bootstrap contract

The [catalogue reference](../bindings.md#installation-and-lookup) describes module resolution in both stages.

The Python translator has one customer, the controlled source of the native Stage 2 compiler. Translate valid bootstrap programs correctly. The [language specification](../language.md) describes the user-facing compiler. Python need not diagnose every violation of that specification or generalize beyond this subset.

On macOS and Linux with glibc, use `stage-2/xllc.xlls`. Its [guarded includes](../inputs.md#host-guards) use the native OS, architecture and pointer width. Python normalizes `arm64` to `aarch64` and supports no target override.

```sh
make build/version.txt
python3 stage-1/xllc.py build stage-2/xllc.xlls -I "${BINDINGS_DIR:-vendor/xllc-bindings/bindings/libc}" -I "lib=${LIB_DIR:-vendor/xllc-lib/lib}" -I "llvm=${LLVM_BINDINGS_DIR:-vendor/xllc-bindings/bindings/llvm}" -o build/a.bc --depfile build/a.d
```

`build` is the only command. Read one root and its dependencies as one module, expand it in memory and send the expanded IR to Clang on stdin. The bootstrap requests native O0 bitcode with LLVM passes disabled. It rejects active authored target triples and data layouts before compilation so Clang cannot silently replace them. Raw expansion preserves these directives. Propagate tool failures. A short error with a source location when available is sufficient for translation failures. Do not recover from malformed input. Reject unsupported computational constructs. The G11 contract below applies to ordinary deferred calls in controlled compiler sources.

Select one executable with `CLANG`, then `LLVM_BIN/clang`, then `clang` on `PATH`. The [toolchain requirements](../tooling.md#clang-ir-verification) apply to the actual compilation. Successful builds are quiet. Failed compilations retain Clang’s stderr, including the frontend banner and any SDK warnings. A direct `-o -` streams the validated bitcode to stdout. File builds stage the complete product beside its destination. With `--depfile`, use a file destination and publish the rule before the bitcode, restoring the prior rule if the final rename fails.

Python resolves literal `&embed` paths relative to their containing file during the include walk and records each dependency. Both `&embed "file"` and `&embed s"file"` use slice literals with the exact byte count, including embedded zeros. For [build metadata](../tooling.md#compiler-version), `&embed z"file"` retains the zero-terminated pointer form. Byte queries remain native features.

Both stages support [concrete labelled aggregate aliases](../../tests/suite/generics/labelled/use.xlls) and [generic aggregate aliases](../../tests/suite/generics/inline/nested.xlls) at module scope. A template may mention an inline variable until application supplies its fixed layout. The bootstrap uses the alias’s field ordinals for SSA and storage paths and emits the literal LLVM type. Keep a single declaration of each function in bootstrap inputs. The native compiler also checks compatible repeated declarations and enforces readonly access.

In aggregate initializers, mark closed managed types explicitly with `&typeof(%Alias)` or `&typeof(%Span(i8))`. Python substitutes their LLVM representation and preserves unmarked LLVM function types. Only the native compiler discovers value types from function-local inputs. See the [constant inventory](../../tests/suite/assets/table.xlls).

The [G track](implementation.md#extension-plan-for-review) starts with recursive types and generic layouts. G4 and G6 reviews retained the pilots. The [G9 decision](https://github.com/jacogr/xllc/issues/107#issuecomment-7891971349) retains G1–G9. [F0](../inputs.md#host-guards) adds only OS-guarded includes for the shared compiler root. The [optional Make depfile](../inputs.md#reports-and-make) reuses the Python include walk and adds no language features. Keep B1–B11 as the baseline for live sources until each [adoption gate](native-plan.md#compiler-adoption-r) passes. Python may keep its own scratch storage until exit.

## Controlled imports

Python accepts quoted file imports with explicit selections or empty braces. For example, `&import "lexer.xlls" { %Token, &Token::Identifier, @token.read }` and `&import "helpers.xlls" {}` both compose the entire file. For quoted files the bootstrap checks the list syntax and discards the selections. Composition uses one depth-first walk, canonical visited set and dependency list for includes and imports. A repeated request or cycle emits no second copy.

When composing distinct files, Python emits one definition for matching public `%FILE = type opaque` declarations. It tracks the declaring file across include boundaries so a duplicate in the same file still fails. Concrete layouts remain subject to LLVM validation. The bootstrap does not check handle assignments or enforce native module visibility.

Python `build` accepts the same [module roots](../bindings.md#logical-binding-keys) as native commands. Use `-I DIR` or `-I name=DIR` for existing directories, including empty ones. Angled imports require explicit braces. `&import <sys/wait.h> { @waitpid }` looks for `sys/wait.h.xlls` in every unnamed root. `&include <lib:types>` uses only `types.xlls` under `lib`. Quoted paths remain relative to their containing file.

A compilation caches successful angled lookups and composes each canonical source once. See [Make dependencies](../inputs.md#reports-and-make) for alias and missing-directory tracking.

A module-level `@logical = &alias @physical` maps `@logical` tokens in the defining source, its includers and files explicitly selecting that spelling to `@physical`. Both spellings remain available. Native checking validates public visibility and the target identity. This includes earlier uses, raw LLVM calls, global addresses and function pointers. The declaration keeps its physical spelling. Siblings have independent selections. See the [import fixtures](../../tests/suite/modules/imports).

The translator consumes one leading `private` or `internal` on managed `&struct`, `&alias`, `&const` and `&enum` declarations. Native LLVM linkage stays intact. Visibility enforcement, namespace lookup, declaration activation, ABI coalescing and traits remain outside this subset. Keep compiler sources within the [shared subset](modules.md#bootstrap-and-boundaries).

## G10 fallible results

Retain [G10](https://github.com/jacogr/xllc/issues/108). The [R5 comparison](https://github.com/jacogr/xllc/issues/201#issuecomment-7907078962) retained both existing scanner paths. Preserve successful EOF, ordinary false and failure as distinct cases.

For concrete `!R`, including aggregates, return an `i1` status and pass a hidden output pointer first. For `!void`, return only the status. Lower `&ret` as success and `&ret(failure)` as failure. A false payload of `!i1` still reports success.

Allow `&try` on a complete managed right-hand side, including inferred bindings and SSA destinations, and in `&ret &try`. Evaluate the call once into private storage and publish only on success. Keep the temporary even for a direct return. [P3](https://github.com/jacogr/xllc/issues/195) demonstrated that a callee can write before failing. Preserve ordinary boolean propagation and negation.

Leave optional results, conditional bindings, nested value propagation, erased generic payloads and ownership outside G10.

## Bootstrap, intermediate and final

Every clean build starts from checked-in source, Python and the LLVM and host toolchain. Never require a previous XLLC binary, including after self-hosting. The default build links three executables from the same native source. Python produces the bitcode for A (`build/stage-1/xllc`). A builds B (`build/stage-2/xllc`), then B builds the distributable `build/xllc`. All three translations use the same explicit `-I "$BINDINGS_DIR" -I "lib=$LIB_DIR" -I "llvm=$LLVM_BINDINGS_DIR"` roots. Run `make verify` after the build to compare the bitcode emitted by A and B. Use `make test TEST=selfhost` for [native reproduction](../tooling.md#native-expansion-reproduction) to compare direct Clang output with stage-2 bitcode.

The bootstrap must preserve the code that generates full native semantics in A and B. Keep compiler sources within the supported subset. Transfers on success require native checking and expansion.

## Read-only inputs

Python lowers [`&ref(out) T ~out`](../language.md#output-parameters) parameters like `&ref T ~out`. The native compiler checks output contracts.

Python lowers `&const T ~value` parameters and local borrows such as `&const ~item = ~array[0]` and `&const ~byte: i8 = %address` through the same address path as `&ref`. Both modes support automatic borrowing and receiver calls. A [consuming parameter](#ms4a-local-cleanup) can take writable caller storage with `&owned &ref`. Neither borrow can receive a [move or owning result](ms5.md).

An opaque `ptr(&const)` needs an explicit type for a local borrow. A typed `ptr(&const T)` retains its element for inference. Python erases the permission at each pointer layer while retaining the depth, array extents and resolved types. In the [shared fixture](../../tests/suite/lifetime/borrowing/bootstrap/views.xlls), a borrow of a pointer slot follows its replacement while a borrow of the original pointee keeps the earlier address. The generic function returns a typed pointer because returning an erased `T` directly remains unsupported.

Python accepts `<T: &const>` and qualified type arguments in managed applications and explicit calls. In the [byte view fixture](../../tests/suite/generics/views/bytes.xlls), `%Bytes = &alias %Slice(&const i8)` resolves methods on `%Slice`. Forwarding `@slice.from<&const U>` passes the incoming size and alignment of `U`. The qualifier adds no ABI operand. Python assumes the native [view rules](../language.md#types-fields-and-indexing) have been checked. Trait bounds remain outside this subset.

### Optional results

For a non-owning `?T` with a fixed LLVM layout, use the same private output slot and `i1` status as for `!T`. A present zero or false selects success cleanup. Both `&ret(none)` and absence propagated by `&try` select failure cleanup and leave the caller’s destination untouched. A boolean guard or fallible call cannot propagate absence.

Bind a present payload with `&if`, `&else &if` or `&while`. Each test evaluates the call once. Only the present arm reads its slot. The [cursor example](../../tests/suite/lifetime/results/presence.xlls) checks cleanup across iterations. The [library example](../../tests/suite/lifetime/results/views.xlls) propagates absence from a slice header and an element pointer. Run both stages with `make test TEST=lifetime/results`.

Use the native compiler to check [shallow access](ownership.md#access-through-a-binding). A protected record can still contain a writable pointer. The bootstrap assumes valid uses and adds no lifetime checks, ownership, LLVM `readonly` or `noalias` attributes. Module-level `&const` still declares a literal.

## G11 ordinary lexical cleanup

The [Python bootstrap](https://github.com/jacogr/xllc/issues/109) emits ordinary [deferred calls](../language.md#lexical-cleanup) into A, including multiline direct and receiver calls. Arguments are evaluated on exit. The [R7 pilot](r7-pilot.md) retained this form in `@edits.incoming` only.

- Save the call and its binding identities when execution reaches the directive. Evaluate the receiver and arguments on exit. A saved SSA value retains its earlier value while a mutable read observes the latest value.
- Use cleanup marks alongside existing lexical scopes. Emit reached calls once, in reverse order, before releasing the corresponding storage. Normal fallthrough leaves only that scope. Lower `&scope { … }` directly in the current block with a fresh cleanup mark and no loop targets. The [scope trace](../../tests/suite/lifetime/scope/trace.xlls) exercises both loop exits through this mark. Each iteration starts fresh. Break and continue unwind through the nearest loop body.
- Materialize the return value before cleanup. Successful results retain the captured value. On `&ret(failure)` or failed `&try`, unwind all active scopes without publishing a payload. Emitting a failure edge must leave the continuing path's registrations intact.
- Use structured exits in controlled sources and reject obvious bypasses. Leave comprehensive native edge validation to Stage 2. Keep G10's supported status forms. Do not introduce deferred blocks, propagation inside cleanup, permission analysis or ownership flags for ordinary defers.

Compare observable call order and argument values for Python-built and native-built fixtures. Exercise normal, early and failed exits and repeated iterations. Verify clean reproduction as well, since matching A and B output alone cannot prove that cleanup ran inside A. Keep essential I/O, process handling and state restoration explicit during the pilot.

## MS4a local cleanup

The bootstrap supports [SSA owners](../language.md#local-ssa-owners) only for [guarded external handles](#external-failure-sentinels). Use native compilation for consuming register parameters and ordinary register adoption. In shared code, explicit adoption uses a concrete type and a zero initializer, for example `&owned ~fd: i32 = zeroinitializer`. After manual cleanup or publication, `&disown ~fd` emits nothing and `&disown ~fd = -1` translates the requested store. Use native checking for availability, pending uses and failure paths. Write `&defer @finish(~name)` after initialization to run the consumer in reverse order with other reached defers, or call it directly. Ordinary storage of the same type stays unowned. In shared sources, call the function by its declared function name. Python looks up receiver calls by convention.

The [trace fixture](../../tests/suite/lifetime/bootstrap/trace.xlls) compares both stages with `make test TEST=lifetime/bootstrap`.

## MS5a local moves

Move a whole concrete owner into a fresh mutable local. An annotation must resolve to the source type, including through an alias. The destination takes responsibility for the value.

```llvm
&owned ~first: %Cell = zeroinitializer
~second = &move ~first
~last: %Cell = &move ~second
&defer @release(~last)
```

Python tracks lexical names and emits the load and store for a move. Neither stage generates an activity bit or an implicit destructor. The [move trace](../../tests/suite/lifetime/bootstrap/moves.xlls) uses a meaningful zero value to detect extra destruction.

Use native checking for pending borrows, use after move and control-flow joins. Python assumes valid paths. It rejects borrowed sources, partial moves and existing destinations. Keep reactivation, conditional transfers, generic consumers, and trait lookup outside this subset.

A concrete `&owned T ~value` parameter uses the ordinary by-value ABI. Use `&owned &ref T ~value` to operate directly on writable caller storage. Both kinds bind an owner for `&disown`, forwarding and reset. A foreign declaration can leave the parameter unnamed. Pass the whole local directly or assert ownership with `&move ~value`. A deferred consumer evaluates its argument at exit. Run `make test TEST=lifetime/consuming/trace` to compare both stages on the [same program](../../tests/suite/lifetime/consuming/trace.xlls).

## Reference invalidation

The bootstrap checks the [reference effect](../language.md#reference-invalidation)
and erases it before lowering the ordinary writable pointer. Run
`make test TEST=lifetime/invalidation/abi` to compare pointer signatures,
guard outcomes and deferred execution in both stages.

## External failure sentinels

The bootstrap erases [borrowed source lists](../language.md#borrowed-results)
after checking fixed parameter names, embedded field paths and an optional
terminal `[]` on a pointer. Use `make test TEST=lifetime/borrow-projections/signature`
to compare the erased call in both stages. Use native inspection to follow
backing dependencies through the function body. A borrowed external sentinel still
requires the direct call and presence comparison. Its successful SSA binding
needs no release. Run `make test TEST=lifetime/borrowed/abi` to exercise both
edges against the same physical provider in both compilers.

The bootstrap reads fixed external [failure sentinels](../language.md#external-failure-sentinels) from selected binding catalogues. Use a fresh mutable binding such as `~fd = &try @acquire(%n)` in an unowned `i1` or non-owning optional function. Python emits the original call and a single comparison. Rejection runs failure cleanup before returning false. Only success initializes the slot. Compare both stages with `make test TEST=lifetime/sentinels/bootstrap`.

For local handling, `&if %stream = @fopen(%path, %mode)` binds the direct result on success. Use a consuming call such as `@fclose(%stream)` there, directly or deferred. After publishing an allocation into caller storage, `&disown %data` ends the obligation without a reset. The native compiler checks ownership and provisional transfers. Use native compilation for typed rejection. See [heap publication](../../vendor/xllc-lib/lib/memory/heap.xlls) and run `make test TEST=library/acquisition`.

## MS5b concrete owning results

A non-generic producer can declare `&owned %Cell` or `&owned !%Cell` for a supported concrete result type. Return a matching whole owner with `&ret &move ~item`. This captures the value before older defers run. A direct result uses the ordinary by-value ABI. A fallible producer writes its hidden output only on success. Use `&defer(failure) @release(~item)` to destroy a partial result on rejection.

```llvm
; Schedule each release after successful acquisition.
~first: %Cell = @one(4)
&defer @release(~first)
&owned ~second: %Alias = &try @two(%ready)
&defer @release(~second)
~third = &try @two(true)
&defer @release(~third)
```

The resolved result signature establishes ownership. A fresh mutable binding may infer the type or name a matching type. An explicit `&owned` marker on the binding is redundant. A failed `&try` leaves the destination unregistered. The caller destroys earlier acquisitions on that path.

An ordinary result stays ordinary even if it has the same type. Python rejects explicit adoption of ordinary calls, discarded or nested owning results, owning optional results and generic owning producers. Use the [result trace](../../tests/suite/lifetime/bootstrap/results.xlls) to compare both stages with `make test TEST=lifetime/bootstrap/result`. See the [scanner pilot and isolated fallible fixture](ms5.md).

## Conditional cleanup

The controlled Python subset accepts `&defer(success)` and `&defer(failure)` in `i1`, `!void` and fixed-layout `!R` or `?R` functions. Filter the same stack as ordinary defers. Fallthrough, break and continue select success in the scopes they leave. A failed guard, propagated rejection, `&ret(failure)` or `&ret(none)` selects failure. A plain boolean return selects by its saved bit. A successful `!i1` or present `?i1` always selects success.

For a managed call in a boolean, fallible or optional return, a complete argument such as `&try @read()` can reject before the enclosing call. Keep these calls concrete and use the marker on the whole argument. General nested propagation in assignments or arbitrary LLVM expressions and ownership of nested calls remain outside this subset. Use native checking for full diagnostics, including calls skipped on every exit.

Run `make test TEST=lifetime/cleanup/outcome-trace` to compare the observable output of [the controlled fixture](../../tests/suite/lifetime/cleanup/conditional_defer.xlls) built by Python and the native driver.

## Trailing field assignments

Use [relative writes](../language.md#trailing-field-assignments) on an
explicitly typed mutable local. The Python translator scans the last
balanced group of the logical statement. It keeps LLVM aggregate types
and initializers intact. A comma in an instruction stays in the operand
unless it starts the next field assignment or ends the list.

The declaration finishes before the first destination is resolved.
Each store finishes before the next index or operand runs. Use ordinary
bootstrap field and index paths and supported right-hand sides. For
propagation, use a complete `&try` call with a supported result such as
a fixed-layout optional slice. Nested propagation in arbitrary expressions
and native access, borrow and initialization diagnostics remain outside
the bootstrap subset.

Run `make test TEST=language/assignment-blocks` for the shared
[block](../../tests/suite/language/assignment-blocks/block.xlls) and
[handwritten](../../tests/suite/language/assignment-blocks/long.xlls)
examples. They check index order, both early exits and selected cleanup.

## Keep the implementation small

- Start with one `stage-1/xllc.py` using only the Python standard library. Use ordinary dictionaries, string or byte slices and integer offsets. No framework, package hierarchy, full token stream or instruction AST.
- Expand [`&include`](../language.md#source-inclusion) and [brace imports](#controlled-imports) into a single byte buffer before indexing. Resolve paths with `Path.resolve()` and mark each before recursion. Report unreadable files directly. Leave include-chain tracking to Stage 2.
- After inclusion, collect module-level [constants and enums](../language.md#compile-time-constants) into one literal table. Remove their declarations while retaining line breaks. Substitute whole tokens at all depths before ordinary indexing. Shield comments and quoted text. Reuse the character decoder. Keep diagnostics short and avoid changes to individual instruction handlers.
- Index declarations in source order. Retain half-open source, header and body spans so pass 2 can reuse parsed interfaces, copy raw gaps and expand bodies. Ignore braces inside comments and quotes. See [scanner and passes](architecture.md#shared-scanner).
- Keep type text and the few operations required for erasure, element access and field lookup. The call table can keep lowered argument types and the source return annotation. Retain parameter modes in the definition for entry bindings. Skip general type equality, pointer compatibility checking and instruction result inference.
- Preserve the difference between an SSA value and a storage address. Resolve the destination, materialize the RHS once, then store. Reuse this machinery for calls, arguments, returns and conditions.
- Buffer the module in memory. Give the current function separate header, allocation, parameter initialization and body sections. Append literal globals in encounter order. Emit correct unoptimized IR. Leave optimization and linking to external tools.
- Follow the [code comment requirements](architecture.md#code-comments) even in the minimal translator.

## Source conventions

| Area | Bootstrap source can rely on |
|---|---|
| Structure | One UTF-8 `.xlls` root with module-level includes and explicit file or header imports, balanced logical statements and predictable headers. Use managed multiline lists and trailing commas according to the spec |
| Types and signatures | Named `&struct` fields, annotated pointers, fixed arrays, SSA and mutable parameters, `&ref`, `&ref(out)` and [`&const`](#read-only-inputs) |
| Storage | Explicit declarations, assignments, snapshots, `&addr(path)`, indexing, dereferencing and member access. Use `~obj/field` for storage and `%obj/field` for typed SSA values. Use checked pointer snapshots and explicit `ptr(T)` operands for pointer values. Give native instruction results an explicit annotation when needed. Use `[]` before selecting a pointee field |
| Computation | Ordinary value-producing LLVM instructions, extended operands and nested materialization. No need for arithmetic opcode tables |
| Control flow | Lexical `&scope` bodies, structured arms and loops, negation, break, continue, [`&try`](../language.md#boolean-propagation) in `i1` functions, `&ret`, native `ret` and `unreachable`. Avoid hand-written branches, phi nodes, switches or exceptional control flow mixed with generated blocks |
| Literals | Compile-time constants (`&Size.Max`) and untyped enum members (`&Type::Pointer`), byte characters, zero-terminated strings, slices and `&sizeof` on supported fixed-size types |
| Calls | Known fixed-arity direct signatures with ordinary calling convention. Preserve explicit `zeroext` and `signext` on ordinary `i1`, `i8` and `i16` parameters and returns. Borrow storage for reference arguments and local references. Pass existing address values directly. Use ordinary LLVM for other calls outside shorthand |

Reserve `%xllc.` for generated locals, `xllc.` for generated labels and `@.xllc.` for generated globals in bootstrap input, including equivalent quoted names. Use deterministic per-function counters for locals and labels and a module counter for literals. Name every generated result, even a discarded non-void call. Python need not search arbitrary user IR for name collisions.

## Where the obligations differ

| Responsibility | Stage 1 Python | Stage 2 native |
|---|---|---|
| Valid bootstrap input | Deterministic translation under the controlled contract | Same observable behaviour on the shared subset |
| Annotations and scopes | Track information needed to lower valid source | Enforce known compatibility, visibility and duplicate rules |
| Unknown fields and unusable calls | Fail when expansion cannot proceed | Explain the error, declaration and correction |
| Raw LLVM | Preserve supported source patterns | Preserve ordinary input, protect native contexts and handle collisions |
| Diagnostics | Fail fast, preserve Clang diagnostics | Actionable source context from the first milestone, recovery where practical |
| Interface | Build only | [Native commands and diagnostics](../tooling.md#stage-2) |

For example, Python may lower two incompatible pointer annotations to `ptr` on invalid input. The native compiler must reject a known mismatch in an ordinary assignment. Use an explicit pointer interpretation when a local reference needs a different pointee type.

## Evidence of completion

1. Build the small valid fixtures and execute the relevant programs without optimization. Check driver failures without requiring a Python negative-language suite.
2. Use Python to produce the first native executable A. Run A to produce B. Both commands take `-I "$BINDINGS_DIR" -I "lib=$LIB_DIR" -I "llvm=$LLVM_BINDINGS_DIR"`. Make uses the [three source roots](../tooling.md#source-bootstrap) and passes `--no-config` to native translations.
3. Build the shipping executable with B using the same explicit bindings. Compare stage-2 and final bitcode with `make verify`. Compare expanded text across native generations with the same binding provider. Python can differ in instruction sequence and naming.

See [the build sequence](README.md#bootstrap-contract) and [original milestones](implementation.md#stage-1--python-bootstrap).

## Built-in coverage

Of the 31 [built-in operations](../builtins.md), the bootstrap recognizes
27 in a limited set of contexts. The four additional native operations are
`&macro`, `&trait`, `&impl` and `&countof`. Recognition can mean skipping
a balanced test body or erasing an annotation. Check the relevant subset
above before using a form in compiler sources.

## Consistency checks for changes

- Use lowercase for built-ins and an uppercase initial for constants and enum members. A single import can select both a macro and a constant. For example, `&Run()` invokes a macro as a statement and `&Run` supplies a constant as an operand. Check both the declaration and use sites before adding a spelling.
- Prefer an operand in parentheses for a query or explicit conversion to LLVM text. Keep statements readable as a keyword followed by their arguments. In `&defer(failure) @close(%fd)` the parentheses filter the exit, and the following call supplies the action.
- Check whether a change needs a new word at all. Locals use `~n: i32 = 0`, assignment uses `~n = 1`, calls use `@f()` and fields use `%pair/left`. None requires a directive.
- When changing a form, update its row, stage coverage and matching language section. Check the [bootstrap subset](#built-in-coverage) and a native example. Keep retired spellings such as `&in`, `&unpack`, `&link` and `&~x` out of the active count.
