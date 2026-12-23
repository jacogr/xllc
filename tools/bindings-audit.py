# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Development-only libc address and LLVM signature audit."""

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
ABI = runpy.run_path(str(ROOT / "tools/binding_abi.py"))
PILOTS = ABI["PILOTS"]
REVIEWED = PILOTS["string.h"]
signatures = ABI["signatures"]
linker_name = ABI["linker_name"]
HANDLES = {"FILE": "%FILE", "DIR": "%DIR"}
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
	elif kind == "AttributedType":
		# Darwin annotates the comparator address. Accept only a single
		# nullability qualifier on an otherwise unchanged pointer spelling.
		marker = re.search(r" (_Nonnull|_Nullable|_Null_unspecified)\b", spelling or "")
		views = [type_tree(child, macros) for child in children]
		if (marker and len(views) == 1 and callback_pointer(views[0]) and
				spelling[:marker.start()] + spelling[marker.end():] == views[0]["spelling"]):
			# Retain the qualifier without inferring an XLLC borrow.
			tree["nullability"] = marker[1]
			tree["inner"] = views[0]
		else:
			# Calling convention attributes may carry both original and adjusted types.
			tree["review"] = "unsupported type attribute"
			tree["children"] = views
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
			if spelling == "long double" or tree["bits"] != {"float": 32, "double": 64}[spelling]:
				# Even an eight-byte long double can differ across the supported profiles.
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


def probe(clang, *, types=None, header_name="string.h", names=None):
	"""Probe reviewed addresses and optionally populate the caller's recursive type evidence."""
	flags = ["-std=c11", "-O0", "-fno-builtin"]
	if sys.platform == "darwin":
		# Use the selected macOS SDK even with a non-Apple Clang.
		sdk = os.environ.get("SDKROOT") or subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
		flags.extend(["-isysroot", sdk])
	names = PILOTS[header_name] if names is None else names
	header = ABI["probe_header"](header_name)
	source = ABI["address_probe"](header_name, names)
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
		types.update(recover_types(compile_c, header, names, macros, source_path=WORK / "types.c"))
	# Extra declarations may be transitive. They never increase the reviewed count.
	ast = json.loads(compile_c(header, "-fsyntax-only", "-Xclang", "-ast-dump=json").stdout)
	visible = {node["name"] for node in ast["inner"] if node["kind"] == "FunctionDecl"
		and not node.get("isImplicit") and not node["name"].startswith("_")}
	if header_name == "arpa/inet.h":
		# Darwin supplies macros where glibc exposes addressable byte-order functions.
		dispatch = set(re.findall(r"^#define (\w+)\(", pre.stdout, re.M))
		visible.update(dispatch.intersection(ABI["BYTE_ORDER"]))
	if header_name == "dlfcn.h":
		# Special lookup handles are macros, not addressable functions.
		visible.update(macros.keys() & {"RTLD_DEFAULT", "RTLD_NEXT"})
	if header_name == "sys/mman.h" and "MAP_FAILED" in macros:
		# The failure sentinel is a pointer macro on both systems.
		visible.add("MAP_FAILED")
	if header_name == "semaphore.h" and "SEM_FAILED" in macros:
		# The failure sentinel is a pointer macro on both systems.
		visible.add("SEM_FAILED")
	if header_name == "signal.h":
		# Recognize only the pointer sentinels present in the selected headers.
		visible.update(macros.keys() & set(ABI["SIGNAL_SENTINELS"]))
	if header_name in ("math.h", "sys/wait.h"):
		# Only observed function-like macros justify computed omission records.
		dispatch = set(re.findall(r"^#define (\w+)\(", pre.stdout, re.M))
		visible.update(dispatch.intersection(ABI["MATH_MACROS" if header_name == "math.h" else "WAIT_MACROS"]))
	addresses = ABI["addresses"](ir)
	return metadata, visible, addresses, ir


