# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Package the final host compiler through the same install target as local users."""

import gzip
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile


def platform_name(system, machine):
	"""Use the native Test matrix names, including Linux's aarch64 spelling."""
	host = (system.lower(), {"aarch64": "arm64"}.get(machine, machine))
	if host not in (("linux", "x86_64"), ("linux", "arm64"), ("darwin", "arm64")):
		# Never label another architecture as a supported native binary.
		raise SystemExit(f"unsupported package host: {system} {machine}")
	return "-".join(host)


def identity(compiler):
	"""Cross-check the installed executable against Make's embedded build component."""
	version = subprocess.check_output([compiler, "--version"], text=True).strip()
	component = Path("build/version.txt").read_text().strip()
	if not re.fullmatch(r"xllc [0-9]+\.[0-9]+\." + re.escape(component), version):
		# The archive name and manifest must describe the actual staged compiler.
		raise SystemExit(f"compiler version {version!r} does not match {component!r}")
	revision = component.split("-")[-1]
	if Path(".git").exists():
		# Use the full commit when available, retaining the short ID for source archives.
		head = subprocess.check_output(["git", "--git-dir=.git", "rev-parse", "HEAD"], text=True).strip()
		if not head.startswith(revision):
			# A stale executable or unrelated override cannot represent this checkout.
			raise SystemExit(f"compiler revision {revision} does not match HEAD {head}")
		revision = head
	return {"version": version.split()[1], "revision": revision,
		"platform": platform_name(platform.system(), platform.machine())}


def write_archive(stage, archive, name):
	"""Use relative names, stable ordering and no local user or timestamp metadata."""
	with gzip.GzipFile(filename="", mode="wb", fileobj=archive, mtime=0) as compressed:
		with tarfile.open(fileobj=compressed, mode="w") as tar:
			for source in sorted(stage.rglob("*")):
				# The extractor creates parent directories from the relative file names.
				if source.is_dir():
					continue
				entry = tarfile.TarInfo(f"{name}/{source.relative_to(stage).as_posix()}")
				metadata = source.stat()
				entry.size = metadata.st_size
				entry.mode = metadata.st_mode & 0o777
				with source.open("rb") as stream:
					# Only the staged payload enters the archive.
					tar.addfile(entry, stream)


def package(destination):
	"""Stage once beneath build and publish only completed output files."""
	with tempfile.TemporaryDirectory(dir="build", prefix="package-") as folder:
		work = Path(folder)
		stage = work / "root"
		# The parent Make target has already built final B with the selected toolchain.
		subprocess.run(["make", "-o", "build/xllc", "install", f"DESTDIR={stage}", "PREFIX=",
			f"BINDINGS_DIR={stage}/share/xllc/bindings"], check=True)
		info = identity(stage / "bin/xllc")
		for license_name in ("LICENSE-APACHE", "LICENSE-MIT"):
			# Preserve both licence texts verbatim.
			shutil.copyfile(license_name, stage / license_name)
		shutil.copyfile("docs/distribution.md", stage / "README.md")
		(stage / "manifest.json").write_text(json.dumps(info, indent=2) + "\n")
		name = f"xllc-{info['version']}-{info['platform']}"
		archive = work / (name + ".tar.gz")
		with archive.open("wb") as stream:
			# Finish the gzip trailer before hashing the compressed bytes.
			write_archive(stage, stream, name)
		checksum = work / (archive.name + ".sha256")
		checksum.write_text(f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n")
		destination.mkdir(parents=True, exist_ok=True)
		archive.replace(destination / archive.name)
		checksum.replace(destination / checksum.name)
		return destination / archive.name


if __name__ == "__main__":
	# Make owns the build graph and invokes this script from the source root.
	print(package(Path("build/dist")))
