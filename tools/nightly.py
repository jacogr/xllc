# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Publish one versioned prerelease from an exact, successful master CI run."""

import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from verify_package import PLATFORMS

SHA = os.environ["GITHUB_SHA"]
REPO = os.environ["GITHUB_REPOSITORY"]
VERSION = "0.0." + Path("build/version.txt").read_text().strip()
TAG = "nightly-" + VERSION
PENDING = "Pending native checks " + VERSION
VERIFIED = "Nightly " + VERSION
POINTER = "Latest verified nightly"
KEEP = 14
API = "repos/" + REPO


def gh(*args):
	"""Use the workflow token only in the two publication jobs."""
	return subprocess.check_output(["gh", *args], text=True).strip()


def ci_run():
	"""Wait up to 30 minutes for the selected push, including workflow registration."""
	path = API + f"/actions/workflows/ci.yml/runs?branch=master&event=push&head_sha={SHA}&per_page=1"
	deadline = time.monotonic() + 1800
	while True:
		# Once a run appears follow its ID, even when other commits land.
		data = json.loads(gh("api", path))
		runs = data.get("workflow_runs", [data])
		if runs:
			run = runs[0]
			if run["head_sha"] != SHA or run["head_branch"] != "master" or run["event"] != "push":
				# Never substitute the most recent green run for the selected push.
				raise ValueError("unexpected CI run for " + SHA)
			if run["status"] == "completed":
				# A completed failure remains a real release blocker.
				if run["conclusion"] != "success":
					raise ValueError(f"CI run {run['id']} ended with {run['conclusion']} for {SHA}")
				return str(run["id"])
			path = API + "/actions/runs/" + str(run["id"])
		if time.monotonic() >= deadline:
			# Bound the wait when CI is missing or stalled.
			raise TimeoutError("timed out waiting for master CI at " + SHA)
		print("Waiting for", path, flush=True)
		time.sleep(30)


def ancestry(previous):
	"""Compare against a specific release commit, independent of the live branch."""
	if not re.fullmatch(r"[0-9a-f]{40}", previous):
		# Compare only complete commit IDs.
		raise ValueError("invalid nightly target")
	return gh("api", API + f"/compare/{previous}...{SHA}", "--jq", ".status")


def superseded(items):
	"""Prevent rollback even when a previous pointer upload was interrupted."""
	pointer = items.get("nightly")
	if pointer and pointer["assets"] and not pointer["draft"]:
		# Normally only the selected release needs comparison.
		version = gh("release", "download", "nightly", "-p", "version.txt", "-O", "-")
		if version == VERSION:
			# The pointer already selects this snapshot.
			return False
		tag = "nightly-" + version
		selected = items.get(tag)
		if not selected or selected["name"] != "Nightly " + version or selected["draft"] or not selected["prerelease"]:
			# Do not guess ancestry from a dangling pointer.
			raise ValueError("pointer does not select a verified nightly")
		prior = [selected]
	else:
		# Recover only when the pinned commit follows every other verified release.
		prior = [item for tag, item in items.items() if tag != TAG and tag.startswith("nightly-")
			and item["prerelease"] and not item["draft"] and item["name"] == "Nightly " + tag[8:]]
	for item in prior:
		status = ancestry(item["target_commitish"])
		if status == "behind":
			# Serialized runs can still be dispatched out of order.
			print("Already superseded by", item["name"])
			return True
		if status != "ahead":
			# Diverged histories require an explicit release decision.
			raise ValueError("unexpected nightly ancestry: " + status)
	return False


def release(items=None):
	"""Include drafts so interrupted uploads can resume before the tag exists."""
	item = (inventory() if items is None else items).get(TAG)
	if not item:
		# No matching draft or published release exists.
		return None
	if (item["target_commitish"] != SHA or not item["prerelease"]
			or item["name"] not in (PENDING, VERIFIED)):
		# Never take over an unrelated release sharing this tag.
		raise ValueError("unexpected nightly release identity")
	return item


def archive_name(platform):
	"""Use the checkout version for both discovery and anonymous download."""
	return f"xllc-{VERSION}-{platform}.tar.gz"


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
	items = inventory()
	if superseded(items):
		return
	item = release(items)
	if item and item["name"] == VERIFIED:
		# Avoid depending on expired CI artifacts for unchanged revisions.
		maintain()
		print("Already verified", TAG)
		return
	run = ci_run()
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
	if not item:
		# Upload privately before exposing any of this revision's assets.
		notes = f"Source {SHA} · [CI packages](https://github.com/{REPO}/actions/runs/{run}). Wait for native checks to finish before using this build."
		gh("release", "create", TAG, "--draft", "--prerelease", "--target", SHA,
			"--title", PENDING, "--notes", notes)
	if item and item["draft"] and item["name"] != PENDING:
		# Only pending candidates may become public before native checks.
		raise ValueError("unexpected draft title")
	if not item or item["draft"]:
		# Only a private draft can have an interrupted set replaced.
		gh("release", "upload", TAG, "--clobber", *map(str, files))
		check_assets(release(), digests)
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
	gh("release", "edit", TAG, "--title", VERIFIED, "--latest=false")
	maintain()


