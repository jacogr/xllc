# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Inspect selected symbols and navigate their declarations, bodies and cleanup records."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from runner.operations import binding_args
from runner_support import build, inspect_json, report, selected


driver = build / "xllc"


def fixture(name):
	"""Omit the license block so temporary inputs keep their original byte offsets."""
	path = Path("tests/fixtures/inspect_symbol") / (name + ".xlls")
	header = b"; Copyright (c) 2026 xllc contributors\n; SPDX-License-Identifier: MIT OR Apache-2.0\n\n"
	return path.read_bytes().removeprefix(header)


def symbol_json(env, path, name, status=0, *extra):
	"""Validate one focused report, including any expected diagnostic."""
	args = [driver, "inspect", path, *binding_args(), "--symbol", name, "--json", *extra]
	return report(subprocess.run(args, env=env, capture_output=True, timeout=15), status)


def symbol_item(env, path, name):
	"""Read only the selected declaration when the source inventory is unnecessary."""
	return symbol_json(env, path, name)["symbol"]


def symbol_text(env, path, name):
	"""Read the successful text projection without requesting another JSON report."""
	return subprocess.check_output([driver, "inspect", path, *binding_args(), "--symbol", name], env=env, timeout=15)


def symbol_views(env, path, name):
	"""Fetch JSON before text for checks that navigate between the two projections."""
	return symbol_json(env, path, name), symbol_text(env, path, name)


def inspect_selected_definition(env, root):
	"""Compare one worker with ordinary expansion, then isolate broken bodies."""
	sidecar = root.with_suffix(".json")
	(root.parent / "data").write_bytes(b"xyz")
	source = fixture("selected").decode()
	root.write_text(source)
	ir = subprocess.check_output([driver, "expand", root, "--report", sidecar], env=env, timeout=15)
	full = json.loads(sidecar.read_bytes())
	expected, = [row for row in full["functions"] if row["name"] == "@pick"]
	# Focused inspection stages only @pick, starting at byte zero.
	start, end = expected["output_range"]
	expected["output_range"] = [0, end - start]
	if not all(token in ir for token in (b"call ptr @pass", b"call i32 @cell.read", b"@.xllc.embed.", b"@.xllc.str.")):
		# The comparison needs both kinds of calls and both kinds of backing bytes.
		sys.exit(f"missing selected definition coverage: {ir}")

	def query(name, error=None):
		"""Collect the sidecar separately from the compact symbol document."""
		doc = symbol_json(env, root, name, 1 if error else 0, "--report", sidecar)
		details = json.loads(sidecar.read_bytes())
		if error:
			# Preparation and body failures must keep their source diagnostic.
			if (doc["diagnostics"][0]["code"] != error or "symbol" in doc or details.get("functions") or
					details["diagnostics"][0]["code"] != error):
				# A failed worker cannot contribute a committed function.
				sys.exit(f"unexpected focused failure for {name}: {doc}, {details}")
		elif details["invocations"] or "usage" in doc or "references" in doc:
			# Focused inspection neither invokes LLVM nor publishes replay results.
			sys.exit(f"unexpected inspection work: {doc}, {details}")
		return details

	# Keep the callee edit the same width so the worker's location remains comparable.
	broken = source.replace("&ret %c/n", "&ret ~bad") + "define void @sibling() { ~x = ~x }\n"
	for text in (source, broken):
		# A call requires the callee signature even when its implementation is invalid.
		root.write_text(text)
		details = query("@pick")
		stats = details["stats"]["expansion"]
		if (details["functions"] != [expected] or stats["functions"] != 1 or stats["literals"] != 1 or
				stats["output"] != stats["largest"] or not stats["literal_bytes"]):
			# Discard the temporary definition before final module publication.
			sys.exit(f"wrong focused emission: {details}")
	focused = subprocess.run([driver, "inspect", root, "--symbol", "@pick", "--stats"],
		env=env, capture_output=True, timeout=15, check=True)
	if b"committed: functions=1 " not in focused.stderr or b"define external @pick" not in focused.stdout:
		# The text counters describe the same worker even without a sidecar.
		sys.exit(f"missing focused statistics: {focused}")
	query("@sibling", "unknown_binding")
	query("@cell.read", "unknown_binding")
	for suffix, code in (('&import "absent.xlls" as missing\n', "unreadable_source"),
			("define void @other() {\n", "unclosed_delimiter")):
		# The entire source graph must still prepare successfully before selection.
		root.write_text(source + suffix)
		query("@pick", code)
	(root.parent / "unused.ll").write_text("declare void @external()\n")
	root.write_text(broken + '&import "unused.ll" as dormant\n')
	for name in ("dormant::@external", "%Cell", "&Blob"):
		# Declarations without bodies never start an expansion phase.
		details = query(name)
		if "expansion" in details["stats"] or "functions" in details:
			# Even an empty worker would incorrectly publish expansion counters.
			sys.exit(f"unexpected worker for {name}: {details}")