def binding(path, *, declarations=None):
	"""Read active declarations with xllc and retain original skip comments and exports."""
	xllc = ROOT / "build/xllc"
	doc = json.loads(subprocess.check_output([xllc, "inspect", path, "--json"]))
	if doc["edges"]:
		# The pilot expects a self-contained header, with no imported declarations.
		raise ValueError("expected a standalone binding")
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
	if declarations is not None:
		# Compare the active source spelling before offering annotation changes.
		for item in doc["declarations"]:
			# Inspect ranges are byte offsets in the standalone header.
			identity = item["name"]
			if identity.startswith('%"'):
				# Use the bootstrap's LLVM byte decoder so quoted providers share the same identity.
				key = BOOTSTRAP["decode_bytes"](identity[2:-1].encode())
				identity = "%" + key.decode("utf-8", errors="surrogateescape")
			if identity in HANDLES.values() and item.get("rhs") != "opaque":
				# A concrete or managed identity cannot be shared with a generated opaque provider.
				declarations[identity] = source[slice(*item["range"])].decode()
			if item["name"] in names:
				# Retain the physical function spelling for source comparisons.
				declarations[item["name"]] = source[slice(*item["range"])].decode()
	renamed = {name.decode(): alias[1:].decode() for alias, name in exports.items()}
	public = {renamed.get(name, name[1:]): name for name in names}
	if len(renamed) != len(exports) or not renamed.keys() <= names or len(public) != len(names):
		# Do not count duplicate physical aliases or overlapping public names twice.
		raise ValueError("unresolved or conflicting export")
	ir = subprocess.check_output([xllc, "expand", path], text=True)
	return public, skips, ir


def handle(node):
	"""Recognize reviewed public record typedefs without consulting private SDK tag names."""
	if node.get("kind") != "TypedefType" or node.get("name") not in HANDLES or "review" in node:
		# A similarly spelled record tag or private alias grants no public identity.
		return None
	inner = node.get("inner", {})
	while inner.get("kind") in ("ElaboratedType", "TypedefType") and "review" not in inner:
		# Follow only transparent SDK aliases to confirm the public record shape.
		inner = inner.get("inner", {})
	if inner.get("kind") == "RecordType" and inner.get("spelling"):
		# The public identity is sufficient only behind a pointer.
		return HANDLES[node["name"]]
	return None


def opaque_declarations(rows):
	"""Emit one definition per referenced identity in each self-contained source."""
	return "".join(f"{identity} = type opaque\n" for identity in HANDLES.values()
		if any(row["category"] in ("missing", "annotation") and identity in row["declaration"] for row in rows.values()))


def callback_pointer(node):
	"""Recognize an attributed callback view without choosing its convention."""
	pointer, _ = qualified_type(node)
	return (pointer.get("kind") == "PointerType"
		and qualified_type(pointer.get("inner", {}))[0].get("kind") == "FunctionProtoType")


def render_callback(node, reasons):
	"""Render only ordinary fixed signatures whose slots need no ABI extension."""
	notes = []
	if node.get("cc") != "cdecl" or "result" not in node or "review" in node:
		# A missing or unfamiliar convention can change the physical call.
		notes.append(node.get("review", "missing or unsupported calling convention"))
	elif node.get("variadic", True):
		# Keep the entire pointer opaque when the fixed prefix is insufficient.
		notes.append("variadic callback")
	else:
		# Render all slots before publishing any part of the prototype.
		result, abi = render_type(node["result"], notes)
		params = [render_type(arg, notes, parameter=True) for arg in node["parameters"]]
		if result == "ptr":
			# A lone group after ptr is parsed as its element, even with whitespace.
			notes.append("ambiguous unannotated pointer result")
		if abi not in ("void", "ptr", "i32", "i64") or any(
				value not in ("ptr", "i32", "i64") for _, value in params):
			# Narrow integer extension and aggregate conventions need separate evidence.
			notes.append("unsupported callback ABI")
		if not notes:
			# Separate a pointer result from the parameter list.
			return result + " (" + ", ".join(source for source, _ in params) + ")"
	reasons.extend(["opaque callback", *notes])
	return ""


