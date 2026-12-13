"""Reproduce project verification failures and derive revision-bound repair requirements."""

from __future__ import annotations

import hashlib
import json
import re
import time
from contextlib import nullcontext
from pathlib import Path
from typing import Optional

import autopilot
import autopilot_state as state
import factory_git
import work_queue


_NO_TESTS = re.compile(
    r"ran (?:zero|0) tests?\b|no tests? (?:ran|found|collected|specified)|no test (?:files|suites)"
    r"|collected 0 items?\b|^# tests 0\b|^running 0 tests\b",
    re.IGNORECASE | re.MULTILINE,
)
_RAN_TESTS = re.compile(
    r"^(?:running [1-9]\d* tests?\b|# tests [1-9]\d*\b|--- FAIL: |ok\s+\S+\s+|ran [1-9]\d* tests?\b)",
    re.IGNORECASE | re.MULTILINE,
)
_ENVIRONMENT = re.compile(
    r"command not found|: not found\b|cannot execute|no such file or directory|permission denied"
    r"|operation not permitted|access denied|no space left|read-only file system|out of memory"
    r"|no module named|modulenotfounderror|importerror:|cannot find (?:module|package|type definition)"
    r"|module not found|node_modules (?:missing|is missing)|missing (?:dependency|dependencies|script)"
    r"|err_pnpm_|no matching distribution|could not resolve|failed to download|network is unreachable"
    r"|connection (?:refused|reset|timed out)|timed out|econnrefused|econnreset|enotfound|eai_again"
    r"|(?:missing|required|unset) environment variable|environment variable .* (?:required|not set)"
    r"|(?:missing|invalid) (?:credentials|configuration|config|api key)|authentication failed"
    r"|unknown (?:option|argument|command)|unrecognized arguments?|^usage: |^error collecting ",
    re.IGNORECASE | re.MULTILINE,
)
_SOURCE = re.compile(r"(?:[\w-]+/)*[\w.-]+\.(?:py|[cm]?[jt]sx?|go|rs|sh|rb|java|kt|cs|php|c|cpp)")
_STEP = re.compile(r"(?:detected|step-[1-9][0-9]*)")
_SIGNATURE = re.compile(r"sha256:[0-9a-f]{64}")
_SYMPTOMS = {
    "assertion failure": re.compile(r"\b(?:AssertionError|ERR_ASSERTION|assertion failed)\b", re.IGNORECASE),
    "syntax error": re.compile(r"\bSyntaxError\b"),
    "test failure": re.compile(r"^(?:FAIL(?:ED)?:? |--- FAIL: |not ok )", re.MULTILINE),
}


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _verify_digest(steps: list[dict]) -> str:
    return _digest([(step["id"], step["argv"]) for step in steps])


def _preparation(argv: list[str]) -> bool:
    return argv[:2] in (["pnpm", "install"], ["pnpm", "i"])


def _snapshot_path(workspace: Path) -> Path:
    from factory_reports import _local

    root = _local(state.home().resolve(), "projects", state.project_key(workspace))
    if root == workspace or workspace in root.parents:
        raise ValueError("Set ZEROBOT_HOME outside the project for discovery.")
    _local(root, "lock")
    _local(root, "worktrees")
    return _local(root, "discovery.json")


def _source(checkout: Path, argv: list[str], tail: str) -> str:
    frames = re.findall(r'File "\./([^"]+)", line \d+', tail)
    reports = re.findall(r"^(?:FAILED |FAIL +)?(?:\./)?([\w./-]+)(?:::|:\d+)", tail, re.MULTILINE)
    for candidate in [*reversed(frames), *reports, *argv]:
        name = candidate.removeprefix("./")
        if len(name) > 160 or not _SOURCE.fullmatch(name):
            continue
        if re.search(r"secret|password|credential|(?:sk-|gh[pousr]_|github_pat_)[\w-]{10,}", name, re.I):
            continue
        if state.git(checkout, ["ls-files", "--error-unmatch", "--", name], check=False).returncode == 0:
            return name
    return ""


def verification_blocker(check: dict) -> str:
    """Return a safe user-facing reason when the check cannot establish a product failure."""
    result = check["result"]
    tail = re.sub(r"\x1b\[[0-9;]*m", "", check["tail"])
    code = result["exitCode"]
    if result["timedOut"] or code == 124:
        return "Verification timed out."
    if (_NO_TESTS.search(tail) and not _RAN_TESTS.search(tail)) or (code == 5 and "pytest" in result["argv"]):
        return "Verification found zero tests."
    if not result["passed"] and (code <= 0 or code >= 125 or _ENVIRONMENT.search(tail) or _preparation(result["argv"])):
        return "Check the verification environment, dependencies and command configuration."
    return ""


