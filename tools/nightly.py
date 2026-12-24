# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Publish a nightly, or run 'plan FILE' on an offline snapshot.

See tests/suite/nightly/stale.json for an example. releases contains GitHub
release objects, pointer is the observed version string (null for missing
bytes), tags maps public release tags to commits and ancestry maps commits
to lists of proven strict ancestors. Use full lowercase SHAs throughout.
Missing edges grant no authority to retire a pending release.

For publication add request (sha and version). See tests/suite/nightly/requests/promote.json.
ci records the master push run fields and digests by package filename.
verification binds the native results by platform to that SHA and digest map.
Omit verification before the native jobs and omit both on verified retries.
"""

import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import time

POINTER = "Latest verified nightly"
KEEP = 14


def gh(*args):
	"""Use the workflow token only in the two publication jobs."""
	return subprocess.check_output(["gh", *args], text=True).strip()


def master_push(run, sha):
	"""Only the original master push can supply packages for this SHA."""
	return run["head_sha"] == sha and run["head_branch"] == "master" and run["event"] == "push"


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
			if not master_push(run, SHA):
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


def archive_name(platform, version):
	"""Use the same package names for public releases and offline snapshots."""
	return f"xllc-{version}-{platform}.tar.gz"


def package_names(version):
	"""Derive the complete archive and checksum set for a single version."""
	from verify_package import PLATFORMS

	return {archive_name(host, version) + suffix for host in PLATFORMS for suffix in ("", ".sha256")}


def check_assets(item, digests=None, *, version=None):
	"""Require the exact package pairs even after CI digests expire."""
	assets = item["assets"]
	expected = package_names(version or VERSION)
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
	from verify_package import PLATFORMS

	if platform not in PLATFORMS:
		# Use only the native platforms supported by the package verifier.
		raise ValueError("unknown nightly platform")
	dest = Path("build/dist")
	dest.mkdir()
	digests = json.loads(os.environ["DIGESTS"])
	name = archive_name(platform, VERSION)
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


def producer_version(tag, item):
	"""Recognize the version and source marker used by this producer."""
	match = re.fullmatch(r"nightly-(\d+\.\d+\.\d{6}\.\d{4}-([0-9a-f]{7}))", tag)
	if not match or not item["prerelease"]:
		# Stable releases, the rolling pointer and unrelated tags are out of scope.
		return None
	version, short = match.groups()
	sha = item["target_commitish"]
	if (re.fullmatch(r"[0-9a-f]{40}", sha) and sha.startswith(short)
			and (item["body"] or "").startswith(f"Source {sha} · [CI packages]")):
		return version
	return None


def excess(verified):
	"""Reserve one place for the selected release regardless of publication date."""
	return sorted(verified, key=lambda item: (item["published_at"], item["id"]), reverse=True)[KEEP - 1:]


def retirement(items):
	"""Keep the pointer target and the thirteen most recently published predecessors."""
	verified = []
	for tag, item in items.items():
		version = producer_version(tag, item)
		if not version or tag == TAG:
			# Never retire the selected target or a foreign release.
			continue
		if item["name"] == "Pending native checks " + version:
			# Retrying an older release must preserve newer or divergent candidates.
			if ancestry(item["target_commitish"]) == "ahead":
				yield item
		elif item["name"] == "Nightly " + version and not item["draft"]:
			verified.append(item)
	yield from excess(verified)


def check_pointer(item):
	"""Reserve the rolling release for this producer's version file."""
	if item and (not item["prerelease"] or item["name"] != POINTER or
			any(a["name"] != "version.txt" for a in item["assets"])):
		# Refuse to modify an unrelated release occupying the reserved tag.
		raise ValueError("unexpected nightly pointer")


def update_pointer(item):
	"""Publish one complete version line and recover the old bytes on upload failure."""
	check_pointer(item)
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


