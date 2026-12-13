#!/usr/bin/env python3
"""Runtime state, locking, stop files, and Git worktree helpers for 00bot autopilot.

State lives outside the package install under ZEROBOT_HOME (default ~/.00bot), partitioned
per project by a hash of the project's real path so the path itself is never stored.
Every Git call is an argv list run without a shell.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import errno
import hashlib
import json
import os
import re
import secrets
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None

STOP_FILE = "STOP"
FALLBACK_AUTHOR = ["-c", "user.name=00bot", "-c", "user.email=00bot@users.invalid"]


class LockHeld(RuntimeError):
    """Another live process holds the project lock."""


def home() -> Path:
    configured = os.environ.get("ZEROBOT_HOME", "").strip()
    return Path(configured).expanduser() if configured else Path.home() / ".00bot"


def project_key(workspace: Path) -> str:
    real = os.path.realpath(workspace)
    slug = re.sub(r"[^a-z0-9]+", "-", Path(real).name.lower()).strip("-") or "project"
    return f"{slug}-{hashlib.sha256(real.encode('utf-8')).hexdigest()[:8]}"


def project_dir(workspace: Path, *, create: bool = True) -> Path:
    path = home() / "projects" / project_key(workspace)
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def state_relative(path: Path) -> str:
    """Show a state path relative to ZEROBOT_HOME so records and summaries never hold host paths."""
    return Path(os.path.realpath(path)).relative_to(os.path.realpath(home())).as_posix()


def web_pause_path(workspace: Path) -> Path:
    return project_dir(workspace, create=False) / "WEB_PAUSED"


def stop_requested(workspace: Path, *, include_pause: bool = True) -> Optional[str]:
    if (workspace / ".00bot" / STOP_FILE).exists():
        return ".00bot/STOP"
    if (home() / STOP_FILE).exists():
        return "$ZEROBOT_HOME/STOP"
    if include_pause and web_pause_path(workspace).exists():
        return "$ZEROBOT_HOME/projects/<key>/WEB_PAUSED"
    return None


def new_run_id() -> str:
    return f"{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(2)}"


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False, allow_nan=False)
            handle.write("\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def _try_lock(handle: Any) -> bool:
    """Try to take an exclusive OS lock without blocking."""
    if fcntl is not None:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN):
                return False
            raise
        return True
    if msvcrt is not None:  # pragma: no cover - exercised on Windows CI
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:  # pragma: no cover - exercised on Windows CI
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                return False
            raise
        return True
    raise RuntimeError("this platform does not provide a supported file lock")


def _unlock(handle: Any) -> None:
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return
    if msvcrt is not None:  # pragma: no cover - exercised on Windows CI
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    raise RuntimeError("this platform does not provide a supported file lock")


def _lock_holder(lock_path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def project_locked(workspace: Path) -> bool:
    """Check OS lock ownership without touching any on-disk lock metadata."""
    path = project_dir(workspace, create=False) / "lock"
    try:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("Invalid project lock")
        with path.open("rb" if fcntl is not None else "r+b") as handle:
            if not _try_lock(handle):
                return True
            _unlock(handle)
            return False
    except FileNotFoundError:
        return False


@contextlib.contextmanager
def project_lock(workspace: Path, run_id: str, stale_after_sec: float) -> Iterator[Path]:
    """Hold the per-project lock for the lifetime of the process-owned file handle.

    ``stale_after_sec`` remains accepted for API compatibility. The operating system now
    decides ownership, so a live holder cannot be displaced because of elapsed time.
    """
    del stale_after_sec
    lock_path = project_dir(workspace) / "lock"
    handle = lock_path.open("a+b")
    acquired = False
    try:
        if handle.tell() == 0:
            handle.write(b"\n")
            handle.flush()
        acquired = _try_lock(handle)
        if not acquired:
            held = _lock_holder(lock_path)
            raise LockHeld(f"another 00bot run ({held.get('runId', 'unknown')}) holds this project's lock")
        payload = {
            "pid": os.getpid(),
            "startedAt": now_iso(),
            "runId": run_id,
        }
        handle.seek(0)
        handle.write(b"\n")
        handle.seek(1)
        handle.truncate(1)
        handle.write(json.dumps(payload).encode("utf-8"))
        handle.flush()
        os.fsync(handle.fileno())
        yield lock_path
    finally:
        if acquired:
            with contextlib.suppress(OSError):
                _unlock(handle)
        handle.close()


# ---------------------------------------------------------------------------
# Git worktree helpers (argv only, shell=False)
# ---------------------------------------------------------------------------

def git(cwd: Path, args: List[str], check: bool = True) -> subprocess.CompletedProcess:
    completed = subprocess.run(
        ["git", "--no-optional-locks", *args],
        cwd=str(cwd), capture_output=True, text=True, shell=False,
    )
    if check and completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip().splitlines()
        raise RuntimeError(f"git {args[0]} failed: {detail[-1] if detail else completed.returncode}")
    return completed


def resolve_base(workspace: Path, ref: str) -> str:
    if git(workspace, ["rev-parse", "--is-inside-work-tree"], check=False).stdout.strip() != "true":
        raise ValueError("autopilot needs a Git repository: run `git init` and commit first")
    completed = git(workspace, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], check=False)
    sha = completed.stdout.strip()
    if completed.returncode != 0 or not sha:
        raise ValueError(f"'{ref}' is not a commit in this repository; autopilot needs a base commit")
    return sha


def main_tree_dirty(workspace: Path) -> bool:
    return bool(git(workspace, ["status", "--porcelain"], check=False).stdout.strip())


def add_worktree(workspace: Path, path: Path, branch: str, commit: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    git(workspace, ["worktree", "add", "--quiet", "-b", branch, str(path), commit])


def stage_candidate(worktree: Path, generated: List[str]) -> str:
    """Freeze builder edits in the run's index, excluding artifacts from previous checks."""
    exclusions = [f":(exclude,literal){path}" for path in generated]
    git(worktree, ["add", "-A", "--", ".", *exclusions])
    return git(worktree, ["write-tree"]).stdout.strip()


