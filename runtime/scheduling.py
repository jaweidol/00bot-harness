"""Fleet cron windows, local healthchecks, and printable tick schedules."""

from __future__ import annotations

import datetime as dt
import json
import plistlib
import re
from pathlib import Path
from typing import Optional

import autopilot_state as state
import runtime_paths

_GREGORIAN_CYCLE_DAYS = 146_097


def _cron_values(field: str, minimum: int, maximum: int) -> set[int]:
    values = set()
    for part in field.split(","):
        match = re.fullmatch(r"(\*|[0-9]{1,2}(?:-[0-9]{1,2})?)(?:/([0-9]{1,2}))?", part)
        if not match:
            raise ValueError(f"invalid cron field {field!r}")
        span, step_text = match.groups()
        step = int(step_text or 1)
        start, end = minimum, maximum
        if span != "*":
            first, _, last = span.partition("-")
            start = int(first)
            if last:
                end = int(last)
            elif not step_text:
                end = start
        if not minimum <= start <= end <= maximum or step == 0:
            raise ValueError(f"invalid cron field {field!r} (expected {minimum}–{maximum}, positive step)")
        values.update(range(start, end + 1, step))
    return values


def cron_fields(expression: str) -> tuple[set[int], ...]:
    """Expand a numeric five-field cron, normalizing both Sunday spellings to 0."""
    parts = expression.split() if isinstance(expression, str) else []
    if len(parts) != 5:
        raise ValueError("expected five cron fields (minute hour day month weekday)")
    limits = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
    fields = tuple(_cron_values(part, low, high) for part, (low, high) in zip(parts, limits))
    if 7 in fields[4]:
        fields[4].remove(7)
        fields[4].add(0)
    return fields


def latest_cron_time(expression: str, now: dt.datetime) -> Optional[dt.datetime]:
    """Search one Gregorian cycle, scanning real minutes only on matching local dates."""
    minutes, hours, days, months, weekdays = cron_fields(expression)
    parts = expression.split()
    either_day = not parts[2].startswith("*") and not parts[4].startswith("*")
    cutoff = int(now.replace(second=0, microsecond=0).timestamp())
    today = now.toordinal()
    for ordinal in range(today, max(0, today - _GREGORIAN_CYCLE_DAYS), -1):
        date = dt.date.fromordinal(ordinal)
        if date.month not in months:
            continue
        day_matches = date.day in days
        weekday_matches = date.isoweekday() % 7 in weekdays
        if either_day:
            matches = day_matches or weekday_matches
        else:
            matches = day_matches and weekday_matches
        if not matches:
            continue
        midnight = dt.datetime.combine(date, dt.time.min, tzinfo=now.tzinfo)
        tomorrow = midnight + dt.timedelta(days=1)
        last = min(cutoff, int(tomorrow.timestamp()) - 60)
        for stamp in range(last, int(midnight.timestamp()) - 1, -60):
            candidate = dt.datetime.fromtimestamp(stamp, tz=now.tzinfo)
            if candidate.hour in hours and candidate.minute in minutes:
                return candidate
    return None


def _read_object(path: Path, label: str) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{label} contains invalid JSON") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must contain a JSON object")
    return value


