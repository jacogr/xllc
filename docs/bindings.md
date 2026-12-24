<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# External declaration catalogues

The [C track](native-plan.md#external-bindings) lets a source file name external functions through a local namespace. Each declaration keeps the actual LLVM symbol. An import makes the interface available, a qualified use selects a declaration, and the final link supplies its implementation.

Native module commands [register application headers](#registering-application-headers) through active marked includes or explicit file and directory paths with `-I PATH` or `-IPATH`.

See the [extraction plan](extraction.md) for the transition to explicit registration.

## Installed libc bindings

The [pinned catalogue](https://github.com/jacogr/xllc-bindings-libc/blob/63fba4032c8e957dca7db03f38758150ccec2e83/docs/bindings.md) lists the available functions, constants, records and host differences. The [coverage records](https://github.com/jacogr/xllc-bindings-libc/blob/63fba4032c8e957dca7db03f38758150ccec2e83/docs/libc-coverage.md) describe the checks behind those declarations.

### Installation and lookup

`make install` installs only `PREFIX/bin/xllc`. Set `DESTDIR` to prepend a staging directory to that path. The default `PREFIX` is `/usr/local`. Installation is opt-in. To stage a relocatable package without modifying the system, run the following from the checkout.

```sh
make install DESTDIR="$PWD/build/stage" PREFIX=/opt/xllc
build/stage/opt/xllc/bin/xllc inspect example.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}"
```

Both stages start with an empty registry. Use `-I "${BINDINGS_DIR:-vendor/ll-libc/bindings}"` from the checkout or supply the path to your own marked files or directory. An active marked `&include` also registers its key. Repeated imports share one source and keep their own locations. Quoted paths resolve relative to the importing file.

The former `XLLC_BINDINGS_DIR` override has no effect. Neither the executable location nor the working directory supplies implicit headers. The Make variable `BINDINGS_DIR` selects the explicit tree passed by the compiler build.

An unregistered key produces `unknown_header`. When a header exists but a namespace reference requests a missing export, the diagnostic is `missing_import_export`. Explicit selections activate declarations even if unused. Namespace imports activate functions on use.

Run `make test TEST=native_explicit_bindings` for cache, activation, source ranges, reports and depfiles. Run `make test TEST=native_installed_bindings` to stage the executable and link a consumer outside the checkout with a local header and its implementation. The test also rejects implicit lookup and runs the [local archive example](#registering-application-headers) through both registration methods.

From the compiler root, run `make -C vendor/ll-libc abi XLLC="$PWD/build/xllc"` after building the compiler to check the pinned declarations against the host SDK.

## Logical binding keys

A provider declares one ecosystem and one key on its first meaningful line.
For example, save this interface as `interface.xlls`.

```llvm
&binding web <web/dom>
declare void @dom_text(i32, ptr, i32)
```

A consumer can select it with `&import <web/dom> { @dom_text }` and
`-I interface.xlls`. A marked include also registers the key. Both stages
match the bytes inside the brackets exactly. The component separator is
`/`. Each component contains one or more ASCII letters, digits, underscores
or hyphens. C keys require a final `.h`. Web keys may include that suffix.
`web/dom`, `web/DOM` and `web/dom.h` are three distinct keys.

The ecosystem belongs to the provider. Two registered files claiming
the same key conflict even across ecosystems. No path normalization or
suffix inference applies to registered keys. Use quotes to import a
relative source path. The web marker supplies declarations only.
The consumer still supplies the implementation and target toolchain.

## Registering application headers

The following project uses two functions from a local library and a constant from its interface. Start in an empty project directory with `xllc`, Clang and `llvm-ar` on your path.

Save the first interface as `acme`. Its first non-comment, nonblank line declares the identity. Use one unconditional `&binding c <key.h>` per C interface. The filename is independent of the key.

```llvm
&binding c <funky.h>
&const INPUT = 8
declare i32 @funky(i32)
```

Save the second interface as `output.xlls`. This file supplies all declarations for `<stdio.h>` in this compilation.

```llvm
&binding c <stdio.h>
declare i32 @finish(i32)
```

Save the consumer as `main.xlls`. An active marked include registers its header across the module. Each file that uses a name still selects it with an import.

```llvm
&include "acme"
&include "output.xlls"
&import <funky.h> { @funky, &INPUT }
&import <stdio.h> { @finish }

define i32 @main() {
    %value = @funky(&INPUT)
    %code = @finish(%value)
    &ret %code
}
```

Includes resolve relative to the including file. The compiler discovers registrations through active includes before resolving angle imports, so an import may precede the include. A marked include registers the interface without inserting its body. Ordinary includes and quoted imports retain their existing behavior.

### Build and inspect the consumer

Create the implementation and pass the archive explicitly at link time. A successful run exits with status 42.

```sh
printf '%s\n' 'int funky(int x) { return x * 5; }' 'int finish(int x) { return x + 2; }' > local.c
clang -c local.c -o local.o
llvm-ar rcs liblocal.a local.o
xllc inspect main.xlls --json
xllc build main.xlls --link-input liblocal.a -o app
./app
echo "$?"
```

In the module JSON, follow each import’s `provider_source` index into `sources`. Expect the canonical paths of `acme` and `output.xlls`.

To supply interfaces at build time, **remove the two include lines** and keep the imports. Repeat `-I PATH` or `-IPATH` for individual files or directories. Relative paths start in the invocation directory. Each explicitly named file must be readable and marked even when unused, regardless of its extension.

For a tree of application headers, run `xllc inspect --bindings -I vendor --json` and pass the same `-I vendor` to the build. Discovery descends into visible directories and considers regular `.xlls` files, including file symlinks. It skips nested directory links, special entries and unmarked helpers. An explicit directory link is followed. Overlapping trees share registrations. An invalid initial marker or a broken candidate link fails discovery even when the key is unused.

The compiler scans the initial marker and reads the full file on demand. A changed key or ecosystem produces `changed_binding`. Keep the marker stable during compilation and retry.

```sh
xllc inspect main.xlls -I acme -Ioutput.xlls --json
xllc inspect --bindings -I acme -Ioutput.xlls --json
xllc inspect --bindings stdio.h -Ioutput.xlls --source
xllc build main.xlls -I acme -Ioutput.xlls --link-input liblocal.a -o app
```

Standalone inspection lists explicit files and discovered trees. Use `--source` to retrieve the exact bytes for a diagnostic range. Use module inspection for headers registered through includes.

### Track changes with Make

For the flag-based version, put this rule in `Makefile` alongside the archive. Keep the registration list as a prerequisite so Make can run the first build. Changes to the list itself also require a rebuild, so the rule depends on the Makefile.

```make
bindings := acme output.xlls

app: main.xlls $(bindings) liblocal.a Makefile
	xllc build main.xlls $(addprefix -I,$(bindings)) --link-input liblocal.a --depfile app.d -o $@

-include app.d
```

The generated depfile records visited directories, every candidate file including unmarked helpers, explicit files and active includes. For the source version, restore the includes and remove the `bindings` variable and its two uses. Keep the archive as a link input and prerequisite.

### Resolve registration errors

- For `duplicate_binding`, compare both reported sites. Repeated flags, aliases and active includes of the same canonical file share one registration. The diagnostic points to both conflicting markers. If two different files claim one key, keep one provider or give one a distinct key and update its imports. Changing flag order cannot resolve a conflict.
- For `missing_import_export`, check the selected file. In this example, importing `@puts` from `<stdio.h>` fails. Supply the required declaration or choose a different provider for that key.
- For `unknown_header`, register the key with `-I FILE`, `-I DIRECTORY` or a marked `&include`. An incomplete tree supplies only its own keys.

## Maintaining the header inventory

In the libc repository, start every `.xlls` file under `bindings/` with one unconditional binding declaration after the license and any blank lines. For example, `bindings/sys/wait.xlls` declares `&binding c <sys/wait.h>` before any host guards. Each compiler reads the authored file directly.

For the maintained inventory, match the key to its relative path with `.h` replacing `.xlls`. Update both on rename. The [maintained inventory check](https://github.com/jacogr/xllc-bindings-libc/blob/63fba4032c8e957dca7db03f38758150ccec2e83/tools/bindings.py) rejects duplicate keys and ASCII case collisions. Registration itself uses the declared key independently of the filename.

Run `make test TEST=native_binding_metadata` for marker placement, exact ranges and diagnostics in both stages. Use `make test TEST=native_development` for build dependencies.

## Testing disk catalogues

The [internal loader](../src/catalogue/catalogue.xlls) opens the registered file for a logical key. For example, a file named `process.xlls` may declare `&binding c <sys/wait.h>`. Quoted paths resolve relative to the requesting source.

Imports share the ordinary source graph, parser and resolver. Each provider exposes the public names of its own include closure. The standalone loader probe uses an isolated snapshot to test caching without changing an already frozen module.

Run `make test TEST=native_catalogue` to build the [loader probe](../tests/native/catalogue.xlls) with both compilers. It exercises plain external LLVM declarations, including variadic functions, and applies `&export` mappings after collection. The probe calls the loader directly.

## Inspecting imports

Native `inspect` validates imports and qualified names after collecting the entire module. For example, save this source as `example.xlls` and run the command below from the repository root.

```llvm
@release = internal constant ptr libc::@free
&import <stdlib.h> as libc
```

```sh
build/xllc inspect example.xlls -I "${BINDINGS_DIR:-vendor/ll-libc/bindings}"
```

Quoted paths resolve relative to the file containing the import and need no environment setting. Each physical file supplies its own registrations. Several imports can contribute to one namespace when overlapping exports agree on the physical function and signature.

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
    ~result: i32 = foo::@process(~ctx, &z"hello")
    foo::@destroy(~ctx)
    &ret ~result
}
```

From the project directory, select the archive directly or ask the host linker to search for the library. Either command requires an ABI-compatible implementation.

```sh
xllc build src/main.xlls --link-input vendor/foo/lib/libfoo.a -o main
xllc build src/main.xlls -Lvendor/foo/lib -lfoo -o main
```

A catalogue can also contain declarations inline. An imported source can mix prototypes, definitions, types, constants and imports. `&include` composes ordinary source, and `&embed` incorporates bytes.

## Names and exports

Write the file-local namespace before the complete LLVM global, as in `libc::@malloc`. Keep both colons adjacent to the names. The namespace starts with an ASCII letter or underscore and continues with letters, digits or underscores. The suffix retains its sigil and can also name a type, constant or enum member. Qualified references resolve to the original physical declaration or literal value. Declare new names without a namespace.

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

Use standalone module-scope directives. Angle brackets select a registered binding by key. Quoted paths select a user catalogue relative to the importing source. Apply the existing include path rules to file requests, including nested includes relative to their own containing file. No C header search, macro expansion or host header parsing. Providers may contain ordinary XLLC source. An `&export @physical as @local` directive replaces a public name in the provider interface and preserves its LLVM spelling. Private and internal names cannot be exported. A nested import never contributes to that public interface.

Every eligible declaration is exposed under its physical name by default. `&export @physical as @local` replaces only that entry. It refers to the declaration's original name regardless of order. Other declarations retain their default names. In the example `foo::@create` refers to `@foo_create`, `foo::@foo_version` remains available, and `foo::@foo_create` is unavailable. Diagnose unknown mapping targets, contradictory mappings and collisions with default names. Do not generate wrappers, LLVM aliases, renamed definitions or symbol mangling. Namespace imports require qualified lookup.

Native discovery also records explicit selections and empty registrations for either provider spelling. Each entry is one sigil-bearing name. Separate entries with commas, optionally ending with a trailing comma. Lists can span lines and contain comments. Select enum members individually. Wildcards, per-entry aliases and nested namespaces are invalid.

```llvm
&import <stdlib.h> { @malloc, @free }
&import "helpers.xlls" {}
```

These forms load the provider and appear in the [inspection inventory](tooling.md#import-inventory). An explicit selection binds the exact exposed name in that physical file and activates its external declaration even without a use. A mapped name works in shorthand calls, native calls and address operands. Duplicate selections require the same physical function and exact source signature. Use separate namespaces for distinct pointer annotations. Empty braces grant no names. Every retained definition and initializer still participates and can activate an external declaration it uses. Qualified types such as `lexer::%Token`, constants such as `lexer::&Size` and individual members such as `lexer::&Code::One` resolve in the registering file.

A namespace belongs to the physical source containing the directive and is visible throughout that file, including before the directive. It never leaks to the including file, included files or siblings. Repeating an identical registration is harmless. Several catalogues may contribute to a namespace. A second source can import stdlib.h as `mem`, use `mem::@free` and share the same declaration as `libc::@free`. A source may bind the same catalogue under several names. Preserve ordinary module-wide visibility for explicit LLVM declarations and definitions.

## Discovery and lowering

1. Share [immutable inputs](inputs.md) and canonical file resolution. After selecting the target-specific header path or resolving a quoted path from the requester, use the canonical source ID as the catalogue root. Both spellings share one interface when they resolve to the same file. Each registration retains its own directive, spelling and local namespace. Distinct roots keep separate declaration and export tables even when they include the same fragment. Visit a shared file once and reuse its declarations across all applicable public interfaces. Retain the physical origin of each declaration, including those from nested fragments.
2. Collect source-local registrations as ordered rows containing source ID, namespace or explicit selections, provider ID and directive span. Linear search suffices initially. During pass 1 retain spans of qualified references in headers, bodies and global operands. Resolve after collecting registrations and explicit declarations. Preserve the shallow inspection scan. Skip comments, strings and quoted identifiers. `@libc.free` and `@"libc::free"` remain ordinary LLVM names.
3. Look up the exposed name only among that source's registered providers. Reject unknown namespaces, missing exports and ambiguous physical targets at the use, with related sites and a suggested import or rename. When several providers expose the same name for one compatible physical symbol, retain every matching registration in local import order. Validate the entire match set before activating any provider for this use. Distinct namespaces can expose different physical functions with the same short name.
4. Register definitions before activating external declarations by physical symbol. Reuse an existing compatible declaration, or create one external declaration in deterministic first-use order. Preserve the original ABI and authored attributes. Compare lowered result, parameters, variadic flag, calling convention and ABI-relevant attributes. Reject uncertain compatibility, conflicting managed contracts, incompatible declarations and occupied names including unrelated internal definitions or globals. Report both origins. The conflict data also identifies the activating operand or selection through `activation_path`, `activation_start` and `activation_end`. An inactive external never reserves a module name.
5. Independent namespaces may supply different pointer annotations on plain fixed-arity external declarations with identical lowered scalar and pointer types. Keep exact source matching for a shared namespace and for definitions. Pass 2 lowers the selected physical header once and uses each provider’s source signature for shorthand calls. In native operands replace only the qualified identifier through the mapped edit stack. A function pointer, callback argument, comparison, global initializer or native variadic call selects the same underlying symbol. Preserve native call arguments and attributes. A retained provider operand can activate an external in its include closure. Leave indirect calls and C variadic promotions to explicit LLVM.

```llvm
; Representative operands within a function that imports libc.
~release: ptr = libc::@free
call void @register_cleanup(ptr libc::@free)
%same = icmp eq ptr %callback, libc::@free
call i32 (ptr, ...) libc::@printf(ptr &z"%d\0A", i32 42)
```

## Linking and provenance

The build supplies the implementation. Remove legacy `&link` and `&link file` directives, including those in nested fragments. Pass [link arguments](driver.md#output-and-tool-selection) explicitly when building an executable. Moving an archive requires changing only the build command. Relative link paths start at the command working directory.

Repeated imports, shared declarations and callback addresses have no effect on the link command. Put each archive after the objects that reference it. Repeat libraries where the host linker requires another search. Inspection, checking and non-executable builds need no implementation archive.

Successful inspection includes an [ordered import inventory](tooling.md#import-inventory). Each registration shows how many exports are available and which names the source actually uses. Follow the binding locations to the first qualified reference, original LLVM declaration, explicit mapping and selected module declaration. A provider with no selected names still has a registration. Run `make test TEST=native_inspect_imports` to check text and JSON navigation.

For example, the following fields summarize the allocator registration when a callback takes the address of `free` before a call to `malloc`. The full row also includes the current export count, source ranges, the provider source and individual bindings.

```json
{"source":0,"namespace":"libc","header":"stdlib.h","symbols":["free","malloc"]}
```

[Reports and depfiles](inputs.md#reports-and-make) record every on-disk catalogue and included fragment read, even when unused. [Command reports](driver.md#version-2-command-reports) list explicit object and archive dependencies in `link_inputs` and retain the actual link invocation. Run `make test TEST=native_catalogue_report` to compare source inventories and Make dependencies.

## Packaging comparison

**Original C5 recommendation.** The pilot retained the disk provider. It already handles guarded includes and preserves paths for tools. The embedded prototype removes one deployment file and saves about 52–64 microseconds per fresh lookup in this experiment. A catalogue is already cached within a compilation. These measurements do not establish an end-to-end compiler speedup. Revisit bundling if shipping a separate bindings directory proves costly, after defining versioning, virtual include resolution and diagnostic source access for each supported target.

### Historical probes

The disk probe loaded `stdlib.xlls` through the catalogue loader. The prototype embedded the same leaf in a separate executable. Both probes were retired with [X11](https://github.com/jacogr/xllc/issues/739).

| Property | Disk | Embedded prototype |
|---|---|---|
| Targets | 64-bit Darwin and Linux, including the guarded scanner fixtures | Same stdlib declarations only. No nested includes, target selection inside the payload or cross-compilation |
| Build and bootstrap | Ordinary source includes suffice for the loader. The leaf is absent from the probe build dependencies | The native compiler reads the leaf through `&embed`. Its build report lists the asset and its depfile tracks edits |
| Deployment and consumer inputs | Install the bindings directory. Consumers read and track the canonical leaf, so an edit takes effect on the next invocation | The probe works after deletion of the leaf and adds no consumer file. Updating it requires rebuilding and redistributing the binary |
| Diagnostics | A missing file fails lookup. The parser names the physical file | The parser names `builtin/v1/stdlib.xlls`. A malformed export produces the same `unknown_export` at line 2, column 9 after rebuilding |

The [slice fixture](../tests/fixtures/inventory/table.xlls) continues to exercise ordinary embedded assets independently of header registration.

### Measurements

These historical samples used the original 246-byte allocator leaf before adding `@exit`. They used macOS arm64, Python 3.14.2 and Clang `-O2` on native bitcode. Each number is the median of 11 timed batches after one warm-up batch, divided by 1,000 fresh contexts per batch. Each context loads, indexes, parses, selects `@malloc` and frees its state. Each batch includes one process launch and one output. Disk reads use a warm filesystem cache.

| LLVM | Disk executable | With bundle | Disk per load | Bundle per load |
|---|---:|---:|---:|---:|
| 16.0.6 | 101,256 B | 101,288 B | 58.95 µs | 6.66 µs |
| 22.1.8 | 101,224 B | 101,288 B | 69.72 µs | 6.03 µs |

Both executables retain the disk loader. The 32 B and 64 B increases reflect final linked file sizes, including alignment and optimizer effects. They do not predict growth for a full catalogue set. The test places the disk leaf in a temporary directory with spaces and uses an absolute path. Filesystem layout, cache state and process startup affect the timings.

## Original pilot boundaries

The [adoption plan](bindings-plan.md) supersedes these initial restrictions in stages.

The pilot used ordinary includes. The compiler now uses explicit brace imports from the maintained headers. The [bootstrap](bootstrap.md) resolves these through the same explicit `BINDINGS_DIR` selection as both native translations. A previous compiler binary is unnecessary.

Defer external globals, qualified type and constant imports, layout-sensitive records, implementation-module exports and automatic renaming of local definitions. A later separate Clang-based generator could translate vendor headers into reviewable .ll declarations plus .xlls mappings for a chosen target, include path and defines. Check ABI lowering and unsupported macros, inline functions and layouts explicitly. Use a C wrapper when necessary. Generating bindings and parsing arbitrary C headers are outside the initial compiler track.
