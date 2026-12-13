"""Check shared Claude spending limits across independent factory sessions."""

from __future__ import annotations

import json
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_runners
import factory
from test_autopilot import AutopilotTestBase, git


PLAN = {
    "requirements": ["Create the completion marker and document its meaning"],
    "architecture": "A marker and its documentation live in separate files.",
    "tasks": [
        {"id": "fixed", "role": "backend", "goal": "Create fixed.txt", "dependsOn": []},
        {"id": "notes", "role": "docs", "goal": "Explain the marker in notes.txt", "dependsOn": []},
    ],
}


class FactoryBudgetTests(AutopilotTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.costs = {"planner": 0.11, "fixed": 0.12, "notes": 0.23, "reviewer": 0.07}
        self.parallel = threading.Barrier(2, timeout=5)
        self.review = {"approved": True, "findings": []}

    def turn(self, stage: str, summary: str) -> dict:
        return {
            "session_id": stage, "exit_code": 0, "timed_out": False, "summary": summary,
            "budget_exhausted": False, "cost_usd": self.costs[stage],
            "usage": {"inputTokens": 8, "outputTokens": 2, "cacheReadTokens": 4},
        }

    def observe(self, *, brief: str, **options) -> dict:
        stage = brief.splitlines()[0].removeprefix("00bot factory ")
        payload = PLAN if stage == "planner" else self.review
        result = self.turn(stage, json.dumps(payload))
        cost = result["cost_usd"]
        if cost is None or cost > options["budget_usd"]:
            result.update(exit_code=1, budget_exhausted=cost is not None)
        return result

    def build(self, *, worktree: Path, brief: str, **options) -> dict:
        task = brief.split("\nAssigned task\n| ")[1].split()[0]
        self.parallel.wait()
        (worktree / f"{task}.txt").write_text("ok\n", encoding="utf-8")
        return self.turn(task, f"Created {task}.txt")

    def run_case(self) -> dict:
        with patch.object(agent_runners, "run_observer", side_effect=self.observe) as observer, \
                patch.object(agent_runners, "run_round", side_effect=self.build) as builder:
            result = factory.run_factory(
                "Create and document the completion marker", self.repo,
                verify=["python3 check.py"], runner="claude", budget_usd=1.0, jobs=2, max_rounds=3,
                model="build-model", planner_model="plan-model", reviewer_model="review-model",
            )
        self.observers = [(call.kwargs["model"], call.kwargs["budget_usd"]) for call in observer.call_args_list]
        self.builders = [(call.kwargs["model"], call.kwargs["budget_usd"]) for call in builder.call_args_list]
        samples = observer.call_count + builder.call_count
        self.assertEqual(result["usage"]["samples"], samples)
        self.assertEqual(result["usage"]["totalTokens"], 10 * samples)
        self.assertEqual(self.record(result)["costUsd"], result["costUsd"])
        return result

    def test_review_gets_actual_unspent_balance_after_parallel_builds(self) -> None:
        result = self.run_case()
        self.assertEqual(result["outcome"], "converged", result)
        self.assertEqual(self.observers, [("plan-model", 1.0), ("review-model", 0.54)])
        self.assertEqual(self.builders, [("build-model", 0.445)] * 2)
        self.assertEqual(result["costUsd"], 0.53)
        self.assertEqual(result["usage"]["samples"], 4)
        self.assertEqual(git(self.repo, "rev-parse", result["branch"]), result["candidateCommit"])

    def test_builder_exceeding_its_share_or_missing_cost_stops_before_review(self) -> None:
        for cost, total in ((0.45, 0.79), (None, None)):
            with self.subTest(cost=cost):
                self.costs["fixed"] = cost
                result = self.run_case()
                self.assertEqual(result["outcome"], "limit", result)
                self.assertEqual(self.observers, [("plan-model", 1.0)])
                self.assertEqual(self.builders, [("build-model", 0.445)] * 2)
                self.assertEqual(result["costUsd"], total)
                self.assertEqual(result["usage"]["samples"], 3)
                self.assertNotIn("candidateCommit", result)
                self.assertEqual(self.branches(), ["main"])

    def test_empty_balance_prevents_another_session(self) -> None:
        self.costs.update(fixed=0.445, notes=0.445)
        result = self.run_case()
        self.assertEqual(result["outcome"], "limit", result)
        self.assertEqual(result["costUsd"], 1.0)
        self.assertEqual(result["usage"]["samples"], 3)
        self.assertEqual(self.observers, [("plan-model", 1.0)])
        self.assertNotIn("candidateCommit", result)

    def test_replanning_carries_forward_the_previous_iteration_cost(self) -> None:
        self.review = {"approved": False, "findings": ["Clarify when the marker is created."]}
        self.costs["reviewer"] = 0.50
        result = self.run_case()
        self.assertEqual(result["outcome"], "limit", result)
        self.assertEqual(self.observers, [("plan-model", 1.0), ("review-model", 0.54), ("plan-model", 0.04)])
        self.assertEqual(result["usage"]["samples"], 5)
        self.assertEqual(result["costUsd"], 1.07)
        self.assertNotIn("candidateCommit", result)

    def test_observer_cost_failure_blocks_candidate_even_with_valid_reply(self) -> None:
        for stage, cost, samples, total in (("planner", None, 1, None), ("reviewer", 0.55, 4, 1.01)):
            with self.subTest(stage=stage):
                with patch.dict(self.costs, {stage: cost}):
                    result = self.run_case()
                self.assertEqual(result["outcome"], "limit", result)
                self.assertEqual(result["costUsd"], total)
                self.assertEqual(result["usage"]["samples"], samples)
                self.assertNotIn("candidateCommit", result)
                self.assertEqual(self.branches(), ["main"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
