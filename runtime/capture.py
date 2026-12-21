"""Capture verifiable web page evidence: step screenshots, a video and digest records.

Media stays under `$ZEROBOT_HOME/projects/<key>/captures/<run-id>/`. The record written
into the project keeps file names, SHA-256 digests and byte counts only. A failing
baseline and a passing candidate on the same plan at two clean, different commits are
the reproducible evidence of a fix.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import shutil
import signal
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit

import autopilot_state as state

KIND = "00bot-capture"
ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
ACTIONS: Dict[str, Tuple[str, ...]] = {
    "goto": ("url",),
    "click": ("selector",),
    "fill": ("selector", "value"),
    "press": ("selector", "key"),
    "waitFor": ("selector",),
    "expectText": ("selector", "text"),
    "expectVisible": ("selector",),
    "expectUrl": ("url",),
}
PLAN_FIELDS = {
    "$schema",
    "schemaVersion",
    "id",
    "baseUrl",
    "viewport",
    "stepTimeoutMs",
    "video",
    "steps",
}
PHASES = ("baseline", "candidate", "check")
RECORD_DIRS = (".factgate/captures", ".00bot/captures")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
DEFAULT_VIEWPORT = {"width": 1280, "height": 720}
DEFAULT_STEP_TIMEOUT_MS = 10_000
MAX_STEPS = 100
MAX_FIELD_CHARS = 1000
MAX_MESSAGE_CHARS = 300
PREFLIGHT_TIMEOUT_SEC = 60
RUN_OVERHEAD_SEC = 60

RunnerResult = Tuple[Optional[Dict[str, Any]], str]


class CaptureRefused(ValueError):
    """The plan, host or arguments are invalid; nothing was started."""


# ---------------------------------------------------------------------------
# Plan


def _inside(workspace: Path, relative: str, label: str) -> Path:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise CaptureRefused(f"{label} must be a project-relative path")
    path = (workspace / relative).resolve()
    if not path.is_relative_to(workspace):
        raise CaptureRefused(f"{label} must stay inside the project: {relative}")
    return path


def _text(value: Any, source: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaptureRefused(f"{source}: expected a non-empty string")
    if len(value) > MAX_FIELD_CHARS:
        raise CaptureRefused(f"{source}: longer than {MAX_FIELD_CHARS} characters")
    return value


def _int(value: Any, low: int, high: int, source: str) -> int:
    is_int = isinstance(value, int) and not isinstance(value, bool)
    if not is_int or not low <= value <= high:
        raise CaptureRefused(f"{source}: expected an integer from {low} to {high}")
    return value


def _kebab_id(value: Any, source: str) -> str:
    if not isinstance(value, str) or not ID.match(value):
        raise CaptureRefused(f"{source}: expected kebab-case such as login-error")
    return value


def _base_url(plan: Dict[str, Any], source: str) -> str:
    base = _text(plan.get("baseUrl"), f"{source}.baseUrl")
    parts = urlsplit(base)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise CaptureRefused(f"{source}.baseUrl: expected an http or https URL")
    return base


def _viewport(plan: Dict[str, Any], source: str) -> Dict[str, int]:
    viewport = plan.get("viewport", DEFAULT_VIEWPORT)
    if not isinstance(viewport, dict) or set(viewport) != {"width", "height"}:
        raise CaptureRefused(f"{source}.viewport: expected width and height")
    return {
        "width": _int(viewport["width"], 320, 3840, f"{source}.viewport.width"),
        "height": _int(viewport["height"], 240, 2160, f"{source}.viewport.height"),
    }


def _step(step: Any, where: str, seen: set) -> Dict[str, str]:
    """Validate one step; `seen` collects step ids to reject duplicates."""
    if not isinstance(step, dict):
        raise CaptureRefused(f"{where}: expected an object")
    step_id = _kebab_id(step.get("id"), f"{where}.id")
    if step_id in seen:
        raise CaptureRefused(f"{where}.id: duplicate step id {step_id}")
    seen.add(step_id)
    action = step.get("action")
    if action not in ACTIONS:
        expected = ", ".join(ACTIONS)
        raise CaptureRefused(f"{where}.action: expected one of {expected}")
    required = ACTIONS[action]
    unused = [key for key in step if key not in ("id", "action", *required)]
    if unused:
        raise CaptureRefused(f"{where}.{unused[0]}: not used by {action}")
    clean = {"id": step_id, "action": action}
    clean.update({key: _text(step.get(key), f"{where}.{key}") for key in required})
    return clean


def _steps(plan: Dict[str, Any], source: str) -> List[Dict[str, str]]:
    steps = plan.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        raise CaptureRefused(f"{source}.steps: expected 1 to {MAX_STEPS} steps")
    seen: set = set()
    return [
        _step(step, f"{source}.steps[{index}]", seen)
        for index, step in enumerate(steps)
    ]


def _check_header(plan: Any, source: str) -> None:
    if not isinstance(plan, dict):
        raise CaptureRefused(f"{source}: expected a JSON object")
    unknown = [key for key in plan if key not in PLAN_FIELDS]
    if unknown:
        raise CaptureRefused(f"{source}.{unknown[0]}: unknown field")
    version = plan.get("schemaVersion")
    if version != 1 or isinstance(version, bool):
        raise CaptureRefused(f"{source}.schemaVersion: expected 1")


def validate_plan(plan: Any, source: str) -> Dict[str, Any]:
    """Return the plan with defaults applied, or raise CaptureRefused naming the
    file and field."""
    _check_header(plan, source)
    plan_id = _kebab_id(plan.get("id"), f"{source}.id")
    timeout = _int(
        plan.get("stepTimeoutMs", DEFAULT_STEP_TIMEOUT_MS),
        1000,
        120_000,
        f"{source}.stepTimeoutMs",
    )
    video = plan.get("video", True)
    if not isinstance(video, bool):
        raise CaptureRefused(f"{source}.video: expected true or false")
    return {
        "schemaVersion": 1,
        "id": plan_id,
        "baseUrl": _base_url(plan, source),
        "viewport": _viewport(plan, source),
        "stepTimeoutMs": timeout,
        "video": video,
        "steps": _steps(plan, source),
    }


def load_plan(workspace: Path, plan_ref: str) -> Tuple[Dict[str, Any], str, str]:
    """Return (plan, project-relative path, digest)."""
    workspace = workspace.resolve()
    path = _inside(workspace, plan_ref, "--plan")
    if not path.is_file():
        raise CaptureRefused(f"--plan: {plan_ref} does not exist")
    relative = path.relative_to(workspace).as_posix()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        problem = exc.__class__.__name__
        raise CaptureRefused(f"{relative}: invalid JSON ({problem})") from None
    plan = validate_plan(raw, relative)
    return plan, relative, plan_digest(plan)


def plan_digest(plan: Dict[str, Any]) -> str:
    canonical = json.dumps(
        plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Host boundary


def normalize_hosts(hosts: Optional[List[str]]) -> List[str]:
    clean = []
    for host in hosts or []:
        value = str(host).strip().lower().strip("[]")
        has_port = ":" in value and not _is_ip(value)
        if not value or "/" in value or has_port:
            raise CaptureRefused(
                "--allow-host expects a host name such as staging.example.test, "
                f"not {host!r}"
            )
        clean.append(value)
    return clean


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def host_allowed(url: str, allow_hosts: List[str]) -> bool:
    parts = urlsplit(url)
    if parts.scheme in ("data", "blob", "about"):
        return True
    if parts.scheme not in ("http", "https", "ws", "wss") or not parts.hostname:
        return False
    host = parts.hostname.lower()
    local = host in LOCAL_HOSTS or host.endswith((".localhost", ".test"))
    return local or host in allow_hosts


def check_hosts(plan: Dict[str, Any], allow_hosts: List[str]) -> None:
    base = plan["baseUrl"]
    if not host_allowed(base, allow_hosts):
        raise CaptureRefused(
            f"baseUrl host {urlsplit(base).hostname} is outside the capture "
            "boundary; use a local host or pass --allow-host for a test host "
            "you control"
        )
    for step in plan["steps"]:
        is_goto = step["action"] == "goto"
        if is_goto and not host_allowed(urljoin(base, step["url"]), allow_hosts):
            raise CaptureRefused(
                f"step {step['id']} navigates outside the capture boundary"
            )


# ---------------------------------------------------------------------------
# Runner process


def _runner_argv() -> List[str]:
    node = shutil.which("node")
    if not node:
        raise FileNotFoundError("node")
    return [node, str(Path(__file__).with_name("capture_runner.mjs"))]


def _stop(proc: subprocess.Popen) -> None:
    """Kill the runner and the browser it started, then reap them."""
    if os.name != "posix":
        proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # The group already exited between the timeout and the kill.
    proc.communicate()


def _parse_result(out: bytes, returncode: int) -> RunnerResult:
    """The runner prints one JSON object as its last line."""
    lines = out.decode("utf-8", errors="replace").strip().splitlines()
    try:
        result = json.loads(lines[-1]) if lines else None
    except ValueError:
        result = None
    if not isinstance(result, dict):
        return None, f"the capture runner exited {returncode} without a result"
    if "error" in result:
        error = str(result["error"])[:MAX_MESSAGE_CHARS]
        return None, f"the capture runner failed: {error}"
    return result, ""


def _call_runner(spec: Dict[str, Any], cwd: Path, timeout_sec: float) -> RunnerResult:
    """Run the browser driver without a shell; return (result, problem)."""
    try:
        argv = _runner_argv()
    except FileNotFoundError:
        return None, "Node.js is not on PATH"
    try:
        # Its own session lets a timeout kill the runner and its browser together.
        # Python ignores start_new_session on Windows.
        proc = subprocess.Popen(
            argv,
            cwd=str(cwd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            start_new_session=True,
        )
    except OSError as exc:
        name = exc.__class__.__name__
        return None, f"the capture runner could not start ({name})"
    try:
        out, _ = proc.communicate(json.dumps(spec).encode("utf-8"), timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        _stop(proc)
        return None, f"the capture runner timed out after {int(timeout_sec)} s"
    return _parse_result(out, proc.returncode)


def preflight(
    workspace: Path,
    plan_ref: Optional[str] = None,
    allow_hosts: Optional[List[str]] = None,
) -> Dict[str, Any]:
    workspace = workspace.resolve()
    reasons: List[str] = []
    if plan_ref:
        plan, _, _ = load_plan(workspace, plan_ref)
        try:
            check_hosts(plan, normalize_hosts(allow_hosts))
        except CaptureRefused as exc:
            reasons.append(str(exc))
    spec = {"mode": "preflight", "workspace": str(workspace)}
    result, problem = _call_runner(spec, workspace, PREFLIGHT_TIMEOUT_SEC)
    if problem:
        reasons.append(problem)
    report: Dict[str, Any] = {"kind": f"{KIND}/preflight"}
    if result:
        found = result.get("reasons", [])
        reasons.extend(str(reason)[:MAX_MESSAGE_CHARS] for reason in found)
        report["tool"] = _tool(result)
    report["ready"] = not reasons
    report["status"] = "ready" if not reasons else "blocked"
    report["reasons"] = [_scrub(reason, workspace) for reason in reasons]
    return report


def _tool(result: Dict[str, Any]) -> Dict[str, Any]:
    return {"playwright": result.get("playwright"), "browser": result.get("browser")}


# ---------------------------------------------------------------------------
# Records


def _scrub(text: str, *paths: Path) -> str:
    for path in (*paths, state.home(), Path.home()):
        for variant in {str(path), os.path.realpath(path)}:
            if variant and variant != "/":
                text = text.replace(variant, "<path>")
    return text


def file_digest(path: Path) -> Dict[str, Any]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
    return {"file": path.name, "sha256": digest.hexdigest(), "bytes": size}


def revision(workspace: Path) -> Dict[str, Any]:
    head = state.git(
        workspace, ["rev-parse", "--verify", "--quiet", "HEAD"], check=False
    )
    commit = head.stdout.strip() if head.returncode == 0 else None
    if not commit:
        return {"commit": None, "dirty": None}
    excludes = [f":(exclude){folder}" for folder in RECORD_DIRS]
    status = state.git(
        workspace, ["status", "--porcelain", "--", ".", *excludes], check=False
    )
    return {"commit": commit, "dirty": bool(status.stdout.strip())}


def record_dir(workspace: Path, plan_id: str) -> Path:
    uses_factgate = (workspace / "factgate.config.json").is_file()
    base = RECORD_DIRS[0] if uses_factgate else RECORD_DIRS[1]
    return workspace / base / plan_id


def media_dir(workspace: Path, run_id: str) -> Path:
    return state.project_dir(workspace) / "captures" / run_id


def _blocked(record: Dict[str, Any], reasons: List[str]) -> Dict[str, Any]:
    record.update(
        finishedAt=state.now_iso(),
        outcome="blocked",
        failedStep=None,
        reasons=reasons or ["capture did not run"],
        steps=[],
        blockedRequests=0,
    )
    return record


def _step_entry(step: Dict[str, Any], out_dir: Path, workspace: Path) -> Dict[str, Any]:
    """Keep the runner's step result, replacing the screenshot with its digest."""
    entry = {"id": step["id"], "action": step["action"], "status": step["status"]}
    if "durationMs" in step:
        entry["durationMs"] = int(step["durationMs"])
    if step.get("error"):
        error = _scrub(str(step["error"]), workspace, out_dir)
        entry["error"] = error[:MAX_MESSAGE_CHARS]
    shot = out_dir / step["screenshot"] if step.get("screenshot") else None
    if shot and shot.is_file() and shot.parent == out_dir:
        entry["screenshot"] = file_digest(shot)
    elif step["status"] != "not-run":
        entry["screenshotMissing"] = True
    return entry


