# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Development-only string.h address and simple LLVM signature audit."""

import argparse
import json
import os
from pathlib import Path
import platform
import re
import runpy
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "build/bindings-audit"
BOOTSTRAP = runpy.run_path(str(ROOT / "bootstrap/xllc.py"))
# ISO C11 7.24, excluding optional Annex K. Never infer membership from includes.
REVIEWED = """memchr memcmp memcpy memmove memset strcat strchr strcmp strcoll strcpy
strcspn strerror strlen strncat strncmp strncpy strpbrk strrchr strspn strstr strtok strxfrm""".split()
FEATURES = """__STDC_VERSION__ __STRICT_ANSI__ _POSIX_C_SOURCE _XOPEN_SOURCE _GNU_SOURCE
_DEFAULT_SOURCE _DARWIN_C_SOURCE __DARWIN_C_LEVEL __DARWIN_C_FULL _FILE_OFFSET_BITS _FORTIFY_SOURCE""".split()


TYPE_PREFIX = "XllcAuditType_"


def ast_roots(text):
	"""Decode Clang's filtered dump, which separates JSON objects with whitespace."""
	decoder = json.JSONDecoder()
	offset = 0
	while offset < len(text):
		# raw_decode starts exactly at a value, including after the previous root.
		if text[offset].isspace():
			offset += 1
			continue
		root, offset = decoder.raw_decode(text, offset)
		yield root


def type_tree(node, macros):
	"""Retain the source type at each level, excluding addresses and other unstable AST IDs."""
	kind = node.get("kind")
	spelling = (node.get("type") or {}).get("qualType")
	tree = dict(kind=kind, spelling=spelling)
	children = node.get("inner") or []

	def width(name):
		"""Convert target storage bytes to bits without consulting the Python host."""
		size = macros.get("__SIZEOF_" + name + "__")
		bits = macros.get("__CHAR_BIT__")
		if not all(value and value.isdecimal() and int(value) > 0 for value in (size, bits)):
			# Missing target evidence must never default to the build machine's widths.
			tree["review"] = "missing target width"
			return None
		return int(size) * int(bits)

	if kind == "FunctionProtoType":
		# The result precedes all fixed arguments, even in a variadic callback.
		tree.update(cc=node.get("cc"), variadic=node.get("variadic", False))
		if not children:
			# An absent result is not evidence for a void function.
			tree["review"] = "missing function result"
		else:
			tree["result"] = type_tree(children[0], macros)
			tree["parameters"] = [type_tree(child, macros) for child in children[1:]]
			if tree["cc"] != "cdecl":
				# Unknown and non-C conventions require independent ABI review.
				tree["review"] = "missing or unsupported calling convention"
	elif kind in ("PointerType", "QualType", "TypedefType", "ElaboratedType", "ParenType"):
		# Keep typedefs and qualifiers in place rather than flattening pointer chains.
		if kind == "PointerType":
			# Consult target pointer storage even for pointers to incomplete types.
			tree["bits"] = width("POINTER")
		elif kind == "QualType":
			# Use the AST's qualifiers, including platform-specific restrict spellings.
			tree["qualifiers"] = (node.get("qualifiers") or "").split()
			if tree["qualifiers"] != ["const"]:
				# Never silently discard unknown, volatile or restrictive annotations.
				tree["review"] = "missing or unsupported qualifiers"
		elif kind == "TypedefType":
			# Retain the public name independently of the underlying SDK aliases.
			tree["name"] = (node.get("decl") or {}).get("name") or spelling
		if len(children) == 1:
			# A single nested type is required at every level of indirection.
			tree["inner"] = type_tree(children[0], macros)
		else:
			tree["review"] = "missing or ambiguous underlying type"
	elif kind == "BuiltinType":
		# Plain char signedness is target-dependent. Explicit signed char never is.
		base = (spelling or "").removeprefix("unsigned ").removeprefix("signed ")
		if base == "char" and macros.get("__CHAR_BIT__", "").isdecimal():
			tree["bits"] = int(macros["__CHAR_BIT__"])
			tree["signed"] = spelling == "signed char" or (spelling == "char" and "__CHAR_UNSIGNED__" not in macros)
		elif base in ("short", "int", "long", "long long", "__int128"):
			# All integer storage widths come from the same preprocessing profile.
			tree["bits"] = width(base.strip("_").upper().replace(" ", "_"))
			tree["signed"] = not spelling.startswith("unsigned ")
		elif spelling in ("float", "double", "long double"):
			# A storage size does not establish a floating-point representation or calling ABI.
			tree["bits"] = width(spelling.upper().replace(" ", "_"))
			tree.setdefault("review", "floating-point ABI requires review")
		elif spelling != "void":
			# Void is a complete description of an absent result or untyped pointee.
			tree["review"] = "unsupported builtin type"
	elif kind == "RecordType":
		# A tag alone establishes neither layout nor a reviewed opaque mapping.
		tree["name"] = (node.get("decl") or {}).get("name")
		tree["review"] = "record requires layout or handle review"
	else:
		# Keep recoverable child evidence without guessing an unknown wrapper's meaning.
		tree["review"] = "unsupported type node"
		tree["children"] = [type_tree(child, macros) for child in children]
	if not spelling:
		# Incomplete ASTs must be distinguishable from ordinary unqualified types.
		tree["review"] = "missing source spelling"
	return tree


