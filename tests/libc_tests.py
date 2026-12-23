# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Check the maintained libc catalogue against independent host ABI evidence."""

import itertools
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import sys
import tempfile

from binding_tests import binding_sdk_flags, check_binding_abi
from runner.operations import binding_args
from runner_support import bootstrap, build, llvm, project_headers, report, selected


def check_integer_constants(abi, clang, constants, expanded):
	"""Compare imported decimal operands with the host's C types and mathematical values."""
	values = {(name, int(width)): int(value) for name, width, value in
		re.findall(r"^@integer_(\w+) = constant i(\d+) (-?\d+)$", expanded, re.M)}
	for key, groups in constants.items():
		# Use a separate translation unit per header to avoid incidental macro definitions.
		probe = [abi["probe_header"](key)]
		if key == "dirent.h":
			# Compare the two public byte offsets directly with the native record.
			probe.extend(["#include <stddef.h>", "#define DirentTypeOffset offsetof(struct dirent, d_type)",
				"#define DirentNameOffset offsetof(struct dirent, d_name)"])
		for (ctype, bits), names in groups.items():
			# Check the C type before widening both sides to avoid unsigned wraparound.
			for name in names:
				if (name, bits) not in values:
					# A missing or malformed expansion must not silently reduce the probe.
					sys.exit(f"native_c_bindings: missing integer expansion {key} {name}")
				value = values[name, bits]
				# Apply the sign after widening so even the minimum signed long is exact.
				literal = f"(__int128){abs(value)}ULL"
				sign = "-" if value < 0 else ""
				probe.append(f'_Static_assert(_Generic(({name}), {ctype}: 1, default: 0) && '
					f'sizeof({name}) * __CHAR_BIT__ == {bits} && (__int128)({name}) == {sign}{literal}, "{name}");')
		subprocess.run([*clang, *binding_sdk_flags(), "-std=c11", "-fsyntax-only", "-x", "c", "-"],
			input="\n".join(probe) + "\n", text=True, check=True, timeout=30)


def check_record_layout(abi, driver, env, clang, work, header, record, tag, fields):
	"""Compare imported storage and field addresses with the native record definition."""
	source = [f"&import <{header}> {{ %{record} }}"]
	# Opaque spawn typedefs have no public members or portable struct tag.
	native = tag if fields is None else f"struct {tag}"
	checks = {"size": (f"&sizeof(%{record})", f"sizeof({native})"),
		"alignment": (f"&alignof(%{record})", f"_Alignof({native})")}
	if header == "time.h" and record == "Timespec":
		# File timestamps borrow two consecutive records from the caller.
		checks["pair_size"] = ("&sizeof([2 x %Timespec])", "sizeof(struct timespec[2])")
		checks["pair_alignment"] = ("&alignof([2 x %Timespec])", "_Alignof(struct timespec[2])")
	probe = [abi["probe_header"](header), "#include <stddef.h>"]
	for field, (ctype, _) in (fields or {}).items():
		# Measure the address selected by the field name rather than assuming declaration order.
		source.append(f"""define i64 @offset_{field}(ptr(%{record}) %p) {{
	%base = ptrtoint ptr %p to i64
	%field = ptrtoint ptr &addr(%p[]/{field}) to i64
	&ret sub i64 %field, %base
}}""")
		member = f"((struct {tag} *)0)->{field}"
		checks[f"offset_{field}"] = (None, f"offsetof(struct {tag}, {field})")
		checks[f"width_{field}"] = (f"&sizeof(%p[]/{field})", f"sizeof({member})")
		probe.append(f'_Static_assert(_Generic(({member}), {ctype}: 1, default: 0), "{field} type");')
	for name, (expression, _) in checks.items():
		# Offset functions above use the actual field address. Size queries need no loads.
		if expression:
			source.append(f"define i64 @{name}(ptr(%{record}) %p) {{ &ret {expression} }}")
	path = work / f"{tag}.xlls"
	path.write_text("\n".join(source) + "\n")
	if fields is not None:
		# Layout alone cannot distinguish an integer from a floating field of equal width.
		doc = json.loads(subprocess.check_output([driver, "inspect", path, *binding_args(), "--symbol", "%" + record, "--json"],
			env=env, timeout=30))
		# Nested records carry a type name in place of a scalar spelling.
		actual = {field["name"]: field["type"].get("spelling", field["type"].get("name"))
			for field in doc["symbol"]["fields"]}
		if actual != {name: spelling for name, (_, spelling) in fields.items()}:
			sys.exit(f"native_c_bindings: unexpected {record} fields {actual}")
	bitcode = path.with_suffix(".bc")
	subprocess.run([driver, "build", path, *binding_args(), "-o", bitcode], env=env, check=True, timeout=30)
	# Fold the target's layout expressions into integer returns for C static assertions.
	ir = subprocess.check_output([*clang, *binding_sdk_flags(), "-O1", "-S", "-emit-llvm", bitcode, "-o", "-"],
		text=True, timeout=30)
	values = dict(re.findall(r"^define [^\n]*?@(\w+)\([^\n]*\{[^}]*?ret i64 (\d+)", ir, re.M))
	for name, (_, expected) in checks.items():
		# A missing result must fail even when the expected offset is zero.
		if name not in values:
			sys.exit(f"native_c_bindings: unresolved {record} layout {name}")
		probe.append(f'_Static_assert({expected} == {values[name]}, "{record} {name}");')
	subprocess.run([*clang, *binding_sdk_flags(), "-std=c11", "-fsyntax-only", "-x", "c", "-"],
		input="\n".join(probe) + "\n", text=True, check=True, timeout=30)


def check_float_constants(clang, groups, bitcode):
	"""Compare LLVM's exact printed operands after both front ends round the literals."""
	probe = ["#include <float.h>"]
	for names in groups.values():
		# Preserve the macro type so a promotion to double remains visible.
		probe.extend(f"const __typeof__({name}) real_{name} = {name};" for name in names)
	flags = [*binding_sdk_flags(), "-std=c11", "-S", "-emit-llvm", "-x", "c", "-", "-o", "-"]
	native = subprocess.check_output([*clang, *flags], input="\n".join(probe), text=True, timeout=30)
	imported = subprocess.check_output([llvm / "llvm-dis", bitcode, "-o", "-"], text=True, timeout=30)
	pattern = r"^@real_(\w+) = .*?constant ((?:float|double) [^,\s]+)"
	expected = dict(re.findall(pattern, native, re.M))
	actual = dict(re.findall(pattern, imported, re.M))
	for ctype, names in groups.items():
		# Require every reviewed operand even if both producers omitted a global.
		for name in names:
			if not expected.get(name, "").startswith(ctype + " ") or actual.get(name) != expected[name]:
				sys.exit(f"native_c_bindings: {name} expected {ctype} from {expected.get(name)}, got {actual.get(name)}")


