"""Measure code quality; hold new code to a fixed standard, not to legacy habits.

The standard comes from the project's declared settings (.editorconfig,
pyproject.toml, Prettier) or from language defaults. The majority or mixture of
existing code is never the standard. With a Git diff base, each finding is `new`,
`worsened` or `legacy`; only `new` and `worsened` can fail a gate.
Project files are read, never imported or executed.
"""

from __future__ import annotations

import ast
import fnmatch
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import warnings
from dataclasses import dataclass
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None


def _load_bug_scan():
    """Reuse the bug scanner's target checks, safe reads, Git scope and walk."""
    name = "zerobot_quality_bug_scan"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name("bug_scan.py")
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


base = _load_bug_scan()

LANGUAGES = {
    "python": (".py",),
    "javascript": (".js", ".mjs", ".cjs", ".jsx"),
    "typescript": (".ts", ".mts", ".cts", ".tsx"),
}
_PYTHON_DEFAULTS = {
    "indent": ("spaces", "default: PEP 8"),
    "lineEnding": ("lf", "default: LF"),
    "trimTrailing": (True, "default: PEP 8"),
    "maxLineLength": (88, "default: Black/Ruff"),
}
_SCRIPT_DEFAULTS = {
    "indent": ("spaces", "default: Prettier"),
    "lineEnding": ("lf", "default: Prettier"),
    "trimTrailing": (True, "default: Prettier"),
    "maxLineLength": (80, "default: Prettier"),
}
DEFAULTS = {
    "python": _PYTHON_DEFAULTS,
    "javascript": _SCRIPT_DEFAULTS,
    "typescript": _SCRIPT_DEFAULTS,
}
LIMITS = {"function-length": 60, "complexity": 10, "nesting": 4, "parameters": 6}
METRIC_OF = {
    "function-length": "length",
    "complexity": "complexity",
    "nesting": "nesting",
    "parameters": "params",
}
RULES = {
    "function-length": (
        "warning",
        "The function is longer than {limit} lines; split it by responsibility.",
    ),
    "complexity": (
        "error",
        "Cyclomatic complexity is above {limit}; "
        "each branch needs its own test and review.",
    ),
    "nesting": (
        "warning",
        "Control blocks nest deeper than {limit}; return early or extract a helper.",
    ),
    "parameters": ("warning", "More than {limit} parameters; group related values."),
    "swallowed-exception": (
        "error",
        "The handler discards the error, so failures look like success.",
    ),
    "py.bare-except": (
        "error",
        "A bare except also catches KeyboardInterrupt and SystemExit.",
    ),
    "py.mutable-default": ("error", "A mutable default is shared between calls."),
    "debugger": ("error", "A debugger statement was left in the code."),
    "js.var": ("warning", "Use let or const; var is function-scoped and hoisted."),
    "ts.any": ("warning", "Explicit any turns off type checking for this value."),
    "ts.ignore": (
        "warning",
        "@ts-ignore hides every error on the next line; "
        "prefer @ts-expect-error with a reason.",
    ),
    "style.tab-indent": (
        "warning",
        "Tab indentation, but the standard is spaces ({source}).",
    ),
    "style.mixed-indent": ("error", "This line's indentation mixes tabs and spaces."),
    "style.trailing-space": ("warning", "Trailing whitespace ({source})."),
    "style.crlf": ("warning", "CRLF line ending, but the standard is LF ({source})."),
    "style.line-length": (
        "warning",
        "Line is longer than {limit} characters ({source}).",
    ),
}
CLASS_ORDER = {"new": 0, "worsened": 1, "legacy": 2}


# ---------------------------------------------------------------------------
# Standard


def _expand_braces(pattern: str) -> List[str]:
    match = re.search(r"\{([^{}]*)\}", pattern)
    if not match:
        return [pattern]
    return [
        expanded
        for option in match.group(1).split(",")
        for expanded in _expand_braces(
            pattern[: match.start()] + option + pattern[match.end() :]
        )
    ]


