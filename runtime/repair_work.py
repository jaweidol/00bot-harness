"""Select active code repairs and verify them through the explicit FactGate runner."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path, PureWindowsPath
from typing import Optional

import agent_runners
import autopilot_state as state
import factgate_bridge

PHASES = ("targeted", "regression")
ELIGIBLE_STAGES = ("reported", "reproduced", "diagnosed")


def _inside(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative or relative.startswith(("~", "/", "\\")):
        raise ValueError("repair paths must be repository-relative")
    if PureWindowsPath(relative).drive or set(relative).intersection("\\\r\n\x00"):
        raise ValueError("invalid repair path")
    if {"..", ".git"}.intersection(Path(relative).parts):
        raise ValueError("repair paths must stay inside the project")
    path = root / relative
    if path.resolve() != path:
        raise ValueError("repair paths may not traverse symbolic links")
    return path


def _document(root: Path, relative: str) -> tuple[dict, str]:
    path = _inside(root, relative)
    if not path.is_file():
        raise ValueError(f"{relative} is missing from the checkout")
    try:
        content = path.read_bytes()
        data = json.loads(content.decode("utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError(f"could not read JSON from {relative}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{relative} must contain a JSON object")
    return data, hashlib.sha256(content).hexdigest()


def _repository(repair: dict) -> str:
    source = repair.get("candidate") or repair.get("baseline") or {}
    return source.get("repository", ".")


def _check_command(cwd: Path, argv: list[str]) -> None:
    _inside(cwd, argv[0])
    for argument in argv[1:]:
        if "\x00" in argument:
            raise ValueError("repair command arguments must not contain NUL")
        value = argument.partition("=")[2] if argument.startswith("-") else argument
        if value and ("/" in value or os.path.islink(cwd / value)):
            _inside(cwd, value)


def _steps(workspace: Path, repair: dict) -> list[dict]:
    import autopilot

    for ref in ("baseline", "candidate"):
        if ref in repair:
            _inside(workspace, repair[ref]["repository"])
    repository = _inside(workspace, _repository(repair))
    steps = []
    for phase in PHASES:
        for check in repair["phases"][phase]:
            cwd = _inside(repository, check.get("cwd", "."))
            if not cwd.is_dir():
                raise ValueError(f"{check['id']} needs an existing working directory")
            argv = autopilot._check_argv(check["command"], check["id"])
            _check_command(cwd, argv)
            steps.append({
                "id": check["id"],
                "argv": argv,
                "cwd": cwd.relative_to(workspace).as_posix(),
                "timeoutSec": check.get("timeoutMs", 120_000) / 1000,
            })
    return steps


def _directories(workspace: Path, config: dict) -> tuple[Path, Path]:
    paths = config.get("paths")
    if not isinstance(paths, dict) or not paths.get("repairs"):
        raise ValueError("factgate.config.json needs paths.repairs")
    repairs = _inside(workspace, paths["repairs"])
    if repairs == workspace:
        raise ValueError("paths.repairs needs a dedicated directory")
    default_runs = (repairs.parent / "repair-runs").relative_to(workspace).as_posix()
    runs = _inside(workspace, paths.get("repairRuns", default_runs))
    if runs == workspace or runs == repairs or repairs in runs.parents:
        raise ValueError("paths.repairRuns needs a dedicated directory outside paths.repairs")
    return repairs, runs


def load_repairs(workspace: Path) -> list[dict]:
    """Read the project's declared checks without running them or initializing FactGate."""
    workspace = workspace.resolve()
    if not _inside(workspace, factgate_bridge.CONFIG_FILE).exists():
        return []
    config, config_digest = _document(workspace, factgate_bridge.CONFIG_FILE)
    repairs, runs = _directories(workspace, config)

    items = []
    seen = set()
    for path in sorted(repairs.rglob("*.json")):
        relative = path.relative_to(workspace).as_posix()
        repair, digest = _document(workspace, relative)
        case_id = repair.get("id")
        if isinstance(case_id, str):
            if case_id in seen:
                raise ValueError(f"{relative} has a duplicate Repair Case id")
            seen.add(case_id)
        if repair.get("status") != "active" or repair.get("classification") != "code":
            continue
        if repair.get("stage") not in ELIGIBLE_STAGES:
            continue
        phases = repair.get("phases")
        if not isinstance(phases, dict) or not all(phases.get(phase) for phase in PHASES):
            continue
        if not factgate_bridge.validate_repair_case(workspace, path)["valid_schema"]:
            raise ValueError(f"{relative} failed FactGate repair validation")
        items.append({
            "itemId": f"repair:{case_id}",
            "goal": repair["title"],
            "digest": digest,
            "verify": _steps(workspace, repair),
            "casePath": relative,
            "configDigest": config_digest,
            "runsPath": runs.relative_to(workspace).as_posix(),
        })
    return sorted(items, key=lambda item: item["itemId"])


def _current_branch(worktree: Path) -> str:
    return state.git(worktree, ["symbolic-ref", "--quiet", "--short", "HEAD"]).stdout.strip()


