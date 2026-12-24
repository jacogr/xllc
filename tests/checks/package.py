# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Verify distribution archives, platform sets and offline nightly recovery."""

import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

from runner.support import build


def check_package_set(work, root, tools, info):
	"""Exercise the data-only set check using synthetic platform labels on one host."""
	import hashlib

	verify_set = runpy.run_path("tools/verify_package.py")["verify_set"]
	artifacts = work / "artifacts"
	version, revision = info["version"], info["revision"]

	def write(host, **changes):
		"""Recompute the digest even for mismatched payloads to isolate each check."""
		directory = artifacts / ("xllc-" + host)
		directory.mkdir(parents=True, exist_ok=True)
		(root / "manifest.json").write_text(json.dumps({**info, "platform": host, **changes}))
		name = f"xllc-{version}-{host}"
		archive = directory / (name + ".tar.gz")
		with archive.open("wb") as stream:
			# These archives exercise set membership only and are never executed.
			tools["write_archive"](root, stream, name)
		checksum = directory / (archive.name + ".sha256")
		checksum.write_text(f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n")
		return checksum

	def reject(reason):
		"""Require failure for the intended invariant rather than an incidental error."""
		try:
			verify_set(artifacts, version, revision)
		except ValueError as error:
			# A different diagnostic could hide a broken earlier fixture.
			if reason in str(error):
				return
			raise
		sys.exit(f"native_package: accepted invalid set, expected {reason}")

	write("linux-x86_64")
	write("linux-arm64")
	reject("each native platform")
	sidecar = write("darwin-arm64")
	verify_set(artifacts, version, revision)
	sidecar.write_text("bad checksum\n")
	reject("checksum mismatch")
	sidecar.unlink()
	reject("expected only")
	for mismatch in ({"revision": "0" * 40}, {"version": "0.0.0"}, {"platform": "linux-arm64"}):
		# Each member must identify the same checkout and its assigned host.
		write("darwin-arm64", **mismatch)
		reject("manifest mismatch")
	# Recomputed checksums must not hide a changed license or a legacy header tree.
	license_file = root / "LICENSE-MIT"
	license_file.write_bytes(b"stale license\n")
	write("darwin-arm64")
	reject("mismatched LICENSE-MIT")
	shutil.copyfile("LICENSE-MIT", license_file)
	header = root / "share/xllc/bindings/stdio.xlls"
	header.parent.mkdir(parents=True)
	header.write_bytes(b"stale binding\n")
	write("darwin-arm64")
	reject("invalid archive layout")


def native_package():
	"""Verify a native package independently of its temporary install prefix."""
	from checks.nightly import check_recovery
	import hashlib
	import platform
	import tarfile

	tools = runpy.run_path("tools/package.py")
	for system, machine, expected in (
		("Linux", "x86_64", "linux-x86_64"),
		("Linux", "aarch64", "linux-arm64"),
		("Darwin", "arm64", "darwin-arm64"),
	):
		# Native runners and archive consumers share these exact platform names.
		if tools["platform_name"](system, machine) != expected:
			# Catch differences between uname and the Test matrix.
			sys.exit(f"native_package: unexpected platform for {system} {machine}")

	with tempfile.TemporaryDirectory(dir=build, prefix="package test ") as folder:
		work = Path(folder).resolve()
		archive = tools["package"](work)
		version = "0.0." + (build / "version.txt").read_text().strip()
		host = sys.platform + "-" + platform.machine().replace("aarch64", "arm64")
		name = f"xllc-{version}-{host}"
		digest = hashlib.sha256(archive.read_bytes()).hexdigest()
		checksum = work / (archive.name + ".sha256")
		if archive.name != name + ".tar.gz" or checksum.read_text() != f"{digest}  {archive.name}\n":
			# The sidecar must work from any directory containing the pair.
			sys.exit(f"native_package: incorrect name or checksum for {archive}")
		files = {"bin/xllc": build / "xllc", "README.md": Path("docs/distribution.md"),
			"LICENSE-MIT": Path("LICENSE-MIT"), "LICENSE-APACHE": Path("LICENSE-APACHE")}
		expected = sorted(f"{name}/{path}" for path in [*files, "manifest.json"])
		with tarfile.open(archive, "r:gz") as payload:
			# Require exactly the expected relative regular files before extracting.
			if sorted(payload.getnames()) != expected or not all(item.isfile() for item in payload):
				# Reject duplicates, links, staging names and unrelated checkout files.
				sys.exit(f"native_package: unexpected contents {payload.getnames()}")
			payload.extractall(work)
		root = work / name
		for relative, source in files.items():
			# Check the actual final compiler and unmodified distribution inputs.
			if (root / relative).read_bytes() != source.read_bytes():
				# A matching version alone cannot distinguish the two generations.
				sys.exit(f"native_package: wrong contents for {relative}")
		revision = version.split("-")[-1]
		if Path(".git").exists():
			# A Git checkout must retain the full revision for cross-host comparison.
			revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
		info = json.loads((root / "manifest.json").read_bytes())
		if info != {"version": version, "platform": host, "revision": revision}:
			# Only portable build identity belongs in the manifest.
			sys.exit(f"native_package: unexpected metadata {info}")
		actual = subprocess.check_output([root / "bin/xllc", "--version"], cwd=work, text=True, timeout=15)
		if actual != f"xllc {version}\n":
			# The extracted executable must run independently of the staging prefix.
			sys.exit(f"native_package: unexpected version {actual!r}")
		check_package_set(work, root, tools, info)
		check_recovery()
