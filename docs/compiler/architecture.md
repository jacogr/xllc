<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Bootstrap architecture

The [language specification](../language.md) defines native behaviour. Apply the [bootstrap contract](bootstrap.md) to Python. These are implementation boundaries for the permanent Python bootstrap and the self-hosted native compiler. Keep LLVM as the parser and verifier of the emitted instructions. XLLC needs a scanner, explicit type information and local control-flow bookkeeping. It does not need an expression AST, target layout engine or general instruction result inference.

See [native lowering](native.md) for type matching and ABI decisions, [extension design](extensions.md#type-representation-and-passes) for alternatives and [delivery history](native-plan.md) for adoption gates.

## Code comments

In both Python and XLLC, document **every function and every control-flow branch**, including test helpers. Give each function a comment or Python docstring explaining its purpose and important assumptions. Comment each conditional arm, fallback, loop path and early exit at the decision it explains. Include the reason for the path or the invariant it preserves. For example, explain that naming a discarded result preserves user SSA numbering. Keep comments current when the logic changes.

## Module lifetime

```text
root + included files in expansion order
   │
   ▼
1. Scan top-level declarations ──► source-ordered index, fields and signatures
   │
   ▼
2. Walk retained spans in order ──► rewritten headers, functions, raw text
                                             │
                                        literal globals
                                             │
                                        textual .ll
                                             ├─ Stage 2 expand → .ll
                                             └─ Clang → .bc → Make handles linking
```

Keep the source bytes alive throughout both passes. A span refers to a file ID, byte offset and byte length. Keep subspans for nested constructs. Stage 2 records line-start offsets for diagnostics. Python can compute locations on demand.

| Lifetime | Records | Key invariant |
|---|---|---|
| Module | Sources, field lists, signatures, generated globals, output fragments | Stable source order drives emitted names and text |
| Function | Current return type, SSA annotations, mutable bindings, labels, current block state, entry storage, prologue and body | Reset function state between definitions |
| Scope | Mutable binding mark, opener span, control targets where applicable | Restore the mark on every arm or loop-body exit |
| Expression | Resolved values and addresses, generated instruction prefix | Emit once in source evaluation order at a legal insertion point |

Keep SSA and mutable keys separate. Give all generated blocks and result-producing instructions explicit names, including discarded non-void calls, to leave numeric SSA numbering intact. Python uses the reserved prefixes in the bootstrap contract. Stage 2 generated names must avoid collisions with globals, locals and labels, including names defined later. One implementation can reserve a module-specific prefix absent from decoded input identifiers. Account for quoted spellings. An extraction uses the requested destination or a fresh temporary and never reserves a dotted field name. Never depend on hash iteration, process addresses or absolute checkout paths in generated IR.

### Source composition

Resolve [includes](../language.md#source-inclusion) before collecting interfaces. Reuse the scanner's top-level boundaries to recognize complete directives. Walk dependencies in place. The [input table](../inputs.md#ownership-and-discovery) owns each resolved path and its bytes once. Register a separate source ID and line index before descending. A repeated source ID ends the visit, including diamonds and cycles. An input without a source ID still needs its first source visit.

Python can join the resulting byte ranges once and index that buffer. Preserve newline boundaries around replacements. Stage 2 keeps the original buffers and an ordered sequence of file spans, recording the including directive for each first visit. Use those spans for both `inspect` and emission. On a missing file show the directive, attempted path and include chain. Keep a single module index and literal counter.

### Symbolic literals

After source composition collect `&const` and `&enum` into one module-wide table. Python may expand the combined buffer before pass 1. Stage 2 keeps declarations, ordered member values and original spans. Resolve tokens in managed interfaces before interpreting literal-dependent shapes such as fixed array lengths. Preserve body uses for pass 2. Use the same literal lookup for raw emission and managed operands. No target layout, expression evaluator or runtime lookup is required.

## Shared scanner

Scan an immutable byte buffer on demand. Use half-open spans `[start, end)` and a cursor bounded by its current span. Read a name, skip trivia, consume quoted or balanced text, find a separator or split a list at the current depth. Reuse these operations in both passes. Retain declaration spans and ephemeral operand slices without tokenizing the whole module.

Track normal text, comments, quoted LLVM text including quoted names, extended byte strings and character literals. Carry lexical state across physical lines for LLVM quoted text. Preserve raw spans for output. Use balanced delimiters to split argument lists, aggregate constants and nested instructions only at the current depth. For instance `{ i32, i64 }` is one parameter type. Distinguish array indexing attached to a path from LLVM brackets elsewhere.

Use a stack of delimiter kinds and opening spans. Finish a [logical statement](../language.md#logical-statements) only at a permitted newline, carrying the last significant token over blank lines and comments. Keep physical offsets even across continuations. Split lists at their own depth and drop only an allowed final comma. Preserve the distinction between an aggregate and the structural opening of a body. For example, an empty switch case list follows a label even when the brackets touch the label name.

Recognize module, function and structured block boundaries only in structural context. A closing brace in a string, aggregate or comment is never a block exit. Do not treat every `@f(` as a shorthand call. A native `call`, declaration or definition already owns that syntax. In Stage 2 a module with no extensions should round-trip unchanged, including its final newline state.

## Pass 1 — collect interfaces

1. Walk the top level once. Record declaration kind, full span, header and optional body span in source order alongside the parsed interface. Identify the function parameter list before its body opener so aggregate return types work. Skip bodies by balanced scanning without parsing statements. Index global initializers needing substitution as well. Leave intervening raw text in the source buffer.
2. Collect `&struct` names and ordered fields as source type, ordinal and span. Retain named references symbolically, including self-references through `ptr(T)`. No layout recursion is necessary.
3. Collect definition and declaration signatures. Keep source return type, ordered parameter types, by-value versus reference mode, shorthand eligibility and source location. Preserve enough header context to refuse unsupported conventions. Parameter names and `~` copies have no effect on the calling ABI. Stage 2 retains names, modes, function linkage and spans for diagnostics and inspection. Linkage does not create per-file scopes.
4. Resolve forward names after collection. Stage 2 diagnoses duplicate extended definitions and incompatible interfaces. Do not synthesize duplicate LLVM declarations to enable forward calls. Ordinary LLVM declaration validity remains LLVM's responsibility.

The native [candidate inventory](../../stage-2/module/candidates.xlls) starts with ordinary declaration IDs and extends in provider registration order. Each decoded name heads an ordered chain. A shared physical site has one candidate ID, even when several private export tables refer to it. Literal symbol IDs stay in their own table. Ordinary lookup only sees the ordinary prefix.

After provider indexing, the context builds [visibility rows](../../stage-2/module/visibility.xlls) before qualified activation. Include closure controls ordinary availability. Reachability also follows imports. Each source gets candidate bits followed by literal symbol bits at the frozen candidate count. Private names stay local and internal names follow includes. Managed declarations currently default to public.

Selection hooks take a requester, a matched provider and one authored ID. They check public eligibility in the provider’s include closure and set just the requester’s bit. Selecting one enum member leaves its siblings unchanged. After discovery, explicit registrations bind exposed names in per-source indexes. Namespace lookup checks the same public include closure without granting unqualified access. Both forms resolve before external activation.

A separate physical index registers function and global definitions before ordinary external declarations. An unused provider prototype has owner −1. An active candidate points to itself or another candidate as owner. Only the owner records the output slot. Qualified references keep the selected candidate ID, so a later lookup can recover both the source interface and the physical target. The emitter omits redundant named external function prototypes when an exact supported owner supplies the same interface. It preserves definitions and opaque native declarations for LLVM verification. A qualified use activates each matching candidate. The same activation routine accepts an authored ID and a selection span without requiring an operand.

Type handling recognizes raw LLVM spellings, named struct references, annotated pointers and fixed arrays. Retain the source type separately from its lowered spelling. For example `ptr(ptr(i8))` lowers to `ptr` but dereferencing once still yields a `ptr(i8)` object.

### Lexical facts for expansion

[I8](https://github.com/jacogr/xllc/issues/33) owns the pass 1 summary. During the existing balanced body walk, retain a conservative body expansion flag and a collision-free local prefix depth. Observe tokens even in nested groups. Ignore comments and ordinary string contents. A possible extension is enough to disable direct copying. Leave statement interpretation, binding validation and instruction errors to pass 2. Inspection still accepts a balanced body with an invalid expression.

Use `xllc.` by default. For names starting with `xllc` followed by zero or more underscores and a dot, choose a depth greater than every observed underscore count. Include parameters, decoded quoted identifiers and labels. Apply the same rule to the separate `.xllc.` global family across all files, including raw regions. Retain the depth and construct the prefix only when needed.

Signature collection adds independent header rewrite and entry prologue flags. Copy an unchanged definition in full. If only the header changes, preserve the original body. Use the function emitter when entry work or a body candidate requires it. A false positive must still preserve ordinary LLVM exactly. Reuse these facts at E1 and E3 without a second naming scan.

## Pass 2 — emit the module

Walk the ordered index. Copy the raw gap before each item and the final suffix exactly once. Reuse pass 1's parsed headers and fields. Lower managed declarations and global initializers, preserve unextended spans and expand function bodies independently. Buffer the module in memory with separate current-function sections so declarations discovered late can contribute allocas to the entry block. Assemble the function in this order.

1. Header and existing leading comments and entry label, if present. Preserve an implicit entry block without inventing a numbered identifier.
2. Named allocas in declaration order. Never insert an instruction before an explicit entry label.
3. Mutable parameter copies. Direct references bind the incoming pointer without a store.
4. Body in source order, including local initializers at their original execution points. Check scope balance and termination before closing.

Append private literal globals in encounter order with a separating newline. Count decoded bytes and preserve stable escaping. A separate constant per occurrence is sufficient. Keep original spans for errors. Optional source comments or line mapping must not alter raw pass-through.

### Emitter lifetime and cleanup

Create a `%ModuleEmitter` for one expansion. Borrow the resolved module, source manager and diagnostics from the compilation context. Own the committed output section, deferred literal section and next literal number. Keep emission state out of `inspect`.

Create a fresh `%FunctionEmitter` for each transformed definition. Pass direct references to the module, current function, sources and diagnostics. Give the worker a copy of the next literal number. Only the owning wrapper needs access to the parent emitter. A function proven to require no changes can be copied directly with an exact source mapping.

| Function-local state | Lifetime rule |
|---|---|
| Arena | Store generated names, persistent operand spellings and generated type descriptors at stable addresses until commit or discard. |
| Scratch buffer | Copy any needed bytes before reset or growth. |
| Bindings, definitions, current block state and names | Start fresh for each definition. Retain indices across growth. Track the current block's termination separately. |
| Mapped output | Stage the header, allocations, prologue, body and literal globals privately. |

The wrapper zero-initializes the emitter in its final location. All owned containers must be safe to destroy from their empty state. A worker can use `&try` during preparation, header and body expansion and final checks. The wrapper saves its result and always reaches cleanup.

On success append completed sections in order, rebasing mappings into module-owned storage. Append staged globals to the deferred literal section and commit the updated counter. On failure publish none of these. Keep diagnostics by copying any generated messages or suggestions into diagnostic-lifetime storage. Source spans remain valid through rendering.

Release output sections, growable collections and scratch storage before destroying the function arena. No pointers into that arena may survive. After a recoverable failure resume at the next indexed function and withhold the final artifact. Start with destruction per function and measure before introducing storage reuse.

### Generated identifiers

Keep the bootstrap's reserved spellings confined to Stage 1. For each transformed native definition choose a deterministic prefix unused by source locals and block labels. Both share one namespace. Include header parameters, references and forward uses. Compare decoded names for quoted identifiers, including hex escapes. Ignore comments and ordinary string contents.

Use a default prefix such as `xllc.` and a fresh variant on collision. Generate explicitly named results such as `%xllc.1` and block names such as `xllc.if.1` from distinct families with function-lifetime counters. Keep label names bare until printing the definition or branch operand. Never reset counters on scope exit. Select a separate collision-free prefix for literal globals across the entire composed module.

Preserve user identifiers, implicit entry blocks and raw instructions. Never number generated values or blocks with LLVM numeric slots. Name even discarded non-void shorthand call results. Leave numeric slot validation to LLVM. Dotted SSA names remain independent of slash selections on an aggregate with the same base name.

Test occupied prefixes including escaped names, a numbered parameter and implicit entry block, numeric labels, discarded calls and a dotted name alongside an explicit SSA field read. Exercise existing global names in included files.

### Mutable bindings and SSA definitions

Keep two collections per transformed function. The source sigil determines which to consult. `~value` and `%value` can coexist. Start with linear lookup and keep references into growable tables short-lived.

| Collection | Record | Lifetime |
|---|---|---|
| `%Bindings` | Mutable name, typed `%Storage` and declaration span | Active lexical scope |
| `%Definitions` | Function-local name, source annotation when known and origin span for retained definitions | Entire function |

Bind mutable parameters and reference parameters at function entry. For a local, reject an already active name and evaluate the initializer or reference address before registering the new binding. A storage descriptor works the same way for an allocation and an alias.

Save the binding length on entry to each lexical body. Restore that length on both success and failure, including between conditional arms. Keep the mark in the recursive caller. No separate `%Scopes` collection is needed. A scope exit neither releases entry allocations nor rewinds generated names.

Keep SSA annotations available after leaving a lexical body. Record parameters, explicit annotations, managed results and selected fields where their source types are known. Missing annotation information alone cannot establish that an LLVM value is undefined. Preserve bare forward references and require structural type information only for operations that need it. Leave dominance to LLVM.

Exercise independent arm-local bindings, duplicate active names, use after scope exit and same-spelling mutable and SSA names. Verify a branch-local SSA result used after the other arm returns. When a path bypasses that definition, LLVM verification must reject the use.

### Resolve before reading

Keep two distinct descriptors. `%Storage` pairs `type: ptr(%Type)` for the stored object with `address: %Str` for its LLVM address. `%Value` pairs the value's type with `value: %Str` for the materialized operand. Borrow stable type descriptors and spellings for the required lifetime. A bare unannotated LLVM operand can flow through without a source type. Require type information at the first access that needs it.

Walk a path left to right. For an SSA aggregate, resolve each field against the preceding canonical layout and substitute generic arguments. Discovery only needs the selected type. During emission collect ordinals until the final field or a pointer step, then emit one `extractvalue` from the original root. A value receiver consumes that result directly. A borrowing receiver requires storage or a compatible pointer. Never move an extraction across a branch or insert one into a phi group.

Once the path reaches storage, keep one current storage descriptor. A mutable binding supplies storage directly. For an annotated SSA pointer consume its first index or dereference using the pointer value itself. The result is storage. Each subsequent step updates the object type and address. A stored pointer must be loaded to traverse it. Struct fields and fixed arrays require no intermediate aggregate load.

Resolve the address at the required evaluation point and defer only the final read. In `~items[~i] = @next(&addr(~i))` capture the destination before invoking the call. A store or address request consumes the resolved address directly. Load each mutable value use independently, even within one instruction. Local `&ref` captures an address once. Never retain a lazy path that could recompute indices or follow a replaced pointer.

| Operation | Expansion |
|---|---|
| Read SSA | Use the value directly |
| Read storage | Emit a load of the lowered object type |
| Bind `&ref` | Evaluate the pointer once and register it as the storage address |
| SSA aggregate fields | One `extractvalue` with the contiguous list of field ordinals |
| Stored struct member | GEP through the struct with `i32 0, i32 ordinal` |
| Fixed array index | GEP through the array with leading zero and supplied index |
| Unbounded array index | GEP by element type from the bound base address |
| Annotated pointer index | Read the pointer, then GEP by element type |
| Dereference | Select the annotated pointer's current element |
| Address | Return the selected address without a final load |
| Assignment | Resolve storage, materialize RHS and store using the lowered target type |

For `~ctx/variables[~i]/name`, first locate the pointer field. Load that pointer, read the index, advance by `%Variable` elements and locate the name field. Only a value use loads the final `%Str`. Never fold a pointer load into a chain of struct indices. The [buffer example](../examples.md#2-write-through-a-buffer-reference) shows the equivalent steps for a byte store.

### Propagate explicit type information

Distinguish unknown SSA results from known opaque pointers. Propagate source annotations from calls, snapshots, addresses and selected fields. Stage 2 compares known types before erasure using the [compatibility rules](../language.md#annotation-propagation-and-compatibility). Only a top-level opaque pointer acts as a wildcard. Local `&ref` can explicitly reinterpret a pointer. Reference arguments follow ordinary address compatibility. Give the final extraction, load or GEP the requested SSA destination where possible. Use a zero-index identity GEP if an address definition needs a new SSA name without another calculation.

Lower `&sizeof(T)` to the [allocation-size expression](../language.md#allocation-size) after erasing annotations on `T`. Leave layout to the target toolchain. A named result uses equivalent instructions so the emitter never tries to assign a bare constant to an SSA name.

### Sparse SSA definitions

Keep known source annotations for the whole function. Use decoded name keys so quoted and hex-escaped spellings resolve to the same entry. Preserve the origin span of each definition. A named extraction records the selected type. An implicit read needs no user-visible field binding. A definition such as `%p.left` can precede or follow a read of `%p/left`.

An absent entry means no retained type information. Pass ordinary LLVM references through, including forward uses. Require an annotation when a managed operation needs it. Leave ordinary native duplicates and dominance to LLVM. Consider locating an unrecorded definition on demand only when it would improve a diagnostic.

### Materialize values once

Use one operation for initializers, assignments, conditions, nested operands, returns and arguments. Distinguish a direct value, a storage read, a nested instruction, a shorthand call and an ordinary RHS instruction. For an instruction, rewrite its operands and emit a named result. Use a requested SSA destination where possible. Treat `%p: ptr(i8) = call ptr ...` as an annotation on a native SSA instruction. Do not attempt to infer its result by scanning opcode text.

Use one recursive `@value.materialize` entry point taking the function emitter, expression span, optional expected type, optional requested SSA destination and an output `%Value` valid on success. A null expected type means unknown. An empty destination allows a generated name when required. An expected type constrains a known result. It cannot establish the actual type of an opaque LLVM result. Never pass an instruction's expected result type down to its raw operands. For example, an `icmp` condition produces `i1` while comparing operands of another type.

Use `@operand.rewrite` to visit extensions in raw instructions. Preserve native syntax, strings, comments and quoted names. Consume each complete extension site once. Finish materializing one operand, including all its prerequisites, before visiting the next. Emit the containing instruction last. Check for excessive recursive expansion depth before exhausting the native stack. Ordinary copied LLVM text consumes no materialization depth.

### Pending replacements

Give each function emitter one growable stack of `%Replacement` records pairing an original `%Span` with a stable `%Str` operand spelling. Save its length on entering an instruction. Emit prerequisites directly into the body and append each completed replacement. Nested instructions consume only entries above their own mark. Keep indices across growth and never borrow replacement bytes from reusable scratch storage.

After all operands succeed, replay the current range in source order. Copy exact gaps and the final suffix, mapping each substituted spelling to its original operand. Restore the saved length on success and failure. Use an owning wrapper when early propagation would skip restoration. Release the backing allocation during emitter cleanup. A failed function discards any prerequisites already emitted.

Exercise `%r = add i32 ~n, &(mul i32 &(@take(&addr(~n))), ~n)`. With `~n` initially 3 and `@take` returning the old counter and incrementing it once, the load, call, load sequence must produce 15. Check nested origin spans and growth while the outer range is live.

Keep constant-only global contexts separate. Avoid inserting prerequisites at illegal sites such as immediately before a `phi` for an incoming edge. Preserve native instructions and diagnose unsupported materialization when correct placement cannot be guaranteed.

### Shorthand calls

A shorthand call looks up its signature before emitting arguments. Check arity and eligibility, materialize each argument with its known parameter type and emit the lowered function result and typed argument list. A nested call finishes before its parent. In a raw instruction `&(@f(...))` explicitly requests this operation. A named result inherits the callee's source annotation. Explicit address operands use the address resolver. Emit the real return type even if the result is discarded. Missing type information in ordinary LLVM remains opaque.

Reuse the function's pending replacement stack for shorthand calls. Save a mark and collect one span and stable operand spelling per argument in source order. Validate each against the [finalized parameter expectation](inspect.md#finalized-call-interfaces) before appending. Nested calls restore their own marks before their parent records the result. Never retain array element addresses across growth. Restore the caller's mark on either outcome.

Emit the return spelling and interleave each parameter's retained ABI spelling with the replacement at `mark + ordinal`. Map argument bytes to their own spans. A native instruction instead replays exact gaps between replacements. Neither path requires another argument collection. With `~n` initially 1 and `@take` as above, `add i32 ~n, &(@pack(~n, @take(&addr(~n)), ~n))` must pass 1, 1, 2 to `@pack`.

### Construct control flow without backpatching

Recursively expand statement sequences and lexical bodies. Bound structured nesting and diagnose excessive depth at the opener. Keep pending conditional destinations in the recursive caller. Pass a nullable borrowed `ptr(%Loop)` through statement expansion. Start with null, forward it through conditional arms and `&scope` bodies and supply a new local header and exit pair for each loop body. Returning restores the enclosing loop naturally. No general block stack or control-flow graph is required.

Centralize label, branch, conditional branch, return and unreachable emission. Keep one `%BlockState` with `terminated: i1` and `origin: %Span` per function. A terminator closes the block and records its origin. A valid label opens a block. Ignore comments and blank lines. Diagnose instructions after termination without a continuation and cite the closing construct. Emit a fallthrough branch only from an open block. Validate completion before committing the function.

| Event | Action |
|---|---|
| Open `&if` | Materialize the condition, branch to a body and pending false label, open the body scope |
| `&else &if` | Close the previous arm, allocate a shared end on first fallthrough and branch there from each open prior arm. Open the false label and test the next condition with a fresh false target |
| `&else` | Close the prior arm in the same way, consume the pending false label and open the final arm |
| Close without else | Use the pending false label as continuation if no earlier arm needs a shared end. Otherwise route fallthrough to the shared end, with a branch from the pending false label as needed |
| Close with else | If an earlier arm needed a merge, route any open final arm there and open the merge. Otherwise continue in the open final arm itself. If all arms terminate, stay closed and record the conditional origin |
| Open `&while` | Branch to a fresh header. Materialize the condition there, then branch to body or exit. Pass the header and exit to the recursive body |
| `&continue` or `&break` | Diagnose a null loop pointer. Otherwise terminate with a branch to the borrowed header or exit respectively |
| Close loop | Branch back only from an open body and open the loop exit even for `&while true`. Require a terminator there |
| `&try` | Branch once using the existing condition emitter. Emit `ret i1 false` on failure and open the success label without changing scopes or loop targets |
| `&ret` or native return | Emit one return and close the block |

Swap the two destinations for a negated condition. Keep a pending false label distinct from the final end across an `&else &if` chain. Restore mutable bindings on every arm and loop-body exit. Record the current [cleanup](ownership.md#ordinary-lexical-cleanup) chain on entry. Replay its new entries before restoring bindings on fallthrough. A structured exit replays through its destination mark without removing registrations needed by sibling paths. Raw terminators and labels require structural recognition inside extended functions. Do not try to repair arbitrary malformed LLVM.

### Native branch regions

Implement the [lexical region rules](../language.md#native-branches-and-lexical-regions) with one current region ID and a monotonically increasing fresh-ID counter per transformed function. Start at the function root. Save the active ID alongside each recursive binding mark, enter each arm, loop body or `&scope` with a fresh ID and restore the saved ID on return. After an unconditional scope, carry forward ownership changes on its sole fallthrough edge and start a fresh region if availability changed. Advance to another fresh ID after registering a local mutable binding, reference or deferred call. An owner enters the cleanup chain with its initialized binding. Never rewind the counter. Native labels do not change the ID.

For native transfers record the region required by the first reference or label definition. Compare every subsequent reference and definition against it. Retain the relevant source spans to identify the branch, target and conflicting boundary in diagnostics. Decode quoted names and distinguish numeric slots from quoted digit names. Keep this check separate from sparse SSA annotation lookup. A `phi` predecessor is not a branch destination. Compiler-generated structured transfers are controlled by the emitter and exempt from native edge checks. No edge list or control-flow graph is required.

## Stage 2 failure handling

Represent expected absence with a predicate, null or a suitable sentinel. For operations that can fail, return `i1` and write results through `&ref` parameters. Callers may consume those outputs only on success. Report an actionable error once where the cause is understood. A diagnostic helper can return false directly. Callers propagate quietly with [`&try`](../language.md#boolean-propagation).

Keep resource ownership in a wrapper that calls a fallible worker, releases resources on either outcome and returns its status. Stop the affected operation on I/O failure. Centralize fatal handling for allocation failure, capacity overflow and broken internal invariants.

For recoverable source errors resume at a known declaration or indexed function boundary. Discard partial function output and reset local state. Withhold the final artifact if any errors occurred.

### Diagnostic facts

I12a embeds `[&Diagnostic.MaxFacts x %Fact]` in `%Diagnostic` with capacity eight, `factCount: i32` and `factsTruncated: i1`. Zero initialization yields no facts. A fact has a static `%Str` key, a kind and ordinary value fields for `%Str` and `i64`. Add the string array pointer and length in E8. Use a linear scan over populated slots to detect duplicate keys. On duplicates or overflow set the flag and skip that insertion. Optional facts must never suppress the primary diagnostic.

String and integer helpers borrow values until publication and require no allocator. Pass the completed record by reference to `@diagnostics.add`. Reserve a destination slot, copy once, stabilize borrowed text in diagnostic storage and publish only after success. Borrow static keys and codes directly. For E8 lists, stabilize both the slice array and its contents. Keep the existing arena lifetime. Test scratch reuse, the eighth and ninth insertions and repeated keys. See the [rendering contract](../tooling.md#structured-diagnostic-data).

## Mapped output sections

Pair each growable byte buffer with an ordered source map. Use separate sections for the function header, entry allocations, parameter prologue and body. Stage generated literal globals until their originating function succeeds. Commit completed sections in emission order to module-owned storage before releasing function-local memory. Discard failed sections and retain diagnostics.

Each mapping starts at a section-relative byte offset and extends to the next start or the section end. Cover all emitted bytes. Skip empty writes. Provide three write operations and one section append operation.

| Operation | Mapping |
|---|---|
| `@section.source` | Copy unchanged bytes. Translate an offset by the same displacement into the original span. |
| `@section.generated` | Associate replacement bytes or a prerequisite instruction with the entire originating span. |
| `@section.synthetic` | Mark bytes without a meaningful source origin for generated-IR reporting. |
| `@section.append` | Copy bytes and rebase incoming offsets by the previous destination length. |

Coalesce contiguous exact ranges from the same file, adjacent generated ranges with identical origins and adjacent synthetic ranges. For a rewritten operand preserve the exact prefix and suffix. Map both its generated temporary use and its prerequisite load to the operand span. Hoisted allocations retain the declaration origin.

Index line starts in the final output. Convert a located LLVM diagnostic to a byte offset using the tool's position conventions, binary-search the map, then use the source manager and existing diagnostic renderer. Keep generated locations explicit for unmappable errors and preserve verifier messages without locations. Exercise tabs, UTF-8, CRLF and EOF boundaries. Keep mapping internal and use the same emission path for `expand`, `check` and `build`.

## External declaration catalogues

The [C design](../bindings.md#discovery-and-lowering) separates catalogue lookup by physical file and namespace from canonical module symbol lookup. Discover uses in pass 1 and reuse ordinary signature and mapped operand machinery in pass 2.

## Tool boundary

Python exposes only `build` and compiles the translated text with Clang into bitcode. Native [commands](../tooling.md#stage-2) share module preparation. Plain `inspect` collects interfaces. Focused symbol queries can lower one definition, while usage and reference queries examine bodies across the module. `expand` publishes text, `check` verifies it without a persistent artifact and `build` invokes the [native driver](../driver.md) for the requested format.

Stage 2 builds diagnostics from source spans and related declarations before choosing a terminal or JSON renderer. Keep an association between generated fragments and source spans through entry-block reordering. Stage 1 fails fast with the original Clang error or a basic translation error, located when available.

The [input inventory](../inputs.md) introduces shared source and binary ownership. The [driver](../driver.md) owns timing, process reporting, staging and publication. See [native queries](queries.md) for discovery and materialization boundaries.

### V1 host selection

All commands and bootstrap generations use `stage-2/xllc.xlls`. The [OS guards](../inputs.md#host-guards) in [platform.xlls](../../stage-2/lib/platform.xlls) select `System.IsDarwin` for the native loader. Python selects the platform with `sys.platform`.

Each caller imports the libc declarations and constants it uses with explicit braces. The shared `@system.errno()` wrapper reads the slot returned by `@errno_location()` from [errno.h](https://github.com/jacogr/xllc-bindings-libc/blob/23946a97b9c669dd03e8da684b5883e0f80ddd6b/bindings/errno.h.xlls). Darwin exports `@__error` under that name and glibc exports `@__errno_location`. Capture the error immediately after failure. Stream pointers remain opaque and stream helpers live in `lib/file.xlls`.

### V1 process execution

For check, [select Clang](../tooling.md#native-verification) and verify expanded IR in a single invocation. Every build uses that frontend directly with the requested product and optimization level. Executables link the object in a second invocation. Check and compilation pass a null-terminated argument vector to the shared IR stream wrapper. Write the completed module to a `tmpfile()` stream, check the write, flush and seek to the beginning. The caller supplies and retains ownership of stdin and stdout descriptors. Use `/dev/null` for `check` and a pending destination file for `build`. Release acquired streams on every return through an owning wrapper.

Keep `lib/process.xlls` synchronous and independent of compiler state. `@process.run` takes the argument vector, input and output descriptors and a result reference. It owns a second temporary stream for stderr. Return the captured bytes in a caller-owned buffer alongside the result kind, code and failed operation.

- Prepare arguments and resources before `fork`. Keep redirection sources distinct from descriptors 0–2. In the child use `dup2` and `execvp`, preventing original descriptors from leaking into the executed tool. Keep the original error descriptor available through launch.
- On child setup or execution failure, save `errno`, write a private fixed-size record containing magic, operation and error to the original error descriptor, then call `_exit(127)`. Handle interrupted and partial writes. Avoid allocation and diagnostic formatting in the child.
- Wait for the specific child with `waitpid` and zero options. Retry interrupted waits. On both initial hosts the low seven bits are zero for normal exit, 127 for a special status requiring further handling, otherwise the terminating signal. Extract the normal exit code from bits 8–15.
- Seek and read stderr after termination. Only consume a launch record on exit 127 with exact size, magic, known child operation and valid error. Exit 127 alone proves nothing. Preserve ordinary tool failures and never infer a system error from an incomplete record. The protocol assumes a cooperating tool and cannot distinguish an exact imitation.
- Report `Exited` with the exit code, `Signaled` with the signal or `Failed` with the operation and system error. Include parent failures such as stream creation, fork, wait and capture errors. The driver renders diagnostics, including the attempted executable and relevant configuration.

Exercise explicit arguments with spaces, missing tools, ordinary exit 127, signal termination, captured diagnostics and cleanup. Keep the process tests independent of LLVM message wording.
