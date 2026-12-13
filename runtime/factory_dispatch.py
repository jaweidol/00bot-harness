"""Local Web control for bounded, project-locked factory runs."""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path

import autopilot_state as state
import factory
import factory_reports as reports
import tick
import work_queue
from factory_review import scrub

MAX_AUTO_ATTEMPTS = 10
IDLE = {
    "running": False, "action": None, "itemId": None, "attempts": 0,
    "runId": None, "outcome": None, "reason": None,
}


def _confirmed_queue(workspace: Path, data: dict) -> list[tuple[str, str]]:
    first = {"itemId": data.get("itemId"), "digest": data.get("digest")}
    if not (reports._identifier(first["itemId"], reports.ITEM_ID)
            and reports._identifier(first["digest"], reports.DIGEST)):
        raise ValueError("An itemId and digest are required.")
    requested = data.get("items") if data["action"] == "auto" else [first]
    if not isinstance(requested, list) or not requested or requested[0] != first:
        raise ValueError("Confirm the first item and the ordered queue snapshot.")
    pending = [
        {"itemId": item["itemId"], "digest": item["digest"]}
        for item in reports._queue(workspace) if item["status"] in ("pending", "active")
    ]
    if requested != pending[:len(requested)]:
        raise RuntimeError("Queue changed. Refresh before starting a new run.")
    return [(item["itemId"], item["digest"]) for item in requested]


def _direct_options(data: dict) -> dict:
    if not work_queue._text(data.get("goal")):
        raise ValueError("A goal is required.")
    options = {"goal": data["goal"]}
    if data["action"] == "rework":
        if not reports._identifier(data.get("parent_run_id"), reports.RUN_ID):
            raise ValueError("A previous run is required.")
        base = data.get("base")
        if base is not None:
            if not reports._identifier(base, reports.COMMIT):
                raise ValueError("Rework requires a candidate commit.")
            options["base"] = base
        options.update(parent_run_id=data["parent_run_id"], item=data.get("item"))
    return options


def _submitted(receipt: Path, signature: str) -> bool:
    if not receipt.exists():
        return False
    reports._check_file(receipt)
    if json.loads(receipt.read_text(encoding="utf-8")) != signature:
        raise RuntimeError("This requestId was already used for another action.")
    return True


class FactoryDispatch:
    def __init__(self, options: dict):
        self._options = dict(options)
        self._guard = threading.RLock()
        self._jobs: dict[Path, dict] = {}
        self._closed = threading.Event()

    def close(self) -> None:
        self._closed.set()

    def status(self, workspace: Path) -> dict:
        workspace = workspace.resolve()
        with self._guard:
            return {
                **self._jobs.get(workspace, IDLE),
                "paused": state.web_pause_path(workspace).exists(),
                "stop": state.stop_requested(workspace, include_pause=False),
                "locked": state.project_locked(workspace),
            }

    def action(self, workspace: Path, data: dict) -> dict:
        workspace = workspace.resolve()
        action = data.get("action")
        with self._guard:
            if action == "pause":
                state.write_json_atomic(state.web_pause_path(workspace), {"pausedAt": state.now_iso()})
            elif action == "resume":
                state.web_pause_path(workspace).unlink(missing_ok=True)
            elif action in ("start", "auto", "run", "rework", "scan", "evolve"):
                if not self._submit(workspace, data):
                    return {**self.status(workspace), "duplicate": True}
            else:
                raise ValueError("Unknown factory action.")
            return self.status(workspace)

    def _submit(self, workspace: Path, data: dict) -> bool:
        request_id = data.get("requestId")
        if not work_queue._text(request_id):
            raise ValueError("A requestId is required.")
        key = hashlib.sha256(request_id.encode()).hexdigest()
        root = state.project_dir(workspace, create=False)
        receipt = reports._local(root, "web-requests", f"{key}.json")
        signature = hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()
        if _submitted(receipt, signature):
            return False
        if self._closed.is_set() or state.stop_requested(workspace):
            raise RuntimeError("Factory dispatch is stopped.")
        if self._jobs.get(workspace, IDLE)["running"]:
            raise RuntimeError("This project is busy.")
        with ExitStack() as locks:
            lock_path = reports._local(root, "lock")
            if lock_path.exists():
                reports._check_file(lock_path)
            locks.enter_context(state.project_lock(workspace, state.new_run_id(), stale_after_sec=600))
            if _submitted(receipt, signature):
                return False
            action = data["action"]
            queue = _confirmed_queue(workspace, data) if action in ("start", "auto") else []
            options = self._options.copy()
            if action in ("run", "rework"):
                options.update(_direct_options(data))
            job = {**IDLE, "running": True, "action": action, "itemId": queue[0][0] if queue else None}
            state.write_json_atomic(receipt, signature)
            ownership = locks.pop_all()
            try:
                worker = threading.Thread(
                    target=self._execute, args=(ownership, workspace, job, queue, options), daemon=False,
                )
                worker.start()
            except BaseException:
                with ownership:
                    receipt.unlink(missing_ok=True)
                raise
            self._jobs[workspace] = job
            return True

    def _execute(self, ownership: ExitStack, workspace: Path, job: dict, queue: list, options: dict) -> None:
        try:
            with ownership:
                self._consume(workspace, job, queue, options)
        except (ValueError, RuntimeError) as exc:
            with self._guard:
                job.update(outcome="refused", reason=scrub(str(exc))[:512])
        except Exception as exc:
            with self._guard:
                job.update(outcome="failed", reason=f"Factory dispatch failed ({type(exc).__name__}).")
        finally:
            with self._guard:
                job["running"] = False

    def _consume(self, workspace: Path, job: dict, queue: list, options: dict) -> None:
        deadline = time.monotonic() + options.get("max_minutes", 30.0) * 60
        budget = options.get("budget_usd")
        remaining = Decimal(str(budget)) if budget is not None else None
        for attempt in range(MAX_AUTO_ATTEMPTS):
            if self._closed.is_set() or state.stop_requested(workspace):
                with self._guard:
                    job.update(outcome="stopped", reason="Factory dispatch is stopped.")
                return
            if attempt:
                options["max_minutes"] = (deadline - time.monotonic()) / 60
                if options["max_minutes"] <= 0:
                    break
                with self._guard:
                    job.update(itemId=queue[0][0], runId=None, outcome=None, reason=None)
            if queue:
                result = tick.run_tick(workspace, factory=True, expected_item=queue[0], _lock_held=True, **options)
            elif job["action"] in ("scan", "evolve"):
                import factory_evolution

                result = factory_evolution.run_cycle(
                    workspace, _lock_held=True, scan_only=job["action"] == "scan", **options,
                )
            else:
                result = factory.run_factory(workspace=workspace, _lock_held=True, **options)
            with self._guard:
                if not result:
                    job.update(outcome="stopped", reason="Factory dispatch is stopped.")
                    return
                job.update(attempts=attempt + 1, runId=result.get("runId"), outcome=result["outcome"],
                           reason=result.get("reason"))
            if job["action"] != "auto" or result["outcome"] not in ("converged", "failed"):
                return
            if result["status"] in ("blocked", "done"):
                queue.pop(0)
            if not queue:
                return
            if remaining is not None:
                if result.get("costUsd") is None:
                    break
                remaining -= Decimal(str(result["costUsd"]))
                if remaining <= 0:
                    break
                amount = float(remaining)
                options["budget_usd"] = math.nextafter(amount, 0.0) if Decimal(str(amount)) > remaining else amount
        with self._guard:
            job.update(outcome="limit", reason="Automatic queue attempt, time or spending limit reached.")
