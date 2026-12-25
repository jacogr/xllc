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

plan-created ID TAG FILE... checks consecutive offline publication snapshots
against a newly created draft. It never waits or contacts GitHub.

maintain --dry-run --repo OWNER/REPO previews current maintenance with GETs
only. Add --snapshot to include the observed plan input (including drafts).
Omit --dry-run to apply maintenance from fresh observations, never a saved plan.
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
DRAFT_DELAYS = (1, 2)


def gh(*args):
	"""Use authenticated GitHub operations only in collection and release jobs."""
	return subprocess.check_output(["gh", *args], text=True).strip()


def master_push(run, sha):
	"""Only the original master push can supply packages for this SHA."""
	return run["head_sha"] == sha and run["head_branch"] == "master" and run["event"] == "push"


def ci_run():
	"""Wait up to 30 minutes for the selected push, including workflow registration."""
	path = API + f"/actions/workflows/ci.yml/runs?branch=master&event=push&head_sha={SHA}&per_page=1"
	pinned = None
	deadline = time.monotonic() + 1800
	while True:
		# Once a run appears follow its ID, even when other commits land.
		data = json.loads(gh("api", path))
		runs = data.get("workflow_runs", [data])
		if runs:
			run = runs[0]
			if not master_push(run, SHA) or (pinned is not None and pinned != run["id"]):
				# Never substitute the most recent green run for the selected push.
				raise ValueError("unexpected CI run for " + SHA)
			if run["status"] == "completed":
				# A completed failure remains a real release blocker.
				if run["conclusion"] != "success":
					raise ValueError(f"CI run {run['id']} ended with {run['conclusion']} for {SHA}")
				return run
			pinned = run["id"]
			path = API + "/actions/runs/" + str(pinned)
		if time.monotonic() >= deadline:
			# Bound the wait when CI is missing or stalled.
			raise TimeoutError("timed out waiting for master CI at " + SHA)
		print("Waiting for", path, flush=True)
		time.sleep(30)


def archive_name(platform, version):
	"""Use the same package names for public releases and offline snapshots."""
	return f"xllc-{version}-{platform}.tar.gz"


def package_names(version):
	"""Derive the complete archive and checksum set for a single version."""
	from verify_package import PLATFORMS

	return {archive_name(host, version) + suffix for host in PLATFORMS for suffix in ("", ".sha256")}


def check_assets(item, digests=None, *, version):
	"""Require the exact package pairs even after CI digests expire."""
	assets = item["assets"]
	expected = package_names(version)
	if len(assets) != len(expected) or {a["name"] for a in assets} != expected:
		# A verified title alone cannot establish that the set is still complete.
		raise ValueError("nightly asset set changed or incomplete")
	if digests is not None and {a["name"]: a["digest"] for a in assets} != digests:
		# Reject omissions, duplicates and changes before promoting the set.
		raise ValueError("nightly asset set changed or incomplete")


def receipt(platform, digests):
	"""Bind a native consumer result to its host, pinned run, release and exact package bytes."""
	evidence = [platform, SHA, os.environ["CI_RUN"], os.environ["RELEASE_ID"], digests]
	return hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()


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
	subprocess.run([sys.executable, "tools/verify_package.py", SHA, "--platform", platform, "--downloaded"], check=True)
	# Each matrix job publishes a distinct output only after its relocated consumer passed.
	with open(os.environ["GITHUB_OUTPUT"], "a") as out:
		print(f"{platform}={receipt(platform, digests)}", file=out)


def release_pages(api):
	"""Read every release page, including private drafts visible to the caller."""
	return json.loads(gh("api", api + "/releases?per_page=100", "--paginate", "--slurp"))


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


def check_pointer(item):
	"""Reserve the rolling release for this producer's version file."""
	if item and (not item["prerelease"] or item["name"] != POINTER or
			any(a["name"] != "version.txt" for a in item["assets"])):
		# Refuse to modify an unrelated release occupying the reserved tag.
		raise ValueError("unexpected nightly pointer")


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


class NeedsCI(ValueError):
	"""Only an eligible, unverified revision needs the executor to gather transient CI evidence."""