def _editorconfig(root: Path) -> List[Tuple[str, Dict[str, str]]]:
    path = root / ".editorconfig"
    sections: List[Tuple[str, Dict[str, str]]] = []
    try:
        text = (
            base._read_source(path).decode("utf-8", errors="replace")
            if path.is_file()
            else ""
        )
    except OSError:
        return sections
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            sections.append((line[1:-1].strip(), {}))
        elif "=" in line and sections:
            key, value = line.split("=", 1)
            sections[-1][1][key.strip().lower()] = value.strip().lower()
    return sections


def _section_matches(pattern: str, filename: str) -> bool:
    pattern = pattern.lstrip("/")
    for option in _expand_braces(pattern):
        simple = option.replace("**/", "").replace("**", "*")
        if "/" not in simple and fnmatch.fnmatchcase(filename, simple):
            return True
    return False


def _json_file(path: Path) -> Optional[dict]:
    try:
        if path.is_file():
            value = json.loads(base._read_source(path).decode("utf-8"))
            return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None
    return None


def _pyproject_settings(root: Path) -> Dict[str, Tuple[object, str]]:
    path = root / "pyproject.toml"
    if tomllib is None or not path.is_file():
        return {}
    try:
        data = tomllib.loads(base._read_source(path).decode("utf-8"))
    except (OSError, ValueError):
        # An unreadable pyproject.toml declares nothing; the report then names
        # the default as the source.
        return {}
    tools = data.get("tool") if isinstance(data.get("tool"), dict) else {}
    settings = {}
    for name in ("black", "ruff"):
        length = (
            tools.get(name, {}).get("line-length")
            if isinstance(tools.get(name), dict)
            else None
        )
        if type(length) is int and length > 0:
            settings["maxLineLength"] = (length, f"pyproject.toml [tool.{name}]")
    return settings


def _prettier_config(root: Path) -> Tuple[Optional[dict], str]:
    """Prettier reads .prettierrc, then .prettierrc.json, then the package.json key."""
    for name in (".prettierrc", ".prettierrc.json"):
        config = _json_file(root / name)
        if config is not None:
            return config, name
    package = _json_file(root / "package.json") or {}
    config = package.get("prettier")
    return (config if isinstance(config, dict) else None), "package.json prettier"


def _prettier_settings(root: Path) -> Dict[str, Tuple[object, str]]:
    config, source = _prettier_config(root)
    if config is None:
        return {}
    settings: Dict[str, Tuple[object, str]] = {}
    if isinstance(config.get("useTabs"), bool):
        settings["indent"] = ("tabs" if config["useTabs"] else "spaces", source)
    width = config.get("printWidth")
    if type(width) is int and width > 0:
        settings["maxLineLength"] = (width, source)
    ending = config.get("endOfLine")
    if ending in ("lf", "crlf", "auto"):
        settings["lineEnding"] = ("any" if ending == "auto" else ending, source)
    return settings


def _editorconfig_section(
    values: Dict[str, str], source: str
) -> Dict[str, Tuple[object, str]]:
    settings: Dict[str, Tuple[object, str]] = {}
    style = values.get("indent_style")
    if style in ("space", "tab"):
        settings["indent"] = ("spaces" if style == "space" else "tabs", source)
    if values.get("end_of_line") in ("lf", "crlf"):
        settings["lineEnding"] = (values["end_of_line"], source)
    trim = values.get("trim_trailing_whitespace")
    if trim in ("true", "false"):
        settings["trimTrailing"] = (trim == "true", source)
    length = values.get("max_line_length", "")
    if length == "off":
        settings["maxLineLength"] = (None, source)
    elif length.isdigit() and int(length) > 0:
        settings["maxLineLength"] = (int(length), source)
    return settings


def _editorconfig_settings(root: Path, language: str) -> Dict[str, Tuple[object, str]]:
    """Apply matching sections in order, so later and more specific sections win."""
    sample = f"x{LANGUAGES[language][0]}"
    settings: Dict[str, Tuple[object, str]] = {}
    for pattern, values in _editorconfig(root):
        if _section_matches(pattern, sample):
            source = f".editorconfig [{pattern}]"
            settings.update(_editorconfig_section(values, source))
    return settings


