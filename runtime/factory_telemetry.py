"""Failure classes, provider cooldowns and run statistics for factory runs.

Factory runs used to fail without saying why or how long each stage took. This module classifies
each failed runner call, pauses a project briefly after a provider usage limit so scheduled ticks
stop burning time on calls that cannot succeed, and summarizes past run records into the numbers
used to judge speed and reliability work.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import statistics
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import autopilot_state as state

FAILURE_CLASSES = ("timeout", "usage-limit", "auth", "budget", "crash")
DEFAULT_COOLDOWN_SEC = 900
MIN_COOLDOWN_SEC = 60
MAX_COOLDOWN_SEC = 6 * 3600
_USAGE = re.compile(
    r"usage limit|rate[ -]?limit|quota (?:exceeded|exhausted)|insufficient[_ ]quota|too many requests|\b429\b"
    r"|overloaded|credit balance",
    re.IGNORECASE,
)
_AUTH = re.compile(
    r"not (?:logged|signed) in|log ?in required|unauthori[sz]ed|\b401\b|authentication (?:failed|required|error)"
    r"|invalid (?:api[ _-]?key|x-api-key|credentials)",
    re.IGNORECASE,
)
_RETRY_AFTER = re.compile(
    r"(?:try again|retry|resets?)\D{0,24}?\bin\s+(\d+(?:\.\d+)?)\s*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)\b",
    re.IGNORECASE,
)


def classify(turn: Dict[str, Any]) -> Optional[str]:
    """Return why a runner call failed, or None when it succeeded."""
    if turn.get("timed_out"):
        return "timeout"
    if turn.get("budget_exhausted"):
        return "budget"
    if not turn.get("exit_code"):
        return None
    if turn.get("usage_limit"):
        return "usage-limit"
    return classify_text(str(turn.get("summary") or "")) or "crash"


def classify_text(text: str) -> Optional[str]:
    if _USAGE.search(text):
        return "usage-limit"
    if _AUTH.search(text):
        return "auth"
    return None


def classify_reason(outcome: Optional[str], reason: str) -> Optional[str]:
    """Derive a failure class from a finished run's outcome and reason, including older records."""
    if outcome in (None, "converged", "planned", "stopped"):
        return None
    text = reason or ""
    if re.search(r"timed out|--max-minutes reached", text):
        return "timeout"
    if "--budget-usd" in text:
        return "budget"
    known = classify_text(text)
    if known:
        return known
    if "exited with code" in text:
        return "crash"
    return "refused" if outcome == "refused" else "other"


def retry_after_sec(text: str) -> int:
    match = _RETRY_AFTER.search(text or "")
    if not match:
        return DEFAULT_COOLDOWN_SEC
    unit = match.group(2).lower()[0]
    seconds = float(match.group(1)) * {"s": 1, "m": 60, "h": 3600}[unit]
    return int(min(max(seconds, MIN_COOLDOWN_SEC), MAX_COOLDOWN_SEC))


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _parse_time(value: Any) -> Optional[dt.datetime]:
    if not isinstance(value, str):
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)


def cooldown_path(workspace: Path) -> Path:
    return state.project_dir(workspace) / "cooldown.json"


def set_cooldown(workspace: Path, runner: str, reason: str, seconds: int) -> Dict[str, Any]:
    until = _now() + dt.timedelta(seconds=seconds)
    record = {
        "runner": runner,
        "until": until.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "reason": reason[:300],
    }
    state.write_json_atomic(cooldown_path(workspace), record)
    return record


def active_cooldown(workspace: Path, runner: str) -> Optional[Dict[str, Any]]:
    """Return the provider pause for this runner while it lasts. A malformed file never blocks work."""
    path = state.project_dir(workspace, create=False) / "cooldown.json"
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or record.get("runner") != runner:
        return None
    until = _parse_time(record.get("until"))
    if until is None or until <= _now():
        return None
    return record


def _seconds(start: Any, end: Any) -> Optional[float]:
    first, last = _parse_time(start), _parse_time(end)
    if first is None or last is None or last < first:
        return None
    return (last - first).total_seconds()


def run_summary(record: Dict[str, Any]) -> Dict[str, Any]:
    calls = [call for call in record.get("calls", []) if isinstance(call, dict)]
    stages: Dict[str, float] = {}
    timed = False
    for call in calls:
        duration = call.get("durationMs")
        if type(duration) in (int, float) and duration >= 0:
            timed = True
            stages[str(call.get("stage"))] = stages.get(str(call.get("stage")), 0.0) + duration / 1000
    outcome = record.get("outcome")
    failure = record.get("failureClass") or classify_reason(outcome, str(record.get("reason") or ""))
    return {
        "runId": record.get("runId"),
        "outcome": outcome,
        "planOnly": record.get("planOnly") is True or outcome == "planned",
        "wallSeconds": _seconds(record.get("startedAt"), record.get("finishedAt")),
        "failureClass": failure,
        "stageSeconds": {key: round(value, 3) for key, value in stages.items()} if timed else None,
        "resumedFrom": record.get("resumedFrom"),
    }


