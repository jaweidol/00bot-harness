"""Draft and run explicitly approved, project-local verification recipes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

import autopilot
import autopilot_state as state
import capture
import factory_discovery
import work_queue

MAX_BYTES = 256 * 1024
MAX_CHECKS = 32
MAX_ATTEMPTS = 100
STEP_FIELDS = {"id", "argv", "cwd", "timeoutSec"}
GOAL_FIELDS = {"repeat", "maxDurationMs", "stdoutSha256", "requiresService"}


def _read(root: Path, name: str) -> bytes:
    if not name or work_queue.INVALID_PATH.search(name):
        raise ValueError("Expected a project-relative file")
    path = root / name
    if not path.is_relative_to(root) or any(part.is_symlink() for part in (path, *path.parents)
                                           if part != root and part.is_relative_to(root)):
        raise ValueError("File must stay within the project without symlinks")
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("Expected a regular project file of at most 256 KiB")
    return path.read_bytes()


def bootstrap(root: Path) -> dict:
    """Return a draft, not permission to run scripts from the inspected project."""
    for name in ("pyproject.toml", "Makefile"):
        if (root / name).exists():
            _read(root, name)
    scripts = {}
    if (root / "package.json").exists():
        scripts = work_queue._parse_json(_read(root, "package.json"), "package.json").get("scripts", {})
        if not isinstance(scripts, dict):
            raise ValueError("package.json scripts must be an object")
    steps = factory_discovery._detect(root, autopilot.DEFAULT_VERIFY_TIMEOUT) or []
    draft = {"schemaVersion": 1, "requiredEnv": [], "checks": steps}
    if (root / ".env.example").is_file():
        template = _read(root, ".env.example").decode("utf-8")
        draft["requiredEnv"] = sorted(set(re.findall(r"(?m)^[ \t]*(?:export[ \t]+)?([A-Za-z_]\w*)[ \t]*=", template, re.ASCII)))
    start = next((key for key in ("start", "dev") if scripts.get(key)), None)
    if start:
        draft["service"] = {"argv": ["pnpm", "run", start], "port": None, "timeoutSec": 30}
    return draft


def _validate_goal(check: dict, has_service: bool) -> None:
    repeat = check.get("repeat", 1)
    if type(repeat) is not int or not 1 <= repeat <= 20:
        raise ValueError("repeat must be an integer from 1 to 20")
    if type(check.get("requiresService", False)) is not bool or (check.get("requiresService") and not has_service):
        raise ValueError("requiresService must be boolean and needs a service when true")
    if "maxDurationMs" in check:
        limit = check["maxDurationMs"]
        if type(limit) is not int or not 0 < limit <= 1_800_000:
            raise ValueError("maxDurationMs must be a positive integer up to 1800000")
    if "stdoutSha256" in check:
        digest = check["stdoutSha256"]
        if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("stdoutSha256 must be the lowercase digest of the expected bytes")


def validate(root: Path, recipe: dict) -> None:
    if set(recipe) - {"$schema", "schemaVersion", "requiredEnv", "service", "checks"} or type(recipe.get("schemaVersion")) is not int or recipe["schemaVersion"] != 1:
        raise ValueError("Invalid verification recipe fields or version")
    if not isinstance(recipe.get("$schema", ""), str):
        raise ValueError("Expected a schema string")
    names = recipe.get("requiredEnv", [])
    if not isinstance(names, list) or any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) for name in names):
        raise ValueError("requiredEnv takes variable names, not values")
    if len(set(names)) != len(names):
        raise ValueError("Duplicate requiredEnv name")
    checks = recipe.get("checks")
    if not isinstance(checks, list) or not 1 <= len(checks) <= MAX_CHECKS:
        raise ValueError("Supply 1 to 32 checks; an empty draft is not runnable")
    steps = []
    for check in checks:
        if not isinstance(check, dict) or set(check) - STEP_FIELDS - GOAL_FIELDS:
            raise ValueError("Invalid check fields")
        if not isinstance(check.get("id"), str) or len(check["id"]) > 128:
            raise ValueError("Supply a check identifier up to 128 characters")
        _validate_goal(check, "service" in recipe)
        steps.append({key: value for key, value in check.items() if key in STEP_FIELDS})
    if sum(check.get("repeat", 1) for check in checks) > MAX_ATTEMPTS:
        raise ValueError("At most 100 total check attempts")
    if "service" in recipe:
        service = recipe["service"]
        if not isinstance(service, dict) or set(service) - {"argv", "port", "cwd", "timeoutSec"}:
            raise ValueError("Invalid service fields")
        if type(service.get("port")) is not int or not 1 <= service["port"] <= 65535:
            raise ValueError("Set the local service port or remove service from the draft")
        if not any(check.get("requiresService") for check in checks):
            raise ValueError("Add a behavioral check with requiresService or remove service")
        launch = {"id": "service", **{key: value for key, value in service.items() if key != "port"}}
        work_queue._verify_steps(root, [launch], "service")
    work_queue._verify_steps(root, steps, "recipe")


def _listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


@contextmanager
def _service(root: Path, service: Optional[dict]):
    if not service:
        yield None, None
        return
    if os.name != "posix" or _listening(service["port"]):
        yield None, "unsupported service platform" if os.name != "posix" else "port already in use"
        return
    try:
        process = subprocess.Popen(
            service["argv"], cwd=work_queue.verification_cwd(root, service), shell=False,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
    except OSError:
        yield None, "service launch failed"
        return
    try:
        deadline = time.monotonic() + service.get("timeoutSec", 30)
        while process.poll() is None and time.monotonic() < deadline:
            if _listening(service["port"]):
                yield process, None
                return
            time.sleep(0.05)
        yield None, "service exited or did not become ready"
    finally:
        capture._stop(process)


def _attempt(root: Path, step: dict) -> dict:
    started = time.monotonic_ns()
    check = autopilot.run_step({"timeoutSec": autopilot.DEFAULT_VERIFY_TIMEOUT, **step}, root)
    elapsed = (time.monotonic_ns() - started + 999_999) // 1_000_000
    result = check["result"]
    proof = {"durationMs": elapsed, "exitCode": result["exitCode"], "stdoutSha256": result["stdout"]["sha256"]}
    blocker = factory_discovery.verification_blocker(check)
    if blocker or (step["argv"][:2] == ["00bot", "capture"] and result["exitCode"] == 2):
        return {**proof, "status": "blocked", "reason": blocker or "capture blocked"}
    missed = []
    if not result["passed"]:
        missed.append("exitCode")
    if "maxDurationMs" in step and elapsed > step["maxDurationMs"]:
        missed.append("maxDurationMs")
    if "stdoutSha256" in step and proof["stdoutSha256"] != step["stdoutSha256"]:
        missed.append("stdoutSha256")
    if not missed:
        return {**proof, "status": "passed"}
    signal = [missed, result["exitCode"], result["stderr"]["sha256"], proof["stdoutSha256"]]
    if not result["stderr"]["bytes"] and not result["stdout"]["bytes"]:
        signal.append(step["id"])
    signature = hashlib.sha256(json.dumps(signal).encode()).hexdigest()
    return {**proof, "status": "failed", "missed": missed, "signature": signature}


def _run(root: Path, recipe: dict, digest: str) -> dict:
    checks = recipe["checks"]
    missing = [name for name in recipe.get("requiredEnv", []) if not os.environ.get(name)]
    observations = []
    cohort = state.new_run_id()
    with _service(root, None if missing else recipe.get("service")) as (process, problem):
        for step in checks:
            for attempt in range(1, step.get("repeat", 1) + 1):
                dependent = step.get("requiresService")
                if missing or state.stop_requested(root):
                    row = {"status": "blocked", "reason": "missing environment" if missing else "stopped"}
                elif dependent and (not process or process.poll() is not None):
                    row = {"status": "blocked", "reason": problem or "service exited"}
                else:
                    row = _attempt(root, step)
                    if dependent and process.poll() is not None:
                        row = {"status": "blocked", "reason": "service exited during check"}
                observations.append({"cohort": cohort, "id": step["id"], "attempt": attempt, **row})
                if row["status"] == "blocked":
                    break
    layers = {status: sorted({item["id"] for item in observations if item["status"] == status})
              for status in ("passed", "failed", "blocked")}
    outcome = "failed" if layers["failed"] else "blocked" if layers["blocked"] else "passed"
    return {"kind": "00bot-verification", "outcome": outcome, "digest": digest, "missingEnv": missing,
            "observations": observations, "byStatus": layers, "formalAcceptance": False}


def execute(root: Path, action: str, recipe_path: Optional[str], approval: Optional[str]) -> tuple[dict, int]:
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Expected a project directory")
    if action == "bootstrap" and not recipe_path and not approval:
        return bootstrap(root), 0
    if action not in {"plan", "run"} or not recipe_path or (approval is not None and action != "run"):
        raise ValueError("Use bootstrap, plan --recipe FILE or run --recipe FILE --approve DIGEST")
    raw = _read(root, recipe_path)
    digest = hashlib.sha256(raw).hexdigest()
    recipe = work_queue._parse_json(raw, "recipe")
    validate(root, recipe)
    if action == "plan":
        return {"kind": "00bot-verification-plan", "digest": digest, "recipe": recipe, "executed": False}, 0
    if approval != digest:
        raise ValueError("Review the current plan and supply its exact digest with --approve")
    if state.stop_requested(root):
        raise ValueError("Verification stopped before launch")
    report = _run(root, recipe, digest)
    return report, {"passed": 0, "failed": 1, "blocked": 2}[report["outcome"]]
