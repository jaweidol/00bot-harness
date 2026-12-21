"""Load user-owned work items and track attempts in per-project autopilot state."""

from __future__ import annotations

import hashlib
import json
import math
import re
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Optional

import autopilot_state as state

MAX_CONSECUTIVE_FAILURES = 3
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
INVALID_PATH = re.compile(r"^(?:/|~|[A-Za-z]:)|(?:^|/)\.\.(?:/|$)|[\\\x00\r\n]")
QUEUE_ORIGINS = ("manual", "audit-bugs", "self-upgrade", "postmortem")


def _unique_fields(pairs: list) -> dict:
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"duplicate field {key}")
        fields[key] = value
    return fields


def _parse_json(content: bytes, source: str) -> dict:
    try:
        data = json.loads(content.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"{source}: invalid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{source}: expected a JSON object")
    return data


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not re.search(r"[\x00\ud800-\udfff]", value)


def _number(value: object) -> bool:
    return type(value) is int or (isinstance(value, float) and math.isfinite(value))


def _check_fields(data: dict, allowed: set, source: str) -> None:
    if not isinstance(data, dict):
        raise ValueError(f"{source}: expected an object")
    for field in data:
        if field not in allowed:
            raise ValueError(f"{source}.{field}: unknown field")
    identifier = data.get("id")
    if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
        raise ValueError(f"{source}.id: expected an identifier matching {IDENTIFIER.pattern}")


def _confined(root: Path, path: Path, field: str) -> Path:
    try:
        try:
            resolved = path.resolve(strict=True)
        except FileNotFoundError:
            resolved = path.resolve()
        resolved.relative_to(root)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"{field}: path must resolve inside the project") from exc
    return resolved


def verification_cwd(worktree: Path, step: dict) -> Path:
    """Resolve paths against the actual checkout, including links created during a round."""
    root = worktree.resolve()
    relative = step.get("cwd", ".")
    if not _text(relative) or INVALID_PATH.search(relative):
        raise ValueError("cwd: expected a directory relative to the worktree")
    directory = _confined(root, root / relative, "cwd")
    if directory.exists() and not directory.is_dir():
        raise ValueError("cwd: expected a directory")
    argv = step.get("argv")
    if not isinstance(argv, list) or not argv:
        raise ValueError("argv: expected a nonempty command array")
    command = argv[0]
    if not _text(command) or INVALID_PATH.search(command) or command == ".":
        raise ValueError("argv[0]: expected a command name or a worktree-relative executable")
    if "/" in command:
        target = _confined(root, directory / command, "argv[0]")
        if target.is_dir():
            raise ValueError("argv[0]: expected an executable, found a directory")
    return directory


def _verify_steps(workspace: Path, steps: list, source: str) -> None:
    import autopilot

    if not isinstance(steps, list) or not steps:
        raise ValueError(f"{source}.verify: expected a nonempty array of steps")
    seen = set()
    for index, step in enumerate(steps):
        field = f"{source}.verify[{index}]"
        _check_fields(step, {"id", "argv", "cwd", "timeoutSec"}, field)
        if step["id"] in seen:
            raise ValueError(f"{field}.id: duplicate verification step id")
        seen.add(step["id"])
        argv = step.get("argv")
        if not isinstance(argv, list) or not argv or not all(_text(arg) for arg in argv):
            raise ValueError(f"{field}.argv: expected a nonempty array of nonempty strings")
        timeout = step.setdefault("timeoutSec", autopilot.DEFAULT_VERIFY_TIMEOUT)
        if not _number(timeout) or not 0 < timeout <= autopilot.MAX_VERIFY_TIMEOUT:
            raise ValueError(f"{field}.timeoutSec: expected 0 < timeout <= {autopilot.MAX_VERIFY_TIMEOUT}")
        step.setdefault("cwd", ".")
        try:
            verification_cwd(workspace, step)
        except ValueError as exc:
            raise ValueError(f"{field}.{exc}") from exc
        autopilot._check_argv(argv, f"{field}.argv")


def _validate_depends_on(value: object, item_id: str, source: str) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"{source}.dependsOn: expected an array of item ids")
    seen = set()
    deps = []
    for index, dep in enumerate(value):
        if not isinstance(dep, str) or not IDENTIFIER.fullmatch(dep):
            raise ValueError(f"{source}.dependsOn[{index}]: expected an identifier matching {IDENTIFIER.pattern}")
        if dep == item_id:
            raise ValueError(f"{source}.dependsOn[{index}]: item cannot depend on itself")
        if dep in seen:
            raise ValueError(f"{source}.dependsOn[{index}]: duplicate dependency {dep}")
        seen.add(dep)
        deps.append(dep)
    return deps


def _validate_owned_paths(workspace: Path, value: object, source: str) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"{source}.ownedPaths: expected an array of repository-relative paths")
    seen = set()
    paths = []
    for index, raw in enumerate(value):
        field = f"{source}.ownedPaths[{index}]"
        if not _text(raw) or INVALID_PATH.search(raw):
            raise ValueError(f"{field}: expected a repository-relative path")
        normalized = raw.strip().removeprefix("./").rstrip("/")
        if not normalized or normalized == ".":
            raise ValueError(f"{field}: expected a specific file or directory inside the project")
        _confined(workspace, workspace / normalized, field)
        if normalized in seen:
            raise ValueError(f"{field}: duplicate path {normalized}")
        seen.add(normalized)
        paths.append(normalized)
    return paths


