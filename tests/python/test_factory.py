"""Exercise factory boundaries with disposable repositories and independent runner replies."""

from __future__ import annotations

import json
import shlex
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_runners
import autopilot
import autopilot_state as state
import factory
import factory_telemetry
from test_autopilot import AutopilotTestBase, git


def plan(*ids):
    return {
        "requirements": ["Write a marker after completion"],
        "architecture": "Create fixed.txt",
        "tasks": [{"id": name, "dependsOn": [], "role": "developer", "goal": name} for name in ids],
    }


def turn(payload=None):
    return {"exit_code": 0, "timed_out": False, "summary": json.dumps(payload), "cost_usd": None}


APPROVED = {"approved": True, "findings": []}
REJECTED = {"approved": False, "findings": ["Document how to recognize completion"]}


class FactoryTests(AutopilotTestBase):
    def run_goal(self, replies, build=None, **kwargs):
        options = dict(verify=["python3 check.py"], max_rounds=3)
        options.update(kwargs)
        with patch.object(agent_runners, "run_observer", side_effect=replies) as observer, \
                patch.object(agent_runners, "run_round", side_effect=build) as builder:
            self.observer, self.builder = observer, builder
            return factory.run_factory("Create a marker", self.repo, **options)

    @staticmethod
    def write_marker(worktree, **kwargs):
        (worktree / "fixed.txt").write_text("ok\n")
        return turn()

    def test_auto_claude_spend_limit_and_high_risk_review_reuse_one_route(self):
        replies = [{**turn(reply), "cost_usd": 0.1} for reply in (plan("write"), APPROVED)]

        def build(worktree, **kwargs):
            return {**self.write_marker(worktree), "cost_usd": 0.1}

        with patch.object(agent_runners, "run_observer", side_effect=replies) as observer, \
                patch.object(agent_runners, "run_round", side_effect=build) as builder, \
                patch.object(factory.skill_router, "route", wraps=factory.skill_router.route) as route:
            result = factory.run_auto("Implement login", self.repo, execute=True, runner="claude",
                                      verify=["python3 check.py"], budget_usd=0.3)
        self.assertEqual(result["outcome"], "converged", result)
        route.assert_called_once()
        self.assertEqual(result["dispatch"]["jobs"], 1)
        self.assertEqual(result["costUsd"], 0.3)
        self.assertEqual(builder.call_args.kwargs["budget_usd"], 0.2)
        self.assertEqual([call.kwargs["budget_usd"] for call in observer.call_args_list], [0.3, 0.1])
        self.assertTrue(result["iterations"][0]["approved"])

    def test_auto_rejects_changes_to_approved_verification_before_review(self):
        def rewrite_check(worktree, **kwargs):
            (worktree / "check.py").write_text("pass\n")
            return {**turn(), "cost_usd": 0.1}

        with patch.object(agent_runners, "run_observer", return_value={**turn(plan("write")), "cost_usd": 0.1}) as observer, \
                patch.object(agent_runners, "run_round", side_effect=rewrite_check):
            result = factory.run_auto("Implement login", self.repo, execute=True, runner="claude", max_rounds=1,
                                      verify=["python3 check.py"], budget_usd=1)
        self.assertEqual(result["outcome"], "failed", result)
        self.assertIn("Restore existing verification", result["reason"])
        observer.assert_called_once()
        self.assertEqual(self.branches(), ["main"])

    def test_planner_usage_limit_is_distinct_from_other_failures(self):
        failure = {**turn(), "exit_code": 1, "summary": "private details"}
        result = self.run_goal([{**failure, "usage_limit": True}], plan_only=True)
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual(result["reason"], "Model provider usage limit reached")
        self.assertNotIn("private details", json.dumps(result))
        self.assertEqual(result["failureClass"], "usage-limit")
        refused = self.run_goal([failure], plan_only=True)
        self.assertEqual((refused["outcome"], refused["failureClass"]), ("refused", "usage-limit"))
        self.assertEqual(self.observer.call_count, 0)
        factory_telemetry.cooldown_path(self.repo).unlink()
        other = self.run_goal([failure], plan_only=True)
        self.assertEqual(other["reason"], "planner exited with code 1")

    def test_no_checks_only_allows_planning(self):
        before = self.snapshot()
        self.assertEqual(self.run_goal([], verify=[])["outcome"], "refused")
        self.observer.assert_not_called()
        result = self.run_goal([turn(plan("write"))], verify=[], plan_only=True)
        self.assertEqual(result["outcome"], "planned")
        self.builder.assert_not_called()
        self.assertEqual(self.branches(), ["main"])
        self.assertEqual(self.snapshot(), before)

    def test_lock_and_stop_prevent_new_work(self):
        with state.project_lock(self.repo, "busy", 30):
            self.assertEqual(self.run_goal([])["outcome"], "refused")
        (self.home / "STOP").touch()
        self.assertEqual(self.run_goal([])["outcome"], "stopped")
        self.observer.assert_not_called()
        self.assertEqual(self.branches(), ["main"])

    def test_stop_during_build_collects_usage_before_discarding_batch(self):
        def build(**kwargs):
            (self.home / "STOP").touch()
            return self.write_marker(**kwargs)

        result = self.run_goal([turn(plan("write"))], build)
        self.assertEqual(result["outcome"], "stopped")
        self.assertEqual(result["usage"]["samples"], 2)
        self.assertEqual(self.branches(), ["main"])

    def test_cleanup_failure_reports_the_retained_worktree_and_original_problem(self):
        with patch.object(state, "remove_worktree", side_effect=RuntimeError("locked run worktree")):
            result = self.run_goal([turn(plan("write")), turn(REJECTED)], self.write_marker, max_rounds=1)
        self.assertEqual(result["outcome"], "failed")
        self.assertIn(REJECTED["findings"][0], result["reason"])
        self.assertEqual(result["cleanupError"], "locked run worktree")
        self.assertIn(result["branch"], self.branches())
        self.assertTrue((self.home / result["worktree"].removeprefix("$ZEROBOT_HOME/")).is_dir())

    def test_read_only_observer_cannot_write_even_with_a_valid_reply(self):
        def observe(worktree, **kwargs):
            (worktree / "extra").touch()
            return turn(plan("write"))

        result = self.run_goal(observe)
        self.assertEqual(result["outcome"], "failed")
        self.assertIn("uncommitted", result["reason"])
        self.builder.assert_not_called()
        self.assertEqual(self.branches(), ["main"])

    def test_verifier_cannot_modify_candidate_but_untracked_artifacts_are_discarded(self):
        for path, expected in (("fixed.txt", "failed"), ("report.txt", "converged")):
            with self.subTest(path=path):
                command = shlex.join(["python3", "-c", f"open('{path}', 'w').write('output')"])
                result = self.run_goal([turn(plan("write")), turn(APPROVED)], self.write_marker, verify=[command])
                self.assertEqual(result["outcome"], expected, result)
                if expected == "failed":
                    self.assertNotIn("candidateCommit", result)
                    self.assertEqual(self.observer.call_count, 1)
                else:
                    self.assertNotIn(path, git(self.repo, "ls-tree", "--name-only", result["branch"]))

    def test_conflict_replans_without_partial_integration(self):
        def build(worktree, brief, **kwargs):
            name = brief.split("\nAssigned task\n| ")[1].split()[0]
            self.assertFalse((worktree / "fixed.txt").exists())
            (worktree / "fixed.txt").write_text(name)
            return turn()

        before = self.snapshot()
        result = self.run_goal([turn(plan("left", "right")), turn(plan("both")), turn(APPROVED)], build)
        self.assertEqual(result["outcome"], "converged", result)
        self.assertEqual(result["iterations"][0]["status"], "conflict")
        self.assertIn("conflicts in fixed.txt", self.observer.call_args_list[1].kwargs["brief"])
        self.assertEqual(git(self.repo, "show", result["branch"] + ":fixed.txt"), "both")
        self.assertEqual(git(self.repo, "rev-list", "--count", "HEAD.." + result["branch"]), "1")
        self.assertEqual(self.snapshot(), before)

    def test_rejected_tree_cannot_be_approved_by_retrying_the_review(self):
        result = self.run_goal(
            [turn(plan("write")), turn(REJECTED), turn(plan("retry")), turn(APPROVED)], self.write_marker,
            keep_failed=True,
        )
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual(self.observer.call_count, 3)
        self.assertIn("rejected", result["reason"])
        self.assertNotIn("candidateCommit", result)
        self.assertIn(result["branch"], self.branches())
        retained = self.home / result["worktree"].removeprefix("$ZEROBOT_HOME/")
        self.assertTrue((retained / "fixed.txt").is_file())

    def test_large_contract_cannot_displace_feedback_or_be_dropped_in_replanning(self):
        first = plan("write")
        first["architecture"] = "Retain this contract. " * 240
        repair = plan("document")
        repair["requirements"] = ["Only add a note"]

        def build(brief, worktree, **kwargs):
            if "document (" in brief:
                self.assertIn(REJECTED["findings"][0], brief)
                self.assertIn(first["requirements"][0], brief)
                (worktree / "README.md").write_text("Look for fixed.txt")
            return self.write_marker(worktree)

        result = self.run_goal([turn(first), turn(REJECTED), turn(repair), turn(APPROVED)], build)
        self.assertEqual(result["outcome"], "converged", result)
        review = self.observer.call_args.kwargs["brief"]
        self.assertIn(REJECTED["findings"][0], review)
        self.assertIn(first["requirements"][0], review)
        self.assertNotIn(repair["requirements"][0], review)

    def test_repeated_verification_failure_with_no_edits_stops_early(self):
        result = self.run_goal([turn(plan("write"))] * 3, lambda **kwargs: turn())
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual(result["iterationsExecuted"], 2)
        self.assertIn("No progress", result["reason"])
        self.assertTrue(result["failureSignature"].startswith("sha256:"))
        self.assertEqual(self.branches(), ["main"])