def _authorized_case(worktree: Path, item: dict, head: str, branch: str, final: bool) -> dict:
    config, config_digest = _document(worktree, factgate_bridge.CONFIG_FILE)
    repair, digest = _document(worktree, item["casePath"])
    if config_digest != item["configDigest"] or digest != item["digest"]:
        raise ValueError("FactGate configuration or Repair Case changed after selection")
    repairs, runs = _directories(worktree, config)
    if repairs not in (worktree / item["casePath"]).parents or runs.relative_to(worktree).as_posix() != item["runsPath"]:
        raise ValueError("selected repair paths changed after selection")
    if item["itemId"] != f"repair:{repair['id']}" or _steps(worktree, repair) != item["verify"]:
        raise ValueError("selected repair checks changed after selection")
    repository = _inside(worktree, _repository(repair))
    if Path(state.git(repository, ["rev-parse", "--show-toplevel"]).stdout.strip()).resolve() != worktree:
        raise ValueError("repair repository must belong to the run worktree")
    if not branch.startswith("00bot/") or _current_branch(worktree) != branch or state.resolve_base(worktree, "HEAD") != head:
        raise RuntimeError("expected the original repair run branch and HEAD")
    protected = [factgate_bridge.CONFIG_FILE, item["casePath"], item["runsPath"]]
    status = ["--literal-pathspecs", "status", "--porcelain", "--untracked-files=all"]
    if state.git(worktree, status if final else [*status, "--", *protected]).stdout:
        raise RuntimeError("repair verification found unexpected worktree changes")
    return repair


def _step_result(worktree: Path, repository: str, check: dict, result: dict) -> dict:
    import autopilot

    step = {
        "id": result["checkId"],
        "argv": check["command"],
        "cwd": (Path(repository) / check.get("cwd", ".")).as_posix(),
        "passed": result["passed"],
        "exitCode": result["exitCode"],
        "timedOut": result["timedOut"],
        "durationMs": result["durationMs"],
        "stdout": {"sha256": result["stdoutSha256"], "bytes": result["stdoutBytes"]},
        "stderr": {"sha256": result["stderrSha256"], "bytes": result["stderrBytes"]},
    }
    tail = autopilot._sanitized_tail(result["stdout"].encode(), result["stderr"].encode(), worktree)
    return {"result": step, "tail": tail}


def _run_phase(
    worktree: Path, repair: dict, phase: str, record_path: Path, deadline: float, final: bool,
) -> Optional[tuple[dict, list[dict]]]:
    """Keep the original record out of the CLI's write path, then restore it on every exit."""
    if record_path.exists() and not record_path.is_file():
        raise ValueError(f"expected a regular {phase} repair record")
    record_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=record_path.parent, prefix=".00bot-") as scratch:
        temporary = Path(scratch) / "case.json"
        previous = Path(scratch) / "previous.json"
        state.write_json_atomic(temporary, repair)
        command = [
            os.environ.get("NODE_BIN", "node"), str(factgate_bridge.CLI_PATH), "-C", ".",
            "repair", "run", "./" + temporary.relative_to(worktree).as_posix(), "--phase", phase, "--json",
        ]
        if not final:
            command.append("--allow-dirty")
        if record_path.exists():
            record_path.replace(previous)
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            code, output, _, timed_out = agent_runners.run_argv(command, worktree, remaining)
            if timed_out:
                return None
            if code not in (0, 1) or not record_path.is_file():
                raise RuntimeError(f"FactGate could not execute the {phase} repair phase")
            payload = json.loads(output)
            record, _ = _document(worktree, record_path.relative_to(worktree).as_posix())
        finally:
            if previous.exists():
                previous.replace(record_path)
            else:
                record_path.unlink(missing_ok=True)

    checks = repair["phases"][phase]
    results = payload["results"]
    recorded = [{key: value for key, value in result.items() if key not in ("stdout", "stderr")} for result in results]
    expected = {
        "schemaVersion": 1, "caseId": repair["id"], "phase": phase, **repair["candidate"],
        "cleanWorktree": payload["cleanWorktree"], "startedAt": record.get("startedAt"),
        "finishedAt": record.get("finishedAt"), "passed": all(result["passed"] for result in results),
        "checks": recorded,
    }
    if record != expected or (final and not record["cleanWorktree"]):
        raise RuntimeError(f"inconsistent FactGate {phase} repair evidence")
    if [result["checkId"] for result in results] != [check["id"] for check in checks]:
        raise RuntimeError(f"incomplete FactGate {phase} repair evidence")
    return record, [
        _step_result(worktree, record["repository"], check, result) for check, result in zip(checks, results)
    ]


def _commit_records(worktree: Path, case_id: str, records: dict) -> None:
    paths = []
    for path, record in records.items():
        state.write_json_atomic(path, record)
        paths.append(path.relative_to(worktree).as_posix())
    state.git(worktree, ["--literal-pathspecs", "add", "--force", "--", *paths])
    identity = [] if state.git(worktree, ["config", "user.email"], check=False).stdout.strip() else state.FALLBACK_AUTHOR
    state.git(worktree, [
        "--literal-pathspecs", *identity, "commit", "--quiet", "--only",
        "-m", f"00bot: record {case_id} targeted and regression checks", "--", *paths,
    ])


def verify_repair(worktree: Path, item: dict, deadline: float, *, final: bool) -> list[dict]:
    """Bind a temporary case to HEAD. Commit only passing, clean final records."""
    worktree = worktree.resolve()
    head = item.get("runCommit") or state.resolve_base(worktree, "HEAD")
    branch = item.get("runBranch") or _current_branch(worktree)
    repair = _authorized_case(worktree, item, head, branch, final)
    repair["candidate"] = {"repository": _repository(repair), "commit": head}
    executed = []
    records = {}
    for phase in PHASES:
        record_path = _inside(worktree, f"{item['runsPath']}/{repair['id']}/{phase}.json")
        try:
            result = _run_phase(worktree, repair, phase, record_path, deadline, final)
        except (OSError, KeyError, TypeError) as exc:
            raise RuntimeError(f"could not collect {phase} repair evidence") from exc
        _authorized_case(worktree, item, head, branch, final)
        if result is None:
            return executed
        records[record_path], steps = result
        executed.extend(steps)
    if final and all(record["passed"] for record in records.values()):
        if time.monotonic() >= deadline:
            raise RuntimeError("run deadline reached before committing repair records")
        _commit_records(worktree, repair["id"], records)
    return executed
