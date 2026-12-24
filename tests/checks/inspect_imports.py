# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Import navigation and shared provider identities in both inspection renderers."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from runner.operations import report, unique
from runner.profiles import snippets
from runner.support import build, selected


def native_inspect_imports():
	"""Check import navigation, selection order and failure envelopes in both renderers."""
	driver = build / "xllc"
	fixture = Path("tests/fixtures/native_inspect_imports")
	initial = snippets(fixture / "initial.xlls")
	shared = snippets(fixture / "shared.xlls")
	cases = json.loads((fixture / "expected.json").read_text(), object_pairs_hook=unique)
	if not all(cases[key] for key in ("missing", "malformed", "lookup")):
		# Empty lists would silently skip a class of diagnostic.
		sys.exit("native_inspect_imports: missing diagnostic cases")
	with tempfile.TemporaryDirectory(dir=build, prefix="inspect imports ") as folder:
		work = Path(folder).resolve()
		# Control availability independently of the installed catalogue.
		headers = work / "headers"
		headers.mkdir()
		(headers / "stdlib.xlls").write_bytes(initial["stdlib.xlls"])
		env = os.environ.copy()
		root = work / "root.xlls"
		child = work / "child.xlls"
		api = work / "api.xlls"
		other = work / "other.xlls"
		fragment = work / "functions.ll"
		for path in (fragment, api, other, child, root):
			# Preserve the original bytes and the relative imports beneath the private root.
			path.write_bytes(initial[path.name])

		def inspect_once(path, status):
			"""Require stable text, JSON and exit status across fresh compiler processes."""
			args = [driver, "inspect", path, "-I", headers]
			outputs = []
			for flags in ([], ["--json"]):
				# Separate executions detect hash order and accidental pointer identities.
				first = subprocess.run([*args, *flags], env=env, capture_output=True, timeout=15)
				again = subprocess.run([*args, *flags], env=env, capture_output=True, timeout=15)
				if first.returncode != status or again.returncode != status or (first.stdout, first.stderr) != (again.stdout, again.stderr):
					# Both streams are part of the command contract.
					sys.exit(f"native_inspect_imports: unstable output {first} {again}")
				outputs.append(first)
			human, machine = outputs
			if (human.stdout and status) or (human.stderr and not status):
				# Human failures must not leak a partially rendered inventory.
				sys.exit(f"native_inspect_imports: wrong stream {human}")
			return (human.stderr if status else human.stdout).decode(), report(machine, status)

		text, doc = inspect_once(root, 0)
		sources = list(map(Path, doc["sources"]))
		rows = doc["imports"]
		expected = [(work / source, namespace, spelling, work / provider, count, symbols)
			for source, namespace, spelling, provider, count, symbols in cases["registrations"]]
		actual = [(sources[r["source"]], r["namespace"], r.get("path", r.get("header")),
			sources[r["provider_source"]], r["available_count"], r["symbols"]) for r in rows]
		if actual != expected or "@hidden" in text or "@hidden" in json.dumps(doc):
			# Unused names contribute to availability without exposing the private table.
			sys.exit(f"native_inspect_imports: registrations {actual}")
		names = [item["name"] for item in doc["declarations"]]
		if names.count('@"api.open"') != 1 or names.count("@close") != 1 or "@api.open" in names or "@malloc" in names:
			# Aliases and compatible providers share a single selected physical target.
			sys.exit(f"native_inspect_imports: physical targets {names}")
		targets = {(item["source"], tuple(item["name_range"])): item["name"] for item in doc["declarations"]}
		for row in rows:
			# Every range is measured in the original file's bytes, including UTF-8 trivia.
			requester = sources[row["source"]]
			data = requester.read_bytes()
			directive = selected(data, row)
			if not directive.startswith("&import ") or f'{directive}  available {row["available_count"]}' not in text:
				# Trailing comments must remain outside the selected directive.
				sys.exit(f"native_inspect_imports: directive {row}")
			if [item["name"] for item in row["bindings"]] != row["symbols"]:
				# Parallel lists must agree even for unused providers.
				sys.exit(f"native_inspect_imports: selection order {row}")
			for item in row["bindings"]:
				# The first reference may be an address preceding the registration.
				use = f'{row["namespace"]}::@{item["name"]}'
				start = data.index(use.encode())
				if item["first_use_range"] != [start, start + len(use)]:
					# A later direct call cannot displace the address.
					sys.exit(f"native_inspect_imports: first use {item}")
				origin = sources[item["source"]]
				physical = selected(origin.read_bytes(), item, "name_range")
				target = targets[item["target_source"], tuple(item["target_range"])]
				if physical != item["physical"] or f"used {use} -> {physical}  {origin}:" not in text:
					# The declaration may live below the registration's provider root.
					sys.exit(f"native_inspect_imports: origin {item}")
				if item["name"] == "open":
					# The second provider uses an equivalent unquoted LLVM spelling.
					mapping = sources[item["export_source"]]
					if mapping != sources[row["provider_source"]] or selected(mapping.read_bytes(), item, "export_range") != "@open" or target != '@"api.open"':
						# Every compatible contributor needs its own mapping and the common target.
						sys.exit(f"native_inspect_imports: override {item}")
				elif origin != fragment or sources[item["target_source"]] != root or target != "@close" or "export_source" in item or "export_range" in item:
					# Untouched defaults retain their catalogue origin even with explicit reuse.
					sys.exit(f"native_inspect_imports: default {item}")
		if "as unused  available 1  unused" not in text or text.count("used api::@open") != 3 or f"export {api}:1:22" not in text or f"target {root}:8:14" not in text:
			# Duplicate directives remain separate while repeated uses are collapsed.
			sys.exit(f"native_inspect_imports: text {text}")
		# Preserve each authored entry independently of catalogue activation.
		names = cases["selections"]
		clause = "{\r\n  " + ", ; 雪\r\n  ".join(names) + ",\r\n}"
		directives = [f'&import "api.xlls" {clause}', '&import <stdlib.h> {}',
			'&import "api.xlls" as local', '&import "api.xlls" as local']
		root.write_bytes(("; π\r\n" + " ; tail\r\n".join(directives) + "\r\n").encode())
		text, doc = inspect_once(root, 0)
		data = root.read_bytes()
		rows = doc["imports"]
		edges = [edge for edge in doc["edges"] if edge["kind"] == "import"]
		if ([selected(data, row) for row in rows] != directives or
				[(r["source"], r["provider_source"], r["range"]) for r in rows] !=
				[(e["source"], e["provider_source"], e["range"]) for e in edges] or
				any(text.count(d) != directives.count(d) for d in directives)):
			# Include edges from the provider must not displace registrations.
			sys.exit(f"native_inspect_imports: directive inventory {doc} {text}")
		entries = rows[0]["selections"]
		if ([entry["name"] for entry in entries] != names or [selected(data, entry) for entry in entries] != names or
				entries[-1]["range"][0] <= entries[2]["range"][0] or
				[selected(data, r, "selection_range") for r in rows[:2]] != [clause, "{}"] or
				rows[1]["selections"] or any("namespace" in r for r in rows[:2]) or
				any(selected(data, r, "namespace_range") != "local" or "selections" in r for r in rows[2:]) or
				any(r["symbols"] or r["bindings"] for r in rows)):
			# Syntax alone cannot establish qualified use, even for an existing provider.
			sys.exit(f"native_inspect_imports: authored selections {rows}")
		# Valid syntax still reaches binding for unsupported or absent public names.
		for name in cases["missing"]:
			root.write_text('&import "api.xlls" { ' + name + ' }\n')
			error = inspect_once(root, 1)[1]["diagnostics"][0]
			# The complete selection token is the diagnostic site.
			if error["code"] != "missing_import_export" or selected(root.read_bytes(), error["location"]) != name:
				sys.exit(f"native_inspect_imports: missing selection {error}")
		for entry, token in cases["malformed"]:
			# Point to the invalid element or the first unexpected token after it.
			root.write_text('&import "api.xlls" {\n  @close, ' + entry + '\n}\n')
			error = inspect_once(root, 1)[1]["diagnostics"][0]
			if error["code"] != "invalid_import" or selected(root.read_bytes(), error["location"]) != token:
				# Do not defer malformed selections to catalogue lookup.
				sys.exit(f"native_inspect_imports: malformed entry {entry} {error}")
		for name, code in cases["lookup"]:
			# Failed lookup must suppress all registrations and declarations.
			root.write_text(f'&import "api.xlls" as api\n@bad = global ptr {name}\n')
			message, failed = inspect_once(root, 1)
			error = failed["diagnostics"][0]
			if set(failed) != {"success", "diagnostics"} or error["code"] != code or selected(root.read_bytes(), error["location"]) != name or f"error[{code}]" not in message:
				# Preserve the existing failure envelope and physical identifier range.
				sys.exit(f"native_inspect_imports: failure {failed}")

		# Both provider spellings resolve through one physical root, even when
		# a symlink is the first request and nested paths belong to its target.
		bindings = work / "bindings"
		bindings.mkdir()
		headers = bindings
		shipped = bindings / "stdlib.xlls"
		(work / "alias.ll").symlink_to(shipped)
		for path in (fragment, shipped, other, root):
			# The new provider and ordinary inclusion share the same physical leaf.
			path.write_bytes(shared[path.name])
		header, quoted, separate = (shared[key].decode().removesuffix("\n") for key in ("header", "quoted", "separate"))
		uses = shared["uses"].decode()
		for first, second in ((header, quoted), (quoted, header)):
			# All three uses precede their registrations in the included requester.
			child.write_text(uses + "\n".join((first, second, separate, first)) + "\n")
			_, doc = inspect_once(root, 0)
			sources = list(map(Path, doc["sources"]))
			rows = doc["imports"]
			# Neither repeated aliases nor private views duplicate a physical declaration.
			if (sources != [root, fragment, child, shipped, other] or len(rows) != 4
					or [d["name"] for d in doc["declarations"]].count("@shared") != 1):
				sys.exit(f"native_inspect_imports: shared source identity {doc}")
			offset = len(uses.encode())
			for row, directive in zip(rows, (first, second, separate, first)):
				# Every request retains its own spelling, site and local alias.
				provider = other if directive == separate else shipped
				name = "call" if directive == separate else "run"
				key = "header" if directive == header else "path"
				spelling = directive.split()[1][1:-1]
				binding, = row["bindings"]
				# Lookup and emission refer to the shared leaf, exports to the private root.
				if (sources[row["source"]] != child or row["range"] != [offset, offset + len(directive)]
						or row.get(key) != spelling or row["namespace"] != directive.split()[-1]
						or sources[row["provider_source"]] != provider or row["symbols"] != [name]
						or sources[binding["export_source"]] != provider or sources[binding["source"]] != fragment
						or sources[binding["target_source"]] != fragment):
					sys.exit(f"native_inspect_imports: lost provider origin {row}")
				offset += len(directive) + 1
			ir = subprocess.check_output([driver, "expand", root, "-I", headers], env=env, timeout=15)
			# All aliases resolve to one native declaration shared with ordinary inclusion.
			if ir.count(b"declare void @shared()") != 1 or ir.count(b"global ptr @shared") != 3:
				sys.exit(f"native_inspect_imports: duplicate or unresolved declaration {ir!r}")

		for directive, missing in (('&import "absent.ll" as lib', work / "absent.ll"),
				('&import <string.h> as lib', None)):
			# A missing provider reports the original requester even after a valid import.
			child.write_text(header + "\n" + directive + "\n")
			_, failed = inspect_once(root, 1)
			error, = failed["diagnostics"]
			# A missing logical key has no attempted physical file.
			if missing is None:
				valid = error["code"] == "unknown_header" and "<string.h>" in error["message"]
			else:
				# Quoted requests retain the exact attempted path.
				valid = error["code"] == "unreadable_source" and error["data"]["path"] == str(missing)
			if (not valid
					or error["location"]["path"] != str(child) or selected(child.read_bytes(), error["location"]) != directive):
				sys.exit(f"native_inspect_imports: wrong provider diagnostic {error}")