def render_type(node, reasons, *, parameter=False, pointee=False):
	"""Return a source spelling and its predicted LLVM type, keeping const on the accessed slot."""
	readonly = False
	while "nullability" in node or node.get("kind") in ("ElaboratedType", "ParenType", "TypedefType", "QualType"):
		identity = handle(node)
		if pointee and identity:
			# Stop at the public typedef before reaching private layout details.
			return ("&const " if readonly else "") + identity, None
		# Only qualifiers between two pointer nodes describe the intervening slot.
		if node["kind"] == "QualType":
			# Top-level by-value const has no effect on access through the argument.
			readonly |= "const" in node["qualifiers"] and not parameter
		if "review" in node:
			# Preserve unsupported restrictions even when a partial spelling is available.
			reasons.append(f'{node["spelling"]}: {node["review"]}')
		node = node.get("inner", {})
	kind = node.get("kind")
	if "review" in node:
		# Unknown layouts and missing widths cannot become ordinary integer arguments.
		reasons.append(node["review"])
	if kind == "PointerType" and "inner" in node:
		# Untyped storage and opaque callback addresses have no XLLC element type.
		element, _ = render_type(node["inner"], reasons, pointee=True)
		if element is None:
			# An unsupported pointee might hide further access restrictions.
			return None, None
		source, lowered = (f"ptr({element})" if element else "ptr"), "ptr"
	elif kind == "AttributedType" and node.get("children") and all(map(callback_pointer, node["children"])):
		# Conflicting callback views establish only that the slot is a pointer.
		reasons.append("opaque callback")
		source, lowered = "ptr", "ptr"
	elif pointee and kind == "FunctionProtoType":
		# The surrounding pointer remains the only physical operand.
		source, lowered = render_callback(node, reasons), None
	elif pointee and kind in ("RecordType", "FunctionNoProtoType"):
		# Never infer a zero-argument prototype from an unspecified C list.
		reasons.append("opaque record" if kind == "RecordType" else "opaque callback")
		source, lowered = "", None
	elif kind == "BuiltinType" and node["spelling"] == "void" and not parameter:
		# Only a result can use literal void. A void pointee contributes no element.
		source, lowered = ("" if pointee else "void"), "void"
	elif (kind == "BuiltinType" and node["spelling"] in ("float", "double")
			and "review" not in node):
		# Retain the scalar spelling inside typed output pointers as well as by value.
		source = lowered = node["spelling"]
	elif kind == "BuiltinType" and "signed" in node and node.get("bits"):
		# Signedness remains in the evidence even though LLVM integers are signless.
		source = lowered = f'i{node["bits"]}'
	else:
		# Do not invent a declaration for incomplete or unsupported values.
		reasons.append("unrepresentable type: " + (node.get("spelling") or "unknown"))
		return None, None
	if readonly and pointee:
		# Qualify exactly this element, including an otherwise untyped void slot.
		source = ("&const " + source).rstrip()
	return source, lowered


def candidate(symbol, tree, reasons):
	"""Render one declaration and a prediction, without asserting ABI verification."""
	if tree.get("kind") != "FunctionProtoType" or "result" not in tree:
		# A missing or ambiguous probe is never a zero-argument prototype.
		reasons.append(tree.get("review", "missing function prototype"))
		return None, None
	if "review" in tree:
		# Calling convention changes cannot be inferred from argument types.
		reasons.append(tree["review"])
	result, lowered = render_type(tree["result"], reasons)
	params = [render_type(arg, reasons, parameter=True) for arg in tree["parameters"]]
	if not result or any(not source for source, _ in params):
		# Partial signatures belong only in the evidence.
		return None, None
	if tree["variadic"]:
		# Keep the marker after every fixed parameter in both signatures.
		params.append(("...", "..."))
	args = ", ".join(source for source, _ in params)
	abi = ", ".join(value for _, value in params)
	return f"declare {result} {symbol}({args})", f"{lowered}({abi})"