def inspect_symbol_locals(env, root):
	"""Preserve local type facts, lexical scopes and distinct same-name declarations."""
	source = fixture("locals")
	root.write_bytes(source)
	doc, text = symbol_views(env, root, "@sample")
	item = doc["symbol"]
	body = [item["body_range"][0] + 1, item["body_range"][1] - 1]
	params = item["parameters"]
	if ([(p["name"], p["mode"]) for p in params] != [("~arg", "&ref"), ("%flag", "ordinary")] or
			any(p["scope_range"] != body for p in params)):
		# Named parameters remain visible throughout the whole body.
		sys.exit(f"wrong parameter scope: {params}")
	rows = item["locals"]
	if [(r["name"], r["mode"], r["type"], r["inferred"]) for r in rows] != [
			("~x", "mutable", "i32", False), ("~z", "mutable", "i32", True),
			("~borrow", "&ref", "i32", False), ("%typed", "ssa", "i32", False),
			("%known", "ssa", "i32", True), ("~tmp", "mutable", "i32", False),
			("~tmp", "mutable", "ptr(%Node)", False)]:
		# Reassignment adds no binding and a raw native opcode supplies no type.
		sys.exit(f"wrong local facts: {rows}")
	for row in params + rows:
		# Every record navigates to its own declaration and half-open body interior.
		start, end = row["scope_range"]
		if (selected(source, row, "name_range") != row["name"] or row["name"] not in selected(source, row) or
				source[start - 1:start] != b"{" or source[end:end + 1] != b"}" or
				f"scope [{start}, {end})".encode() not in text):
			# Text and JSON share source byte coordinates.
			sys.exit(f"wrong local location: {row}, {text}")
	left, right = rows[-2:]
	if (any(row["scope_range"] != body for row in rows[:-2]) or
			left["scope_range"][1] >= right["scope_range"][0] or
			"~tmp: %Local = %known" not in selected(source, left, "scope_range") or
			"~tmp: %Local = null" not in selected(source, right, "scope_range") or
			text.count(b"local mutable ~tmp:") != 2 or b"%native" in text):
		# A shadowed alias changes only its own arm's resolved object type.
		sys.exit(f"lost sibling scope or inferred raw SSA: {text}")
	shallow = inspect_json(root)["declarations"][-1]
	if "locals" in shallow or any("scope_range" in p for p in shallow["parameters"]):
		# Definition-only fields must not change the ordinary interface schema.
		sys.exit(f"unexpected shallow observations: {shallow}")

	root.write_bytes(source.replace(b"~tmp: %Local = %known", b"~x: %Local = %known"))
	failed = symbol_json(env, root, "@sample", 1)
	if "symbol" in failed or failed["diagnostics"][0]["code"] != "duplicate_binding":
		# A live outer mutable binding cannot be redeclared or publish partial facts.
		sys.exit(f"lost active binding diagnostic: {failed}")

	choice = symbol_item(env, "tests/native/result_bindings.xlls", "@choose")
	if ([(r["name"], r["type"], r["inferred"]) for r in choice["locals"]] != [("~item", "T", True)] * 2 or
			any(r["name_range"][1] >= r["scope_range"][0] for r in choice["locals"])):
		# A conditional payload exists only on the success edge.
		sys.exit(f"wrong condition scope: {choice}")


