"""Explicit, receipt-backed delivery through an operator-installed executable."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path

import agent_runners
import autopilot
import autopilot_state as state
import factory_delivery as local
import factory_git
import factory_reports as reports
import work_queue

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_NEXT = {"ready": "deploy", "deployed": "health", "healthy": "publish", "health_failed": "rollback"}
_DONE = {"deploy": "deployed", "health": "healthy", "publish": "published", "rollback": "rolled_back"}
_REQUIRED = {
    "ready": (), "deployed": ("deploy",), "healthy": ("deploy", "health"),
    "published": ("deploy", "health", "publish"), "health_failed": ("deploy",),
    "rolled_back": ("deploy", "rollback"),
}


def validate_options(workspace: Path, *, adapter: str, target: str, timeout: float = 300) -> Path:
    """Resolve the explicit executable before making any changes to the checkout."""
    if not reports._identifier(adapter, _NAME) or not reports._identifier(target, _NAME):
        raise ValueError("--delivery-adapter and --target require simple names")
    if not work_queue._number(timeout) or not 0 < timeout <= autopilot.MAX_VERIFY_TIMEOUT:
        raise ValueError("Invalid delivery adapter timeout")
    found = shutil.which(adapter)
    if not found or not Path(found).is_absolute():
        raise ValueError("Delivery adapter must be installed on an absolute PATH entry")
    binary = Path(found).resolve()
    for root in (Path(workspace).resolve(), state.project_dir(workspace, create=False).resolve()):
        if binary.is_relative_to(root) or Path(found).parent.resolve().is_relative_to(root):
            raise ValueError("Delivery adapter must be installed outside the project")
    if not binary.is_file() or binary.suffix.lower() in (".bat", ".cmd"):
        raise ValueError("Invalid delivery adapter executable")
    return binary


def _artifact(workspace: Path, project: Path, run_id: str) -> tuple[Path, dict]:
    base, orig_commit = local._candidate(workspace, run_id)
    record = local._read(reports._local(project, "runs", run_id, "delivery.json"))
    rebased = record.get("rebased") is True
    commit = record.get("candidateCommit") if rebased and reports._identifier(record.get("candidateCommit"), reports.COMMIT) else orig_commit
    expected_base = record.get("baseCommit") if rebased and reports._identifier(record.get("baseCommit"), reports.COMMIT) else base
    if rebased and (record.get("originalCandidateCommit") != orig_commit or record.get("originalBaseCommit") != base):
        raise ValueError("Promotion requires a complete local factory delivery")
    if (record.get("runId") != run_id or record.get("candidateCommit") != commit
            or record.get("baseCommit") != expected_base or not record.get("branch")
            or record["branch"] == f"00bot/{run_id}" or not reports._identifier(record.get("mergedAt"), reports.TIMESTAMP)
            or any(record.get(key) is not True for key in ("merged", "deployed", "released"))):
        raise ValueError("Promotion requires a complete local factory delivery")
    if local._check_target(workspace, record, allow_untracked_queue=rebased) != commit:
        raise RuntimeError("The target branch moved after local delivery")
    archive = reports._local(project, "releases", f"{commit}.tar")
    version = reports._local(project, "deployments", commit)
    release = local._read(reports._local(project, "releases", f"{commit}.json"))
    deployment = local._read(reports._local(project, "deployments", "active.json"))
    digest = local._digest(archive)
    health = deployment.get("health")
    if (record.get("release") != release or record.get("deployment") != deployment
            or release.get("version") != commit or release.get("archive") != state.state_relative(archive)
            or deployment.get("candidateCommit") != commit or deployment.get("path") != state.state_relative(version)
            or release.get("sha256") != digest or deployment.get("sha256") != digest
            or not reports._identifier(deployment.get("healthDigest"), reports.DIGEST)
            or not reports._identifier(deployment.get("deployedAt"), reports.TIMESTAMP)
            or not reports._identifier(release.get("releasedAt"), reports.TIMESTAMP)
            or not isinstance(health, list) or not all(isinstance(check, dict) and check.get("passed") is True
                                                      and local._successful(check) for check in health)):
        raise ValueError("Local deployment or release integrity check failed")
    with tempfile.TemporaryDirectory(dir=project) as directory:
        snapshot = Path(directory) / "snapshot.tar"
        state.git(workspace, ["--no-replace-objects", "archive", "--format=tar", f"--output={snapshot}", commit])
        if local._digest(snapshot) != digest:
            raise ValueError("Archive differs from the reviewed candidate")
        unpacked = snapshot.parent / "unpacked"
        local._unpack(snapshot, unpacked)
        manifest = local._manifest(unpacked)
        if local._manifest(version) != manifest or deployment.get("files") != len(manifest):
            raise ValueError("Local deployment differs from the release archive")
    return archive.resolve(), {"runId": run_id, "candidateCommit": commit, "sha256": digest}


def _receipt(data: dict, stage: str, identity: dict) -> dict:
    expected = {key: identity[key] for key in ("target", "runId", "sha256")}
    expected["stage"] = stage
    if (not isinstance(data, dict) or data.get("ok") is not True
            or any(data.get(key) != value for key, value in expected.items())
            or not reports._identifier(data.get("anchor"), _NAME)):
        raise ValueError(f"Invalid {stage} receipt")
    return {**expected, "ok": True, "anchor": data["anchor"]}


def _resume(path: Path, identity: dict) -> dict:
    if not path.exists():
        if any(reports._local(path.parent, f"{stage}.receipt.json").exists() for stage in _DONE):
            raise ValueError("Unexpected receipt before promotion")
        return {**identity, "status": "ready", "receipts": {}}
    record = local._read(path)
    status = record.get("status")
    receipts = record.get("receipts")
    if (any(record.get(key) != value for key, value in identity.items())
            or not isinstance(status, str) or status not in _REQUIRED
            or not isinstance(receipts, dict) or set(receipts) != set(_REQUIRED[status])
            or ("pending" in record and (status not in _NEXT or record["pending"] != _NEXT[status]))
            or (status == "ready" and "pending" not in record)
            or (status in ("health_failed", "rolled_back") and not record.get("healthError"))):
        raise ValueError("Promotion state conflicts with this request")
    for stage, data in receipts.items():
        receipts[stage] = _receipt(data, stage, identity)
    return record


def _execute(binary: Path, stage: str, archive: Path, identity: dict, timeout: float) -> dict:
    argv = [str(binary), stage, "--target", identity["target"], "--artifact", str(archive),
            "--sha256", identity["sha256"], "--run", identity["runId"]]
    with tempfile.TemporaryDirectory(dir=archive.parent) as directory:
        code, output, _, timed_out = agent_runners.run_argv(argv, Path(directory), timeout)
    if timed_out:
        raise RuntimeError("timeout")
    if code:
        raise RuntimeError(f"exit {code}")
    try:
        return _receipt(work_queue._parse_json(output, "receipt"), stage, identity)
    except ValueError:
        raise RuntimeError("invalid receipt") from None


def promote(workspace: Path, run_id: str, *, adapter: str, target: str, timeout: float = 300) -> dict:
    """Promote a verified archive under the caller's project lock, recording intent before dispatch."""
    workspace = Path(workspace).resolve()
    binary = validate_options(workspace, adapter=adapter, target=target, timeout=timeout)
    if not reports._identifier(run_id, reports.RUN_ID):
        raise ValueError("Invalid factory run identifier")
    factory_git.require_local_git()
    project = reports._local(state.home(), "projects", state.project_key(workspace))
    if project.resolve().is_relative_to(workspace):
        raise ValueError("Promotion requires a state directory outside the checkout")
    if not state.project_locked(workspace) or state._lock_holder(project / "lock").get("pid") != os.getpid():
        raise RuntimeError("Promotion requires the project lock")
    path = reports._local(project, "runs", run_id, "promotion.json")
    archive, candidate = _artifact(workspace, project, run_id)
    identity = {**candidate, "adapter": adapter, "target": target}
    record = _resume(path, identity)
    while record["status"] in _NEXT:
        stage = _NEXT[record["status"]]
        receipt = reports._local(path.parent, f"{stage}.receipt.json")
        pending = record.get("pending")
        if not pending:
            if receipt.exists():
                raise ValueError(f"Unexpected {receipt.name} before dispatch")
            if stage != "deploy" and _artifact(workspace, project, run_id) != (archive, candidate):
                raise RuntimeError("Local delivery changed during promotion")
            if validate_options(workspace, adapter=adapter, target=target, timeout=timeout) != binary:
                raise RuntimeError("Delivery executable changed during promotion")
            record["pending"] = stage
            state.write_json_atomic(path, record)
        try:
            if pending == "health":
                raise RuntimeError("interrupted")
            if pending:
                if not receipt.exists():
                    raise RuntimeError(record.get("error", "interrupted"))
                result = _receipt(local._read(receipt), stage, identity)
            else:
                result = _execute(binary, stage, archive, identity, timeout)
        except RuntimeError as exc:
            if stage != "health":
                record["error"] = str(exc)
                state.write_json_atomic(path, record)
                raise RuntimeError(f"Unconfirmed {stage} ({exc}). Reconcile and supply {receipt.name}") from None
            record.update(status="health_failed", healthError=str(exc))
        else:
            record["receipts"][stage] = result
            record["status"] = _DONE[stage]
        record.pop("pending")
        record.pop("error", None)
        state.write_json_atomic(path, record)
    if record["status"] == "rolled_back":
        raise RuntimeError(f"Delivery health check failed ({record.get('healthError')}). Rollback confirmed")
    return record
