#!/usr/bin/env python3
"""Editing and read-only agent runners for 00bot.

Only runners that can edit files may be credited with a fix: Claude Code and Codex.
`verify-only` runs no builder and says so. Every invocation is an argv list without a shell.
"""

from __future__ import annotations

import json
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if __package__:
    from .token_usage import normalize_usage
else:
    from token_usage import normalize_usage

EDITING_RUNNERS = ("claude", "codex")
RUNNERS = (*EDITING_RUNNERS, "verify-only")
CLAUDE_TOOLS = ["Read", "Edit", "Write", "Glob", "Grep"]
CLAUDE_READ_TOOLS = ["Read", "Glob", "Grep"]
MAX_OBSERVER_BYTES = 64 * 1024
LEGACY_RUNNER_HINTS = {
    "local": "`--runner local` did no work and always passed; use `--runner verify-only` to only run the checks, or `claude` / `codex` to build",
}
CHAT_PROVIDERS = (
    "openai", "openai-compatible", "anthropic", "gemini", "google", "xai", "grok", "ollama", "openrouter", "deepseek",
)


class RunnerRefused(RuntimeError):
    """The runner cannot be used as configured (missing binary or unsupported flag)."""


def validate_runner(runner: str) -> str:
    name = runner.lower().strip()
    if name in RUNNERS:
        return name
    if name in LEGACY_RUNNER_HINTS:
        raise ValueError(LEGACY_RUNNER_HINTS[name])
    if name in CHAT_PROVIDERS:
        raise ValueError(
            f"`--runner {name}` only returns chat text and cannot edit files; "
            "autopilot needs `claude` or `codex` (use `00bot run` for chat providers)"
        )
    raise ValueError(f"unknown runner '{runner}'; choose one of: {', '.join(RUNNERS)}")


def run_argv(argv: List[str], cwd: Path, timeout_sec: float, *, worker: bool = False) -> Tuple[int, bytes, bytes, bool]:
    """Run argv without a shell in its own process group so a timeout kills every child it started.

    A missing executable reports exit code 127 instead of raising."""
    popen_kwargs: Dict[str, Any] = {"start_new_session": True} if os.name == "posix" else {}
    if worker:
        popen_kwargs["env"] = {**os.environ, "ZEROBOT_WORKER": "1"}
    try:
        proc = subprocess.Popen(
            argv, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL, shell=False, **popen_kwargs,
        )
    except FileNotFoundError:
        return 127, b"", f"command not found: {argv[0]}".encode("utf-8"), False
    except OSError as exc:
        return 126, b"", f"cannot execute {argv[0]}: {exc.strerror}".encode("utf-8"), False
    try:
        out, err = proc.communicate(timeout=timeout_sec)
        timed_out = False
    except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            proc.kill()
        out, err = proc.communicate()
        if isinstance(exc, KeyboardInterrupt):
            raise
        timed_out = True
    return (proc.returncode if not timed_out else 124), out, err, timed_out


def _run(argv: List[str], cwd: Path, timeout_sec: float) -> Tuple[int, str, str, bool]:
    code, out, err, timed_out = run_argv(argv, cwd, timeout_sec, worker=True)
    return code, out.decode("utf-8", errors="replace"), err.decode("utf-8", errors="replace"), timed_out


