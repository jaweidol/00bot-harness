"""Exercise the public tick command with a temporary fleet, Git repo and offline runner."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import time
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import autopilot_state as state
import harness
import tick
import work_queue
from test_autopilot import AutopilotTestBase, git


class TickTests(AutopilotTestBase):
    def enqueue(self, identifier="fix", priority=0, goal="Fix the check", **options):
        path = self.repo / ".00bot" / "queue" / f"{identifier}.json"
        state.write_json_atomic(path, {
            "schemaVersion": 1, "id": identifier, "goal": goal, "priority": priority,
            "verify": [{"id": "unit", "argv": ["python3", "check.py"]}],
            **options,
        })
        return path

    def cli(self, *args, code=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            actual = harness.main(["tick", "--workspace", str(self.repo), *args])
        self.assertEqual(actual, code, out.getvalue())
        lines = out.getvalue().splitlines()
        self.assertLessEqual(len(lines), 1)
        return json.loads(lines[0]) if lines else None

    def test_idle_lock_and_stop_are_silent(self):
        self.assertIsNone(self.cli())
        self.enqueue()
        with state.project_lock(self.repo, "busy", stale_after_sec=600):
            self.assertIsNone(self.cli())
            self.assertIsNone(self.cli())
        (self.repo / ".00bot" / "STOP").touch()
        self.assertIsNone(self.cli())
        self.assertEqual(work_queue.read_items(self.repo), {})
        self.assertEqual(self.stub_calls(), [])

    def test_one_item_per_tick_persists_priority_and_usage(self):
        self.enqueue("a")
        selected = self.enqueue("z", priority=10)
        original = selected.read_bytes()
        before = self.snapshot()
        first = self.cli("--model", "stub")
        self.assertEqual((first["item"], first["status"], first["attempts"]), ("queue:z", "done", 1))
        self.assertEqual(first["usage"]["cacheHitRate"], 1)
        self.assertEqual(first["usage"]["cacheTokenRatio"], 0.6)
        self.assertEqual(first["usage"]["totalTokens"], 110)
        self.assertEqual(self.record(first)["rounds"][0]["usage"]["cacheReadTokens"], 60)
        self.assertEqual(self.record(first)["runner"]["model"], "stub")
        self.assertEqual(list(work_queue.read_items(self.repo)), ["queue:z"])
        second = self.cli()
        self.assertEqual(second["item"], "queue:a")
        self.assertNotEqual(first["branch"], second["branch"])
        for result in (first, second):
            self.assertEqual(git(self.repo, "rev-parse", result["branch"] + "^"), before["head"])
        self.assertIsNone(self.cli())
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(selected.read_bytes(), original)
        self.assertEqual(len(self.stub_calls()), 2)

    def test_failure_lesson_requires_repetition_and_three_failures_park_an_item(self):
        os.environ["STUB_MODE"] = "noop"
        self.enqueue()
        first = self.cli("--max-rounds", "1", code=1)
        self.assertEqual(first["status"], "active")
        self.assertEqual(harness.list_lessons(), [])
        second = self.cli("--max-rounds", "1", code=1)
        self.assertEqual(first["failureSignature"], second["failureSignature"])
        lesson, = harness.list_lessons()
        self.assertEqual(lesson["rule"], "Run `unit` before declaring completion.")
        third = self.cli("--max-rounds", "1", code=1)
        self.assertEqual((third["status"], third["consecutiveFailures"]), ("blocked", 3))
        self.assertIsNone(self.cli())
        self.assertEqual(len(self.stub_calls()), 3)
        self.assertEqual(self.branches(), ["main"])
        os.environ["STUB_MODE"] = "fix"
        self.enqueue(goal="Revised goal")
        result = self.cli()
        self.assertEqual((result["status"], result["attempts"]), ("done", 1))
        self.assertEqual(harness.list_lessons()[0]["status"], "TRY")
        self.repo = self.make_repo("second")
        self.enqueue()
        self.assertEqual(self.cli()["status"], "done")
        self.assertEqual(harness.list_lessons()[0]["status"], "KEEP")

    def test_verify_only_does_not_consume_the_item_or_commit_output(self):
        self.enqueue(verify=[{"id": "check", "argv": ["python3", "-c", "open('artifact', 'w').close()"]}])
        result = self.cli("--runner", "verify-only")
        self.assertFalse(result["builderRan"])
        self.assertEqual(result["usage"]["samples"], 0)
        self.assertNotIn("candidateCommit", result)
        self.assertEqual(work_queue.read_items(self.repo), {})
        self.assertEqual(self.stub_calls(), [])
        self.assertEqual(self.branches(), ["main"])
        self.assertEqual(self.cli()["status"], "done")

    def test_foreground_wait_stops_on_global_stop_file(self):
        self.enqueue()
        self.enqueue("later")
        # Replace only tick's own clock: patching time.sleep globally also counts subprocess polling,
        # which grows when the machine is busy (for example when test modules run in parallel).
        wait = MagicMock(side_effect=lambda _: (self.home / "STOP").touch())
        with patch.object(tick, "time", SimpleNamespace(sleep=wait, monotonic=time.monotonic)):
            result = self.cli("--every", "15m")
        self.assertEqual(result["item"], "queue:fix")
        wait.assert_called_once()
        self.assertEqual(len(self.stub_calls()), 1)
        self.assertIsNone(self.cli())

    def test_due_routines_run_once_per_window_inside_the_tick(self):
        """Covers: tick-cycle, routine-execution"""
        folder = harness.runtime_paths.data.agents / "scout" / "automations" / "transcript-healthcheck"
        folder.mkdir(parents=True)
        (folder / "automation.json").write_text(json.dumps(
            {"name": "transcript-healthcheck", "trigger": {"type": "cron", "cron": "0 0 1 1 *"}}), encoding="utf-8")
        report = {"proposals": [{"id": "one"}, {"id": "two"}]}
        with patch.object(harness, "run_transcript_healthcheck", return_value=report) as check:
            first = self.cli()
            self.assertEqual(first["routines"], [{"name": "transcript-healthcheck", "proposals": 2}])
            self.assertNotIn("item", first)
            self.assertIsNone(self.cli())
            self.enqueue()
            second = self.cli()
        check.assert_called_once_with()
        self.assertEqual((second["routines"], second["item"], second["status"]), ([], "queue:fix", "done"))
        self.assertEqual(len(self.stub_calls()), 1)

    def test_refusals_do_not_run_a_builder(self):
        for args in [
            ["--every", "0m"], ["--max-rounds", "11"], ["--runner", "codex", "--budget-usd", "1"],
            ["--runner", "verify-only", "--repair-run"], ["--runner", "verify-only", "--every", "1s"],
        ]:
            self.assertEqual(self.cli(*args, code=2)["outcome"], "refused")
        self.enqueue(verify=[])
        result = self.cli(code=2)
        self.assertIn("fix.json.verify", result["reason"])
        self.assertEqual(self.stub_calls(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