def ancestors(facts):
	"""Follow only observed ancestry, rejecting contradictory comparisons."""
	from graphlib import CycleError, TopologicalSorter

	if any(not isinstance(edges, list) for edges in facts.values()):
		# A map of statuses would wrongly count every key as a predecessor.
		raise ValueError("invalid nightly ancestry")
	result = {}
	try:
		for sha in TopologicalSorter(facts).static_order():
			# Process ancestors first so chains need no all-pairs comparisons.
			if not re.fullmatch(r"[0-9a-f]{40}", sha):
				# Short IDs can alias unrelated histories.
				raise ValueError("invalid ancestry commit")
			result[sha] = set(facts.get(sha, []))
			for previous in facts.get(sha, []):
				# A proven ancestor also establishes its own predecessors.
				result[sha].update(result[previous])
	except CycleError:
		# A strict ancestor cannot also be a descendant.
		raise ValueError("conflicting nightly ancestry") from None
	return result


def inventory_object(pairs):
	"""Reject repeated JSON keys at every depth before interpreting evidence."""
	fields = dict(pairs)
	if len(fields) != len(pairs):
		# Last-key-wins decoding could silently replace pointer or ancestry facts.
		raise ValueError("duplicate nightly inventory key")
	return fields


def valid_version(sha, version):
	"""Apply the build-info.sh version and clock rules to all offline identities."""
	from datetime import datetime

	if (not re.fullmatch(r"[0-9a-f]{40}", sha)
			or not re.fullmatch(r"0\.0\.[0-9]{6}\.[0-9]{4}-" + sha[:7], version)):
		# Never compare or publish a short commit or mismatched version.
		return False
	try:
		datetime.strptime(version[4:15], "%y%m%d.%H%M")
	except ValueError:
		# A well-shaped version can still name an impossible minute.
		return False
	return True


def check_publication_time(value):
	"""Accept only valid UTC seconds in GitHub's sortable timestamp format."""
	from datetime import datetime

	if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value or ""):
		# Alternate precisions or offsets would break lexical ordering.
		raise ValueError("invalid publication time")
	try:
		datetime.fromisoformat(value[:-1])
	except ValueError:
		# An impossible date or clock time must not displace a retained release.
		raise ValueError("invalid publication time") from None


def candidates(releases, tags):
	"""Separate public verified releases and pending uploads after checking identities."""
	if not isinstance(releases, list) or not isinstance(tags, dict):
		# Empty containers of the wrong shape cannot prove a tag is available.
		raise ValueError("invalid nightly inventory")
	confirmed = True
	verified = {}
	pending = []
	ids, names, targets = set(), set(), set()
	for item in releases:
		# Account for every observation before selecting a head.
		tag = item["tag_name"]
		if (type(item["id"]) is not int or item["id"] <= 0
				or type(item["prerelease"]) is not bool or type(item["draft"]) is not bool):
			# Never use a malformed release ID or infer ownership from truthiness.
			raise ValueError("invalid nightly release")
		if tag in names or item["id"] in ids:
			# Never collapse two observations into one deletion target.
			raise ValueError("duplicate release identity")
		names.add(tag)
		ids.add(item["id"])
		if tag == "nightly":
			# The rolling tag itself does not identify the selected commit.
			check_pointer(item)
			if len(item["assets"]) > 1:
				# Multiple version files give ambiguous readback.
				raise ValueError("unexpected nightly pointer")
			confirmed = item["draft"] is False and bool(item["assets"])
			continue
		version = producer_version(tag, item)
		if not version:
			# Ignore unrelated releases but fail closed on conflicting source markers.
			if (tag.startswith("nightly-") and item["prerelease"]
					and re.match(r"Source \S+ · \[CI packages\]", item["body"] or "")):
				# A producer record with contradictory identities blocks selection.
				raise ValueError("unexpected nightly release identity")
			continue
		sha = item["target_commitish"]
		if not valid_version(sha, version):
			# A release must have been eligible for publication under the same identity.
			raise ValueError("invalid nightly version")
		if not item["draft"]:
			# Promotion changes only the title. Require a sortable date before it happens.
			check_publication_time(item.get("published_at"))
		elif item.get("published_at") is not None:
			# A private upload cannot already have a publication timestamp.
			raise ValueError("unexpected draft publication time")
		if item["name"] == "Nightly " + version and not item["draft"]:
			# Only a public verified release can anchor maintenance.
			verified[sha] = item
		elif item["name"] == "Pending native checks " + version:
			# Private uploads may still be incomplete.
			pending.append(item)
		else:
			# The source marker and title must agree on a valid publication state.
			raise ValueError("unexpected nightly release identity")
		if sha in targets:
			# Even different version strings may claim the same commit.
			raise ValueError("duplicate nightly target")
		targets.add(sha)
		if not item["draft"]:
			# Published tags must still identify the producer's complete package set.
			if tags.get(tag) != sha:
				# A missing or moved public ref cannot be trusted.
				raise ValueError("missing public nightly or unexpected tag target")
			check_assets(item, version=version)

	return verified, pending, confirmed


