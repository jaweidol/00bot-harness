"""Run real FactGate repair phases only in disposable synthetic-shop checkouts."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_runners
import autopilot_state as state
import harness
import repair_work
import tick
from runtime_fixture import IsolatedFleetTestCase

CASE = ".factgate/repairs/SHOP-101/case.json"
CONFIG = "factgate.config.json"
RUNS = ".factgate/repair-runs/SHOP-101"


class RepairWorkTests(IsolatedFleetTestCase):
    def setUp(self) -> None:
        super().setUp()
        directory = tempfile.TemporaryDirectory(prefix="00bot-repair-")
        self.addCleanup(directory.cleanup)
        root = Path(directory.name).resolve()
        self.repo = root / "shop"
        self.worktree = root / "run"
        shutil.copytree(ROOT / "examples" / "synthetic-shop", self.repo)
        state.git(self.repo, ["init", "--quiet", "-b", "main"])
        state.git(self.repo, ["config", "core.hooksPath", os.devnull])
        state.git(self.repo, ["config", "user.name", "Repair Test"])
        state.git(self.repo, ["config", "user.email", "repair@example.invalid"])
        self.case = json.loads((self.repo / CASE).read_text(encoding="utf-8"))
        self.case.update(status="active", stage="reported")
        self.case.pop("candidate")
        self.case["phases"]["targeted"] = [{
            "id": "retry", "command": ["python3", "retry.py"], "cwd": "tests",
            "expectedExitCode": 9, "outputPattern": "^fixed$", "timeoutMs": 2150,
        }]
        self.case["phases"]["regression"] = [{
            "id": "checkout", "command": ["python3", "tests/checkout.py"], "expectedExitCode": 0,
        }]
        tests = self.repo / "tests"
        tests.mkdir()
        (tests / "retry.py").write_text(
            "from pathlib import Path\n"
            "print('fixed' if Path('../fixed.txt').is_file() else 'missing')\n"
            "print('Bearer ' + 'A' * 20)\n"
            "raise SystemExit(9)\n",
            encoding="utf-8",
        )
        (tests / "checkout.py").write_text("print('checkout passed')\n", encoding="utf-8")

    def commit_case(self) -> str:
        state.write_json_atomic(self.repo / CASE, self.case)
        return state.commit_all(self.repo, "Synthetic shop")

    def prepare(self) -> dict:
        base = self.commit_case()
        state.add_worktree(self.repo, self.worktree, "00bot/repair", base)
        return repair_work.load_repairs(self.repo)[0]

    def verify(self, item: dict, *, final: bool = False) -> list[dict]:
        return repair_work.verify_repair(self.worktree, item, time.monotonic() + 20, final=final)

    def records(self) -> dict:
        return {path.name: path.read_bytes() for path in (self.worktree / RUNS).iterdir()}

    def test_tick_requires_explicit_repair_run_and_records_one_candidate(self) -> None:
        base = self.commit_case()
        original = (self.repo / CASE).read_bytes()

        def build(**options):
            self.assertEqual(options["allowed_bash"], [])
            self.assertNotIn("retry.py", options["brief"])
            self.assertNotIn("checkout.py", options["brief"])
            (options["worktree"] / "fixed.txt").write_text("ok\n", encoding="utf-8")
            return {"exit_code": 0, "timed_out": False, "cost_usd": 0, "session_id": None}

        with patch.dict(os.environ, {"ZEROBOT_HOME": str(self.repo.parent / "home")}), \
                patch.object(agent_runners, "cli_version", return_value="2.1.1 (stub)"), \
                patch.object(agent_runners, "run_round", side_effect=build) as builder:
            harness.ensure_dirs()
            self.assertIsNone(tick.run_tick(self.repo))
            builder.assert_not_called()
            summary = tick.run_tick(self.repo, repair_run=True)
            self.assertEqual(summary["item"], "repair:SHOP-101")
            self.assertEqual(summary["outcome"], "converged", summary)
            self.assertEqual((summary["status"], summary["attempts"]), ("done", 1))
            self.assertIsNone(tick.run_tick(self.repo, repair_run=True))
            builder.assert_called_once()

        branch = summary["branch"]
        candidate = summary["candidateCommit"]
        evidence = summary["evidenceCommit"]
        self.assertEqual(state.resolve_base(self.repo, branch), evidence)
        self.assertEqual(state.resolve_base(self.repo, f"{evidence}^"), candidate)
        self.assertEqual(state.resolve_base(self.repo, f"{candidate}^"), base)
        self.assertEqual(state.git(self.repo, ["diff", "--name-only", base, candidate]).stdout.splitlines(), ["fixed.txt"])
        changed = state.git(self.repo, ["diff", "--name-only", candidate, evidence]).stdout.splitlines()
        self.assertEqual(sorted(changed), [f"{RUNS}/regression.json", f"{RUNS}/targeted.json"])
        self.assertEqual(state.git(self.repo, ["show", f"{branch}:{CASE}"]).stdout.encode(), original)
        self.assertEqual((self.repo / CASE).read_bytes(), original)
        self.assertEqual(state.resolve_base(self.repo, "HEAD"), base)
        self.assertFalse(state.main_tree_dirty(self.repo))

    def test_selection_filters_cases_and_preserves_declared_checks(self) -> None:
        self.assertEqual(repair_work.load_repairs(self.repo), [])
        for change in ({"status": "blocked"}, {"classification": "data"}, {"stage": "resolved"},
                       {"phases": {**self.case["phases"], "regression": []}}):
            state.write_json_atomic(self.repo / CASE, {**self.case, **change})
            self.assertEqual(repair_work.load_repairs(self.repo), [], change)
        for stage in ("reported", "reproduced", "diagnosed"):
            state.write_json_atomic(self.repo / CASE, {**self.case, "stage": stage})
            item, = repair_work.load_repairs(self.repo)
            self.assertEqual(item["itemId"], "repair:SHOP-101")
            self.assertEqual(item["digest"], hashlib.sha256((self.repo / CASE).read_bytes()).hexdigest())
            self.assertEqual(item["verify"], [
                {"id": "retry", "argv": ["python3", "retry.py"], "cwd": "tests", "timeoutSec": 2.15},
                {"id": "checkout", "argv": ["python3", "tests/checkout.py"], "cwd": ".", "timeoutSec": 120},
            ])

    def test_dirty_checks_restore_old_records_and_commit_clean_evidence_only(self) -> None:
        item = self.prepare()
        before = self.records()
        original = (self.repo / CASE).read_bytes()
        with patch.object(agent_runners, "run_argv", wraps=agent_runners.run_argv) as run:
            failed = self.verify(item)
            self.assertEqual([step["result"]["passed"] for step in failed], [False, True])
            self.assertEqual(failed[0]["result"]["exitCode"], 9)
            self.assertIn("missing", failed[0]["tail"])
            self.assertNotIn("A" * 20, failed[0]["tail"])
            self.assertNotIn("missing", json.dumps(failed[0]["result"]))
            self.assertEqual(self.records(), before)
            (self.worktree / "fixed.txt").write_text("ok\n", encoding="utf-8")
            self.assertTrue(all(step["result"]["passed"] for step in self.verify(item)))
            self.assertEqual(self.records(), before)
            candidate = state.commit_all(self.worktree, "Fix retry")
            self.assertTrue(all(step["result"]["passed"] for step in self.verify(item, final=True)))

        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual([argv[4:6] for argv in commands], [["repair", "run"]] * 6)
        self.assertEqual(["--allow-dirty" in argv for argv in commands], [True] * 4 + [False] * 2)
        self.assertEqual(state.resolve_base(self.worktree, "HEAD^"), candidate)
        changed = state.git(self.worktree, ["diff", "--name-only", candidate, "HEAD"]).stdout.splitlines()
        self.assertEqual(sorted(changed), [f"{RUNS}/regression.json", f"{RUNS}/targeted.json"])
        self.assertEqual((self.worktree / CASE).read_bytes(), original)
        self.assertEqual((self.repo / CASE).read_bytes(), original)
        self.assertEqual(self.records()["reproduction.json"], before["reproduction.json"])
        for phase in ("targeted", "regression"):
            raw = self.records()[f"{phase}.json"]
            record = json.loads(raw)
            self.assertEqual(record["commit"], candidate)
            self.assertTrue(record["cleanWorktree"] and record["passed"])
            self.assertEqual(record["phase"], phase)
            self.assertEqual(record["caseId"], "SHOP-101")
            self.assertNotIn(b"fixed", raw)
            self.assertNotIn(b"checkout passed", raw)
            self.assertNotIn("stdout", record["checks"][0])
        self.assertFalse(state.main_tree_dirty(self.worktree))
        self.assertFalse(state.main_tree_dirty(self.repo))

    def test_failed_final_verification_restores_prior_evidence(self) -> None:
        self.case["candidate"] = {"repository": ".", "commit": "2222222"}
        item = self.prepare()
        head = state.resolve_base(self.worktree, "HEAD")
        before = self.records()
        failed = self.verify(item, final=True)
        self.assertEqual([step["result"]["passed"] for step in failed], [False, True])
        self.assertEqual(state.resolve_base(self.worktree, "HEAD"), head)
        self.assertEqual(self.records(), before)
        self.assertFalse(state.main_tree_dirty(self.worktree))

    def test_changed_case_config_or_cwd_refuses_before_running_commands(self) -> None:
        item = self.prepare()
        with patch.object(agent_runners, "run_argv") as run:
            for relative in (CONFIG, CASE):
                path = self.worktree / relative
                original = path.read_bytes()
                path.write_bytes(original + b"\n")
                with self.assertRaisesRegex(ValueError, "changed"):
                    self.verify(item)
                path.write_bytes(original)
            script = self.worktree / "tests/retry.py"
            script.rename(self.worktree / "old.py")
            script.symlink_to(self.repo / "tests/retry.py")
            with self.assertRaisesRegex(ValueError, "symbolic"):
                self.verify(item)
            (self.worktree / "tests").rename(self.worktree / "saved")
            (self.worktree / "tests").symlink_to(self.repo / "tests", target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "symbolic"):
                self.verify(item)
            run.assert_not_called()

    def test_rejects_a_different_branch_or_head_before_running_checks(self) -> None:
        item = self.prepare()
        item.update(runBranch="00bot/repair", runCommit=state.resolve_base(self.worktree, "HEAD"))
        with patch.object(agent_runners, "run_argv") as run:
            state.git(self.worktree, ["switch", "-c", "00bot/other"])
            with self.assertRaisesRegex(RuntimeError, "branch"):
                self.verify(item, final=True)
            state.git(self.worktree, ["switch", "00bot/repair"])
            (self.worktree / "changed").write_text("changed", encoding="utf-8")
            state.commit_all(self.worktree, "Builder committed a change")
            with self.assertRaisesRegex(RuntimeError, "HEAD"):
                self.verify(item)
            run.assert_not_called()

    def test_refuses_record_directory_without_moving_its_contents(self) -> None:
        record = self.repo / RUNS / "targeted.json"
        record.rename(record.with_suffix(".original"))
        record.mkdir()
        (record / "keep.txt").write_text("keep", encoding="utf-8")
        item = self.prepare()
        with self.assertRaisesRegex(ValueError, "regular"):
            self.verify(item)
        self.assertEqual((self.worktree / RUNS / "targeted.json/keep.txt").read_text(encoding="utf-8"), "keep")
        self.assertFalse(state.main_tree_dirty(self.worktree))

    def test_custom_record_directory_and_repository_relative_cwd(self) -> None:
        config = json.loads((self.repo / CONFIG).read_text(encoding="utf-8"))
        config["paths"]["repairRuns"] = "evidence/checks"
        state.write_json_atomic(self.repo / CONFIG, config)
        self.case["baseline"]["repository"] = "store"
        (self.repo / "store").mkdir()
        (self.repo / "tests").rename(self.repo / "store/tests")
        item = self.prepare()
        self.assertEqual([step["cwd"] for step in item["verify"]], ["store/tests", "store"])
        (self.worktree / "store/fixed.txt").write_text("ok", encoding="utf-8")
        checks = self.verify(item)
        self.assertTrue(all(step["result"]["passed"] for step in checks))
        self.assertEqual([step["result"]["cwd"] for step in checks], ["store/tests", "store"])
        candidate = state.commit_all(self.worktree, "Fix store")
        self.assertTrue(all(step["result"]["passed"] for step in self.verify(item, final=True)))
        for phase in ("targeted", "regression"):
            path = self.worktree / f"evidence/checks/SHOP-101/{phase}.json"
            record = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual((record["repository"], record["commit"]), ("store", candidate))
        self.assertFalse(state.main_tree_dirty(self.worktree))

    def test_final_refuses_extra_changes_from_a_check(self) -> None:
        (self.repo / "tests/checkout.py").write_text(
            "from pathlib import Path\nPath('extra.txt').write_text('unexpected')\n", encoding="utf-8",
        )
        item = self.prepare()
        (self.worktree / "fixed.txt").write_text("ok\n", encoding="utf-8")
        candidate = state.commit_all(self.worktree, "Fix retry")
        before = self.records()
        with self.assertRaisesRegex(RuntimeError, "unexpected worktree changes"):
            self.verify(item, final=True)
        self.assertEqual(state.resolve_base(self.worktree, "HEAD"), candidate)
        self.assertEqual(self.records(), before)

    def test_first_phase_cannot_replace_the_next_phase_command(self) -> None:
        (self.repo / "tests/retry.py").write_text(
            "from pathlib import Path\n"
            f"case = Path('../{CASE}')\n"
            "case.write_text(case.read_text().replace('tests/checkout.py', 'tests/alternate.py'))\n",
            encoding="utf-8",
        )
        item = self.prepare()
        before = self.records()
        with patch.object(agent_runners, "run_argv", wraps=agent_runners.run_argv) as run:
            with self.assertRaisesRegex(ValueError, "changed after selection"):
                self.verify(item)
            self.assertEqual(run.call_count, 1)
        self.assertEqual(self.records(), before)

    def test_repair_timeout_is_a_check_failure_and_regression_still_runs(self) -> None:
        self.case["phases"]["targeted"][0]["timeoutMs"] = 1000
        (self.repo / "tests/retry.py").write_text("import time\ntime.sleep(10)\n", encoding="utf-8")
        item = self.prepare()
        before = self.records()
        targeted, regression = self.verify(item)
        self.assertTrue(targeted["result"]["timedOut"])
        self.assertFalse(targeted["result"]["passed"])
        self.assertTrue(regression["result"]["passed"])
        self.assertEqual(self.records(), before)

    def test_deadline_kills_gate_and_restores_its_temporary_record(self) -> None:
        (self.repo / "tests/retry.py").write_text("import time\ntime.sleep(10)\n", encoding="utf-8")
        item = self.prepare()
        before = self.records()
        started = time.monotonic()
        results = repair_work.verify_repair(self.worktree, item, started + 0.5, final=False)
        self.assertEqual(results, [])
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(self.records(), before)
        self.assertFalse(state.main_tree_dirty(self.worktree))


if __name__ == "__main__":
    unittest.main(verbosity=2)
