# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Resolve declarative cases without starting processes or writing work files."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re

from .documents import Document, ROWS, resolve_document
from .fixture_io import CaseIO, FILE_FIELDS, STREAMS, relative, resolve_io
from .ir import ROWS as IR_ROWS, literals
from .ranges import Sources


SNIPPET_NAME = "source.xlls"
COMMANDS = ("driver", "inspect", "check", "expand", "build")


@dataclass(frozen=True)
class Profile:
	"""One case with a real source path, private snippet bytes or a raw CLI vector."""

	name: str
	line: int
	source: Path | bytes | None
	command: str
	args: tuple
	exit: int | None
	optimized: int | None
	error: tuple
	io: CaseIO
	document: Document | None
	bindings: bool = False
	ir: tuple = ()
	stderr_error: str | None = None

	@property
	def staged_snippet(self):
		"""Put generated driver inputs beside any files they may include or embed."""
		return isinstance(self.source, bytes) and self.command != "program" and bool(self.io.initial)

	@property
	def stdout(self):
		"""Only JSON assertions on stdout replace its ordinary byte comparison."""
		if self.document and self.document.path is None:
			# The generated rejection report still requires silent stdout.
			return b"" if self.error else None
		return self.io.stdout or b""


def snippets(path):
	"""Split only named header lines, preserving CRLF and non-text source bytes."""
	parts = re.split(rb"(?m)^; case ([^\r\n]*)\r?\n", path.read_bytes())
	header = re.split(rb"(?m)^; template\r?\n", parts[0])
	result = {}
	for title, data in zip(parts[1::2], parts[2::2]):
		# The separator captures the name while leaving each body untouched.
		match = re.fullmatch(rb"(module|statement) ([a-zA-Z0-9_][a-zA-Z0-9_.-]*)", title)
		if not match or not data.strip():
			# Never materialize an empty or anonymous source.
			raise ValueError(f"{path}: invalid snippet {title!r}")
		name = match[2].decode("ascii")
		if name in result:
			# A second definition would silently shadow the earlier source.
			raise ValueError(f"{path}: duplicate snippet {name}")
		if match[1] == b"statement":
			# Only statements need a template. Modules keep their complete bodies.
			template = re.split(rb"(?m)^  ; body\r?\n", header[-1])
			if len(header) != 2 or len(template) != 2:
				# A statement must be inserted exactly once.
				raise ValueError(f"{path}: expected one template with one body marker")
			data = template[0] + data + template[1]
		result[name] = data
	return result


def _source(folder, name, explicit, blocks):
	"""Resolve actual sources in place so their relative includes remain intact."""
	if explicit is not None:
		# Explicit paths must stay inside the fixture, including through symlinks.
		path = folder / relative(explicit)
	elif (folder / "main.xlls").is_file():
		# Other files in a shared fixture are helpers unless selected explicitly.
		path = folder / "main.xlls"
	else:
		# Without a shared main the member name identifies the source.
		path = folder / f"{name}.xlls"
		if name in blocks:
			# A file and a block have equal precedence.
			if path.is_file():
				# Require an explicit choice when both exist.
				raise ValueError(f"ambiguous file and snippet for {name}")
			return blocks[name]
	if not path.is_file() or not path.resolve().is_relative_to(folder.resolve()):
		# Follow links for containment only, keeping the compiler path stable.
		raise ValueError(f"missing or unsafe source {path}")
	return path


def _arguments(fields, folder):
	"""Decode a JSON vector after TSV splitting, without shell expansion."""
	if not fields:
		# An omitted vector passes no extra arguments.
		return ()
	args = json.loads(fields[0])
	if not isinstance(args, list) or any(type(arg) is not str or "\0" in arg for arg in args):
		# Every entry must map to exactly one process argument.
		raise ValueError("expected an array of strings without NUL")
	result = []
	for arg in args:
		# Reject lone JSON surrogate escapes before crossing the process boundary.
		arg.encode("utf-8")
		if arg.startswith("{fixtures}/"):
			# Preserve directory arguments and all bytes following the leading prefix.
			suffix = arg.removeprefix("{fixtures}/")
			if suffix:
				# The expanded argument may name a child, including a contained link.
				path = folder / relative(suffix.removesuffix("/"))
				if not path.resolve().is_relative_to(folder.resolve()):
					# Reject a link into an unrelated directory.
					raise ValueError(f"unsafe fixture argument {arg!r}")
			arg = str(folder) + "/" + suffix
		result.append(arg)
	return tuple(result)


