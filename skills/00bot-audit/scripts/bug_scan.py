"""Find local correctness candidates without importing or running project code."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import stat
import subprocess
import time
import warnings
from collections import Counter
from pathlib import Path, PureWindowsPath


SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"}
EXCLUDED = {"node_modules", "vendor", "dist", "build", "coverage", "venv", "__pycache__", "fleet", "exports"}
MAX_FILE_BYTES = 512 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
# Files outside the parsed languages only get the language-neutral rules.
TEXT_HEAD_BYTES = 8 * 1024
MAX_TEXT_FILE_BYTES = 8 * 1024 * 1024
MAX_TEXT_TOTAL_BYTES = 64 * 1024 * 1024
JSON_COLON = re.compile(r"\s*:")
RULES = {
    "py.tuple-assert": (
        "A non-empty tuple is truthy even when its first element is false.",
        "Set the condition to false and check that the assertion raises AssertionError.",
    ),
    "py.constant-condition": (
        "A constant operand determines this boolean condition regardless of the comparison.",
        "Try both matching and non-matching inputs and compare the branches taken.",
    ),
    "py.exception-or": (
        "Using or between exception classes normally selects only the first class.",
        "Raise each exception separately and check whether both reach the handler.",
    ),
    "py.finally-return": (
        "Returning from finally overrides a pending exception or earlier return.",
        "Raise a sentinel error in the try block and check whether the caller receives it.",
    ),
    "conflict-marker": (
        "An unresolved merge conflict is left in the file; it holds both sides.",
        "Resolve the conflict, then run the file's build or tests to check "
        "which side was meant to stay.",
    ),
    "duplicate-key": (
        "The same literal key occurs twice; the later value replaces the earlier one.",
        "Construct the mapping with distinct values and check which value survives.",
    ),
    "js.nan-comparison": (
        "Equality against NaN never matches, including when the other operand is NaN.",
        "Compare the branch taken for NaN with the branch taken for a finite number.",
    ),
    "js.async-predicate": (
        "Synchronous array predicates treat a returned Promise as truthy.",
        "Use an array with a predicate resolving to false and check the selected elements.",
    ),
    "js.await-foreach": (
        "Array.forEach does not wait for async callbacks; awaiting its return does not join them.",
        "Delay one callback and check whether the next statement runs before it finishes.",
    ),
    "js.commander-option-shadow": (
        "A parent Commander option can consume a subcommand flag before its handler runs.",
        "Compare space-separated and equals-form values on invalid input; check the handler, output and exit code.",
    ),
}

COUNTER_QUESTIONS = {
    "py.tuple-assert": "Is this a deliberate tuple truth test rather than a condition and a message?",
    "py.constant-condition": "Is this a documented unconditional branch or a temporary feature switch?",
    "py.exception-or": "Does the first class already catch all the intended exceptions?",
    "py.finally-return": "Does the caller require suppression, or is the return unreachable on the failing path?",
    "conflict-marker": "Is this quoted sample text or a fixture testing conflict handling?",
    "duplicate-key": "Does the actual consumer reject duplicates or intentionally use last-write-wins?",
    "js.nan-comparison": "Does a local binding shadow the built-in NaN?",
    "js.async-predicate": "Is the receiver really an Array, or a collection that awaits predicates?",
    "js.await-foreach": "Is this a custom async iterator or are the promises joined elsewhere?",
    "js.commander-option-shadow": "Are positional options enabled before parsing, or is the child flag unreachable?",
}


def _python_checks(source: str):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            seen = {}
            for key in node.keys:
                if isinstance(key, ast.Constant):
                    if key.value in seen:
                        yield "duplicate-key", key.lineno, seen[key.value]
                    seen[key.value] = key.lineno
        elif (isinstance(node, ast.Assert) and isinstance(node.test, ast.Tuple)
              and any(not isinstance(item, ast.Starred) for item in node.test.elts)):
            yield "py.tuple-assert", node.lineno, None
        elif isinstance(node, ast.ExceptHandler) and isinstance(node.type, ast.BoolOp) and isinstance(node.type.op, ast.Or):
            yield "py.exception-or", node.lineno, None
        elif isinstance(node, ast.Try):
            for statement in node.finalbody:
                if isinstance(statement, ast.Return):
                    yield "py.finally-return", statement.lineno, None
        elif isinstance(node, (ast.If, ast.While, ast.IfExp)) and isinstance(node.test, ast.BoolOp):
            condition = node.test
            if any(isinstance(value, ast.Compare) for value in condition.values):
                for value in condition.values:
                    if isinstance(value, ast.Constant) and bool(value.value) == isinstance(condition.op, ast.Or):
                        yield "py.constant-condition", value.lineno, None
                        break


def _is_marker(line: str, char: str) -> bool:
    """A Git conflict marker: seven of char, then a space or the end of the line."""
    return line[:7] == char * 7 and line[7:8] in ("", " ")


def _conflict_markers(text: str):
    """Yield one row per unresolved conflict: its opening and closing lines."""
    start = middle = None
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw.rstrip("\r")
        if _is_marker(line, "<"):
            start, middle = number, None
        elif start and _is_marker(line, "="):
            middle = number
        elif middle and _is_marker(line, ">"):
            yield "conflict-marker", start, number
            start = middle = None


def _json_string_end(text: str, start: int) -> int:
    """Return the index just past the JSON string that opens at text[start]."""
    index = start + 1
    while text[index] != '"':
        if text[index] == "\\":
            index += 1
        index += 1
    return index + 1


def _json_key(text: str, start: int, end: int, open_blocks: list):
    """Return the decoded key if text[start:end] is a key of the innermost
    open object, otherwise None."""
    if not open_blocks or open_blocks[-1] is None:
        return None
    if not JSON_COLON.match(text, end):
        return None
    return json.loads(text[start:end])


def _json_duplicate_keys(text: str):
    """Yield one row per key repeated in the same JSON object.

    Only call this on text that json.loads accepted.
    """
    # One entry per open bracket: a dict of key -> line for `{`, None for `[`.
    open_blocks = []
    line = 1
    index = 0
    while index < len(text):
        char = text[index]
        if char == '"':
            end = _json_string_end(text, index)
            key = _json_key(text, index, end, open_blocks)
            if key is not None:
                keys = open_blocks[-1]
                if key in keys:
                    yield "duplicate-key", line, keys[key]
                keys[key] = line
            index = end
            continue
        if char == "{":
            open_blocks.append({})
        elif char == "[":
            open_blocks.append(None)
        elif char in "]}":
            open_blocks.pop()
        elif char == "\n":
            line += 1
        index += 1


def _json_checks(text: str):
    """Check a strict JSON file for repeated keys."""
    try:
        json.loads(text)
    except ValueError:
        # Not strict JSON, for example a config file with comments: skip it.
        return
    yield from _json_duplicate_keys(text)


def _excluded(name: str) -> bool:
    lower = name.casefold()
    return (lower.startswith((".", "credential", "secret", "private_key")) or lower in EXCLUDED
            or lower.endswith((".min.js", ".d.ts", ".pem", ".key")) or not name.isprintable()
            or "\\" in name or ":" in name)


def _wanted(path: Path, every_file: bool) -> bool:
    """Whether to scan this file: any regular file, or only a parsed source."""
    if every_file:
        return path.is_file()
    return path.suffix.lower() in SUFFIXES


def _target(root: Path, target: str, every_file: bool = False) -> Path:
    if not root.is_dir():
        raise ValueError("Workspace must be an existing directory")
    if not isinstance(target, str) or not target or PureWindowsPath(target).anchor or "\\" in target:
        raise ValueError("Target must be workspace-relative")
    path = root
    for part in Path(target).parts:
        path = path / part
        if _excluded(part) or path.is_symlink() or path.resolve() != path:
            raise ValueError("Target must stay inside the workspace without links or excluded names")
    if not path.is_dir() and not (path.is_file() and _wanted(path, every_file)):
        raise ValueError("Target must be a directory or a supported source file")
    return path


def _git(root: Path, deadline: float, *args) -> bytes:
    """Run read-only local Git without a shell, lazy fetches or remote protocols."""
    try:
        return subprocess.run(
            [
                "git",
                "--no-optional-locks",
                "--literal-pathspecs",
                "-c",
                "core.fsmonitor=false",
                *args,
            ],
            cwd=root,
            env={
                **{
                    key: os.environ[key]
                    for key in ("PATH", "SystemRoot")
                    if key in os.environ
                },
                "GIT_NO_LAZY_FETCH": "1",
                "GIT_ALLOW_PROTOCOL": "",
            },
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=max(0.001, deadline - time.monotonic()),
            shell=False,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(
            "Cannot read local Git scope; check --diff-base, workspace and time limit"
        ) from exc


def _diff_scope(root: Path, target: str, base: str, deadline: float):
    if not isinstance(base, str) or not re.fullmatch(r"[\w][\w./~^-]{0,199}", base):
        raise ValueError("Expected a local Git reference for --diff-base")

    def git(*args):
        return _git(root, deadline, *args)

    if git("rev-parse", "--show-prefix").strip():
        raise ValueError("Use the Git root as --workspace and narrow with --target")
    tree = git("rev-parse", "--verify", "--end-of-options", f"{base}^{{tree}}").strip().decode("ascii")
    blobs = {}
    for entry in git("ls-tree", "-rz", tree, "--", target).split(b"\0"):
        if entry:
            info, name = entry.split(b"\t", 1)
            blobs[os.fsdecode(name)] = info.split()[-1].decode("ascii")
    current = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", target)
    return tree, blobs, {os.fsdecode(name) for name in current.split(b"\0") if name}


def _read_source(path: Path, limit: int = MAX_FILE_BYTES) -> bytes:
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or path.resolve() != path:
        raise OSError("unsafe file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not os.path.samestat(metadata, os.fstat(stream.fileno())):
            raise OSError("changed file")
        return stream.read(limit + 1)


def _javascript_checks(sources: list, deadline: float):
    helper = Path(__file__).with_suffix(".mjs")
    result = subprocess.run(
        ["node", "--max-old-space-size=256", str(helper)], cwd=helper.parent,
        input=json.dumps(sources).encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={key: os.environ[key] for key in ("PATH", "SystemRoot") if key in os.environ},
        check=True, timeout=max(0.001, deadline - time.monotonic()), shell=False,
    )
    results = json.loads(result.stdout)
    if not isinstance(results, list) or len(results) != len(sources):
        raise ValueError("Incomplete parser result")
    return results


def walk(
    start: Path,
    *,
    max_files: int,
    max_depth: int,
    deadline: float,
    gaps: Counter,
    every_file: bool = False,
):
    """Yield source files under start in name order, or every regular file
    when every_file is set.

    Budget and access problems are counted in `gaps`.
    """
    visited = 0

    def visit(path: Path, depth: int):
        nonlocal visited
        if time.monotonic() >= deadline:
            gaps["timeout"] = 1
            return
        if visited >= max_files:
            gaps["max_files"] = 1
            return
        if path != start:
            visited += 1
        try:
            if (path != start and _excluded(path.name)) or path.is_symlink() or path.resolve() != path:
                return
            if path.is_dir():
                if depth > max_depth:
                    gaps["max_depth"] += 1
                    return
                children = []
                with os.scandir(path) as entries:
                    for entry in entries:
                        if time.monotonic() >= deadline:
                            gaps["timeout"] = 1
                            return
                        children.append(entry.name)
                        if len(children) > max_files - visited:
                            break
                for name in sorted(children):
                    child = path / name
                    yield from visit(child, depth + 1)
                    if gaps["timeout"] or gaps["max_files"]:
                        break
            elif _wanted(path, every_file):
                yield path
        except (OSError, RuntimeError):
            gaps["unreadable"] += 1

    yield from visit(start, 0)


class _Scan:
    """What one bug scan has read so far: findings, counts, gaps and budgets."""

    def __init__(self, tree, blobs: dict, challenge: bool = False):
        self.tree = tree
        self.blobs = blobs
        self.gaps = Counter()
        self.counts = Counter()
        self.matches = []
        self.scripts = {}
        self.unchanged = 0
        self.source_bytes = 0
        self.text_bytes = 0
        self.digests = {} if challenge else None

    def add(self, path: Path, name: str) -> bool:
        """Check one file. Returns False once a byte budget is spent."""
        try:
            if path.suffix.lower() in SUFFIXES:
                return self._add_source(path, name)
            return self._add_text(path, name)
        except (SyntaxError, RecursionError, ValueError):
            self.gaps["unparsed"] += 1
        except OSError:
            self.gaps["unreadable"] += 1
        return True

    def _add_rows(self, name: str, rows) -> None:
        for rule, line, related in rows:
            self.matches.append((name, line, rule, related))

    def _is_unchanged(self, name: str, data: bytes) -> bool:
        """True when the file matches its blob at the diff base."""
        if self.digests is not None:
            self.digests[name] = hashlib.sha256(data).hexdigest()
        if name not in self.blobs:
            return False
        digest = hashlib.sha256 if len(self.tree) == 64 else hashlib.sha1
        blob = digest(f"blob {len(data)}\0".encode() + data).hexdigest()
        if blob != self.blobs[name]:
            return False
        self.unchanged += 1
        return True

    def _add_source(self, path: Path, name: str) -> bool:
        """Python is checked here; JavaScript and TypeScript are queued for Node."""
        data = _read_source(path)
        if len(data) > MAX_FILE_BYTES:
            self.gaps["file_size"] += 1
            return True
        self.source_bytes += len(data)
        if self.source_bytes > MAX_TOTAL_BYTES:
            self.gaps["byte_budget"] = 1
            return False
        if self._is_unchanged(name, data):
            return True
        source = data.decode("utf-8-sig")
        self._add_rows(name, _conflict_markers(source))
        suffix = path.suffix.lower()
        if suffix == ".py":
            self._add_rows(name, _python_checks(source))
            self.counts["python"] += 1
        else:
            self.scripts[name] = (suffix, source)
        return True

    def _add_text(self, path: Path, name: str) -> bool:
        """Any other file: skip binaries, run the language-neutral rules."""
        data = _read_source(path, TEXT_HEAD_BYTES)
        if b"\0" in data:
            return True
        if len(data) > TEXT_HEAD_BYTES:
            data = _read_source(path, MAX_TEXT_FILE_BYTES)
        if len(data) > MAX_TEXT_FILE_BYTES:
            self.gaps["file_size"] += 1
            return True
        self.text_bytes += len(data)
        if self.text_bytes > MAX_TEXT_TOTAL_BYTES:
            self.gaps["byte_budget"] = 1
            return False
        if self._is_unchanged(name, data):
            return True
        text = data.decode("utf-8-sig", errors="replace")
        self._add_rows(name, _conflict_markers(text))
        if path.suffix.lower() == ".json":
            self._add_rows(name, _json_checks(text))
        self.counts["otherText"] += 1
        return True


def scan(
    workspace: Path,
    *,
    target: str = ".",
    diff_base: str | None = None,
    max_files: int = 200_000,
    max_depth: int = 12,
    timeout_seconds: float = 15.0,
    top_n: int = 15,
    challenge: bool = False,
) -> dict:
    if (
        type(max_files) is not int
        or not 1 <= max_files <= 200_000
        or type(max_depth) is not int
        or not 0 <= max_depth <= 100
        or type(top_n) is not int
        or not 1 <= top_n <= 500
        or type(timeout_seconds) not in (int, float)
        or not 0 < timeout_seconds <= 300
    ):
        raise ValueError(
            "Expected max-files 1..200000, max-depth 0..100, top 1..500 "
            "and timeout (0, 300]"
        )
    deadline = time.monotonic() + timeout_seconds
    root = workspace.resolve()
    start = _target(root, target, every_file=True)
    target_name = start.relative_to(root).as_posix()
    tree, blobs, current = (
        _diff_scope(root, target_name, diff_base, deadline)
        if diff_base is not None
        else (None, {}, None)
    )
    run = _Scan(tree, blobs, challenge)
    for path in walk(
        start,
        max_files=max_files,
        max_depth=max_depth,
        deadline=deadline,
        gaps=run.gaps,
        every_file=True,
    ):
        name = path.relative_to(root).as_posix()
        if current is not None and name not in current:
            continue
        if not run.add(path, name):
            break
    gaps, counts, matches = run.gaps, run.counts, run.matches
    scripts, unchanged = run.scripts, run.unchanged

    if scripts:
        try:
            results = _javascript_checks(list(scripts.values()), deadline)
            for name, rows in zip(scripts, results):
                if rows is None:
                    gaps["unparsed"] += 1
                else:
                    counts["javascriptTypescript"] += 1
                    matches.extend((name, line, rule, related) for rule, line, related in rows)
        except subprocess.TimeoutExpired:
            gaps["timeout"] = 1
        except (OSError, subprocess.SubprocessError, ValueError):
            gaps["js_parser"] += len(scripts)

    findings = []
    for name, line, rule, related in sorted(matches)[:top_n]:
        message, verify = RULES[rule]
        findings.append({"file": name, "line": line, "rule": rule, "evidence": "static",
                         "message": message, "verify": verify, **({"relatedLine": related} if related else {})})
        if challenge:
            key = json.dumps([name, run.digests[name], line, rule, related, len(findings)])
            findings[-1]["challenge"] = {"id": hashlib.sha256(key.encode()).hexdigest(),
                                         "question": COUNTER_QUESTIONS[rule], "verdict": "unresolved"}
    scanned = sum(counts.values())
    if not scanned and not gaps and tree is None:
        gaps["no_supported_files"] = 1
    outcome = "candidates" if matches else "no-findings" if scanned else "no-changes"
    if gaps:
        outcome = "partial" if scanned else "inconclusive"
    return {
        "kind": "00bot-audit/bug-report", "schemaVersion": 1, "ok": not gaps, "outcome": outcome,
        "scope": {"target": target_name, "diffBase": tree,
                  "filesScanned": scanned, "byLanguage": dict(counts), "unchanged": unchanged},
        "gaps": dict(gaps), "total": len(matches), "findings": findings,
    }
