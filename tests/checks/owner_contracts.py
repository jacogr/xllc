# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Ownership proofs for dormant imports and changing provider visibility."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

from runner.profiles import snippets
from runner_support import build, inspect_json, selected, unique


def check_owner_api(driver):
	"""Check the authored annotation before any call or local adoption."""
	fixture = Path("tests/fixtures/owner_contracts")
	declarations = snippets(fixture / "declarations.xlls")
	nested = snippets(fixture / "nested.xlls")
	support = snippets(fixture / "support.xlls")
	expected = json.loads((fixture / "expected.json").read_text(), object_pairs_hook=unique)
	names = [*declarations, *nested, "sibling"]
	if not declarations or not nested or len(names) != len(expected) or set(names) != expected.keys():
		# Each distinct probe needs its own diagnostic, including both provider variants.
		sys.exit(f"native_owner_contracts: mismatched probes {names} and expectations {list(expected)}")

	with tempfile.TemporaryDirectory(dir=build) as folder:
		root = Path(folder).resolve() / "root.xlls"
		api = root.with_name("api.xlls")
		root.write_bytes(support["root"])

		def reject(name, source):
			"""Even dormant declarations must report the original file and complete span."""
			code, spelling = expected[name]
			api.write_bytes(source)
			error, = inspect_json(root, 1)["diagnostics"]
			location = error["location"]
			if (error["code"] != code or Path(location["path"]) != api or
					selected(source, location) != spelling):
				# A matching annotation in the requester cannot satisfy the imported proof.
				sys.exit(f"native_owner_contracts: {name} expected {code} at {spelling!r} in {api}: {error}")

		for name, source in declarations.items():
			# Check the unused API with no possible cleanup provider.
			reject(name, source)
		api.write_bytes(support["constrained"])
		inspect_json(root)

		for registration in ("implementation", "builtin"):
			# Only the first argument requires membership at either nesting level.
			base = support["pair"] + support[registration]
			for name, source in nested.items():
				# The same missing evidence must fail under both registration forms.
				reject(name, base + source)
			api.write_bytes(base + support["proven"])
			inspect_json(api)
			ir = subprocess.check_output([driver, "expand", api], timeout=15)
			if b"@.xllc.table." in ir or b"@.xllc.adapter." in ir:
				# A declaration proof never requests a physical witness.
				sys.exit(f"native_owner_contracts: unexpected witness: {ir!r}")

		# Root reachability alone cannot grant a sibling's registration to the API.
		root.with_name("types.xlls").write_bytes(support["types"])
		root.with_name("provider.xlls").write_bytes(support["provider"])
		provider = support["provider-import"]
		root.write_bytes(support["root"] + provider)
		reject("sibling", support["sibling"])
		api.write_bytes(provider + support["sibling"])
		inspect_json(root)
