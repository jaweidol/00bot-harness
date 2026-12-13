"""Resume local delivery through the CLI without repeating factory work."""

from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_runners
import autopilot_state as state
import factory_delivery
import harness
from test_autopilot import AutopilotTestBase, git
from test_factory import APPROVED, plan, turn


class EvolutionRecoveryTests(AutopilotTestBase):
    def setUp(self):
        super().setUp()
        self.project = state.project_dir(self.repo)
        self.initial = git(self.repo, "rev-parse", "HEAD")

        def build(worktree, **kwargs):
            (worktree / "fixed.txt").write_text("ok\n")
            return turn()

        observer = patch.object(agent_runners, "run_observer", side_effect=[turn(plan("write")), turn(APPROVED)])
        self.observer = observer.start()
        self.addCleanup(observer.stop)
        builder = patch.object(agent_runners, "run_round", side_effect=build)
        self.builder = builder.start()
        self.addCleanup(builder.stop)

    def cli(self, *, run_id=None, branch="main", health="python3 check.py", success=True):
        command = (["deliver", "--run-id", run_id] if run_id else
                   ["evolve", "--runner", "claude", "--verify", "python3 check.py"])
        command.extend(["--workspace", str(self.repo), "--merge-branch", branch,
                        "--deploy-local", "--release-local", "--health", health])
        output = io.StringIO()
        with redirect_stdout(output):
            code = harness.main(command)
        report = json.loads(output.getvalue())
        self.assertEqual(code == 0, success, report)
        return report

    def assert_delivered_once(self, first, resumed):
        self.assertEqual(resumed["outcome"], "delivered", resumed)
        self.assertEqual(resumed["runId"], first["runId"])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), first["candidateCommit"])
        self.assertEqual(self.observer.call_count, 2)
        self.builder.assert_called_once()
        active = json.loads((self.project / "deployments" / "active.json").read_text())
        self.assertEqual(active["candidateCommit"], first["candidateCommit"])
        self.assertTrue(active["health"][0]["passed"])
        self.assertTrue((self.project / "releases" / f"{first['candidateCommit']}.tar").is_file())

    def test_next_cycle_recovers_before_first_delivery_side_effect(self):
        with patch.object(factory_delivery, "deliver", side_effect=RuntimeError("temporary interruption")) as attempt:
            failed = self.cli(success=False)
        attempt.assert_called_once()
        self.assertEqual(failed["outcome"], "failed")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.initial)
        self.assertFalse((self.project / "runs" / failed["runId"] / "delivery.json").exists())
        self.assert_delivered_once(failed, self.cli())

    def test_wrong_branch_after_success_cannot_block_the_original_target(self):
        first = self.cli()
        self.cli(run_id=first["runId"], branch="other", success=False)
        self.assert_delivered_once(first, self.cli(run_id=first["runId"]))

    def test_explicit_retry_can_replace_failing_health_command(self):
        failed = self.cli(health="python3 -c 'exit(1)'", success=False)
        self.assertEqual(failed["outcome"], "failed")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), failed["candidateCommit"])
        self.assertFalse((self.project / "deployments" / "active.json").exists())
        self.assertFalse((self.project / "releases").exists())
        self.assert_delivered_once(failed, self.cli(run_id=failed["runId"]))


if __name__ == "__main__":
    unittest.main()