def check_open_calls(abi, clang, bitcode):
	"""Compare promoted file and semaphore creation arguments and mode-free reopen with Clang."""
	probe = """#ifdef __linux__
#define _POSIX_C_SOURCE 200809L
#endif
#include <fcntl.h>
#include <semaphore.h>
/* Capture both promoted creation operands on this target. */
sem_t *create_sem(const char *p) {
	return sem_open(p, O_CREAT | O_EXCL, (mode_t)(S_IRUSR | S_IWUSR), 0u);
}
int create(const char *p) {
	return open(p, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, (mode_t)(S_IRUSR | S_IWUSR));
}
int reopen(const char *p) {
	return open(p, O_RDONLY | O_CLOEXEC);
}
"""
	flags = [*binding_sdk_flags(), "-S", "-emit-llvm", "-o", "-"]
	native = subprocess.check_output([*clang, *flags, "-std=c11", "-O0", "-fno-builtin", "-x", "c", "-"],
		input=probe, text=True, timeout=30)
	# Fold the consumer's flag expressions without changing the executable under test.
	imported = subprocess.check_output([*clang, *flags, "-O1", bitcode], text=True, timeout=30)

	def arguments(ir, name):
		"""Retain the integer widths and values after the path in each variadic creation or reopen call."""
		calls = []
		for symbol, args in re.findall(r"call (?:ptr|i32) \(ptr, i32, \.\.\.\) (@\S+?)\(ptr [^,\n]+, ([^)]+)\)", ir):
			# Darwin may spell the same external name with an explicit assembler prefix.
			if abi["linker_name"](symbol) == abi["linker_name"](name):
				calls.append(args.replace("noundef ", ""))
		return calls

	for name, count in (("@open", 2), ("@sem_open", 1)):
		# Missing calls must fail even when both sets of operands are empty.
		expected, actual = arguments(native, name), arguments(imported, name)
		if len(expected) != count or actual != expected:
			sys.exit(f"native_c_bindings: expected {name} arguments {expected}, got {actual}")


def check_socket_layouts(abi, driver, env, clang, work, host):
	"""Measure each address field, including the host-specific family prefix."""
	darwin = host == "darwin"
	for record, tag, prefix in (("SockaddrIn", "sockaddr_in", "sin"), ("SockaddrIn6", "sockaddr_in6", "sin6")):
		fields = {}
		if darwin:
			# The macOS length field occupies the first byte.
			fields[prefix + "_len"] = ("unsigned char", "i8")
		fields[prefix + "_family"] = ("sa_family_t", "i8" if darwin else "i16")
		fields[prefix + "_port"] = ("in_port_t", "i16")
		if prefix == "sin":
			# The address bytes start at offset zero within the native in_addr.
			fields["sin_addr"] = ("struct in_addr", "i32")
			fields["sin_zero"] = ("char *" if darwin else "unsigned char *", "[8 x i8]")
		else:
			# The IPv6 array preserves the native alignment and network byte order.
			fields["sin6_flowinfo"] = ("uint32_t", "i32")
			fields["sin6_addr"] = ("struct in6_addr", "[4 x i32]")
			fields["sin6_scope_id"] = ("uint32_t", "i32")
		check_record_layout(abi, driver, env, clang, work, "netinet/in.h", record, tag, fields)


def check_wide_annotations(abi, functions):
	"""Check permissions, element widths and borrowed aliases erased by LLVM."""
	wide = "ptr(&const i32)"
	buffer = "ptr(i32)"
	byte = "ptr(&const i8)"
	state = "ptr(%Mbstate)"
	# Slot zero is the result. Writable cursor slots retain read-only input pointers.
	contracts = {
		"wcslen": {1: wide}, "wcsxfrm": {1: buffer, 2: wide},
		"wcstok": {0: buffer, 1: buffer, 2: wide, 3: "ptr(ptr(i32))"},
		"wmemset": {0: buffer, 1: buffer},
		"mbsinit": {1: "ptr(&const %Mbstate)"}, "mbrlen": {1: byte, 3: state},
		"mbrtowc": {1: buffer, 2: byte, 4: state}, "wcrtomb": {1: "ptr(i8)", 3: state},
		"mbsrtowcs": {1: buffer, 2: "ptr(ptr(&const i8))", 4: state},
		"wcsrtombs": {1: "ptr(i8)", 2: "ptr(ptr(&const i32))", 4: state},
	}
	for name in ("wcscpy", "wcsncpy", "wcscat", "wcsncat", "wmemcpy", "wmemmove"):
		contracts[name] = {0: buffer, 1: buffer, 2: wide}
	for name in ("wcscmp", "wcscoll", "wcsncmp", "wcscspn", "wcsspn", "wmemcmp"):
		contracts[name] = {1: wide, 2: wide}
	for name in ("wcschr", "wcsrchr", "wmemchr"):
		contracts[name] = {0: wide, 1: wide}
	for name in ("wcspbrk", "wcsstr"):
		contracts[name] = {0: wide, 1: wide, 2: wide}
	for name in abi["WIDE_NUMBERS"]:
		contracts[name] = {1: wide, 2: "ptr(ptr(&const i32))"}
	for name, slots in contracts.items():
		item = functions[name]
		for slot, spelling in slots.items():
			arg = item["parameters"][slot - 1] if slot else None
			if (arg and arg["mode"] != "ordinary") or (arg["type"] if arg else item["return"])["spelling"] != spelling:
				# Reject a lost qualifier even when the native signature still matches.
				sys.exit(f"native_c_bindings: changed wide pointer for {name} slot {slot}")