def inspect_symbol_calls(env, root):
	"""Check call decisions in source order without admitting address operands."""
	(root.parent / "api.ll").write_text("declare void @physical(i32)\n&export @physical as @go\n")
	root.write_bytes(fixture("calls"))

	def calls(path, name):
		"""Navigate every operand and available target back to its own source."""
		doc, text = symbol_views(env, path, name)
		rows = doc["symbol"]["calls"]
		sites = [row["range"][0] for row in rows]
		if sites != sorted(set(sites)):
			# Nested resolution and multiple cleanup exits cannot reorder or duplicate sites.
			sys.exit(f"wrong outgoing call order: {rows}")
		for row in rows:
			# The operand spelling is independent of its provider declaration.
			if selected(path.read_bytes(), row) != row["spelling"] or row["spelling"].encode() not in text:
				# Receiver ranges cover only the operation token.
				sys.exit(f"wrong outgoing call site: {row}, {text}")
			if "target" in row:
				# Inline signatures stop before the callee body.
				target = row["target"]
				data = Path(doc["sources"][target["source"]]).read_bytes()
				if (selected(data, target, "name_range") != target["name"] or "calls" in target or "locals" in target or
						any("scope_range" in p for p in target["parameters"]) or target["name"].encode() not in text):
					# A callee parameter cannot inherit the caller's scope.
					sys.exit(f"wrong outgoing target: {target}, {text}")
		return rows

	rows = calls(root, "@sample")
	if [(r["spelling"], r["kind"], r.get("target", {}).get("name")) for r in rows] != [
			("@later", "direct", "@later"), ("@go", "direct", "@physical"), ("@same", "direct", "@same"),
			("read", "receiver", "@cell.read"), ("@sink", "native", "@sink"), ("%fp", "indirect", None),
			("@unknown", "native", None), ("api::@go", "native", "@physical"), ('@"later"', "native", "@later")]:
		# The address passed to sink is not itself a call.
		sys.exit(f"wrong outgoing decisions: {rows}")
	if ([r["deferred"] for r in rows] != [True] + [False] * 8 or rows[1]["target"] != rows[7]["target"] or
			rows[2]["target"]["parameters"][0]["name"] != "%a" or rows[3]["target"]["return"]["spelling"] != "i32"):
		# The two aliases share one provider, while the defer is registered once.
		sys.exit(f"wrong call context: {rows}")
	root.write_bytes(fixture("native_calls"))
	rows = calls(root, "@sample")
	if ([(r["spelling"], r["kind"]) for r in rows] != [("@make", "native"), ("%fp", "indirect")] or
			rows[0]["target"]["return"]["name"] != "%R" or "target" in rows[1]):
		# The calling convention precedes a named return type and function type group.
		sys.exit(f"named return type mistaken for a callee: {rows}")
	rows = calls(Path("tests/native/traits.xlls"), "@probe")
	if ([(r["spelling"], r["target"]["trait"]) for r in rows if r["kind"] == "trait"] !=
			[("equal", "%Key"), ("read", "%Key"), ("destroy", "%Destroy")] or
			rows[1]["target"]["outcome"] != "fallible" or rows[0]["target"]["parameters"][0]["mode"] != "&const"):
		# Contract signatures survive the worker's temporary Self substitution.
		sys.exit(f"wrong trait targets: {rows}")
	rows = calls(Path("tests/native/nested_propagation.xlls"), "@nested")
	if [(r["spelling"], r["use"]) for r in rows] != [
			("@check", "guard"), ("@number", "propagate"), ("@identity", "condition"),
			("@identity", "propagate"), ("@number", "propagate"), ("@sum", "ordinary"),
			("@identity", "propagate"), ("@number", "propagate")]:
		# Each nested status consumer belongs to its own source expression.
		sys.exit(f"wrong nested propagation: {rows}")