def _binary(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise RunnerRefused(f"`{name}` is not on PATH; install it or choose another runner")
    return found


def cli_version(name: str, timeout_sec: float = 30) -> str:
    code, out, err, _ = _run([_binary(name), "--version"], Path.cwd(), min(30, timeout_sec))
    text = (out or err).strip().splitlines()
    return text[0].strip() if code == 0 and text else "unknown"


_SIGNED_OUT = re.compile(r"not logged in|not signed in|not authenticated|logged out|login required", re.IGNORECASE)
_SIGNED_IN = re.compile(r"\blogged in\b|\bsigned in\b|\bauthenticated\b", re.IGNORECASE)
_AUTH_PROBES = {"codex": ["login", "status"]}


def preflight(name: str, timeout_sec: float = 30) -> Dict[str, str]:
    """Check a runner before any planning starts, so a missing or signed-out CLI fails in seconds.

    Only a clear signed-out answer refuses the run. An unknown answer lets the run proceed."""
    binary = _binary(name)
    code, out, err, _ = _run([binary, "--version"], Path.cwd(), max(1.0, min(30, timeout_sec)))
    lines = (out or err).strip().splitlines()
    result = {"version": lines[0].strip() if code == 0 and lines else "unknown", "auth": "unknown"}
    probe = _AUTH_PROBES.get(name)
    if probe:
        code, out, err, timed_out = _run([binary, *probe], Path.cwd(), max(1.0, min(10, timeout_sec)))
        text = f"{out}\n{err}"
        if not timed_out and _SIGNED_OUT.search(text):
            result["auth"] = "missing"
        elif code == 0 and _SIGNED_IN.search(text):
            result["auth"] = "ok"
    if result["auth"] == "missing":
        raise RunnerRefused(f"`{name}` is not signed in; run `{name} login` and retry")
    return result


def _unsupported_flag(stderr: str) -> Optional[str]:
    rejected = re.search(
        r"\b(?:unknown|unexpected|unrecognized) (?:option|argument|subcommand)\b"
        r"(?:\s+['\"`]?(-{1,2}[\w-]+|resume)\b)?",
        stderr, re.IGNORECASE,
    )
    if not rejected:
        return None
    return rejected.group(0).replace("'", "").replace('"', "").replace("`", "")[:200]


def _session(value: Any) -> Optional[str]:
    if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]*", value):
        return value
    return None


def _claude_options(budget_usd: Optional[float], model: str) -> List[str]:
    options = []
    if budget_usd is not None:
        if type(budget_usd) not in (float, int) or not math.isfinite(budget_usd) or budget_usd <= 0:
            raise RunnerRefused("claude requires a positive remaining budget")
        amount = Decimal(str(budget_usd))
        options += ["--max-budget-usd", format(amount, ".2f" if amount.as_tuple().exponent >= -2 else "f")]
    if model:
        options += ["--model", model]
    return options


def claude_argv(
    binary: str,
    goal_line: str,
    brief: str,
    allowed_bash: List[List[str]],
    session_id: Optional[str],
    budget_usd: Optional[float],
    model: str = "",
) -> List[str]:
    tools = CLAUDE_TOOLS + [f"Bash({shlex.join(argv)})" for argv in allowed_bash]
    argv = [
        binary, "-p", goal_line,
        "--output-format", "json",
        "--append-system-prompt", brief,
        "--permission-mode", "dontAsk",
        "--allowedTools", *tools,
        *_claude_options(budget_usd, model),
    ]
    if session_id:
        argv += ["--resume", session_id]
    return argv


def codex_argv(
    binary: str,
    worktree: Path,
    brief: str,
    last_message: Path,
    model: str = "",
    session_id: Optional[str] = None,
    *,
    read_only: bool = False,
) -> List[str]:
    argv = [
        binary, "exec",
        "--cd", str(worktree),
        "--sandbox", "read-only" if read_only else "workspace-write",
    ]
    if read_only:
        argv += ["--ephemeral", "-c", 'approval_policy="never"']
    elif session_id:
        argv += ["resume", session_id]
    argv += ["--json", "-o", str(last_message)]
    if model:
        argv += ["--model", model]
    if read_only:
        argv.append("--")
    return argv + [brief]


def _claude_cost(
    payload: Dict[str, Any], runner_version: str, session_id: Optional[str], spent_usd: float
) -> Optional[float]:
    """Claude Code 2.1.277+ restores previous session spend on resume."""
    total = payload.get("total_cost_usd")
    if type(total) not in (float, int) or total < 0:
        return None
    try:
        if not math.isfinite(total):
            return None
    except OverflowError:
        return None
    if payload.get("subtype") == "error_during_execution" and total == 0:
        return None
    version = re.fullmatch(r"(\d+)\.(\d+)\.(\d+) \(Claude Code\)", runner_version)
    if session_id and version and tuple(map(int, version.groups())) >= (2, 1, 277):
        if payload.get("session_id") != session_id or total < spent_usd:
            return None
        return float(Decimal(str(total)) - Decimal(str(spent_usd)))
    return float(total)