def _due_routines(now: dt.datetime, records: dict) -> list[tuple[str, str]]:
    due = []
    for path in sorted(runtime_paths.data.agents.glob("*/automations/*/automation.json")):
        key = f"{path.parents[2].name}/{path.parent.name}"
        routine = _read_object(path, f"{key}/automation.json")
        if routine.get("enabled", True) is not True:
            continue
        trigger = routine.get("trigger", {})
        if not isinstance(trigger, dict):
            raise ValueError(f"{key} trigger must be an object")
        if trigger.get("type", "cron") != "cron":
            continue
        name = routine.get("name", routine.get("id", path.parent.name))
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{key} requires a routine name")
        try:
            window = latest_cron_time(trigger.get("cron"), now)
        except ValueError as exc:
            raise ValueError(f"{key} trigger.cron: {exc}") from exc
        previous = records.get(key, {})
        if not isinstance(previous, dict):
            raise ValueError(f"invalid routines.json entry for {key}")
        if not window or previous.get("unsupported") == name:
            continue
        if "lastRunAt" in previous:
            try:
                last = dt.datetime.fromisoformat(str(previous["lastRunAt"]).replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError(f"invalid routines.json lastRunAt for {key}") from exc
            if last.timestamp() >= window.timestamp():
                continue
        due.append((key, name))
    return due


def run_due_routines(workspace: Path, now: Optional[dt.datetime] = None) -> list[dict]:
    """Run under the caller's project lock. Only proposal counts and unsupported names leave the fleet."""
    import harness

    now = now or dt.datetime.now()
    path = state.project_dir(workspace) / "routines.json"
    records = _read_object(path, path.name) if path.exists() else {}
    actions = {
        "transcript-healthcheck": (harness.run_transcript_healthcheck, "proposals"),
        "routine-healthcheck": (harness.run_routine_healthcheck, "flags"),
    }
    last_run = now.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    reports = []
    unsupported = {}
    for key, name in _due_routines(now, records):
        if name not in actions:
            reports.append({"name": name, "status": "unsupported"})
            unsupported[key] = {"unsupported": name}
            continue
        action, field = actions[name]
        report = action()
        count = len(report.get(field, []))
        if count and not report.get("silent"):
            reports.append({"name": name, "proposals": count})
        records[key] = {"lastRunAt": last_run}
        state.write_json_atomic(path, records)
    if unsupported:
        records.update(unsupported)
        state.write_json_atomic(path, records)
    return reports


def interval_seconds(every: str) -> int:
    match = re.fullmatch(r"([1-9][0-9]{0,9})([smhd])", every) if isinstance(every, str) else None
    if not match:
        raise ValueError("--every requires a positive integer and unit s, m, h or d (e.g. 15m)")
    amount, unit = match.groups()
    seconds = int(amount) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    if seconds > 2_147_483_647:
        raise ValueError("--every exceeds the maximum of 2147483647 seconds")
    return seconds


def _cron_interval(seconds: int) -> str:
    if seconds % 60 == 0 and seconds < 3600 and 3600 % seconds == 0:
        return f"*/{seconds // 60} * * * *"
    if seconds == 86400:
        return "0 0 * * *"
    if seconds % 3600 == 0 and 86400 % seconds == 0:
        return f"0 */{seconds // 3600} * * *"
    raise ValueError("--every must divide an hour in whole minutes or a day in whole hours for cron")


def schedule_template(kind: str, workspace: Path, every: str = "15m") -> str:
    """Render only. The scheduler supplies the workspace path and resolves 00bot on PATH."""
    seconds = interval_seconds(every)
    key = state.project_key(workspace)
    command = (
        f'log_dir="${{ZEROBOT_HOME:-$HOME/.00bot}}/projects/{key}" && mkdir -p "$log_dir" && '
        'exec 00bot tick --workspace "${ZEROBOT_WORKSPACE:?Set ZEROBOT_WORKSPACE}" >>"$log_dir/tick.log" 2>&1'
    )
    if kind == "launchd":
        job = {
            "Label": f"local.00bot.tick.{key}",
            "EnvironmentVariables": {"ZEROBOT_WORKSPACE": "/path/to/workspace"},
            "ProgramArguments": ["/bin/sh", "-c", command],
            "StartInterval": seconds,
        }
        return plistlib.dumps(job).decode("utf-8").rstrip()
    if kind == "cron":
        return f'ZEROBOT_WORKSPACE="/path/to/workspace"\n{_cron_interval(seconds)} {command}'
    if kind == "github-actions":
        if seconds < 300:
            raise ValueError("GitHub Actions requires --every of at least 5m")
        return (
            "name: 00bot tick\n"
            "on:\n"
            "  schedule:\n"
            f"    - cron: '{_cron_interval(seconds)}'\n"
            "permissions: {}\n"
            "jobs:\n"
            "  tick:\n"
            "    runs-on: [self-hosted, linux]\n"
            "    env:\n"
            "      ZEROBOT_WORKSPACE: ${{ vars.ZEROBOT_WORKSPACE }}\n"
            "    steps:\n"
            "      - run: |\n"
            f"          {command}"
        )
    raise ValueError("schedule kind must be launchd, cron or github-actions")
