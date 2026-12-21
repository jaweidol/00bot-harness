"""Run discovery, one isolated factory job and optional delivery under one project lock."""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import time
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import autopilot
import autopilot_state as state
import factory
import factory_backlog
import factory_delivery as local
import factory_discovery as discovery
import factory_evaluation as evaluation
import factory_git
import factory_reports as reports
import scheduling
import work_queue


def _queue_checks(item: dict, project_steps: list[dict]) -> list[dict]:
    """Run the same project checks used for discovery alongside item-specific checks."""
    checks = list(project_steps)
    names = {step["id"] for step in checks}
    for step in item["verify"]:
        if any(existing["argv"] == step["argv"] and existing.get("cwd", ".") == step.get("cwd", ".")
               for existing in project_steps):
            continue
        name = step["id"]
        while name in names:
            name = "queue-" + name
        names.add(name)
        checks.append({**step, "id": name})
    return checks


@dataclass(frozen=True)
class Delivery:
    branch: str
    deploy: bool
    release: bool
    health: list[str]
    adapter: str
    target: str
    timeout: float
    rebase: bool = False

    def validate(self, workspace: Path, scan_only: bool) -> None:
        if self.branch:
            if scan_only:
                raise ValueError("--scan-only cannot request delivery")
            if self.branch.startswith("-") or state.git(
                workspace, ["check-ref-format", f"refs/heads/{self.branch}"], check=False
            ).returncode:
                raise ValueError("Invalid --merge-branch")
        elif self.deploy or self.release or self.health or self.adapter or self.target:
            raise ValueError("Delivery requires --merge-branch")
        if self.health and not self.deploy:
            raise ValueError("--health requires --deploy-local")
        autopilot.parse_verify_steps(self.health, self.timeout)
        if self.adapter or self.target:
            import delivery_adapter

            if not (self.deploy and self.release and self.adapter and self.target):
                raise ValueError("Use --delivery-adapter and --target with --deploy-local and --release-local")
            delivery_adapter.validate_options(workspace, adapter=self.adapter, target=self.target, timeout=self.timeout)