def _claude_result(output: str) -> Dict[str, Any]:
    try:
        payload = json.loads(output)
    except ValueError:
        try:
            payload = json.loads(output.rstrip().splitlines()[-1])
        except (IndexError, ValueError):
            return {}
    if not isinstance(payload, dict) or payload.get("type", "result") != "result":
        return {}
    if not any(field in payload for field in ("result", "is_error", "subtype")):
        return {}
    return payload


def _codex_result(output: str, session_id: Optional[str]) -> Dict[str, Any]:
    completed = False
    usage = None
    message = ""
    usage_limit = False
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "thread.started":
            session_id = _session(event.get("thread_id")) or session_id
        elif kind == "turn.completed":
            completed = True
            usage = event.get("usage")
        elif kind == "turn.failed":
            completed = False
            error = event.get("error")
            error_message = error.get("message") if isinstance(error, dict) else error
            usage_limit = isinstance(error_message, str) and "usage limit" in error_message.lower()
        elif kind == "item.completed":
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") == "agent_message":
                text = item.get("text")
                message = text if isinstance(text, str) else ""
    return {
        "session_id": session_id,
        "usage": normalize_usage("codex", usage),
        "summary": message,
        "completed": completed,
        "usage_limit": usage_limit,
    }


def _run_claude(
    argv: List[str],
    worktree: Path,
    timeout_sec: float,
    *,
    session_id: Optional[str] = None,
    runner_version: str = "",
    spent_usd: float = 0.0,
    read_only: bool = False,
) -> Dict[str, Any]:
    code, out, err, timed_out = _run(argv, worktree, timeout_sec)
    flag = _unsupported_flag(err) if code not in (0, 124) else None
    if flag:
        raise RunnerRefused(f"claude rejected a flag autopilot needs: {flag}")
    payload = _claude_result(out)
    subtype = payload.get("subtype", "success")
    budget_exhausted = subtype == "error_max_budget_usd"
    failed = not payload or payload.get("is_error", False) is not False or subtype != "success"
    cost = _claude_cost(payload, runner_version, session_id, spent_usd)
    usage = payload.get("usage")
    if budget_exhausted or (subtype == "error_during_execution" and cost is None):
        usage = None
    summary = payload.get("result")
    if read_only:
        summary = summary if isinstance(summary, str) else ""
    else:
        summary = str(summary or err.strip() or ("Claude returned no valid result." if not payload else ""))[-1200:]
    return {
        "exit_code": code or int(failed),
        "session_id": _session(payload.get("session_id")) or session_id,
        "cost_usd": cost,
        "budget_exhausted": budget_exhausted,
        "usage": normalize_usage("claude", usage),
        "timed_out": timed_out,
        "summary": "Claude timed out." if timed_out else summary,
    }


def _run_codex(
    worktree: Path,
    brief: str,
    timeout_sec: float,
    scratch_dir: Path,
    model: str,
    *,
    session_id: Optional[str] = None,
    read_only: bool = False,
) -> Dict[str, Any]:
    scratch_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch_dir) as temporary:
        last_message = Path(temporary) / "codex-last.txt"
        argv = codex_argv(_binary("codex"), worktree, brief, last_message, model, session_id, read_only=read_only)
        code, out, err, timed_out = _run(argv, worktree, timeout_sec)
        flag = _unsupported_flag(err) if code not in (0, 124) else None
        if flag:
            raise RunnerRefused(f"codex rejected a flag autopilot needs: {flag}")
        result = _codex_result(out, session_id)
        if result["completed"] and last_message.is_file():
            if read_only:
                with last_message.open(encoding="utf-8", errors="surrogateescape", newline="") as stream:
                    result["summary"] = stream.read(MAX_OBSERVER_BYTES + 1)
            else:
                result["summary"] = last_message.read_text(encoding="utf-8", errors="replace")
    if not result.pop("completed"):
        code = code or 1
        result["summary"] = "Model provider usage limit reached" if result.get("usage_limit") else err or "Codex returned no completed turn."
    if not read_only:
        result["summary"] = result["summary"].strip()[-1200:]
    return {
        **result,
        "exit_code": code,
        "cost_usd": None,
        "timed_out": timed_out,
        "summary": "Codex timed out." if timed_out else result["summary"],
    }


