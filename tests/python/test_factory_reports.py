"""Offline checks for the web console's read-only project and run views."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))

import autopilot_state as state
import factory_reports as reports
import work_queue


class FactoryReportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="00bot-reports-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.workspace = self.root / "shop"
        self.workspace.mkdir()
        self.home = self.root / "state"
        environment = patch.dict(os.environ, {"ZEROBOT_HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        self.project = self.home / "projects" / state.project_key(self.workspace)
        self.queue = self.workspace / ".00bot" / "queue"

    def item(self, name, **fields):
        state.write_json_atomic(self.queue / f"{name}.json", {
            "schemaVersion": 1, "id": name, "goal": f"Complete {name}",
            "verify": [{"id": "unit", "argv": ["test-command", "private-argument"]}], **fields,
        })

    def journal(self, name, **fields):
        path = self.project / "runs" / name / "run.json"
        state.write_json_atomic(path, {
            "runId": name, "workflow": "factory", "goal": "Change checkout",
            "startedAt": "2026-10-01T12:00:00Z", **fields,
        })
        return path

    def test_empty_reads_do_not_create_state_or_queue(self):
        self.assertEqual(reports.project_summary(self.workspace), {
            "id": state.project_key(self.workspace), "name": "shop", "stopped": None, "nextItem": None,
            "pending": 0, "blocked": 0, "done": 0, "latest": None,
        })
        self.assertEqual(reports.project_detail(self.workspace), {"queue": [], "runs": [], "run": None})
        with self.assertRaises(KeyError):
            reports.get_run(self.workspace, "missing")
        self.assertFalse(self.home.exists())
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_queue_respects_priorities_attempts_and_content_changes(self):
        for index, name in enumerate(("change", "retry", "closed", "blocked")):
            self.item(name, priority=index)
        self.item("disabled", priority=99, enabled=False)
        history = {}
        for item in work_queue.load_queue(self.workspace):
            for attempt in range(3 if item["id"] == "blocked" else 1):
                outcome = "converged" if item["id"] in ("closed", "change") else "failed"
                work_queue.record_result(self.workspace, item, history, {"runId": f"run-{attempt}", "outcome": outcome})
        self.item("change", goal="Change the input")
        (self.home / "STOP").touch()
        with patch("subprocess.run", side_effect=AssertionError("reports must never execute commands")):
            summary = reports.project_summary(self.workspace)
            queue = reports.project_detail(self.workspace)["queue"]
        self.assertEqual(summary["stopped"], "$ZEROBOT_HOME/STOP")
        self.assertEqual((summary["pending"], summary["done"], summary["blocked"]), (2, 1, 1))
        self.assertEqual([item["status"] for item in queue], ["blocked", "done", "active", "pending"])
        self.assertEqual(summary["nextItem"], {"itemId": "queue:retry", "digest": queue[2]["digest"]})
        self.assertEqual(queue[0]["consecutiveFailures"], 3)
        self.assertEqual(queue[2]["lastRunId"], "run-0")
        self.assertEqual(queue[3]["attempts"], 0)
        self.assertNotIn("lastRunId", queue[3])
        self.assertNotIn("private-argument", json.dumps(queue))

    def test_query_reads_only_requested_history_and_can_select_an_older_run(self):
        for index in range(40):
            self.journal(f"20261001T1200{index:02d}Z-1234")
        latest = "20261001T120039Z-1234"
        oldest = "20261001T120000Z-1234"
        with patch.object(reports, "_read_run", wraps=reports._read_run) as read:
            self.assertEqual(reports.project_summary(self.workspace)["latest"]["runId"], latest)
            self.assertEqual(read.call_count, 1)
            read.reset_mock()
            detail = reports.project_detail(self.workspace)
            self.assertEqual(read.call_count, 30)
        self.assertEqual(len(detail["runs"]), 30)
        self.assertEqual(detail["run"]["runId"], latest)
        self.assertEqual(detail["runs"][-1]["runId"], "20261001T120010Z-1234")
        self.assertEqual(reports.project_detail(self.workspace, oldest)["run"]["runId"], oldest)
        with self.assertRaises(KeyError):
            reports.project_detail(self.workspace, "missing")

    def test_active_run_and_old_journal_without_outcome(self):
        old = self.journal("20261001T120000Z-ffff", converged=True)
        current = self.journal(
            "20261001T120000Z-0000", phase="building", updatedAt="2026-10-01T12:00:03Z",
            parentRunId=old.parent.name, itemId="queue:retry", itemDigest="1" * 64,
        )
        os.utime(old.parent, (100, 100))
        os.utime(current.parent, (101, 101))
        detail = reports.project_detail(self.workspace)
        self.assertEqual(detail["runs"][1]["outcome"], "unknown")
        self.assertFalse(reports.get_run(self.workspace, old.parent.name)["converged"])
        for run in (reports.project_summary(self.workspace)["latest"], detail["run"]):
            self.assertEqual(run["phase"], "building")
            self.assertEqual(run["updatedAt"], "2026-10-01T12:00:03Z")
            self.assertEqual(run["outcome"], "running")
            self.assertEqual(run["parentRunId"], old.parent.name)
            self.assertEqual(run["itemId"], "queue:retry")
            self.assertEqual(run["itemDigest"], "1" * 64)

    def test_preserves_selected_candidate_and_safe_review_evidence_only(self):
        digest = {"sha256": "b" * 64, "bytes": 73}
        plan = {
            "requirements": ["Calculate a total"], "architecture": "Add a cart module",
            "tasks": [{"id": "task-implement-cart", "role": "builder", "goal": "Implement cart", "dependsOn": []}],
        }
        self.journal(
            "selected", outcome="converged", phase="finished", candidateCommit="a" * 40, branch="00bot/selected",
            base={"commit": "c" * 64, "ref": "/etc/hidden"}, goal="Inspect /srv/hidden and token=hidden",
            limits={"jobs": 2, "maxIterations": 3, "hidden": True}, worktree="hidden", secret="hidden",
            iterations=[{
                "plan": plan, "status": "changes-requested", "batches": [{"tasks": ["task-implement-cart"], "head": "d" * 40}],
                "review": {"approved": False, "findings": ["Cover discounts", "password=hidden"], "raw": "hidden"},
                "feedback": "Review findings\nCover discounts\nBearer hidden",
                "checks": [{"id": "unit", "passed": True, "timedOut": False, "exitCode": 0, "durationMs": 17,
                            "stdout": {**digest, "raw": "hidden"}, "stderr": "hidden", "argv": ["hidden"]}],
            }, {"status": "verification-failed", "feedback": "unit (exit 1)\nhidden",
                "checks": [{"id": "unit", "passed": False}]},
            {"status": "approved", "review": {"approved": True, "findings": []}}],
        )
        run = reports.get_run(self.workspace, "selected")
        self.assertEqual(run["candidateCommit"], "a" * 40)
        self.assertEqual(run["branch"], "00bot/selected")
        self.assertEqual(run["base"], {"commit": "c" * 64})
        self.assertEqual(run["limits"], {"jobs": 2, "maxIterations": 3})
        first, failed, approved = run["iterations"]
        self.assertEqual(first["plan"], plan)
        self.assertEqual(first["batches"][0]["tasks"], ["task-implement-cart"])
        self.assertEqual(first["checks"][0]["stdout"], digest)
        self.assertFalse(first["review"]["approved"])
        self.assertIn("Cover discounts", first["feedback"])
        self.assertIn("unit", failed["feedback"])
        self.assertTrue(approved["review"]["approved"])
        self.assertNotIn("hidden", json.dumps(reports.project_detail(self.workspace)))

    def test_contradictory_evidence_cannot_authorize_a_candidate(self):
        self.journal("bad", candidateCommit="HEAD", base={"commit": "a" * 40})
        self.journal("orphan", itemDigest="a" * 64)
        for name in ("bad", "orphan"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                reports.get_run(self.workspace, name)
        self.journal("unchanged", outcome="converged", base={"commit": "c" * 40}, iterations=[{
            "review": {"approved": True, "findings": ["There is still a blocker"]},
            "checks": [{"id": "test", "passed": True, "exitCode": 1}, None],
        }, None])
        run = reports.get_run(self.workspace, "unchanged")
        self.assertEqual(run["base"], {"commit": "c" * 40})
        first, malformed = run["iterations"]
        self.assertNotIn("approved", first["review"])
        self.assertEqual(len(first["checks"]), 2)
        self.assertTrue(all("passed" not in check for check in first["checks"]))
        self.assertEqual(malformed["checks"], [])

    def test_calls_drive_coverage_by_stage_with_unknown_metrics_and_measured_zero(self):
        self.journal("usage", costUsd=None, calls=[
            {"stage": "planner", "iteration": 1, "usage": {"inputTokens": 100, "outputTokens": 3, "cacheReadTokens": 60}},
            {"stage": "builder", "task": "cart", "usage": {"inputTokens": 200, "outputTokens": 0, "cacheReadTokens": 0}},
            {"stage": "builder", "task": "web", "usage": {"inputTokens": 20, "outputTokens": 7}},
            {"stage": "reviewer", "usage": {"inputTokens": True, "extra": "hidden"}, "costUsd": None},
        ], usage={"totalTokens": 0, "extra": "hidden"}, usageByStage={"extra": "hidden"})
        run = reports.get_run(self.workspace, "usage")
        self.assertEqual(run["usage"]["coverage"], 0.75)
        self.assertEqual(run["usage"]["cacheCoverage"], 0.5)
        self.assertEqual(run["usage"]["cacheHitRate"], 0.5)
        self.assertEqual(run["usage"]["cacheTokenRatio"], 0.2)
        self.assertEqual(run["usage"]["totalTokens"], 330)
        self.assertEqual(run["calls"][1]["usage"]["cacheReadTokens"], 0)
        self.assertIsNone(run["calls"][2]["usage"]["cacheReadTokens"])
        self.assertEqual(run["usageByStage"]["builder"]["cacheHitRate"], 0)
        self.assertIsNone(run["usageByStage"]["reviewer"]["totalTokens"])
        self.assertIsNone(run["usageByStage"]["reviewer"]["cacheHitRate"])
        self.assertIsNone(run["costUsd"])
        self.assertNotIn("hidden", json.dumps(run))

    def test_legacy_autopilot_rounds_show_checks_without_command_or_raw_output(self):
        state.write_json_atomic(self.project / "runs" / "legacy" / "run.json", {
            "runId": "legacy", "runner": {"name": "codex"}, "outcome": "failed",
            "rounds": [{"round": 1, "passed": False,
                        "steps": [{"id": "unit", "passed": False, "argv": ["hidden"], "stdout": "hidden"}],
                        "usage": {"inputTokens": 42, "outputTokens": 3}}],
        })
        run = reports.get_run(self.workspace, "legacy")
        self.assertEqual(run["workflow"], "autopilot")
        self.assertEqual(run["rounds"][0]["steps"], [{"id": "unit", "passed": False}])
        self.assertEqual(run["iterations"][0], {"checks": run["rounds"][0]["steps"], "passed": False})
        self.assertEqual(run["usageByStage"]["builder"]["totalTokens"], 45)
        self.assertNotIn("hidden", json.dumps(run))

    def test_legacy_aggregate_only_preserves_observed_counts_and_valid_ratios(self):
        self.journal(
            "aggregate", usage={"inputTokens": 14, "samples": 2, "cacheHitRate": 1.2, "hidden": "hidden"},
            usageByStage={"planner": {"inputTokens": 12, "coverage": 0.5}, "hidden": {"inputTokens": 15}},
        )
        run = reports.get_run(self.workspace, "aggregate")
        self.assertEqual(run["usage"]["inputTokens"], 14)
        self.assertEqual(run["usage"]["samples"], 2)
        self.assertIsNone(run["usage"]["cacheHitRate"])
        self.assertIsNone(run["usage"]["cacheReadTokens"])
        self.assertEqual(run["usageByStage"]["planner"]["coverage"], 0.5)
        self.assertNotIn("hidden", json.dumps(run))

    def test_routing_and_context_metadata_exclude_prompts_and_lesson_bodies(self):
        routing = {
            "coreModel": "core-v1", "fastModel": "small-v1", "optimizeContext": True, "reuseLessons": False,
            "lessonsRecalled": 0, "lessonsLearned": 2, "recallFailed": False, "learnFailed": True,
            "skills": {
                "enabled": True, "decision": "selected", "contentLoaded": True, "truncated": False,
                "skillId": "00bot-gate", "routeId": "repair", "matchedTerms": ["repair"],
                "contextChars": 120, "sourceChars": 500, "savedChars": 380, "budgetChars": 3200,
                "prefixSha256": "a" * 64, "sourceSha256": "b" * 64,
                "references": ["skills/00bot-gate/references/repair-and-knowledge.md"],
                "omittedReferences": ["skills/00bot-gate/references/candidate-review.md"],
            },
        }
        context = {
            "route": "fast", "routeReason": "routine", "contextMode": "low-cache",
            "promptCharsBefore": 200, "promptChars": 150, "prefixChars": 50, "prefixSha256": "a" * 64,
        }
        self.journal(
            "route", selfUpgrade=True, itemId="self:review", verifyDigest="c" * 64,
            routing={**routing, "lessons": ["hidden"]},
            calls=[{"stage": "builder", **context, "brief": "hidden", "prefix": "hidden"},
                   {"stage": "planner", "route": ["hidden"], "routeReason": "hidden", "prefixSha256": "hidden",
                    "contextMode": "hidden", "promptCharsBefore": -1, "promptChars": True, "prefixChars": "hidden"}],
        )
        detail = reports.project_detail(self.workspace)
        run = detail["run"]
        for record in (detail["runs"][0], run, reports.project_summary(self.workspace)["latest"]):
            self.assertTrue(record["selfUpgrade"])
            self.assertEqual(record["verifyDigest"], "c" * 64)
        self.assertEqual(run["routing"], routing)
        self.assertEqual({key: run["calls"][0][key] for key in context}, context)
        self.assertTrue(context.keys().isdisjoint(run["calls"][1]))
        self.assertNotIn("hidden", json.dumps(detail))

    def test_evolution_exposes_only_cycle_facts_and_sanitized_objectives(self):
        cycle = {
            "phase": "finished", "updatedAt": "2026-10-01T12:04:30Z", "cycleId": "cycle-01",
            "outcome": "delivered", "reason": "Merged candidate", "baseCommit": "a" * 40,
            "source": "discovery", "itemId": "discovery:check", "runId": "run-01", "candidateCommit": "b" * 40,
            "every": "15m", "nextAt": "2026-10-01T12:19:30Z",
        }
        metrics = {
            "runs": 4, "succeeded": 3, "failed": 1, "successRate": 0.75, "reworkRuns": 1,
            "extraIterations": 2, "costUsd": None, "meanDurationMs": 150.5,
        }
        delivery = {"merged": True, "deployed": False, "released": False, "candidateCommit": "b" * 40}
        item = {"itemId": "discovery:check", "goal": "Fix price", "acceptanceCriteria": ["Totals match"]}
        state.write_json_atomic(self.project / "evolution.json", {
            **cycle, "worktree": "hidden",
            "discovery": {"outcome": "discovered", "reason": "Test failed", "stdout": "hidden",
                          "items": [{**item, "verify": [{"argv": ["hidden"]}]}]},
            "assessment": {"eligible": True, "metrics": {**metrics, "usage": "hidden"},
                           "item": {"goal": "Improve retries", "evidence": ["hidden"]}, "findings": ["hidden"]},
            "evaluation": {"approved": True, "status": "improved", "reason": "Passed", "stderr": "hidden"},
            "delivery": {**delivery, "command": "hidden"},
            "promotion": {"status": "ready", "url": "hidden"},
        })
        self.assertEqual(reports.project_detail(self.workspace)["evolution"], {
            **cycle, "discovery": {"outcome": "discovered", "reason": "Test failed", "items": [item]},
            "assessment": {"eligible": True, "metrics": metrics, "goal": "Improve retries"},
            "evaluation": {"approved": True, "status": "improved", "reason": "Passed"},
            "delivery": delivery, "promotion": {"status": "ready"},
        })

    def test_malformed_evolution_cannot_expose_record_contents_or_break_history(self):
        self.journal("valid")
        path = self.project / "evolution.json"
        state.write_json_atomic(path, {
            "phase": "scanning", "outcome": "running", "reason": "Check /srv/hidden\ntoken=hidden",
            "every": "hidden", "nextAt": "hidden", "runId": "../hidden", "source": "hidden",
            "assessment": {"eligible": "hidden", "metrics": {"runs": True, "successRate": 2, "costUsd": -2},
                           "item": {"goal": "token=hidden"}},
            "discovery": {"items": [None, {"itemId": "../hidden"}, {"itemId": "discovery:price",
                          "goal": "pass", "acceptanceCriteria": ["secret=hidden", {}, "Test passes"]}]},
            "evaluation": {"approved": 1, "status": "hidden"}, "promotion": {"status": {}},
            "delivery": {"merged": "hidden", "released": 1, "candidateCommit": "HEAD"},
        })
        cycle = reports.project_detail(self.workspace)["evolution"]
        self.assertEqual(cycle["phase"], "scanning")
        self.assertEqual(cycle["delivery"], {})
        self.assertNotIn("successRate", cycle["assessment"]["metrics"])
        self.assertNotIn("hidden", json.dumps(cycle))
        path.write_bytes(b"{")
        result = reports.project_detail(self.workspace)
        self.assertIsNone(result["evolution"])
        self.assertIn("error", result)
        self.assertEqual(result["run"]["runId"], "valid")
        outside = self.root / "other.json"
        path.rename(outside)
        state.write_json_atomic(outside, {"phase": "finished", "outcome": "published"})
        try:
            path.symlink_to(outside)
        except OSError as exc:
            self.skipTest(str(exc))
        result = reports.project_detail(self.workspace)
        self.assertIsNone(result["evolution"])
        self.assertIn("error", result)

    def test_invalid_queue_and_incomplete_journals_do_not_leak_or_hide_valid_history(self):
        self.item("broken", verify=[{"id": "test", "argv": ["hidden;"]}])
        self.journal("a-valid", outcome="planned", calls=[None, {"stage": {}, "usage": []}], iterations=[None])
        invalid = self.journal("b-mismatch", runId="a-valid", candidateCommit="d" * 40)
        self.journal("c-broken").write_bytes(b"\xff")
        self.journal("d-large").write_bytes(b" " * (reports.MAX_JSON_BYTES + 1))
        response = reports.project_detail(self.workspace)
        self.assertIn("error", response)
        self.assertEqual(response["run"]["runId"], "a-valid")
        self.assertNotIn("hidden", json.dumps(response))
        self.assertNotIn(str(self.root), json.dumps(response))
        self.assertIsNone(reports.project_summary(self.workspace)["nextItem"])
        for name in (invalid.parent.name, "c-broken", "d-large", "../a-valid", "/a-valid", "", None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                reports.get_run(self.workspace, name)

    def test_links_cannot_redirect_to_other_project_journals_or_queue(self):
        outside = self.root / "other"
        state.write_json_atomic(outside / "run.json", {"runId": "linked", "goal": "hidden", "candidateCommit": "a" * 40})
        runs = self.project / "runs"
        runs.mkdir(parents=True)
        self.queue.mkdir(parents=True)
        try:
            (runs / "linked").symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        (self.queue / "linked.json").symlink_to(outside / "run.json")
        with self.assertRaises(ValueError):
            reports.get_run(self.workspace, "linked")
        (runs / "linked").unlink()
        (runs / "linked").mkdir()
        (runs / "linked" / "run.json").symlink_to(outside / "run.json")
        with self.assertRaises(ValueError):
            reports.get_run(self.workspace, "linked")
        summary = reports.project_summary(self.workspace)
        self.assertIn("error", summary)
        self.assertIsNone(summary["latest"])
        self.assertNotIn("hidden", json.dumps(summary))


if __name__ == "__main__":
    unittest.main(verbosity=2)
