<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Repository workflow

- Use `master` as the default branch and the base for pull requests.
- Use Conventional Commits for every commit subject and pull request title. Use `type: description` or `type(scope): description`, for example `docs: define repository workflow`.
- After the initial commit, make all changes on a separate branch and submit them through a pull request. Never push directly to `master`.
- Work only in your assigned folders. Use the assigned checkout as your working repository; do not substitute a temporary checkout or an unassigned worktree. Keep build output, scratch files, logs, and current delivery records in that checkout's `build/` directory.

## Use inspect first

Start with the [local compiler](docs/tooling.md) for questions about XLLC source. Run `make build` if it is missing or stale. Use the relevant module root so the compiler sees the same dependencies as the build.

- Use `build/xllc inspect src/xllc.xlls --json` for declarations, signatures, types, source locations and direct dependency `edges`.
- Use `build/xllc inspect src/xllc.xlls --usage --json` for resolved cross-file uses and their origins. Omit `--json` for text. An absent use alone does not establish that a dependency can be removed.
- Use `build/xllc inspect src/xllc.xlls --refs @cli.usage --json` for references including repeated and same-file calls. Substitute the target function, type, alias, constant or enum member. Quote names containing `&`.
- Use `rg` for text searches, implementation details and cross-checks.

When inspection cannot answer a relevant question or gives a misleading answer, continue with a fallback. Agents have standing permission to log reproducible `inspect` gaps directly in this repository without asking the user first. Search existing GitHub issues before filing. Add new evidence to a matching issue or open a focused issue with the question, exact command, expected and observed results, fallback and a verification case. When fixing the gap, repeat the original query and check the answer against the source.

## Copyright headers

- Start xllc source and fixtures with a copyright header
  `; Copyright (c) 2026 xllc contributors` and
  `; SPDX-License-Identifier: MIT OR Apache-2.0`, in that order.
- Start other checked-in files with the same notices in their own comment syntax.
- Keep a shebang on the first line when present. Preserve the archived license texts verbatim.
