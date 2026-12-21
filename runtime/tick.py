"""Process one project queue item per lock acquisition, optionally in the foreground."""

from __future__ import annotations

import json
import time
from contextlib import nullcontext
from pathlib import Path
from typing import Optional

import agent_runners
import autopilot
import autopilot_state as state
import scheduling
import work_queue


def run_tick(
    workspace: Path, runner: str = "claude", repair_run: bool = False, factory: bool = False,
    *, expected_item: Optional[tuple[str, str]] = None, _lock_held: bool = False, **options,
) -> Optional[dict]:
    workspace = workspace.resolve()
    if state.stop_requested(workspace):
        return None
    if not workspace.is_dir():
        raise ValueError("--workspace must name an existing project directory")
    runner = agent_runners.validate_runner(runner)
    limits = ("max_rounds", "max_minutes", "runner_timeout", "budget_usd", "max_tokens")
    autopilot.validate_limits(runner, **{key: options[key] for key in limits if key in options})
    if factory:
        from factory import run_factory, validate_factory_options

        if repair_run:
            raise ValueError("--factory and --repair-run cannot be combined")
        validate_factory_options(runner, options.get("jobs", 2))
    else:
        for name in ("jobs", "planner_model", "reviewer_model", "core_model", "fast_model",
                     "optimize_context", "reuse_lessons", "route_skills", "planner_timeout", "reviewer_timeout",
                     "direct_fix", "speculative_review", "parallel_checks"):
            if name in options:
                prefix = "--no-" if name in ("optimize_context", "reuse_lessons", "route_skills", "direct_fix") else "--"
                raise ValueError(f"{prefix}{name.replace('_', '-')} requires --factory")
    if runner == "verify-only" and repair_run:
        raise ValueError("--repair-run requires an editing runner to produce a candidate commit")
    tick_id = state.new_run_id()
    try:
        lock = nullcontext() if _lock_held else state.project_lock(workspace, tick_id, stale_after_sec=600)
        with lock:
            if state.stop_requested(workspace):
                return None
            reports = scheduling.run_due_routines(workspace) if expected_item is None else []
            summary = {"tick": tick_id, "routines": reports}
            history = work_queue.read_items(workspace)
            item = work_queue.select_item(work_queue.load_queue(workspace), history)
            if item is None and repair_run:
                import repair_work

                item = work_queue.select_item(repair_work.load_repairs(workspace), history)
            if expected_item is not None and (item is None or (item["itemId"], item["digest"]) != expected_item):
                raise RuntimeError("Queue changed. Refresh before starting a new run.")
            if item is None or state.stop_requested(workspace):
                return summary if reports else None

            key = item["itemId"]
            previous = history.get(key, {})
            retry = previous.get("digest") == item["digest"]
            options.update(goal=item["goal"], workspace=workspace, runner=runner, item=item, _lock_held=True)
            if factory:
                result = run_factory(retry=retry, **options)
            else:
                signature = previous.get("lastSignature") if retry else None
                result = autopilot.run_autopilot_loop(previous_signature=signature, **options)
            summary.update(item=key, **result)
            if runner != "verify-only" and result["outcome"] != "stopped":
                entry = work_queue.record_result(workspace, item, history, result)
                summary["status"] = entry["status"]
                summary["attempts"] = entry["attempts"]
                summary["consecutiveFailures"] = entry["consecutiveFailures"]
            return summary
    except state.LockHeld:
        if expected_item is not None:
            raise
        return None


def run_foreground(workspace: Path, every: Optional[str] = None, **options) -> int:
    try:
        interval = scheduling.interval_seconds(every) if every is not None else None
        if interval and options.get("runner", "claude").strip().lower() == "verify-only":
            raise ValueError("--runner verify-only checks one queued item once. Omit --every.")
        while not state.stop_requested(workspace):
            result = run_tick(workspace, **options)
            code = 0
            if result:
                print(json.dumps(result, ensure_ascii=False, allow_nan=False), flush=True)
                code = {"converged": 0, "stopped": 0, "refused": 2}.get(result.get("outcome", "converged"), 1)
            if interval is None or code == 2:
                return code
            wake_at = time.monotonic() + interval
            while not state.stop_requested(workspace):
                remaining = wake_at - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(remaining, 1.0))
    except KeyboardInterrupt:
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(json.dumps({"outcome": "refused", "reason": str(exc)}, ensure_ascii=False), flush=True)
        return 2
    return 0