def _finished(
    record: Dict[str, Any],
    plan: Dict[str, Any],
    result: Dict[str, Any],
    steps: List[Dict[str, Any]],
) -> Dict[str, Any]:
    failed = next((step["id"] for step in steps if step["status"] == "fail"), None)
    passed = all(step["status"] == "pass" for step in steps)
    complete = len(steps) == len(plan["steps"]) and passed
    record.update(
        finishedAt=state.now_iso(),
        outcome="pass" if complete else "fail",
        failedStep=failed,
        reasons=[],
        steps=steps,
        blockedRequests=int(result.get("blockedRequests", 0)),
    )
    return record


def _attach_video(
    record: Dict[str, Any], plan: Dict[str, Any], result: Dict[str, Any], out_dir: Path
) -> None:
    video = out_dir / "video.webm"
    if result.get("video") and video.is_file():
        record["video"] = file_digest(video)
    elif plan["video"]:
        record["reasons"].append("video was requested but not produced")


def _runner_spec(
    workspace: Path, plan: Dict[str, Any], out_dir: Path, hosts: List[str]
) -> Dict[str, Any]:
    fields = ("baseUrl", "viewport", "stepTimeoutMs", "video", "steps")
    spec = {"mode": "capture", "workspace": str(workspace), "outDir": str(out_dir)}
    spec.update({key: plan[key] for key in fields})
    spec["allowHosts"] = hosts
    return spec