def _evidence(checkout: Path, check: dict) -> dict:
    result = check["result"]
    evidence = {key: value for key, value in result.items() if key != "argv"}
    blocker = verification_blocker(check)
    if blocker:
        evidence["blocker"] = blocker
    elif not result["passed"]:
        normalized = re.sub(r"\b\d+(?:\.\d+)?(?:ms|s| seconds?)\b|0x[0-9a-f]{6,}", "#", check["tail"])
        evidence["failureSignature"] = "sha256:" + _digest([result["id"], result["exitCode"], normalized])
        evidence["source"] = _source(checkout, result["argv"], check["tail"])
        evidence["symptom"] = next((name for name, pattern in _SYMPTOMS.items() if pattern.search(normalized)), "")
    return evidence


def _requirement(commit: str, verify_digest: str, failures: list[dict]) -> dict:
    observations = []
    for failure in failures:
        step, code, source, symptom = failure["id"], failure["exitCode"], failure["source"], failure["symptom"]
        if not (_STEP.fullmatch(step) and type(code) is int and 0 < code < 124
                and _SIGNATURE.fullmatch(failure["failureSignature"])
                and (symptom == "" or symptom in _SYMPTOMS)
                and (source == "" or (len(source) <= 160 and _SOURCE.fullmatch(source)))):
            raise ValueError("Invalid discovery evidence.")
        location = f" in {source}" if source else ""
        observations.append(f"{(symptom or 'failure').capitalize()}{location} during {step} (exit {code})")
    signature = "sha256:" + _digest([failure["failureSignature"] for failure in failures])
    digest = _digest([commit, verify_digest, signature])
    criteria = [
        "Reproduce the failing behavior at the recorded base and retain regression coverage for it.",
        "All configured verification steps must pass on a clean candidate without weakening or skipping checks.",
    ]
    goal = (
        f"Diagnose and fix the behavior that failed twice on isolated checkouts of {commit[:12]}. "
        + ". ".join(observations) + ". " + " ".join(criteria)
    )
    return {
        "id": digest[:24], "itemId": f"discovery:{digest[:24]}", "digest": digest, "baseCommit": commit,
        "goal": goal, "priority": 0, "acceptanceCriteria": criteria, "failureSignature": signature,
        "stepId": failures[0]["id"], "verifyDigest": verify_digest, "verify": [],
    }


def load_discovered(workspace: Path, base_commit: str) -> list[dict]:
    """Read only the last reproducible finding on the requested revision, without executable commands."""
    from factory_reports import _check_file

    path = _snapshot_path(workspace.resolve())
    try:
        _check_file(path)
        record = work_queue._parse_json(path.read_bytes(), "discovery.json")
    except FileNotFoundError:
        return []
    if record.get("outcome") != "discovered" or record.get("baseCommit") != base_commit:
        return []
    try:
        factory_git._require_sha(base_commit)
        first, second = record["attempts"]
        failures = [check for check in first if not check["passed"]]
        repeated = [check for check in second if not check["passed"]]
        signatures = [check["failureSignature"] for check in failures]
        if (not failures or not re.fullmatch(r"[0-9a-f]{64}", record["verifyDigest"])
                or signatures != [check["failureSignature"] for check in repeated]):
            raise ValueError("Invalid discovery evidence.")
        item = _requirement(base_commit, record["verifyDigest"], failures)
        if record["items"] != [item]:
            raise ValueError("Discovery requirement differs from its evidence.")
    except (TypeError, KeyError, RuntimeError, ValueError) as exc:
        raise ValueError("Invalid discovery.json. Run discovery again.") from exc
    return [item]


def _detect(checkout: Path, timeout: float) -> Optional[list[dict]]:
    for name in ("pyproject.toml", "package.json", "Makefile", "test_harness.py", "tests/python/test_harness.py"):
        work_queue._confined(checkout, checkout / name, name)
    try:
        steps = autopilot.detect_verify_steps(checkout, timeout)
    except (TypeError, AttributeError, UnicodeDecodeError) as exc:
        raise ValueError("Invalid verification manifest. Check the project configuration.") from exc
    if steps and steps[0]["argv"] == ["npm", "test"]:
        steps[0]["argv"] = ["pnpm", "test"]
    return steps


def verified_item(
    workspace: Path, item: dict, verify: Optional[list[str]] = None, verify_timeout: float = 300,
) -> dict:
    """Bind an outstanding finding to fresh trusted steps, never to argv from a journal."""
    workspace = workspace.resolve()
    commit = item.get("baseCommit")
    if not commit or load_discovered(workspace, commit) != [item]:
        raise ValueError("Discovery changed. Run discovery again.")
    steps = verified_steps(workspace, commit, item["verifyDigest"], verify, verify_timeout)
    return {**item, "verify": steps}