def publication(snapshot, sha, version, item):
	"""Decide how far the pinned CI and native checks permit this release to advance."""
	from verify_package import PLATFORMS

	if "ci" not in snapshot:
		# Offline inputs fail closed. The publisher can gather evidence and replan.
		raise NeedsCI("missing pinned CI evidence")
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


def local_git(*args):
	"""Query existing history without fetching missing objects or following replacements."""
	try:
		return subprocess.run(["git", "--no-replace-objects", *args], stdout=subprocess.PIPE,
			stderr=subprocess.DEVNULL, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})
	except FileNotFoundError:
		# A standalone preview can still use the repository compare API.
		return None


def comparison(api, base, tip, local, calls):
	"""Compare two distinct full commits, falling back when local evidence is incomplete."""
	if local:
		# Check the likely older commit first. Exit 1 is conclusive only with full history.
		for older, newer, status in ((base, tip, "ahead"), (tip, base, "behind")):
			# Check both directions before concluding that two commits diverged.
			result = local_git("merge-base", "--is-ancestor", older, newer)
			if result is None or result.returncode not in (0, 1):
				# Missing objects and Git failures require independent evidence.
				break
			if result.returncode == 0:
				# This ordered pair proves strict descent.
				return status
		else:
			# Neither commit reaches the other in the complete local history.
			return "diverged"
	calls["compare"] += 1
	status = gh("api", api + f"/compare/{base}...{tip}?per_page=1", "--jq", ".status")
	if status not in ("ahead", "behind", "diverged"):
		# Never treat an unavailable or inconsistent comparison as divergence.
		raise ValueError(f"unresolved ancestry for {base}...{tip}")
	return status


def complete_history():
	"""Only accept negative ancestry results from a complete checkout."""
	probe = local_git("rev-parse", "--is-shallow-repository")
	return probe is not None and probe.returncode == 0 and probe.stdout.strip() == b"false"


def collect_history(api, verified, pending, calls):
	"""Find a possible head in one pass, then confirm dominance and compare pending work."""
	if not verified:
		# No commit can supersede pending work yet.
		return {}
	local = complete_history()
	facts = {}
	forks = {}
	commits = iter(verified)
	head = next(commits)
	for other in commits:
		# Each comparable commit either becomes the head or is proven older.
		status = comparison(api, other, head, local, calls)
		if status == "ahead":
			# The running candidate is newer.
			facts.setdefault(head, []).append(other)
		elif status == "behind":
			# The challenger also dominates all predecessors of the former head.
			facts.setdefault(other, []).append(head)
			head = other
		else:
			# A later merge may yet dominate both sides of a fork.
			forks[other] = head
	for other, previous in forks.items():
		# Only unresolved forks need a second comparison against a changed head.
		if previous != head and comparison(api, other, head, local, calls) == "ahead":
			# The shared planner will reject any remaining unproven predecessor.
			facts.setdefault(head, []).append(other)
	for item in pending:
		# Pending releases can be retired only on proof of strict supersession.
		sha = item["target_commitish"]
		if comparison(api, sha, head, local, calls) == "ahead":
			# Neither a newer nor a divergent candidate can displace the verified head.
			facts.setdefault(head, []).append(sha)
	return facts


def pointer_bytes(api, item):
	"""Read a single complete version line by immutable asset ID, preserving its bytes."""
	check_pointer(item)
	if not item or not item["assets"]:
		# Only observed absence permits repair without a backup.
		return None
	asset, = item["assets"]
	data = subprocess.check_output(["gh", "api", api + "/releases/assets/" + str(asset["id"]),
		"-H", "Accept: application/octet-stream"])
	if not re.fullmatch(rb"[^\r\n]+\n", data):
		# A malformed download cannot stand in for the previous pointer.
		raise ValueError("invalid nightly pointer bytes")
	return data


def tag_target(api, tag):
	"""Look up the current ref independently of release metadata."""
	return gh("api", api + "/git/ref/tags/" + tag, "--jq", ".object.sha")


