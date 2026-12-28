"""Plan, build, verify and independently review one goal on an isolated branch."""

from __future__ import annotations

import json
import math
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack, nullcontext
from decimal import Decimal
from pathlib import Path
from typing import Callable, Optional

import agent_runners
import autopilot
import autopilot_state as state
import factory_discovery
import factory_git
import factory_memory
import factory_plan
import factory_postmortem
import factory_review
import factory_telemetry
import skill_router
import token_usage
from factory_review import scrub
from factory_routing import ModelPolicy, PromptContext, Route, context_mode


DIRECT_FIX_TASK = {
    "id": "fix", "role": "developer", "dependsOn": [],
    "goal": "Make the failing verification checks pass. Change the implementation, not the checks or tests.",
}
STAGE_TIMEOUT_KEYS = {"planner": "plannerTimeoutSec", "reviewer": "reviewerTimeoutSec"}
RUN_ID_PATTERN = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{4}")


class RunHalted(RuntimeError):
    def __init__(self, outcome: str, reason: str):
        super().__init__(reason)
        self.outcome = outcome


def validate_factory_options(runner: str, jobs: int) -> None:
    if runner not in agent_runners.EDITING_RUNNERS:
        raise ValueError("factory requires --runner claude or codex, including for --plan-only")
    _validate_jobs(jobs)


def _validate_jobs(jobs: int) -> None:
    if type(jobs) is not int or not 1 <= jobs <= 8:
        raise ValueError("--jobs must be between 1 and 8")


def run_auto(
    goal: str, workspace: Path, *, execute: bool = False, runner: str = "", jobs: Optional[int] = None,
    verify: Optional[list[str]] = None, verify_timeout: float = autopilot.DEFAULT_VERIFY_TIMEOUT,
    max_tokens: Optional[int] = None, budget_usd: Optional[float] = None, model: str = "",
    max_rounds: int = 3, max_minutes: float = 30.0, runner_timeout: float = 900.0,
) -> dict:
    """Preview locally. Only an explicit, bounded Factory request can start other agents."""
    preview = {"outcome": "preview"}
    try:
        decision = skill_router.route(goal, project=True)
        selected = decision.get("selected") or {}
        workflow = selected.get("workflow") or {}
        dispatch = workflow.get("dispatch") or {
            "mode": "specialist" if selected else "read-only", "jobs": 0, "independentReview": False,
            "reason": "specialist-route" if selected else decision["decision"],
        }
        preview.update(skillId=selected.get("skillId"), routeId=selected.get("routeId"),
                       level=workflow.get("level"), dispatch=dispatch)
        if jobs is not None:
            _validate_jobs(jobs)
            dispatch["jobs"] = min(jobs, dispatch["jobs"])
        if not execute:
            return preview
        if dispatch["mode"] != "factory" or not selected.get("allowImplementation"):
            raise ValueError(f"{dispatch['mode']} route: no Factory execution; return to the host")
        if runner not in agent_runners.EDITING_RUNNERS:
            raise ValueError("auto --execute requires --runner codex or claude")
        if not verify:
            raise ValueError("auto --execute requires an approved --verify command")
        if max_tokens is None and budget_usd is None:
            raise ValueError("auto --execute requires --max-tokens or a Claude --budget-usd")
    except ValueError as exc:
        return {**preview, "outcome": "refused", "reason": scrub(str(exc))}
    result = run_factory(
        goal, workspace, verify=verify, runner=runner, jobs=dispatch["jobs"], verify_timeout=verify_timeout,
        max_tokens=max_tokens, budget_usd=budget_usd, reuse_lessons=False, _auto_route=decision, model=model,
        max_rounds=max_rounds, max_minutes=max_minutes, runner_timeout=runner_timeout,
    )
    return {**preview, **result}


def _touched_paths(checkout: Path) -> list[str]:
    entries = state.git(checkout, [
        "-c", "core.quotePath=false", "status", "--porcelain", "-z",
        "--untracked-files=all", "--ignore-submodules=none",
    ]).stdout.split("\0")
    touched = []
    index = 0
    while index < len(entries):
        raw = entries[index]
        index += 1
        if len(raw) < 4:
            continue
        code, path = raw[:2], raw[3:]
        touched.append(path)
        if ("R" in code or "C" in code) and index < len(entries) and entries[index]:
            touched.append(entries[index])
            index += 1
    return touched