class Cycle:
    def __init__(self, workspace: Path, delivery: Delivery, every: Optional[str], again: bool):
        self.workspace = workspace
        self.delivery = delivery
        self.project = reports._local(state.home(), "projects", state.project_key(workspace))
        self.path = reports._local(self.project, "evolution.json")
        self.pending = reports._local(self.project, "pending-delivery.json")
        self.report = {
            "schemaVersion": 1, "cycleId": state.new_run_id(), "startedAt": state.now_iso(),
            "outcome": "running", "phase": "starting",
        }
        self.interval = 0
        if every:
            self.report["every"] = every
            if again:
                self.interval = scheduling.interval_seconds(every)

    def save(self, phase: str) -> None:
        self.report.update(phase=phase, updatedAt=state.now_iso())
        state.write_json_atomic(self.path, self.report)

    def finish(self, outcome: str, reason: str = "") -> dict:
        self.report.update(outcome=outcome, finishedAt=state.now_iso())
        if reason:
            self.report["reason"] = reports._text(reason, 1024)
        if self.interval and outcome != "refused" and not state.stop_requested(self.workspace, include_pause=False):
            wake = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=self.interval)
            self.report["nextAt"] = wake.isoformat(timespec="seconds").replace("+00:00", "Z")
        self.save("finished")
        return self.report

    def deliver(self, run_id: str, *, explicit: bool = False) -> dict:
        plan = self.delivery
        if not plan.branch:
            raise ValueError("Delivery requires --merge-branch")
        base, commit = local._candidate(self.workspace, run_id)
        self.report.update(runId=run_id, baseCommit=base, candidateCommit=commit)
        folder = reports._local(self.project, "runs", run_id)
        identity = {
            "runId": run_id, "candidateCommit": commit, "branch": plan.branch,
            "deploy": plan.deploy, "release": plan.release, "adapter": plan.adapter, "target": plan.target,
        }
        pending = local._read(self.pending)
        if pending and (any(pending.get(k) != v for k, v in identity.items())
                        or (not explicit and pending.get("healthDigest") != discovery._digest(plan.health))):
            return self.finish("blocked", "Finish the pending run using deliver with its original delivery options.")
        self.save("delivering")
        if not explicit or pending:
            # Save the intent before closing the task. An interrupted cycle resumes the same candidate.
            if not pending:
                state.write_json_atomic(self.pending, {**identity, "healthDigest": discovery._digest(plan.health)})
            run = reports.get_run(self.workspace, run_id)
            key = run["itemId"]
            history = work_queue.read_items(self.workspace)
            if not pending or history.get(key, {}).get("status") != "done":
                item = {"itemId": key, "digest": run["itemDigest"]}
                work_queue.record_result(self.workspace, item, history, run)
            self.report.update(itemId=key, source=key.split(":")[0], status="done", attempts=history[key]["attempts"])
        try:
            self.report["delivery"] = local.deliver(
                self.workspace, run_id, branch=plan.branch, deploy=plan.deploy, release=plan.release,
                health=plan.health, timeout=plan.timeout, rebase=plan.rebase, _lock_held=True,
            )
            if plan.adapter:
                import delivery_adapter

                self.save("promoting")
                self.report["promotion"] = delivery_adapter.promote(
                    self.workspace, run_id, adapter=plan.adapter, target=plan.target, timeout=plan.timeout,
                )
        except (ValueError, RuntimeError, OSError) as exc:
            receipt = local._read(reports._local(folder, "delivery.json"))
            if receipt:
                self.report["delivery"] = reports._flags(receipt, "merged", "deployed", "released")
            promotion = local._read(reports._local(folder, "promotion.json"))
            if promotion:
                self.report["promotion"] = {"status": reports._identifier(promotion.get("status"))}
            if promotion.get("status") == "rolled_back":
                state.write_json_atomic(self.pending, {})
            return self.finish("stopped" if state.stop_requested(self.workspace) else "failed", str(exc))
        state.write_json_atomic(self.pending, {})
        return self.finish("published" if plan.adapter else "delivered")

    def execute(self, scan_only: bool, self_upgrade: bool, options: dict, *, feed_bugs: bool = False,
                tolerance_ratio: float = 0.0) -> dict:
        workspace = self.workspace
        runner = options.setdefault("runner", "codex")
        factory.validate_factory_options(runner, options.get("jobs", 2))
        minutes = options.get("max_minutes", 30)
        timeout = self.delivery.timeout
        autopilot.validate_limits(runner, options.get("max_rounds", 3), minutes,
                                  options.get("runner_timeout", 900), options.get("budget_usd"),
                                  max_tokens=options.get("max_tokens"))
        deadline = time.monotonic() + minutes * 60
        base = state.resolve_base(workspace, "HEAD")
        self.report.update(baseCommit=base, selfUpgrade=self_upgrade)
        verify = options.get("verify") or []
        if self_upgrade:
            self.save("assessing")
            assessment = evaluation.self_assessment(workspace, base_commit=base)
            self.report["assessment"] = assessment
            if not assessment["eligible"]:
                return self.finish("refused", assessment["reason"])
            verify = verify or evaluation.self_verify(workspace, base)
        if self.delivery.branch:
            pending = local._read(self.pending)
            if pending:
                return self.deliver(pending.get("runId", ""))
            branch = state.git(workspace, ["symbolic-ref", "--quiet", "HEAD"], check=False).stdout.strip()
            dirty = local.has_blocking_dirty_tree(workspace, allow_untracked_queue=self.delivery.rebase)
            if branch != f"refs/heads/{self.delivery.branch}" or dirty:
                return self.finish("refused", "Check out the requested --merge-branch with a clean working tree.")

        self.save("scanning")
        scan = discovery.discover(workspace, base=base, verify=verify, verify_timeout=timeout,
                                  max_minutes=minutes, measure=self_upgrade, _lock_held=True)
        self.report["discovery"] = scan
        if scan_only or scan["outcome"] not in ("clean", "discovered"):
            return self.finish(scan["outcome"], scan["reason"])
        history = work_queue.read_items(workspace)
        if scan["items"]:
            item = work_queue.select_item(scan["items"], history)
            if not item:
                key = scan["items"][0]["itemId"]
                prior = history[key]
                self.report.update(itemId=key, source="discovery", runId=prior.get("lastRunId"))
                if prior["status"] == "blocked":
                    return self.finish("blocked", "Repeated failures for the same requirement.")
                return self.finish("skipped", "A reviewed candidate already exists for this requirement.")
            item = discovery.verified_item(workspace, item, verify, timeout)
        else:
            item = assessment["item"] if self_upgrade else work_queue.select_item(work_queue.load_queue(workspace), history)
            if not item and not self_upgrade and feed_bugs:
                bug_items = factory_backlog.discover_static_bugs(
                    workspace, base_commit=base, verify=verify, verify_timeout=timeout,
                )
                self.report["bugFeed"] = {"candidates": len(bug_items)}
                item = work_queue.select_item(bug_items, history)
            if not item:
                return self.finish("clean", assessment["reason"] if self_upgrade else scan["reason"])
            if self_upgrade and not evaluation.benchmark_ready(scan):
                return self.finish("blocked", "Supply a measurable 00BOT_METRICS benchmark and a separate regression check.")
            steps = discovery.verified_steps(workspace, base, scan["verifyDigest"], verify, timeout)
            item = {**item, "verify": _queue_checks(item, steps)}
        if state.resolve_base(workspace, "HEAD") != base:
            return self.finish("skipped", "HEAD changed during discovery. Scan the current revision again.")
        key = item["itemId"]
        self.report.update(itemId=key, source=key.split(":")[0])
        self.save("building")
        options["max_minutes"] = (deadline - time.monotonic()) / 60
        if options["max_minutes"] <= 0:
            return self.finish("limit", "Discovery consumed the time available for this cycle.")
        result = factory.run_factory(
            workspace=workspace, base=base, goal=item["goal"],
            item={**item, "selfUpgrade": self_upgrade, "protectChecks": True},
            retry=history.get(key, {}).get("digest") == item["digest"], _lock_held=True, **options,
        )
        self.report.update({k: result[k] for k in (
            "runId", "candidateCommit", "branch", "iterationsExecuted", "routing", "usage", "costUsd", "record",
        ) if k in result})
        outcome = result["outcome"]
        reason = result.get("reason", "")
        if outcome == "converged" and not result.get("candidateCommit") and (self_upgrade or scan["items"]):
            outcome, reason = "unchanged", "The run produced no source change."
        if self_upgrade and outcome == "converged":
            self.save("evaluating")
            remaining = (deadline - time.monotonic()) / 60
            if remaining <= 0:
                outcome, reason = "limit", "No time left for self-evaluation."
            else:
                comparison = evaluation.evaluate_candidate(
                    workspace, base, result["candidateCommit"], verify=verify,
                    verify_timeout=timeout, max_minutes=remaining, tolerance_ratio=tolerance_ratio,
                )
                path = reports._local(self.project, "runs", result["runId"], "evaluation.json")
                state.write_json_atomic(path, comparison)
                self.report["evaluation"] = comparison
                if not comparison["approved"]:
                    outcome, reason = comparison["status"], comparison["reason"]
        if outcome == "converged" and self.delivery.branch and result.get("candidateCommit"):
            return self.deliver(result["runId"])
        if outcome != "stopped":
            entry = work_queue.record_result(workspace, item, history, {**result, "outcome": outcome})
            self.report.update(status=entry["status"], attempts=entry["attempts"])
        return self.finish(outcome, reason)