def collect(api, calls=None, *, created_id=None):
	"""Read the pointer and public identities by exact asset ID and tag, without CI."""
	if calls is None:
		# Only a preview exposes per-inventory request counts.
		calls = {}
	calls.update(releases=1, pointer=0, tags=0, compare=0)
	pages = release_pages(api)
	calls["releases"] = len(pages)
	releases = [item for page in pages for item in page]
	if created_id is not None:
		# Reject a renamed or replaced draft before reading pointer or tag evidence.
		draft_identity(releases, created_id, TAG)
	pointer = None
	tags = {}
	for item in releases:
		# Fetch evidence only for the pointer and versioned producer releases.
		tag = item["tag_name"]
		if tag == "nightly" and item["assets"]:
			# An observed absence permits repair. A failed download must stop it.
			calls["pointer"] += 1
			pointer = pointer_bytes(api, item)[:-1].decode("ascii")
		elif not item["draft"] and producer_version(tag, item):
			# The rolling tag is independent of the selected release commit.
			calls["tags"] += 1
			tags[tag] = tag_target(api, tag)
	verified, pending, _ = candidates(releases, tags)
	return {"releases": releases, "pointer": pointer, "tags": tags,
		"ancestry": collect_history(api, verified, pending, calls)}


def owner(item):
	"""Pin the release ID and producer fields across reads and pointer uploads."""
	fields = ("id", "tag_name", "name", "target_commitish", "draft", "prerelease", "body", "published_at")
	return tuple(item[key] for key in fields)


def identity(item):
	"""Include asset identities while ignoring mutable download counters."""
	assets = sorted((a["id"], a["name"], a.get("digest")) for a in item["assets"])
	return owner(item), assets


def recheck(api, item):
	"""Refuse a changed release, including a public tag that moved independently."""
	current = json.loads(gh("api", api + "/releases/" + str(item["id"])))
	tag = item["tag_name"]
	if identity(current) != identity(item):
		# A replaced release or a newly promoted candidate needs another plan.
		raise ValueError("nightly release changed: " + tag)
	if tag != "nightly" and not item["draft"] and tag_target(api, tag) != item["target_commitish"]:
		# The rolling tag is an anchor, and drafts never own a public ref.
		raise ValueError("unexpected nightly tag target: " + tag)


def checked_pointer(api, item, version):
	"""Bind the observed pointer bytes to the same rolling release immediately before a write."""
	if item:
		# A changed asset ID invalidates even an otherwise identical release.
		recheck(api, item)
	old = pointer_bytes(api, item)
	if old != (None if version is None else (version + "\n").encode()):
		# Never retire or replace against a stale selection.
		raise ValueError("nightly pointer changed")
	return old


def rolling_bytes(api, pointer):
	"""Permit asset changes during replacement only on the original rolling release."""
	current = json.loads(gh("api", api + "/releases/" + str(pointer["id"])))
	if owner(current) != owner(pointer):
		# Never restore bytes into an unrelated release.
		raise ValueError("rolling release changed")
	return pointer_bytes(api, current)


def select_pointer(repo, api, selected, pointer, previous):
	"""Replace only version.txt, restoring saved bytes once if the upload fails."""
	recheck(api, selected)
	old = checked_pointer(api, pointer, previous)
	data = (selected["tag_name"][8:] + "\n").encode()
	with tempfile.TemporaryDirectory() as directory:
		path = Path(directory) / "version.txt"
		path.write_bytes(data)
		if not pointer:
			# Only the rolling release may be created by maintenance.
			gh("release", "create", "nightly", str(path), "--repo", repo, "--target", selected["target_commitish"],
				"--prerelease", "--latest=false", "--title", POINTER,
				"--notes", "Read version.txt for the latest verified nightly.")
			return
		if old != data:
			# Remove only the observed asset ID. Upload without clobbering a new file.
			upload = ("release", "upload", "nightly", str(path), "--repo", repo)
			try:
				if old:
					# The previous bytes are already saved before this non-atomic replacement.
					gh("api", "--method", "DELETE", api + "/releases/assets/" + str(pointer["assets"][0]["id"]))
					if rolling_bytes(api, pointer) is not None:
						# Another writer or a stale read prevents a safe upload.
						raise ValueError("nightly pointer slot not empty")
				gh(*upload)
			except (OSError, subprocess.CalledProcessError, ValueError):
				if old and rolling_bytes(api, pointer) is None:
					# Restore at most once and still propagate the original failure.
					path.write_bytes(old)
					gh(*upload)
					if rolling_bytes(api, pointer) != old:
						# A failed restoration requires manual inspection before retry.
						raise ValueError("nightly pointer restoration failed")
				raise
		if pointer["draft"]:
			# Resume an interrupted initial publication of the rolling release only.
			if rolling_bytes(api, pointer) != data:
				# Do not publish an incomplete private pointer.
				raise ValueError("draft pointer readback failed")
			gh("api", "--method", "PATCH", api + "/releases/" + str(pointer["id"]),
				"-F", "draft=false", "-f", "make_latest=false")