def resolve_standard(root: Path, language: str) -> Dict[str, Dict[str, object]]:
    """Return {setting: {value, source}}: defaults overridden by declared settings.

    Precedence, lowest first: defaults, the language's tool config
    (pyproject.toml or Prettier), then .editorconfig.
    """
    tool = (
        _pyproject_settings(root) if language == "python" else _prettier_settings(root)
    )
    layers = [DEFAULTS[language], tool, _editorconfig_settings(root, language)]
    return {
        key: {"value": value, "source": source}
        for layer in layers
        for key, (value, source) in layer.items()
    }


def describe(standard: Dict[str, Dict[str, object]]) -> str:
    indent = standard["indent"]
    ending = standard["lineEnding"]
    ending_value = str(ending["value"]).upper()
    text = f"{indent['value']} ({indent['source']}), "
    text += f"{ending_value} ({ending['source']})"
    if standard["maxLineLength"]["value"]:
        length = standard["maxLineLength"]
        text += f", {length['value']} columns ({length['source']})"
    return text


# ---------------------------------------------------------------------------
# Python analysis


def body_digest(text: str) -> str:
    """Identify a function body whatever its layout, to recognise moved code."""
    return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()[:16]


BROAD_EXCEPTIONS = {"Exception", "BaseException"}


def _catches_broadly(handler_type) -> bool:
    """A bare or Exception-wide handler.

    A narrow handler such as ProcessLookupError is a deliberate ignore.
    """
    if handler_type is None:
        return True
    names = handler_type.elts if isinstance(handler_type, ast.Tuple) else [handler_type]
    return any(
        isinstance(item, ast.Name) and item.id in BROAD_EXCEPTIONS for item in names
    )


def _is_placeholder(statement) -> bool:
    return isinstance(statement, ast.Pass) or (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and statement.value.value is Ellipsis
    )


MUTABLE_LITERALS = (
    ast.List,
    ast.Dict,
    ast.Set,
    ast.ListComp,
    ast.DictComp,
    ast.SetComp,
)
# `match` exists from Python 3.10; an empty tuple matches nothing before that.
MATCH_CASE = (ast.match_case,) if hasattr(ast, "match_case") else ()
MATCH = (ast.Match,) if hasattr(ast, "Match") else ()
BRANCHES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.ExceptHandler,
    ast.IfExp,
    *MATCH_CASE,
)
BLOCKS = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.With,
    ast.AsyncWith,
    ast.Try,
    *MATCH,
)
NESTED_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def _is_mutable_default(node) -> bool:
    if isinstance(node, MUTABLE_LITERALS):
        return True
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in ("list", "dict", "set")
        and not node.args
    )


def _is_debugger_call(func) -> bool:
    if isinstance(func, ast.Name):
        return func.id == "breakpoint"
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "set_trace"
        and isinstance(func.value, ast.Name)
        and func.value.id in ("pdb", "ipdb")
    )


def _param_count(args: ast.arguments, is_method: bool) -> int:
    """Count parameters a caller passes; a method's `self` or `cls` is not counted."""
    params = [*args.posonlyargs, *args.args, *args.kwonlyargs]
    if is_method and params and params[0].arg in ("self", "cls"):
        params = params[1:]
    count = len(params)
    if args.vararg:
        count += 1
    if args.kwarg:
        count += 1
    return count


def _branch_weight(node) -> int:
    """How much one node adds to cyclomatic complexity."""
    if isinstance(node, BRANCHES):
        return 1
    if isinstance(node, ast.BoolOp):
        return len(node.values) - 1
    if isinstance(node, ast.comprehension):
        return len(node.ifs)
    return 0