def run_cycle(
    workspace: Path, *, scan_only: bool = False, self_upgrade: bool = False,
    feed_bugs: bool = False, rebase: bool = False, tolerance_ratio: float = 0.0,
    merge_branch: str = "", deploy_local: bool = False, release_local: bool = False,
    health: Optional[list[str]] = None, delivery_adapter: str = "", target: str = "",
    every: Optional[str] = None, again: bool = False, delivery_run_id: Optional[str] = None,
    _lock_held: bool = False, **options,
) -> dict:
    workspace = Path(workspace).resolve()
    try:
        factory_git.require_local_git()
        if not workspace.is_dir() or Path(state.git(workspace, [
            "rev-parse", "--show-toplevel",
        ]).stdout.strip()).resolve() != workspace:
            raise ValueError("--workspace must be the Git project root")
        delivery = Delivery(merge_branch, deploy_local, release_local, health or [], delivery_adapter, target,
                            options.get("verify_timeout", 300), rebase=rebase)
        delivery.validate(workspace, scan_only)
        cycle = Cycle(workspace, delivery, every, again)
        if cycle.project.resolve().is_relative_to(workspace):
            raise ValueError("Set ZEROBOT_HOME outside the project.")
        reports._local(cycle.project, "lock")
        lock = nullcontext() if _lock_held else state.project_lock(workspace, cycle.report["cycleId"], 600)
        with lock:
            try:
                if state.stop_requested(workspace):
                    return cycle.finish("stopped", "Project paused or stopped.")
                if delivery_run_id is not None:
                    return cycle.deliver(delivery_run_id, explicit=True)
                return cycle.execute(
                    scan_only, self_upgrade, options, feed_bugs=feed_bugs, tolerance_ratio=tolerance_ratio,
                )
            except ValueError as exc:
                return cycle.finish("refused", str(exc))
            except (OSError, RuntimeError) as exc:
                return cycle.finish("failed", str(exc))
    except state.LockHeld:
        return {"outcome": "busy", "reason": "Another run holds the project lock."}
    except (OSError, RuntimeError, ValueError) as exc:
        return {"outcome": "refused", "reason": reports._text(str(exc))}


