"""Fast-forward reviewed factory changes and publish local, versioned snapshots."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tarfile
import tempfile
from contextlib import nullcontext
from pathlib import Path
from typing import Optional

import autopilot
import autopilot_state as state
import factory_git
import factory_reports as reports
import work_queue


def _successful(result: dict) -> bool:
    return result.get("exitCode") == 0 and result.get("timedOut") is False


def _candidate(workspace: Path, run_id: str) -> tuple[str, str]:
    try:
        run = reports.get_run(workspace, run_id)
    except KeyError:
        raise ValueError("Unknown factory run") from None
    base = run.get("base", {}).get("commit")
    commit = run.get("candidateCommit")
    iterations = run["iterations"]
    if (run["workflow"] != "factory" or run["outcome"] != "converged" or run.get("phase") != "finished"
            or run.get("planOnly") is not False or run.get("builderRan") is not True
            or not iterations or run.get("iterationsExecuted") != len(iterations)
            or not base or not commit or base == commit or run.get("branch") != f"00bot/{run_id}"):
        raise ValueError("Local delivery requires a completed factory run with a candidate commit")
    final = iterations[-1]
    batches = final["batches"]
    if iterations[0].get("base") != base or not batches or batches[-1].get("head") != commit:
        raise ValueError("Factory base or candidate does not match the recorded iterations")
    checks = final["checks"]
    if not checks or not all(check.get("passed") is True and _successful(check) for check in checks):
        raise ValueError("Factory verification must pass before local delivery")
    calls = [call for call in run["calls"] if call.get("iteration") == len(iterations)]
    if (final.get("status") != "approved" or final.get("review", {}).get("approved") is not True
            or not calls or calls[-1]["stage"] != "reviewer" or not _successful(calls[-1])
            or not any(call["stage"] == "builder" and _successful(call) for call in calls)):
        raise ValueError("Local delivery requires independent factory review approval")
    if run.get("selfUpgrade") or run.get("itemId", "").startswith("self:"):
        report = _read(reports._local(state.project_dir(workspace), "runs", run_id, "evaluation.json"))
        if (report.get("approved") is not True or report.get("status") != "improved"
                or report.get("baseCommit") != base or report.get("candidateCommit") != commit
                or not run.get("verifyDigest") or report.get("verifyDigest") != run["verifyDigest"]
                or not report.get("improvements") or report.get("regressions") != []):
            raise ValueError("Self-upgrade requires a reproducible improvement for this exact candidate")
    return base, commit


def _check_target(workspace: Path, record: dict) -> str:
    if state.stop_requested(workspace):
        raise RuntimeError("Local delivery stopped")
    branch = state.git(workspace, ["symbolic-ref", "--quiet", "HEAD"], check=False).stdout.strip()
    if branch != f"refs/heads/{record['branch']}":
        raise RuntimeError("Check out the requested local branch before delivery")
    source = f"refs/heads/00bot/{record['runId']}"
    ref = state.git(workspace, ["show-ref", "--verify", "--hash", source], check=False)
    if ref.returncode or ref.stdout.strip() != record["candidateCommit"]:
        raise RuntimeError("The factory candidate branch is missing or has moved")
    git_dir = Path(state.git(workspace, ["rev-parse", "--absolute-git-dir"]).stdout.strip())
    operations = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer")
    if any((git_dir / name).exists() for name in operations):
        raise RuntimeError("Another Git operation is in progress")
    status = state.git(workspace, ["status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"])
    if status.stdout:
        raise RuntimeError("Local delivery requires a clean index and working tree, including untracked .00bot/queue files")
    return state.git(workspace, ["rev-parse", "HEAD"]).stdout.strip()


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    reports._check_file(path)
    return work_queue._parse_json(path.read_bytes(), path.name)


def _merge(workspace: Path, receipt: Path, identity: dict) -> dict:
    previous = _read(receipt)
    if receipt.exists():
        if any(previous.get(key) != value for key, value in identity.items()):
            raise ValueError("Delivery receipt belongs to a different target or candidate")
        if any(type(previous.get(key)) is not bool for key in ("merged", "deployed", "released")):
            raise ValueError("Incomplete local delivery receipt")
    record = previous or {**identity, "merged": False, "deployed": False, "released": False}
    base, commit = record["baseCommit"], record["candidateCommit"]
    ancestry = state.git(workspace, ["--no-replace-objects", "merge-base", "--is-ancestor", base, commit], check=False)
    if ancestry.returncode:
        raise RuntimeError("The factory candidate cannot fast-forward the recorded base")
    head = _check_target(workspace, record)
    if head == base and not record["merged"]:
        state.write_json_atomic(receipt, record)
        state.git(workspace, [
            "--no-replace-objects", "-c", f"core.hooksPath={os.devnull}", "-c", "submodule.recurse=false",
            "merge", "--ff-only", "--quiet", "--no-autostash", "--no-overwrite-ignore", commit,
        ])
        if _check_target(workspace, record) != commit:
            raise RuntimeError("Local branch changed during fast-forward")
    elif head != commit or not previous:
        raise RuntimeError("Local branch moved from the recorded factory base")
    if not record["merged"]:
        record.update(merged=True, mergedAt=state.now_iso())
        state.write_json_atomic(receipt, record)
    return record


def _digest(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Local delivery expects a regular file")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _unpack(archive: Path, directory: Path) -> None:
    directory.mkdir()
    with tarfile.open(archive, "r:") as bundle:
        for member in bundle:
            relative = Path(member.name)
            if (relative.anchor or ".." in relative.parts or "\\" in member.name or ":" in member.name
                    or any(part.lower() == ".git" for part in relative.parts)):
                raise ValueError("Unsafe local snapshot path")
            path = directory / relative
            if member.isdir():
                path.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                path.parent.mkdir(parents=True, exist_ok=True)
                with bundle.extractfile(member) as source, path.open("xb") as target:
                    shutil.copyfileobj(source, target)
                path.chmod(member.mode & 0o755)
            else:
                raise ValueError("Local snapshots require regular files and directories")


def _manifest(directory: Path) -> dict:
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Invalid local deployment directory")
    files = {}
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise ValueError("Linked files are not supported in local deployments")
        if not path.is_dir():
            files[path.relative_to(directory)] = (_digest(path), path.stat().st_mode & 0o111)
    if not files:
        raise ValueError("Empty local deployment")
    return files


def _deploy(workspace: Path, project: Path, record: dict, stage: Path, digest: str, steps: list[dict]) -> dict:
    commit = record["candidateCommit"]
    version = reports._local(project, "deployments", commit)
    pointer = reports._local(project, "deployments", "active.json")
    active = _read(pointer)
    manifest = _manifest(stage)
    if version.exists() and _manifest(version) != manifest:
        raise RuntimeError("Stored deployment differs from the reviewed snapshot")
    signature = hashlib.sha256(json.dumps(steps, sort_keys=True).encode()).hexdigest()
    metadata = {
        "candidateCommit": commit, "path": state.state_relative(version), "sha256": digest,
        "healthDigest": signature, "files": len(manifest),
    }
    if version.exists() and all(active.get(key) == value for key, value in metadata.items()):
        checks = active.get("health")
        if (isinstance(checks, list) and len(checks) == len(steps) and active.get("deployedAt")
                and all(isinstance(check, dict) and check.get("passed") is True and _successful(check)
                        for check in checks)):
            return active
    health = []
    if steps:
        probe = shutil.copytree(stage, stage.parent / "probe")
        for step in steps:
            if state.stop_requested(workspace):
                raise RuntimeError("Local delivery stopped")
            result = autopilot.run_step(step, probe)["result"]
            if not result["passed"]:
                raise RuntimeError(f"Local deployment health check {step['id']} failed")
            health.append({key: value for key, value in result.items() if key != "argv"})
        checked = _manifest(probe)
        if any(checked.get(path) != value for path, value in manifest.items()):
            raise RuntimeError("Health checks changed the candidate files")
    if _check_target(workspace, record) != commit:
        raise RuntimeError("Local branch moved during deployment")
    reports._local(project, "deployments", commit)
    reports._local(project, "deployments", "active.json")
    if not version.exists():
        version.parent.mkdir(exist_ok=True)
        stage.rename(version)
    if _manifest(version) != manifest:
        raise RuntimeError("Deployment integrity check failed")
    metadata.update(health=health, deployedAt=state.now_iso())
    state.write_json_atomic(pointer, metadata)
    return metadata


def _release(project: Path, commit: str, archive: Path, digest: str) -> dict:
    target = reports._local(project, "releases", f"{commit}.tar")
    marker = reports._local(project, "releases", f"{commit}.json")
    published = _read(marker)
    metadata = {"version": commit, "archive": state.state_relative(target), "sha256": digest}
    if published and any(published.get(key) != value for key, value in metadata.items()):
        raise RuntimeError("Existing local release marker conflicts with this snapshot")
    if not target.exists():
        target.parent.mkdir(exist_ok=True)
        os.link(archive, target)
    if _digest(target) != digest:
        raise RuntimeError("Local release archive integrity check failed")
    if published:
        return published
    metadata["releasedAt"] = state.now_iso()
    state.write_json_atomic(marker, metadata)
    return metadata


def deliver(
    workspace: Path, run_id: str, *, branch: str, deploy: bool = False, release: bool = False,
    health: Optional[list[str]] = None, timeout: float = 300, _lock_held: bool = False,
) -> dict:
    """Resume local delivery under the same project lock used by the factory."""
    if not isinstance(branch, str) or not branch.strip() or branch.startswith("-") or branch == f"00bot/{run_id}":
        raise ValueError("Local delivery requires an explicit target branch")
    if not reports._identifier(run_id, reports.RUN_ID):
        raise ValueError("Invalid factory run identifier")
    if type(deploy) is not bool or type(release) is not bool:
        raise ValueError("Local deployment and release require explicit boolean switches")
    if health is not None and (not isinstance(health, list) or not all(isinstance(step, str) for step in health)):
        raise ValueError("Local health checks must be a list of command strings")
    if type(timeout) not in (int, float):
        raise ValueError("Local health checks require a numeric timeout")
    if health and not deploy:
        raise ValueError("Local health checks require --deploy-local")
    steps = autopilot.parse_verify_steps(health or [], timeout)
    factory_git.require_local_git()
    workspace = Path(workspace).resolve()
    project = reports._local(state.home(), "projects", state.project_key(workspace))
    if project.resolve().is_relative_to(workspace):
        raise ValueError("Local delivery requires a state directory outside the checkout")
    try:
        if Path(state.git(workspace, ["rev-parse", "--show-toplevel"]).stdout.strip()).resolve() != workspace:
            raise ValueError("Local delivery requires the Git project root")
        lock = reports._local(project, "lock")
        if lock.exists():
            reports._check_file(lock)
        ownership = nullcontext() if _lock_held else state.project_lock(workspace, run_id, stale_after_sec=600)
        with ownership:
            base, commit = _candidate(workspace, run_id)
            receipt = reports._local(project, "runs", run_id, "delivery.json")
            if deploy:
                reports._local(project, "deployments", commit)
                reports._local(project, "deployments", "active.json")
            if release:
                reports._local(project, "releases", f"{commit}.tar")
                reports._local(project, "releases", f"{commit}.json")
            record = _merge(workspace, receipt, {
                "runId": run_id, "branch": branch, "baseCommit": base, "candidateCommit": commit,
            })
            if not deploy and not release:
                return record
            with tempfile.TemporaryDirectory(dir=project, prefix=".delivery-") as temp:
                archive = Path(temp).absolute() / "snapshot.tar"
                state.git(workspace, ["--no-replace-objects", "archive", "--format=tar", f"--output={archive}", commit])
                digest = _digest(archive)
                stage = archive.parent / "snapshot"
                _unpack(archive, stage)
                if deploy:
                    deployment = _deploy(workspace, project, record, stage, digest, steps)
                    record.update(deployed=True, deployment=deployment)
                    state.write_json_atomic(receipt, record)
                if release:
                    if _check_target(workspace, record) != commit:
                        raise RuntimeError("Local branch moved before release")
                    published = _release(project, commit, archive, digest)
                    record.update(released=True, release=published)
                    state.write_json_atomic(receipt, record)
            return record
    except (OSError, tarfile.TarError) as exc:
        raise RuntimeError(f"Cannot complete local delivery ({type(exc).__name__})") from exc