def suggestions(report, types, addresses, expected, declarations):
	"""Classify reviewed names without changing the audit's shipped coverage counts."""
	rows = {}
	for name in types:
		# Preserve evidence even when a deliberate omission prevents a draft.
		bound = report["bound"].get(name)
		symbol = bound["binding_symbol"] if bound else "@" + name
		target = addresses.get(name)
		reasons = []
		row = rows[name] = dict(clang_symbol=target, clang_signature=expected.get(target),
			type=types[name], verification="unverified", declaration=None, predicted_signature=None,
			current=declarations.get(symbol), reasons=reasons)
		if name in report["skipped"] or name in report["conflicts"]:
			# A conflict still fails the original audit. Never suggest replacing a skip.
			row["category"] = "skipped"
			if name in report["conflicts"]:
				# Keep contradictions visible in the text output as well as the exit status.
				reasons.append("binding conflicts with skip")
			reasons.append(report["skipped"].get(name) or report["conflicts"][name])
			continue
		draft, predicted = candidate(symbol, types[name], reasons)
		row.update(declaration=draft, predicted_signature=predicted)
		for identity in HANDLES.values():
			# Check the selected header as well as the independently assembled draft.
			if identity in declarations and draft and identity in draft:
				reasons.append(f"{identity} conflicts with an existing non-opaque type")
		if not target or not expected.get(target):
			# Missing Clang evidence cannot establish comparability.
			reasons.append("missing simple Clang signature")
		elif linker_name(target) != linker_name(symbol):
			# Redirects require a separate platform and export decision.
			reasons.append("physical symbol differs")
		elif predicted != expected[target]:
			# This comparison can reject a draft but cannot verify the assembled result.
			reasons.append("predicted signature differs from Clang")
		if name in ("memchr", "strchr", "strpbrk", "strrchr", "strstr", "index", "rindex"):
			# These functions can expose a writable alias into read-only input.
			reasons.append("result may alias protected input")
		if name in ABI["END_POINTERS"].get(report["header"], ()):
			# C char ** hides the read-only origin of the stored end pointer.
			reasons.append("end pointer may alias protected input")
		if not bound and symbol in declarations:
			# An export can hide the public name while the physical declaration remains occupied.
			reasons.append("physical declaration already exported under another name")
		if bound and bound["status"] != "verified":
			# Never present a disputed binding as an annotation-only improvement.
			reasons.append("existing binding is not verified")
		if bound and draft and not reasons:
			# Only propose enriching bare pointers. Preserve stronger hand-written contracts.
			current = "".join(row["current"].split())
			if current == "".join(draft.split()):
				# Matching annotations need no replacement.
				row["category"] = "unchanged"
				continue
			plain = predicted.replace("(", f" {symbol}(", 1)
			plain = "declare " + plain
			if current != "".join(plain.split()):
				# Existing modes, aliases or other source annotations need human comparison.
				reasons.append("preserve existing source annotations")
		row["reasons"] = list(dict.fromkeys(reasons))
		row["category"] = "review" if reasons else ("annotation" if bound else "missing")
	return rows


def qualified_type(node):
	"""Find the type and read-only access at a single pointer depth."""
	readonly = False
	while "nullability" in node or node.get("kind") in ("ElaboratedType", "ParenType", "TypedefType", "QualType"):
		if handle(node):
			# Preserve the public identity for independent inspect comparison.
			break
		# Qualifiers on a typedef apply to the aliased slot.
		readonly |= "const" in node.get("qualifiers", [])
		node = node.get("inner", {})
	return node, readonly


def source_matches(node, inspected):
	"""Compare each access level independently of the renderer and LLVM's opaque pointers."""
	node, _ = qualified_type(node)
	if node.get("kind") == "PointerType":
		# Inspect stores read-only access on the pointer, Clang on the pointee.
		if inspected.get("kind") != "pointer":
			# A scalar of pointer width does not preserve the source contract.
			return False
		inner, access = qualified_type(node["inner"])
		if access != inspected.get("readonly", False):
			# Lowering alone cannot detect misplaced or missing read-only access.
			return False
		identity = handle(inner)
		if identity:
			# Equal pointer depth does not make different opaque handles compatible.
			return inspected.get("element", {}).get("name") == identity
		if inner.get("spelling") == "void":
			# Untyped storage cannot acquire an invented element.
			return "element" not in inspected
		return source_matches(inner, inspected.get("element", {}))
	if node.get("kind") == "FunctionProtoType":
		# Inspect the actual function node, independently of the rendered spelling.
		return (inspected.get("kind") == "function" and node.get("cc") == "cdecl"
			and not node["variadic"] and "review" not in node and prototype_matches(node, inspected))
	if node.get("kind") != "BuiltinType":
		# Unknown records require separate source checks.
		return False
	if node.get("spelling") in ("float", "double", "long double"):
		# Equal-width integers cannot substitute for floating-point registers.
		return (node["spelling"] != "long double" and "review" not in node
			and inspected.get("spelling") == node["spelling"])
	expected = "void" if node.get("spelling") == "void" else f'i{node.get("bits")}'
	return inspected.get("spelling") == expected


def prototype_matches(tree, item):
	"""Check result, fixed arguments, access modes and the variadic boundary."""
	args = item["parameters"]
	return (tree["variadic"] == item["variadic"] and source_matches(tree["result"], item["return"])
		and len(tree["parameters"]) == len(args) and all(arg["mode"] == "ordinary"
			and source_matches(node, arg["type"]) for node, arg in zip(tree["parameters"], args)))