def inventory():
	"""Fetch every release, including private drafts left by interrupted uploads."""
	pages = json.loads(gh("api", API + "/releases?per_page=100", "--paginate", "--slurp"))
	return {item["tag_name"]: item for page in pages for item in page}


def retirement(items):
	"""Keep the pointer target and the thirteen most recently published predecessors."""
	verified = []
	for tag, item in items.items():
		match = re.fullmatch(r"nightly-(\d+\.\d+\.\d{6}\.\d{4}-([0-9a-f]{7}))", tag)
		if not match or tag == TAG or not item["prerelease"]:
			# Stable releases, the rolling pointer and unrelated tags are out of scope.
			continue
		version, short = match.groups()
		sha = item["target_commitish"]
		if not re.fullmatch(r"[0-9a-f]{40}", sha) or not sha.startswith(short):
			# Only consider releases whose target agrees with their version.
			continue
		if not (item["body"] or "").startswith(f"Source {sha} · [CI packages]"):
			# Ignore releases outside this producer even if the tag looks familiar.
			continue
		if item["name"] == "Pending native checks " + version:
			# Retrying an older release must preserve newer or divergent candidates.
			if ancestry(sha) == "ahead":
				yield item
		elif item["name"] == "Nightly " + version and not item["draft"]:
			verified.append(item)
	# Author timestamps in versions can be out of order.
	verified.sort(key=lambda item: (item["published_at"], item["id"]), reverse=True)
	yield from verified[KEEP - 1:]


def update_pointer(item):
	"""Publish one complete version line and recover the old bytes on upload failure."""
	if item and (not item["prerelease"] or item["name"] != POINTER or
			any(a["name"] != "version.txt" for a in item["assets"])):
		# Refuse to modify an unrelated release occupying the reserved tag.
		raise ValueError("unexpected nightly pointer")
	data = (VERSION + "\n").encode()
	digest = "sha256:" + hashlib.sha256(data).hexdigest()
	with tempfile.TemporaryDirectory(dir="build") as directory:
		path = Path(directory) / "version.txt"
		path.write_bytes(data)
		if not item:
			# First publication in a fresh repository.
			gh("release", "create", "nightly", str(path), "--target", SHA, "--prerelease",
				"--latest=false", "--title", POINTER, "--notes", "Read version.txt for the latest verified nightly.")
		elif not item["assets"] or item["assets"][0]["digest"] != digest:
			# GitHub replaces an asset by deleting it first. Save the previous version.
			old = None
			if item["assets"]:
				old = gh("release", "download", "nightly", "-p", "version.txt", "-O", "-")
			try:
				gh("release", "upload", "nightly", str(path), "--clobber")
			except subprocess.CalledProcessError:
				if old:
					# Restore the pointer even if the upload stopped after deletion.
					path.write_text(old + "\n")
					gh("release", "upload", "nightly", str(path), "--clobber")
				raise
		if item and item["draft"]:
			# Resume an interrupted initial publication.
			gh("release", "edit", "nightly", "--draft=false", "--latest=false")
		if gh("release", "download", "nightly", "-p", "version.txt", "-O", "-") != VERSION:
			# Never retire downloads while the pointer is unconfirmed.
			raise ValueError("nightly pointer mismatch")


def maintain():
	"""Retry pointer publication and cleanup even when CI artifacts have expired."""
	items = inventory()
	item = items[TAG]
	if item["name"] != VERIFIED or item["target_commitish"] != SHA or not item["prerelease"]:
		# A failed or delayed promotion cannot replace the last working pointer.
		raise ValueError("nightly promotion not confirmed")
	check_public(item)
	if superseded(items):
		return
	update_pointer(items.get("nightly"))
	for old in retirement(items):
		tag = old["tag_name"]
		if not old["draft"] and gh("api", API + "/git/ref/tags/" + tag, "--jq", ".object.sha") != old["target_commitish"]:
			# Preserve a ref that has moved independently of the release.
			raise ValueError("unexpected retirement target " + tag)
		if old["draft"]:
			# A draft may have no tag. Never remove an independent ref for it.
			gh("api", "--method", "DELETE", API + "/releases/" + str(old["id"]))
		else:
			gh("release", "delete", tag, "--yes", "--cleanup-tag")


if __name__ == "__main__":
	if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != SHA:
		# Every job must use the original event revision, including finalization.
		raise ValueError("nightly checkout differs from " + SHA)
	# Dispatch only the fixed workflow entry points.
	{"publish": publish, "download": download, "finalize": finalize}[sys.argv[1]](*sys.argv[2:])
