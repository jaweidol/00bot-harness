"""Exercise factory checkouts against real Git repositories in temporary directories."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))

import autopilot_state as state
from factory_git import (
    MergeConflict, assert_checkout, check_position, integrate, require_local_git, snapshot_task, task_checkout,
)


class FactoryGitTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="00bot-factory-git-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})
        env.start()
        self.addCleanup(env.stop)
        self.repo = self.root / "project"
        self.repo.mkdir()
        state.git(self.repo, ["init", "--quiet", "-b", "main"])
        (self.repo / "shared.txt").write_text("base\n", encoding="utf-8")
        self.base = state.commit_all(self.repo, "base")
        self.run = self.root / "integration"
        self.branch = "00bot/test"
        state.add_worktree(self.repo, self.run, self.branch, self.base)

    def task(self, name: str, filename: str, base: str = "") -> str:
        with task_checkout(self.repo, self.root / name, base or self.base) as path:
            (path / filename).write_text(name + "\n", encoding="utf-8")
            return snapshot_task(path, base or self.base, name)

    def test_parallel_edits_integrate_in_order_and_preserve_user_state(self) -> None:
        user_file = self.repo / "shared.txt"
        user_file.write_text("staged\n", encoding="utf-8")
        state.git(self.repo, ["add", "shared.txt"])
        user_file.write_text("unstaged\n", encoding="utf-8")
        index = (self.repo / ".git" / "index").read_bytes()
        ready = threading.Barrier(2, timeout=10)

        def edit(name: str) -> str:
            with task_checkout(self.repo, self.root / "tasks" / name, self.base) as path:
                self.assertEqual((path / "shared.txt").read_text(encoding="utf-8"), "base\n")
                (path / name).write_text(name, encoding="utf-8")
                ready.wait()
                self.assertEqual({item.name for item in path.iterdir()}, {".git", "shared.txt", name})
                return snapshot_task(path, self.base, name)

        with ThreadPoolExecutor(max_workers=2) as workers:
            commits = list(workers.map(edit, ["second", "first"]))
        self.assertEqual(list((self.root / "tasks").iterdir()), [])
        head = integrate(self.run, self.branch, self.base, commits)
        assert_checkout(self.run, self.branch, head)
        self.assertEqual(state.git(self.run, ["show", "-s", "--format=%P", "HEAD"]).stdout.split(), commits)
        for name in ("first", "second"):
            self.assertEqual((self.run / name).read_text(encoding="utf-8"), name)
            self.assertFalse((self.repo / name).exists())
        self.assertEqual(state.resolve_base(self.repo, "HEAD"), self.base)
        self.assertEqual(user_file.read_text(encoding="utf-8"), "unstaged\n")
        self.assertEqual((self.repo / ".git" / "index").read_bytes(), index)
        self.assertEqual(len(state.git(self.repo, ["worktree", "list"]).stdout.splitlines()), 2)

    def test_late_conflict_preserves_previous_batch_and_allows_retry(self) -> None:
        initial = self.task("initial", "initial.txt")
        self.assertEqual(integrate(self.run, self.branch, self.base, [initial]), initial)
        extra = self.task("extra", "extra.txt", initial)
        left = self.task("left", "shared.txt", initial)
        right = self.task("right", "shared.txt", initial)
        with self.assertRaisesRegex(MergeConflict, "shared.txt"):
            integrate(self.run, self.branch, initial, [extra, left, right])
        assert_checkout(self.run, self.branch, initial)
        self.assertFalse((self.run / "extra.txt").exists())
        self.assertEqual((self.run / "shared.txt").read_text(encoding="utf-8"), "base\n")
        self.assertEqual(len(state.git(self.repo, ["worktree", "list"]).stdout.splitlines()), 2)
        head = integrate(self.run, self.branch, initial, [extra, right])
        assert_checkout(self.run, self.branch, head)
        self.assertEqual((self.run / "shared.txt").read_text(encoding="utf-8"), "right\n")

    def test_only_one_concurrent_batch_can_advance_a_given_base(self) -> None:
        commits = [self.task("red", "color"), self.task("blue", "color")]
        ready = threading.Barrier(2, timeout=10)

        def advance(commit: str):
            ready.wait()
            try:
                return integrate(self.run, self.branch, self.base, [commit])
            except RuntimeError:
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(advance, commits))
        self.assertEqual(results.count(None), 1)
        head = state.resolve_base(self.run, "HEAD")
        self.assertIn(head, results)
        self.assertIn(head, commits)
        assert_checkout(self.run, self.branch, head)

    def test_reject_redirected_git_metadata_and_index(self) -> None:
        borrowed = self.root / "borrowed"
        borrowed.mkdir()
        (borrowed / ".git").write_bytes((self.run / ".git").read_bytes())
        with self.assertRaisesRegex(RuntimeError, "another checkout"):
            assert_checkout(borrowed, self.branch, self.base)
        index_path = self.repo / ".git" / "index"
        index = index_path.read_bytes()
        with task_checkout(self.repo, self.root / "task", self.base) as path:
            (path / "task-edit").touch()
            with patch.dict(os.environ, {"GIT_INDEX_FILE": str(index_path)}):
                with self.assertRaisesRegex(RuntimeError, "GIT_INDEX_FILE"):
                    require_local_git()
                with self.assertRaisesRegex(RuntimeError, "GIT_INDEX_FILE"):
                    snapshot_task(path, self.base, "change")
        self.assertEqual(index_path.read_bytes(), index)

    def test_reject_wrong_branch_head_parent_and_dirty_integration(self) -> None:
        task = self.task("change", "new.txt")
        child = self.task("child", "child.txt", task)
        with self.assertRaisesRegex(RuntimeError, "00bot/"):
            integrate(self.repo, "main", self.base, [task])
        with self.assertRaisesRegex(RuntimeError, "00bot/other"):
            integrate(self.run, "00bot/other", self.base, [task])
        with self.assertRaisesRegex(RuntimeError, "HEAD"):
            integrate(self.run, self.branch, task, [child])
        with self.assertRaisesRegex(RuntimeError, "parent") as wrong_parent:
            integrate(self.run, self.branch, self.base, [task, child])
        self.assertNotIsInstance(wrong_parent.exception, MergeConflict)
        assert_checkout(self.run, self.branch, self.base)
        state.git(self.repo, ["config", "status.showUntrackedFiles", "no"])
        (self.run / "untracked").write_text("keep\n", encoding="utf-8")
        check_position(self.run, self.branch, self.base)
        with self.assertRaisesRegex(RuntimeError, "uncommitted"):
            integrate(self.run, self.branch, self.base, [task])
        self.assertEqual(state.resolve_base(self.run, "HEAD"), self.base)
        self.assertEqual((self.run / "untracked").read_text(encoding="utf-8"), "keep\n")

    def test_snapshot_rejects_early_commits_and_branch_changes(self) -> None:
        target = self.root / "task"
        with task_checkout(self.repo, target, self.base) as path:
            (path / "file").write_text("early\n", encoding="utf-8")
            state.commit_all(path, "runner committed")
            with self.assertRaisesRegex(RuntimeError, "HEAD"):
                snapshot_task(path, self.base, "task")
        with task_checkout(self.repo, target, self.base) as path:
            state.git(path, ["checkout", "-q", "-b", "unexpected"])
            (path / "file").write_text("new\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "detached"):
                snapshot_task(path, self.base, "task")
        self.assertEqual(state.resolve_base(self.repo, "unexpected"), self.base)
        self.assertFalse(target.exists())

    def test_empty_tasks_exception_cleanup_and_existing_path_protection(self) -> None:
        target = self.root / "task"
        with task_checkout(self.repo, target, self.base) as path:
            self.assertIsNone(snapshot_task(path, self.base, "empty"))
        self.assertEqual(integrate(self.run, self.branch, self.base, []), self.base)
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            with task_checkout(self.repo, target, self.base) as path:
                (path / "partial").touch()
                raise RuntimeError("interrupted")
        self.assertFalse(target.exists())
        with self.assertRaisesRegex(RuntimeError, "already exists"):
            with task_checkout(self.repo, self.run, self.base):
                self.fail("reused an existing worktree")
        with self.assertRaisesRegex(RuntimeError, "git worktree failed"):
            with task_checkout(self.repo, target, "0" * 40):
                self.fail("accepted an unknown commit")
        self.assertFalse(target.exists())
        assert_checkout(self.run, self.branch, self.base)