def check_candidate(worktree: Path, tree: str) -> List[str]:
    """Reject a verifier changing the candidate and identify its untracked output."""
    if git(worktree, ["write-tree"]).stdout.strip() != tree or git(worktree, ["diff", "--quiet"], check=False).returncode:
        raise RuntimeError("verification modified the candidate files or index")
    output = git(worktree, ["ls-files", "--others", "--exclude-standard", "-z"]).stdout
    return [path for path in output.split("\0") if path]


def commit_candidate(worktree: Path, tree: str, message: str) -> Optional[str]:
    """Commit only the candidate that was staged before verification."""
    if git(worktree, ["write-tree"]).stdout.strip() != tree:
        raise RuntimeError("the candidate index changed after verification")
    if git(worktree, ["diff", "--cached", "--quiet"], check=False).returncode == 0:
        return None
    identity = [] if git(worktree, ["config", "user.email"], check=False).stdout.strip() else FALLBACK_AUTHOR
    git(worktree, [*identity, "commit", "--quiet", "-m", message])
    if git(worktree, ["rev-parse", "HEAD^{tree}"]).stdout.strip() != tree:
        raise RuntimeError("the committed files differ from the verified candidate")
    return git(worktree, ["rev-parse", "HEAD"]).stdout.strip()


def commit_all(worktree: Path, message: str) -> Optional[str]:
    """Commit all changes, also supporting an initial commit in an empty repository."""
    return commit_candidate(worktree, stage_candidate(worktree, []), message)


def remove_worktree(workspace: Path, path: Path, branch: Optional[str] = None, *, strict: bool = False) -> None:
    """Remove the run's own worktree; delete its branch too when one is given."""
    if path.exists():
        git(workspace, ["worktree", "remove", "--force", str(path)], check=strict)
    if branch:
        git(workspace, ["branch", "-D", branch], check=strict)


def run_paths(workspace: Path, run_id: str) -> Dict[str, Path]:
    root = project_dir(workspace)
    return {
        "run_dir": root / "runs" / run_id,
        "worktree": root / "worktrees" / run_id,
    }
