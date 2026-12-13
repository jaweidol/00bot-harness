"""Exercise live factory records while each stage is still executing."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from threading import Event
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_runners
import autopilot
import autopilot_state as state
import factory
from test_autopilot import AutopilotTestBase
from test_factory import APPROVED, plan, turn


class FactoryProgressTests(AutopilotTestBase):
    def live_record(self) -> dict:
        paths = list((state.project_dir(self.repo) / "runs").glob("*/run.json"))
        self.assertEqual(len(paths), 1)
        return json.loads(paths[0].read_text(encoding="utf-8"))

    def test_publishes_each_phase_and_parallel_usage_before_slower_task_finishes(self):
        planned = plan("fixed", "notes", "finish")
        planned["tasks"][2]["dependsOn"] = ["fixed", "notes"]
        fast_recorded = Event()
        write_json = state.write_json_atomic
        verify = autopilot._verify
        parent_run_id = state.new_run_id()

        def version(*args):
            current = self.live_record()
            self.assertEqual(current["phase"], "starting")
            self.assertEqual(current["parentRunId"], parent_run_id)
            self.assertNotIn("outcome", current)
            with self.assertRaises(state.LockHeld), state.project_lock(self.repo, "alternate", 30):
                self.fail("starting must already hold the project lock")
            return "stub-runner"

        def observer(*, brief, **kwargs):
            current = self.live_record()
            self.assertNotIn("finishedAt", current)
            if brief.startswith("00bot factory planner\n"):
                self.assertEqual(current["phase"], "planning")
                return turn(planned) | {"cost_usd": 0}
            self.assertEqual(current["phase"], "reviewing")
            checks = current["iterations"][0]["checks"]
            self.assertTrue(checks[0]["passed"])
            self.assertNotIn("argv", checks[0])
            return turn(APPROVED)

        def write_record(path, record):
            write_json(path, record)
            if [call.get("task") for call in record["calls"]] == [None, "notes"]:
                current = self.live_record()
                self.assertEqual(current["phase"], "building")
                self.assertEqual(current["usageByStage"]["builder"]["outputTokens"], 3)
                self.assertEqual(current["costUsd"], 0.2)
                fast_recorded.set()

        def build(*, worktree, brief, **kwargs):
            task_id = brief.split("\nAssigned task\n| ")[1].split()[0]
            current = self.live_record()
            self.assertEqual(current["phase"], "building")
            batch = current["iterations"][0]["batches"][-1]
            self.assertEqual(batch["tasks"], ["finish"] if task_id == "finish" else ["fixed", "notes"])
            self.assertNotIn("head", batch)
            if task_id == "fixed":
                self.assertTrue(fast_recorded.wait(5), "notes usage never appeared during the fixed build")
            (worktree / f"{task_id}.txt").write_text("ok\n", encoding="utf-8")
            return turn("synthetic output at /tmp/synthetic/private.txt") | {
                "usage": {"outputTokens": 3}, "cost_usd": 0.2,
            }

        def verify_with_snapshot(*args):
            current = self.live_record()
            self.assertEqual(current["phase"], "verifying")
            self.assertTrue(all(batch.get("head") for batch in current["iterations"][0]["batches"]))
            return verify(*args)

        with patch.object(agent_runners, "cli_version", side_effect=version), \
                patch.object(agent_runners, "run_observer", side_effect=observer), \
                patch.object(agent_runners, "run_round", side_effect=build), \
                patch.object(autopilot, "_verify", side_effect=verify_with_snapshot), \
                patch.object(state, "write_json_atomic", side_effect=write_record):
            result = factory.run_factory(
                "Create a marker", self.repo, verify=["python3 check.py"], jobs=2, parent_run_id=parent_run_id,
            )

        self.assertEqual(result["outcome"], "converged", result)
        self.assertEqual(result["parentRunId"], parent_run_id)
        current = self.live_record()
        self.assertEqual(current["phase"], "finished")
        self.assertGreaterEqual(current["updatedAt"], current["finishedAt"])
        self.assertEqual([call.get("task") for call in current["calls"]], [None, "fixed", "notes", "finish", None])
        self.assertNotIn("synthetic output", json.dumps(current))
        self.assertNotIn("python3 check.py", json.dumps(current))

    def test_invalid_parent_id_finishes_as_refused_without_running(self):
        with patch.object(agent_runners, "cli_version") as version:
            result = factory.run_factory("Plan a marker", self.repo, plan_only=True, parent_run_id="../../run")
        version.assert_not_called()
        self.assertEqual(result["outcome"], "refused")
        current = self.live_record()
        self.assertEqual(current["phase"], "finished")
        self.assertNotIn("parentRunId", current)
        self.assertNotIn("../../run", json.dumps(current))