def retire_one(api, old, selected, pointer, version):
	"""Delete exactly the reviewed release ID and, only for public releases, its unchanged tag."""
	recheck(api, selected)
	checked_pointer(api, pointer, version)
	recheck(api, old)
	gh("api", "--method", "DELETE", api + "/releases/" + str(old["id"]))
	if not old["draft"]:
		# Recheck after release deletion. A moved or reused tag must survive.
		tag = old["tag_name"]
		if any(r["tag_name"] == tag for page in release_pages(api) for r in page):
			# The release persisted or another release now owns this tag.
			raise ValueError("retired nightly tag still in use: " + tag)
		checked_pointer(api, pointer, version)
		if tag_target(api, tag) != old["target_commitish"]:
			# A failed or partial cleanup requires operator review.
			raise ValueError("unexpected retirement target " + tag)
		gh("api", "--method", "DELETE", api + "/git/refs/tags/" + tag)
		refs = json.loads(gh("api", api + "/git/matching-refs/tags/" + tag))
		if any(ref["ref"] == "refs/tags/" + tag for ref in refs):
			# A release listing alone cannot detect an orphan or recreated tag.
			raise ValueError("retired nightly tag still present: " + tag)


def maintenance_state(api, *, created_id=None):
	"""Derive each permitted write from the same fresh, request-free inventory."""
	snapshot = collect(api, created_id=created_id)
	decision = plan(snapshot)
	if decision["action"] not in ("select", "retire", "done"):
		# No candidate or workflow operations are available on this path.
		raise ValueError("unexpected maintenance action: " + decision["action"])
	return snapshot, decision, {r["tag_name"]: r for r in snapshot["releases"]}


def repair_selection(repo, promoted=None):
	"""Repair and read back a verified selection before cleanup or a publication request."""
	api = "repos/" + repo
	snapshot, decision, items = maintenance_state(api)
	if promoted is not None and identity(items[promoted["tag_name"]]) != identity(promoted):
		# Never select or retire from a stale inventory after a title change.
		raise ValueError("nightly promotion not confirmed")
	if decision["action"] == "select":
		# No deletion until exact readback and renewed validation of the chosen release.
		version = decision["version"]
		selected = items["nightly-" + version]
		pointer = items.get("nightly")
		select_pointer(repo, api, selected, pointer, snapshot["pointer"])
		snapshot, decision, items = maintenance_state(api)
		if (decision["action"] == "select" or snapshot["pointer"] != version or items["nightly"]["draft"]
				or (pointer and items["nightly"]["id"] != pointer["id"])
				or identity(items["nightly-" + version]) != identity(selected)):
			# Never retry an unconfirmed replacement or clean up after it.
			raise ValueError("nightly pointer readback failed")
	return snapshot, decision, items


def apply_maintenance(repo, promoted=None):
	"""Apply one selection and at most the initial cleanup set from fresh observations."""
	api = "repos/" + repo
	snapshot, decision, items = repair_selection(repo, promoted)
	if decision["action"] == "retire":
		# Freeze the authorized set so a changing inventory cannot extend the loop.
		version = snapshot["pointer"]
		selected, pointer = items["nightly-" + version], items["nightly"]
		batch = [r for r in items.values() if r["id"] in decision["drafts"] or r["tag_name"] in decision["tags"]]
		for old in batch:
			# Each subsequent deletion needs fresh eligibility and the original identities.
			if (decision["action"] != "retire" or
					(old["id"] not in decision["drafts"] and old["tag_name"] not in decision["tags"])):
				# A fresh decision can narrow but never extend this invocation's scope.
				raise ValueError("nightly retirement plan changed")
			retire_one(api, old, selected, pointer, version)
			snapshot, decision, items = maintenance_state(api)
			if (snapshot["pointer"] != version or identity(items["nightly"]) != identity(pointer)
					or identity(items["nightly-" + version]) != identity(selected)):
				# Stop even after the last deletion if the verified selection changed.
				raise ValueError("nightly selection changed during retirement")
			if old["tag_name"] in items or any(r["id"] == old["id"] for r in items.values()):
				# A repeated identity signals a stalled deletion or external interference.
				raise ValueError("nightly retirement made no progress")
	if decision["action"] != "done":
		# A new selection or expanded batch requires another reviewed run.
		raise ValueError("nightly maintenance did not converge")
	return {"decision": decision, "pointer": snapshot["pointer"]}


