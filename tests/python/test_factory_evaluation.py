"""Exercise self-assessment and the promotion gate in disposable local repositories."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_runners
import autopilot_state as state
import factory_evaluation as evaluation
import work_queue
from test_autopilot import AutopilotTestBase, git


BENCHMARK = """\
from pathlib import Path
import json
ready = Path("fixed.txt").exists()
metrics = {
    "workloadId": "synthetic-cart", "tasks": 10, "passed": 10 if ready else 9,
    "totalTokens": 80 if ready else 100, "costUsd": 0.1, "durationMs": 123,
}
print("00BOT_METRICS " + json.dumps(metrics))
"""


class FactoryEvaluationTests(AutopilotTestBase):
    def setUp(self):
        super().setUp()
        self.other = git(self.repo, "rev-parse", "HEAD")
        self.base = self.commit({
            "package.json": '{"name":"00bot-harness"}', "runtime/factory.py": "", "runtime/harness.py": "",
            "measure.py": BENCHMARK, "test_harness.py": (self.repo / "check.py").read_text(),
        })

    def commit(self, sources):
        for path, content in sources.items():
            target = self.repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "fixture")
        return git(self.repo, "rev-parse", "HEAD")

    def journal(self, run_id, **fields):
        state.write_json_atomic(state.run_paths(self.repo, run_id)["run_dir"] / "run.json", {
            "runId": run_id, "workflow": "factory", "outcome": "converged",
            "startedAt": "2026-12-01T00:00:00Z", "finishedAt": "2026-12-01T00:00:02Z",
            "goal": "private text", "iterations": [{"status": "approved"}], **fields,
        })

    def assess(self):
        return evaluation.self_assessment(self.repo, base_commit=self.base)

    def test_only_committed_bot_identity_and_lockfile_count(self):
        (self.repo / "pnpm-lock.yaml").touch()
        self.assertEqual(evaluation.self_verify(self.repo, self.base), [])
        self.assertFalse(evaluation.self_assessment(self.repo, base_commit=self.other)["eligible"])
        locked = self.commit({})
        self.assertEqual(evaluation.self_verify(self.repo, locked), [evaluation.INSTALL, "pnpm test"])
        foreign = self.commit({"package.json": '{"name":"another-project"}'})
        self.assertFalse(evaluation.self_assessment(self.repo, base_commit=foreign)["eligible"])
        with patch.object(agent_runners, "run_argv", side_effect=AssertionError("should not execute")):
            report = evaluation.evaluate_candidate(self.repo, self.base, foreign, verify=["python3 check.py"])
        self.assertEqual(report["status"], "refused")
        self.assertFalse(report["approved"])

    def test_no_history_or_incomplete_runs_do_not_create_work(self):
        initial = self.assess()
        self.assertIsNone(initial["item"])
        self.assertIsNone(initial["metrics"]["successRate"])
        self.assertIsNone(initial["metrics"]["costUsd"])
        self.assertIsNone(initial["metrics"]["usage"]["cacheHitRate"])
        self.assertFalse(state.project_dir(self.repo, create=False).exists())
        self.journal("plan", planOnly=True, outcome="failed")
        self.journal("stopped", outcome="stopped")
        self.journal("legacy", outcome="failed", workflow="autopilot")
        self.journal("active", outcome=None)
        self.journal("good")
        self.assertIsNone(self.assess()["item"])
        self.assertEqual(self.assess()["metrics"]["runs"], 1)

    def test_evidence_is_local_coverage_aware_and_deduplicated(self):
        self.journal("run-1", calls=[
            {"stage": "builder", "usage": {"inputTokens": 20, "outputTokens": 4, "cacheReadTokens": 10}},
            {"stage": "reviewer", "usage": {"inputTokens": 30, "outputTokens": 3, "cacheReadTokens": 0}},
            {"stage": "planner"},
        ], costUsd=0, iterations=[{"status": "changes-requested"}, {"status": "approved"}])
        self.journal("run-2", outcome="failed", finishedAt="invalid", iterations=[{"status": "verification-failed"}])
        self.journal("run-3", outcome="failed", iterations=[{"status": "verification-failed"}])
        self.journal("broken", candidateCommit="HEAD")
        result = self.assess()
        metrics = result["metrics"]
        self.assertEqual(metrics["runs"], 3)
        self.assertEqual(metrics["unavailableJournals"], 1)
        self.assertEqual((metrics["failed"], metrics["successRate"]), (2, 1 / 3))
        self.assertEqual((metrics["costUsd"], metrics["costRuns"]), (0, 1))
        self.assertEqual((metrics["durationRuns"], metrics["meanDurationMs"]), (2, 2000))
        self.assertEqual((metrics["reviewRejections"], metrics["extraIterations"]), (1, 1))
        self.assertEqual(metrics["usage"]["totalTokens"], 57)
        self.assertEqual(metrics["usage"]["cacheHitRate"], 0.5)
        self.assertEqual(metrics["usage"]["cacheTokenRatio"], 0.2)
        self.assertEqual(metrics["usage"]["coverage"], 2 / 3)
        self.assertEqual(metrics["usageByStage"]["builder"]["totalTokens"], 24)
        self.assertNotIn("private text", json.dumps(result))
        item = result["item"]
        self.assertEqual(item["itemId"], "self:verification")
        self.assertEqual(item["evidence"], ["run-3", "run-2"])
        self.assertEqual(self.assess()["item"], item)
        work_queue.record_result(self.repo, item, {}, {"runId": "self-1", "outcome": "converged"})
        self.assertEqual(self.assess()["item"]["itemId"], "self:review")
        self.journal("self-1", itemId=item["itemId"], itemDigest=item["digest"], finishedAt="2026-12-01T00:01:00Z")
        self.assertIsNone(self.assess()["item"])
        self.journal("run-4", finishedAt="2026-12-01T00:02:00Z", outcome="limit")
        self.assertEqual(self.assess()["item"]["itemId"], "self:limit")

    def test_same_stage_repeated_uncached_calls_support_an_objective(self):
        observed = {"stage": "builder", "usage": {"inputTokens": 40, "outputTokens": 5, "cacheReadTokens": 0}}
        self.journal("low", calls=[observed, {"stage": "builder", "usage": {"inputTokens": 10}}])
        self.assertIsNone(self.assess()["item"])
        self.journal("measured", calls=[observed, observed])
        self.assertEqual(self.assess()["item"]["itemId"], "self:cache")

    def test_legacy_counters_preserve_observations_without_inventing_hits(self):
        self.journal("old", usage={"totalTokens": 123, "cacheReadTokens": 0},
                     usageByStage={"builder": {"totalTokens": 89}})
        result = self.assess()
        self.assertEqual(result["metrics"]["usage"]["totalTokens"], 123)
        self.assertEqual(result["metrics"]["usageByStage"]["builder"]["totalTokens"], 89)
        self.assertIsNone(result["metrics"]["usage"]["cacheHitRate"])
        self.assertIsNone(result["item"])

    def test_real_red_green_on_clean_checkouts_preserves_dirty_workspace(self):
        candidate = self.commit({"fixed.txt": "ok", "tests/python/test_new.py": ""})
        (self.repo / "check.py").write_text("private text")
        before = self.snapshot()
        report = evaluation.evaluate_candidate(self.repo, self.base, candidate)
        self.assertEqual(report["status"], "improved", report)
        self.assertTrue(report["approved"])
        self.assertEqual(report["improvements"], ["detected.checks"])
        for side, passed in (("baseline", False), ("candidate", True)):
            self.assertEqual([trial[0]["passed"] for trial in report[side]["attempts"]], [passed, passed])
        self.assertNotIn(str(self.tmp), json.dumps(report))
        self.assertNotIn("argv", json.dumps(report))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(git(self.repo, "worktree", "list").count("\n"), 0)

    def test_changed_verifier_existing_test_or_same_source_never_qualifies(self):
        changed = self.commit({"check.py": "pass\n"})
        altered_test = self.commit({"test_harness.py": "pass\n"})
        for base, candidate, expected in (
            (self.base, self.base, "unchanged"), (self.base, changed, "refused"),
            (changed, altered_test, "refused"), (altered_test, changed, "refused"),
        ):
            with self.subTest(candidate=candidate):
                report = evaluation.evaluate_candidate(self.repo, base, candidate, verify=["python3 check.py"])
                self.assertFalse(report["approved"])
                self.assertEqual(report["status"], expected)
                self.assertFalse(report["candidate"]["attempts"])

    def test_changing_the_target_of_a_verification_link_is_refused(self):
        try:
            (self.repo / "verify.py").symlink_to("check.py")
        except OSError as exc:
            self.skipTest(str(exc))
        base = self.commit({})
        changed = self.commit({"check.py": "pass\n"})
        report = evaluation.evaluate_candidate(self.repo, base, changed, verify=["python3 verify.py"])
        self.assertEqual(report["status"], "refused")
        self.assertFalse(report["baseline"]["attempts"])

    def test_missing_dependency_empty_discovery_stop_and_invalid_limits(self):
        candidate = self.commit({"fixed.txt": "ok"})
        for command in (
            "missing-00bot-tool", 'python3 -c "import missing_dependency_00bot"',
            "python3 -m unittest discover -p nothing_test_*.py",
        ):
            with self.subTest(command=command):
                report = evaluation.evaluate_candidate(self.repo, self.base, candidate, verify=[command])
                self.assertEqual(report["status"], "blocked", report)
                self.assertFalse(report["approved"])
                self.assertFalse(report["candidate"]["attempts"])
        self.assertEqual(evaluation.evaluate_candidate(self.repo, self.base, candidate, max_minutes=0)["status"], "refused")
        self.home.mkdir(exist_ok=True)
        (self.home / "STOP").touch()
        self.assertEqual(evaluation.evaluate_candidate(self.repo, self.base, candidate)["status"], "stopped")

    def test_benchmark_readiness_uses_only_first_scan_and_requires_room_to_improve(self):
        regression = {"id": "test", "passed": True}
        setup = {"id": "dependencies", "passed": True, "setup": True}
        metrics = {"workloadDigest": "a" * 64, "tasks": 10, "passed": 10, "durationMs": 20}
        benchmark = {"id": "benchmark", "passed": True, "metrics": metrics}
        with patch.object(agent_runners, "run_argv", side_effect=AssertionError("scan must not rerun")):
            self.assertFalse(evaluation.benchmark_ready({"attempts": []}))
            self.assertFalse(evaluation.benchmark_ready({"attempts": [[regression, benchmark]]}))
            for improvement in ({"passed": 9}, {"totalTokens": 30}, {"costUsd": 0.1}):
                measured = {**benchmark, "metrics": {**metrics, **improvement}}
                self.assertTrue(evaluation.benchmark_ready({"attempts": [[setup, measured, regression]]}))
                self.assertFalse(evaluation.benchmark_ready({"attempts": [[setup, measured, benchmark]]}))
                self.assertFalse(evaluation.benchmark_ready({"attempts": [[regression], [measured]]}))

    def test_explicit_benchmark_with_independent_regression(self):
        candidate = self.commit({"fixed.txt": "ok"})
        report = evaluation.evaluate_candidate(
            self.repo, self.base, candidate, verify=["python3 measure.py", "python3 -m py_compile runtime/factory.py"],
        )
        self.assertTrue(report["approved"], report)
        self.assertEqual(report["improvements"], ["step-1.passed", "step-1.totalTokens"])
        self.assertNotIn("synthetic-cart", json.dumps(report))
        self.assertEqual(report["baseline"]["attempts"][0][0]["metrics"]["totalTokens"], 100)
        self.assertEqual(report["candidate"]["attempts"][0][0]["metrics"]["totalTokens"], 80)
        alone = evaluation.evaluate_candidate(self.repo, self.base, candidate, verify=["python3 measure.py"])
        self.assertEqual(alone["status"], "blocked")

    def test_jitter_changed_workload_metric_loss_and_tradeoffs_block_upgrade(self):
        base = {"tasks": 10, "passed": 10, "totalTokens": 120, "costUsd": 0.3, "workloadDigest": "same", "durationMs": 99}

        def trial(metrics):
            return [{"id": "test", "passed": True}, {"id": "bench", "passed": True, "metrics": metrics}]

        for change, expected in (
            ({"durationMs": 4}, "unchanged"), ({"workloadDigest": "different"}, "blocked"),
            ({"tasks": 11}, "blocked"), ({"totalTokens": 100, "costUsd": 0.4}, "regressed"),
            ({"costUsd": 0.25}, "improved"),
        ):
            with self.subTest(change=change):
                report = {
                    "baseline": {"attempts": [trial(base), trial(base)]},
                    "candidate": {"attempts": [trial({**base, **change}), trial({**base, **change})]},
                    "improvements": [], "regressions": [],
                }
                self.assertEqual(evaluation._compare(report)[0], expected)
                report["candidate"]["attempts"][1][1].pop("metrics")
                self.assertEqual(evaluation._compare(report)[0], "blocked")

    def test_flaky_baseline_or_candidate_regression_cannot_pass(self):
        candidate = self.commit({"fixed.txt": "ok"})
        passed = (0, b"", b"", False)
        failed = (1, b"", b"assertion failed", False)
        for outcomes, expected in (([failed, passed, passed, passed], "blocked"), ([failed] * 3 + [passed], "regressed")):
            with self.subTest(expected=expected), patch.object(agent_runners, "run_argv", side_effect=outcomes):
                report = evaluation.evaluate_candidate(self.repo, self.base, candidate)
                self.assertEqual(report["status"], expected, report)
                self.assertFalse(report["approved"])


if __name__ == "__main__":
    unittest.main()
