# Copyright (c) 2026 xllc contributors
# SPDX-License-Identifier: MIT OR Apache-2.0

"""Run cases.tsv command sequences in isolated directories. Standard library only."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time


@dataclass
class Step:
    line: int
    argv: list
    options: dict = field(default_factory=dict)
    env: dict = field(default_factory=dict)
    checks: list = field(default_factory=list)


@dataclass
class Case:
    name: str
    path: Path
    steps: list = field(default_factory=list)


def positive(text):
    """Reject unbounded or empty worker pools and deadlines."""
    number = int(text)
    if number < 1:
        raise ValueError("expected a positive integer")
    return number


def unique(pairs):
    """Reject ambiguous objects before a later key can hide a failure."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def nonfinite(token):
    """Reject the nonstandard numeric constants accepted by Python."""
    raise ValueError(f"invalid JSON number {token}")


def decode(text):
    """Apply the same JSON rules to manifests and observed bytes."""
    return json.loads(text, object_pairs_hook=unique, parse_constant=nonfinite)


def string(text):
    """Decode an inline UTF-8 string without stripping significant spaces."""
    value = decode(text)
    if not isinstance(value, str):
        raise ValueError("expected a JSON string")
    return value


def expand(text, variables):
    """Substitute caller-supplied names once, without interpreting shell syntax."""
    return re.sub(r"{([A-Za-z_]\w*)}", lambda m: variables[m[1]], text)


def row(case, line, action, args, variables):
    """Validate a row before any command in the suite starts."""
    if action == "run":
        # Passing argv directly keeps empty arguments and spaces intact.
        raw, = args
        argv = decode(raw)
        if not isinstance(argv, list) or not argv or not argv[0] or not all(isinstance(s, str) for s in argv):
            raise ValueError("run expects a nonempty JSON string array")
        case.steps.append(Step(line, [expand(s, variables) for s in argv]))
        return
    if not case.steps:
        raise ValueError("start the case with run")
    step = case.steps[-1]
    if action in ("exit", "stdin", "stdin-file", "timeout"):
        # A step has at most one input, status and deadline.
        raw, = args
        if action in step.options or (action.startswith("stdin") and step.options.keys() & {"stdin", "stdin-file"}):
            raise ValueError(f"duplicate {action}")
        convert = {"exit": int, "stdin": string, "stdin-file": lambda s: expand(s, variables), "timeout": positive}
        step.options[action] = convert[action](raw)
    elif action == "env":
        key, raw = args
        if not key or "=" in key or key in step.env:
            raise ValueError(f"invalid or repeated environment name {key!r}")
        step.env[key] = expand(string(raw), variables)
    elif action in ("exists", "missing"):
        path, = args
        step.checks.append((line, action, expand(path, variables), None))
    elif action == "same":
        left, right = args
        step.checks.append((line, action, expand(left, variables), expand(right, variables)))
    elif action in ("eq", "contains", "absent"):
        name, raw = args
        value = string(raw).encode()
        if not value and action != "eq":
            raise ValueError("empty search string")
        step.checks.append((line, action, expand(name, variables), value))
    elif action == "count":
        name, count, raw = args
        value = string(raw).encode()
        if not value or int(count) < 0:
            raise ValueError("count needs a nonnegative number and a nonempty string")
        step.checks.append((line, action, expand(name, variables), (int(count), value)))
    elif action == "json":
        name, pointer, raw = args
        if pointer and (not pointer.startswith("/") or re.search(r"~(?![01])", pointer)):
            raise ValueError(f"invalid JSON pointer {pointer!r}")
        step.checks.append((line, action, expand(name, variables), (pointer, decode(raw))))
    else:
        raise ValueError(f"unknown action {action!r}")


def discover(folder, variables):
    """Group contiguous rows by case. Fixture folders supply their own names."""
    for path in sorted(folder.rglob("cases.tsv")):
        names = set()
        current = None
        values = {**variables, "dir": str(path.parent)}
        for line, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not text.strip() or text.startswith("#"):
                continue
            try:
                name, action, *args = text.split("\t")
                if not current or name != current.name.rsplit("/", 1)[-1]:
                    # Reject a second group of rows under an already scheduled name.
                    if name in names or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name):
                        raise ValueError(f"invalid or repeated case {name!r}")
                    if current:
                        yield current
                    names.add(name)
                    current = Case(str(path.parent.relative_to(folder) / name), path)
                row(current, line, action, args, values)
            except (ValueError, KeyError) as error:
                raise ValueError(f"{path}:{line}: {error}") from error
        if current:
            yield current
        else:
            raise ValueError(f"{path}: empty manifest")


def select(value, pointer):
    """Follow a JSON pointer without guessing the document schema."""
    for token in pointer.split("/")[1:]:
        key = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list) and re.fullmatch(r"0|[1-9][0-9]*", key):
            value = value[int(key)]
        elif isinstance(value, dict):
            value = value[key]
        else:
            raise ValueError(f"cannot resolve {pointer!r} at {key!r}")
    return value


