"""Isolate factory tasks and publish each conflict-free batch on its run branch."""

from __future__ import annotations

import os
import re
import secrets
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

import autopilot_state as state


class MergeConflict(RuntimeError):
    """Sibling tasks left conflicting paths during batch integration."""


def _require_sha(commit: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit):
        raise RuntimeError("factory requires a resolved commit SHA")


def require_local_git() -> None:
    """Reject environment overrides that redirect worktree or index operations."""
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        if key in os.environ:
            raise RuntimeError(f"{key} overrides factory worktree isolation")


def _linked_git_dir(worktree: Path) -> Path:
    require_local_git()
    marker = worktree / ".git"
    if worktree.is_symlink() or marker.is_symlink() or not marker.is_file():
        raise RuntimeError("factory requires a linked Git worktree")
    git_dir = Path(state.git(worktree, ["rev-parse", "--absolute-git-dir"]).stdout.strip())
    backlink = git_dir / "gitdir"
    if not backlink.is_file() or (git_dir / backlink.read_text().rstrip("\n")).resolve() != marker.resolve():
        raise RuntimeError("factory worktree points to another checkout")
    return git_dir


def check_position(worktree: Path, branch: str, head: str) -> None:
    """Check the linked checkout, branch and HEAD while allowing verification output."""
    _linked_git_dir(worktree)
    current = state.git(worktree, ["branch", "--show-current"]).stdout.strip()
    if current != branch:
        raise RuntimeError(f"expected {branch or 'detached HEAD'}, found {current or 'detached HEAD'}")
    if state.git(worktree, ["rev-parse", "HEAD"]).stdout.strip() != head:
        raise RuntimeError("factory worktree HEAD changed")


def assert_checkout(worktree: Path, branch: str, head: str) -> None:
    """Require a clean run checkout. An empty branch denotes detached HEAD."""
    check_position(worktree, branch, head)
    status = state.git(worktree, ["status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"])
    if status.stdout:
        raise RuntimeError("factory worktree has uncommitted changes")


@contextmanager
def task_checkout(workspace: Path, path: Path, base: str) -> Iterator[Path]:
    """Create a fresh detached checkout and remove only that worktree on exit."""
    require_local_git()
    _require_sha(base)
    path = path.absolute()
    try:
        path.mkdir(parents=True)
    except FileExistsError as exc:
        raise RuntimeError("factory task worktree path already exists") from exc
    original = path.lstat()
    registered = False
    try:
        state.git(workspace, ["worktree", "add", "--quiet", "--detach", str(path), base])
        registered = True
        assert_checkout(path, "", base)
        yield path
    finally:
        if os.path.lexists(path) and not os.path.samestat(original, path.lstat()):
            raise RuntimeError("factory task worktree directory was replaced")
        if registered or (path / ".git").is_file():
            state.git(workspace, ["worktree", "remove", "--force", str(path)])
        elif path.exists():
            path.rmdir()


def snapshot_task(path: Path, base: str, message: str) -> Optional[str]:
    """Commit the task edits while its detached checkout is still open."""
    check_position(path, "", base)
    commit = state.commit_all(path, message)
    assert_checkout(path, "", commit or base)
    return commit


def _merge_batch(worktree: Path, commits: list[str]) -> str:
    """Keep task commits reachable and all partial merges off the run branch."""
    staging = worktree.parent / f".00bot-merge-{secrets.token_hex(8)}"
    with task_checkout(worktree, staging, commits[0]) as checkout:
        for commit in commits[1:]:
            result = state.git(checkout, [
                *state.FALLBACK_AUTHOR, "-c", "rerere.enabled=false",
                "merge", "--quiet", "--ff", "--no-edit", "-m", f"00bot: integrate task {commit[:12]}", commit,
            ], check=False)
            if result.returncode:
                paths = state.git(checkout, ["-c", "core.quotePath=false", "diff", "--name-only", "--diff-filter=U"])
                if paths.stdout:
                    raise MergeConflict(f"task {commit[:12]} conflicts in {', '.join(paths.stdout.splitlines())}")
                raise RuntimeError(f"could not merge task {commit[:12]}")
        return state.resolve_base(checkout, "HEAD")


def integrate(worktree: Path, branch: str, base: str, commits: list[str]) -> str:
    """Advance the clean factory branch once, after merging siblings in task order."""
    if not branch.startswith("00bot/"):
        raise RuntimeError("factory integration requires a 00bot/ branch")
    assert_checkout(worktree, branch, base)
    if not commits:
        return base
    for commit in commits:
        _require_sha(commit)
        parents = state.git(worktree, ["rev-list", "--parents", "-1", commit, "--"]).stdout.split()
        if parents != [commit, base]:
            raise RuntimeError(f"task {commit[:12]} must have the batch base as its only parent")
    head = commits[0]
    if len(commits) > 1:
        head = _merge_batch(worktree, commits)
    lock_path = _linked_git_dir(worktree) / "00bot-integration.lock"
    with lock_path.open("a+b") as lock:
        if not state._try_lock(lock):
            raise RuntimeError("another factory batch is updating this checkout")
        try:
            assert_checkout(worktree, branch, base)
            state.git(worktree, ["merge", "--ff-only", "--no-overwrite-ignore", "--quiet", head])
            assert_checkout(worktree, branch, head)
        finally:
            state._unlock(lock)
    return head
