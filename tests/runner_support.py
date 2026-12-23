# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Shared runner paths, source builds and checks for compiler reports."""

from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from reproduction import compiler_root
from runner.operations import binding_args, report, unique


# Bootstrap-only syntax and raw assembler forwarding still exercise Stage 1 directly.
bootstrap = "bootstrap/xllc.py"
llvm = Path(os.environ.get("LLVM_BIN", ""))
build = Path("build")
compiler = os.environ.get("COMPILER", "build/xllc")


def bootstrap_api():
	"""Load an independent translator without runpy changing sys.argv or sys.modules."""
	spec = spec_from_file_location("fixture_bootstrap", bootstrap)
	driver = module_from_spec(spec)
	spec.loader.exec_module(driver)
	return driver


def stable_expansion(name, path):
	"""Require two identical expansions from the same bootstrap instance."""
	driver = bootstrap_api()
	source = driver.read_module(path, registrations=binding_args()[1:])
	ir = driver.expand(source)
	if ir != driver.expand(source):
		# Counters and literal collections must start fresh for each module.
		sys.exit(f"{name}: unstable generated text")
	return ir


def run_example(name, expected, directory="tests/run", stderr=None, *, builder=compiler):
	"""Check deterministic bootstrap output and run the selected compiler's bitcode."""
	path = Path(directory) / (name + ".xlls")
	output = build / (name + ".bc")
	ir = stable_expansion(name, path)
	subprocess.run([builder, "build", path, *binding_args(), "-o", output], check=True)
	result = subprocess.run([llvm / "lli", output], timeout=10, capture_output=stderr is not None)
	if result.returncode != expected:
		# Use the unoptimized program's observable result as the integration gate.
		sys.exit(f"{name}: expected {expected}, got {result.returncode}")
	if stderr is not None and (result.stdout or result.stderr != stderr):
		# A duplicated diagnostic or output on the wrong stream is a failure.
		sys.exit(f"{name}: unexpected streams: {result}")
	return ir


def project_headers():
	"""Find explicitly registered C providers by key, independent of file names."""
	result = subprocess.run([build / "xllc", "inspect", "--bindings", *binding_args(), "--json"],
		capture_output=True, timeout=15)
	return {row["key"]: Path(row["origin"]) for row in report(result, 0)["bindings"]
		if row.get("registration") == "cli" and row["ecosystem"] == "c"}


def inspect_json(path, status=0, *, ops=None):
	"""Run without LLVM on PATH and check text parity for each primary error."""
	# Omit the positional argument only for the usage case.
	inputs = [] if path is None else [path]

	def invoke(*flags):
		"""Retain both renderings in the job when the caller owns a private fixture."""
		if ops is not None:
			# No child may consult a sibling's tool directory or mutable environment.
			missing = str(ops.case.cwd / "no-tools")
			return ops.run("inspect", [ops.config.native, "inspect", *inputs, *ops.bindings, *flags], status=status,
				env={"PATH": missing, "LLVM_BIN": missing}, inputs=inputs)
		args = [build / "xllc", "inspect", *inputs, *binding_args()]
		env = {**os.environ, "PATH": str(build / "no-tools"), "LLVM_BIN": str(build / "no-tools")}
		return subprocess.run([*args, *flags], env=env, capture_output=True, timeout=15)

	doc = report(invoke("--json"), status)
	if status:
		# Failed collection must never publish incomplete declarations.
		text = invoke()
		codes = re.findall(rb"error\[([a-z0-9_]+)\]", text.stderr)
		if (text.returncode != status or text.stdout or set(doc) != {"success", "diagnostics"} or
				codes != [item["code"].encode() for item in doc["diagnostics"]]):
			# Unlocated errors use the same code in both renderers too.
			sys.exit(f"diagnostic mismatch: {text}, {doc}")
	return doc


def selected(data, item, key="range"):
	"""Read a half-open selection from the original bytes, before UTF-8 decoding."""
	start, end = item[key]
	if not 0 <= start <= end <= len(data):
		# Python slicing alone would silently clamp out-of-bounds endpoints.
		sys.exit(f"bad {key}: {item}")
	return data[start:end].decode()


def fingerprint(data):
	"""Compute FNV-1a over the original binary contents, including zero bytes."""
	value = 14695981039346656037
	for byte in data:
		# Wrap at the same width as the native unsigned multiply.
		value = ((value ^ byte) * 1099511628211) & ((1 << 64) - 1)
	return f"{value:016x}"


def development_paths(config):
	"""Map the selected checkout source to a path inside each private copy."""
	source = config.root / config.env.get("XLLC_ROOT", "src/xllc.xlls")
	try:
		# Resolve both absolute overrides and symlinks before joining a writable tree.
		relative = source.resolve().relative_to(config.root.resolve() / "src")
	except ValueError:
		# The development checks deliberately edit this file during the build.
		raise ValueError(f"native_development: XLLC_ROOT must be under src: {source}") from None
	selected = Path("src") / relative
	# Keep relative includes valid when switching roots, even for nested sources.
	index = 1
	alternate = selected.with_name(f"alternate root #{index}.xlls")
	while (config.root / alternate).exists():
		# Never replace a maintained input while preparing the alternate copy.
		index += 1
		alternate = selected.with_name(f"alternate root #{index}.xlls")
	return selected, alternate, os.path.relpath("alias.ll", selected.parent)


def source_build(root, *, source=compiler_root, environ=None):
	"""Prepare a source-only Make fixture and trace each Python invocation."""
	shutil.copyfile("Makefile", root / "Makefile")
	shutil.copytree("src", root / "src")
	shutil.copytree("bindings", root / "bindings")
	(root / "tools").mkdir()
	for tool in ("build-info.sh", "bindings.py", "generate_bindings.py"):
		# Source-only builds must regenerate both inputs without prebuilt files.
		shutil.copy(Path("tools") / tool, root / "tools" / tool)
	(root / "bootstrap").mkdir()
	shutil.copy("bootstrap/xllc.py", root / "bootstrap/xllc.py")
	# Record Python's actual invocation independently of Make's recipe echo.
	probe = root / "python3"
	probe.write_text("""#!/bin/sh
# Record the bootstrap translation and delegate to the harness interpreter.
# Inventory checks and generation are independent of compiler selection.
if [ "$2" != tools/generate_bindings.py ]; then
	printf '%s\\n' "$@" >> python.args
fi
exec "$INTERPRETER" "$@"
""")
	probe.chmod(0o755)
	env = dict(os.environ if environ is None else environ)
	env["PATH"] = str(root) + os.pathsep + env["PATH"]
	env["INTERPRETER"] = sys.executable
	# This private tree has its own maintained headers and no external configuration.
	env.pop("BINDINGS_DIR", None)
	# A source archive has no .git and must not inherit the parent checkout's revision.
	env["XLLC_BUILD_VERSION"] = "261219.1114-2e5445d"
	# The outer Make has already applied host SDK flags. Pass them through once.
	args = ["make", f"XLLC_ROOT={source}"]
	if "LDFLAGS" in env:
		# Command-line assignment prevents appending the SDK options a second time.
		args.append("LDFLAGS=" + env["LDFLAGS"])
	return args, env
