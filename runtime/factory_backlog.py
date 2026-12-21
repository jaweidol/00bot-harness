"""Proactive static defect discovery and queue ticket generation for the software factory."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Optional

import audit_bridge
import autopilot
import autopilot_state as state
import factory_discovery
import factory_git
import work_queue
from factory_review import scrub

_SLUG = re.compile(r"[^a-z0-9]+")


def _clean_path(path: object) -> str:
    if not isinstance(path, str) or not path.strip() or work_queue.INVALID_PATH.search(path):
        return ""
    normalized = path.strip().removeprefix("./").strip("/")
    if not normalized or normalized == "." or ".." in Path(normalized).parts:
        return ""
    return normalized


def _ticket_id(file_path: str, rule: str) -> str:
    stem = _SLUG.sub("-", f"{Path(file_path).stem}-{rule}".lower()).strip("-")[:36] or "defect"
    suffix = hashlib.sha256(f"{file_path}:{rule}".encode("utf-8")).hexdigest()[:8]
    return f"audit-{stem}-{suffix}"


def _group_findings(checkout: Path, findings: list[dict], max_items: int) -> list[tuple[str, str, list[dict]]]:
    grouped: dict[tuple[str, str], list[dict]] = {}
    for row in findings:
        if not isinstance(row, dict):
            continue
        rel = _clean_path(row.get("file"))
        rule = str(row.get("rule") or "").strip()
        if not rel or not rule or not work_queue.IDENTIFIER.fullmatch(rule):
            continue
        if state.git(checkout, ["ls-files", "--error-unmatch", "--", rel], check=False).returncode != 0:
            continue
        grouped.setdefault((rel, rule), []).append(row)
    ordered = sorted(grouped.items(), key=lambda pair: (-len(pair[1]), pair[0][0], pair[0][1]))
    return [(rel, rule, rows) for (rel, rule), rows in ordered[:max(1, max_items)]]


def _build_goal(file_path: str, rule: str, rows: list[dict]) -> str:
    lines = sorted({int(row["line"]) for row in rows if type(row.get("line")) is int and row["line"] > 0})[:6]
    loc = f" (line{'s' if len(lines) != 1 else ''} {', '.join(map(str, lines))})" if lines else ""
    sample = scrub(str(rows[0].get("message") or "static defect candidate"), keep_examples=False).strip()
    verify_hint = scrub(str(rows[0].get("verify") or ""), keep_examples=False).strip()
    hint_clause = f" Verification focus: {verify_hint}" if verify_hint else ""
    return (
        f"Inspect and fix the static bug candidate `{rule}` in `{file_path}`{loc}: {sample}."
        f"{hint_clause} Add focused regression test coverage and ensure all verification checks pass."
    )


def discover_static_bugs(
    workspace: Path,
    *,
    base_commit: str = "HEAD",
    verify: Optional[list[str]] = None,
    verify_timeout: float = autopilot.DEFAULT_VERIFY_TIMEOUT,
    max_items: int = 5,
) -> list[dict]:
    """Scan a clean detached checkout at `base_commit` and return revision-bound factory items."""
    workspace = Path(workspace).resolve()
    factory_git.require_local_git()
    commit = state.resolve_base(workspace, base_commit)
    explicit_steps = autopilot.parse_verify_steps(verify or [], verify_timeout)
    path = state.run_paths(workspace, state.new_run_id())["worktree"].resolve()
    with factory_git.task_checkout(workspace, path.with_name(f"{path.name}-bugfeed"), commit) as checkout:
        steps = explicit_steps or factory_discovery._detect(checkout, verify_timeout)
        if not steps or all(factory_discovery._preparation(step["argv"]) for step in steps):
            return []
        report = audit_bridge.run_bug_scan(checkout, top_n=max(15, max_items * 4))
        if not report.get("ok") or not report.get("findings"):
            return []
        verify_digest = factory_discovery._verify_digest(steps)
        groups = _group_findings(checkout, report["findings"], max_items)

    items = []
    for index, (file_path, rule, rows) in enumerate(groups):
        lines = sorted({int(row["line"]) for row in rows if type(row.get("line")) is int and row["line"] > 0})
        digest = hashlib.sha256(
            json.dumps([commit, verify_digest, file_path, rule, lines], separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        ticket = _ticket_id(file_path, rule)
        items.append({
            "id": ticket,
            "itemId": f"audit:{ticket}",
            "digest": digest,
            "baseCommit": commit,
            "goal": _build_goal(file_path, rule, rows),
            "priority": max(1, 10 - index),
            "ownedPaths": [file_path],
            "origin": "audit-bugs",
            "verifyDigest": verify_digest,
            "verify": steps,
        })
    return items


def enqueue_static_bugs(
    workspace: Path,
    *,
    verify: Optional[list[str]] = None,
    verify_timeout: float = autopilot.DEFAULT_VERIFY_TIMEOUT,
    max_items: int = 3,
) -> dict:
    """Materialize proactive static bug findings into `.00bot/queue/*.json` without overwriting existing tickets."""
    workspace = Path(workspace).resolve()
    discovered = discover_static_bugs(
        workspace, base_commit="HEAD", verify=verify, verify_timeout=verify_timeout, max_items=max_items,
    )
    existing_items = work_queue.load_queue(workspace)
    existing_ids = {item["id"] for item in existing_items}
    history = work_queue.read_items(workspace)
    queue_dir = work_queue._confined(workspace, workspace / ".00bot" / "queue", ".00bot/queue")
    created = []
    skipped = []

    for candidate in discovered:
        ticket_id = candidate["id"]
        target = queue_dir / f"{ticket_id}.json"
        prior = history.get(f"queue:{ticket_id}", {})
        if ticket_id in existing_ids or target.exists() or prior.get("status") in ("done", "blocked"):
            skipped.append(ticket_id)
            continue
        queue_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "schemaVersion": 1,
            "id": ticket_id,
            "goal": candidate["goal"],
            "priority": candidate["priority"],
            "enabled": True,
            "origin": "audit-bugs",
            "ownedPaths": candidate["ownedPaths"],
            "verify": [
                {
                    "id": step["id"],
                    "argv": step["argv"],
                    "cwd": step.get("cwd", "."),
                    "timeoutSec": step.get("timeoutSec", verify_timeout),
                }
                for step in candidate["verify"]
            ],
        }
        state.write_json_atomic(target, payload)
        created.append(f".00bot/queue/{target.name}")
    return {
        "discovered": len(discovered),
        "enqueued": len(created),
        "files": created,
        "skipped": skipped,
    }