def _children(node, depth: int, next_depth: int) -> List[Tuple[ast.AST, int]]:
    """Child nodes with their nesting depth; an `elif` keeps the level of its `if`."""
    children = list(ast.iter_child_nodes(node))
    orelse = getattr(node, "orelse", None)
    if isinstance(node, ast.If) and len(orelse) == 1 and isinstance(orelse[0], ast.If):
        return [
            (child, depth if child is orelse[0] else next_depth) for child in children
        ]
    return [(child, next_depth) for child in children]


def measure(function) -> Tuple[int, int]:
    """Return (cyclomatic complexity, deepest block nesting) of one function body."""
    complexity, deepest = 1, 0
    pending = [(child, 0) for child in function.body]
    while pending:
        node, depth = pending.pop()
        if isinstance(node, NESTED_SCOPES):
            continue
        complexity += _branch_weight(node)
        next_depth = depth + 1 if isinstance(node, BLOCKS) else depth
        deepest = max(deepest, next_depth)
        pending.extend(_children(node, depth, next_depth))
    return complexity, deepest


class _PythonMetrics(ast.NodeVisitor):
    def __init__(self, source: str = "") -> None:
        self.lines = source.splitlines()
        self.functions: List[dict] = []
        self.patterns: List[Tuple[str, int]] = []
        self.scope: List[str] = []
        self.seen: Counter = Counter()

    def _qualified_name(self, node) -> str:
        """Qualify by class or outer function; repeats get #2, #3 in source order."""
        name = ".".join([*self.scope, node.name])
        self.seen[name] += 1
        return name if self.seen[name] == 1 else f"{name}#{self.seen[name]}"

    def _function(self, node) -> None:
        complexity, nesting = measure(node)
        body = self.lines[node.body[0].lineno - 1 : node.end_lineno]
        self.functions.append(
            {
                "name": self._qualified_name(node),
                "line": node.lineno,
                "endLine": node.end_lineno,
                "length": node.end_lineno - node.lineno + 1,
                "params": _param_count(node.args, bool(self.scope)),
                "complexity": complexity,
                "nesting": nesting,
                "digest": body_digest("\n".join(body)),
            }
        )
        defaults = [*node.args.defaults, *node.args.kw_defaults]
        for default in defaults:
            if default is not None and _is_mutable_default(default):
                self.patterns.append(("py.mutable-default", default.lineno))
        self._visit_scope(node)

    visit_FunctionDef = visit_AsyncFunctionDef = _function

    def _visit_scope(self, node) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_ClassDef = _visit_scope

    def visit_ExceptHandler(self, node) -> None:
        if node.type is None:
            self.patterns.append(("py.bare-except", node.lineno))
        ignored = all(_is_placeholder(item) for item in node.body)
        if ignored and _catches_broadly(node.type):
            self.patterns.append(("swallowed-exception", node.lineno))
        self.generic_visit(node)

    def visit_Call(self, node) -> None:
        if _is_debugger_call(node.func):
            self.patterns.append(("debugger", node.lineno))
        self.generic_visit(node)


def analyze_python(source: str) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(source)
    visitor = _PythonMetrics(source)
    visitor.visit(tree)
    return {
        "functions": sorted(visitor.functions, key=lambda item: item["line"]),
        "patterns": visitor.patterns,
    }


