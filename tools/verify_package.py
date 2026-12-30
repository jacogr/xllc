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


def smoke(root, version, cwd):
	"""Relocate the executable and link a local provider outside the package."""
	env = os.environ.copy()
	env.pop("BINDINGS_DIR", None)
	env.pop("LLVM_BINDINGS_DIR", None)
	env.pop("LIB_DIR", None)
	if sys.platform == "darwin" and not env.get("SDKROOT"):
		# Make's SDK flags are local to the build, so select the active SDK here.
		env["SDKROOT"] = subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
	# Copy just the executable to an unrelated directory outside the extracted tree.
	driver = cwd / "relocated compiler/bin/xllc"
	driver.parent.mkdir(parents=True)
	shutil.copy2(root / "bin/xllc", driver)
	if subprocess.check_output([driver, "--version"], cwd=cwd, env=env) != f"xllc {version}\n".encode():
		# The manifest and the extracted program must agree.
		raise ValueError("installed compiler version mismatch")
	# Use a fresh module root independent of the installed compiler and checkout.
	project = cwd / "local project"
	project.mkdir()
	provider = project / "modules/package_probe.h.xlls"
	provider.parent.mkdir()
	helper = project / "local library/seed.xlls"
	helper.parent.mkdir()
	helper.write_text("&const SEED = 35\n")
	provider.write_text("declare i32 @package_add(i32)\n")
	source = project / "main.xlls"
	source.write_text("&import <package_probe.h> { @package_add }\n"
		"&import <lib:seed> { &SEED }\n"
		"define i32 @main() { &ret @package_add(&SEED) }\n")
	module = ["--no-config", source, "-I", provider.parent, "-I", f"lib={helper.parent}"]
	report = json.loads(subprocess.check_output([driver, "inspect", *module, "--json"], cwd=cwd, env=env))
	origins = [(row.get("header"), row["provider_source"]) for row in report["imports"]]
	if (not report["success"] or report["sources"] != [str(source), str(provider), str(helper)]
			or origins != [("package_probe.h", 1), ("lib:seed", 2)]):
		# The selected import must resolve to this file even if another provider exists.
		raise ValueError(f"unexpected binding origins: {origins}, sources: {report['sources']}")
	# Compile the implementation separately so the link needs the supplied object.
	obj = project / "answer.o"
	clang = [Path(env.get("LLVM_BIN", "")) / "clang"]
	if sys.platform == "darwin":
		# Use the same SDK for the C object and the relocated compiler's link.
		clang.extend(["-isysroot", env["SDKROOT"]])
	subprocess.run([*clang, "-x", "c", "-c", "-", "-o", obj], cwd=cwd, env=env, check=True,
		input=b"int package_add(int seed) { return seed + 7; }\n")
	app = project / "consumer"
	subprocess.run([driver, "build", *module, "--emit=exe", "--link-input", obj, "-o", app],
		cwd=cwd, env=env, check=True)
	result = subprocess.run([app], cwd=cwd, env=env, capture_output=True, timeout=15)
	if result.returncode != 42 or result.stdout or result.stderr:
		# Both the imported constant and the external implementation determine the result.
		raise ValueError(f"unexpected installed consumer result: {result}")
	return driver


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
		smoke(work / name, version, work)
		mode = "downloaded" if args.downloaded else "archive"
		print(f"Verified {mode} consumer with <package_probe.h> from package_probe.h.xlls and linked exit status 42")
		print(f"Verified {name} at {args.revision}")


if __name__ == "__main__":
	# Package errors and failed subprocesses must fail the current CI step.
	main()