def summarize(records: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    runs = [run_summary(record) for record in records]
    finished = [run for run in runs if run["outcome"] and run["wallSeconds"] is not None]
    real = [run for run in finished if not run["planOnly"]]
    converged = [run for run in real if run["outcome"] == "converged"]
    useful = ("converged", "planned")
    wall = sum(run["wallSeconds"] for run in finished)
    wasted = sum(run["wallSeconds"] for run in finished if run["outcome"] not in useful)
    stage_totals: Dict[str, float] = {}
    for run in finished:
        for stage, seconds in (run["stageSeconds"] or {}).items():
            stage_totals[stage] = stage_totals.get(stage, 0.0) + seconds
    return {
        "runs": len(runs),
        "unfinished": len(runs) - len(finished),
        "planOnly": len(finished) - len(real),
        "failed": sum(1 for run in finished if run["outcome"] not in ("converged", "planned")),
        "buildRuns": len(real),
        "converged": len(converged),
        "convergenceRate": round(len(converged) / len(real), 3) if real else None,
        "medianSecondsToConverge": (
            round(statistics.median(run["wallSeconds"] for run in converged), 1) if converged else None
        ),
        "wallSeconds": round(wall, 1),
        "wastedSeconds": round(wasted, 1),
        "wastedShare": round(wasted / wall, 3) if wall else None,
        "outcomes": dict(Counter(run["outcome"] for run in finished)),
        "failureClasses": dict(Counter(run["failureClass"] for run in finished if run["failureClass"])),
        "runsWithStageTiming": sum(1 for run in finished if run["stageSeconds"] is not None),
        "stageSeconds": {key: round(value, 1) for key, value in sorted(stage_totals.items())},
    }


def load_records(workspace: Optional[Path]) -> List[Dict[str, Any]]:
    """Read factory run records for one project, or for every project when workspace is None."""
    if workspace is None:
        paths = sorted((state.home() / "projects").glob("*/runs/*/run.json"), key=lambda path: path.parent.name)
    else:
        runs = state.project_dir(workspace, create=False) / "runs"
        paths = sorted(runs.glob("*/run.json")) if runs.is_dir() else []
    records = []
    for path in paths:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get("workflow") == "factory":
            records.append(record)
    return records


def stats(workspace: Optional[Path], last: Optional[int] = None) -> Dict[str, Any]:
    records = load_records(workspace)
    if last is not None:
        records = records[-last:]
    summary = summarize(records)
    cooldowns = [active_cooldown(workspace, runner) for runner in ("claude", "codex")] if workspace else []
    summary["cooldowns"] = [entry for entry in cooldowns if entry]
    return summary


def format_stats(summary: Dict[str, Any]) -> str:
    def pct(value: Optional[float]) -> str:
        return "n/a" if value is None else f"{value * 100:.0f}%"

    lines = [
        f"Factory runs: {summary['buildRuns']} build runs, {summary['planOnly']} plan-only, "
        f"{summary['unfinished']} unfinished, {summary['failed']} ended without a result",
        f"Build runs converged: {summary['converged']} of {summary['buildRuns']} ({pct(summary['convergenceRate'])})",
        f"Median time to converge: "
        + ("n/a" if summary["medianSecondsToConverge"] is None else f"{summary['medianSecondsToConverge']:.0f} s"),
        f"Time spent: {summary['wallSeconds'] / 60:.1f} min, lost to runs that ended without a result: "
        f"{summary['wastedSeconds'] / 60:.1f} min ({pct(summary['wastedShare'])})",
    ]
    if summary["failureClasses"]:
        lines.append("Failures: " + ", ".join(f"{key} {value}" for key, value in sorted(summary["failureClasses"].items())))
    if summary["stageSeconds"]:
        lines.append(
            f"Stage time ({summary['runsWithStageTiming']} timed runs): "
            + ", ".join(f"{key} {value:.0f} s" for key, value in summary["stageSeconds"].items())
        )
    for entry in summary.get("cooldowns", []):
        lines.append(f"Paused: {entry['runner']} until {entry['until']} after a provider usage limit")
    return "\n".join(lines)
