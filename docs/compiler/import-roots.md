<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Named source roots

This plan lets a build choose where a library lives. See the [language reference](../language.md#source-inclusion) for shipped syntax.

```sh
xllc build app.xlls -I vendor/ll-libc/bindings -I lib=vendor/xllc-lib/lib -Icodecs=codecs
```

```llvm
&import <lib:array.xlls> { %Array, @array.reserve }
&import <stdlib.h> { @free }
&include <codecs:common.xlls>
```

Moving the codecs into a submodule changes one argument to `-Icodecs=vendor/jam-codecs`. Inside that library, a quoted path still resolves from the physical file containing it. The library need not know which name its consumer chose.

## Resolution

| Request | Lookup |
| --- | --- |
| `"../slice.xlls"` | Relative to the containing file |
| `<stdlib.h>` or `<web/dom>` | Existing [binding registry](../bindings.md) for imports |
| `<lib:memory/arena.xlls>` | File under the named directory for imports or includes |

Accept both joined and separate `-I` arguments. Split at the first `=` when the prefix matches `[A-Za-z][A-Za-z0-9_-]*`. Names are case-sensitive. Use `-I ./a=b` for a literal binding path named `a=b`. Resolve the directory from the invocation working directory. Require a nonempty path to an existing directory. The directory itself may be empty. Repeating the same name and canonical directory is harmless. Diagnose conflicting mappings with both paths.

Keep a small list of name and directory pairs in the native compiler and a dictionary in the bootstrap. Registering a root performs no recursive discovery. Ordinary binding files and directories keep their current behavior. A named root does not supply entries to `inspect --bindings`.

For an active named request, split on the first colon and require a nonempty relative filename. Resolve the path from the registered directory using ordinary source loading. For example, `<lib:../sibling.xlls>` selects a file in the parent directory. Reject absolute paths after the colon. Use the exact path without guessing extensions or searching other roots. An unknown root should suggest the matching `-I name=directory` option. For a missing file show the original expression and attempted path. Skip resolution inside inactive guards.

Keep the original directive and source span. An import still selects symbols or a native namespace. An include still composes sources. Preserve [visibility and source identity](modules.md) even when multiple names or relative paths reach one file. Inspection and depfiles use the existing physical source inventory. Only the files read through the mapping become source dependencies. Leave `&binding` and `&embed` unchanged.

## Delivery

1. [NR1](https://github.com/jacogr/xllc/issues/1153) adds bootstrap support for brace imports and includes. Exercise both path forms alongside existing bindings.
2. [NR2](https://github.com/jacogr/xllc/issues/1154) implements native resolution and updates the public references. Compare the shared fixtures across stages and check namespace imports, guards, diagnostics and dependency identity before migration.
3. [NR3](https://github.com/jacogr/xllc/issues/1155) changes compiler imports to `<lib:…>`. Default `LIB_DIR` to `vendor/xllc-lib/lib` and pass `-I "lib=$LIB_DIR"` independently of `BINDINGS_DIR` to every generation and direct compiler-source invocation. Record the mapping in Make settings. Verify a clean build and bitcode identity, then change only `LIB_DIR` to a relocated copy and check the rebuild, inspection and depfile.

Complete adoption before the [stage directory move](https://github.com/jacogr/xllc/issues/1147). That move remains last in the active queue.
