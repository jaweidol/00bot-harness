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


def _excluded(name: str) -> bool:
    lower = name.casefold()
    return (lower.startswith((".", "credential", "secret", "private_key")) or lower in EXCLUDED
            or lower.endswith((".min.js", ".d.ts", ".pem", ".key")) or not name.isprintable()
            or "\\" in name or ":" in name)


def _target(root: Path, target: str) -> Path:
    if not root.is_dir():
        raise ValueError("Workspace must be an existing directory")
    if not isinstance(target, str) or not target or PureWindowsPath(target).anchor or "\\" in target:
        raise ValueError("Target must be workspace-relative")
    path = root
    for part in Path(target).parts:
        path = path / part
        if _excluded(part) or path.is_symlink() or path.resolve() != path:
            raise ValueError("Target must stay inside the workspace without links or excluded names")
    if not path.is_dir() and not (path.is_file() and path.suffix.lower() in SUFFIXES):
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


def _read_source(path: Path) -> bytes:
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or path.resolve() != path:
        raise OSError("unsafe file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not os.path.samestat(metadata, os.fstat(stream.fileno())):
            raise OSError("changed file")
        return stream.read(MAX_FILE_BYTES + 1)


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
    start: Path, *, max_files: int, max_depth: int, deadline: float, gaps: Counter
):
    """Yield supported source files under start in name order.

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
            elif path.suffix.lower() in SUFFIXES:
                yield path
        except (OSError, RuntimeError):
            gaps["unreadable"] += 1

    yield from visit(start, 0)


def scan(
    workspace: Path,
    *,
    target: str = ".",
    diff_base: str | None = None,
    max_files: int = 200_000,
    max_depth: int = 12,
    timeout_seconds: float = 15.0,
    top_n: int = 15,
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
    start = _target(root, target)
    target_name = start.relative_to(root).as_posix()
    tree, blobs, current = (
        _diff_scope(root, target_name, diff_base, deadline)
        if diff_base is not None
        else (None, {}, None)
    )
    gaps = Counter()
    counts = Counter()
    matches = []
    scripts = {}
    size = unchanged = 0
    for path in walk(
        start, max_files=max_files, max_depth=max_depth, deadline=deadline, gaps=gaps
    ):
        name = path.relative_to(root).as_posix()
        if current is not None and name not in current:
            continue
        try:
            data = _read_source(path)
            if len(data) > MAX_FILE_BYTES:
                gaps["file_size"] += 1
                continue
            size += len(data)
            if size > MAX_TOTAL_BYTES:
                gaps["byte_budget"] = 1
                break
            if name in blobs:
                digest = hashlib.sha256 if len(tree) == 64 else hashlib.sha1
                if digest(f"blob {len(data)}\0".encode() + data).hexdigest() == blobs[name]:
                    unchanged += 1
                    continue
            source = data.decode("utf-8-sig")
            suffix = path.suffix.lower()
            if suffix == ".py":
                matches.extend((name, line, rule, related) for rule, line, related in _python_checks(source))
                counts["python"] += 1
            else:
                scripts[name] = (suffix, source)
        except (SyntaxError, RecursionError, ValueError):
            gaps["unparsed"] += 1
        except OSError:
            gaps["unreadable"] += 1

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