def _load_item(workspace: Path, path: Path, source: str) -> dict:
    resolved = _confined(workspace, path, source)
    if not resolved.is_file():
        raise ValueError(f"{source}: expected a regular queue file")
    try:
        content = resolved.read_bytes()
    except OSError as exc:
        raise ValueError(f"{source}: cannot read queue file") from exc
    item = _parse_json(content, source)
    _check_fields(
        item,
        {"$schema", "schemaVersion", "id", "goal", "verify", "priority", "enabled", "dependsOn", "ownedPaths", "origin"},
        source,
    )
    if "$schema" in item and not isinstance(item["$schema"], str):
        raise ValueError(f"{source}.$schema: expected a string")
    if not _number(item.get("schemaVersion")) or item["schemaVersion"] != 1:
        raise ValueError(f"{source}.schemaVersion: expected 1")
    if not _text(item.get("goal")):
        raise ValueError(f"{source}.goal: expected nonempty text")
    if not _number(item.setdefault("priority", 0)):
        raise ValueError(f"{source}.priority: expected a finite number")
    if not isinstance(item.setdefault("enabled", True), bool):
        raise ValueError(f"{source}.enabled: expected a boolean")
    if "dependsOn" in item:
        item["dependsOn"] = _validate_depends_on(item["dependsOn"], item["id"], source)
    if "ownedPaths" in item:
        item["ownedPaths"] = _validate_owned_paths(workspace, item["ownedPaths"], source)
    if "origin" in item:
        if not isinstance(item["origin"], str) or item["origin"] not in QUEUE_ORIGINS:
            raise ValueError(f"{source}.origin: expected one of {', '.join(QUEUE_ORIGINS)}")
    _verify_steps(workspace, item.get("verify"), source)
    item["itemId"] = f"queue:{item['id']}"
    item["digest"] = hashlib.sha256(content).hexdigest()
    return item


def load_queue(workspace: Path) -> list[dict]:
    """Validate the full queue before selecting enabled items by descending priority."""
    workspace = workspace.resolve()
    directory = _confined(workspace, workspace / ".00bot" / "queue", ".00bot/queue")
    try:
        paths = sorted(path for path in directory.iterdir() if path.suffix == ".json")
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise ValueError(".00bot/queue: expected a readable queue directory") from exc
    items = []
    seen = {}
    graph = {}
    sources = {}
    for path in paths:
        source = f".00bot/queue/{path.name}"
        item = _load_item(workspace, path, source)
        key = item["id"]
        if key in seen:
            raise ValueError(f"{source}.id: duplicate id {key} also declared in {seen[key]}")
        seen[key] = source
        sources[key] = source
        graph[key] = item.get("dependsOn", [])
        if item["enabled"]:
            items.append(item)
    for key, deps in graph.items():
        missing = [dep for dep in deps if dep not in seen]
        if missing:
            raise ValueError(f"{sources[key]}.dependsOn: unknown dependency {missing[0]}")
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as exc:
        raise ValueError(".00bot/queue.dependsOn: dependency cycle across queue items") from exc
    return sorted(items, key=lambda item: (-item["priority"], item["id"]))


def read_items(workspace: Path) -> dict:
    path = state.project_dir(workspace, create=False) / "items.json"
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise ValueError("items.json: cannot read work item state") from exc
    history = _parse_json(content, "items.json")
    for key, entry in history.items():
        if not isinstance(entry, dict) or not _text(entry.get("digest")):
            raise ValueError(f"items.json: {key} needs an item digest")
        if entry.get("status") not in ("active", "done", "blocked"):
            raise ValueError(f"items.json: invalid {key}.status")
        for field in ("attempts", "consecutiveFailures"):
            if type(entry.get(field)) is not int or entry[field] < 0:
                raise ValueError(f"items.json: invalid {key}.{field}")
    return history


def select_item(items: list[dict], history: dict) -> Optional[dict]:
    for item in items:
        entry = history.get(item["itemId"], {})
        if entry.get("digest") == item["digest"] and entry.get("status") in ("done", "blocked"):
            continue
        deps = item.get("dependsOn") or []
        if any(history.get(f"queue:{dep}", {}).get("status") != "done" for dep in deps):
            continue
        return item
    return None


def record_result(workspace: Path, item: dict, history: dict, result: dict) -> dict:
    """Persist one completed attempt while the caller holds the project lock."""
    key = item["itemId"]
    previous = history.get(key, {})
    if result["outcome"] == "stopped":
        return previous
    if previous.get("digest") != item["digest"]:
        previous = {}
    if previous.get("lastRunId") == result["runId"]:
        return previous
    done = result["outcome"] == "converged"
    failures = 0 if done else previous.get("consecutiveFailures", 0) + 1
    status = "done" if done else "active"
    if failures >= MAX_CONSECUTIVE_FAILURES:
        status = "blocked"
    entry = {
        "digest": item["digest"],
        "attempts": previous.get("attempts", 0) + 1,
        "consecutiveFailures": failures,
        "status": status,
        "lastRunId": result["runId"],
    }
    if not done and result.get("failureSignature"):
        entry["lastSignature"] = result["failureSignature"]
    for field in ("candidateCommit", "branch"):
        if result.get(field):
            entry[field] = result[field]
    state.write_json_atomic(state.project_dir(workspace) / "items.json", {**history, key: entry})
    history[key] = entry
    return entry