def workflow_request(snapshot, items, ci, verification=None):
	"""Add the pinned request, ancestry and exact tag observations without any writes."""
	item = items.get(TAG)
	if snapshot["pointer"]:
		# Only compare the pinned commit against a proven verified head.
		head = items["nightly-" + snapshot["pointer"]]["target_commitish"]
		history = ancestors(snapshot["ancestry"])
		if SHA != head and SHA not in history.get(head, set()):
			# Missing history must not be interpreted as a newer publication.
			status = comparison(API, head, SHA, complete_history(), {"compare": 0})
			if status == "ahead":
				# The request follows the confirmed selection.
				snapshot["ancestry"].setdefault(SHA, []).append(head)
			elif status == "behind":
				# Even an unpublished older request must be skipped.
				snapshot["ancestry"].setdefault(head, []).append(SHA)
	if not item or item["draft"]:
		# Never publish over an independent tag that has no public release.
		refs = json.loads(gh("api", API + "/git/matching-refs/tags/" + TAG))
		for ref in refs:
			# The prefix endpoint may also return unrelated longer tags.
			if ref["ref"] == "refs/tags/" + TAG:
				# Only an exact match occupies this request's tag.
				snapshot["tags"][TAG] = ref["object"]["sha"]
	snapshot["request"] = {"sha": SHA, "version": VERSION}
	if ci is not None:
		# Only the publisher and finalizer can supply live evidence.
		snapshot["ci"] = ci
	if verification is not None:
		# Stage decisions never carry native results.
		snapshot["verification"] = verification


def workflow_decision(ci=None, verification=None):
	"""Repair selection before deciding how to advance the workflow."""
	snapshot, _, items = repair_selection(REPO)
	workflow_request(snapshot, items, ci, verification)
	return plan(snapshot)["action"], items.get(TAG)


def finished():
	"""Resolve older and verified requests before looking for expiring CI artifacts."""
	try:
		action, _ = workflow_decision()
	except NeedsCI:
		# The policy requires fresh package evidence for this revision.
		return False
	if action == "skip":
		# A newer verified revision is already selected.
		print("Already superseded", TAG)
	elif action in ("done", "retire"):
		# A verified retry still needs any interrupted cleanup.
		print(apply_maintenance(REPO))
	else:
		# No publication action is valid before CI evidence exists.
		raise ValueError("unexpected preflight action: " + action)
	return True


def draft_snapshots(ci, release_id):
	"""Collect fresh read-only evidence after the single create request."""
	for delay in (0, *DRAFT_DELAYS):
		# Only an absent draft can cause the caller to request another inventory.
		if delay:
			# Allow the paginated release list to catch up with creation.
			time.sleep(delay)
		snapshot, decision, items = maintenance_state(API, created_id=release_id)
		if decision["action"] != "select":
			# A changed pointer must stop staging, never trigger a repair here.
			workflow_request(snapshot, items, ci)
		yield snapshot


def candidate_change(release_id, tag, expected, item, action):
	"""Distinguish a missing release from a replacement or a changed plan."""
	observed = f"id={item['id']} tag={item['tag_name']}" if item else "id=missing tag=missing"
	return ValueError(f"expected id={release_id} tag={tag} action={expected}, observed {observed} action={action}")


