# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise publication recovery without a release token or network access."""

import json
import os
from pathlib import Path
import subprocess
import sys
from unittest import TestCase, mock


def check_recovery():
	"""Simulate interruption, verification failure, retry and an unchanged master."""
	sha = "a" * 40
	with mock.patch.dict(os.environ, GITHUB_SHA=sha, GITHUB_REPOSITORY="test/xllc"), mock.patch.object(sys, "path", ["tools", *sys.path]):
		import nightly
		check = TestCase()
		digests = {nightly.archive_name(host) + ext: host for host in nightly.PLATFORMS
			for ext in ("", ".sha256")}
		os.environ["DIGESTS"] = json.dumps(digests)
		item = {"target_commitish": sha, "prerelease": True, "draft": True, "name": nightly.PENDING, "assets": []}
		with mock.patch.object(nightly, "gh", return_value=sha) as gh, mock.patch.object(
				nightly, "release", return_value=item), mock.patch.object(
				nightly, "inventory", return_value={nightly.TAG: item}), mock.patch.object(
				nightly, "update_pointer") as pointer:
			# An incomplete upload must never publish the draft.
			with check.assertRaisesRegex(ValueError, "incomplete"):
				nightly.stage(item, "1", digests, digests)
			check.assertFalse(any(c.args[:2] == ("release", "edit") for c in gh.call_args_list))

			# Once public, retries can verify the same bytes but cannot replace them.
			item.update(draft=False, name=nightly.PENDING,
				assets=[{"name": k, "digest": v} for k, v in digests.items()])
			gh.reset_mock()
			nightly.stage(item, "1", digests, digests)
			check.assertTrue(all(c.args[0] == "api" for c in gh.call_args_list))
			item["assets"][0]["digest"] = "changed"
			with check.assertRaisesRegex(ValueError, "changed"):
				nightly.finalize()
			item["assets"][0]["digest"] = digests[item["assets"][0]["name"]]
			with mock.patch.object(nightly, "maintain") as maintenance:
				nightly.finalize()
				maintenance.assert_called_once()
			gh.assert_called_with("release", "edit", nightly.TAG, "--title", nightly.VERIFIED, "--latest=false")

			# No artifact access on an unchanged head, even after CI retention expires.
			item.update(name=nightly.VERIFIED)
			gh.reset_mock()
			nightly.publish()
			pointer.assert_called_once_with(None)
			# A mismatched tag or missing assets must fail without fetching CI artifacts.
			gh.side_effect = ["b" * 40]
			with check.assertRaisesRegex(ValueError, "tag target"):
				nightly.publish()
			gh.side_effect = None
			item["assets"].clear()
			with check.assertRaisesRegex(ValueError, "incomplete"):
				nightly.publish()
			# A draft with a verified title must never be published on retry.
			item["draft"] = True
			with check.assertRaisesRegex(ValueError, "missing public"):
				nightly.publish()
			with check.assertRaisesRegex(ValueError, "draft title"):
				nightly.stage(item, "1", digests, digests)
			check.assertTrue(all(c.args[0] == "api" for c in gh.call_args_list))
			check.assertFalse(any("/commits/master" in arg for call in gh.call_args_list for arg in call.args))
		check_snapshot(nightly, check)
		check_retention(nightly, check)


def check_retention(nightly, check):
	"""Exercise the 14-build cutoff, including a tie and a protected current tag."""
	items = {}
	for i in range(16):
		# Give all releases the same publication date to force a deterministic tie break.
		sha = f"{i:07x}" + "0" * 33
		version = "0.0.260101.0000-" + sha[:7]
		tag = "nightly-" + version
		items[tag] = dict(tag_name=tag, name="Nightly " + version, id=i, draft=False,
			prerelease=True, target_commitish=sha, published_at="2026-01-01T00:00:00Z",
			body=f"Source {sha} · [CI packages](url)")
	rows = list(items.values())
	rows[0]["prerelease"] = False
	rows[1]["name"] = "Pending native checks " + rows[1]["tag_name"][8:]
	items["nightly"] = {"name": nightly.POINTER}
	with mock.patch.object(nightly, "TAG", rows[2]["tag_name"]), mock.patch.object(
			nightly, "ancestry", return_value="ahead") as ancestry:
		check.assertEqual([r["id"] for r in nightly.retirement(items)], [1])
		# Both public and draft candidates survive older and unrelated retries.
		for status in ("behind", "diverged"):
			ancestry.return_value = status
			for draft in (False, True):
				rows[1]["draft"] = draft
				check.assertEqual(list(nightly.retirement(items)), [])
		ancestry.return_value = "ahead"
		rows[0]["prerelease"] = True
		check.assertEqual([r["id"] for r in nightly.retirement(items)], [1, 0])

	# Simulate a failed replacement after GitHub has removed the previous asset.
	previous = "0.0.260101.0000-abcdef0"
	uploads = []

	def fail_once(*args):
		"""Collect the attempted pointer bytes and permit only the recovery upload."""
		if args[1] == "download":
			return previous
		uploads.append(Path(args[3]).read_text())
		if len(uploads) == 1:
			raise subprocess.CalledProcessError(1, args)

	pointer = dict(name=nightly.POINTER, prerelease=True, draft=False,
		assets=[dict(name="version.txt", digest="old")])
	with mock.patch.object(nightly, "gh", side_effect=fail_once):
		with check.assertRaises(subprocess.CalledProcessError):
			nightly.update_pointer(pointer)
	check.assertEqual(uploads, [nightly.VERSION + "\n", previous + "\n"])

def check_snapshot(nightly, check):
	"""Keep one push selected through CI registration, execution and later merges."""
	run = dict(id=42, head_sha=nightly.SHA, head_branch="master", event="push", status="in_progress")
	done = dict(run, status="completed", conclusion="success")
	with mock.patch.object(nightly, "gh") as gh, mock.patch.object(nightly.time, "sleep"):
		# A newer push cannot change the run being watched.
		gh.side_effect = [json.dumps({"workflow_runs": []}), json.dumps({"workflow_runs": [run]}), json.dumps(done)]
		check.assertEqual(nightly.ci_run(), "42")
		check.assertIn("head_sha=" + nightly.SHA, gh.call_args_list[0].args[1])
		gh.assert_called_with("api", nightly.API + "/actions/runs/42")
		for invalid in (dict(done, head_sha="b" * 40), dict(done, conclusion="failure")):
			# A different revision or failed CI must block publication.
			gh.side_effect = [json.dumps({"workflow_runs": [invalid]})]
			with check.assertRaises(ValueError):
				nightly.ci_run()

		# A retry of an older snapshot cannot move the verified pointer backwards.
		items = {"nightly": {"assets": [1], "draft": False},
			"nightly-v": dict(name="Nightly v", prerelease=True, draft=False, target_commitish="b" * 40)}
		for status in ("ahead", "behind"):
			gh.side_effect = ["v", status]
			check.assertEqual(nightly.superseded(items), status == "behind")
			check.assertTrue(gh.call_args.args[1].endswith("b" * 40 + "..." + nightly.SHA))

		# Missing pointer bytes cannot let an old retry roll back a verified descendant.
		items["nightly"]["assets"] = []
		with mock.patch.object(nightly, "inventory", return_value=items):
			gh.side_effect = ["behind"]
			nightly.publish()
			gh.side_effect = ["diverged"]
			with check.assertRaisesRegex(ValueError, "ancestry"):
				nightly.publish()
			gh.side_effect = ["ahead"]
			check.assertFalse(nightly.superseded(items))