def probe_types(text, names, macros):
	"""Associate only requested typedef roots with public names, ignoring redeclaration IDs."""
	result = dict.fromkeys(names)
	for root in ast_roots(text):
		# Clang's filter is a substring search. Exclude unrelated SDK declarations.
		label = root.get("name") or ""
		if root.get("kind") != "TypedefDecl" or not label.startswith(TYPE_PREFIX):
			continue
		name = label[len(TYPE_PREFIX):]
		if name not in result:
			# An incidental declaration cannot enlarge the reviewed inventory.
			continue
		# The expression subtree contains a reference, not a second signature.
		nodes = [node for wrapper in (root.get("inner") or []) if wrapper.get("kind") == "TypeOfExprType"
			for node in (wrapper.get("inner") or []) if (node.get("kind") or "").endswith("Type")]
		if len(nodes) == 1:
			# Follow the type child, never the ParenExpr reference beside it.
			tree = type_tree(nodes[0], macros)
		else:
			# Do not attempt to reconstruct a pointer chain from display text.
			tree = {"review": "missing or ambiguous typeof detail"}
		if result[name] is None or result[name] == tree:
			# Identical redeclarations count exactly once.
			result[name] = tree
		else:
			# A disagreement is unresolved regardless of which declaration came first.
			result[name] = {"review": "conflicting type probes"}
	return {name: tree or {"review": "missing typedef probe"} for name, tree in result.items()}


def recover_types(compile_c, header, names, macros, *, source_path=None):
	"""Batch one filtered typeof probe per distinct public name using the audit profile."""
	names = list(dict.fromkeys(names))
	source = header + "".join(f"typedef __typeof__({name}) {TYPE_PREFIX}{name};\n" for name in names)
	if source_path is not None:
		# Synthetic probes must not overwrite the retained public-header batch.
		source_path.write_text(source)
	dump = compile_c(source, "-fsyntax-only", "-Xclang", "-ast-dump=json",
		"-Xclang", "-ast-dump-filter=" + TYPE_PREFIX)
	return probe_types(dump.stdout, names, macros)