def verified_head(pointer, verified, history):
	"""Identify the only release that can safely replace the current selection."""
	if pointer is not None and not any(item["tag_name"] == "nightly-" + pointer for item in verified.values()):
		# Recovery from lost bytes must not conceal a dangling selection.
		raise ValueError("pointer does not select a verified nightly")
	if not verified:
		# No candidate has completed native verification yet.
		return None
	heads = [sha for sha in verified if verified.keys() - {sha} <= history.get(sha, set())]
	if len(heads) != 1:
		# Neither publication date nor a stale pointer resolves a fork.
		raise ValueError("no unique verified nightly head")
	return heads[0]


def publication(snapshot, sha, version, item):
	"""Decide how far the pinned CI and native checks permit this release to advance."""
	from verify_package import PLATFORMS

	ci = snapshot["ci"]
	if not master_push(ci, sha) or ci["status"] != "completed" or ci["conclusion"] != "success":
		# The executor owns polling. Only a finished master push supplies packages.
		raise ValueError("expected successful master push CI for requested SHA")
	digests = ci["digests"]
	if (digests.keys() != package_names(version)
			or any(not re.fullmatch(r"sha256:[0-9a-f]{64}", digest) for digest in digests.values())):
		# Every archive and checksum must have an observed CI digest.
		raise ValueError("invalid nightly CI package set")
	if not item or item["draft"]:
		# Private uploads may be partial, but every existing file must belong to this set.
		if "verification" in snapshot or "nightly-" + version in snapshot["tags"]:
			# A private upload cannot have public evidence or take over an existing ref.
			raise ValueError("unexpected public evidence for private candidate")
		if item:
			# Interrupted private uploads can resume with a subset of the CI files.
			assets = item["assets"]
			if (not isinstance(assets, list) or len({a["name"] for a in assets}) != len(assets)
					or any(a["name"] not in digests or a["digest"] != digests[a["name"]] for a in assets)):
				# Reject duplicate, unrelated or changed draft assets before resuming.
				raise ValueError("invalid nightly draft assets")
		return {"action": "publish", "version": version}

	# Public candidates are immutable, even when a verification run is retried.
	check_assets(item, digests, version=version)
	if "verification" not in snapshot:
		# Only a public set matching CI can be handed to the native jobs.
		return {"action": "verify", "version": version}
	checks = snapshot["verification"]
	if (checks["sha"] != sha or checks["digests"] != digests
			or checks["results"] != {host: "success" for host in PLATFORMS}):
		# A partial matrix or a pass on different bytes cannot authorize promotion.
		raise ValueError("invalid nightly verification evidence")
	return {"action": "promote", "version": version}