def inspect_symbol_operations(env, root):
	"""Check canonical receiver association independently of body expansion."""
	buffer = symbol_item(env, "src/lib/buffer.xlls", "%Buffer")
	if [op["operation"] for op in buffer["operations"]] != ["view", "append_byte", "append", "append_decimal", "destroy"] or buffer["helpers"]:
		# A conventional destructor needs no registration.
		sys.exit(f"unexpected buffer operations: {buffer}")

	root.write_bytes(fixture("operations"))
	alias = symbol_item(env, root, "%Alias")
	owner = symbol_item(env, root, '%"Pkg.Box"')
	ops = alias["operations"]
	helpers = alias["helpers"]
	if alias["canonical"] != owner["name"] or alias["name"] != "%Alias" or ops != owner["operations"] or helpers != owner["helpers"]:
		# Only the authored identity changes across an alias.
		sys.exit(f"lost alias association: {alias}")
	if [op["name"] for op in ops] != ['@"pkg.box.Read"', "@pkg.box.set", "@release", "@pkg.box.get", "@pkg.box.test"]:
		# Exclude unrelated functions even when their first parameter matches.
		sys.exit(f"unexpected receiver order: {ops}")
	if [op["operation"] for op in helpers] != ["destroy", "make", "other", "borrow"] or ops[2]["operation"] != ops[2]["builtin"] or ops[2]["builtin"] != "destroy":
		# Registered destruction wins over the conventional operation.
		sys.exit(f"incorrect operation precedence: {alias}")
	if ops[0]["parameters"][0]["mode"] != "&const" or ops[0]["linkage"] != "external" or ops[3]["generics"][0]["name"] != ops[3]["return"]["spelling"]:
		# Reuse authored parameter and return descriptors.
		sys.exit(f"incomplete inline signature: {ops}")
	data = root.read_bytes()
	# Navigate each signature and reject recursive expansion of the broken body.
	for row in ops + helpers:
		if row["source"] != 0 or selected(data, row, "name_range") != row["name"] or {"calls", "locals"} & row.keys():
			# Nested signatures have no caller or worker scope.
			sys.exit(f"unexpected associated signature: {row}")
	text = symbol_text(env, root, "%Alias")
	if b"operation destroy -> " not in text or b"helper make -> " not in text or text.count(b"@release") != 1 or b"@unrelated" in text:
		# Both renderers use the same inventory.
		sys.exit(f"unexpected associated text: {text}")

	header = """&generic T
%Box = &struct { value: ptr(T) }
&generic T
%View = &alias %Box(T)
%Int = &alias %Box(i32)
"""
	generic = "&generic T\n&builtin destroy\ndeclare void @drop(&ref %Box(T))\n"
	special = "&builtin destroy\ndeclare void @drop(&ref %Box(i32))\n"
	conventional = "declare void @box.destroy(&ref %Box({}))\n"
	# Check coverage in both directions. Partial overlap leaves a fallback.
	for role, fallback, covered in (
			(generic, "&generic T\n" + conventional.format("T"), True),
			(special, conventional.format("i32"), True),
			(special, conventional.format("i64"), False),
			(special, "&generic T\n" + conventional.format("T"), False)):
		root.write_text(header + role + fallback + "declare void @box.read(%Box(i32))\n")
		# Open headers and aliases retain signatures for applicable specializations.
		for name in ("%Box", "%View", "%Int"):
			symbol = symbol_item(env, root, name)
			shadowed = covered or name == "%Int"
			expected = ["@drop", "@box.read"] if shadowed else ["@drop", "@box.destroy", "@box.read"]
			if ([row["name"] for row in symbol["operations"]] != expected or
					[row["name"] for row in symbol["helpers"]] != (["@box.destroy"] if shadowed else [])):
				# A registration must cover the entire queried receiver or fallback.
				sys.exit(f"wrong generic destruction precedence for {name}: {symbol}")

	(root.parent / "type.xlls").write_text("%Box = &struct { n: i32 }\n")
	include = '&include "type.xlls"\n'
	(root.parent / "raw.xlls").write_text(include + "declare i32 @box.read(ptr)\n")
	(root.parent / "typed.xlls").write_text(include + "declare i32 @box.read(ptr(%Box))\n")
	imports = '&import "raw.xlls" as a\n&import "typed.xlls" as b\n'
	# Activation may coalesce the LLVM declaration but never its source views.
	for body in ("", "define i32 @run(ptr(%Box) %p) {\n %v = a::@box.read(%p)\n &ret b::@box.read(%p)\n}\n"):
		root.write_text(include + imports + body)
		symbol = symbol_item(env, root, "%Box")
		if ([row["source"] for row in symbol["operations"]] != [3] or
				[row["source"] for row in symbol["helpers"]] != [2]):
			# Preserve the typed operation even when the opaque view emits first.
			sys.exit(f"lost provider contracts: {symbol}")

	# Compare the inspected candidate to an actual receiver in the same root.
	for name, reason in (("%Box", "inaccessible"), ("a::%Box", "other_candidate"), ("b::%Box", "namespace")):
		root.write_text(include + imports + f"define i32 @run(ptr({name}) %p) {{ &ret %p.read() }}\n")
		op, = symbol_item(env, root, name)["operations"]
		if op["reason"] != reason or op["eligible"] != (reason == "namespace"):
			# A physical symbol visible through one provider grants no other view.
			sys.exit(f"wrong root eligibility for {name}: {op}")
		if op["eligible"]:
			# The selected provider must supply the actual call contract.
			call, = symbol_item(env, root, "@run")["calls"]
			if call["target"]["source"] != op["source"] or call["target"]["range"] != op["range"]:
				# Provider IDs are stable across focused inspections.
				sys.exit(f"wrong provider: {op}, {call}")
		else:
			# Failed lookup must not silently activate the typed alternative.
			failed = subprocess.run([driver, "inspect", root, "--symbol", "@run", "--json"], env=env, capture_output=True, timeout=15)
			if not failed.returncode or not json.loads(failed.stdout)["diagnostics"]:
				# The real call should diagnose a missing import or invalid receiver.
				sys.exit(f"unexpected receiver success for {name}: {failed}")

	# A source alias can inherit a producer or use a root selection.
	for directives, target, reason in ((imports, "b::%Box", "namespace"), ('&import "typed.xlls" { @box.read }\n', "%Box", "selective")):
		root.write_text(include + directives + f"%Alias = &alias {target}\ndefine i32 @run(ptr(%Alias) %p) {{ &ret %p.read() }}\n")
		op, = symbol_item(env, root, "%Alias")["operations"]
		call, = symbol_item(env, root, "@run")["calls"]
		if not op["eligible"] or op["reason"] != reason or op["source"] != call["target"]["source"]:
			# Checking an alias must not erase the actual operation's provider.
			sys.exit(f"unexpected alias eligibility: {op}, {call}")

	(root.parent / "pointer.xlls").write_text(include + "%P = &alias ptr(%Box)\ndeclare i32 @box.get(ptr(%Box))\n")
	# The namespace can attach to the pointer alias or its pointee.
	for target in ("ns::%P", "ptr(ns::%Box)"):
		root.write_text(f'&import "pointer.xlls" as ns\n%Local = &alias {target}\ndefine i32 @run(%Local %p) {{ &ret %p.get() }}\n')
		op, = symbol_item(env, root, "%Local")["operations"]
		call, = symbol_item(env, root, "@run")["calls"]
		if (not op["eligible"] or op["reason"] != "namespace" or op["source"] != call["target"]["source"] or
				op["range"] != call["target"]["range"]):
			# Resolving the owner must preserve the original pointer provenance.
			sys.exit(f"lost pointer alias provider for {target}: {op}, {call}")

	root.write_text(header + generic + conventional.format("i32") + """&generic T, U
declare T @box.map(&const %Box(T), ptr(T), U)
declare void @"box.quoted"(%Int)
define void @run(&ref %Int ~x) {
	~x.destroy()
	&ret
}
""")
	symbol = symbol_item(env, root, "%Int")
	drop, mapping, quoted = symbol["operations"]
	call, = symbol_item(env, root, "@run")["calls"]
	if (drop["reason"] != "builtin" or not drop["eligible"] or drop["name"] != call["target"]["name"] or
			symbol["helpers"][0]["eligible"] or quoted["eligible"] or quoted["reason"] != "ineligible_call"):
		# A role wins before name lookup. Quoted local functions require native syntax.
		sys.exit(f"wrong builtin or shorthand eligibility: {symbol}")
	if (mapping["reason"] != "ordinary" or not mapping["eligible"] or mapping["return"]["spelling"] != "T" or
			mapping["specialized"] != {"return": "i32", "parameters": ["%Box(i32)", "ptr(i32)", "U"]}):
		# Project known receiver arguments without inventing evidence for U.
		sys.exit(f"wrong generic projection: {mapping}")
	text = symbol_text(env, root, "%Int")
	if b"eligible builtin" not in text or b"specialized (%Box(i32), ptr(i32), U) -> i32" not in text:
		# Human-readable reports retain the same partially bound signature.
		sys.exit(f"missing specialization: {text}")

