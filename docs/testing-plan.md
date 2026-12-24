<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Test suite

The [fixture guide](tooling.md#shared-tests) defines the format. A contributor adding a compiler case should only need the program, its inputs and its expectations. The [runner](../tests/run.py) must also work outside this checkout against unrelated programs. The [runner fixtures](../tests/suite/runner) use ordinary command-line tools.

## Discovery, ownership and prerequisites

Make builds the local compiler and passes paths to the runner. A manifest records explicit command arguments and expected observations. The runner discovers manifests, schedules independent cases, runs commands, compares bytes or JSON and preserves failures. It has no project imports, program generators, validator hooks or compiler-specific assertions. A case may call the Python bootstrap as the program under test.

Keep the test readable from one directory. Reuse an existing source when several commands exercise the same input. Put expensive preparation and its consumers in one case. A separate case must work on its own in a clean directory. Do not write to the checkout or fixtures. Do not embed setup scripts in command arguments.

## Where to add a regression

| Behavior | Examples |
|---|---|
| Parsing, storage, control flow and operands | [Execution](../tests/suite/language), [diagnostics](../tests/suite/errors) |
| Generic calls, arrays and integer ABI | [Generics](../tests/suite/generics), [callbacks](../tests/suite/callbacks) |
| Ownership, transfers, traits and cleanup | [Lifetime](../tests/suite/lifetime) |
| Includes, bindings and inspection | [Modules](../tests/suite/modules), [diamond](../tests/suite/diamond), [assets](../tests/suite/assets) |
| CLI, targets, reports and publication | [Driver](../tests/suite/driver) |
| Native data structures and byte handling | [Library](../tests/suite/library), [internals](../tests/suite/internals) |
| Generation parity and independent compilation | [Self-hosting](../tests/suite/selfhost) |

## Coverage boundaries

The [previous suite](https://github.com/jacogr/xllc/tree/a37130283a5be13e72a49fdf81e29e9eabdad48b/tests) and [original plan](https://github.com/jacogr/xllc/blob/a37130283a5be13e72a49fdf81e29e9eabdad48b/docs/testing-plan.md) are available for comparison. Case counts do not measure equivalent coverage.

- Replaced internal bootstrap function calls and source templates with complete files passed to the public commands. Selected diagnostics pin source byte ranges directly. The old exhaustive spelling, renderer, repeated generation and stress matrices are not all represented.
- The [clean archive rehearsal](tooling.md#external-binding-rehearsal) checks missing headers, a changed external catalogue, rebuilding, Make freshness and bitcode identity. It does not cover every previous timestamp, tool replacement, interrupted build, symlink or FIFO fault.
- [Release verification](distribution.md) exercises the installed package separately. The former mocked nightly publication, rollback and retention checks and the benchmark accounting unit checks have no equivalent in this suite.
- The Wasm cases exercise compilation and a failed link plan. A successful Wasm link needs the [external tools](tooling.md#explicit-targets). The trait context case uses separately compiled modules with the interpreter. Dynamic loading remains outside that case.
- The [libc repository](https://github.com/jacogr/xllc-bindings-libc) owns catalogue completeness. Compiler cases check registration, activation and representative ABI contracts.

Restore a missing behavior with the smallest observable reproduction. For fault injection that genuinely needs a separate tool, describe the defect and assess the tool separately. Do not add a per-test Python escape hatch.