def draft_identity(releases, release_id, tag):
	"""Check both identity keys before validating producer metadata or planning."""
	found = None
	for item in releases:
		# A matching ID or tag alone is a conflict, even alongside an exact match.
		same_id = item["id"] == release_id
		same_tag = item["tag_name"] == tag
		if same_id != same_tag:
			# No action can be planned for a replaced or renamed draft.
			raise candidate_change(release_id, tag, "publish", item, "error (conflicting draft identity)")
		if same_id:
			# The full planner still checks duplicates, ownership and assets.
			found = item
	return found


def created_candidate(release_id, tag, snapshots):
	"""Retry only a missing publication target, never a conflicting observation."""
	if type(release_id) is not int or release_id <= 0:
		# A malformed create response cannot identify a release.
		raise ValueError("invalid created release ID")
	for attempt, snapshot in enumerate(snapshots, 1):
		# Offline snapshots follow the same identity check as live collection.
		item = draft_identity(snapshot["releases"], release_id, tag)
		try:
			action = plan(snapshot)["action"]
		except ValueError as error:
			# Preserve the policy failure alongside the observed identity.
			raise candidate_change(release_id, tag, "publish", item, f"error ({error})") from error
		if action == "publish" and "nightly-" + snapshot["request"]["version"] == tag:
			# Only the exact private release can proceed to live identity recheck.
			if item:
				return item
			if attempt <= len(DRAFT_DELAYS):
				# Request another independent inventory, without repeating creation.
				continue
		raise candidate_change(release_id, tag, "publish", item, action)
	raise ValueError("incomplete draft observations")


def candidate(ci, release_id, expected, verification=None):
	"""Require progress at the same release ID after each write and before promotion."""
	action, item = workflow_decision(ci, verification)
	if action != expected or not item or item["id"] != release_id:
		# A concurrent change or stale read cannot authorize the next step.
		raise candidate_change(release_id, TAG, expected, item, action)
	recheck(API, item)
	return item


def stage(ci, files, item):
	"""Complete a private draft once, without ever replacing an uploaded package."""
	if not item:
		# Capture the new release ID directly rather than adopting a subsequent tag lookup.
		notes = f"Source {SHA} · [CI packages](https://github.com/{REPO}/actions/runs/{ci['id']}). Wait for native checks to finish before using this build."
		created = json.loads(gh("api", "--method", "POST", API + "/releases", "-f", "tag_name=" + TAG,
			"-f", "target_commitish=" + SHA, "-f", "name=" + PENDING, "-f", "body=" + notes,
			"-F", "draft=true", "-F", "prerelease=true"))
		if created["tag_name"] != TAG:
			# Do not follow a different tag returned by creation.
			raise candidate_change(created["id"], TAG, "publish", created, "create")
		item = created_candidate(created["id"], TAG, draft_snapshots(ci, created["id"]))
		recheck(API, item)
	else:
		# The planner checked every existing draft asset against this exact CI set.
		recheck(API, item)
	present = {asset["name"] for asset in item["assets"]}
	missing = [str(path) for path in files if path.name not in present]
	if missing:
		# Conflicts stop the upload. A retry can resume a partial private set.
		gh("release", "upload", TAG, "--repo", REPO, *missing)
		item = candidate(ci, item["id"], "publish")
	check_assets(item, ci["digests"], version=VERSION)
	gh("api", "--method", "PATCH", API + "/releases/" + str(item["id"]), "-F", "draft=false", "-f", "make_latest=false")
	return candidate(ci, item["id"], "verify")