def abi_declaration(ir, symbol):
	"""Accept only simple C prototypes, keeping ABI attributes distinct from optimizer facts."""
	lines = [line.strip() for line in ir.splitlines() if line.strip().startswith("declare ") and f" {symbol}(" in line]
	if len(lines) != 1:
		# A duplicated or missing declaration cannot prove a match.
		return None
	line = lines[0]
	match = re.fullmatch(r"declare (?:ccc )?((?:(?:signext|zeroext|inreg|noundef|noalias|nonnull) )*(?:void|ptr|i\d+|float|double)) "
		+ re.escape(symbol) + r"\(([^()]*)\)(?: #(\d+))?", line)
	if not match:
		# Unfamiliar conventions, aggregates and parameterized attributes require manual review.
		return None
	if match[3]:
		# Reject ABI modifiers hidden in an unknown function attribute group.
		group = re.search(r"^attributes #" + match[3] + r" = \{ (.*) \}$", ir, re.M)
		# Single-index allocsize describes the allocation extent without changing the call ABI.
		facts = (r'(?<!\S)allocsize\([0-9]+\)(?!\S)|'
			r'"(?:frame-pointer|no-builtins|no-trapping-math|probe-stack|stack-protector-buffer-size|'
			r'target-cpu|target-features|tune-cpu)"(?:="[^"]*")?|memory\((?:read|none)\)|'
			r'\b(?:nounwind|willreturn|mustprogress|readonly|readnone)\b')
		if not group or re.sub(facts, "", group[1]).strip():
			# Unknown group facts must not disappear behind the numeric reference.
			return None
	args = [arg.strip() for arg in match[2].split(",")] if match[2] else []
	variadic = args[-1:] == ["..."]
	if variadic:
		# Compare the tail marker separately from the fixed parameters.
		args.pop()
	parts = [match[1].split()[::-1]] + [arg.split() for arg in args]
	attributes = []
	for part in parts:
		# Fail closed on any argument fact outside the reviewed subset.
		if part and part[0] in ("float", "double"):
			# Permit only ordinary floating slots without integer ABI extensions.
			if set(part[1:]) - {"noundef"}:
				# An unfamiliar attribute still needs independent evidence.
				return None
			attributes.append([])
			continue
		if not part or not re.fullmatch(r"ptr|void|i\d+", part[0]):
			# Reject aggregates and unfamiliar scalar types.
			return None
		facts = set(part[1:]) - {"noundef", "noalias", "nonnull", "nocapture", "readonly", "writeonly"}
		if not facts <= {"signext", "zeroext", "inreg"}:
			# Only compare attributes with known ABI significance.
			return None
		attributes.append(sorted(facts))
	return dict(result=parts[0][0], arguments=[part[0] for part in parts[1:]], variadic=variadic,
		cc="cdecl", abi_attributes=attributes)


def object_symbols(clang, flags, source, language, stem):
	"""Compile address references without linking and read undefined names from the object."""
	path = WORK / (stem + ".o")
	try:
		# Use the same Clang for C and expanded IR so both objects target the selected host.
		subprocess.run([clang, *flags, "-x", language, "-c", "-", "-o", path],
			input=source, text=True, capture_output=True, check=True)
		output = subprocess.check_output(["nm", "-u", path], text=True, stderr=subprocess.PIPE)
	except (OSError, subprocess.CalledProcessError):
		# Never reuse a previous object after a failing build or a missing symbol reader.
		return None
	return {line.split()[-1] for line in output.splitlines() if line.strip()}


def compare_evidence(native, expanded, target, symbol, c_names, x_names):
	"""Separate object redirects from ABI mismatches and absent target evidence."""
	clang_abi = abi_declaration(native, target) if target else None
	xllc_abi = abi_declaration(expanded, symbol)
	c_name = linker_name(target) if target else None
	x_name = linker_name(symbol)
	c_seen = c_name if c_name in (c_names or set()) else None
	x_seen = x_name if x_name in (x_names or set()) else None
	if not c_seen or not x_seen or not clang_abi or not xllc_abi:
		# Missing symbols and unrecognized signatures are inconclusive.
		status = "unverified"
	elif c_seen != x_seen:
		# Matching erased signatures cannot establish that two entry points are interchangeable.
		status = "redirect"
	elif clang_abi != xllc_abi:
		# Includes the variadic marker and ABI-affecting result and argument attributes.
		status = "mismatch"
	else:
		status = "matched"
	return dict(status=status, clang_object=c_seen, xllc_object=x_seen, clang_abi=clang_abi, xllc_abi=xllc_abi)