def _emit(report: dict) -> int:
    print(json.dumps(report, ensure_ascii=False, allow_nan=False), flush=True)
    if report["outcome"] in ("clean", "discovered", "converged", "delivered", "published", "skipped", "stopped"):
        return 0
    return 2 if report["outcome"] == "refused" else 1


def run_delivery(workspace: Path, run_id: str, **options) -> int:
    return _emit(run_cycle(workspace, delivery_run_id=run_id, **options))


def _fresh_cycle(workspace: Path, options: dict) -> dict:
    """Use the newly checked-out runtime on the next cycle when 00bot updates its own checkout."""
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve())], cwd=workspace,
        input=json.dumps(options), text=True, stdout=subprocess.PIPE, check=False,
    )
    if result.returncode:
        raise RuntimeError("The updated 00bot runtime could not complete its cycle.")
    return json.loads(result.stdout)


def run_foreground(workspace: Path, every: Optional[str] = None, cycles: Optional[int] = None, **options) -> int:
    workspace = Path(workspace).resolve()
    try:
        interval = scheduling.interval_seconds(every) if every is not None else None
        if cycles is not None and (cycles < 1 or (cycles > 1 and not interval)):
            raise ValueError("--cycles must be positive and multiple cycles require --every")
        reload_runtime = (interval and options.get("self_upgrade") and options.get("merge_branch")
                          and Path(__file__).resolve().parent == workspace / "runtime")
        count = 0
        while True:
            count += 1
            again = bool(interval and (cycles is None or count < cycles))
            settings = {**options, "every": every, "again": again}
            report = _fresh_cycle(workspace, settings) if reload_runtime else run_cycle(workspace, **settings)
            code = _emit(report)
            if not again or code == 2:
                return code
            wake = time.monotonic() + interval
            while True:
                if state.stop_requested(workspace, include_pause=False):
                    return 0
                remaining = wake - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(remaining, 1.0))
    except KeyboardInterrupt:
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        return _emit({"outcome": "refused", "reason": reports._text(str(exc))})


if __name__ == "__main__":
    _emit(run_cycle(Path.cwd(), **json.load(sys.stdin)))