def analyze_scripts(
    sources: List[Tuple[str, str]], deadline: float
) -> List[Optional[dict]]:
    helper = Path(__file__).with_suffix(".mjs")
    result = subprocess.run(
        ["node", "--max-old-space-size=256", str(helper)],
        cwd=helper.parent,
        input=json.dumps(sources).encode(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={
            key: os.environ[key] for key in ("PATH", "SystemRoot") if key in os.environ
        },
        check=True,
        timeout=max(0.001, deadline - time.monotonic()),
        shell=False,
    )
    results = json.loads(result.stdout)
    if not isinstance(results, list) or len(results) != len(sources):
        raise ValueError("Incomplete parser result")
    return results


# ---------------------------------------------------------------------------
# Line checks and inventory


def _split_line(raw: str) -> Tuple[str, bool, str]:
    """Return the line without CR, whether it ended in CRLF, and its indent."""
    crlf = raw.endswith("\r")
    line = raw[:-1] if crlf else raw
    return line, crlf, line[: len(line) - len(line.lstrip(" \t"))]


def _has_trailing_space(line: str) -> bool:
    return bool(line.strip()) and line != line.rstrip(" \t")


def _indent_rule(indent: str, standard: Dict[str, Dict[str, object]]) -> Optional[str]:
    if "\t" not in indent:
        return None
    if " " in indent:
        return "style.mixed-indent"
    return "style.tab-indent" if standard["indent"]["value"] == "spaces" else None


def _line_problems(
    raw: str, standard: Dict[str, Dict[str, object]]
) -> List[Tuple[str, str, Optional[int]]]:
    """Return (rule, setting, value) for each way a line breaks the standard."""
    line, crlf, indent = _split_line(raw)
    limit = standard["maxLineLength"]["value"]
    problems = []
    indent_rule = _indent_rule(indent, standard)
    if indent_rule:
        problems.append((indent_rule, "indent", None))
    if standard["trimTrailing"]["value"] and _has_trailing_space(line):
        problems.append(("style.trailing-space", "trimTrailing", None))
    if crlf and standard["lineEnding"]["value"] == "lf":
        problems.append(("style.crlf", "lineEnding", None))
    if limit and len(line) > limit:
        problems.append(("style.line-length", "maxLineLength", len(line)))
    return problems


def line_findings(
    text: str,
    standard: Dict[str, Dict[str, object]],
    lines: Optional[Set[int]],
) -> List[dict]:
    """Check lines against the standard; `lines` limits which lines are checked."""
    found = []
    for number, raw in enumerate(text.split("\n"), start=1):
        if lines is not None and number not in lines:
            continue
        for rule, setting, value in _line_problems(raw, standard):
            row = {"rule": rule, "line": number, "setting": setting}
            if value is not None:
                row["value"] = value
            found.append(row)
    return found


def _indent_kind(line: str, indent: str) -> Optional[str]:
    if not line.strip() or not indent:
        return None
    if indent.startswith("\t"):
        return "tabIndentLines"
    return "spaceIndentLines"


def inventory(text: str, patterns: List[Tuple[str, int]]) -> Dict[str, int]:
    """Count the habits mixed in one file: endings, indentation and trailing spaces."""
    counts: Counter = Counter()
    for raw in text.split("\n"):
        line, crlf, indent = _split_line(raw)
        if crlf:
            counts["crlfLines"] += 1
        elif raw:
            counts["lfLines"] += 1
        kind = _indent_kind(line, indent)
        if kind:
            counts[kind] += 1
        if _has_trailing_space(line):
            counts["trailingSpaceLines"] += 1
    var_count = len([rule for rule, _ in patterns if rule == "js.var"])
    if var_count:
        counts["varDeclarations"] = var_count
    return dict(counts)


# ---------------------------------------------------------------------------
# Diff scope


def added_lines(root: Path, tree: str, name: str, deadline: float) -> Set[int]:
    output = base._git(
        root,
        deadline,
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--no-renames",
        "--unified=0",
        tree,
        "--",
        name,
    ).decode("utf-8", errors="replace")
    lines: Set[int] = set()
    for match in re.finditer(
        r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", output, re.MULTILINE
    ):
        start, count = int(match.group(1)), int(match.group(2) or 1)
        lines.update(range(start, start + count))
    return lines


def _function_findings(functions: List[dict]) -> Dict[Tuple[str, str], dict]:
    found = {}
    for function in functions:
        for rule, metric in METRIC_OF.items():
            if function[metric] > LIMITS[rule]:
                found[(function["name"], rule)] = function
    return found


def _function_class(
    function: dict, metric: str, limit: int, history: Optional[dict]
) -> Dict[str, object]:
    """Classify a function over a limit against the base revision.

    `history` is None when the file did not exist at the base; otherwise it maps
    names and body digests to the base functions.
    """
    if history is None:
        return {"class": "new"}
    earlier = history["names"].get(function["name"])
    if earlier is None and function.get("digest") in history["digests"]:
        moved_from = history["digests"][function["digest"]]["name"]
        return {"class": "legacy", "movedFrom": moved_from}
    if earlier is None or earlier[metric] <= limit:
        return {"class": "new"}
    if function[metric] > earlier[metric]:
        return {"class": "worsened", "baseValue": earlier[metric]}
    return {"class": "legacy"}


def _history(previous: Optional[dict]) -> Optional[dict]:
    if previous is None:
        return None
    functions = previous.get("functions", [])
    return {
        "names": {item["name"]: item for item in functions},
        "digests": {item["digest"]: item for item in functions if item.get("digest")},
    }


def _touches(function: dict, changed: Set[int]) -> bool:
    return any(function["line"] <= line <= function["endLine"] for line in changed)


def classify(
    current: dict, previous: Optional[dict], changed: Optional[Set[int]]
) -> List[dict]:
    """Return findings for one file's analysis with class new, worsened or legacy.

    `changed` is None outside diff mode, where everything is legacy. A file that is
    new since the base has `previous` None; a function in it is new if it was touched.
    """
    history = _history(previous)
    results = []
    for (name, rule), function in _function_findings(current["functions"]).items():
        metric, limit = METRIC_OF[rule], LIMITS[rule]
        entry = {"rule": rule, "line": function["line"], "symbol": name}
        entry.update({"value": function[metric], "limit": limit})
        if changed is None or (history is None and not _touches(function, changed)):
            entry["class"] = "legacy"
        else:
            entry.update(_function_class(function, metric, limit, history))
        results.append(entry)
    for rule, line in current["patterns"]:
        is_new = changed is not None and line in changed
        results.append(
            {"rule": rule, "line": line, "class": "new" if is_new else "legacy"}
        )
    return results


# ---------------------------------------------------------------------------
# Scan


def _language(suffix: str) -> str:
    return next(name for name, suffixes in LANGUAGES.items() if suffix in suffixes)


@dataclass(frozen=True)
class QualityOptions:
    """What to scan and the budgets that bound the scan."""

    target: str = "."
    diff_base: Optional[str] = None
    max_files: int = 200_000
    max_depth: int = 12
    timeout_seconds: float = 15.0
    top_n: int = 15

    def __post_init__(self) -> None:
        timeout = self.timeout_seconds
        timeout_ok = type(timeout) in (int, float) and 0 < timeout <= 300
        valid = (
            _bounded_int(self.max_files, 1, 200_000)
            and _bounded_int(self.max_depth, 0, 100)
            and _bounded_int(self.top_n, 1, 500)
            and timeout_ok
        )
        if not valid:
            raise ValueError(
                "Expected max-files 1..200000, max-depth 0..100, "
                "top 1..500 and timeout (0, 300]"
            )


def _bounded_int(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


class _Scan:
    """Collect files in scope and analyse them for classification."""

    def __init__(
        self, root: Path, start: Path, diff_base: Optional[str], deadline: float
    ) -> None:
        self.root, self.start, self.deadline = root, start, deadline
        self.target = start.relative_to(root).as_posix()
        self.tree, self.blobs, self.current = (
            base._diff_scope(root, self.target, diff_base, deadline)
            if diff_base is not None
            else (None, {}, None)
        )
        self.gaps: Counter = Counter()
        self.counts: Counter = Counter()
        self.files: Dict[str, dict] = {}
        self.scripts: List[Tuple[str, str]] = []
        self.size = self.unchanged = 0

    def collect(self, max_files: int, max_depth: int) -> None:
        walker = base.walk(
            self.start,
            max_files=max_files,
            max_depth=max_depth,
            deadline=self.deadline,
            gaps=self.gaps,
        )
        for path in walker:
            name = path.relative_to(self.root).as_posix()
            if self.current is not None and name not in self.current:
                continue
            try:
                if not self._add(path, name):
                    break
            except (SyntaxError, RecursionError, ValueError, UnicodeDecodeError):
                self.gaps["unparsed"] += 1
                self.files.pop(name, None)
            except OSError:
                self.gaps["unreadable"] += 1

    def _add(self, path: Path, name: str) -> bool:
        """Load one file and analyse it if it is Python.

        Returns False once the byte budget is spent.
        """
        data = base._read_source(path)
        if len(data) > base.MAX_FILE_BYTES:
            self.gaps["file_size"] += 1
            return True
        self.size += len(data)
        if self.size > base.MAX_TOTAL_BYTES:
            self.gaps["byte_budget"] = 1
            return False
        previous, changed = None, None
        if self.tree is not None:
            if name not in self.blobs:
                changed = set(range(1, data.count(b"\n") + 2))
            elif self._unchanged(data, self.blobs[name]):
                self.unchanged += 1
                return True
            else:
                previous = base._git(
                    self.root, self.deadline, "cat-file", "blob", self.blobs[name]
                ).decode("utf-8-sig")
                changed = added_lines(self.root, self.tree, name, self.deadline)
        text = data.decode("utf-8-sig")
        language = _language(path.suffix.lower())
        item = {
            "language": language,
            "text": text,
            "previous": previous,
            "changed": changed,
        }
        self.files[name] = item
        if language != "python":
            self.scripts.append((name, path.suffix.lower()))
            return True
        item["analysis"] = analyze_python(text)
        item["previousAnalysis"] = _analyze_previous_python(previous)
        self.counts["python"] += 1
        return True

    def _unchanged(self, data: bytes, blob: str) -> bool:
        digest = hashlib.sha256 if len(self.tree) == 64 else hashlib.sha1
        return digest(f"blob {len(data)}\0".encode() + data).hexdigest() == blob

    def analyse_scripts(self) -> None:
        if not self.scripts:
            return
        sources = [(suffix, self.files[name]["text"]) for name, suffix in self.scripts]
        previous = [
            (suffix, self.files[name]["previous"])
            for name, suffix in self.scripts
            if self.files[name]["previous"] is not None
        ]
        try:
            results = analyze_scripts(sources + previous, self.deadline)
        except subprocess.TimeoutExpired:
            self._drop_scripts("timeout", 1)
            return
        except (OSError, subprocess.SubprocessError, ValueError):
            self._drop_scripts("js_parser", len(self.scripts))
            return
        earlier = iter(results[len(sources) :])
        for (name, _), analysis in zip(self.scripts, results[: len(sources)]):
            item = self.files[name]
            if item["previous"] is not None:
                item["previousAnalysis"] = next(earlier)
            if analysis is None:
                self.gaps["unparsed"] += 1
                self.files.pop(name)
                continue
            item["analysis"] = analysis
            self.counts[item["language"]] += 1

    def _drop_scripts(self, gap: str, amount: int) -> None:
        self.gaps[gap] += amount
        for name, _ in self.scripts:
            self.files.pop(name, None)


def _analyze_previous_python(text: Optional[str]) -> Optional[dict]:
    """None when the base does not parse; its functions then count as new."""
    if text is None:
        return None
    try:
        return analyze_python(text)
    except (SyntaxError, RecursionError, ValueError):
        return None


def _file_findings(
    name: str, item: dict, standard: Dict[str, Dict[str, object]]
) -> List[dict]:
    changed = item["changed"]
    rows = classify(item["analysis"], item.get("previousAnalysis"), changed)
    for row in line_findings(item["text"], standard, None):
        row["class"] = (
            "new" if changed is not None and row["line"] in changed else "legacy"
        )
        rows.append(row)
    findings = []
    for row in rows:
        severity, message = RULES[row["rule"]]
        setting = row.pop("setting", None)
        if row["rule"] == "style.line-length":
            row["limit"] = standard["maxLineLength"]["value"]
        source = standard[setting]["source"] if setting else ""
        findings.append(
            {
                "file": name,
                **row,
                "severity": severity,
                "message": message.format(limit=row.get("limit"), source=source),
            }
        )
    return findings


def _inventory_entry(
    name: str, item: dict, standard: Dict[str, Dict[str, object]]
) -> Optional[dict]:
    """Report a file's mixed legacy habits next to the standard new code meets."""
    counts = inventory(item["text"], item["analysis"]["patterns"])
    mixed_indent = counts.get("tabIndentLines") and counts.get("spaceIndentLines")
    mixed_endings = counts.get("crlfLines") and counts.get("lfLines")
    if (
        mixed_indent
        or mixed_endings
        or counts.get("varDeclarations")
        or counts.get("trailingSpaceLines")
    ):
        return {"file": name, **counts, "newCodeHeldTo": describe(standard)}
    return None


def _outcome(
    diffing: bool, blocking: int, findings: int, scanned: int, gaps: Counter
) -> str:
    if gaps:
        return "partial" if scanned else "inconclusive"
    if diffing:
        return (
            "new-findings" if blocking else "clean-change" if scanned else "no-changes"
        )
    return "findings" if findings else "no-findings"


def _sort_key(row: dict) -> tuple:
    """New and worsened first, errors before warnings, then by place."""
    severity = 0 if row["severity"] == "error" else 1
    return (CLASS_ORDER[row["class"]], severity, row["file"], row["line"], row["rule"])


def _collect(run: "_Scan", standards: dict) -> Tuple[List[dict], List[dict]]:
    """Return every file's findings, sorted, and the inventories of mixed files."""
    findings: List[dict] = []
    inventories = []
    for name in sorted(run.files):
        item = run.files[name]
        standard = standards[item["language"]]
        findings.extend(_file_findings(name, item, standard))
        entry = _inventory_entry(name, item, standard)
        if entry:
            inventories.append(entry)
    return sorted(findings, key=_sort_key), inventories


def _summary(findings: List[dict]) -> Dict[str, int]:
    by_class = Counter(row["class"] for row in findings)
    blocking = [row for row in findings if row["class"] != "legacy"]
    errors = sum(row["severity"] == "error" for row in blocking)
    keys = ("new", "worsened", "legacy")
    return {**{key: by_class[key] for key in keys}, "errors": errors}


def _legacy(findings: List[dict]) -> dict:
    legacy = [row for row in findings if row["class"] == "legacy"]
    per_file = Counter(row["file"] for row in legacy).most_common(10)
    return {
        "byRule": dict(Counter(row["rule"] for row in legacy)),
        "files": [{"file": name, "findings": count} for name, count in per_file],
    }


def scan(workspace: Path, options: Optional[QualityOptions] = None) -> dict:
    options = options or QualityOptions()
    root = workspace.resolve()
    deadline = time.monotonic() + options.timeout_seconds
    run = _Scan(root, base._target(root, options.target), options.diff_base, deadline)
    run.collect(options.max_files, options.max_depth)
    run.analyse_scripts()
    standards = {name: resolve_standard(root, name) for name in LANGUAGES}
    findings, inventories = _collect(run, standards)
    summary = _summary(findings)
    scanned = sum(run.counts.values())
    if not scanned and not run.gaps and run.tree is None:
        run.gaps["no_supported_files"] = 1
    blocking = summary["new"] + summary["worsened"]
    diffing = run.tree is not None
    languages = sorted({item["language"] for item in run.files.values()})
    return {
        "kind": "00bot-audit/quality-report",
        "schemaVersion": 1,
        "ok": not run.gaps,
        "outcome": _outcome(diffing, blocking, len(findings), scanned, run.gaps),
        "scope": {
            "target": run.target,
            "diffBase": run.tree,
            "filesScanned": scanned,
            "byLanguage": dict(run.counts),
            "unchanged": run.unchanged,
        },
        "standard": {language: standards[language] for language in languages},
        "limits": LIMITS,
        "summary": summary,
        "findings": findings[: options.top_n],
        "legacy": _legacy(findings),
        "inventory": inventories[:50],
        "gaps": dict(run.gaps),
    }