def redirect_case(clang, flags, header, name):
	"""Check a profile-sensitive libc entry point separately from the suggestion denominator."""
	source = f"#include <{header}.h>\n__typeof__(&{name}) probe_{name} = &{name};\n"
	try:
		# Ask the selected headers and the active binding independently for the physical symbol.
		native = subprocess.run([clang, *flags, "-x", "c", "-S", "-emit-llvm", "-", "-o", "-"],
			input=source, text=True, capture_output=True, check=True).stdout
		public, _, expanded = binding(ROOT / f"bindings/{header}.xlls")
		symbol = public[name]
		line = next(line for line in expanded.splitlines() if line.strip().startswith("declare ") and f" {symbol}(" in line)
	except (KeyError, StopIteration, ValueError, OSError, subprocess.CalledProcessError):
		# Some language profiles do not expose this public name.
		return dict(status="unverified", reason="missing reference or active binding")
	target = re.search(r"^@probe_" + name + r" = .*?ptr (@[^, ]+)", native, re.M)
	refs = line + f"\n@address = global ptr {symbol}\n"
	return compare_evidence(native, refs, target[1] if target else None, symbol,
		object_symbols(clang, flags, source, "c", name + "-c"),
		object_symbols(clang, flags, refs, "ir", name + "-xllc"))


def verify_suggestions(report, clang, native):
	"""Assemble the unedited draft and count only complete matches in its original category."""
	rows = report["suggestions"]
	flags = report["host"]["flags"]
	eligible = {name: row for name, row in rows.items() if row["category"] in ("missing", "annotation")}
	path = WORK / "candidates.xlls"
	path.write_text(opaque_declarations(eligible) + "".join(row["declaration"] + "\n" for row in eligible.values()))
	xllc = ROOT / "build/xllc"
	inspected, expanded = {}, ""
	try:
		# Inspect the exact same bytes as the expansion, before LLVM erases the pointer annotations.
		doc = json.loads(subprocess.check_output([xllc, "inspect", path, "--json"], stderr=subprocess.PIPE))
		expanded = subprocess.check_output([xllc, "expand", path], text=True, stderr=subprocess.PIPE)
		inspected = {item["name"]: item for item in doc["declarations"] if item["kind"] == "function"}
	except (ValueError, subprocess.CalledProcessError):
		# No candidate in a rejected batch can count as assembled.
		expanded = ""
	symbols = {name: report["bound"].get(name, {}).get("binding_symbol", "@" + name) for name in eligible}
	refs = expanded + "".join(f"\n@address_{name} = global ptr {symbol}\n" for name, symbol in symbols.items())
	(WORK / "candidates.ll").write_text(refs)
	c_names = object_symbols(clang, flags, (WORK / "probe.c").read_text(), "c", "reference")
	x_names = object_symbols(clang, flags, refs, "ir", "candidates") if expanded else None
	for name, row in eligible.items():
		# Compare the actual declarations independently of S2's predicted signature.
		symbol = symbols[name]
		check = compare_evidence(native, expanded, row["clang_symbol"], symbol, c_names, x_names)
		row["evidence"] = check
		check["source_matches"] = symbol in inspected and prototype_matches(row["type"], inspected[symbol])
		if check["status"] == "matched" and check["source_matches"]:
			# Verification never promotes partial or skipped drafts.
			row["verification"] = "verified"
		else:
			# A source mismatch can survive perfect agreement at the object level.
			row["category"] = "review"
			row["verification"] = check["status"] if check["status"] != "matched" else "source mismatch"
			row["reasons"].append("candidate verification: " + row["verification"])
			if not check["clang_object"] or not check["xllc_object"]:
				# Distinguish tool or assembly failures from an unsupported signature.
				row["reasons"].append("missing object symbol evidence")
			if not check["clang_abi"] or not check["xllc_abi"]:
				# Preserve unknown ABI details for manual review.
				row["reasons"].append("missing or unsupported ABI evidence")
		# A successful comparison still leaves the writable alias for review.
		if name == "bsearch" and row["verification"] == "verified":
			row["category"] = "review"
			row["reasons"].append("result may alias protected input")
	cases = {"realpath": "stdlib"} if sys.platform == "darwin" else {"sscanf": "stdio"}
	report["verification"] = dict(missing=len(report["missing"]),
		verified_missing=sum(row["category"] == "missing" for row in eligible.values()),
		verified_annotations=sum(row["category"] == "annotation" for row in eligible.values()),
		platform_reviews={name: redirect_case(clang, flags, header, name) for name, header in cases.items()})


