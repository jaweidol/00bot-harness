#!/usr/bin/env python3
"""Offline self-benchmark for `00bot-harness` emitting one `00BOT_METRICS` record on stdout."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime"))

import audit_bridge  # noqa: E402
import factory_plan  # noqa: E402
import skill_router  # noqa: E402
import work_queue  # noqa: E402


def run_workload() -> dict:
    started = time.monotonic()
    tasks = 4
    passed = 0
    total_chars = 0

    # 1. Context-bounded Skill routing efficiency
    packet = skill_router.route_and_load("FactGate acceptance evidence manifest is incomplete", root=ROOT, max_chars=2400)
    total_chars += int(packet.get("chars", 0))
    if packet["routing"]["decision"] == "selected" and packet["chars"] <= 2400:
        passed += 1

    # 2. Planner DAG + file-ownership batching
    plan = factory_plan.validate_plan({
        "requirements": ["Isolate parallel task edits by ownedPaths"],
        "architecture": "Coordinator defers overlapping sibling tasks to subsequent batches.",
        "tasks": [
            {"id": "auth-core", "role": "backend", "goal": "Update auth core", "dependsOn": [], "ownedPaths": ["src/auth"]},
            {"id": "auth-login", "role": "backend", "goal": "Update login handler", "dependsOn": [], "ownedPaths": ["src/auth/login.py"]},
            {"id": "billing", "role": "backend", "goal": "Update billing handler", "dependsOn": [], "ownedPaths": ["src/billing"]},
        ],
    })
    ready = factory_plan.ready_tasks(plan, set())
    batch = factory_plan.select_non_conflicting_batch(ready, 2)
    total_chars += len(json.dumps(plan, separators=(",", ":")))
    if [t["id"] for t in batch] == ["auth-core", "billing"]:
        passed += 1

    # 3. Dependency-ordered queue selection
    with tempfile.TemporaryDirectory(prefix="00bot-bench-") as tmp:
        ws = Path(tmp).resolve()
        queue = ws / ".00bot" / "queue"
        queue.mkdir(parents=True)
        for qid, prio, deps in (("schema", 5, []), ("api", 10, ["schema"])):
            (queue / f"{qid}.json").write_text(json.dumps({
                "schemaVersion": 1,
                "id": qid,
                "goal": f"Implement {qid}",
                "priority": prio,
                "dependsOn": deps,
                "verify": [{"id": "check", "argv": ["python3", "-V"]}],
            }), encoding="utf-8")
        loaded = work_queue.load_queue(ws)
        first = work_queue.select_item(loaded, {})
        second = work_queue.select_item(loaded, {"queue:schema": {"status": "done", "digest": loaded[1]["digest"]}})
        if first and first["id"] == "schema" and second and second["id"] == "api":
            passed += 1

        # 4. Deterministic static bug probe
        sample = ws / "sample.py"
        sample.write_text("def check(ready):\n    assert (ready, 'not ready')\n", encoding="utf-8")
        scan = audit_bridge.run_bug_scan(ws, target="sample.py")
        if scan.get("ok") and scan.get("total", 0) >= 1:
            passed += 1

    duration_ms = max(1, int((time.monotonic() - started) * 1000))
    return {
        "workloadId": "00bot-core-factory-v1",
        "tasks": tasks,
        "passed": passed,
        "totalTokens": max(1, total_chars // 4),
        "durationMs": duration_ms,
    }


if __name__ == "__main__":
    print("00BOT_METRICS " + json.dumps(run_workload(), separators=(",", ":")))