if __name__ == "__main__":
    unittest.main()


class StageTimeoutTests(AutopilotTestBase):
    def run_goal(self, replies, build=None, **kwargs):
        options = dict(verify=["python3 check.py"], max_rounds=1, runner_timeout=900)
        options.update(kwargs)
        with patch.object(agent_runners, "run_observer", side_effect=replies) as observer, \
                patch.object(agent_runners, "run_round", side_effect=build) as builder:
            self.observer, self.builder = observer, builder
            return factory.run_factory("Create a marker", self.repo, **options)

    def test_planner_and_reviewer_use_their_own_limits(self):
        def build(worktree, **kwargs):
            self.assertEqual(kwargs["timeout_sec"], 900)
            (worktree / "fixed.txt").write_text("ok\n")
            return turn()

        result = self.run_goal([turn(plan("marker")), turn(APPROVED)], build=build,
                               planner_timeout=120, reviewer_timeout=60)
        self.assertEqual(result["outcome"], "converged")
        limits = [call.kwargs["timeout_sec"] for call in self.observer.call_args_list]
        self.assertEqual(limits, [120, 60])
        self.assertEqual(self.record(result)["limits"]["plannerTimeoutSec"], 120)

    def test_stage_limits_default_to_the_runner_timeout_and_reject_bad_values(self):
        result = self.run_goal([turn(plan("marker"))], plan_only=True)
        self.assertEqual(self.observer.call_args.kwargs["timeout_sec"], 900)
        self.assertEqual(result["outcome"], "planned")
        for bad in (0, 4000, float("nan")):
            with self.subTest(bad=bad):
                refused = self.run_goal([], plan_only=True, planner_timeout=bad)
                self.assertEqual(refused["outcome"], "refused")
                self.assertIn("--planner-timeout", refused["reason"])