def probe(clang, *, types=None):
	"""Probe reviewed addresses and optionally populate the caller's recursive type evidence."""
	flags = ["-std=c11", "-O0", "-fno-builtin"]
	if sys.platform == "darwin":
		# Use the selected macOS SDK even with a non-Apple Clang.
		sdk = os.environ.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
		flags.extend(["-isysroot", sdk])
	header = "#include <string.h>\n"
	source = header + "".join(f"__typeof__(&{name}) probe_{name} = &{name};\n" for name in REVIEWED)
	(WORK / "probe.c").write_text(source)

	def compile_c(text, *args):
		"""Feed stdin so LLVM module names never contain a temporary path."""
		return subprocess.run([clang, *flags, *args, "-x", "c", "-"], input=text, text=True,
			env={**os.environ, "LC_ALL": "C"}, capture_output=True, check=True)

	ir = compile_c(source, "-S", "-emit-llvm", "-o", "-").stdout
	(WORK / "probe.ll").write_text(ir)
	pre = compile_c(header, "-E", "-dM", "-v")
	macros = dict(re.findall(r"^#define (\w+) (.*)$", pre.stdout, re.M))
	paths = re.search(r"#include <[.]{3}> search starts here:(.*?)End of search list[.]", pre.stderr, re.S)
	target = re.search(r'^target triple = "([^"]+)"', ir, re.M)
	if not paths or not target:
		# Missing probe metadata would make the results impossible to attribute.
		raise ValueError("Clang did not report its include search paths and LLVM target")
	triple = target[1]
	arch = platform.machine().replace("aarch64", "arm64")
	if triple.split("-")[0].replace("aarch64", "arm64") != arch:
		# The binding selector follows the running host, never a cross target.
		raise ValueError(f"Clang target {triple} differs from host {arch}")
	if sys.platform == "darwin" and "apple-macos" in triple:
		# Ask about the same SDK supplied to the probe, including an explicit SDKROOT.
		libc = "macOS SDK " + subprocess.check_output(["xcrun", "--sdk", sdk, "--show-sdk-version"], text=True).strip()
	elif sys.platform == "linux" and "linux" in triple and "__GLIBC__" in macros:
		# These are the versions of the headers seen by this compiler.
		libc = f"glibc {macros['__GLIBC__']}.{macros['__GLIBC_MINOR__']}"
	else:
		# Do not label an unmatched SDK or a different Linux libc as supported.
		raise ValueError(f"unsupported host headers for {triple}")
	metadata = dict(target=triple, sdk_or_libc=libc, flags=flags,
		compiler=subprocess.check_output([clang, "--version"], text=True).splitlines()[0],
		features={key: macros.get(key) for key in FEATURES}, includes=[line.strip() for line in paths[1].strip().splitlines()])
	if types is not None:
		# The default audit neither requests recursive AST evidence nor changes its report.
		types.update(recover_types(compile_c, header, REVIEWED, macros, source_path=WORK / "types.c"))
	# Extra declarations may be transitive. They never increase the reviewed count.
	ast = json.loads(compile_c(header, "-fsyntax-only", "-Xclang", "-ast-dump=json").stdout)
	visible = {node["name"] for node in ast["inner"] if node["kind"] == "FunctionDecl"
		and not node.get("isImplicit") and not node["name"].startswith("_")}
	addresses = dict(re.findall(r"^@probe_(\w+) = .*?ptr (@[^, ]+)", ir, re.M))
	return metadata, visible, addresses, ir


def binding(path):
	"""Read active declarations with xllc and retain original skip comments and exports."""
	xllc = ROOT / "build/xllc"
	doc = json.loads(subprocess.check_output([xllc, "inspect", path, "--json"]))
	if doc["edges"]:
		# The pilot expects a self-contained header, with no imported declarations.
		raise ValueError("expected a standalone string.h binding")
	source = path.read_bytes()
	exports, skips = {}, {}
	for start, end in BOOTSTRAP["selected_ranges"](source, path, sys.platform):
		# Inactive branches cannot contribute skip reasons or physical aliases.
		for first, last in BOOTSTRAP["boundaries"](source, start, end, b"\n"):
			# Use the same validated mapping as the bootstrap.
			if source[first] == b"&export":
				BOOTSTRAP["export_name"](source, first, last, path, exports)
		for token in BOOTSTRAP["_atom"].finditer(source, start, end):
			# Multiline LLVM quotes can contain text that looks like a skip comment.
			if not token[0].startswith(b"; @skip "):
				continue
			if source[source.rfind(b"\n", 0, token.start()) + 1:token.start()].strip():
				# A trailing annotation is not a standalone omission record.
				continue
			line = token[0].decode().strip()
			match = re.fullmatch(r"; @skip (\w+) — (.+)", line.strip())
			if not match or match[1] in skips:
				# Never accept a missing reason or silently overwrite an earlier one.
				raise ValueError(f"malformed or duplicate skip: {line}")
			skips[match[1]] = match[2]
	names = {item["name"] for item in doc["declarations"] if item["kind"] == "function"
		and not item["definition"] and item["linkage"] == "external"}
	renamed = {name.decode(): alias[1:].decode() for alias, name in exports.items()}
	public = {renamed.get(name, name[1:]): name for name in names}
	if len(renamed) != len(exports) or not renamed.keys() <= names or len(public) != len(names):
		# Do not count duplicate physical aliases or overlapping public names twice.
		raise ValueError("unresolved or conflicting export")
	ir = subprocess.check_output([xllc, "expand", path], text=True)
	return public, skips, ir