def _start_record(
    workspace: Path, plan: Dict[str, Any], plan_path: str, digest: str, phase: str
) -> Dict[str, Any]:
    return {
        "schemaVersion": 1,
        "kind": KIND,
        "planId": plan["id"],
        "plan": plan_path,
        "planDigest": digest,
        "phase": phase,
        "runId": state.new_run_id(),
        "startedAt": state.now_iso(),
        "revision": revision(workspace),
    }


def _capture(
    workspace: Path,
    plan: Dict[str, Any],
    record: Dict[str, Any],
    hosts: List[str],
) -> Dict[str, Any]:
    """Run the browser for a record whose preflight passed; return it finished."""
    out_dir = media_dir(workspace, record["runId"])
    spec = _runner_spec(workspace, plan, out_dir, hosts)
    budget = len(plan["steps"]) * 2 * plan["stepTimeoutMs"] / 1000 + RUN_OVERHEAD_SEC
    result, problem = _call_runner(spec, workspace, budget)
    if result is None or result.get("blocked"):
        found = [problem] if problem else (result or {}).get("reasons", [])
        reasons = [_scrub(str(reason), workspace, out_dir) for reason in found]
        return _blocked(record, reasons)
    steps = [_step_entry(step, out_dir, workspace) for step in result.get("steps", [])]
    _finished(record, plan, result, steps)
    _attach_video(record, plan, result, out_dir)
    record["tool"] = _tool(result)
    return record


