<!--
Copyright (c) 2026 xllc contributors
SPDX-License-Identifier: MIT OR Apache-2.0
-->

# Nightly retention and recovery

[nightly.py](../../tools/nightly.py) shares the selection and retention policy between [publication](../distribution.md#publication-and-recovery), maintenance and offline inventories.

## One decision per snapshot

A workflow requests a pinned commit. Native verification establishes which releases are eligible. The `nightly/version.txt` asset selects one for consumers. These facts can disagree after an interruption. In particular, a pointer matching the requested version does not prove that the newest verified release is selected.

Keep inventory collection, decisions and GitHub writes separate. One shared policy returns the next permitted action. After a successful mutation, read the affected state again before deciding what comes next. Stop on failure, inconsistent evidence or lack of progress. Never replay a saved plan against a live repository.

| Command | Purpose |
|---|---|
| `python3 tools/nightly.py plan FILE` | Read a static inventory, emit one JSON decision and exit. Invalid input fails with a diagnostic. No credentials, Git checkout, network, build or writes. |
| `python3 tools/nightly.py maintain --dry-run` | Collect live facts read-only and show the next maintenance decision. |
| `python3 tools/nightly.py maintain` | Repair the selected version and retire eligible releases. Requires an explicit repository and authenticated write access. Independent of a build request, CI artifacts and local version files. |

Use **Run workflow** on `master` in the [nightly workflow](../../.github/workflows/nightly.yml). With `maintenance_only` checked, the job runs standalone maintenance and skips publication, native jobs and promotion. The default manual run and the daily schedule publish normally. Both modes use the same `nightly-publication` concurrency group.

## Publication checks

The publisher waits up to 30 minutes for the exact master push, following the first matching run ID. It verifies all three CI packages before filling missing draft files. Published files are immutable. Each matrix job checks its anonymous downloads and runs the relocated consumer. Only then does it emit a result bound to its platform, commit, CI run, release ID and the six CI digests. Finalization checks the original CI run again, requires all three results and rechecks the public assets and tag before changing the title. A fresh inventory must confirm promotion before pointer repair.

If polling times out or an API read fails, inspect the pinned run and use a read-only preview before retrying. Failed or expired CI artifacts block pending candidates. An already verified release can still repair the pointer and retire older releases. A rerun cannot turn a changed public package into an approved one. Investigate any identity or digest mismatch before proceeding.

## Standalone maintenance

Use an authenticated GitHub CLI account that can see drafts. Preview the repository first.

```sh
python3 tools/nightly.py maintain --dry-run --repo jacogr/xllc
```

Add `--snapshot` only with `--dry-run` to include the inventory for offline inspection. It can contain private draft metadata. The preview reports the next decision and API read counts. It requires neither build files nor a requested commit.

**Removing `--dry-run` enables writes.** With write access, run `python3 tools/nightly.py maintain --repo jacogr/xllc` only when no other publisher can overlap. A local command cannot acquire the Actions concurrency group. Workflow maintenance must use the existing `nightly-publication` group. The command collects fresh evidence and accepts no plan file. It can repair the rolling pointer and delete eligible releases and their public tags. It never uploads compiler packages or promotes candidates.

The command attempts one selection, reads back the exact version line, then processes at most the initial cleanup list. Each retirement requires fresh evidence. An error stops the invocation. Run another preview before retrying.

- If pointer replacement fails after the previous bytes were saved, the command tries once to restore them into the same empty slot. It reports failure even after a successful restore. An interruption can leave the asset missing. If the preview identifies the expected verified head, retry maintenance under exclusive access. An interrupted first publication can also leave a private rolling release.
- If readback fails, check the rolling release and its single `version.txt` asset. Resolve unreadable or dangling data and conflicting identities before retrying. Never infer the selection from the rolling tag's commit.
- If a public release disappears but its tag remains, inspect the tag and any new owner separately. Maintenance cannot infer ownership of an orphan ref. It never deletes a draft's tag.

## Inventory and ordering

Use GitHub release fields directly. Include drafts, release IDs, tags, names, targets, publication dates, producer notes, prerelease flags and assets. Record pointer contents separately from asset metadata, actual tag targets separately from release targets, and ancestry facts between full commit IDs. Distinguish an observed missing asset from a failed read. An optional pinned request and CI or verification evidence extend the inventory for publication. Offline facts can exercise decisions but cannot authorize live writes.

Validate the producer identity, version and full SHA, public tag target and exact three archive/checksum pairs before selecting a verified release. Exclude unrelated releases. Treat a conflicting reserved identity, a populated dangling pointer, an incomplete selected candidate or an ambiguous verified head as an error. If there is no verified release and no pointer, maintenance is done.

Select the unique verified descendant of all other verified releases. Use Git history for ordering. A timestamp, release ID or lexical version cannot establish descent. Prefer local ancestry checks when history is complete. Fall back to the existing comparison API for missing history or fail with the missing fact. Compare a running candidate against the remaining heads and confirm dominance, avoiding all-pairs queries. Keep the requested SHA pinned throughout.

## Recovery example

A, B and C are successive commits. A is selected. B passed verification and was promoted, but the pointer upload failed. C has no release. With no excess releases, the decisions are as follows.

| Request | First action | After confirmed readback of B |
|---|---|---|
| A | Select B | Skip the older request |
| B | Select B | Done, even if CI artifacts expired |
| C | Select B | Publish C once its pinned CI is eligible |
| Maintenance only | Select B | Done |

If the pointer is missing, recover from the verified inventory. If B is still pending, it cannot displace A. A new request must never cause a rollback to A.

## Actions and evidence

- `select` repairs missing or stale pointer bytes before considering another publication or retiring any release. Save the previous version before replacement. Attempt restoration if the upload fails, report failure and stop. Read back the exact new version before cleanup.
- `skip` ends a superseded request. A divergent request fails with a diagnostic and cannot produce `skip` or `publish`.
- `publish` creates a candidate or resumes a private pending draft. Follow the exact master push CI run for the requested SHA. Keep waiting, retries and deadlines in the executor. Validate all six assets against CI before making a draft public.
- `verify` hands the immutable pending assets to the three existing native jobs. Reject a changed public asset set. A pending title alone never permits promotion.
- `promote` requires successful native checks bound to this SHA and digest set. Recheck the public tag and assets in finalization, promote the title and refresh the inventory.
- `retire` lists eligible release identities only after confirmed selection. Preserve the selected release and the 13 newest verified predecessors by descending publication time, then descending release ID. Remove pending drafts or public candidates only when strictly superseded. Preserve stable, unrelated, newer and divergent pending releases. Recheck pointer and each identity before deletion. Delete drafts by release ID alone. A public release requires its tag to still match its target.
- `done` means no work remains. Standalone maintenance accepts only `select`, `retire` and `done`. It can repair a pointer, but cannot create or promote a candidate.

## Delivery and review

| Issue | Scope | Start |
|---|---|---|
| [NR1](https://github.com/jacogr/xllc/issues/909) | Offline selection, retention and static inventories | Independent of T6h |
| [NR2](https://github.com/jacogr/xllc/issues/910) | Pinned publication decisions and retry snapshots | After NR1 |
| [NR3](https://github.com/jacogr/xllc/issues/911) | Read-only collection and live preview | After the NR1–NR2 policy review |
| [NR4](https://github.com/jacogr/xllc/issues/912) | Standalone maintenance and guarded writes | After NR3 preview review |
| [NR5](https://github.com/jacogr/xllc/issues/913) | Workflow integration, maintenance dispatch and operating instructions | After NR4 |

Use complete JSON files under `tests/suite/nightly/` and [ordinary TSV assertions](../tooling.md#add-an-ordinary-case). Check exact retirement arrays, protected identities, the 14/15 cutoff, tied dates, pointer loss, failed replacement snapshots, stalled drafts, changed assets and superseded requests. Keep the runner unchanged. Avoid mocked GitHub calls, generated inventories at test time and live mutation tests.

After integration, inspect the first ordinary scheduled run. For publication, compare the pinned revision and CI run with the three consumer jobs and final promotion. For a verified retry, confirm that no native checks were requested. Read `version.txt` again, compare it with the verified head and check retained releases against the preview. Do not force publication to exercise recovery. Static snapshots establish decisions at interruption points. Network failures, actual pointer restoration and races between independent API calls still require operational review.