def check_binding_annotations(abi, functions):
	"""Preserve source contracts that have identical opaque pointer ABIs."""
	# Slot zero denotes the result. Test both sides of the access contract
	# without imposing a particular spelling on unrelated pointer arguments.
	protected = {"open": (1,), "memchr": (0, 1), "memcmp": (1, 2), "memmove": (2,), "strerror": (0,),
		"strchr": (0, 1), "strpbrk": (0, 1, 2), "strrchr": (0, 1), "strstr": (0, 1, 2),
		"bcmp": (1, 2), "bcopy": (1,), "index": (0, 1), "rindex": (0, 1),
		"strcasecmp": (1, 2), "strncasecmp": (1, 2), "atof": (1,), "atoi": (1,), "atol": (1,), "atoll": (1,),
		"wctype": (1,), "wctrans": (1,), "fputs": (1,),
		"fprintf": (2,), "snprintf": (3,), "scanf": (1,), "fscanf": (2,)}
	if sys.platform == "linux":
		# glibc lends a read-only transformation descriptor, erased to ptr in LLVM.
		protected["wctrans"] = (0, 1)
		protected["towctrans"] = (2,)
	writable = {"memcpy": (0, 1), "memmove": (0, 1), "memset": (0, 1), "fread": (1,), "read": (2,),
		"bcopy": (2,), "bzero": (1,), "fgets": (0, 1), "snprintf": (1,)}
	for suffix, scalar in (("", "double"), ("f", "float")):
		# LLVM erases output widths as well as access to the borrowed NaN tag.
		for base, slot, spelling in (("frexp", 2, "ptr(i32)"), ("modf", 2, f"ptr({scalar})"),
				("remquo", 3, "ptr(i32)"), ("nan", 1, "ptr(&const i8)")):
			name = base + suffix
			arg = functions[name]["parameters"][slot - 1]
			if arg["mode"] != "ordinary" or arg["type"]["spelling"] != spelling:
				# A same-width integer or an opaque pointer loses the source contract.
				sys.exit(f"native_c_bindings: changed math pointer for {name} slot {slot}")
	for name in ("strcat", "strcpy", "strncat", "strncpy", "strtok", "strxfrm"):
		# The second string is read-only. Only strxfrm returns a length instead of an alias.
		protected[name] = (2,)
		writable[name] = (1,) if name == "strxfrm" else (0, 1)
	for name in itertools.chain.from_iterable(abi["END_POINTERS"].values()):
		# The writable end slot receives a protected alias into the input.
		protected[name] = (1,)
		writable[name] = (2,)
		slot = functions[name]["parameters"][1]["type"]
		if slot.get("element", {}).get("spelling") != "ptr(&const i8)":
			# An opaque or writable inner pointer would lose the input protection.
			sys.exit(f"native_c_bindings: changed end pointer for {name}")
	for readonly, contracts in ((True, protected), (False, writable)):
		# LLVM erases the permission and whether the argument is a value or reference.
		for name, slots in contracts.items():
			item = functions[name]
			for slot in slots:
				# Results have no parameter mode and never introduce an implicit borrow.
				arg = item["parameters"][slot - 1] if slot else None
				typ = arg["type"] if arg else item["return"]
				if (arg and arg["mode"] != "ordinary" or typ["kind"] != "pointer"
						or typ.get("readonly", False) != readonly):
					sys.exit(f"native_c_bindings: changed pointer access for {name} slot {slot}")
	# Static results are borrowed. The reentrant calls return the caller's writable record.
	for name in ("gmtime", "localtime"):
		for suffix, result, inputs in (("", "ptr(&const %Tm)", ["ptr(&const i64)"]),
				("_r", "ptr(%Tm)", ["ptr(&const i64)", "ptr(%Tm)"])):
			item = functions[name + suffix]
			if item["return"]["spelling"] != result or [p["type"]["spelling"] for p in item["parameters"]] != inputs:
				sys.exit(f"native_c_bindings: changed calendar storage for {name}{suffix}")
	# LLVM erases the writable PID, borrowed vectors and the two distinct storage identities.
	for name in abi["REQUIRED"]["spawn.h"]:
		if name in ("posix_spawn", "posix_spawnp"):
			# The launch calls borrow both initialized objects and the pointer arrays.
			pointers = ("ptr(i32)", "ptr(&const i8)", "ptr(&const %SpawnFileActions)",
				"ptr(&const %SpawnAttr)", "ptr(&const ptr)", "ptr(&const ptr)")
		else:
			# Initialization, destruction and action edits require writable storage.
			pointers = ("ptr(%SpawnAttr)" if name.startswith("posix_spawnattr_") else "ptr(%SpawnFileActions)",)
		for slot, spelling in enumerate(pointers):
			arg = functions[name]["parameters"][slot]
			if arg["mode"] != "ordinary" or arg["type"]["spelling"] != spelling:
				sys.exit(f"native_c_bindings: changed spawn argument for {name} slot {slot}")
	# The callback parameter and previous disposition share one exact callable type.
	handler = functions["signal"]
	arg = handler["parameters"][1]
	if arg["mode"] != "ordinary" or any(t["spelling"] != "ptr(void (i32))" for t in (arg["type"], handler["return"])):
		sys.exit("native_c_bindings: changed signal callback")
	# LLVM erases the difference between an ordinary pointer and a reference to a pointer.
	for name, slot, spelling in (("wait", 0, "ptr(i32)"), ("waitpid", 1, "ptr"),
			("execvp", 0, "ptr"), ("execvp", 1, "ptr")):
		arg = functions[name]["parameters"][slot]
		if arg["mode"] != "ordinary" or arg["type"]["spelling"] != spelling:
			sys.exit(f"native_c_bindings: changed process argument for {name} slot {slot}")
	for name, slot, spelling in (("gettimeofday", 0, "ptr(%Timeval)"), ("gettimeofday", 1, "ptr"),
			("getitimer", 1, "ptr(%Itimerval)"), ("setitimer", 1, "ptr(&const %Itimerval)"),
			("setitimer", 2, "ptr(%Itimerval)"), ("utimes", 0, "ptr(&const i8)"),
			("utimes", 1, "ptr(&const %Timeval)"), ("clock_gettime", 1, "ptr"), ("clock_getres", 1, "ptr(%Timespec)"),
			("timespec_get", 0, "ptr(%Timespec)"), ("time", 0, "ptr(i64)"), ("mktime", 0, "ptr(%Tm)"),
			("strftime", 0, "ptr(i8)"), ("strftime", 2, "ptr(&const i8)"), ("strftime", 3, "ptr(&const %Tm)")):
		# Preserve the raw timing buffer and the typed calendar arguments.
		if functions[name]["parameters"][slot]["type"]["spelling"] != spelling:
			sys.exit(f"native_c_bindings: changed time argument for {name} slot {slot}")
	for name, slot, spelling in (("getaddrinfo", 1, "ptr(&const i8)"), ("getaddrinfo", 2, "ptr(&const i8)"),
			("getaddrinfo", 3, "ptr(&const %Addrinfo)"), ("getaddrinfo", 4, "ptr(ptr(%Addrinfo))"),
			("freeaddrinfo", 1, "ptr(%Addrinfo)"), ("gai_strerror", 0, "ptr(&const i8)"),
			("getnameinfo", 1, "ptr(&const)"), ("getnameinfo", 3, "ptr(i8)"), ("getnameinfo", 5, "ptr(i8)")):
		# Keep the writable list slot distinct from borrowed address data.
		item = functions[name]
		arg = item["parameters"][slot - 1] if slot else None
		if (arg and arg["mode"] != "ordinary") or (arg["type"] if arg else item["return"])["spelling"] != spelling:
			sys.exit(f"native_c_bindings: changed resolver pointer for {name} slot {slot}")
	handle = "ptr(%DlHandle)"
	text = "ptr(&const i8)"
	for name, result, args in (("dlopen", handle, [text, "i32"]), ("dlsym", "ptr", [handle, text]),
			("dlerror", text, []), ("dlclose", "i32", [handle])):
		# LLVM erases the difference between names, handles and symbol addresses.
		item = functions[name]
		params = item["parameters"]
		if (item["return"]["spelling"] != result or [p["type"]["spelling"] for p in params] != args or
				any(p["mode"] != "ordinary" for p in params)):
			sys.exit(f"native_c_bindings: changed loader contract for {name}")
	for name in abi["REQUIRED"]["sys/mman.h"]:
		# Only page locking takes a const address.
		address = functions[name]["parameters"][0]
		expected = "ptr(&const)" if name in ("mlock", "munlock") else "ptr"
		if address["mode"] != "ordinary" or address["type"]["spelling"] != expected:
			sys.exit(f"native_c_bindings: changed mapping address for {name}")
	if functions["mmap"]["return"]["spelling"] != "ptr":
		# The returned address has no prescribed pointee type.
		sys.exit("native_c_bindings: changed mmap result")
	sem = "ptr(%Semaphore)"
	pointers = {"sem_open": {0: sem, 1: "ptr(&const i8)"}, "sem_unlink": {1: "ptr(&const i8)"},
		"sem_close": {1: sem}, "sem_post": {1: sem}, "sem_wait": {1: sem}, "sem_trywait": {1: sem}}
	if sys.platform == "linux":
		# The count output is distinct from the caller-owned semaphore.
		pointers.update(sem_init={1: sem}, sem_destroy={1: sem}, sem_getvalue={1: sem, 2: "ptr(i32)"})
	for name, slots in pointers.items():
		# Preserve handle identity and the read-only name before LLVM erases pointers.
		for slot, spelling in slots.items():
			item = functions[name]
			arg = item["parameters"][slot - 1] if slot else None
			if (arg and arg["mode"] != "ordinary") or (arg["type"] if arg else item["return"])["spelling"] != spelling:
				sys.exit(f"native_c_bindings: changed semaphore pointer for {name} slot {slot}")
	for name in abi["RWLOCK"] + ["pthread_rwlockattr_init", "pthread_rwlockattr_destroy"]:
		# Lock and attribute pointers have distinct identities even when both lower to ptr.
		types = ["ptr(%PthreadRwlock)" if name in abi["RWLOCK"] else "ptr(%PthreadRwlockAttr)"]
		if name == "pthread_rwlock_init":
			# Initialization borrows optional read-only attributes.
			types.append("ptr(&const %PthreadRwlockAttr)")
		params = functions[name]["parameters"]
		if [p["type"]["spelling"] for p in params] != types or any(p["mode"] != "ordinary" for p in params):
			sys.exit(f"native_c_bindings: changed lock contract for {name}")
	for name, types in {"pthread_create": ["ptr(%Pthread)", "ptr(&const %PthreadAttr)", "ptr(ptr (ptr))", "ptr"],
			"pthread_join": ["%Pthread", "ptr(ptr)"], "pthread_detach": ["%Pthread"],
			"pthread_equal": ["%Pthread", "%Pthread"]}.items():
		# Require ordinary handles, a typed callback and the optional join result slot.
		params = functions[name]["parameters"]
		if ([p["type"].get("spelling", p["type"].get("name")) for p in params] != types
				or any(p["mode"] != "ordinary" for p in params)):
			sys.exit(f"native_c_bindings: changed thread contract for {name}")
	if functions["pthread_self"]["return"].get("name") != "%Pthread":
		# Use the common handle alias even on the integer ABI.
		sys.exit("native_c_bindings: changed thread identity")
	# Addresses and option payloads vary by family or option. Length slots are socklen_t.
	for name, slots in {"socketpair": {3: "ptr([2 x i32])"}, "bind": {1: "ptr(&const)"}, "connect": {1: "ptr(&const)"},
			"accept": {1: "ptr", 2: "ptr(i32)"}, "getsockname": {1: "ptr", 2: "ptr(i32)"},
			"getpeername": {1: "ptr", 2: "ptr(i32)"}, "getsockopt": {3: "ptr", 4: "ptr(i32)"},
			"setsockopt": {3: "ptr(&const)"}, "send": {1: "ptr(&const)"}, "recv": {1: "ptr"},
			"sendto": {1: "ptr(&const)", 4: "ptr(&const)"}, "recvfrom": {1: "ptr", 4: "ptr", 5: "ptr(i32)"}}.items():
		for slot, spelling in slots.items():
			arg = functions[name]["parameters"][slot]
			if arg["mode"] != "ordinary" or arg["type"]["spelling"] != spelling:
				# LLVM erases output widths and input protection.
				sys.exit(f"native_c_bindings: changed socket pointer for {name} slot {slot}")
	for name, slot, spelling in (("inet_pton", 2, "ptr(&const i8)"), ("inet_pton", 3, "ptr"),
			("inet_ntop", 0, "ptr(&const i8)"), ("inet_ntop", 2, "ptr(&const)"), ("inet_ntop", 3, "ptr(i8)")):
		# Preserve the text and binary access contracts across opaque LLVM pointers.
		item = functions[name]
		arg = item["parameters"][slot - 1] if slot else None
		if (arg and arg["mode"] != "ordinary") or (arg["type"] if arg else item["return"])["spelling"] != spelling:
			sys.exit(f"native_c_bindings: changed address pointer for {name} slot {slot}")
	for name, spelling in (("setlocale", "ptr(&const i8)"), ("localeconv", "ptr(&const %Lconv)")):
		# Both C results borrow libc storage even though their C pointees are mutable.
		if functions[name]["return"]["spelling"] != spelling:
			sys.exit(f"native_c_bindings: changed borrowed result for {name}")
	locale = functions["setlocale"]["parameters"][1]
	if locale["mode"] != "ordinary" or locale["type"]["spelling"] != "ptr(&const i8)":
		# A nullable string argument supports queries without changing the locale.
		sys.exit("native_c_bindings: changed locale name argument")
	for name, slot, spelling in (("futimens", 1, "ptr(&const)"), ("utimensat", 1, "ptr(&const i8)"),
			("utimensat", 2, "ptr(&const)")):
		# Require ordinary read-only pointers so callers can also pass null.
		arg = functions[name]["parameters"][slot]
		if arg["mode"] != "ordinary" or arg["type"]["spelling"] != spelling:
			sys.exit(f"native_c_bindings: changed timestamp argument for {name} slot {slot}")
	for name, slot, spelling in (("opendir", 0, "ptr"), ("opendir", 1, "ptr"), ("fdopendir", 0, "ptr"),
			("readdir", 0, "ptr(i8)"), ("readdir", 1, "ptr"), ("closedir", 1, "ptr"), ("dirfd", 1, "ptr"),
			("rewinddir", 1, "ptr"), ("telldir", 1, "ptr"), ("seekdir", 1, "ptr")):
		# Keep the original raw handles and byte-addressable borrowed entry.
		item = functions[name]
		arg = item["parameters"][slot - 1] if slot else None
		if (arg and arg["mode"] != "ordinary") or (arg["type"] if arg else item["return"])["spelling"] != spelling:
			sys.exit(f"native_c_bindings: changed directory pointer for {name} slot {slot}")
	for name, slot in {"fopen": 0, "tmpfile": 0, "fread": 4, "fwrite": 4, "fclose": 1,
			"ferror": 1, "fflush": 1, "fseek": 1, "fileno": 1, "fgetc": 1, "fputc": 2,
			"feof": 1, "clearerr": 1, "ftell": 1, "rewind": 1, "fgets": 3, "fputs": 2,
			"fprintf": 1, "fscanf": 1}.items():
		# A bare ptr or an unrelated handle would erase to the same LLVM type.
		item = functions[name]
		typ = item["return"] if not slot else item["parameters"][slot - 1]["type"]
		if typ.get("spelling") != "ptr(%FILE)":
			sys.exit(f"native_c_bindings: lost FILE identity for {name}")


