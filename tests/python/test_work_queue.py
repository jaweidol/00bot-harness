"""Queue validation and per-project work selection for continuous autopilot."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))

import autopilot_state as state
import work_queue


class WorkQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="00bot-queue-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.workspace = self.root / "project"
        subprocess.run(["git", "init", "--quiet", str(self.workspace)], check=True)
        self.queue = self.workspace / ".00bot" / "queue"
        environment = patch.dict(os.environ, {"ZEROBOT_HOME": str(self.root / "state")})
        environment.start()
        self.addCleanup(environment.stop)

    def write_item(self, name: str = "login", **overrides) -> Path:
        self.queue.mkdir(parents=True, exist_ok=True)
        path = self.queue / f"{name}.json"
        data = {
            "schemaVersion": 1,
            "id": name,
            "goal": "Accept plus signs in email addresses",
            "verify": [{"id": "unit", "argv": ["pnpm", "test"]}],
            **overrides,
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_queue_defaults_and_order_by_priority_then_id(self) -> None:
        self.assertEqual(work_queue.load_queue(self.workspace), [])
        self.assertFalse(self.queue.exists())
        path = self.write_item()
        original = path.read_bytes()
        self.write_item("earlier", priority=-2)
        self.write_item("disabled", priority=100, enabled=False)
        self.write_item("first", id="b", priority=5)
        step = {"id": "check", "argv": ["./check", "a|b;c"], "cwd": "app", "timeoutSec": 0.5}
        self.write_item("second", id="a", priority=5, verify=[step])
        (self.queue / "notes.txt").write_text("unrelated", encoding="utf-8")
        items = work_queue.load_queue(self.workspace)
        self.assertEqual([item["id"] for item in items], ["a", "b", "login", "earlier"])
        self.assertEqual(items[0]["verify"], [step])
        item = items[2]
        self.assertEqual(item["itemId"], "queue:login")
        self.assertEqual(item["digest"], hashlib.sha256(original).hexdigest())
        self.assertEqual(item["priority"], 0)
        self.assertEqual(item["verify"], [{"id": "unit", "argv": ["pnpm", "test"], "timeoutSec": 300, "cwd": "."}])
        self.assertEqual(path.read_bytes(), original)

    def test_invalid_fields_include_file_and_field(self) -> None:
        for field, invalid in {
            "schemaVersion": [True, 2, "1"],
            "goal": [" ", 1, None, "bad\x00goal"],
            "id": ["", "../task", "name with spaces", 2],
            "enabled": [1, "true"],
            "priority": [False, "10", float("nan"), float("inf")],
            "verify": [None, [], "pnpm test", ["pnpm test"]],
            "unknown": [True],
        }.items():
            for value in invalid:
                with self.subTest(field=field, value=value):
                    self.write_item(**{field: value})
                    with self.assertRaisesRegex(ValueError, rf"login\.json\.{field}"):
                        work_queue.load_queue(self.workspace)
        for field, invalid in {
            "id": ["", "a b", 2],
            "argv": ["pnpm test", [], [""], [1], ["pnpm", None], ["pnpm", "&&", "other"],
                     ["../outside"], ["/bin/tool"], ["C:\\outside.exe"], ["./../tool"]],
            "timeoutSec": [False, 0, -1, "5", 1801, float("inf")],
            "cwd": [None, 4, "", "/outside", "../outside", "sub/../../outside", "..\\outside", "C:/outside"],
            "shell": [True],
        }.items():
            for value in invalid:
                with self.subTest(field=field, value=value):
                    self.write_item(verify=[{"id": "check", "argv": ["check"], field: value}])
                    with self.assertRaisesRegex(ValueError, rf"login\.json\.verify\[0\]\.{field}"):
                        work_queue.load_queue(self.workspace)

    def test_invalid_json_and_repeated_fields(self) -> None:
        path = self.write_item()
        for content in (b"[", b"\xff", b"[]", b'{"id": "one", "id": "two"}'):
            with self.subTest(content=content):
                path.write_bytes(content)
                with self.assertRaisesRegex(ValueError, r"login\.json"):
                    work_queue.load_queue(self.workspace)

    def test_duplicate_item_and_step_ids(self) -> None:
        self.write_item("first")
        self.write_item("second", id="first", enabled=False)
        with self.assertRaisesRegex(ValueError, r"second\.json\.id: duplicate.*first\.json"):
            work_queue.load_queue(self.workspace)
        self.write_item("second", verify=[{"id": "check", "argv": ["test"]}, {"id": "check", "argv": ["other"]}])
        with self.assertRaisesRegex(ValueError, r"second\.json\.verify\[1\]\.id: duplicate"):
            work_queue.load_queue(self.workspace)

    def test_queue_directory_and_files_cannot_escape_workspace(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        self.queue.parent.mkdir()
        self.queue.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, r"\.00bot/queue"):
            work_queue.load_queue(self.workspace)
        self.queue.unlink()
        self.queue.mkdir()
        (self.queue / "link.json").symlink_to(outside / "login.json")
        with self.assertRaisesRegex(ValueError, r"link\.json"):
            work_queue.load_queue(self.workspace)

    def test_worktree_rechecks_directory_and_executable_links(self) -> None:
        step = {"id": "unit", "argv": ["./check"], "cwd": "app"}
        self.write_item(verify=[step])
        folder = self.workspace / "app"
        folder.mkdir()
        self.assertEqual(work_queue.verification_cwd(self.workspace, step), folder)
        work_queue.load_queue(self.workspace)
        (folder / "check").symlink_to(self.root / "outside")
        with self.assertRaisesRegex(ValueError, r"argv\[0\]"):
            work_queue.verification_cwd(self.workspace, step)
        with self.assertRaisesRegex(ValueError, r"login\.json\.verify\[0\]\.argv"):
            work_queue.load_queue(self.workspace)
        link = self.workspace / "linked"
        link.symlink_to(self.root, target_is_directory=True)
        self.write_item(verify=[{**step, "cwd": "linked"}])
        with self.assertRaisesRegex(ValueError, r"login\.json\.verify\[0\]\.cwd"):
            work_queue.load_queue(self.workspace)

    def test_cyclic_links_fail_before_verification(self) -> None:
        loop = self.workspace / "loop"
        loop.symlink_to(loop)
        for step in [{"argv": ["./loop"]}, {"argv": ["check"], "cwd": "loop"}]:
            with self.subTest(step=step):
                self.write_item(verify=[{"id": "unit", **step}])
                with self.assertRaisesRegex(ValueError, r"login\.json\.verify\[0\]\.(cwd|argv)"):
                    work_queue.load_queue(self.workspace)

    def test_three_failures_block_until_content_changes(self) -> None:
        path = self.write_item(priority=10)
        self.write_item("next")
        original = path.read_bytes()
        for attempt in range(1, 4):
            history = work_queue.read_items(self.workspace)
            item = work_queue.select_item(work_queue.load_queue(self.workspace), history)
            self.assertEqual(item["itemId"], "queue:login")
            result = {"runId": f"run-{attempt}", "outcome": "failed", "failureSignature": f"sha256:{attempt}"}
            record = work_queue.record_result(self.workspace, item, history, result)
            self.assertEqual(record["attempts"], attempt)
            self.assertEqual(record["consecutiveFailures"], attempt)
            self.assertEqual(record["lastSignature"], result["failureSignature"])
            self.assertEqual(record["status"], "active" if attempt < 3 else "blocked")
            self.assertEqual(work_queue.record_result(self.workspace, item, history, result), record)
        self.assertEqual(path.read_bytes(), original)
        path.touch()
        history = work_queue.read_items(self.workspace)
        self.assertEqual(work_queue.select_item(work_queue.load_queue(self.workspace), history)["id"], "next")
        self.write_item(priority=10, goal="Accept valid emails")
        item = work_queue.select_item(work_queue.load_queue(self.workspace), history)
        self.assertEqual(item["id"], "login")
        updated = work_queue.record_result(self.workspace, item, history, {"runId": "retry", "outcome": "limit"})
        self.assertEqual(updated["attempts"], 1)
        self.assertEqual(updated["consecutiveFailures"], 1)
        self.assertNotIn("lastSignature", updated)
        self.assertEqual(updated["status"], "active")

    def test_stopped_attempt_keeps_history_and_success_closes_item(self) -> None:
        self.write_item()
        item = work_queue.load_queue(self.workspace)[0]
        history = work_queue.read_items(self.workspace)
        self.assertEqual(history, {})
        stopped = {"runId": "stop", "outcome": "stopped"}
        work_queue.record_result(self.workspace, item, history, stopped)
        path = state.project_dir(self.workspace) / "items.json"
        self.assertFalse(path.exists())
        failure = {"runId": "run-1", "outcome": "failed", "failureSignature": "sha256:1"}
        previous = work_queue.record_result(self.workspace, item, history, failure)
        self.assertEqual(work_queue.record_result(self.workspace, item, history, stopped), previous)
        self.assertEqual(work_queue.read_items(self.workspace), {item["itemId"]: previous})
        success = {"runId": "run-2", "outcome": "converged", "candidateCommit": "a" * 40, "branch": "00bot/run-2"}
        entry = work_queue.record_result(self.workspace, item, history, success)
        self.assertEqual(entry["attempts"], 2)
        self.assertEqual(entry["consecutiveFailures"], 0)
        self.assertNotIn("lastSignature", entry)
        self.assertEqual(entry["status"], "done")
        self.assertEqual(entry["candidateCommit"], success["candidateCommit"])
        self.assertEqual(entry["branch"], success["branch"])
        self.assertIsNone(work_queue.select_item([item], history))
        repair = {"itemId": "repair:login", "digest": item["digest"]}
        self.assertEqual(work_queue.select_item([item, repair], history), repair)
        work_queue.record_result(self.workspace, repair, history, {"runId": "run-3", "outcome": "converged"})
        self.assertEqual(work_queue.read_items(self.workspace), history)
        self.assertIsNone(work_queue.select_item([item, repair], history))
        self.assertEqual(work_queue.select_item([{**repair, "digest": "updated"}], history)["itemId"], "repair:login")

    def test_invalid_state_and_failed_write_preserve_prior_records(self) -> None:
        path = state.project_dir(self.workspace) / "items.json"
        for content in ('{', '[]', '{"queue:login": "done"}', '{"queue:login":{"digest":"hash","status":"done"}}'):
            path.write_text(content, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "items.json"):
                work_queue.read_items(self.workspace)
            self.assertEqual(path.read_text(encoding="utf-8"), content)
        self.write_item()
        item = work_queue.load_queue(self.workspace)[0]
        path.write_text("{}", encoding="utf-8")
        history = work_queue.read_items(self.workspace)
        with patch.object(state.os, "replace", side_effect=OSError("failed write")), self.assertRaises(OSError):
            work_queue.record_result(self.workspace, item, history, {"runId": "run-1", "outcome": "failed"})
        self.assertEqual(history, {})
        self.assertEqual(work_queue.read_items(self.workspace), {})
        self.assertEqual(list(path.parent.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
