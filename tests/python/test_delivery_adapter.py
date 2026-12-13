"""Run the delivery protocol offline against a disposable Git project and executable."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_runners
import autopilot_state as state
import delivery_adapter
import factory
import factory_delivery
from test_autopilot import AutopilotTestBase, git
from test_factory import APPROVED, plan, turn

STUB = """#!/usr/bin/env python3
import hashlib, json, os, sys, time
from pathlib import Path

args = sys.argv[1:]
stage, target, artifact, digest, run = args[::2]
with Path(os.environ["STUB_STATE"]).open("a") as log:
    log.write(json.dumps(args) + "\\n")
assert hashlib.sha256(Path(artifact).read_bytes()).hexdigest() == digest
reply = dict(ok=True, stage=stage, target=target, runId=run, sha256=digest,
             anchor=stage + "-42", private="not-for-storage")
mode = os.environ["STUB_MODE"]
if mode == "fail-" + stage:
    sys.exit(1)
if mode == "timeout-" + stage:
    time.sleep(5)
if mode == "invalid-" + stage:
    reply["target"] = "another"
if mode == "tamper-" + stage:
    Path(artifact).write_text("changed")
print(json.dumps(reply))
"""


class PromotionTests(AutopilotTestBase):
    def setUp(self):
        super().setUp()
        self.adapter = self.bin / "test-delivery"
        self.adapter.write_text(STUB)
        self.adapter.chmod(0o755)
        self.log = self.tmp / "adapter.jsonl"
        os.environ["STUB_STATE"] = str(self.log)

        def edit(worktree, **kwargs):
            (worktree / "fixed.txt").write_text("done")
            return turn()

        replies = [turn(plan("write")), turn(APPROVED)]
        with patch.object(agent_runners, "run_observer", side_effect=replies), \
                patch.object(agent_runners, "run_round", side_effect=edit):
            run = factory.run_factory("Write marker", self.repo, verify=["python3 check.py"])
        self.run_id = run["runId"]
        self.path = state.project_dir(self.repo) / "runs" / self.run_id / "promotion.json"
        result = factory_delivery.deliver(self.repo, self.run_id, branch="main", deploy=True,
                                          release=True, health=["python3 check.py"])
        self.archive = self.home / result["release"]["archive"]
        self.digest = result["release"]["sha256"]
        self.deployment = self.home / result["deployment"]["path"]

    def promote(self, target="fixture", timeout=5):
        with state.project_lock(self.repo, self.run_id, 60):
            return delivery_adapter.promote(self.repo, self.run_id, adapter=self.adapter.name,
                                            target=target, timeout=timeout)

    def assert_stages(self, *stages):
        expected = [[stage, "--target", "fixture", "--artifact", str(self.archive.resolve()),
                     "--sha256", self.digest, "--run", self.run_id] for stage in stages]
        self.assertEqual([json.loads(line) for line in self.log.read_text().splitlines()], expected)

    def test_success_pins_identity_and_does_not_repeat(self):
        result = self.promote()
        self.assertEqual(result, self.promote())
        self.assertEqual(result["status"], "published")
        self.assertEqual(result["receipts"]["publish"]["anchor"], "publish-42")
        self.assertEqual(json.loads(self.path.read_text()), result)
        self.assertNotIn("not-for-storage", self.path.read_text())
        self.assertNotIn(str(self.tmp), self.path.read_text())
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.promote(target="another")
        result["receipts"]["publish"]["ok"] = 1
        state.write_json_atomic(self.path, result)
        with self.assertRaisesRegex(ValueError, "receipt"):
            self.promote()
        self.assert_stages("deploy", "health", "publish")

    def test_health_failure_rolls_back_once_and_never_publishes(self):
        os.environ["STUB_MODE"] = "invalid-health"
        for attempt in range(2):
            with self.subTest(attempt=attempt), self.assertRaisesRegex(RuntimeError, "Rollback confirmed"):
                self.promote()
        self.assert_stages("deploy", "health", "rollback")
        record = json.loads(self.path.read_text())
        self.assertEqual(record["status"], "rolled_back")
        self.assertEqual(set(record["receipts"]), {"deploy", "rollback"})

    def test_timeout_requires_matching_out_of_band_receipt(self):
        os.environ["STUB_MODE"] = "timeout-deploy"
        with self.assertRaisesRegex(RuntimeError, "timeout"):
            self.promote(timeout=0.5)
        self.assertEqual(json.loads(self.path.read_text())["pending"], "deploy")
        os.environ["STUB_MODE"] = "ok"
        with self.assertRaisesRegex(RuntimeError, "deploy.receipt.json"):
            self.promote()
        receipt = self.path.with_name("deploy.receipt.json")
        data = dict(ok=True, stage="deploy", target="fixture", runId=self.run_id, sha256="x", anchor="deploy-1")
        state.write_json_atomic(receipt, data)
        with self.assertRaisesRegex(ValueError, "receipt"):
            self.promote()
        state.write_json_atomic(receipt, {**data, "sha256": self.digest})
        self.assertEqual(self.promote()["status"], "published")
        self.assert_stages("deploy", "health", "publish")

    def test_unconfirmed_publish_and_retries_do_not_report_success(self):
        os.environ["STUB_MODE"] = "fail-publish"
        for attempt in range(2):
            with self.subTest(attempt=attempt), self.assertRaisesRegex(RuntimeError, "Unconfirmed publish"):
                self.promote()
        record = json.loads(self.path.read_text())
        self.assertEqual(record["pending"], "publish")
        self.assertNotIn("publish", record["receipts"])
        self.assert_stages("deploy", "health", "publish")

    def test_interrupted_health_receipt_rolls_back_when_resumed(self):
        save = state.write_json_atomic

        def interrupted(path, data):
            if path == self.path and data.get("status") == "healthy":
                raise OSError("interrupted")
            save(path, data)

        with patch.object(state, "write_json_atomic", side_effect=interrupted), self.assertRaises(OSError):
            self.promote()
        self.assertEqual(json.loads(self.path.read_text())["pending"], "health")
        with self.assertRaisesRegex(RuntimeError, "Rollback confirmed"):
            self.promote()
        self.assert_stages("deploy", "health", "rollback")

    def test_stale_manual_receipt_prevents_dispatch(self):
        state.write_json_atomic(self.path.with_name("publish.receipt.json"), {})
        with self.assertRaisesRegex(ValueError, "Unexpected receipt"):
            self.promote()
        self.assertFalse(self.log.exists())

    def test_only_external_executable_names_and_explicit_target_under_lock(self):
        (self.repo / "project-tool").write_text(STUB)
        (self.repo / "project-tool").chmod(0o755)
        (self.bin / "linked-tool").symlink_to(self.repo / "project-tool")
        os.environ["PATH"] = str(self.repo) + os.pathsep + os.environ["PATH"]
        for name in ("", "project-tool", "linked-tool", str(self.adapter), "command --flag", "../command"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                delivery_adapter.validate_options(self.repo, adapter=name, target="fixture")
        for target in ("", "--flag", "https://shop.invalid", "bad target"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.promote(target=target)
        with self.assertRaisesRegex(RuntimeError, "project lock"):
            delivery_adapter.promote(self.repo, self.run_id, adapter=self.adapter.name, target="fixture")
        self.assertFalse(self.log.exists())

    def test_stale_or_altered_delivery_stops_before_first_dispatch(self):
        delivery = self.path.with_name("delivery.json")
        original = json.loads(delivery.read_text())
        state.write_json_atomic(delivery, {**original, "released": False})
        with self.assertRaisesRegex(ValueError, "complete"):
            self.promote()
        state.write_json_atomic(delivery, original)
        (self.deployment / "fixed.txt").write_text("changed")
        with self.assertRaisesRegex(ValueError, "differs"):
            self.promote()
        (self.deployment / "fixed.txt").write_text("done")
        git(self.repo, "commit", "--allow-empty", "-m", "later")
        with self.assertRaisesRegex(RuntimeError, "moved"):
            self.promote()
        self.assertFalse(self.log.exists())

    def test_archive_rechecked_before_publish(self):
        os.environ["STUB_MODE"] = "tamper-health"
        with self.assertRaisesRegex(ValueError, "integrity"):
            self.promote()
        self.assert_stages("deploy", "health")


if __name__ == "__main__":
    unittest.main()