class DirectFixTests(AutopilotTestBase):
    def run_goal(self, replies, writes, **kwargs):
        options = dict(verify=["python3 check.py"], max_rounds=3)
        options.update(kwargs)
        files = iter(writes)

        def build(worktree, **_):
            (worktree / next(files)).write_text("ok\n")
            return turn()

        with patch.object(agent_runners, "run_observer", side_effect=replies) as observer, \
                patch.object(agent_runners, "run_round", side_effect=build) as builder:
            self.observer, self.builder = observer, builder
            return factory.run_factory("Create a marker", self.repo, **options)

    def test_failed_check_skips_the_planner_once_then_replans(self):
        result = self.run_goal([turn(plan("first")), turn(plan("second")), turn(APPROVED)],
                               ["draft.txt", "note.txt", "fixed.txt"])
        self.assertEqual(result["outcome"], "converged")
        record = self.record(result)
        self.assertEqual([it["status"] for it in record["iterations"]],
                         ["verification-failed", "verification-failed", "approved"])
        self.assertEqual([it.get("directFix", False) for it in record["iterations"]], [False, True, False])
        self.assertEqual(record["iterations"][1]["plan"]["tasks"][0]["id"], "fix")
        self.assertEqual([call["stage"] for call in record["calls"]],
                         ["planner", "builder", "builder", "planner", "builder", "reviewer"])

    def test_direct_fix_can_be_turned_off(self):
        result = self.run_goal([turn(plan("first")), turn(plan("second")), turn(APPROVED)],
                               ["draft.txt", "fixed.txt"], direct_fix=False)
        self.assertEqual(result["outcome"], "converged")
        self.assertEqual([call["stage"] for call in self.record(result)["calls"]],
                         ["planner", "builder", "planner", "builder", "reviewer"])