def _exit(fields):
	"""Process exits are decimal bytes. Negative values represent signals."""
	if not fields:
		# An omitted mode differs from an explicit zero exit.
		return None
	if not re.fullmatch(r"[0-9]{1,3}", fields[0]) or int(fields[0]) > 255:
		# Do not silently truncate the requested process status.
		raise ValueError(f"invalid exit {fields[0]!r}")
	return int(fields[0])


def _profile(folder, name, line, props, blocks, sources):
	"""Check profile compatibility and meaningful expectations before preparation."""
	commands = [key for key in COMMANDS if key in props]
	if len(commands) > 1:
		# A case owns one invocation, never a sequence of commands.
		raise ValueError("multiple driver profiles")
	if "stderr-error" in props:
		# Plain expansion has no flags, report, stream override or alternate status.
		code, = props["stderr-error"]
		if not re.fullmatch(r"[a-z][a-z0-9_]*", code) or props.keys() - {"stderr-error", "source"}:
			raise ValueError("stderr-error requires a standalone error code")
		io = resolve_io(folder, name, props)
		external = folder / f"{name}.json"
		if (io.stdin or io.stdout is not None or io.stderr is not None or io.final
				or external.exists() or external.is_symlink()):
			# External expectations must not silently change the rejection contract.
			raise ValueError("stderr-error controls both streams and accepts no report")
		source = _source(folder, name, props.get("source", (None,))[0], blocks)
		if isinstance(source, bytes):
			# The plain rejection tables used one final line ending as a case separator.
			source = source.removesuffix(b"\r\n" if source.endswith(b"\r\n") else b"\n")
		return Profile(name, line, source, "expand", (), 1, None, (), io, None, stderr_error=code)

	error = props.get("error", ())
	command = commands[0] if commands else ("expand" if error else "program")
	ir = tuple(sorted(literals(props), key=lambda row: row.line))
	if ir and command != "program":
		# Only a program owns a complete, successful module expansion.
		raise ValueError("IR assertions require a program")
	machine = command in ("inspect", "check")
	status = _exit(props.get("exit"))
	optimized = _exit(props.get("exit-o2"))
	if command != "program" and ("args" in props or optimized is not None):
		# Driver rows own their argv and have no second execution mode.
		raise ValueError("args and exit-o2 require a program")
	if command == "driver" and "bindings" in props:
		# Raw vectors must specify all registration flags themselves.
		raise ValueError("raw driver cannot use bindings")
	if command == "driver" and ("source" in props or error):
		# The raw vector cannot acquire implicit source or report arguments.
		raise ValueError("raw driver cannot use source or error presets")
	args = _arguments(props.get("args" if command == "program" else command), folder)
	if machine and "--json" in args:
		# Keep the format switch in its required final position.
		raise ValueError("machine presets append --json automatically")
	if error:
		# A shorthand rejection requires a single primary and its own report.
		if not re.fullmatch(r"[a-z][a-z0-9_]*", error[0]) or (len(error) == 2 and not error[1]):
			# An omitted selection still checks a nonempty primary range.
			raise ValueError("invalid error code or selection")
		if status not in (None, 1) or "--report" in args:
			# Only the runner may choose the rejection report path.
			raise ValueError("error requires exit 1 and controls its report")
		status = 1
	path = relative(props["document"][0]) if "document" in props else None
	io = resolve_io(folder, name, props, document=path)
	document = resolve_document(folder, name, props, io, path, sources)
	if status is None and optimized is None:
		# Runtime expectations imply an ordinary successful execution.
		if io.stdout is not None or io.stderr is not None or io.final or document:
			# Only runtime outputs imply execution, even alongside IR assertions.
			status = 0
		elif not ir:
			# Inputs alone do not describe an observable result.
			raise ValueError("case has no expectation")
		elif "args" in props or "stdin" in props or (folder / f"{name}.stdin").exists() or io.initial:
			# Reject inputs that would silently go unused in an assembly-only case.
			raise ValueError("runtime inputs require an execution mode")
	if (machine or error) and io.stdout is not None:
		# The command already owns JSON framing or stdout silence.
		raise ValueError("diagnostic output cannot have a raw stdout expectation")
	if (machine or error) and io.stderr is not None:
		# Machine silence and human diagnostic checks cannot be overridden.
		raise ValueError("diagnostic streams are controlled by the command")
	source = None
	if command != "driver":
		# Only a raw command can omit its source.
		source = _source(folder, name, props.get("source", (None,))[0], blocks)
	profile = Profile(name, line, source, command, args, status, optimized, error, io, document, "bindings" in props, ir)
	if profile.staged_snippet:
		# Reserve the root filename and its descendants even on case-insensitive hosts.
		for path, *_ in (*io.initial, *io.final):
			if path.parts[0].casefold() == SNIPPET_NAME:
				raise ValueError(f"{path} conflicts with generated {SNIPPET_NAME}")
	return profile


