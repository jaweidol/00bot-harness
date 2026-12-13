"""Exercise local factory delivery against real disposable Git repositories."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import sys
import tarfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_runners
import autopilot
import autopilot_state as state
import factory
import factory_delivery
from test_autopilot import AutopilotTestBase, git
from test_factory import APPROVED, plan, turn


class LocalDeliveryTests(AutopilotTestBase):
    def setUp(self):
        super().setUp()
        self.project = state.project_dir(self.repo)
        self.pointer = self.project / "deployments" / "active.json"
        self.create_candidate("first")

    def create_candidate(self, text, linked=False):
        def edit(worktree, **kwargs):
            (worktree / "fixed.txt").write_text(text)
            if linked:
                (worktree / "escape").symlink_to("../../outside")
            return turn()

        replies = [turn(plan("write")), turn(APPROVED)]
        with patch.object(agent_runners, "run_observer", side_effect=replies), \
                patch.object(agent_runners, "run_round", side_effect=edit):
            result = factory.run_factory("Write marker", self.repo, verify=["python3 check.py"])
        self.assertEqual(result["outcome"], "converged", result)
        self.run_id = result["runId"]
        self.base = result["base"]["commit"]
        self.commit = result["candidateCommit"]
        self.journal = self.project / "runs" / self.run_id / "run.json"
        self.receipt = self.journal.with_name("delivery.json")

    def deliver(self, branch="main", **options):
        return factory_delivery.deliver(self.repo, self.run_id, branch=branch, **options)

    def test_full_delivery_preserves_source_and_reuses_healthy_version(self):
        journal = self.journal.read_bytes()
        options = dict(deploy=True, health=["python3 check.py"], release=True)
        with patch.object(autopilot, "run_step", wraps=autopilot.run_step) as check:
            result = self.deliver(**options)
            self.assertEqual(self.deliver(**options), result)
            self.assertEqual(check.call_count, 1)
        self.assertTrue(result["merged"] and result["deployed"] and result["released"])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.commit)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(self.journal.read_bytes(), journal)
        self.assertEqual(json.loads(self.receipt.read_text()), result)
        self.assertNotIn("python3", self.receipt.read_text())
        self.assertNotIn(str(self.home), self.receipt.read_text())
        active = json.loads(self.pointer.read_text())
        self.assertEqual(active, result["deployment"])
        self.assertEqual(active["candidateCommit"], self.commit)
        self.assertEqual((self.home / active["path"] / "fixed.txt").read_text(), "first")
        self.assertTrue(active["health"][0]["passed"])
        release = result["release"]
        archive = self.home / release["archive"]
        self.assertEqual(json.loads(archive.with_suffix(".json").read_text()), release)
        self.assertEqual(release["version"], self.commit)
        self.assertEqual(release["sha256"], hashlib.sha256(archive.read_bytes()).hexdigest())
        with tarfile.open(archive) as bundle:
            self.assertEqual(bundle.extractfile("fixed.txt").read(), b"first")
            self.assertNotIn(".git", bundle.getnames())

    def test_failed_health_preserves_previous_version_and_resume_skips_merge(self):
        first = self.deliver(deploy=True)
        self.assertFalse(first["released"])
        previous = self.pointer.read_bytes()
        self.create_candidate("second")
        with self.assertRaisesRegex(RuntimeError, "health check"):
            self.deliver(deploy=True, health=["python3 -c 'exit(1)'"], release=True)
        self.assertEqual(self.pointer.read_bytes(), previous)
        self.assertFalse((self.project / "releases").exists())
        partial = json.loads(self.receipt.read_text())
        self.assertTrue(partial["merged"])
        self.assertFalse(partial["deployed"] or partial["released"])
        with patch.object(state, "git", wraps=state.git) as commands:
            delivered = self.deliver(deploy=True, health=["python3 check.py"], release=True)
            self.assertFalse(any("merge" in call.args[1] for call in commands.call_args_list))
        self.assertEqual(delivered["mergedAt"], partial["mergedAt"])
        self.assertEqual((self.home / delivered["deployment"]["path"] / "fixed.txt").read_text(), "second")
        self.assertEqual((self.home / first["deployment"]["path"] / "fixed.txt").read_text(), "first")

    def test_failed_release_marker_resumes_from_intact_archive(self):
        marker = self.project / "releases" / f"{self.commit}.json"
        save = state.write_json_atomic

        def interrupt(path, data):
            if path == marker:
                raise OSError("interrupted")
            save(path, data)

        with patch.object(state, "write_json_atomic", side_effect=interrupt), self.assertRaises(RuntimeError):
            self.deliver(release=True)
        self.assertFalse(marker.exists())
        self.assertTrue(marker.with_suffix(".tar").exists())
        result = self.deliver(release=True)
        self.assertTrue(result["released"])
        self.assertFalse(result["deployed"])
        self.assertFalse(self.pointer.exists())
        marker.with_suffix(".tar").write_bytes(b"changed")
        with self.assertRaisesRegex(RuntimeError, "integrity"):
            self.deliver(release=True)

    def test_resume_between_fast_forward_and_receipt_write(self):
        save = state.write_json_atomic

        def interrupt(path, data):
            if path == self.receipt and data["merged"]:
                raise OSError("interrupted")
            save(path, data)

        with patch.object(state, "write_json_atomic", side_effect=interrupt), self.assertRaises(RuntimeError):
            self.deliver()
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.commit)
        self.assertFalse(json.loads(self.receipt.read_text())["merged"])
        self.assertTrue(self.deliver()["merged"])
        state.write_json_atomic(self.receipt, {"runId": self.run_id})
        with self.assertRaisesRegex(ValueError, "receipt"):
            self.deliver()

    def test_dirty_files_branch_and_drift_prevent_delivery(self):
        with self.assertRaisesRegex(RuntimeError, "branch"):
            self.deliver(branch="other")
        path = self.repo / ".00bot" / "queue" / "task.json"
        path.parent.mkdir(parents=True)
        path.write_text("user data")
        git(self.repo, "config", "status.showUntrackedFiles", "no")
        with self.assertRaisesRegex(RuntimeError, "untracked .00bot/queue"):
            self.deliver()
        git(self.repo, "add", ".00bot/queue/task.json")
        with self.assertRaisesRegex(RuntimeError, "clean"):
            self.deliver()
        git(self.repo, "commit", "-m", "another change")
        before = self.snapshot()
        with self.assertRaisesRegex(RuntimeError, "moved"):
            self.deliver()
        self.assertEqual(before, self.snapshot())
        self.assertFalse(self.receipt.exists())
        self.assertEqual(path.read_text(), "user data")

    def test_ignored_user_file_cannot_be_overwritten(self):
        (self.repo / ".git" / "info" / "exclude").write_text("fixed.txt\n")
        marker = self.repo / "fixed.txt"
        marker.write_text("private")
        with self.assertRaises(RuntimeError):
            self.deliver()
        self.assertEqual(marker.read_text(), "private")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base)

    def test_rechecks_the_actual_factory_journal_and_candidate_branch(self):
        original = json.loads(self.journal.read_text())
        for change in (
            lambda run: run.update(workflow="autopilot"),
            lambda run: run.update(outcome="failed"),
            lambda run: run["iterations"][0].update(base=self.commit),
            lambda run: run["iterations"][-1]["review"].update(findings=["Incomplete"]),
            lambda run: run["iterations"][-1].update(checks=[]),
            lambda run: run["iterations"][-1]["checks"][0].update(exitCode=1),
            lambda run: run["iterations"][-1]["batches"][-1].update(head=self.base),
            lambda run: run["calls"].pop(),
        ):
            with self.subTest(change=change):
                record = json.loads(json.dumps(original))
                change(record)
                state.write_json_atomic(self.journal, record)
                with self.assertRaises(ValueError):
                    self.deliver()
        state.write_json_atomic(self.journal, original)
        git(self.repo, "branch", "-f", f"00bot/{self.run_id}", self.base)
        with self.assertRaisesRegex(RuntimeError, "candidate branch"):
            self.deliver()
        self.assertFalse(self.receipt.exists())
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base)

    def test_invalid_options_stop_lock_and_nested_invocation(self):
        for options in ({"branch": ""}, {"health": ["python3 check.py"]},
                        {"deploy": True, "health": ["python3 check.py && exit 0"]}, {"timeout": 0}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.deliver(**options)
        with patch.dict(os.environ, {"GIT_DIR": ".git"}), self.assertRaises(RuntimeError):
            self.deliver()
        with state.project_lock(self.repo, "another", 60):
            with self.assertRaises(state.LockHeld):
                self.deliver()
            (self.home / "STOP").touch()
            with self.assertRaisesRegex(RuntimeError, "stopped"):
                self.deliver(_lock_held=True)
            (self.home / "STOP").unlink()
            self.assertFalse(self.receipt.exists())
            result = self.deliver(_lock_held=True)
        self.assertTrue(result["merged"])
        self.assertFalse(result["deployed"] or result["released"])
        self.assertFalse((self.project / "deployments").exists())

    def test_health_cannot_publish_changed_files_or_follow_linked_state(self):
        command = shlex.join(["python3", "-c", "open('fixed.txt', 'w').write('changed')"])
        with self.assertRaisesRegex(RuntimeError, "changed the candidate"):
            self.deliver(deploy=True, health=[command])
        self.assertFalse(self.pointer.exists())
        self.pointer.parent.symlink_to(self.tmp, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Linked"):
            self.deliver(deploy=True)
        self.assertFalse((self.tmp / "active.json").exists())

    def test_linked_archive_entry_never_reaches_the_active_version_or_release(self):
        self.deliver(deploy=True)
        previous = self.pointer.read_bytes()
        self.create_candidate("linked", linked=True)
        with self.assertRaisesRegex(ValueError, "regular files"):
            self.deliver(deploy=True, release=True)
        self.assertEqual(self.pointer.read_bytes(), previous)
        self.assertFalse((self.project / "releases").exists())


if __name__ == "__main__":
    unittest.main()