def native_c_bindings():
	"""Check both inventories against the compiler ABI and exercise host imports."""
	tools = runpy.run_path("tools/bindings.py")
	headers = tools["selected_headers"]()
	if not headers or headers != project_headers():
		# Compare the two discovery implementations before probing any declarations.
		sys.exit("native_c_bindings: bootstrap and native provider inventories differ")
	select = runpy.run_path(bootstrap)["selected_ranges"]
	driver = build / "xllc"
	env = dict(os.environ)
	clang = shlex.split(os.environ.get("CLANG") or str(llvm / "clang"))
	link = clang + shlex.split(os.environ.get("LDFLAGS", ""))
	abi = runpy.run_path("tools/binding_abi.py")
	# Keep independent prototypes only for functions outside the reviewed C probes.
	common = {
		"declare i32 @access(ptr, i32)",
		"declare i32 @dprintf(i32, ptr, ...)",
		"declare i32 @fileno(ptr(%FILE))",
		"declare i32 @link(ptr, ptr)",
		"declare i32 @mkstemp(ptr)",
		"declare i32 @puts(ptr)",
		"declare i32 @rename(ptr, ptr)",
		"declare i32 @rmdir(ptr)",
		"declare i32 @unlink(ptr)",
		"declare i64 @readlink(ptr, ptr, i64)",
		"declare ptr @calloc(i64, i64)",
		"declare ptr @mkdtemp(ptr)",
		"declare ptr @realloc(ptr, i64)",
		"declare ptr @realpath(ptr, ptr)",
		"declare ptr(i8) @getenv(ptr)",
		"declare void @_exit(i32) noreturn",
		"declare void @free(ptr)",
		"declare ptr @malloc(i64)", "declare void @exit(i32)", "declare i32 @printf(ptr, ...)",
	}
	for host in ("darwin", "linux"):
		# Each host has a distinct errno accessor and scanner ABI.
		if host == "darwin":
			# Retain the C9 dyld surface after retiring executable-relative lookup.
			expected = common | {"declare ptr(i32) @__error()", "declare i32 @sscanf(ptr, ptr, ...)",
				"declare i32 @_NSGetExecutablePath(ptr, ptr(i32))"}
		else:
			# glibc maps the public scanner spelling to its ISO C99 symbol.
			expected = common | {"declare ptr(i32) @__errno_location()", "declare i32 @__isoc99_sscanf(ptr, ptr, ...)"}
		exports = {("errno.h", "@__error" if host == "darwin" else "@__errno_location"): "@errno_location"}
		if host == "linux":
			# The scanner redirect must remain public under its standard name.
			exports["stdio.h", "@__isoc99_sscanf"] = "@sscanf"
		origins = {}
		unprobed = set()
		reviewed = {key: {} for key in abi["PILOTS"]}
		omissions = {("errno.h", "errno"), ("limits.h", "CHAR_MIN"), ("limits.h", "CHAR_MAX")} | {("sys/wait.h", name)
			for name in [*abi["WAIT_MACROS"], "waitid"]}
		# Require reasons for deferred spawn configuration.
		omissions.update(("spawn.h", name) for name in abi["SPAWN_DEFERRED"])
		# Omit pointer sentinels and the separate signal action record.
		omissions.update(("signal.h", name) for name in [*abi["SIGNAL_SENTINELS"], "sigaction"])
		# The fixed-format string conversions lack an explicit output capacity.
		omissions.update(("time.h", name) for name in ("asctime", "ctime", "asctime_r", "ctime_r"))
		# Rounding mode is dynamic and long double precision varies within Linux.
		omissions.update(("float.h", name) for name in ("FLT_ROUNDS", "DECIMAL_DIG", "LDBL_MANT_DIG",
			"LDBL_DIG", "LDBL_DECIMAL_DIG", "LDBL_MAX", "LDBL_MIN", "LDBL_TRUE_MIN", "LDBL_EPSILON"))
		# Long double arguments and results require target selection beyond OS guards.
		omissions.update(("math.h", name + "l") for name in abi["MATH"])
		# Every nexttoward variant takes a long double direction, even nexttowardf.
		omissions.update(("math.h", name) for name in ("nexttoward", "nexttowardf", "nexttowardl"))
		omissions.update(("math.h", name) for name in abi["MATH_MACROS"])
		# Unbounded output and va_list forwarding are deliberate coverage gaps.
		omissions.update(("stdio.h", name) for name in
			("sprintf", "vprintf", "vfprintf", "vsnprintf", "vsprintf", "vscanf", "vfscanf", "vsscanf"))
		if host == "linux":
			# Only glibc declares the priority scheduling operations.
			omissions.update(("spawn.h", "posix_spawnattr_" + op + field)
				for op in ("get", "set") for field in ("schedparam", "schedpolicy"))
			# Linux uses procfs in place of the Darwin executable path query.
			omissions.add(("mach-o/dyld.h", "_NSGetExecutablePath"))
		omissions.update(("fcntl.h", name) for name in abi["fcntl_omissions"](host))
		requests = []
		# Only Darwin includes the descriptor path command.
		flags = abi["FCNTL_FLAGS"] + (["F_GETPATH"] if host == "darwin" else [])
		constants = {**abi["INTEGER_CONSTANTS"], "fcntl.h": {("int", 32): flags}}
		skips = set()
		for index, (key, source) in enumerate(headers.items()):
			# Reuse the bootstrap selector without opening dependencies on the other host.
			data = source.read_bytes()
			body = b"".join(data[a:b] for a, b in select(data, source, host)).decode()
			# Audit only active omission comments, retaining the header and reason.
			for reason in re.findall(r"^\s*; @skip (.*)$", body, re.M):
				# Every active omission needs one public name and a nonempty reason.
				name, separator, why = reason.partition(" — ")
				if not separator or not why.strip() or (key, name) in skips:
					sys.exit(f"native_c_bindings: invalid {key} omission {reason!r}")
				skips.add((key, name))
			aliases = dict(re.findall(r"&export (@\w+) as (@\w+)", body))
			for physical, public in aliases.items():
				# Reviewed names may use an SDK redirect verified by the native probe.
				if public[1:] not in abi["PILOTS"].get(key, ()) and exports.pop((key, physical), None) != public:
					sys.exit(f"native_c_bindings: unexpected {host} alias {physical} as {public}")
			requests.append(f"&import <{key}> as h{index}")
			if key in constants:
				# Check both OS selections even when only one can run the native probe.
				active = re.findall(r"^\s*&const\s+(\w+)\s*=", body, re.M)
				expected_names = [name for names in constants[key].values() for name in names]
				if key == "float.h":
					# Compile real operands at their declared precision alongside the integer limits.
					for ctype, names in abi["FLOAT_VALUES"].items():
						expected_names.extend(names)
						requests.extend(f"@real_{name} = constant {ctype} h{index}::&{name}" for name in names)
				if sorted(active) != sorted(expected_names):
					# Reject missing, duplicate or unreviewed names before importing the public set.
					sys.exit(f"native_c_bindings: {host} {key} names differ {set(active) ^ set(expected_names)}")
				for (_, bits), names in constants[key].items():
					# Use the width of the promoted expression in the bitcode consumer.
					requests.extend(f"@integer_{name} = constant i{bits} h{index}::&{name}" for name in names)
			for line in map(str.strip, body.splitlines()):
				# The public spelling may differ from the physical declaration.
				if not line.startswith("declare "):
					continue
				name = re.search(r"@\w+", line)[0]
				public = aliases.get(name, name)[1:]
				if (key, public) in skips or line in origins:
					# Duplicates and contradictory skips can otherwise hide a lost export.
					sys.exit(f"native_c_bindings: conflicting {key} declaration {public}")
				if public in abi["PILOTS"].get(key, ()):
					# Reviewed names are checked against Clang on their native host.
					reviewed[key][public] = name
				else:
					# Retain the exact source contract outside the audited subset.
					unprobed.add(line)
				origins[line] = source.resolve()
				requests.append(f"@ref{len(requests)} = constant ptr h{index}::@{public}")
		if exports:
			# The physical functions may still link after losing their public aliases.
			sys.exit(f"native_c_bindings: missing {host} aliases {exports}")
		for key, names in abi["REQUIRED"].items():
			# Missing names cannot be detected by inspecting only the functions that remain.
			missing = set(names) - reviewed[key].keys()
			if missing:
				sys.exit(f"native_c_bindings: {host} missing {key} {sorted(missing)}")
		omissions.update(("dlfcn.h", name) for name in ("RTLD_DEFAULT", "RTLD_NEXT"))
		omissions.add(("sys/mman.h", "MAP_FAILED"))
		for name in ("shm_open", "shm_unlink"):
			# Keep named shared memory separate from descriptor-backed mappings.
			if ("sys/mman.h", name) not in skips:
				sys.exit(f"native_c_bindings: {host} missing {name} deferral")
		# Mach ticks have no Linux export, even though the catalogue key exists.
		mach = "mach/mach_time.h"
		if host == "darwin":
			# Require the native entry point and reasons for the other clock APIs.
			if "mach_absolute_time" not in reviewed[mach]:
				sys.exit("native_c_bindings: missing Darwin tick sample")
			for name in abi["PILOTS"][mach]:
				# Keep every unbound SDK operation accounted for.
				if name not in reviewed[mach] and (mach, name) not in skips:
					sys.exit(f"native_c_bindings: missing Mach clock omission for {name}")
		else:
			# No Mach SDK header is available for a native Clang probe on Linux.
			if reviewed.pop(mach) or (mach, "mach_absolute_time") not in skips:
				sys.exit("native_c_bindings: expected Mach clock omission on Linux")
		omissions.add(("semaphore.h", "SEM_FAILED"))
		if host == "linux":
			# The timed operation needs the timespec type from another header.
			omissions.add(("semaphore.h", "sem_timedwait"))
		for name in abi["UNNAMED_SEMAPHORES"]:
			# Only glibc supports the unnamed lifecycle and count query.
			if host == "linux" and name not in reviewed["semaphore.h"]:
				sys.exit(f"native_c_bindings: missing Linux {name}")
			if host == "darwin" and ("semaphore.h", name) not in skips:
				sys.exit(f"native_c_bindings: missing Darwin {name} deferral")
		omissions.update(("arpa/inet.h", name) for name in abi["BYTE_ORDER"])
		for name in ("gethostbyname", "gethostbyaddr"):
			# Preserve the legacy hostent deferrals.
			if ("netdb.h", name) not in skips:
				sys.exit(f"native_c_bindings: {host} missing {name} deferral")
		for name in (*abi["SYNC_DEFERRED"], "pthread_attr_init", "pthread_attr_destroy", "pthread_exit", "pthread_cancel"):
			# Preserve thread and synchronization deferrals.
			if ("pthread.h", name) not in skips:
				sys.exit(f"native_c_bindings: {host} missing {name} deferral")
		for name in ("sendmsg", "recvmsg"):
			# Require an explicit deferral until the message records are available.
			if ("sys/socket.h", name) not in skips:
				sys.exit(f"native_c_bindings: {host} missing {name} deferral")
		for name in abi["LEGACY_INET"]:
			# Preserve the two legacy deferrals independently of the shipped declarations.
			if ("arpa/inet.h", name) not in skips:
				sys.exit(f"native_c_bindings: {host} missing {name} deferral")
		omissions.update(("wchar.h", name) for name in abi["WIDE_MACROS"])
		for name in abi["WIDE_DEFERRED"]:
			# Account for every omitted wide function in both active catalogues.
			if ("wchar.h", name) not in skips:
				sys.exit(f"native_c_bindings: {host} missing {name} deferral")
		for name in abi["STAT_DEFERRED"]:
			# Require an explanation for every layout or mode argument deferral.
			if ("sys/stat.h", name) not in skips:
				sys.exit(f"native_c_bindings: {host} missing {name} deferral")
		for name in ("readdir_r", "scandir", "alphasort"):
			# Keep the deferred directory APIs visible until their contracts are reviewed.
			if ("dirent.h", name) not in skips:
				sys.exit(f"native_c_bindings: {host} missing {name} deferral")
		if ("stdlib.h", "strtold") not in skips:
			# The Linux targets require different long double return types.
			sys.exit(f"native_c_bindings: {host} missing strtold deferral")
		other = {(key, name) for key, name in skips if name not in abi["PILOTS"].get(key, ())}
		if other != omissions:
			# Host-specific omissions must remain inside their corresponding guards.
			sys.exit(f"native_c_bindings: {host} omissions {other ^ omissions}")
		if unprobed != expected:
			# Check the ABI of the remaining declarations independently of their count.
			sys.exit(f"native_c_bindings: {host} ABI difference {unprobed ^ expected}")
		if host != sys.platform:
			# Only the native inventory can be linked on this runner.
			continue
		with tempfile.TemporaryDirectory(dir=build, prefix="C bindings ") as folder:
			work = Path(folder)
			all_headers = work / "all.xlls"
			all_headers.write_text("\n".join(requests) + "\n")
			doc = json.loads(subprocess.check_output([driver, "inspect", all_headers, *binding_args(), "--json"], env=env))
			actual = {}
			for item in doc["declarations"]:
				# Check original physical spans for every activated function.
				if item["kind"] == "function":
					source = Path(doc["sources"][item["source"]])
					actual[selected(source.read_bytes(), item)] = source
			# Loader handles expose no caller-owned storage.
			if not any(item["name"] == "%DlHandle" and item.get("rhs") == "opaque" for item in doc["declarations"]):
				sys.exit("native_c_bindings: expected opaque loader handle")
			# Attribute storage is private and varies between glibc architectures.
			if not any(item["name"] == "%PthreadAttr" and item.get("rhs") == "opaque" for item in doc["declarations"]):
				sys.exit("native_c_bindings: expected opaque thread attributes")
			# Conversion state has different native storage on Darwin and glibc.
			if not any(item["name"] == "%Mbstate" and item.get("rhs") == "opaque" for item in doc["declarations"]):
				sys.exit("native_c_bindings: expected opaque conversion state")
			# Locale data belongs to libc. The public handle exposes no fields.
			if not any(item["name"] == "%Lconv" and item.get("rhs") == "opaque" for item in doc["declarations"]):
				sys.exit("native_c_bindings: expected opaque locale conventions")
			if actual != origins:
				# Missing or misplaced functions indicate a provider or alias mismatch.
				sys.exit(f"native_c_bindings: wrong host declarations {actual.items() ^ origins.items()}")
			expanded = subprocess.check_output([driver, "expand", all_headers, *binding_args()], env=env, timeout=30).decode()
			check_integer_constants(abi, clang, constants, expanded)
			check_socket_layouts(abi, driver, env, clang, work, host)
			# Pointer order differs despite identical record size and alignment.
			check_record_layout(abi, driver, env, clang, work, "netdb.h", "Addrinfo", "addrinfo", {
				"ai_flags": ("int", "i32"), "ai_family": ("int", "i32"), "ai_socktype": ("int", "i32"),
				"ai_protocol": ("int", "i32"), "ai_addrlen": ("socklen_t", "i32"),
				"ai_addr": ("struct sockaddr *", "ptr(&const)"), "ai_canonname": ("char *", "ptr(&const i8)"),
				"ai_next": ("struct addrinfo *", "ptr(%Addrinfo)")})
			check_record_layout(abi, driver, env, clang, work, "time.h", "Timespec", "timespec",
				{"tv_sec": ("long", "i64"), "tv_nsec": ("long", "i64")})
			# Darwin declares a mutable zone pointer. Both bindings protect the borrowed name.
			calendar = dict.fromkeys("tm_sec tm_min tm_hour tm_mday tm_mon tm_year tm_wday tm_yday tm_isdst".split(),
				("int", "i32"))
			calendar["tm_gmtoff"] = ("long", "i64")
			calendar["tm_zone"] = ("char *" if host == "darwin" else "const char *", "ptr(&const i8)")
			check_record_layout(abi, driver, env, clang, work, "time.h", "Tm", "tm", calendar)
			# Equal sizes conceal the narrower microsecond field on Darwin.
			usec = ("int", "i32") if host == "darwin" else ("long", "i64")
			check_record_layout(abi, driver, env, clang, work, "sys/time.h", "Timeval", "timeval",
				{"tv_sec": ("long", "i64"), "tv_usec": usec})
			check_record_layout(abi, driver, env, clang, work, "sys/time.h", "Itimerval", "itimerval",
				dict.fromkeys(("it_interval", "it_value"), ("struct timeval", "%Timeval")))
			# Verify opaque storage without depending on libc's private members.
			for record, typedef in (("SpawnAttr", "posix_spawnattr_t"), ("SpawnFileActions", "posix_spawn_file_actions_t")):
				check_record_layout(abi, driver, env, clang, work, "spawn.h", record, typedef, None)
			for record, typedef in (("PthreadRwlock", "pthread_rwlock_t"), ("PthreadRwlockAttr", "pthread_rwlockattr_t")):
				# Measure the native typedef without accessing its private representation.
				check_record_layout(abi, driver, env, clang, work, "pthread.h", record, typedef, None)
			if host == "linux":
				# Only glibc exposes storage to the caller.
				check_record_layout(abi, driver, env, clang, work, "semaphore.h", "Semaphore", "sem_t", None)
			elif not any(item["name"] == "%Semaphore" and item.get("rhs") == "opaque" for item in doc["declarations"]):
				# Darwin supplies only named handles.
				sys.exit("native_c_bindings: expected opaque Darwin semaphore")
			check_binding_abi(abi, clang, reviewed, expanded)
			functions = {item["name"][1:]: item for item in doc["declarations"] if item["kind"] == "function"}
			for public, physical in reviewed["stdio.h"].items():
				# Check scanner permissions by public name even on glibc redirects.
				functions[public] = functions[physical[1:]]
			check_binding_annotations(abi, functions)
			check_wide_annotations(abi, functions)
			bad = work / "protected-match.xlls"
			bad.write_text('&import <string.h> { @memchr, @memset }\n'
				'define void @bad(ptr(&const) %p) {\n %hit = @memchr(%p, 0, 1)\n @memset(%hit, 1, 1)\n &ret\n}\n')
			result = subprocess.run([driver, "check", bad, *binding_args(), "--json"], env=env, capture_output=True, timeout=15)
			if report(result, 1)["diagnostics"][0]["code"] != "argument_type_mismatch":
				# A match must never grant mutable access to protected bytes.
				sys.exit("native_c_bindings: writable search result")
			bad = work / "wrong-handle.xlls"
			bad.write_text('&import <stdio.h> { @fclose }\n%Other = type opaque\n'
				'define i32 @bad(ptr(%Other) %p) { &ret @fclose(%p) }\n')
			result = subprocess.run([driver, "check", bad, *binding_args(), "--json"], env=env, capture_output=True, timeout=15)
			error = report(result, 1)["diagnostics"][0]
			if error["code"] != "argument_type_mismatch" or "ptr(%FILE)" not in error["message"]:
				# The physical pointer ABI must not erase a known handle mismatch.
				sys.exit(f"native_c_bindings: wrong stream diagnostic {error}")
			subprocess.run([driver, "build", all_headers, *binding_args(), "-o", work / "all.bc"], env=env, check=True, timeout=30)
			check_float_constants(clang, abi["FLOAT_VALUES"], work / "all.bc")
			# A complete directory and the individual registered files must agree.
			files = [arg for path in headers.values() for arg in ("-I", path)]
			subprocess.run([driver, "build", all_headers, *files, "-o", work / "files.bc"], env=env, check=True, timeout=30)
			if (work / "files.bc").read_bytes() != (work / "all.bc").read_bytes():
				# Every physical function must lower identically with either spelling.
				sys.exit("native_c_bindings: file and directory binding inventories differ")
			invalid = work / "invalid/bad.name.xlls"
			invalid.parent.mkdir()
			invalid.touch()
			try:
				# The inventory must reject sources the disk loader cannot address.
				tools["inventory"](invalid.parent)
			except ValueError as error:
				# A missing directory would not exercise the component grammar.
				if "invalid binding path" not in str(error):
					raise
			else:
				# A silently ignored file would drop part of the maintained surface.
				sys.exit("native_c_bindings: accepted invalid binding filename")
			for key in ("/stdlib.h", "../stdlib.h", "sys//wait.h", "sys/./wait.h", "sys/.h", "bad.h.h", "bad$.h"):
				# Invalid keys must fail before trying the disk provider.
				all_headers.write_text(f"&import <{key}> as invalid\n")
				result = subprocess.run([driver, "inspect", all_headers, *binding_args(), "--json"], capture_output=True, env=env, timeout=15)
				if report(result, 1)["diagnostics"][0]["code"] != "unknown_header":
					# A missing file error would still imply an attempted lookup.
					sys.exit(f"native_c_bindings: invalid header reached disk: {key}")
			# Use the same selective import on both sides of the host guard.
			ticks = Path("tests/native/mach_time.xlls")
			if host == "darwin":
				# Exercise the actual SDK symbol with explicit bindings.
				subprocess.run([driver, "build", ticks, *binding_args(), "-o", work / "ticks.bc"], env=env, check=True, timeout=30)
				subprocess.run([*link, work / "ticks.bc", "-o", work / "ticks"], check=True, timeout=30)
				refs = subprocess.check_output(["nm", "-u", work / "ticks"], text=True, timeout=15).split()
				if abi["linker_name"]("@mach_absolute_time") not in refs:
					# An unused import alone would also build and exit successfully.
					sys.exit("native_c_bindings: missing Mach clock reference")
				subprocess.run([work / "ticks"], check=True, timeout=15)
			else:
				# Reject the unavailable name before lowering or linking.
				result = subprocess.run([driver, "inspect", ticks, *binding_args(), "--json"], env=env, capture_output=True, timeout=15)
				error = report(result, 1)["diagnostics"][0]
				if error["code"] != "missing_import_export" or selected(ticks.read_bytes(), error["location"]) != "@mach_absolute_time":
					sys.exit(f"native_c_bindings: wrong Mach clock diagnostic {error}")
			probe = Path("tests/native/c_bindings.xlls")
			bitcode = work / "probe.bc"
			app = work / "probe"
			subprocess.run([driver, "build", probe, *binding_args(), "-o", bitcode], env=env, check=True, timeout=30)
			subprocess.run([driver, "build", probe, *files, "-o", work / "files.bc"], env=env, check=True, timeout=30)
			if bitcode.read_bytes() != (work / "files.bc").read_bytes():
				# Compare the active aliases, layouts and constants before linking.
				sys.exit("native_c_bindings: file and directory consumer bitcode differs")
			check_open_calls(abi, clang, bitcode)
			# Inspect the consumer separately so the address inventory cannot mask folded calls.
			obj = work / "probe.o"
			subprocess.run([*clang, *binding_sdk_flags(), "-c", bitcode, "-o", obj], check=True, timeout=30)
			refs = subprocess.check_output(["nm", "-u", obj], text=True, timeout=15).split()
			for name in ("@hypot", "@sinf"):
				# The runtime probe must exercise both scalar calling conventions.
				if abi["linker_name"](name) not in refs:
					sys.exit(f"native_c_bindings: missing math reference {name}")
			# Export a known integer only from the temporary library, never the executable.
			library = work / ("fixture.dylib" if host == "darwin" else "fixture.so")
			mode = "-dynamiclib" if host == "darwin" else "-shared"
			subprocess.run([*link, *binding_sdk_flags(), "-fPIC", mode, "-x", "c", "-", "-o", library],
				input=b"int xllc_fixture_value = 42;\n", check=True, timeout=30)
			# Darwin supplies these through libSystem. Keep Linux libraries after both inputs.
			libraries = ["-lm", "-pthread", "-ldl"] if host == "linux" else []
			subprocess.run([*link, obj, work / "all.bc", *libraries, "-o", app], check=True, timeout=30)
			# A private directory and deterministic child umask allow an exclusive create and reopen.
			path = work / "descriptor input"
			# Keep the exclusive semaphore name within Darwin's length limit.
			name = "/xllc-" + os.urandom(10).hex()
			result = subprocess.run([app, path, work, name, library.resolve()], capture_output=True, timeout=10, umask=0o077)
			if result.returncode or result.stdout != b"42\n" or result.stderr:
				# A correct exit alone cannot demonstrate that the variadic conversion worked.
				sys.exit(f"native_c_bindings: host calls failed: {result}")
			# Distinct whole seconds expose a reversed pair or incorrect stride.
			info = path.stat()
			if (info.st_atime_ns, info.st_mtime_ns) != (1_000_000_000 * 10**9, 1_100_000_000 * 10**9):
				sys.exit("native_c_bindings: incorrect access or modification time")
