# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Verify one native install or the complete set downloaded from a master run."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile


PLATFORMS = ("linux-x86_64", "linux-arm64", "darwin-arm64")


def verify(directory, platform, version, revision, work=None, downloaded=False):
	"""Check the exact pair and its payload before extracting any native files."""
	name = f"xllc-{version}-{platform}"
	archive = directory / (name + ".tar.gz")
	checksum = directory / (archive.name + ".sha256")
	if set(directory.iterdir()) != {archive, checksum}:
		# Never select the first available version from a mixed directory.
		raise ValueError(f"{directory}: expected only {archive.name} and its checksum")
	digest = hashlib.sha256(archive.read_bytes()).hexdigest()
	if checksum.read_bytes() != f"{digest}  {archive.name}\n".encode():
		# Check the filename as well as the compressed bytes.
		raise ValueError(f"{archive}: checksum mismatch")

	files = {"README.md": Path("docs/distribution.md"), "LICENSE-MIT": Path("LICENSE-MIT"),
		"LICENSE-APACHE": Path("LICENSE-APACHE")}
	expected = sorted(f"{name}/{path}" for path in [*files, "manifest.json", "bin/xllc"])
	with tarfile.open(archive, "r:gz") as payload:
		if sorted(payload.getnames()) != expected or not all(item.isfile() for item in payload):
			# Reject missing or duplicate members, links and any unexpected paths.
			raise ValueError(f"{archive}: invalid archive layout")
		info = json.load(payload.extractfile(name + "/manifest.json"))
		if info != {"version": version, "platform": platform, "revision": revision}:
			# A matching filename alone cannot establish build identity.
			raise ValueError(f"{archive}: manifest mismatch")
		binary = payload.getmember(name + "/bin/xllc")
		if not binary.size or binary.mode != 0o755:
			# The archive must preserve a runnable executable on every platform.
			raise ValueError(f"{archive}: missing executable content or mode")
		if work is not None and not downloaded:
			# Only the native runner has the tested final compiler for comparison.
			files["bin/xllc"] = Path("build/xllc")
		for path, source in files.items():
			# Compare the actual installed inputs with this commit's copies.
			if payload.extractfile(name + "/" + path).read() != source.read_bytes():
				# A newly generated checksum could otherwise hide stale files.
				raise ValueError(f"{archive}: mismatched {path}")
		if work is not None:
			# Extract only the validated native payload into a fresh private directory.
			payload.extractall(work)
	return name


def smoke(root, version):
	"""Exercise the relocated compiler using its embedded libc bindings."""
	env = os.environ.copy()
	env.pop("XLLC_BINDINGS_DIR", None)
	if sys.platform == "darwin" and not env.get("SDKROOT"):
		# Make's SDK flags are local to the build, so select the active SDK here.
		env["SDKROOT"] = subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
	# Copy just the executable to an unrelated directory outside the extracted tree.
	cwd = root.parent
	driver = cwd / "relocated compiler/xllc"
	driver.parent.mkdir()
	shutil.copy2(root / "bin/xllc", driver)
	if subprocess.check_output([driver, "--version"], cwd=cwd, env=env) != f"xllc {version}\n".encode():
		# The manifest and the extracted program must agree.
		raise ValueError("installed compiler version mismatch")
	source = cwd / "length.xlls"
	source.write_text(r'''&import <string.h> as text
&import <stdio.h> as io

; Exercise a typed temporary stream with the relocated compiler.
define i32 @main() {
	%stream: ptr(io::%FILE) = io::@tmpfile()
	; Only a successfully opened stream needs cleanup.
	&if icmp eq ptr %stream, null { &ret 1 }
	; Close the temporary stream before printing the length.
	&if icmp ne i32 &(io::@fclose(%stream)), 0 { &ret 2 }
	%length = text::@strlen(&z"hello")
	call i32 (ptr, ...) io::@printf(ptr &z"%zu\0A", i64 %length)
	ret i32 0
}
''')
	report = json.loads(subprocess.check_output([driver, "inspect", source, "--json"], cwd=cwd, env=env))
	expected = {source, Path("builtin/string.xlls"), Path("builtin/stdio.xlls")}
	if set(map(Path, report["sources"])) != expected:
		# A working system installation must never rescue a broken package.
		raise ValueError(f"unexpected binding origins: {report['sources']}")
	app = cwd / "length"
	subprocess.run([driver, "build", source, "--emit=exe", "-o", app], cwd=cwd, env=env, check=True)
	if subprocess.check_output([app], cwd=cwd, env=env) != b"5\n":
		# Observe a real libc result after linking and running outside the checkout.
		raise ValueError("installed length consumer did not print 5")
	print("Installed libc consumer printed 5")


def verify_set(directory, version, revision):
	"""Require one native artifact per supported platform, all for the same build."""
	if {item.name for item in directory.iterdir()} != {"xllc-" + host for host in PLATFORMS}:
		# A partial set cannot pass just because every downloaded archive is valid.
		raise ValueError("expected exactly one artifact for each native platform")
	for host in PLATFORMS:
		# Validate foreign archives as data without running them.
		verify(directory / ("xllc-" + host), host, version, revision)


def main():
	"""Select native execution or cross-platform comparison for the checked-out revision."""
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("revision")
	mode = parser.add_mutually_exclusive_group(required=True)
	mode.add_argument("--platform", choices=PLATFORMS)
	mode.add_argument("--set", type=Path)
	parser.add_argument("--downloaded", action="store_true",
		help="nightly download already compared byte-for-byte with CI by digest")
	args = parser.parse_args()
	if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != args.revision:
		# Match the workflow event independently of the files in the download.
		raise ValueError("checkout does not match requested revision")
	version = "0.0." + Path("build/version.txt").read_text().strip()
	if not version.endswith("-" + args.revision[:7]):
		# Never accept a stale version file from a different checkout.
		raise ValueError("version does not match requested revision")
	if args.set:
		# The set check uses no LLVM tools or compiler build.
		verify_set(args.set, version, args.revision)
		print(f"Verified xllc {version} at {args.revision} for {', '.join(PLATFORMS)}")
		return
	with tempfile.TemporaryDirectory(prefix="xllc package ", dir=os.environ.get("RUNNER_TEMP")) as folder:
		work = Path(folder).resolve()
		if Path.cwd().resolve() in work.parents:
			# Refuse to test relocation inside the source checkout.
			raise ValueError("choose a temporary directory outside the checkout")
		name = verify(Path("build/dist"), args.platform, version, args.revision, work, args.downloaded)
		smoke(work / name, version)
		print(f"Verified {name} at {args.revision}")


if __name__ == "__main__":
	# Package errors and failed subprocesses must fail the current CI step.
	main()