def profiles(manifest, requested):
	"""Group property rows in first-seen order and resolve the selected cases."""
	folder = manifest.folder
	sources = Sources(folder)
	table = folder / "cases.tsv"
	values = {}
	for line, name, *fields in manifest.rows:
		# Keep the first line for replay even when later rows add properties.
		_, props = values.setdefault(name, (line, {}))
		if not fields:
			# The discovery pass already checks duplicate standalone declarations.
			continue
		key, *args = fields
		if key in ROWS or key in IR_ROWS:
			# Repeated assertions retain their original table lines.
			props.setdefault(key, []).append((line, tuple(args)))
			continue
		if key in FILE_FIELDS and len(args) == FILE_FIELDS[key]:
			# Repeated rows can name distinct paths. Check collisions after loading the tree.
			props.setdefault(key, []).append(tuple(args))
			continue
		if key in props:
			# Do not let later rows overwrite earlier assertions.
			raise ValueError(f"{table}:{line}: duplicate {key} for {name}")
		if key in COMMANDS:
			# Only the optional JSON argument vector may follow a command.
			valid = len(args) <= 1
		elif key == "bindings":
			# Presence alone selects the configured project directory.
			valid = not args
		elif key == "error":
			# The primary code may be followed by the expected selected text.
			valid = len(args) in (1, 2)
		else:
			# Scalar properties require exactly one TSV value.
			valid = key in ("args", "exit", "exit-o2", "source", "document", "stderr-error", *STREAMS) and len(args) == 1
		if not valid:
			# Reject surplus fields before any JSON decoding.
			raise ValueError(f"{table}:{line}: unknown or malformed property {key!r}")
		props[key] = tuple(args)
	path = folder / "cases.xlls"
	blocks = snippets(path) if path.is_file() else {}
	for suffix in (".stdin", ".stdout", ".stderr", ".files", ".json"):
		# A renamed case must not strand its expected output.
		for output in folder.glob("*" + suffix):
			# External files never register cases on their own.
			if output.name.removesuffix(suffix) not in values:
				# Check ownership against the full table before filtering.
				raise ValueError(f"{output}: orphaned expectation")
	for name, (line, props) in values.items():
		# Dictionary insertion order is the manifest execution order.
		if requested and f"{manifest.name}/{name}" not in requested:
			# Do not load sources for unrelated members.
			continue
		try:
			yield _profile(folder, name, line, props, blocks, sources)
		except (OSError, ValueError) as exc:
			# Include the original table position even for a generated source.
			raise ValueError(f"{table}:{line}: {name}: {exc}") from exc