class FactoryRun:
    """Only the coordinator updates the journal, spends the budget and advances HEAD."""

    def __init__(
        self, workspace: Path, goal: str, runner: str, policy: ModelPolicy, limits: dict,
        optimize_context: bool, reuse_lessons: bool, retry: bool, route_skills: bool = True,
    ):
        self.workspace = workspace
        self.goal = scrub(goal)
        self.runner = runner
        self.policy = policy
        self.retry = retry
        self.route_skills = route_skills
        self.auto_route: Optional[dict] = None
        self._skill_packet: Optional[dict] = None
        self.protect_checks = False
        self.routing = {
            "coreModel": scrub(policy.core_model), "fastModel": scrub(policy.fast_model),
            "optimizeContext": optimize_context, "reuseLessons": reuse_lessons,
            "lessonsRecalled": 0, "lessonsLearned": 0,
            "skills": {
                "enabled": route_skills,
                "decision": "pending" if route_skills else "disabled",
                "contentLoaded": False,
            },
        }
        self.limits = limits
        self.run_id = state.new_run_id()
        self.branch = f"00bot/{self.run_id}"
        paths = state.run_paths(workspace, self.run_id)
        self.worktree = paths["worktree"].absolute()
        self.record_path = paths["run_dir"].absolute() / "run.json"
        self.calls: list[dict] = []
        self.iterations: list[dict] = []
        self.rejected_trees: set[str] = set()
        self.review_findings = ""
        self.resume_plan: Optional[dict] = None
        self.direct_fix = True
        self.speculative_review = False
        self.parallel_checks = False
        self._pending_review: Optional[tuple] = None
        self.failure_class: Optional[str] = None
        self.failure_text = ""
        self.record = {
            "schemaVersion": 1, "workflow": "factory", "runId": self.run_id,
            "startedAt": state.now_iso(), "runner": runner,
            "models": {
                "planner": scrub(policy.observer("planner").model), "builder": scrub(policy.model),
                "reviewer": scrub(policy.observer("reviewer").model),
            },
            "goal": self.goal, "routing": self.routing,
            "iterations": self.iterations, "calls": self.calls,
        }
        self.spent = Decimal(0)
        self.cost_known = True
        self.budget = None
        self.deadline = time.monotonic() + limits["maxMinutes"] * 60

    def save(self, phase: Optional[str] = None) -> None:
        if phase is not None:
            self.record["phase"] = phase
        self.record["updatedAt"] = state.now_iso()
        self.record["usage"] = token_usage.summarize_usage([call.get("usage") for call in self.calls])
        self.record["usageByStage"] = {
            stage: token_usage.summarize_usage([call["usage"] for call in self.calls if call["stage"] == stage])
            for stage in self.record["models"]
        }
        self.record["costUsd"] = float(self.spent) if self.calls and self.cost_known else None
        durations: dict = {}
        for call in self.calls:
            if isinstance(call.get("durationMs"), int):
                durations[call["stage"]] = durations.get(call["stage"], 0) + call["durationMs"]
        self.record["durationMsByStage"] = durations
        state.write_json_atomic(self.record_path, self.record)

    def finish(self, outcome: str, reason: str = "") -> dict:
        self.record.update(
            outcome=outcome, finishedAt=state.now_iso(), converged=outcome == "converged",
            builderRan=any(call["stage"] == "builder" for call in self.calls),
            iterationsExecuted=len(self.iterations),
        )
        if reason:
            self.record["reason"] = scrub(reason)[:4096]
        failure = self.failure_class or factory_telemetry.classify_reason(outcome, reason)
        if failure:
            self.record["failureClass"] = failure
        if self.failure_class == "usage-limit":
            try:
                pause = factory_telemetry.retry_after_sec(self.failure_text)
                self.record["cooldown"] = factory_telemetry.set_cooldown(
                    self.workspace, self.runner, "provider usage limit", pause)
            except OSError:
                self.record["cooldownSaveFailed"] = True
        self.save("finished")
        if (self.routing["reuseLessons"] and outcome == "converged" and not self.record.get("selfUpgrade")
                and self.record.get("candidateCommit")
                and self.iterations[-1].get("review", {}).get("approved") is True):
            try:
                self.routing["lessonsLearned"] = factory_memory.learn(self.workspace, self.record)
            except Exception:
                self.routing["learnFailed"] = True
            try:
                self.save()
            except OSError:
                self.routing["metadataSaveFailed"] = True
        if (self.routing["reuseLessons"] and not self.record.get("planOnly") and self.iterations
                and (outcome in ("failed", "limit") or (outcome == "converged" and self.record.get("candidateCommit")))):
            try:
                learned_local = factory_postmortem.record_postmortem(self.workspace, self.record)
                if learned_local:
                    self.routing["postmortemsLearned"] = learned_local
                    self.save()
            except Exception:
                self.routing["postmortemSaveFailed"] = True
        summary = {key: self.record[key] for key in (
            "runId", "runner", "outcome", "converged", "builderRan", "iterationsExecuted", "usage",
            "costUsd", "reason", "base", "mainTreeDirty", "branch", "candidateCommit", "worktree",
            "failureSignature", "usageByStage", "cleanupError", "parentRunId", "routing",
            "failureClass", "durationMsByStage", "resumedFrom", "cooldown",
        ) if key in self.record}
        summary["record"] = f"$ZEROBOT_HOME/{state.state_relative(self.record_path)}"
        if outcome == "planned":
            summary.update(plan=self.iterations[0]["plan"], project=self.iterations[0]["project"])
        else:
            summary["iterations"] = [{
                "tasks": [task["id"] for task in iteration.get("plan", {}).get("tasks", [])],
                "batches": [batch["tasks"] for batch in iteration["batches"]],
                "failedChecks": [check["id"] for check in iteration.get("checks", []) if not check["passed"]],
                "approved": iteration.get("review", {}).get("approved"),
                "status": iteration.get("status", outcome),
            } for iteration in self.iterations]
        return summary

    def timeout(self, stage: Optional[str] = None) -> float:
        """Seconds left for the next runner call, capped by the stage's own limit when it has one."""
        stop = state.stop_requested(self.workspace)
        if stop:
            raise RunHalted("stopped", f"stop file present ({stop})")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise RunHalted("limit", "--max-minutes reached")
        key = STAGE_TIMEOUT_KEYS.get(stage or "", "runnerTimeoutSec")
        return min(remaining, self.limits.get(key) or self.limits["runnerTimeoutSec"])

    def allowance(self, workers: int = 1) -> Optional[float]:
        max_tokens = self.limits.get("maxTokens")
        if max_tokens is not None and (self.record.get("usage", {}).get("totalTokens") or 0) >= max_tokens:
            raise RunHalted("limit", "--max-tokens exhausted")
        if self.budget is None:
            return None
        remaining = self.budget - self.spent
        share = float(remaining / workers)
        if Decimal(str(share)) * workers > remaining:
            share = math.nextafter(share, 0.0)
        if share <= 0:
            raise RunHalted("limit", "--budget-usd exhausted")
        return share

    def account(
        self, stage: str, turn: dict, allowance: Optional[float], route: Route, prompt: dict,
        task: str = "", *, index: Optional[int] = None,
    ) -> None:
        """Account for failed calls too, before accepting any edits from this batch."""
        cost = turn.get("cost_usd")
        if cost is None:
            self.cost_known = False
        else:
            self.spent += Decimal(str(cost))
        call = {
            "iteration": len(self.iterations), "stage": stage, "model": scrub(route.model) or None,
            "route": route.tier, "routeReason": route.reason, **prompt,
            "usage": turn.get("usage"), "costUsd": cost, "budgetUsd": allowance,
            "exitCode": turn["exit_code"], "timedOut": turn["timed_out"],
            "usageLimit": bool(turn.get("usage_limit")),
            "durationMs": turn.get("duration_ms"),
        }
        failure = factory_telemetry.classify(turn)
        detail = ""
        if failure:
            call["failureClass"] = failure
            detail = scrub(str(turn.get("summary") or "")).strip()[-300:]
            if detail and failure not in ("timeout",):
                call["errorTail"] = detail
            if self.failure_class is None:
                self.failure_class, self.failure_text = failure, str(turn.get("summary") or "")
        if task:
            call["task"] = task
        self.calls.insert(len(self.calls) if index is None else index, call)
        self.save()
        if allowance is not None and cost is None:
            raise RunHalted("limit", f"{stage} cost unavailable with --budget-usd")
        if turn.get("budget_exhausted") or (allowance is not None and cost > allowance):
            raise RunHalted("limit", f"{stage} exceeded its share of --budget-usd")
        max_tokens = self.limits.get("maxTokens")
        if max_tokens is not None:
            observed_usage = turn.get("usage")
            call_tokens = observed_usage.get("totalTokens") if isinstance(observed_usage, dict) else None
            if call_tokens is None:
                raise RunHalted("limit", f"{stage} token usage unavailable with --max-tokens")
            total_used = self.record["usage"]["totalTokens"] or 0
            if total_used > max_tokens:
                raise RunHalted("limit", "--max-tokens exhausted")
        self.timeout()
        if turn["timed_out"]:
            raise RunHalted("limit", f"{stage} timed out")
        if turn["exit_code"]:
            label = f"{stage} {task}" if task else stage
            if turn.get("usage_limit"):
                raise RunHalted("failed", "Model provider usage limit reached")
            # Raw runner output stays in the run record's errorTail, never in the returned reason.
            raise RunHalted("failed", f"{label} exited with code {turn['exit_code']}")

    def prompt_context(self, stage: str, route: Route) -> PromptContext:
        mode = context_mode(self.routing["optimizeContext"], self.calls, stage, scrub(route.model))
        return PromptContext(mode)

    def skill_context(self) -> str:
        """Resolve once so retries and parallel builders reuse one cache-stable capsule."""
        if not self.route_skills:
            return ""
        if self._skill_packet is not None:
            return self._skill_packet["text"]
        try:
            if self.auto_route:
                routing = self.auto_route
                packet = skill_router.build_context(routing, max_chars=3_200)
            else:
                packet = skill_router.route_and_load(self.goal, max_chars=3_200, project=True)
                routing = packet["routing"]
            selected = routing.get("selected") or {}
            references = [item["path"] for item in packet.get("references", [])]
            self.routing["skills"] = {
                "enabled": True,
                "decision": routing["decision"],
                "contentLoaded": packet["contentLoaded"],
                "skillId": scrub(selected.get("skillId", "")) or None,
                "routeId": scrub(selected.get("routeId", "")) or None,
                "matchedTerms": [scrub(item)[:80] for item in selected.get("matchedTerms", [])[:8]],
                "contextChars": packet["chars"],
                "sourceChars": packet.get("sourceChars", 0),
                "savedChars": packet.get("savedChars", 0),
                "budgetChars": packet["budgetChars"],
                "truncated": packet["truncated"],
                "references": references,
                "omittedReferences": packet.get("omittedReferences", []),
                "prefixSha256": packet.get("cache", {}).get("prefixSha256"),
                "sourceSha256": packet.get("cache", {}).get("sourceSha256"),
            }
            if selected.get("workflow"):
                self.routing["skills"]["workflow"] = selected["workflow"]
            self._skill_packet = packet
            self.save()
            return packet["text"]
        except (OSError, RuntimeError, ValueError) as exc:
            self.routing["skills"] = {
                "enabled": True,
                "decision": "error",
                "contentLoaded": False,
                "error": scrub(str(exc))[:512],
            }
            self._skill_packet = {
                "text": "",
                "routing": {"decision": "error", "selected": None},
                "contentLoaded": False,
                "references": [],
            }
            return ""

    def prompt_receipt(self, stage: str, brief: str, context: PromptContext) -> dict:
        receipt = context.metadata(stage, brief)
        skills = self.routing.get("skills", {})
        if skills.get("enabled") and skills.get("decision") != "disabled":
            receipt["skillDecision"] = skills.get("decision")
            receipt["skillContextChars"] = skills.get("contextChars", 0)
            if skills.get("skillId") and skills.get("routeId"):
                receipt["skillRoute"] = f"{skills['skillId']}/{skills['routeId']}"
            if skills.get("prefixSha256"):
                receipt["skillContextSha256"] = skills["prefixSha256"]
        return receipt

    def observe(self, stage: str, prompt: Callable[..., str], *args, **kwargs) -> dict:
        factory_git.assert_checkout(self.worktree, self.branch, self.head)
        allowance = self.allowance()
        route = self.policy.observer(stage)
        context = self.prompt_context(stage, route)
        skill_context = self.skill_context()
        brief = prompt(*args, context=context, skill_context=skill_context, **kwargs)
        turn = agent_runners.run_observer(
            runner=self.runner, worktree=self.worktree, brief=brief, model=route.model,
            budget_usd=allowance, timeout_sec=self.timeout(stage), scratch_dir=self.record_path.parent,
        )
        self.account(stage, turn, allowance, route, self.prompt_receipt(stage, brief, context))
        factory_git.assert_checkout(self.worktree, self.branch, self.head)
        return factory_review.parse_reply(turn["summary"])

    def build_batch(
        self, plan: dict, batch: list[dict], feedback: str, allowance: Optional[float],
    ) -> tuple[list[str], str]:
        with ExitStack() as stack:
            checkouts = {}
            for task in batch:
                self.timeout()
                path = self.worktree.with_name(f"{self.run_id}-task-{task['id']}")
                checkouts[task["id"]] = stack.enter_context(factory_git.task_checkout(self.workspace, path, self.head))
            timeout = self.timeout()
            batch_start = len(self.calls)
            task_order = {task_id: index for index, task_id in enumerate(checkouts)}
            with ThreadPoolExecutor(max_workers=len(batch)) as pool:
                futures = {}
                retry = self.retry or len(self.iterations) > 1 or "parentRunId" in self.record
                for task in batch:
                    route = self.policy.builder(self.goal, plan, task, retry)
                    context = self.prompt_context("builder", route)
                    brief = factory_review.builder_prompt(
                        self.goal, plan, task, feedback, context=context, skill_context=self.skill_context()
                    )
                    future = pool.submit(
                        agent_runners.run_round, runner=self.runner, worktree=checkouts[task["id"]],
                        goal_line="Implement the assigned factory task.", brief=brief,
                        allowed_bash=[], session_id=None, model=route.model,
                        runner_version=self.record["runnerVersion"], budget_usd=allowance,
                        timeout_sec=timeout, scratch_dir=self.record_path.parent,
                    )
                    futures[future] = task["id"], route, self.prompt_receipt("builder", brief, context)
                failures = {}
                for future in as_completed(futures):
                    task_id, route, prompt = futures[future]
                    try:
                        # Publish each result immediately, in the same order as the planned batch.
                        earlier = sum(
                            task_order[call["task"]] < task_order[task_id] for call in self.calls[batch_start:]
                        )
                        self.account("builder", future.result(), allowance, route, prompt, task_id,
                                     index=batch_start + earlier)
                    except (OSError, RuntimeError, ValueError) as exc:
                        failures[task_id] = exc
                for task_id in checkouts:
                    if task_id in failures:
                        raise failures[task_id]
            for task in batch:
                owned = task.get("ownedPaths")
                if owned:
                    unauthorized = [
                        path for path in _touched_paths(checkouts[task["id"]])
                        if not factory_plan.path_within_owned(path, owned)
                    ]
                    if unauthorized:
                        return [], scrub(
                            f"Task {task['id']} modified {', '.join(unauthorized[:5])} outside its declared "
                            f"ownedPaths ({', '.join(owned)}). Replan with accurate ownedPaths or dependencies."
                        )
            commits = []
            for task_id, checkout in checkouts.items():
                self.timeout()
                commit = factory_git.snapshot_task(checkout, self.head, f"00bot: {task_id} for run {self.run_id}")
                if commit:
                    commits.append(commit)
            return commits, ""

    def build(self, iteration: dict, feedback: str) -> str:
        plan = iteration["plan"]
        completed = set()
        while len(completed) < len(plan["tasks"]):
            ready = factory_plan.ready_tasks(plan, completed)
            batch = factory_plan.select_non_conflicting_batch(
                ready, self.limits["jobs"], require_ownership=bool(self.auto_route),
            )
            allowance = self.allowance(len(batch))
            ids = [task["id"] for task in batch]
            entry = {"base": self.head, "tasks": ids}
            iteration["batches"].append(entry)
            self.save("building")
            commits, violation = self.build_batch(plan, batch, feedback, allowance)
            if violation:
                iteration["status"] = "conflict"
                return violation
            self.timeout()
            try:
                self.head = factory_git.integrate(self.worktree, self.branch, self.head, commits)
            except factory_git.MergeConflict as exc:
                iteration["status"] = "conflict"
                pending = [task["id"] for task in plan["tasks"] if task["id"] not in completed]
                return scrub(f"{exc}. Replan all unfinished tasks {', '.join(pending)} with disjoint edits or dependencies.")
            entry["head"] = self.head
            completed.update(ids)
            self.save()
        return ""

    def start_review(self, iteration: dict) -> tuple:
        """Start the read-only review of the integration worktree while checks run in their own checkout."""
        route = self.policy.observer("reviewer")
        context = self.prompt_context("reviewer", route)
        brief = factory_review.review_prompt(
            self.worktree, self.base, self.goal, iteration["plan"], [], self.review_findings,
            context=context, skill_context=self.skill_context(), pending=True,
        )
        pool = ThreadPoolExecutor(max_workers=1)
        future = pool.submit(
            agent_runners.run_observer, runner=self.runner, worktree=self.worktree, brief=brief, model=route.model,
            budget_usd=None, timeout_sec=self.timeout("reviewer"), scratch_dir=self.record_path.parent,
        )
        pool.shutdown(wait=False)
        return future, route, self.prompt_receipt("reviewer", brief, context)

    def finish_review(self, pending: tuple) -> dict:
        future, route, receipt = pending
        turn = future.result()
        self.account("reviewer", turn, None, route, receipt)
        factory_git.assert_checkout(self.worktree, self.branch, self.head)
        return factory_review.parse_reply(turn["summary"])

    def verify_and_review(self, iteration: dict, steps: list[dict]) -> str:
        try:
            return self._verify_and_review(iteration, steps)
        finally:
            if self._pending_review is not None:
                # Checks failed, so the early review is discarded. Its call is still recorded and paid for.
                pending, self._pending_review = self._pending_review, None
                iteration["speculativeReview"] = "discarded"
                try:
                    self.finish_review(pending)
                except (RunHalted, OSError, RuntimeError, ValueError):
                    pass

    def _verify_and_review(self, iteration: dict, steps: list[dict]) -> str:
        self.timeout()
        self.save("verifying")
        path = self.worktree.with_name(f"{self.run_id}-verify")
        with factory_git.task_checkout(self.workspace, path, self.head) as checkout:
            if self.protect_checks:
                import factory_evaluation

                if factory_evaluation._verification_changed(checkout, self.base, self.head, steps):
                    iteration["status"] = "verification-failed"
                    return "Restore existing verification commands and tests. Add regression coverage in a new test file."
            tree = state.git(checkout, ["rev-parse", "HEAD^{tree}"]).stdout.strip()
            if tree in self.rejected_trees:
                raise RunHalted("failed", f"Previously rejected candidate has no new changes. {self.review_findings}")
            if self.speculative_review and self.budget is None:
                self._pending_review = self.start_review(iteration)
            if self.parallel_checks and len(steps) > 1:
                iteration["parallelChecks"] = True
                executed = autopilot._verify(checkout, steps, self.deadline, None, parallel=True)
            else:
                executed = autopilot._verify(checkout, steps, self.deadline, None)
            results = [entry["result"] for entry in executed]
            iteration["checks"] = [{k: v for k, v in result.items() if k != "argv"} for result in results]
            factory_git.check_position(checkout, "", self.head)
            state.check_candidate(checkout, tree)
        self.timeout()
        if len(results) != len(steps):
            raise RunHalted("limit", "verification incomplete")
        failures = [entry for entry in executed if not entry["result"]["passed"]]
        if failures:
            iteration["status"] = "verification-failed"
            iteration["failureSignature"] = autopilot.failure_signature(failures[0])
            return scrub(autopilot.summarize_failures(failures))
        if self.protect_checks:
            for check in executed:
                blocker = factory_discovery.verification_blocker(check)
                if blocker:
                    iteration["status"] = "verification-failed"
                    return blocker
        self.save("reviewing")
        if self._pending_review is not None:
            pending, self._pending_review = self._pending_review, None
            iteration["speculativeReview"] = "used"
            reply = self.finish_review(pending)
        else:
            reply = self.observe(
                "reviewer", factory_review.review_prompt, self.worktree, self.base, self.goal,
                iteration["plan"], results, self.review_findings,
            )
        review = factory_review.validate_review(reply)
        iteration["review"] = review
        if not review["approved"]:
            self.rejected_trees.add(tree)
            self.review_findings = "\n".join(review["findings"])
            iteration["status"] = "changes-requested"
            return "Review findings\n" + self.review_findings
        iteration["status"] = "approved"
        return ""

    def iterate(self, steps: list[dict], plan_only: bool) -> str:
        check = agent_runners.preflight(self.runner, self.timeout())
        self.record["runnerVersion"] = scrub(check["version"])
        self.record["runnerAuth"] = check["auth"]
        issue = ""
        contract = None
        lessons = []
        last_failure = None
        for _ in range(self.limits["maxIterations"]):
            self.timeout()
            self.save("planning")
            iteration = {"base": self.head, "project": factory_plan.inspect_project(self.worktree), "batches": []}
            self.iterations.append(iteration)
            if len(self.iterations) == 1 and self.routing["reuseLessons"]:
                recalled_global = []
                recalled_local = []
                try:
                    recalled_global = factory_memory.recall(self.workspace, iteration["project"], self.goal)
                except Exception:
                    self.routing["recallFailed"] = True
                try:
                    recalled_local = factory_postmortem.recall_postmortems(self.workspace, self.goal, limit=2)
                    if recalled_local:
                        self.routing["postmortemsRecalled"] = len(recalled_local)
                except Exception:
                    self.routing["postmortemRecallFailed"] = True
                lessons = list(dict.fromkeys(scrub(rule) for rule in [*recalled_local, *recalled_global]))
                self.routing["lessonsRecalled"] = len(lessons)
            previous = self.iterations[-2] if len(self.iterations) > 1 else None
            if len(self.iterations) == 1 and self.resume_plan is not None:
                # Reuse the plan an earlier run already paid for instead of calling the planner again.
                plan = factory_plan.validate_plan(self.resume_plan)
            elif (self.direct_fix and previous is not None and previous.get("status") == "verification-failed"
                  and not previous.get("directFix")):
                # A failed check is narrow feedback: send it straight to one builder. Replan only if the
                # direct fix fails too, or after a review rejection or merge conflict.
                plan = {**self.iterations[0]["plan"], "tasks": [dict(DIRECT_FIX_TASK)]}
                iteration["directFix"] = True
            else:
                reply = self.observe(
                    "planner", factory_plan.planning_prompt, self.goal, iteration["project"], steps, issue,
                    contract=contract, lessons=lessons, builder_limit=self.limits["jobs"] if self.auto_route else None,
                )
                plan = factory_plan.validate_plan(reply)
            if len(self.iterations) > 1:
                original = self.iterations[0]["plan"]
                plan["requirements"] = original["requirements"]
                plan["architecture"] = original["architecture"]
            iteration["plan"] = factory_plan.validate_plan(factory_review.scrub_plan(plan))
            self.save()
            self.timeout()
            if plan_only:
                return "planned"
            issue = self.build(iteration, issue) or self.verify_and_review(iteration, steps)
            self.timeout()
            if not issue:
                return "converged"
            iteration["feedback"] = issue[:4096]
            self.save()
            tree = state.git(self.worktree, ["rev-parse", "HEAD^{tree}"]).stdout.strip()
            evidence = (tree, iteration["status"], issue)
            if last_failure == evidence:
                break
            last_failure = evidence
            contract = {key: iteration["plan"][key] for key in ("requirements", "architecture")}
        if "failureSignature" in iteration:
            self.record["failureSignature"] = iteration["failureSignature"]
        reason = "No progress after retry" if len(self.iterations) < self.limits["maxIterations"] else "Iteration limit reached"
        raise RunHalted("failed", f"{reason}. {issue}")

    def execute(self, base: str, steps: list[dict], verify_timeout: float, plan_only: bool, keep_failed: bool) -> str:
        self.timeout()
        factory_git.require_local_git()
        self.base = self.head = state.resolve_base(self.workspace, base)
        if self.auto_route:
            if state.git(self.workspace, ["rev-parse", "--show-prefix"]).stdout.strip():
                raise RunHalted("refused", "auto requires the Git project root")
            dirty = bool(state.git(self.workspace, [
                "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=none",
            ]).stdout)
        else:
            dirty = state.main_tree_dirty(self.workspace)
        self.record.update(base={"ref": scrub(base), "commit": self.base}, mainTreeDirty=dirty)
        if self.auto_route and dirty:
            raise RunHalted("refused", "auto requires a clean Git project; pending edits are not part of HEAD")
        if plan_only:
            self.branch = ""
            with factory_git.task_checkout(self.workspace, self.worktree, self.base):
                steps = steps or autopilot.detect_verify_steps(self.worktree, verify_timeout) or []
                return self.iterate(steps, True)

        state.add_worktree(self.workspace, self.worktree, self.branch, self.base)
        success = False
        try:
            steps = steps or autopilot.detect_verify_steps(self.worktree, verify_timeout)
            if not steps:
                raise RunHalted("refused", "No verification steps detected. Supply --verify or use --plan-only.")
            if self.record.get("itemId", "").startswith(("discovery:", "self:")):
                self.record["verifyDigest"] = factory_discovery._verify_digest(steps)
            outcome = self.iterate(steps, False)
            factory_git.assert_checkout(self.worktree, self.branch, self.head)
            self.timeout()
            if self.head != self.base:
                self.record.update(branch=self.branch, candidateCommit=self.head)
            success = True
            return outcome
        finally:
            if success or not keep_failed:
                discard = None if "candidateCommit" in self.record else self.branch
                try:
                    state.remove_worktree(self.workspace, self.worktree, discard, strict=True)
                except (OSError, RuntimeError) as exc:
                    self.record["cleanupError"] = scrub(str(exc))
            if self.worktree.exists():
                self.record["worktree"] = f"$ZEROBOT_HOME/{state.state_relative(self.worktree)}"
            if (not success and keep_failed) or "cleanupError" in self.record:
                self.record["branch"] = self.branch


