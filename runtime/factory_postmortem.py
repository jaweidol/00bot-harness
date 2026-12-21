"""Project-scoped post-mortem distillation and local failure-recovery recall.

Unlike `factory_memory.py` (which shares fixed bitmask practices *across* different projects
without storing any project text), `factory_postmortem.py` stores sanitized, command-free
engineering lessons *within* one project's isolated state directory under `$ZEROBOT_HOME`.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Optional

import autopilot_state as state
import factory_plan
import factory_reports as reports
import work_queue
from factory_review import scrub

MAX_POSTMORTEMS = 64
MAX_RULE_CHARS = 320
_WORD = re.compile(r"[a-z0-9_./-]{3,}|[\u4e00-\u9fff]{2,}", re.IGNORECASE)


def _store_path(workspace: Path) -> Path:
    project = reports._local(state.home(), "projects", state.project_key(workspace))
    return reports._local(project, "postmortems.json")


def _clean_lesson(text: str) -> str:
    cleaned = " ".join(scrub(text, keep_examples=False).split())[:MAX_RULE_CHARS].strip()
    if not cleaned or factory_plan.COMMAND.search(cleaned):
        return ""
    return cleaned


def _keywords(text: str) -> set[str]:
    return {token.lower() for token in _WORD.findall(text[:4096])}


def _extract_lessons(record: dict) -> list[dict]:
    if record.get("workflow") != "factory" or record.get("planOnly") is True:
        return []
    iterations = record.get("iterations")
    if not isinstance(iterations, list) or not iterations:
        return []
    outcome = record.get("outcome")
    extracted: list[dict] = []

    if outcome == "converged" and len(iterations) > 1:
        for earlier in iterations[:-1]:
            if not isinstance(earlier, dict):
                continue
            status = earlier.get("status")
            if status == "verification-failed":
                failed_ids = [
                    str(c["id"]) for c in earlier.get("checks", [])
                    if isinstance(c, dict) and c.get("passed") is False and work_queue._text(c.get("id"))
                ][:4]
                if failed_ids:
                    rule = _clean_lesson(
                        f"Verify check contract(s) ({', '.join(failed_ids)}) early; prior run required rework before passing."
                    )
                    if rule:
                        extracted.append({"category": "verification-recovery", "recovered": True, "rule": rule})
            elif status == "changes-requested":
                findings = earlier.get("review", {}).get("findings") if isinstance(earlier.get("review"), dict) else []
                for finding in (findings or [])[:2]:
                    if isinstance(finding, str):
                        rule = _clean_lesson(f"Prevent recurring review defect: {finding}")
                        if rule:
                            extracted.append({"category": "review-recovery", "recovered": True, "rule": rule})
            elif status == "conflict":
                fb = str(earlier.get("feedback") or "")
                first_sentence = fb.split(".")[0].strip()
                rule = _clean_lesson(
                    f"Avoid parallel file collision ({first_sentence or 'overlapping edits'}); declare disjoint ownedPaths or explicit dependsOn."
                )
                if rule:
                    extracted.append({"category": "conflict-recovery", "recovered": True, "rule": rule})
    elif outcome in ("failed", "limit"):
        last = iterations[-1] if isinstance(iterations[-1], dict) else {}
        status = str(last.get("status") or outcome)
        sig = str(record.get("failureSignature") or last.get("failureSignature") or "")
        reason = str(record.get("reason") or "").splitlines()[0]
        rule = _clean_lesson(
            f"Prior {outcome} run ({status}{', ' + sig[:19] if sig else ''}): {reason or 'keep task scope small and verify incrementally'}."
        )
        if rule:
            extracted.append({"category": f"terminal-{outcome}", "recovered": False, "rule": rule})

    return extracted


def record_postmortem(workspace: Path, record: dict) -> int:
    """Distill and persist sanitized project-local postmortem lessons from a finished run."""
    workspace = Path(workspace).resolve()
    lessons = _extract_lessons(record)
    if not lessons:
        return 0
    run_id = str(record.get("runId") or "")
    path = _store_path(workspace)
    existing_entries: list[dict] = []
    if path.exists():
        reports._check_file(path)
        payload = work_queue._parse_json(path.read_bytes(), path.name)
        raw_list = payload.get("entries")
        if isinstance(raw_list, list):
            existing_entries = [item for item in raw_list if isinstance(item, dict) and isinstance(item.get("id"), str)]

    by_id = {entry["id"]: dict(entry) for entry in existing_entries}
    added = 0
    now = state.now_iso()
    for item in lessons:
        digest = hashlib.sha256(f"{item['category']}:{item['rule'].lower()}".encode("utf-8")).hexdigest()[:24]
        current = by_id.get(digest)
        if current:
            if current.get("lastRunId") == run_id:
                continue
            current["observations"] = int(current.get("observations", 1)) + 1
            current["recovered"] = bool(current.get("recovered") or item["recovered"])
            current["updatedAt"] = now
            if run_id:
                current["lastRunId"] = run_id
            added += 1
        else:
            by_id[digest] = {
                "id": digest,
                "category": item["category"],
                "recovered": item["recovered"],
                "rule": item["rule"],
                "observations": 1,
                "updatedAt": now,
                **({"lastRunId": run_id} if run_id else {}),
            }
            added += 1

    if not added:
        return 0
    ranked = sorted(
        by_id.values(),
        key=lambda e: (bool(e.get("recovered")), int(e.get("observations", 1)), str(e.get("updatedAt", ""))),
        reverse=True,
    )[:MAX_POSTMORTEMS]
    state.write_json_atomic(path, {"schemaVersion": 1, "entries": ranked})
    return added


def recall_postmortems(workspace: Path, goal: str, *, limit: int = 3) -> list[str]:
    """Recall up to `limit` relevant project-local postmortem lessons without mutating state."""
    workspace = Path(workspace).resolve()
    path = _store_path(workspace)
    if not path.exists():
        return []
    reports._check_file(path)
    payload = work_queue._parse_json(path.read_bytes(), path.name)
    entries = payload.get("entries")
    if not isinstance(entries, list) or not entries:
        return []
    goal_terms = _keywords(goal)
    scored = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        rule = _clean_lesson(str(entry.get("rule") or ""))
        if not rule:
            continue
        overlap = len(goal_terms & _keywords(rule))
        observations = int(entry.get("observations", 1)) if type(entry.get("observations")) is int else 1
        recovered = bool(entry.get("recovered"))
        if overlap > 0 or recovered or observations >= 2:
            scored.append(((overlap, recovered, observations, str(entry.get("updatedAt", ""))), rule))
    scored.sort(reverse=True)
    return [rule for _, rule in scored[:max(0, limit)]]