def review_text(report):
	"""Print only eligible declarations as code, with omissions explained in comments."""
	stats = report["verification"]
	lines = [f'; {report["header"]} review draft on {report["host"]["target"]}',
		f'; Verified {stats["verified_missing"]}/{stats["missing"]} missing, {stats["verified_annotations"]} annotations']
	for name, case in stats["platform_reviews"].items():
		# Report alias observations separately from the string.h pilot.
		lines.append(f'; Platform review {name} {case["status"]}')
	definitions = opaque_declarations(report["suggestions"])
	if definitions:
		# Standalone drafts need their own identities even when a maintained provider exists.
		lines.extend(["", "; Keep one definition per header", definitions.rstrip()])
	for category, title in (("missing", "Missing declarations"), ("annotation", "Existing annotation improvements"),
			("review", "Needs review"), ("skipped", "Explicit skips"), ("unchanged", "Already annotated")):
		# Keep sections stable even when a selected binding has no entries in one group.
		lines.extend(["", "; " + title])
		for name in PILOTS[report["header"]]:
			# Render in inventory order, independent of SDK declaration order.
			row = report["suggestions"][name]
			if row["category"] != category:
				continue
			if category in ("missing", "annotation"):
				# Unresolved drafts are available only in the JSON evidence.
				lines.append(row["declaration"])
			else:
				lines.append(f"; {name} " + ", ".join(row["reasons"]))
	for name, reason in sorted(report["stale_skips"].items()):
		# A stale skip outside the reviewed inventory also fails the default audit.
		lines.append(f"; stale skip {name} {reason}")
	return "\n".join(line.rstrip() for line in lines) + "\n"


def audit(clang, path, *, suggest=False, header="string.h", sample=None):
	"""Partition reviewed names first, then verify only comparable bound entries."""
	names = PILOTS[header] if sample is None else sample[1]
	types, declarations = ({}, {}) if suggest else (None, None)
	host, visible, addresses, native = probe(clang, types=types, header_name=header, names=names)
	public, skips, ir = binding(path, declarations=declarations)
	extended = header != "string.h"
	expected, actual = signatures(native, extended=extended), signatures(ir, extended=extended)
	bound, skipped, missing = {}, {}, []
	stale = {name: skips[name] for name in skips.keys() - visible - set(names)}
	if header == "wchar.h":
		# The function inventory excludes the limit macros and shared WEOF sentinel.
		for macro in ABI["WIDE_MACROS"]:
			stale.pop(macro, None)
	if header == "fcntl.h":
		# The native integer probe accounts for intentional flag omissions separately.
		for flag in ABI["fcntl_omissions"](sys.platform):
			stale.pop(flag, None)
	conflicts = {name: skips[name] for name in skips.keys() & public.keys()}
	for name in names:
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
	scope = sample[0] if sample is not None else {"ctype.h": "ISO C11 7.4 functions", "wctype.h": "ISO C11 7.30 functions",
		"wchar.h": "ISO C11 7.29 wide functions",
		"mach/mach_time.h": "Darwin uptime tick sampling",
		"netdb.h": "POSIX address and name conversion",
		"dlfcn.h": "POSIX dynamic loading",
		"sys/mman.h": "POSIX memory mapping and page operations",
		"semaphore.h": "POSIX semaphore operations",
		"pthread.h": "POSIX thread lifecycle and synchronization",
		"sys/socket.h": "POSIX socket interfaces",
		"arpa/inet.h": "POSIX numeric address conversion",
		"locale.h": "ISO C11 7.11 locale functions",
		"inttypes.h": "ISO C11 7.8.2 narrow integer conversions", "math.h": "ISO C11 7.12 scalar sample",
		"stdio.h": "ISO C11 7.21 stream sample", "stdlib.h": "ISO C11 7.22 allocation, conversion and comparator samples",
		"string.h": "ISO C11 7.24 functions", "strings.h": "Shared strings.h and legacy functions",
		"sys/time.h": "Wall time, interval timers and file timestamps",
		"time.h": "C11 and POSIX clocks and calendar conversions",
		"dirent.h": "POSIX directory streams and entry selection",
		"sys/stat.h": "POSIX file status and timestamps",
		"fcntl.h": "POSIX file opening and descriptor control", "unistd.h": "POSIX descriptors and processes",
		"spawn.h": "POSIX process launch and file actions",
		"signal.h": "Signal delivery and handler registration",
		"sys/wait.h": "POSIX child status collection"}[header]
	report = dict(header=header, scope=scope, host=host, bound=bound,
		unreviewed_headers=sorted(set(inventory(ROOT / "bindings")) - {header}),
		skipped=skipped, missing=missing, stale_skips=stale, conflicts=conflicts,
		unreviewed=sorted((visible | public.keys() | skips.keys()) - set(names) - set(stale)),
		counts=dict(reviewed=len(names), bound=len(bound), skipped=len(skipped), missing=len(missing),
			verified=sum(row["status"] == "verified" for row in bound.values())))
	if suggest:
		# Reports on proposed declarations are independent of the bound verification count.
		report["suggestions"] = suggestions(report, types, addresses, expected, declarations)
		verify_suggestions(report, clang, native)
	return report