def run_observer(
    *,
    runner: str,
    worktree: Path,
    brief: str,
    timeout_sec: float,
    scratch_dir: Path,
    model: str = "",
    budget_usd: Optional[float] = None,
) -> Dict[str, Any]:
    """Run one read-only planning or review session and retain its entire final response."""
    started = time.monotonic()
    result = _run_observer(runner=runner, worktree=worktree, brief=brief, timeout_sec=timeout_sec,
                           scratch_dir=scratch_dir, model=model, budget_usd=budget_usd)
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    return result


def _run_observer(
    *,
    runner: str,
    worktree: Path,
    brief: str,
    timeout_sec: float,
    scratch_dir: Path,
    model: str = "",
    budget_usd: Optional[float] = None,
) -> Dict[str, Any]:
    if not math.isfinite(timeout_sec) or timeout_sec <= 0:
        raise RunnerRefused("observer requires a positive finite timeout")
    if model.startswith("-"):
        raise RunnerRefused("invalid observer model")
    if runner == "claude":
        argv = [
            _binary("claude"), "-p", "--output-format", "json",
            "--restricted", "--strict-mcp-config", "--disable-slash-commands",
            "--no-session-persistence", "--permission-mode", "dontAsk",
            "--tools", *CLAUDE_READ_TOOLS, "--allowedTools", *CLAUDE_READ_TOOLS,
            *_claude_options(budget_usd, model), "--", brief,
        ]
        result = _run_claude(argv, worktree, timeout_sec, read_only=True)
        if budget_usd is not None:
            cost = result["cost_usd"]
            if cost is None or cost > budget_usd:
                result["budget_exhausted"] = result["budget_exhausted"] or cost is not None
                result["exit_code"] = result["exit_code"] or 1
    elif runner == "codex":
        if budget_usd is not None:
            raise RunnerRefused("a dollar budget requires the claude runner")
        result = _run_codex(worktree, brief, timeout_sec, scratch_dir, model, read_only=True)
    else:
        raise RunnerRefused("a read-only observer requires claude or codex")

    summary = result["summary"]
    try:
        size = len(summary.encode("utf-8"))
    except UnicodeEncodeError:
        size = 0
    if size > MAX_OBSERVER_BYTES:
        result["exit_code"] = result["exit_code"] or 1
        result["summary"] = "Observer output exceeded 64 KiB."
    elif not size or not summary.strip():
        result["exit_code"] = result["exit_code"] or 1
        result["summary"] = "Observer returned no valid text."
    return result


def run_round(
    runner: str,
    worktree: Path,
    goal_line: str,
    brief: str,
    allowed_bash: List[List[str]],
    session_id: Optional[str],
    budget_usd: Optional[float],
    timeout_sec: float,
    scratch_dir: Path,
    model: str = "",
    runner_version: str = "",
    spent_usd: float = 0.0,
) -> Dict[str, Any]:
    """Run a builder and return its status, session id, observed turn cost, token usage and duration."""
    started = time.monotonic()
    result = _run_round(runner, worktree, goal_line, brief, allowed_bash, session_id, budget_usd, timeout_sec,
                        scratch_dir, model, runner_version, spent_usd)
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    return result


def _run_round(
    runner: str,
    worktree: Path,
    goal_line: str,
    brief: str,
    allowed_bash: List[List[str]],
    session_id: Optional[str],
    budget_usd: Optional[float],
    timeout_sec: float,
    scratch_dir: Path,
    model: str = "",
    runner_version: str = "",
    spent_usd: float = 0.0,
) -> Dict[str, Any]:
    if runner == "verify-only":
        return {"exit_code": 0, "session_id": None, "cost_usd": None, "timed_out": False,
                "usage": None, "summary": "No builder ran (verify-only)."}

    if session_id is not None and not _session(session_id):
        raise RunnerRefused("invalid runner session id")

    if runner == "claude":
        argv = claude_argv(_binary("claude"), goal_line, brief, allowed_bash, session_id, budget_usd, model)
        return _run_claude(
            argv, worktree, timeout_sec, session_id=session_id, runner_version=runner_version, spent_usd=spent_usd,
        )

    if runner == "codex":
        return _run_codex(worktree, brief, timeout_sec, scratch_dir, model, session_id=session_id)

    raise ValueError(f"unknown runner '{runner}'")