class SpeculativeReviewTests(AutopilotTestBase):
    def run_goal(self, replies, writes, **kwargs):
        options = dict(verify=["python3 check.py"], max_rounds=3, speculative_review=True)
        options.update(kwargs)
        files = iter(writes)
        self.briefs = []

        def observe(**call):
            self.briefs.append(call["brief"])
            return replies.pop(0)

        def build(worktree, **_):
            (worktree / next(files)).write_text("ok\n")
            return turn()

        with patch.object(agent_runners, "run_observer", side_effect=observe), \
                patch.object(agent_runners, "run_round", side_effect=build):
            return factory.run_factory("Create a marker", self.repo, **options)

    def test_review_runs_alongside_passing_checks(self):
        result = self.run_goal([turn(plan("marker")), turn(APPROVED)], ["fixed.txt"])
        self.assertEqual(result["outcome"], "converged")
        record = self.record(result)
        self.assertEqual(record["iterations"][0]["speculativeReview"], "used")
        self.assertIn("running in a separate checkout", self.briefs[1])
        self.assertEqual([call["stage"] for call in record["calls"]], ["planner", "builder", "reviewer"])

    def test_review_is_discarded_when_a_check_fails(self):
        result = self.run_goal([turn(plan("marker")), turn(APPROVED), turn(APPROVED)], ["draft.txt", "fixed.txt"])
        self.assertEqual(result["outcome"], "converged")
        record = self.record(result)
        self.assertEqual([it["status"] for it in record["iterations"]], ["verification-failed", "approved"])
        self.assertEqual([it["speculativeReview"] for it in record["iterations"]], ["discarded", "used"])
        self.assertNotIn("review", record["iterations"][0])
        self.assertEqual([call["stage"] for call in record["calls"]],
                         ["planner", "builder", "reviewer", "builder", "reviewer"])

    def test_budget_turns_speculative_review_off(self):
        result = self.run_goal([turn(plan("marker")), turn(APPROVED)], ["fixed.txt"], runner="claude", budget_usd=5)
        record = self.record(result)
        self.assertNotIn("speculativeReview", record["iterations"][0])
        self.assertFalse(record["routing"]["speculativeReview"])


class ParallelCheckTests(AutopilotTestBase):
    def test_independent_checks_run_at_the_same_time(self):
        import time as clock

        sleeper = "python3 -c 'import time; time.sleep(0.6)'"
        steps = autopilot.parse_verify_steps([sleeper, sleeper, sleeper], 30)
        started = clock.monotonic()
        executed = autopilot._verify(self.repo, steps, clock.monotonic() + 60, None, parallel=True)
        elapsed = clock.monotonic() - started
        self.assertEqual([entry["result"]["passed"] for entry in executed], [True, True, True])
        self.assertEqual([entry["result"]["id"] for entry in executed], [step["id"] for step in steps])
        self.assertLess(elapsed, 1.5)