def signatures(ir):
	"""Accept only simple integer and pointer prototypes with ordinary C calling convention."""
	result = {}
	source = ir.encode()
	for span in BOOTSTRAP["spans"](source, 0, len(source)):
		# Keep quoted newlines inside their statement, even for an unsupported declaration.
		if not source.startswith(b"declare ", span.start):
			continue
		line = source[span].decode()
		# Ignore non-ABI pointer facts, leaving unfamiliar types and attributes unverified.
		line = re.sub(r"\s+(?:noundef|nocapture|readonly|writeonly|noalias|nonnull)\b", "", line)
		line = re.sub(r"\s*,\s*", ", ", line)
		match = re.fullmatch(r"declare (ptr|i32|i64) (@[^ (]+)\(([^()]*)\)(?: #\d+)?", line)
		if match and re.fullmatch(r"(?:ptr|i32|i64)(?:, (?:ptr|i32|i64))*", match[3]):
			# Preserve argument order and arity independently of the physical name.
			result[match[2]] = f"{match[1]}({match[3]})"
	return result


def linker_name(symbol):
	"""Compare simple LLVM names after Darwin prefixing and explicit prefix suppression."""
	name = symbol[1:].strip('"')
	if name.startswith(r"\01"):
		# Clang emits this form for Darwin strerror even without a redirect.
		return name[3:]
	return "_" + name if sys.platform == "darwin" else name


def audit(clang, path):
	"""Partition reviewed names first, then verify only comparable bound entries."""
	host, visible, addresses, native = probe(clang)
	public, skips, ir = binding(path)
	expected, actual = signatures(native), signatures(ir)
	bound, skipped, missing = {}, {}, []
	stale = {name: skips[name] for name in skips.keys() - visible - set(REVIEWED)}
	conflicts = {name: skips[name] for name in skips.keys() & public.keys()}
	for name in REVIEWED:
		# A reviewed declaration and a skip are contradictory, never a verified match.
		if name in public:
			symbol, target = public[name], addresses.get(name)
			want, got = expected.get(target), actual.get(symbol)
			if name in conflicts or not target or not want or not got:
				# No conclusion about a signature outside the pilot's subset.
				status = "unverified"
			elif linker_name(target) != linker_name(symbol) or want != got:
				# A matching public name alone says nothing about ABI compatibility.
				status = "mismatch"
			else:
				status = "verified"
			bound[name] = dict(status=status, clang_symbol=target, binding_symbol=symbol,
				clang_signature=want, binding_signature=got)
		elif name in skips:
			# Preserve the reason for every intentional omission.
			skipped[name] = skips[name]
		else:
			# Unimplemented work remains missing.
			missing.append(name)
	inventory = runpy.run_path(str(ROOT / "tools/bindings.py"))["inventory"]
	return dict(header="string.h", scope="ISO C11 7.24 functions", host=host, bound=bound,
		unreviewed_headers=sorted(set(inventory(ROOT / "bindings")) - {"string.h"}),
		skipped=skipped, missing=missing, stale_skips=stale, conflicts=conflicts,
		unreviewed=sorted((visible | public.keys() | skips.keys()) - set(REVIEWED) - set(stale)),
		counts=dict(reviewed=len(REVIEWED), bound=len(bound), skipped=len(skipped), missing=len(missing),
			verified=sum(row["status"] == "verified" for row in bound.values())))


def main():
	"""Write deterministic local evidence, failing on contradictions or unverifiable bindings."""
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--binding", type=Path, default=ROOT / "bindings/string.xlls")
	parser.add_argument("--clang", default="clang")
	args = parser.parse_args()
	WORK.mkdir(parents=True, exist_ok=True)
	report = audit(args.clang, args.binding)
	output = json.dumps(report, indent=2, sort_keys=True) + "\n"
	(WORK / "report.json").write_text(output)
	print(output, end="")
	return bool(report["stale_skips"] or report["conflicts"] or report["counts"]["verified"] != len(report["bound"]))


if __name__ == "__main__":
	# Keep the development probe independent of normal builds and tests.
	try:
		sys.exit(main())
	except subprocess.CalledProcessError as error:
		# Surface diagnostics from the selected compiler.
		sys.exit(error.stderr or str(error))
	except (ValueError, OSError) as error:
		# Invalid inputs must never produce a successful coverage report.
		sys.exit(str(error))
