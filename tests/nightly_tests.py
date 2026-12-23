# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Exercise publication recovery without a release token or network access."""

import json
import os
import sys
from unittest import TestCase, mock


def check_recovery():
	"""Simulate interruption, verification failure, retry and an unchanged master."""
	sha = "a" * 40
	digests = {str(i): str(i) for i in range(6)}
	with mock.patch.dict(os.environ, GITHUB_SHA=sha, GITHUB_REPOSITORY="test/xllc",
			DIGESTS=json.dumps(digests)), mock.patch.object(sys, "path", ["tools", *sys.path]):
		import nightly
		check = TestCase()
		item = {"draft": True, "assets": []}
		with mock.patch.object(nightly, "gh", return_value=sha) as gh, mock.patch.object(
				nightly, "release", return_value=item):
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
			item["assets"][0]["digest"] = digests["0"]
			nightly.finalize()
			gh.assert_called_with("release", "edit", nightly.TAG, "--title", nightly.VERIFIED, "--latest=false")

			# No artifact access on an unchanged head, even after CI retention expires.
			item.update(name=nightly.VERIFIED)
			gh.reset_mock()
			nightly.publish()
			check.assertEqual(gh.call_count, 1)
			gh.return_value = "b" * 40
			with check.assertRaisesRegex(ValueError, "advanced"):
				nightly.publish()