def inspect_symbol_cleanup(env, root):
	"""Check existing cleanup sites without executing a single path."""
	def exits(log):
		"""Read ordered action references independently of transition events."""
		return [(event["kind"], [step["action"] for step in event["steps"]]) for event in log["events"] if "steps" in event]

	pilot = Path("src/module/edits.xlls")
	item = symbol_item(env, pilot, "@edits.incoming")
	log = item["cleanup"]
	action, = log["actions"]
	if (action["id"] != 1 or action["kind"] != "defer" or action["filter"] != "always" or action["target"] != "@buffer.destroy" or
			selected(pilot.read_bytes(), action) != "&defer @buffer.destroy(~name)" or action["scope_range"] != item["locals"][0]["scope_range"] or
			exits(log) != [("try_failure", [1]), ("return", [1])] or sum(call["deferred"] for call in item["calls"]) != 1):
		# Two static paths share one registration and one outgoing signature.
		sys.exit(f"unexpected R7 cleanup: {log}")
	text = symbol_text(env, pilot, "@edits.incoming")
	if text.count(b"cleanup #1 defer @buffer.destroy") != 1 or text.count(b"-> #1 direct") != 2:
		# Replaying the saved call never duplicates its action.
		sys.exit(f"unexpected R7 cleanup text: {text}")

	# A nested rejection and two return outcomes share the same four registrations.
	boolean = Path("tests/native/boolean_defer.xlls")
	item = symbol_item(env, boolean, "@dynamic")
	log = item["cleanup"]
	events = log["events"]
	if ([a.get("filter") for a in log["actions"]] != ["always", "success", None, "failure"] or
			sum(call["deferred"] for call in item["calls"]) != 3 or
			selected(boolean.read_bytes(), log["actions"][1]) != "&defer(success) @record(2)" or
			exits(log) != [("try_failure", [4, 3, 1]), ("return", [3, 2, 1]), ("return", [4, 3, 1])] or
			[e["outcome"] for e in events] != ["failure", "success", "failure"] or
			events[0]["range"] == events[1]["range"] or events[1]["range"] != events[2]["range"]):
		# Distinguish alternatives by outcome while retaining the authored return range.
		sys.exit(f"unexpected boolean cleanup: {log}")
	text = symbol_text(env, boolean, "@dynamic")
	if (text.count(b"cleanup #") != 4 or b"defer @record filter failure" not in text or
			b"static return outcome success -> #3 available" not in text or
			b"static return outcome failure -> #4 direct" not in text):
		# Text and JSON expose the same alternatives and registration identities.
		sys.exit(f"unexpected boolean cleanup text: {text}")
	log = symbol_item(env, Path("tests/fixtures/bootstrap/conditional_defer.xlls"), "@literal")["cleanup"]
	if exits(log) != [("return", []), ("return", [1])] or [e["outcome"] for e in log["events"]] != ["success", "failure"]:
		# Keep the empty success path visible even when only failure has a call.
		sys.exit(f"unexpected skipped cleanup: {log}")
	for path, name, outcomes in (
		(boolean, "@ordinary", ["either"]),
		(boolean, "@literal", ["failure", "success", "failure"]),
		(Path("tests/native/conditional_defer.xlls"), "@mixed", ["failure", "success"]),
		(Path("tests/native/conditional_defer.xlls"), "@maybe", ["failure", "success"]),
	):
		# Literal returns are direct and successful false payloads still select success.
		log = symbol_item(env, path, name)["cleanup"]
		if [e["outcome"] for e in log["events"] if "steps" in e] != outcomes:
			# A shared dynamic exit must never imply guaranteed success.
			sys.exit(f"unexpected outcomes for {name}: {log}")

	defer = Path("tests/native/defer.xlls")
	log = symbol_item(env, defer, "@iterations")["cleanup"]
	if (any(e["outcome"] != "success" for e in log["events"]) or
			exits(log) != [("continue", [3, 2]), ("break", [4, 2]), ("fallthrough", [2]), ("return", [1])] or
			selected(defer.read_bytes(), log["events"][2]) != "}" or len({tuple(row["scope_range"]) for row in log["actions"]}) != 4):
		# Inner transfers replay only the suffix above the loop mark.
		sys.exit(f"wrong iteration suffix: {log}")
	log = symbol_item(env, defer, "@capture")["cleanup"]
	if [row["target"] for row in log["actions"]] != ["@record", "@record", '@"finish cell"']:
		# Neither a nested argument nor a receiver spelling replaces the actual target.
		sys.exit(f"wrong deferred targets: {log}")

	owners = Path("tests/native/owner_parameters.xlls")
	log = symbol_item(env, owners, "@prepare")["cleanup"]
	first, second = log["actions"]
	events = log["events"]
	if ("outcome" in events[0] or not first["live_flag"].startswith("%") or "live_flag" in second or
			[row["kind"] for row in events] != ["reserve_own", "try_failure", "transfer_entry", "try_failure", "return"] or
			events[1]["range"] == events[3]["range"] or events[1]["steps"][-1]["state"] != "available" or
			events[3]["steps"][-1]["state"] != "moved" or exits(log)[0][1] != [2, 1]):
		# A later argument can fail before the caller releases the resource.
		sys.exit(f"wrong argument cleanup: {log}")
	log = symbol_item(env, owners, "@pair")["cleanup"]
	if (any(row["kind"] != "provisional" or "live_flag" in row for row in log["actions"][:2]) or
			exits(log) != [("try_failure", []), ("return", [4, 3])]):
		# The callee cannot destroy a provisional snapshot on rejection.
		sys.exit(f"wrong provisional cleanup: {log}")
	first = symbol_item(env, owners, "@generic")["cleanup"]["actions"][0]
	if first["target"] != "%Destroy" or first["slot"] != 0:
		# Generic dispatch retains the declaring contract and method index.
		sys.exit(f"missing cleanup witness: {first}")

	root.write_bytes(fixture("cleanup"))
	log = symbol_item(env, root, "@test")["cleanup"]
	if ([row["kind"] for row in log["events"]] != ["reserve_take", "accept_success", "join_possibly_moved", "return"] or
			log["events"][-1]["steps"] != [{"action": 1, "state": "possibly_moved"}] or "live_flag" not in log["actions"][0]):
		# Static cleanup preserves the runtime test on a mixed ownership join.
		sys.exit(f"lost conditional transfer: {log}")


