<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Module delivery (M) and compiler adoption (MA)

[Design contract](modules.md) · [Y cutover](syntax.md#delivery-and-gates) · [Native plan](native-plan.md)

Start after [Y8 #296](https://github.com/jacogr/xllc/issues/296). Each row lists direct prerequisites. GitHub tracks the same blocking relationships. M delivers the language and tooling. MA1–MA5 repair existing source dependencies before enforcement. Broad adoption is a separate decision. Keep unrelated ownership experiments independent.

| Issue | Needs | Deliverable |
|---|---|---|
| [M1 #305](https://github.com/jacogr/xllc/issues/305) | Y8 | Move all native link inputs to the build command |
| [M2a #306](https://github.com/jacogr/xllc/issues/306) | Y8 | Hoist managed record layouts in the Python bootstrap |
| [M2b #307](https://github.com/jacogr/xllc/issues/307) | Y8 | Order native record layouts before dependent bodies |
| [M3 #308](https://github.com/jacogr/xllc/issues/308) | Y8 | Add fixed bitsets and transitive closure |
| [M4a #309](https://github.com/jacogr/xllc/issues/309) | Y8 | Record ordered source edges independently of include-once processing |
| [M4b #310](https://github.com/jacogr/xllc/issues/310) | M1, M4a | Unify header and file discovery in the source graph |
| [M5 #311](https://github.com/jacogr/xllc/issues/311) | M4b | Separate authored candidates from physical LLVM owners |
| [M6a #312](https://github.com/jacogr/xllc/issues/312) | M5 | Separate exact callable contracts from plain external pointer views |
| [M6b #313](https://github.com/jacogr/xllc/issues/313) | M6a | Activate external declarations and coalesce physical emission |
| [M7 #314](https://github.com/jacogr/xllc/issues/314) | M3, M5 | Build include, reachability and effective visibility matrices |
| [M15 #315](https://github.com/jacogr/xllc/issues/315) | M4a | Expose ordered dependency edges in shallow inspect |
| [M16a #316](https://github.com/jacogr/xllc/issues/316) | M7, M15 | Bring explicit dependency usage forward for the migration audit |
| [M17a #369](https://github.com/jacogr/xllc/issues/369) | M16a, M8b | Find function references including repeated and same-file callers |
| [M17b #370](https://github.com/jacogr/xllc/issues/370) | M17a | Find explicit named type and alias references |
| [M17c #371](https://github.com/jacogr/xllc/issues/371) | M17b | Find standalone constants and individual enum members |
| [M18a #380](https://github.com/jacogr/xllc/issues/380) | M17c, M9 | Share selection and render one declaration |
| [M18b #381](https://github.com/jacogr/xllc/issues/381) | M18a | Expand only the selected definition |
| [M18c #383](https://github.com/jacogr/xllc/issues/383) | M18b | Report parameters and scoped locals |
| [M18d #384](https://github.com/jacogr/xllc/issues/384) | M18b | Report outgoing calls with inline signatures |
| [M18e #382](https://github.com/jacogr/xllc/issues/382) | M18a | Show associated operations with inline signatures |
| [M18f #385](https://github.com/jacogr/xllc/issues/385) | M18e, M12 | Specialize signatures and explain receiver eligibility |
| [M18g #386](https://github.com/jacogr/xllc/issues/386) | M18b | Explain existing cleanup registrations and exits |
| [MA1 #317](https://github.com/jacogr/xllc/issues/317) | M16a, M2a, M2b | Refresh the post-Y compiler dependency audit |
| [MA2 #318](https://github.com/jacogr/xllc/issues/318) | MA1 | Make platform and CLI dependencies explicit |
| [MA3 #319](https://github.com/jacogr/xllc/issues/319) | MA1 | Correct cross-file private helper access |
| [MA4 #320](https://github.com/jacogr/xllc/issues/320) | MA2, MA3 | Repair module dependencies and layout cycles incrementally |
| [MA5 #321](https://github.com/jacogr/xllc/issues/321) | MA4 | Gate enforcement on standalone compiler source checks |
| [M8a #322](https://github.com/jacogr/xllc/issues/322) | M4b | Parse selective, empty and namespace source imports |
| [M8b #323](https://github.com/jacogr/xllc/issues/323) | M8a, M7, M6b, M15 | Resolve local selections and namespace provider interfaces |
| [M9 #324](https://github.com/jacogr/xllc/issues/324) | M8b | Support mixed providers and naming-only exports |
| [M10 #325](https://github.com/jacogr/xllc/issues/325) | M7 | Collect visibility on managed declarations |
| [M11 #326](https://github.com/jacogr/xllc/issues/326) | M2a, M8a | Support the controlled import subset in Python |
| [M12 #327](https://github.com/jacogr/xllc/issues/327) | MA5, M9, M10, M11 | Enforce managed spelling visibility and receiver lookup |
| [M13 #328](https://github.com/jacogr/xllc/issues/328) | M12 | Check native global uses and conservative type references |
| [M14a #329](https://github.com/jacogr/xllc/issues/329) | M12 | Require reachable implementations when supplying concrete behaviour |
| [M14b #330](https://github.com/jacogr/xllc/issues/330) | M14a | Validate ownership contracts at their declaring sources |
| [M16b #331](https://github.com/jacogr/xllc/issues/331) | M16a, M13, M14b | Report implicit dependencies and suggest legal explicit imports |
| [MA6 #332](https://github.com/jacogr/xllc/issues/332) | M16b | Pilot selective imports in a small library subsystem |
| [MA7 #333](https://github.com/jacogr/xllc/issues/333) | MA6 | Adopt selective imports in reviewed subsystem batches |

## Parallel work

After [M2a](https://github.com/jacogr/xllc/issues/306), [G11](https://github.com/jacogr/xllc/issues/109) can proceed alongside M. Follow it with the bounded [R7](https://github.com/jacogr/xllc/issues/203) lexical cleanup pilot and [review its evidence](native-plan.md#compiler-adoption-r) before any broader conversion. These issues do not block M or MA. Coordinate edits to Python with M11.

- Start M2a and M2b independently. M1, M3 and M4a are also ready after Y8. Keep Python and native fixtures separate where possible.
- From the source graph, M15 can proceed alongside provider unification. After M5, M7 and M6a can proceed independently. M16a uses the visibility data without waiting for enforcement or selective import adoption.
- Start [reference queries](modules.md#reference-queries) as soon as M16a and M8b land. Coordinate shared resolution hooks with M9. Review the function results against real signature changes before extending to types and literals. M17 does not gate migration or enforcement.
- Review [symbol inspection](modules.md#symbol-inspection) after M18a for schema and target identity. M18b and M18e can then proceed independently. Verify body isolation before adding observations. Review cleanup against R7 before changing ownership behavior. M18 does not gate M or MA.
- Use the early report for MA1. MA2 and MA3 can proceed together with distinct source ownership. M8a and M11 allow the bootstrap to catch up while native resolution evolves. Keep shared discovery, signature, emitter and inspection edits coordinated.
- Complete M12 before parallel work on M13 and M14a. Use M16b to review the resulting module before selective adoption. MA7 is a series of small changes, conditional on the pilot.

## Review points

1. **Physical emission (M6b, M9).** Compare mixed providers, unused conflicting externals, compatible physical reuse, deliberate conflicts and callbacks. Confirm stable native output and removal of implicit link inputs. Recheck after generalizing catalogues.
2. **Audit quality (M16a and MA1).** Check the usage report against a manual sample and affected standalone roots. Record missed ambiguous native names and validate proposed corrections before changing the compiler graph.
3. **Enforcement readiness (MA5).** Review cross-file private access, sibling dependencies, remaining cycles, active standalone results and any intentional fragments. Require clean reproduction. Turn checks on in layers, without permanent migration flags.
4. **Language complete (M16b).** Confirm explicit references, implementation reachability, ownership diagnostics and legal suggestions. Check usage and whole-compiler reproduction. Completion of M does not require wholesale replacement of includes.
5. **Adoption decision (MA6).** Stop after one library pilot. Compare the dependency graph, readability, diagnostic quality, diff size and build results. Record the decision on which subsystems benefit before proceeding to MA7.

## Migration method

The pre-Y scratch audit at `8a46657` found 98 active sources, 694 include edges, 27 missing consumer/provider pairs and 34 outside uses of 12 private helpers. Only 60 standalone roots passed. Adding all missing edges mechanically caused layout ordering failures in 70 roots. A trial relocating shared CLI declarations and records passed 99 standalone checks and native reproduction with two cyclic groups remaining. The Linux selection was simulated on macOS. These figures are historical evidence, not post-Y targets.

Refresh from the discovered inventory. Review platform selection, the common CLI status and usage declarations, private helper placement and shared layouts such as `%Field` before editing. Move misplaced helpers or grant internal linkage where needed. Keep genuine cycles. No requirement to make the source graph acyclic.

When A includes B and B includes C, find consumers using C transitively. Give those consumers direct access first. Only then narrow B's dependency on C, and finally narrow A's dependency on B where appropriate. Preserve wrappers that intentionally expose public declarations or supply behaviour. A clean usage report alone cannot certify safe removal.

Use the existing test harness and Make entry points. Run focused fixtures at each step. For migration gates check clean Python → A → B, compare A and B expanding identical inputs, rebuild C with B and run native reproduction. Check both host selections and identify actual runtime coverage. Keep the exhaustive standalone inventory check separate from fast incremental builds if necessary. No seed binary. Comment each function and control-flow branch.

## MA6 buffer pilot

At `7ea9368`, 104 other compiler files included `lib/buffer.xlls` directly or transitively. All retained paths to the same providers after narrowing its string and libc includes. The storage test had a separate root. It needed its own include for the internal helpers `@str.slice` and `@str.equal`. The pilot adds that line and replaces two buffer directives, keeping the array include for internal `@array.reserve`.

Both host graphs retained 115 sources and 893 edges. Two includes became imports. Of 3,103 usage groups, only `%Str`, `@memcpy` and `@free` changed from direct to selective. The 907 transitive groups stayed unchanged. All compiler roots and 25 native fixtures passed usage inspection on both graphs. Linux selection was simulated on Darwin. Clean Darwin builds with LLVM 16 and 22 passed native reproduction, with identical A/B expansions and B/C bitcode within each build. Relative to the baseline on LLVM 22, declaration order changed but all 909 function definitions matched byte for byte.

The build report now marks both imported sources as catalogues. The provider test checks the runtime binding separately so an embedded asset cannot acquire a catalogue role.

In a scratch copy, omitting `%Str` from the selection produced `missing_import` at the use, pointed to its declaration and suggested import or qualification. Misspelling `@memcpy` produced `missing_import_export` at the directive. Dropping `@free` still compiled because the array include exposes libc. The list documents intent but cannot enforce an exclusive interface while this path exists.

Prefer short selections for public types and external calls where removing an include narrows visibility. Keep includes for internal sharing and deliberate re-exports. Audit test roots as well as compiler roots before each change. Review the benefit per subsystem before MA7.

## MA7 array allocation

Selecting only `@realloc` in `lib/array.xlls` closes the libc path observed in MA6. Of 108 downstream compiler files at `eca259d`, only buffer, fmt and json lost broad libc visibility. Removing either `@memcpy` or `@free` from the buffer selection now produces `missing_import` at the call. Keep the array include for internal helpers.

Five test roots shared one affected consumer, `owned_array_library.xlls`. Selecting its allocator and release functions directly preserved all five. Both host graphs retained 3,108 usage groups. Only the array’s `@realloc` use changed from direct to selective.

## MA7 allocator and platform imports

Arena and index each select their allocation function and `@free`. Keep the array and string includes for internal helpers. A consumer that includes arena, index or bitrows now needs its own access to libc.

The platform selector runs before the compiler’s other includes. Selecting libc there made Python discover it before the native compiler and changed dependency order. Only binding discovery needs the physical executable path, so the catalogue loader now includes the host implementation after ordinary file support. The Darwin implementation selects `@realloc`, `@free` and `@realpath`. Linux selects only `@realpath`. The platform selector no longer exposes libc.

## MA7 context consumers

The catalogue registry, call inspection, module header and literal handling
each import only `%Context` from `context.xlls`. At `35453bb` this reduced
the number of other sources with broad access to that file from 72 to 68.
All 3,545 usage groups remained present and the four uses became selective.

Keep the include in `commands/usage.xlls`. It establishes the first traversal
of the context dependencies. Converting that edge also reordered declarations
and changed the compiler bitcode. Keep shared internal helpers and deliberate
transitive dependencies together. Review further selections when changing
their consumers, using `inspect --usage` and checking affected standalone roots.