def run_capture(
    workspace: Path,
    plan_ref: str,
    phase: str = "check",
    allow_hosts: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Run one plan and write its record.

    Returns the record plus `recordPath` (project-relative)."""
    workspace = workspace.resolve()
    if phase not in PHASES:
        raise CaptureRefused(f"--phase must be one of {', '.join(PHASES)}")
    plan, plan_path, digest = load_plan(workspace, plan_ref)
    hosts = normalize_hosts(allow_hosts)
    check_hosts(plan, hosts)
    record = _start_record(workspace, plan, plan_path, digest, phase)
    media_dir(workspace, record["runId"]).mkdir(parents=True, exist_ok=False)
    check = preflight(workspace)
    if not check["ready"]:
        _blocked(record, check["reasons"])
    else:
        record["tool"] = check.get("tool", {})
        _capture(workspace, plan, record, hosts)
    return _write_record(workspace, record)


def _write_record(workspace: Path, record: Dict[str, Any]) -> Dict[str, Any]:
    run_id = record["runId"]
    media = state.state_relative(media_dir(workspace, run_id))
    record["media"] = f"$ZEROBOT_HOME/{media}"
    path = record_dir(workspace, record["planId"]) / f"{run_id}.json"
    state.write_json_atomic(path, record)
    return {**record, "recordPath": path.relative_to(workspace).as_posix()}


def read_record(workspace: Path, record_ref: str) -> Dict[str, Any]:
    workspace = workspace.resolve()
    path = _inside(workspace, record_ref, "record")
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        problem = exc.__class__.__name__
        raise CaptureRefused(
            f"{record_ref}: cannot read the capture record ({problem})"
        ) from None
    if not isinstance(record, dict) or record.get("kind") != KIND:
        raise CaptureRefused(f"{record_ref}: not a 00bot capture record")
    if record.get("schemaVersion") != 1:
        raise CaptureRefused(f"{record_ref}: not a 00bot capture record")
    return record


def _media_files(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    steps = record.get("steps", [])
    files = [
        step["screenshot"] for step in steps if isinstance(step.get("screenshot"), dict)
    ]
    if isinstance(record.get("video"), dict):
        files.append(record["video"])
    return files


def _media_status(folder: Path, entry: Dict[str, Any]) -> str:
    name = str(entry.get("file", ""))
    if not name or Path(name).name != name:
        return "invalid"
    path = folder / name
    if not path.is_file():
        return "missing"
    actual = file_digest(path)
    expected = (entry.get("sha256"), entry.get("bytes"))
    return "match" if (actual["sha256"], actual["bytes"]) == expected else "changed"


def _overall(statuses: set, has_files: bool) -> str:
    if statuses & {"changed", "invalid"}:
        return "changed"
    if "missing" in statuses:
        return "missing"
    return "verified" if has_files else "none"


def verify_media(workspace: Path, record: Dict[str, Any]) -> Dict[str, Any]:
    """Re-hash the local media named in a record."""
    folder = media_dir(workspace.resolve(), str(record.get("runId", "")))
    files = [
        {"file": str(entry.get("file", "")), "status": _media_status(folder, entry)}
        for entry in _media_files(record)
    ]
    statuses = {item["status"] for item in files}
    return {"media": _overall(statuses, bool(files)), "files": files}


def verify(workspace: Path, record_ref: str) -> Dict[str, Any]:
    record = read_record(workspace, record_ref)
    report = verify_media(workspace, record)
    return {
        "kind": f"{KIND}/verify",
        "record": record_ref,
        "runId": record.get("runId"),
        "ok": report["media"] == "verified",
        **report,
    }


def _outcome_reasons(baseline: Dict[str, Any], candidate: Dict[str, Any]) -> List[str]:
    reasons = []
    if baseline.get("planDigest") != candidate.get("planDigest"):
        reasons.append("plan-changed")
    if "blocked" in (baseline.get("outcome"), candidate.get("outcome")):
        reasons.append("blocked")
    if baseline.get("outcome") != "fail":
        reasons.append("baseline-did-not-fail")
    if candidate.get("outcome") != "pass":
        reasons.append("candidate-did-not-pass")
    return reasons


def _revision_reasons(revisions: List[Dict[str, Any]]) -> List[str]:
    """Both runs need known, clean and different commits."""
    reasons = []
    commits = [rev.get("commit") for rev in revisions]
    if not all(commits):
        reasons.append("unknown-revision")
    for rev in revisions:
        if rev.get("commit") and rev.get("dirty") is not False:
            reasons.append("dirty-revision")
            break
    if all(commits) and commits[0] == commits[1]:
        reasons.append("same-revision")
    return reasons


def compare(workspace: Path, baseline_ref: str, candidate_ref: str) -> Dict[str, Any]:
    """Derive whether two records prove a reproduced and fixed defect."""
    baseline = read_record(workspace, baseline_ref)
    candidate = read_record(workspace, candidate_ref)
    revisions = [record.get("revision") or {} for record in (baseline, candidate)]
    media = {
        "baseline": verify_media(workspace, baseline)["media"],
        "candidate": verify_media(workspace, candidate)["media"],
    }
    reasons = _outcome_reasons(baseline, candidate) + _revision_reasons(revisions)
    if "changed" in media.values():
        reasons.append("media-changed")
    return {
        "kind": f"{KIND}/compare",
        "verdict": "not-qualified" if reasons else "reproduced-and-fixed",
        "reasons": reasons,
        "planId": candidate.get("planId"),
        "baseline": {
            "record": baseline_ref,
            "commit": revisions[0].get("commit"),
            "outcome": baseline.get("outcome"),
            "failedStep": baseline.get("failedStep"),
        },
        "candidate": {
            "record": candidate_ref,
            "commit": revisions[1].get("commit"),
            "outcome": candidate.get("outcome"),
        },
        "media": media,
    }
