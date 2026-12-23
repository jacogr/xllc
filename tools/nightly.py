# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Publish one versioned prerelease from an exact, successful master CI run."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from verify_package import PLATFORMS

SHA = os.environ["GITHUB_SHA"]
REPO = os.environ["GITHUB_REPOSITORY"]
TAG = "nightly-" + SHA
PENDING = "Pending native checks " + TAG
VERIFIED = "Verified " + TAG
API = "repos/" + REPO


def gh(*args):
	"""Use the workflow token only in the two publication jobs."""
	return subprocess.check_output(["gh", *args], text=True).strip()


def current():
	"""Fail closed if master advanced while jobs were queued or checking downloads."""
	if gh("api", API + "/commits/master", "--jq", ".sha") != SHA:
		# Keep a queued or delayed run from publishing a superseded revision.
		raise ValueError("master advanced, dispatch a new nightly")


def release():
	"""Include drafts so interrupted uploads can resume before the tag exists."""
	query = f'.[] | select(.tag_name == "{TAG}")'
	raw = gh("api", API + "/releases?per_page=100", "--paginate", "--jq", query)
	if not raw:
		# No matching draft or published release exists.
		return None
	item = json.loads(raw)
	if (item["target_commitish"] != SHA or not item["prerelease"]
			or item["name"] not in (PENDING, VERIFIED)):
		# Never take over an unrelated release sharing this tag.
		raise ValueError("unexpected nightly release identity")
	return item


def archive_name(platform):
	"""Use the checkout version for both discovery and anonymous download."""
	return f"xllc-0.0.{Path('build/version.txt').read_text().strip()}-{platform}.tar.gz"


def check_assets(item, digests=None):
	"""Require the exact package pairs even after CI digests expire."""
	assets = item["assets"]
	expected = {archive_name(host) + suffix for host in PLATFORMS for suffix in ("", ".sha256")}
	if len(assets) != len(expected) or {a["name"] for a in assets} != expected:
		# A verified title alone cannot establish that the set is still complete.
		raise ValueError("nightly asset set changed or incomplete")
	if digests is not None and {a["name"]: a["digest"] for a in assets} != digests:
		# Reject omissions, duplicates and changes before promoting the set.
		raise ValueError("nightly asset set changed or incomplete")


def publish():
	"""Resume drafts, recheck pending releases and skip an already verified revision."""
	current()
	item = release()
	if item and item["name"] == VERIFIED:
		# Avoid depending on expired CI artifacts for unchanged revisions.
		check_public(item)
		print("Already verified", TAG)
		return
	runs = json.loads(gh("api", API + "/actions/workflows/ci.yml/runs"
		f"?branch=master&event=push&head_sha={SHA}&per_page=1"))["workflow_runs"]
	if not runs or runs[0]["head_sha"] != SHA or runs[0]["conclusion"] != "success":
		# Never fall back to an older green run.
		raise ValueError("wait for a successful master CI push at " + SHA)
	run = str(runs[0]["id"])
	root = Path("build/nightly")
	root.mkdir()
	gh("run", "download", run, "--pattern", "xllc-*", "--dir", str(root))
	subprocess.run([sys.executable, "tools/verify_package.py", SHA, "--set", root], check=True)
	files = sorted(root.glob("*/*"))
	digests = {p.name: "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
	stage(item, run, files, digests)
	with open(os.environ["GITHUB_OUTPUT"], "a") as out:
		print("digests=" + json.dumps(digests), file=out)


def stage(item, run, files, digests):
	"""Retry incomplete drafts without modifying any published files."""
	current()
	if not item:
		# Upload privately before exposing any of this revision's assets.
		notes = f"Source {SHA} · [CI packages](https://github.com/{REPO}/actions/runs/{run}). Use only releases titled Verified."
		gh("release", "create", TAG, "--draft", "--prerelease", "--target", SHA,
			"--title", PENDING, "--notes", notes)
	if item and item["draft"] and item["name"] != PENDING:
		# Only pending candidates may become public before native checks.
		raise ValueError("unexpected draft title")
	if not item or item["draft"]:
		# Only a private draft can have an interrupted set replaced.
		gh("release", "upload", TAG, "--clobber", *map(str, files))
		check_assets(release(), digests)
		current()
		gh("release", "edit", TAG, "--draft=false", "--title", PENDING, "--latest=false")
	check_public(release(), digests)


def check_public(item, digests=None):
	"""The release tag must resolve to the commit in the package manifests."""
	if not item or item["draft"] or gh("api", API + "/git/ref/tags/" + TAG, "--jq", ".object.sha") != SHA:
		# Refuse an unexpected ref even if the release metadata matches.
		raise ValueError("missing public nightly or unexpected tag target")
	check_assets(item, digests)


def download(platform):
	"""Fetch the public pair anonymously and pin both files before native execution."""
	if platform not in PLATFORMS:
		# Use only the native platforms supported by the package verifier.
		raise ValueError("unknown nightly platform")
	dest = Path("build/dist")
	dest.mkdir()
	digests = json.loads(os.environ["DIGESTS"])
	name = archive_name(platform)
	for filename in (name, name + ".sha256"):
		# Allow the release CDN time to populate after publication.
		path = dest / filename
		subprocess.run(["curl", "-q", "-fsSL", "--retry", "4", "--retry-all-errors",
			"-o", path, f"https://github.com/{REPO}/releases/download/{TAG}/{filename}"], check=True)
		if "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest() != digests[filename]:
			# Never execute a binary from an unverified archive.
			raise ValueError("public download differs from CI: " + filename)


def finalize():
	"""Promote only the unchanged candidate after the entire native matrix passed."""
	item = release()
	check_public(item, json.loads(os.environ["DIGESTS"]))
	current()
	gh("release", "edit", TAG, "--title", VERIFIED, "--latest=false")


if __name__ == "__main__":
	# Dispatch only the fixed workflow entry points.
	{"publish": publish, "download": download, "finalize": finalize}[sys.argv[1]](*sys.argv[2:])