def matches(actual, expected):
    """Objects specify required fields. Arrays require the same length and order."""
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return all(k in actual and matches(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(matches(a, b) for a, b in zip(actual, expected))
    return actual == expected


def compare(left, right):
    """Locate a difference including a missing newline or a truncated binary."""
    if left != right:
        at = next((i for i, (a, b) in enumerate(zip(left, right)) if a != b), min(len(left), len(right)))
        raise ValueError(f"byte {at}: got {left[at:at+80]!r}, expected {right[at:at+80]!r}")


def check(work, streams, docs, action, name, expected):
    """Read exactly the named stream or file after the corresponding command."""
    if action in ("exists", "missing"):
        if (work / name).exists() != (action == "exists"):
            raise ValueError(f"expected {name!r} to be {action}")
        return
    data = streams[name] if name in streams else (work / name).read_bytes()
    if action == "same":
        compare(data, streams[expected] if expected in streams else (work / expected).read_bytes())
    elif action == "eq":
        compare(data, expected)
    elif action == "json":
        pointer, value = expected
        if name not in docs:
            docs[name] = decode(data)
        actual = select(docs[name], pointer)
        if not matches(actual, value):
            raise ValueError(f"{pointer}: got {str(actual)[:240]}, expected {value!r}")
    elif action == "count":
        count, literal = expected
        actual = data.count(literal)
        if actual != count:
            raise ValueError(f"expected {count} occurrences of {literal!r}, got {actual}")
    elif (expected in data) != (action == "contains"):
        raise ValueError(f"{action} {expected!r}, got {data[:240]!r}")


def execute(case, base, args):
    """Run a case sequentially, keeping commands and raw streams on failure."""
    folder = Path(tempfile.mkdtemp(prefix=case.name.replace("/", "+") + "-", dir=base))
    work = folder / "work"
    work.mkdir()
    failure = None
    commands = []
    for index, step in enumerate(case.steps, 1):
        line, subject = step.line, "run"
        command = shlex.join(step.argv)
        commands.append(command)
        try:
            options = step.options
            payload = options.get("stdin", "").encode()
            if "stdin-file" in options:
                payload = (work / options["stdin-file"]).read_bytes()
            # Keep evidence outside the program's working directory.
            (folder / f"{index}.stdin").write_bytes(payload)
            with (folder / f"{index}.stdout").open("wb") as out, (folder / f"{index}.stderr").open("wb") as err:
                result = subprocess.run(step.argv, cwd=work, input=payload, stdout=out, stderr=err,
                                        env={**os.environ, **step.env}, timeout=options.get("timeout", args.timeout))
            status = options.get("exit", 0)
            if result.returncode != status:
                raise ValueError(f"exit {result.returncode}, expected {status}")
            streams = {key: (folder / f"{index}.{key}").read_bytes() for key in ("stdout", "stderr")}
            docs = {}
            for line, action, name, expected in step.checks:
                subject = f"{action} {name}"
                check(work, streams, docs, action, name, expected)
        except (OSError, ValueError, LookupError, subprocess.TimeoutExpired) as error:
            # Leave other independent cases running and show the offending row.
            failure = f"{case.path}:{line}: {subject}: {error}\n{command}"
            for key in ("stderr", "stdout"):
                path = folder / f"{index}.{key}"
                if path.exists() and path.stat().st_size:
                    failure += f"\n{key}: {path.read_bytes()[:500]!r}"
            break
    if failure or args.keep:
        (folder / "commands.txt").write_text("\n".join(commands) + "\n")
        if failure:
            # Include the exact selector for replay from the original directory.
            replay = shlex.join([sys.executable, *sys.argv, "--filter", case.name])
            (folder / "failure.txt").write_text(f"{case.name}\n{failure}\n{replay}\n")
        return failure, folder
    shutil.rmtree(folder)
    return None, None


def main():
    """Discover first, then run isolated cases with deterministic reporting."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", type=Path)
    parser.add_argument("-D", action="append", default=[], metavar="NAME=VALUE")
    parser.add_argument("--filter", default="")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--jobs", type=positive, default=1)
    parser.add_argument("--timeout", type=positive, default=60)
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = parser.parse_args()
    try:
        variables = dict(item.split("=", 1) for item in args.D)
        cases = list(discover(args.suite.resolve(), variables))
    except (ValueError, OSError) as error:
        parser.error(str(error))
    exact = [case for case in cases if case.name == args.filter]
    cases = exact or [case for case in cases if args.filter in case.name]
    if not cases:
        parser.error(f"no cases for {args.filter!r} under {args.suite}")
    if args.list or args.plan:
        for case in cases:
            print(case.name)
            if args.plan:
                for step in case.steps:
                    print("  " + shlex.join(step.argv))
        return 0
    start = time.monotonic()
    args.artifacts.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(dir=args.artifacts.resolve()))
    failed = 0
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for case, (failure, path) in zip(cases, pool.map(lambda case: execute(case, base, args), cases)):
            if failure:
                failed += 1
                print(f"FAIL {case.name}\n{failure}\nartifacts: {path}", file=sys.stderr, flush=True)
            else:
                print(f"PASS {case.name}" + (f" ({path})" if path else ""), flush=True)
    if not failed and not args.keep:
        base.rmdir()
    print(f"{len(cases)} cases, {failed} failed in {time.monotonic()-start:.2f}s")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