def publish():
	"""Pin the matching CI run and expose only a complete candidate to native jobs."""
	if finished():
		# A skip or maintenance retry must not start the native matrix.
		return
	ci = ci_run()
	root = Path("build/nightly")
	root.mkdir()
	gh("run", "download", str(ci["id"]), "--repo", REPO, "--pattern", "xllc-*", "--dir", str(root))
	subprocess.run([sys.executable, "tools/verify_package.py", SHA, "--set", root], check=True)
	files = sorted(root.glob("*/*"))
	ci["digests"] = {p.name: "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
	action, item = workflow_decision(ci)
	if action == "publish":
		# Only new or private candidates can receive uploads.
		item = stage(ci, files, item)
	elif action == "verify":
		# A public pending set is immutable on retry.
		recheck(API, item)
	else:
		# Do not continue a stale request after a potentially long CI wait.
		raise ValueError("nightly request changed during CI wait: " + action)
	with open(os.environ["GITHUB_OUTPUT"], "a") as out:
		print("ci_run=" + str(ci["id"]), file=out)
		print("release_id=" + str(item["id"]), file=out)
		print("digests=" + json.dumps(ci["digests"]), file=out)


def finalize():
	"""Revalidate the pinned CI run and all native receipts before changing only the title."""
	if finished():
		# A retry after promotion may only repair selection or cleanup.
		return
	run = int(os.environ["CI_RUN"])
	ci = json.loads(gh("api", API + "/actions/runs/" + str(run)))
	if ci["id"] != run:
		# Do not substitute another successful workflow at the same commit.
		raise ValueError("unexpected nightly CI run")
	digests = ci["digests"] = json.loads(os.environ["DIGESTS"], object_pairs_hook=inventory_object)
	outputs = json.loads(os.environ["NATIVE_RESULTS"], object_pairs_hook=inventory_object)
	results = {host: "success" if value == receipt(host, digests) else "failure" for host, value in outputs.items()}
	evidence = {"sha": SHA, "digests": digests, "results": results}
	release_id = int(os.environ["RELEASE_ID"])
	item = candidate(ci, release_id, "promote", evidence)
	gh("api", "--method", "PATCH", API + "/releases/" + str(release_id), "-f", "name=" + VERIFIED, "-f", "make_latest=false")
	print(apply_maintenance(REPO, dict(item, name=VERIFIED)))


def read_snapshot(filename):
	"""Reject duplicate fields in every offline inventory, including recovery reads."""
	return json.loads(Path(filename).read_text(), object_pairs_hook=inventory_object)


def maintenance_cli():
	"""Keep standalone maintenance independent of event metadata and live dispatch."""
	import argparse

	parser = argparse.ArgumentParser(prog="nightly.py maintain", allow_abbrev=False)
	parser.add_argument("--dry-run", action="store_true")
	parser.add_argument("--repo", required=True)
	parser.add_argument("--snapshot", action="store_true")
	args = parser.parse_args(sys.argv[2:])
	if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]*/[a-zA-Z0-9_.-]+", args.repo)
			or args.repo.split("/")[1] in (".", "..")):
		# Require an explicit owner and repository for all API paths.
		parser.error("expected OWNER/REPO")
	if args.snapshot and not args.dry_run:
		# Saved evidence is solely for offline inspection.
		parser.error("--snapshot requires --dry-run")
	calls = dict(releases=0, pointer=0, tags=0, compare=0)
	try:
		if args.dry_run:
			# A preview has no path to a mutation, even when planning fails.
			snapshot = collect("repos/" + args.repo, calls)
			report = {"decision": plan(snapshot), "calls": calls, "pointer": snapshot["pointer"]}
			if args.snapshot:
				# Include draft metadata only when explicitly requested for offline replay.
				report["snapshot"] = snapshot
		else:
			# Only this path may apply decisions from a fresh collection.
			report = apply_maintenance(args.repo)
	except (OSError, subprocess.CalledProcessError, KeyError, TypeError, ValueError) as error:
		# Incomplete evidence must never fall through to a workflow operation.
		print(json.dumps({"error": str(error), **({"calls": calls} if args.dry_run else {})}))
		return 1
	print(json.dumps(report))
	return 0


if __name__ == "__main__":
	if sys.argv[1:2] == ["maintain"]:
		# Standalone maintenance never loads a build or dispatches a workflow entry point.
		sys.dont_write_bytecode = True
		sys.exit(maintenance_cli())

	if len(sys.argv) > 1 and sys.argv[1] in ("plan", "plan-created"):
		# Offline snapshots can never enter workflow dispatch or write bytecode.
		sys.dont_write_bytecode = True
		try:
			if sys.argv[1] == "plan-created":
				# Feed the same recovery policy offline, without any workflow credentials.
				_, _, release_id, tag, *files = sys.argv
				snapshots = (read_snapshot(f) for f in files)
				item = created_candidate(int(release_id), tag, snapshots)
				decision = {"action": "publish", "id": item["id"], "tag": item["tag_name"]}
			else:
				# A single snapshot still describes an ordinary planning request.
				_, _, filename = sys.argv
				decision = plan(read_snapshot(filename))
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