def requested_action(snapshot, head, history, verified, pending):
	"""Resolve the requested tag and commit before reading any transient CI facts."""
	request = snapshot["request"]
	if set(request) != {"sha", "version"}:
		# The version uniquely determines the tag. Reject competing identities.
		raise ValueError("invalid nightly request")
	sha, version = request["sha"], request["version"]
	if not valid_version(sha, version):
		# A request must be usable as a producer record in the next snapshot.
		raise ValueError("invalid nightly request")
	tag = "nightly-" + version
	item = verified.get(sha) or next((i for i in pending if i["target_commitish"] == sha), None)
	tag_owner = next((i for i in snapshot["releases"] if i["tag_name"] == tag), None)
	if item is not tag_owner:
		# The same record must own both identities, or both must be unused.
		raise ValueError("conflicting nightly request identity")
	if head and sha in history.get(head, set()):
		# Older requests stop without needing their CI artifacts.
		return {"action": "skip"}
	if sha == head:
		# A verified retry falls through to ordinary maintenance.
		return None
	if head and head not in history.get(sha, set()):
		# Neither an unknown relationship nor a fork permits publication.
		raise ValueError("requested SHA does not follow verified nightly")
	return publication(snapshot, sha, version, item)


def plan(snapshot):
	"""Choose one offline action, repairing verified selection before any request."""
	pointer = snapshot["pointer"]
	history = ancestors(snapshot["ancestry"])
	verified, pending, confirmed = candidates(snapshot["releases"], snapshot["tags"])
	head = verified_head(pointer, verified, history)
	if head and (pointer != verified[head]["tag_name"][8:] or not confirmed):
		# A separate snapshot must confirm readback before retirement.
		return {"action": "select", "version": verified[head]["tag_name"][8:]}
	if "request" in snapshot:
		# A confirmed selection may supersede, satisfy or precede the request.
		action = requested_action(snapshot, head, history, verified, pending)
		if action:
			# Only a retry of the selected commit continues into retirement.
			return action
	if not head:
		# Maintenance has no verified baseline from which to retire releases.
		return {"action": "done"}
	del verified[head]
	old = [item for item in pending if item["target_commitish"] in history.get(head, set())]
	old.extend(excess(verified.values()))
	if old:
		# Draft deletion uses only a release ID and never touches a Git ref.
		return {"action": "retire", "drafts": sorted(i["id"] for i in old if i["draft"]),
			"tags": sorted(i["tag_name"] for i in old if not i["draft"])}
	# All eligible predecessors still fit inside the retention window.
	return {"action": "done"}


if __name__ == "__main__":
	if sys.argv[1:2] == ["plan"]:
		# Offline snapshots can never enter workflow dispatch or write bytecode.
		sys.dont_write_bytecode = True
		try:
			_, _, filename = sys.argv
			decision = plan(json.loads(Path(filename).read_text(), object_pairs_hook=inventory_object))
		except (KeyError, TypeError, AttributeError, OSError, json.JSONDecodeError):
			# Bad input never yields an actionable decision.
			decision = {"action": "error", "error": "invalid nightly inventory"}
		except ValueError as error:
			# Preserve the exact policy reason for the operator.
			decision = {"action": "error", "error": str(error)}
		print(json.dumps(decision))
		sys.exit(int(decision["action"] == "error"))

	# Only live workflow jobs need the event, version file and pinned checkout.
	SHA = os.environ["GITHUB_SHA"]
	REPO = os.environ["GITHUB_REPOSITORY"]
	VERSION = "0.0." + Path("build/version.txt").read_text().strip()
	TAG = "nightly-" + VERSION
	PENDING = "Pending native checks " + VERSION
	VERIFIED = "Nightly " + VERSION
	API = "repos/" + REPO
	if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != SHA:
		# Every job must use the original event revision, including finalization.
		raise ValueError("nightly checkout differs from " + SHA)
	# Dispatch only the fixed workflow entry points.
	{"publish": publish, "download": download, "finalize": finalize}[sys.argv[1]](*sys.argv[2:])