def verified_steps(
    workspace: Path, commit: str, digest: str, verify: Optional[list[str]], verify_timeout: float,
) -> list[dict]:
    """Reconstruct the check set from the caller or pinned checkout for a clean or failing scan."""
    steps = autopilot.parse_verify_steps(verify or [], verify_timeout)
    if not steps:
        path = state.run_paths(workspace, state.new_run_id())["worktree"].resolve()
        with factory_git.task_checkout(workspace, path, commit) as checkout:
            steps = _detect(checkout, verify_timeout)
    if not steps or _verify_digest(steps) != digest:
        raise ValueError("Verification changed. Repeat discovery with the current --verify options.")
    return steps


def _scan(
    workspace: Path, report: dict, steps: list[dict], timeout: float, deadline: float, measure: bool = False,
) -> tuple[str, str]:
    commit = report["baseCommit"]
    path = state.run_paths(workspace, report["runId"])["worktree"].resolve()
    for number in (1, 2):
        if state.stop_requested(workspace):
            return "stopped", "Discovery is stopped."
        with factory_git.task_checkout(workspace, path.with_name(f"{path.name}-scan-{number}"), commit) as checkout:
            steps = steps or _detect(checkout, timeout)
            if not steps or all(_preparation(step["argv"]) for step in steps):
                return "refused", "No verification steps detected. Supply --verify."
            report["verifyDigest"] = _verify_digest(steps)
            tree = state.git(checkout, ["rev-parse", "HEAD^{tree}"]).stdout.strip()
            attempt = []
            report["attempts"].append(attempt)
            for step in steps:
                if state.stop_requested(workspace):
                    return "stopped", "Discovery is stopped."
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return "inconclusive", "Discovery reached --max-minutes."
                check = autopilot.run_step({**step, "timeoutSec": min(timeout, remaining)}, checkout)
                factory_git.check_position(checkout, "", commit)
                state.check_candidate(checkout, tree)
                attempt.append(_evidence(checkout, check))
                if state.stop_requested(workspace):
                    return "stopped", "Discovery is stopped."
                if "blocker" in attempt[-1]:
                    return "inconclusive", attempt[-1]["blocker"]
                if measure and _preparation(step["argv"]):
                    attempt[-1]["setup"] = True
                elif measure and check["result"]["passed"]:
                    from factory_evaluation import _measurement

                    try:
                        metrics = _measurement(check)
                    except ValueError:
                        return "inconclusive", "Invalid benchmark. Supply one complete 00BOT_METRICS record."
                    if metrics:
                        attempt[-1]["metrics"] = metrics
        if time.monotonic() >= deadline:
            return "inconclusive", "Discovery reached --max-minutes."
        failures = [check for check in attempt if not check["passed"]]
        if number == 1:
            if not failures:
                return "clean", "All verification steps passed."
            original = [check["failureSignature"] for check in failures]
        elif original != [check["failureSignature"] for check in failures]:
            return "inconclusive", "The failure did not reproduce on a fresh checkout."
    report["items"] = [_requirement(commit, report["verifyDigest"], failures)]
    return "discovered", "Verification reproduced the same failure on two clean checkouts."


def discover(
    workspace: Path, *, verify: Optional[list[str]] = None, verify_timeout: float = 300,
    max_minutes: float = 30, base: str = "HEAD", measure: bool = False, _lock_held: bool = False,
) -> dict:
    """Scan a committed revision and atomically replace the project's active discovery snapshot."""
    workspace = workspace.resolve()
    report = {
        "schemaVersion": 1, "workflow": "discovery", "runId": state.new_run_id(), "startedAt": state.now_iso(),
        "baseCommit": None, "items": [], "attempts": [], "record": None,
    }
    try:
        factory_git.require_local_git()
        if not workspace.is_dir() or not base.strip() or base.startswith("-"):
            raise ValueError("Invalid discovery workspace or Git base.")
        path = _snapshot_path(workspace)
        autopilot.validate_limits("verify-only", max_minutes=max_minutes)
        deadline = time.monotonic() + max_minutes * 60
        try:
            steps = autopilot.parse_verify_steps(verify or [], verify_timeout)
        except ValueError as exc:
            raise ValueError("Invalid --verify command or --verify-timeout.") from exc
        lock = nullcontext() if _lock_held else state.project_lock(workspace, report["runId"], stale_after_sec=600)
        with lock:
            report["baseCommit"] = state.resolve_base(workspace, base)
            outcome, reason = _scan(workspace, report, steps, verify_timeout, deadline, measure and bool(verify))
            report.update(outcome=outcome, reason=reason, finishedAt=state.now_iso())
            if outcome in ("clean", "discovered", "inconclusive"):
                report["record"] = f"$ZEROBOT_HOME/{state.state_relative(path)}"
                state.write_json_atomic(path, report)
    except state.LockHeld:
        report.update(outcome="refused", reason="Another run holds this project’s lock.")
    except ValueError as exc:
        from factory_review import scrub

        report.update(outcome="refused", reason=scrub(str(exc), keep_examples=False)[:512], items=[], record=None)
    except (RuntimeError, OSError):
        report.update(outcome="error", reason="Could not complete isolated verification or save its evidence.",
                      items=[], record=None)
    return report