def compare_pilots(reports):
	"""Intersect identical verified proposals only across the three distinct supported hosts."""
	required = {"darwin-arm64", "linux-arm64", "linux-x86_64"}
	header = reports[0]["header"]
	targets = {}
	common = None
	for report in reports:
		# Never mix unrelated pilot denominators or count two compiler versions as two hosts.
		triple = report["host"]["target"]
		arch = triple.split("-")[0].replace("aarch64", "arm64")
		if "apple-macos" in triple:
			# The Darwin probe records the SDK version in the target triple.
			key = "darwin-" + arch
		elif "linux" in triple and report["host"]["sdk_or_libc"].startswith("glibc "):
			# The Linux pilot is scoped to the selected glibc profile.
			key = "linux-" + arch
		else:
			raise ValueError("unsupported pilot target: " + triple)
		if key not in required or key in targets:
			# The comparison needs one native report per platform.
			raise ValueError("unsupported or duplicate pilot host: " + key)
		if report["conflicts"] or report["stale_skips"]:
			# Contradictory inventories cannot establish a common adoption count.
			raise ValueError("resolve binding and skip conflicts before comparing pilots")
		rows = report["suggestions"]
		if report["header"] != header or set(rows) != set(PILOTS[header]):
			# Missing rows must not shrink the denominator.
			raise ValueError("pilot inventories differ")
		verified = {(name, row["declaration"]) for name, row in rows.items()
			if row["category"] == "missing" and row["verification"] == "verified" and name in report["missing"]}
		common = verified if common is None else common & verified
		targets[key] = dict(host=report["host"], counts=report["counts"], verified_missing=len(verified),
			verified_names=sorted(name for name, _ in verified), skipped=report["skipped"],
			annotations=sorted(name for name, row in rows.items() if row["category"] == "annotation"),
			unchanged=sorted(name for name, row in rows.items() if row["category"] == "unchanged"),
			review={name: row["reasons"] for name, row in rows.items() if row["category"] == "review"},
			missing_evidence=sorted(name for name, row in rows.items()
				if row.get("evidence", {}).get("status") == "unverified"))
	absent = sorted(required - targets.keys())
	return dict(header=header, targets=targets, missing_targets=absent,
		common_verified=None if absent else len(common), common_declarations=None if absent else dict(common))


def main():
	"""Write deterministic local evidence, failing on contradictions or unverifiable bindings."""
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--header", choices=PILOTS, default="string.h")
	parser.add_argument("--binding", type=Path)
	parser.add_argument("--clang", default="clang")
	parser.add_argument("--suggest", action="store_true", help="print a review draft for the selected pilot")
	parser.add_argument("--json", action="store_true", help="print JSON evidence instead of the review draft")
	parser.add_argument("--compare", nargs="+", type=Path, help="compare saved native suggestion reports")
	args = parser.parse_args()
	if args.compare:
		# Comparison consumes saved evidence only and does not run or overwrite a host probe.
		try:
			summary = compare_pilots([json.loads(path.read_text()) for path in args.compare])
		except (KeyError, TypeError, AttributeError) as error:
			# Default audit reports do not contain the required proposal evidence.
			raise ValueError("expected complete --suggest --json reports") from error
		print(json.dumps(summary, indent=2, sort_keys=True))
		return False
	if args.header == "mach/mach_time.h" and sys.platform != "darwin":
		# The native probe needs Mach declarations from the Darwin SDK.
		parser.error("mach/mach_time.h requires a Darwin host")
	WORK.mkdir(parents=True, exist_ok=True)
	path = args.binding or ROOT / "bindings" / Path(args.header).with_suffix(".xlls")
	report = audit(args.clang, path, suggest=args.suggest, header=args.header)
	output = json.dumps(report, indent=2, sort_keys=True) + "\n"
	(WORK / ("suggestions.json" if args.suggest else "report.json")).write_text(output)
	print(review_text(report) if args.suggest and not args.json else output, end="")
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
