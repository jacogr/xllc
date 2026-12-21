<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# External declaration catalogues

[Y5](syntax.md#enum-and-namespace-resolution) moves the namespace before the sigil. The baseline examples below migrate with the catalogue parser.

The [C track](native-plan.md#external-bindings) lets a source file name external functions through a local namespace. Each declaration keeps the actual LLVM symbol. An import makes the interface available, a qualified use selects a declaration, and the final link supplies its implementation.

## C header fixtures

The [C1 fixtures](../tests/fixtures/bindings) use ordinary includes and independently assemblable LLVM declarations. They live outside the compiler root. The [bootstrap declarations](../src/lib/libc.xlls) remain available without installing any catalogue or reading system headers.

| Header | Entry | Physical functions |
|---|---|---|
| `stdlib.h` | [stdlib.ll](../tests/fixtures/bindings/stdlib.ll) | `@malloc`, `@free` |
| `string.h` | [string.ll](../tests/fixtures/bindings/string.ll) | `@memcpy`, `@strlen`, `@strcmp` |
| `stdio.h` | [stdio.xlls](../tests/fixtures/bindings/stdio.xlls) | Shared [`@printf`](../tests/fixtures/bindings/stdio.ll) and the host scanner |

The maintained 64-bit hosts use `i64` for `size_t`, `i32` for C `int` and opaque `ptr` for pointers. Darwin uses [`@sscanf`](../tests/fixtures/bindings/darwin/stdio.ll). The Linux fixture selects [`@__isoc99_sscanf`](../tests/fixtures/bindings/linux/stdio.ll) for the [glibc C99 interface](https://codebrowser.dev/glibc/glibc/libio/stdio.h.html#470). The [OS guards](inputs.md#host-guards) include only the selected declaration. The scanner takes two fixed pointers and a variadic argument list on both hosts.

Run `make test TEST=native_c_bindings` with a matched LLVM toolchain. The test assembles each fragment separately, checks the original name spans and links the [host probe](../tests/native/c_bindings.xlls) from both bootstrap and native bitcode. The probe copies a terminated string into allocated storage, checks its length and contents, calls the host scanner through a function pointer, prints `42` and releases the allocation. Its native variadic calls supply a pointer for input conversion and an `i32` for output.

## Testing disk catalogues

The [internal loader](../src/catalogue/catalogue.xlls) accepts the header keys above with a caller-supplied fixture directory, or a user path relative to the requesting source. Each catalogue walks its own includes and owns its declaration and export indexes. All walks share immutable input bytes and source locations. Loading a catalogue leaves the ordinary module unchanged.

Run `make test TEST=native_catalogue` to build the [loader probe](../tests/native/catalogue.xlls) with both compilers. It exercises plain external LLVM declarations, including variadic functions, and applies `&export` mappings after collection. The probe calls the loader directly.

## Inspecting imports

Native `inspect` validates imports and qualified names after collecting the entire module. For example, save this source as `example.xlls` and run the command below from the repository root.

```llvm
@release = internal constant ptr libc::@free
&import <stdlib.h> as libc
```

```sh
XLLC_BINDINGS_DIR="$PWD/tests/fixtures/bindings" build/xllc inspect example.xlls
```

Angle imports currently require an absolute `XLLC_BINDINGS_DIR` pointing to the development fixtures. Quoted paths resolve relative to the file containing the import and need no environment setting. Each physical file supplies its own registrations. Several imports can contribute to one namespace when overlapping exports agree on the physical function and signature.

Inspection lists each selected physical function alongside ordinary declarations. A compatible explicit declaration or external definition supplies the function directly. Expansion appends missing declarations in first-use order and preserves the original LLVM spelling. Unused exports reserve no module names. Use qualified names only as operands. A global callback such as `@release` above selects its target just like a call.

Use `make test TEST=native_imports` to check lookup and visibility. Run `make test TEST=native_import_calls` to execute the [host example](../tests/native/import_calls.xlls) and check ABI conflicts and diagnostic locations. Use explicit native LLVM calls for variadic functions. Run `make test TEST=native_catalogue_link` to exercise archive ordering and executable publication.

## Using a library

A library can ship the following files together. The consumer can also maintain the binding alongside a third-party library.

```text
project/
  src/main.xlls
  vendor/foo/foo.xlls
  vendor/foo/generated/foo.ll
  vendor/foo/lib/libfoo.a
```

```llvm
; vendor/foo/generated/foo.ll — ordinary LLVM, independently assemblable
declare ptr @foo_create()
declare void @foo_destroy(ptr)
declare i32 @foo_process(ptr, ptr)
declare i32 @foo_version()
```

```llvm
; vendor/foo/foo.xlls — XLLC interface over the unchanged declarations
&include "generated/foo.ll"
&link file "lib/libfoo.a"

&export @foo_create as @create
&export @foo_destroy as @destroy
&export @foo_process as @process
```

```llvm
; src/main.xlls — process one message and release the context
&import "../vendor/foo/foo.xlls" as foo

; Return an error if the library cannot create a context.
define i32 @main() {
    ~ctx: ptr = foo::@create()
    ; Avoid calling the processor with a null context.
    &if icmp eq ptr ~ctx, null {
        &ret 1
    }
    ~result: i32 = foo::@process(~ctx, &"hello")
    foo::@destroy(~ctx)
    &ret ~result
}
```

`xllc build src/main.xlls -o main` uses the archive relative to `foo.xlls`. The archive must supply the actual ABI-compatible definitions. A header or declaration alone cannot satisfy the linker.

A catalogue can instead contain declarations inline and request a library by name with `&link "foo"`. Supply a search directory with `-Lvendor/foo/lib`. Keep the same .xlls extension for implementation and interface files. Loading through `&import` selects catalogue mode. `&include` composes ordinary source, and `&embed` incorporates bytes.

## Names and exports

Write the file-local namespace before the complete LLVM global, as in `libc::@malloc`. Keep both colons adjacent to the names. The namespace and the exposed name each start with an ASCII letter or underscore and continue with letters, digits or underscores. The loader selects the physical declaration without changing its external name. Qualified names are operands only. This syntax does not import types or constants.

```llvm
; All three imports contribute to one namespace in this file.
&import <stdlib.h> as libc
&import <string.h> as libc
&import <stdio.h> as libc

; The function address is a use even without a direct call.
@release_callback = internal constant ptr libc::@free

; Only malloc and free are required by this example.
define ptr @allocate(i64 %bytes) {
    &ret libc::@malloc(%bytes)
}
```

Use standalone module-scope directives. Angle brackets select a shipped target-aware binding by header key. Quoted paths select a user catalogue relative to the importing source. Apply the existing include path rules to file requests, including nested includes relative to their own containing file. No C header search, macro expansion or host header parsing. The initial binding format accepts ordinary external function declarations, relative includes of declaration fragments, export mappings and link requirements. Reject definitions, executable code, nested catalogue imports and unsupported declaration forms with located corrections. Use simple case-sensitive identifier components for the namespace and exposed name initially. An LLVM identifier that cannot be exposed directly needs an explicit representable alias.

Every eligible declaration is exposed under its physical name by default. `&export @physical as @local` replaces only that entry. It refers to the declaration's original name regardless of order. Other declarations retain their default names. In the example `foo::@create` refers to `@foo_create`, `foo::@foo_version` remains available, and `foo::@foo_create` is unavailable. Diagnose unknown mapping targets, contradictory mappings and collisions with default names. Do not generate wrappers, LLVM aliases, renamed definitions or symbol mangling. No import lists or implicit unqualified lookup.

A namespace belongs to the physical source containing the directive and is visible throughout that file, including before the directive. It never leaks to the including file, included files or siblings. Repeating an identical registration is harmless. Several catalogues may contribute to a namespace. A second source can import stdlib.h as `mem`, use `mem::@free` and share the same declaration as `libc::@free`. A source may bind the same catalogue under several names. Preserve ordinary module-wide visibility for explicit LLVM declarations and definitions.

## Discovery and lowering

1. Share [immutable inputs](inputs.md) and canonical file resolution. Index a catalogue once per provider, target and identity. Build a separate declaration table using the existing collector, spans and signature records. Keep catalogue traversal and include-once state separate from the main module and other catalogues. A shared file can supply bytes to each without suppressing a later visit. Retain the physical origin of each declaration, including those from nested fragments.
2. Collect source-local registrations as ordered rows containing source ID, namespace, provider ID and directive span. Linear search suffices initially. During pass 1 retain spans of qualified references in headers, bodies and global operands. Resolve after collecting registrations and explicit declarations. Preserve the shallow inspection scan. Skip comments, strings and quoted identifiers. `@libc.free` and `@"libc::free"` remain ordinary LLVM names.
3. Look up the exposed name only among that source's registered providers. Reject unknown namespaces, missing exports and ambiguous physical targets at the use, with related sites and a suggested import or rename. When several providers expose the same name for one compatible physical symbol, retain every matching registration in local import order. Validate the entire match set before activating any provider for this use. Distinct namespaces can expose different physical functions with the same short name.
4. Register only selected functions in the ordinary module index by physical symbol. Reuse an existing compatible declaration, or create one external declaration in deterministic first-use order. Preserve the original ABI and authored attributes. Compare lowered result, parameters, variadic flag, calling convention and ABI-relevant attributes. Reject uncertain compatibility, conflicting managed contracts, incompatible declarations and occupied names including unrelated internal definitions or globals. Report both origins. An unused catalogue member never reserves a module name.
5. Pass 2 uses the resolved signature for shorthand calls. In native operands replace only the qualified identifier through the mapped edit stack. A function pointer, callback argument, comparison, global initializer or native variadic call selects the same underlying symbol. Preserve native call arguments and attributes. An ordinary unqualified reference never activates a catalogue entry. Leave indirect calls and C variadic promotions to explicit LLVM.

```llvm
; Representative operands within a function that imports libc.
~release: ptr = libc::@free
call void @register_cleanup(ptr libc::@free)
%same = icmp eq ptr %callback, libc::@free
call i32 (ptr, ...) libc::@printf(ptr &"%d\0A", i32 42)
```

## Linking and provenance

Catalogue declarations can request a named library with `&link "foo"` or a relative file with `&link file "lib/libfoo.a"`. Names start with an ASCII letter, digit or underscore and can also contain `.`, `+` and `-` after the first character. Names that form the host options `-lazy_library`, `-lto_library` or `-load_hidden` are reserved. File operands follow the include path rules. Prefix a basename beginning with `-` or `@` with `./`. A file request is relative to the physical fragment containing the directive, including when that fragment is nested. Paths with spaces remain one argument.

Process qualified references in composed source order, including address-only uses. For each successful lookup, activate every matching provider in that file and namespace in import order, even when reusing an existing LLVM declaration. Append each catalogue’s requirements at its first activation only. Repeated imports, aliases and subsequent uses never move or duplicate its list. Preserve order and repetitions within each list. A mere import does not activate a catalogue.

For example, A and B both expose `foo::@open` as `@foo_open`. A requests libraries a1 and a2, B requests b. With A imported first, one use contributes a1, a2, b and emits one declaration. Reversing the imports contributes b, a1, a2. If B was activated earlier through another alias, b retains its earlier position. Attribute the selected name to both matching registrations in inspection, retain both binding origins for the single physical declaration and associate each requirement with its originating directive in reports. A third provider contributing only an unrelated name stays inactive.

Start with the generated object, ordered explicit link arguments and then catalogue requirements. Use direct driver inputs for more complex archive ordering. Restrict names to library identities and files to resolved paths, never arbitrary option strings or shell commands. Treat third-party bindings and libraries as trusted build inputs.

Only executable linking consumes requirements. Check, inspection, bitcode and object generation need no installed implementation library. Surface requirements for external build systems. Preserve existing output on linker failure and identify the contributing directive. Use [driver reporting](driver.md#reporting) for tool results.

Successful inspection includes an [ordered import inventory](tooling.md#import-inventory). Each registration shows how many exports are available and which names the source actually uses. Follow the binding locations to the first qualified reference, original LLVM declaration, explicit mapping and selected module declaration. A provider with no selected names still has a registration. Run `make test TEST=native_inspect_imports` to check text and JSON navigation.

For example, the following fields summarize the allocator registration when a callback takes the address of `free` before a call to `malloc`. The full row also includes source ranges, the provider source and individual bindings.

```json
{"source":0,"namespace":"libc","header":"stdlib.h","available_count":2,"symbols":["free","malloc"]}
```

[Reports and depfiles](inputs.md#reports-and-make) record every on-disk catalogue and included fragment read, even when unused. [Command reports](driver.md#version-1-command-reports) expose active `link_requirements` on non-linking outputs too. Executable builds track consumed archives separately in `link_inputs` without reading them as source. Run `make test TEST=native_catalogue_report` to compare activation sites with inspection and check Make dependencies.

## Packaging comparison

**Keep the disk provider for now.** It already handles guarded includes and preserves paths for tools. The embedded prototype removes one deployment file and saves about 52–64 microseconds per fresh lookup in this experiment. A catalogue is already cached within a compilation. These measurements do not establish an end-to-end compiler speedup. Revisit bundling if shipping a separate bindings directory proves costly, after defining versioning, virtual include resolution and diagnostic source access for each supported target.

### What the probes compare

The [disk fixture](../tests/native/provider_disk.xlls) calls `@catalogues.load` for `stdlib.h`. The [embedded fixture](../tests/native/provider_embedded.xlls) borrows the same 246-byte [leaf](../tests/fixtures/bindings/stdlib.ll) as a single indexed source. An explicit directory still selects disk in the bundled executable. Both paths use `@catalogue.collect` and `@catalogue.find`. The [shared probe](../tests/native/provider_probe.xlls) reports fixture version `v1`, host ABI (`darwin64` or `linux64`) and any consumer file path, then prints the chosen source span. The test compares each selection byte for byte against `declare ptr @malloc(i64)` and `declare void @free(ptr)`.

| Property | Disk | Embedded prototype |
|---|---|---|
| Targets | 64-bit Darwin and Linux, including the guarded scanner fixtures | Same two allocator ABIs only. No nested includes, target selection inside the payload or cross-compilation |
| Build and bootstrap | Ordinary source includes suffice for the loader. The leaf is absent from the probe build dependencies | The native compiler reads the leaf through `&embed`. Its build report lists the asset and its depfile tracks edits |
| Deployment and consumer inputs | Install the bindings directory. Consumers read and track the canonical leaf, so an edit takes effect on the next invocation | The probe works after deletion of the leaf and adds no consumer file. Updating it requires rebuilding and redistributing the binary |
| Diagnostics | A missing file fails lookup. The parser names the physical file | The parser names `builtin/v1/stdlib.ll`. A malformed export produces the same `unknown_export` at line 2, column 9 after rebuilding |

The source-only bootstrap continues to build the compiler with Python before the native test builds either probe. The prototype adds no Python syntax, previous binary requirement or live compiler option. A future bundled provider should carry its version and target in consumer reports and keep the original asset dependencies on the compiler build.

### Measurements

Run `XLLC_PROVIDER_BENCH=1 make test TEST=native_provider` with a matched LLVM toolchain. The ordinary test omits timings. These samples used macOS arm64, Python 3.14.2 and Clang `-O2` on native bitcode. Each number is the median of 11 timed batches after one warm-up batch, divided by 1,000 fresh contexts per batch. Each context loads, indexes, parses, selects `@malloc` and frees its state. Each batch includes one process launch and one output. Disk reads use a warm filesystem cache.

| LLVM | Disk executable | With bundle | Disk per load | Bundle per load |
|---|---:|---:|---:|---:|
| 16.0.6 | 101,256 B | 101,288 B | 58.95 µs | 6.66 µs |
| 22.1.8 | 101,224 B | 101,288 B | 69.72 µs | 6.03 µs |

Both executables retain the disk loader. The 32 B and 64 B increases reflect final linked file sizes, including alignment and optimizer effects. They do not predict growth for a full catalogue set. The test places the disk leaf in a temporary directory with spaces and uses an absolute path. Filesystem layout, cache state and process startup affect the timings.

## Boundaries

Keep the bootstrap on ordinary includes such as [libc.xlls](../src/lib/libc.xlls). No Python import parser, new language dependency or previous compiler binary. Use isolated catalogues and fixtures until adoption is justified. Keep shipped declarations limited to maintained target ABIs. The first implementation covers external functions, including pointer arguments, returns and native variadics.

Defer external globals, qualified type and constant imports, layout-sensitive records, implementation-module exports and automatic renaming of local definitions. A later separate Clang-based generator could translate vendor headers into reviewable .ll declarations plus .xlls mappings for a chosen target, include path and defines. Check ABI lowering and unsupported macros, inline functions and layouts explicitly. Use a C wrapper when necessary. Generating bindings and parsing arbitrary C headers are outside the initial compiler track.