def native_inspect_symbol():
	"""Select one authored symbol without LLVM or external activation."""
	env = {**os.environ, "PATH": str(build / "no-tools"), "LLVM_BIN": str(build / "no-tools")}
	with tempfile.TemporaryDirectory(dir=build) as directory:
		base = Path(directory).resolve()
		root = base / "root.xlls"
		api = base / "api.ll"
		api.write_text('declare i32 @physical(i32)\n&export @physical as @go\n')
		leaf = base / "leaf.xlls"
		leaf.write_bytes(fixture("provider"))
		root.write_text('&import "api.ll" as api\n&import "api.ll" { @go }\n&import "leaf.xlls" as ns\n')

		def symbol(name, expected, fragment):
			"""Check both renderings and navigate the original name even through aliases."""
			doc, text = symbol_views(env, root, name)
			if set(doc) != {"success", "diagnostics", "sources", "symbol"} or fragment not in text or b"edge " in text:
				# Focused output should never include the graph or unrelated declarations.
				sys.exit(f"unexpected symbol report for {name}: {doc}, {text}")
			item = doc["symbol"]
			path = Path(doc["sources"][item["source"]])
			if (item["kind"] != expected or selected(path.read_bytes(), item, "name_range") != item["name"] or
					not text.startswith(os.fsencode(path) + b":")):
				# Navigation must name the authored interface, even in a provider.
				sys.exit(f"wrong symbol location for {name}: {item}, {text}")
			return item

		external = symbol("api::@go", "function", b"declare external @physical -> i32")
		if (external["definition"] or "body_range" in external or "locals" in external or
				"scope_range" in external["parameters"][0] or external["parameters"][0]["type"]["spelling"] != "i32" or
				any(symbol(name, "function", b"@physical") != external for name in ("@go", "@physical", 'api::@"go"'))):
			# Querying a dormant external never needs an active LLVM owner.
			sys.exit(f"wrong external identity: {external}")
		helper = symbol("@hello.world", "function", b'define private @"hello.world"')
		if not helper["definition"] or "body_range" not in helper or symbol('@"hello.world"', "function", b"private") != helper:
			# Both spellings must select the same authored definition.
			sys.exit(f"wrong quoted helper: {helper}")
		symbol("@store", "global", b"internal global @store")
		symbol("%Native", "type", b"%Native = type opaque")
		symbol('ns::%"Node"', "type", b"field n: i32")
		alias = symbol("ns::%Outer", "alias", b"%Outer = &alias %Wrap(%Alias)\n  canonical ptr(%Box(%Node))")
		if alias["canonical"] != "ptr(%Box(%Node))" or alias["target"]["arguments"][0]["name"] != "%Alias":
			# The written argument retains its own identity alongside the expanded type.
			sys.exit(f"wrong nested alias: {alias}")
		symbol("&Status.Success", "constant", b"&const Status.Success = 7")
		owner = symbol("ns::&Status", "enum", b"&enum Status")
		member = symbol("&Status::One", "enum_member", b"&Status::One = 1")
		if (member != symbol("ns::&Status::One", "enum_member", b"&Status::One = 1") or
				member["owner_range"] != owner["name_range"] or member["range"] != owner["members"][1]["range"] or
				member["value"] != "1" or "members" in member):
			# Siblings belong to an owner query only.
			sys.exit(f"wrong member report: {member}")
		root.write_text(root.read_text() + 'declare void @many()\ndeclare void @many()\n')
		for name in ("@many", "@absent", "ns::&Secret", "&Status.One", "other::%Node", ""):
			# Error envelopes never include partial source inventories or symbols.
			args = [driver, "inspect", root, "--symbol", name]
			doc = symbol_json(env, root, name, 1)
			text = subprocess.run(args, env=env, capture_output=True, timeout=15)
			code = "ambiguous_reference_target" if name == "@many" else "unknown_reference_target"
			if (set(doc) != {"success", "diagnostics"} or doc["diagnostics"][0]["code"] != code or
					text.returncode != 1 or text.stdout or code.encode() not in text.stderr):
				# Text and JSON must agree even when the target has no source site.
				sys.exit(f"wrong symbol error for {name}: {doc}, {text}")

		inspect_selected_definition(env, root)
		inspect_symbol_locals(env, root)
		inspect_symbol_calls(env, root)
		inspect_symbol_operations(env, root)
		inspect_symbol_cleanup(env, root)