def run_factory(
    goal: str, workspace: Path, verify: Optional[list[str]] = None, runner: str = "claude",
    max_rounds: int = 3, jobs: int = 2, model: str = "", planner_model: str = "", reviewer_model: str = "",
    max_minutes: float = 30.0, runner_timeout: float = 900.0, verify_timeout: float = autopilot.DEFAULT_VERIFY_TIMEOUT,
    budget_usd: Optional[float] = None, keep_failed: bool = False, base: str = "HEAD", plan_only: bool = False,
    *, core_model: str = "", fast_model: str = "", optimize_context: bool = True, reuse_lessons: bool = True,
    route_skills: bool = True, item: Optional[dict] = None, parent_run_id: Optional[str] = None,
    retry: bool = False, resume_from: Optional[str] = None,
    planner_timeout: Optional[float] = None, reviewer_timeout: Optional[float] = None, direct_fix: bool = True,
    speculative_review: bool = False, parallel_checks: bool = False, max_tokens: Optional[int] = None,
    _lock_held: bool = False, _auto_route: Optional[dict] = None,
) -> dict:
    if os.environ.get("ZEROBOT_WORKER"):
        return {"outcome": "refused", "reason": "workers cannot start nested Factory runs"}
    workspace = Path(workspace).resolve()
    runner = runner.lower().strip()
    names = (model, planner_model, reviewer_model, core_model, fast_model)
    valid_models = all(isinstance(name, str) and not re.search(r"^\s*-|[\x00-\x1f\ud800-\udfff]", name)
                       for name in names)
    policy = ModelPolicy(*names) if valid_models else ModelPolicy()
    limits = {"jobs": jobs, "maxIterations": max_rounds, "maxMinutes": max_minutes,
              "runnerTimeoutSec": runner_timeout, "budgetUsd": budget_usd,
              "plannerTimeoutSec": planner_timeout or runner_timeout,
              "reviewerTimeoutSec": reviewer_timeout or runner_timeout}
    if max_tokens is not None:
        limits["maxTokens"] = max_tokens
    run = FactoryRun(
        workspace, goal, runner, policy, limits, optimize_context, reuse_lessons, retry, route_skills
    )
    if _auto_route:
        run.auto_route = _auto_route
        run.record["dispatch"] = _auto_route["selected"]["workflow"]["dispatch"]
        run.protect_checks = True
    try:
        agent_runners.validate_runner(runner)
        validate_factory_options(runner, jobs)
        if type(max_rounds) is not int or not 1 <= max_rounds <= 10:
            raise ValueError("--max-iterations must be between 1 and 10")
        autopilot.validate_limits(runner, max_rounds, max_minutes, runner_timeout, budget_usd, max_tokens=max_tokens)
        for value, flag in ((planner_timeout, "--planner-timeout"), (reviewer_timeout, "--reviewer-timeout")):
            if value is not None:
                if type(value) not in (int, float) or not math.isfinite(value):
                    raise ValueError(f"{flag} must be a number of seconds")
                autopilot._bounded_timeout(value, autopilot.MAX_RUNNER_TIMEOUT, flag)
        if not workspace.is_dir() or not goal.strip() or not base.strip() or base.startswith("-"):
            raise ValueError("factory requires a project directory, a goal and a valid Git base")
        if not valid_models:
            raise ValueError("invalid factory model")
        if (type(optimize_context) is not bool or type(reuse_lessons) is not bool
                or type(route_skills) is not bool or type(retry) is not bool):
            raise ValueError("factory context, lesson, Skill and retry settings must be booleans")
        if parent_run_id is not None:
            if not isinstance(parent_run_id, str) or not RUN_ID_PATTERN.fullmatch(parent_run_id):
                raise ValueError("invalid parent factory run ID")
            run.record["parentRunId"] = parent_run_id
        if any(type(flag) is not bool for flag in (direct_fix, speculative_review, parallel_checks)):
            raise ValueError("direct fix, speculative review and parallel check settings must be booleans")
        run.parallel_checks = parallel_checks
        run.direct_fix = direct_fix
        run.routing["directFix"] = direct_fix
        run.speculative_review = speculative_review
        if speculative_review:
            # A spend or token cap is enforced per call, so early review only runs without budget caps.
            run.routing["speculativeReview"] = budget_usd is None and max_tokens is None
            run.speculative_review = budget_usd is None and max_tokens is None
        if resume_from is not None:
            run.resume_plan = _resume_plan(workspace, resume_from, run.goal)
            run.record["resumedFrom"] = resume_from
        pause = factory_telemetry.active_cooldown(workspace, runner)
        if pause:
            raise RunHalted("refused", f"{runner} hit a provider usage limit; paused until {pause['until']}. "
                                       "Delete the project cooldown.json in ZEROBOT_HOME to retry sooner.")
        run.record.update(limits=limits, planOnly=plan_only)
        if budget_usd is not None:
            run.budget = Decimal(str(budget_usd))
        if item:
            run.record.update(itemId=item["itemId"], itemDigest=item["digest"])
            run.protect_checks = item.get("protectChecks") is True or item["itemId"].startswith(("discovery:", "self:"))
            if item.get("selfUpgrade") is True or item["itemId"].startswith("self:"):
                run.record["selfUpgrade"] = True
        steps = item["verify"] if item else autopilot.parse_verify_steps(verify or [], verify_timeout)
        lock = nullcontext() if _lock_held else state.project_lock(workspace, run.run_id, stale_after_sec=600)
        with lock:
            run.save("starting")
            outcome = run.execute(base, steps, verify_timeout, plan_only, keep_failed)
        return run.finish(outcome)
    except RunHalted as exc:
        return run.finish(exc.outcome, str(exc))
    except (state.LockHeld, agent_runners.RunnerRefused) as exc:
        return run.finish("refused", str(exc))
    except (OSError, RuntimeError, ValueError) as exc:
        return run.finish("failed" if run.iterations else "refused", str(exc))


def _resume_plan(workspace: Path, run_id: str, goal: str) -> dict:
    """Load the validated plan of an earlier run for the same goal, so a retry skips the planner."""
    if not isinstance(run_id, str) or not RUN_ID_PATTERN.fullmatch(run_id):
        raise ValueError("invalid --resume run ID")
    path = state.run_paths(workspace, run_id)["run_dir"] / "run.json"
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError(f"no factory run record for --resume {run_id}") from None
    if not isinstance(record, dict) or record.get("workflow") != "factory":
        raise ValueError(f"run {run_id} is not a factory run")
    if record.get("goal") != goal:
        raise ValueError(f"run {run_id} had a different goal; --resume only reuses a plan for the same goal")
    iterations = record.get("iterations") or []
    plan = iterations[0].get("plan") if iterations and isinstance(iterations[0], dict) else None
    if not isinstance(plan, dict):
        raise ValueError(f"run {run_id} has no saved plan to resume from")
    return factory_plan.validate_plan(plan)
