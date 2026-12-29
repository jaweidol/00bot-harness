"""Read-only projections of local work queues and run journals for the web console."""

from __future__ import annotations

import heapq
import re
import stat
from pathlib import Path
from typing import Optional

import autopilot_state as state
import factory_plan
import factory_review
import token_usage
import work_queue

HISTORY_LIMIT = 30
MAX_JSON_BYTES = 2 * 1024 * 1024
STAGES = ("planner", "builder", "reviewer")
PHASES = ("starting", "planning", "building", "verifying", "reviewing", "finished")
OUTCOMES = ("planned", "converged", "failed", "stopped", "limit", "refused", "running")
EVOLUTION_PHASES = ("scanning", "assessing", "building", "evaluating", "delivering", "promoting", "finished")
EVOLUTION_OUTCOMES = (
    "running", "clean", "discovered", "converged", "delivered", "published", "skipped", "blocked",
    "failed", "refused", "limit", "inconclusive", "stopped", "busy", "unchanged", "regressed", "error",
)
ROUTE_REASONS = (
    "planner", "reviewer", "stage-override", "retry", "risk", "dependencies", "complexity",
    "routine", "configured", "runner-default",
)
INTERVAL = re.compile(r"[1-9][0-9]{0,9}[smhd]")
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}")
ITEM_ID = re.compile(r"(?:queue|repair|discovery|self|audit):[A-Za-z0-9][A-Za-z0-9._-]*")
COMMIT = re.compile(r"[a-f0-9]{40}(?:[a-f0-9]{24})?")
DIGEST = re.compile(r"[a-f0-9]{64}")
SIGNATURE = re.compile(r"sha256:[a-f0-9]{64}")
SKILL_ROUTE = re.compile(r"00bot(?:-[a-z0-9]+(?:-[a-z0-9]+)*)?/[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)")
ABSOLUTE_PATH = re.compile(r"""(?<![\w./])(?:[A-Za-z]:)?[/\\][^\s"'`]*""")
SECRET = re.compile(
    r"\b(?:sk-|gh[pousr]_|github_pat_|glpat-|xox[baprs]-|AKIA|AIza|eyJ)[\w.-]{8,}"
    r"|(?:password|passwd|secret|token|api[-_]?key|authorization|cookie)[\"']?\s*[:=].*",
    re.IGNORECASE,
)


def _text(value: object, limit: int = 4096) -> str:
    if not isinstance(value, str):
        return ""
    text = re.sub(r"[\ud800-\udfff]", "", value[:limit])
    if factory_plan.COMMAND.search(text):
        return "[command omitted]"
    text = factory_review.scrub(text, keep_examples=False)
    return ABSOLUTE_PATH.sub("[REDACTED_PATH]", SECRET.sub("[REDACTED_SECRET]", text))


def _identifier(value: object, pattern: re.Pattern = work_queue.IDENTIFIER) -> Optional[str]:
    if isinstance(value, str) and pattern.fullmatch(value) and not SECRET.search(value):
        return value
    return None


def _numbers(data: dict, *keys: str) -> dict:
    return {
        key: data[key] for key in keys if work_queue._number(data.get(key))
        or (key in ("costUsd", "budgetUsd") and key in data and data[key] is None)
    }


def _flags(data: dict, *keys: str) -> dict:
    return {key: data[key] for key in keys if isinstance(data.get(key), bool)}


def _counts(data: dict, *keys: str) -> dict:
    return {key: data[key] for key in keys if type(data.get(key)) is int and data[key] >= 0}


def _choices(data: dict, **fields: tuple) -> dict:
    return {key: data[key] for key, choices in fields.items() if data.get(key) in choices}


def _identifiers(data: dict, **patterns: re.Pattern) -> dict:
    return {key: data[key] for key, pattern in patterns.items() if _identifier(data.get(key), pattern)}


def _reason(data: dict) -> dict:
    value = data.get("reason")
    return {"reason": _text(value.partition("\n")[0])} if isinstance(value, str) else {}


def _objects(value: object) -> list[dict]:
    if not isinstance(value, list):
        return []
    if len(value) > 1024:
        raise ValueError("Too many journal entries")
    return [item if isinstance(item, dict) else {} for item in value]


def _texts(value: object) -> list[str]:
    return [_text(item) for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _task_ids(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if _identifier(item, factory_plan.TASK_ID)]


def _local(root: Path, *parts: str) -> Path:
    path = root
    for part in parts:
        path = path / part
        if path.is_symlink():
            raise ValueError("Linked state or queue paths are not supported")
    return path


def _check_file(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_JSON_BYTES:
        raise ValueError("Invalid journal or queue file")


def _queue(workspace: Path) -> list[dict]:
    directory = _local(workspace, ".00bot", "queue")
    for path in directory.glob("*.json"):
        _check_file(path)
    items_path = _local(state.home(), "projects", state.project_key(workspace), "items.json")
    if items_path.exists():
        _check_file(items_path)
    history = work_queue.read_items(workspace)
    rows = []
    for item in work_queue.load_queue(workspace):
        key = item["itemId"]
        if not _identifier(key, ITEM_ID):
            raise ValueError("Invalid item identifier")
        entry = history.get(key, {})
        if entry.get("digest") != item["digest"]:
            entry = {}
        row = {
            "itemId": key, "goal": _text(item["goal"]), "digest": item["digest"], "priority": item["priority"],
            "status": entry.get("status", "pending"), "attempts": entry.get("attempts", 0),
            "consecutiveFailures": entry.get("consecutiveFailures", 0),
        }
        if _identifier(entry.get("lastRunId"), RUN_ID):
            row["lastRunId"] = entry["lastRunId"]
        rows.append(row)
    return rows


def _journal(workspace: Path, *parts: str) -> dict:
    path = _local(state.home(), "projects", state.project_key(workspace), *parts)
    _check_file(path)
    with path.open("rb") as handle:
        data = handle.read(MAX_JSON_BYTES + 1)
    if len(data) > MAX_JSON_BYTES:
        raise ValueError("Journal too large")
    return work_queue._parse_json(data, path.name)


def _read_run(workspace: Path, run_id: str) -> dict:
    if not _identifier(run_id, RUN_ID):
        raise ValueError("Invalid run identifier")
    try:
        record = _journal(workspace, "runs", run_id, "run.json")
        if record.get("runId") != run_id:
            raise ValueError("Run identifier mismatch")
        if "candidateCommit" in record and not _identifier(record["candidateCommit"], COMMIT):
            raise ValueError("Invalid candidate commit")
        if "itemId" in record or "itemDigest" in record:
            if not _identifier(record.get("itemId"), ITEM_ID):
                raise ValueError("Invalid work item identifier")
        return record
    except FileNotFoundError:
        raise KeyError("Unknown run") from None
    except (OSError, ValueError, RuntimeError):
        raise ValueError("Invalid run journal") from None


def _summary(record: dict) -> dict:
    workflow = record.get("workflow", "factory" if "iterations" in record else "autopilot")
    outcome = record.get("outcome")
    phase = record.get("phase")
    if outcome is None and phase in PHASES[:-1] and not record.get("finishedAt"):
        outcome = "running"
    runner = record.get("runner")
    if isinstance(runner, dict):
        runner = runner.get("name")
    return {
        "runId": record["runId"], "goal": _text(record.get("goal")),
        "startedAt": _identifier(record.get("startedAt"), TIMESTAMP),
        "workflow": workflow if workflow in ("factory", "autopilot") else "unknown",
        "outcome": outcome if outcome in OUTCOMES else "unknown",
        "runner": runner if runner in ("claude", "codex", "verify-only") else None,
        **_flags(record, "selfUpgrade"),
        **_choices(record, phase=PHASES),
        **_identifiers(record, finishedAt=TIMESTAMP, updatedAt=TIMESTAMP, parentRunId=RUN_ID,
                       itemId=ITEM_ID, itemDigest=DIGEST, verifyDigest=DIGEST, candidateCommit=COMMIT),
    }


def _checks(value: object) -> list[dict]:
    checks = []
    for source in _objects(value):
        check = {
            "id": _identifier(source.get("id")),
            **_flags(source, "passed", "timedOut"), **_numbers(source, "exitCode", "durationMs"),
        }
        if check.get("passed") and (not check["id"] or source.get("timedOut") or source.get("exitCode", 0) != 0):
            check.pop("passed")
        for stream in ("stdout", "stderr"):
            digest = source.get(stream)
            if isinstance(digest, dict) and _identifier(digest.get("sha256"), DIGEST):
                check[stream] = {"sha256": digest["sha256"], **_numbers(digest, "bytes")}
        checks.append(check)
    return checks


def _iteration(entry: dict) -> dict:
    iteration = {"batches": [], "checks": _checks(entry.get("checks"))}
    if _identifier(entry.get("base"), COMMIT):
        iteration["base"] = entry["base"]
    if _identifier(entry.get("failureSignature"), SIGNATURE):
        iteration["failureSignature"] = entry["failureSignature"]
    if entry.get("status") in ("approved", "changes-requested", "conflict", "verification-failed"):
        iteration["status"] = entry["status"]
    project = entry.get("project")
    if isinstance(project, dict):
        stack = _texts(project.get("stack"))
        languages = {*factory_plan.LANGUAGES.values(), *factory_plan.MANIFESTS.values()}
        iteration["project"] = {
            "stack": [name for name in stack if name in languages],
            **_flags(project, "truncated"),
        }
        if isinstance(project.get("tests"), dict):
            iteration["project"]["tests"] = _numbers(project["tests"], "files")
        if isinstance(project.get("debtSignals"), dict):
            iteration["project"]["debtSignals"] = _numbers(project["debtSignals"], "sampledSourceFiles", "todoFixmeLines")
    plan = entry.get("plan")
    if isinstance(plan, dict):
        projected_tasks = []
        for task in _objects(plan.get("tasks")):
            item = {
                "id": _identifier(task.get("id"), factory_plan.TASK_ID),
                "role": _text(task.get("role"), 128), "goal": _text(task.get("goal")),
                "dependsOn": _task_ids(task.get("dependsOn")),
            }
            if isinstance(task.get("ownedPaths"), list):
                item["ownedPaths"] = [p for p in _texts(task.get("ownedPaths")) if p]
            projected_tasks.append(item)
        iteration["plan"] = {
            "requirements": _texts(plan.get("requirements")), "architecture": _text(plan.get("architecture")),
            "tasks": projected_tasks,
        }
    for source in _objects(entry.get("batches")):
        batch = {"tasks": _task_ids(source.get("tasks"))}
        for key in ("base", "head"):
            if _identifier(source.get(key), COMMIT):
                batch[key] = source[key]
        iteration["batches"].append(batch)
    review = entry.get("review")
    if isinstance(review, dict):
        iteration["review"] = {**_flags(review, "approved"), "findings": _texts(review.get("findings"))}
        if review.get("approved") is True and review.get("findings") != []:
            iteration["review"].pop("approved")
    if entry.get("feedback"):
        if entry.get("status") == "verification-failed":
            iteration["feedback"] = "\n".join(
                f"{check['id']} failed" for check in iteration["checks"] if check.get("passed") is False
            )
        else:
            iteration["feedback"] = _text(entry["feedback"])
    return iteration


def _call(source: dict) -> dict:
    stage = source.get("stage")
    counters = token_usage.summarize_usage([source.get("usage")])
    call = {
        "stage": stage if stage in STAGES else "unknown",
        "model": _text(source.get("model"), 128) or None,
        "usage": {key: counters[key] for key in token_usage.COUNTERS},
        **_numbers(source, "iteration", "exitCode", "costUsd", "budgetUsd"), **_flags(source, "timedOut", "usageLimit"),
        **_choices(source, route=("core", "fast", "explicit", "default"), routeReason=ROUTE_REASONS,
                   contextMode=("off", "standard", "low-cache"),
                   skillDecision=("selected", "none", "clarify", "menu", "error")),
        **_counts(source, "promptCharsBefore", "promptChars", "prefixChars", "skillContextChars"),
        **_identifiers(source, prefixSha256=DIGEST, skillContextSha256=DIGEST),
    }
    if _identifier(source.get("skillRoute"), SKILL_ROUTE):
        call["skillRoute"] = source["skillRoute"]
    if _identifier(source.get("task"), factory_plan.TASK_ID):
        call["task"] = source["task"]
    return call


def _usage(calls: list[dict], recorded: object) -> dict:
    if calls or not isinstance(recorded, dict):
        return token_usage.summarize_usage([call["usage"] for call in calls])
    totals = {}
    for key in (*token_usage.COUNTERS, "samples", "measuredSamples", "cacheSamples", "cacheHitSamples"):
        value = recorded.get(key)
        totals[key] = value if type(value) is int and value >= 0 else None
    for key in ("coverage", "cacheCoverage", "cacheHitRate", "cacheTokenRatio"):
        value = recorded.get(key)
        totals[key] = value if work_queue._number(value) and 0 <= value <= 1 else None
    return totals


def _detail(record: dict) -> dict:
    run = _summary(record)
    run.update(_flags(record, "mainTreeDirty", "planOnly", "builderRan"))
    run.update(_reason(record))
    run["converged"] = run["outcome"] == "converged"
    run.update(_numbers(record, "iterationsExecuted", "costUsd"))
    if _identifier(record.get("failureSignature"), SIGNATURE):
        run["failureSignature"] = record["failureSignature"]
    if record.get("branch") == f"00bot/{run['runId']}":
        run["branch"] = record["branch"]
    base = record.get("base")
    if isinstance(base, dict) and _identifier(base.get("commit"), COMMIT):
        run["base"] = {"commit": base["commit"]}
    routing = record.get("routing")
    if isinstance(routing, dict):
        run["routing"] = {
            **_flags(routing, "optimizeContext", "reuseLessons", "recallFailed", "learnFailed"),
            **_counts(routing, "lessonsRecalled", "lessonsLearned", "postmortemsRecalled", "postmortemsLearned"),
        }
        for key in ("coreModel", "fastModel"):
            if isinstance(routing.get(key), str):
                run["routing"][key] = _text(routing[key], 128)
        skills = routing.get("skills")
        if isinstance(skills, dict):
            run["routing"]["skills"] = {
                **_flags(skills, "enabled", "contentLoaded", "truncated"),
                **_choices(
                    skills,
                    decision=("pending", "disabled", "selected", "none", "clarify", "menu", "error"),
                ),
                **_counts(
                    skills,
                    "contextChars",
                    "sourceChars",
                    "savedChars",
                    "budgetChars",
                ),
                **_identifiers(skills, prefixSha256=DIGEST, sourceSha256=DIGEST),
                "references": [
                    path for path in _texts(skills.get("references"))
                    if path.startswith("skills/") and ".." not in path
                ],
                "omittedReferences": [
                    path for path in _texts(skills.get("omittedReferences"))
                    if path.startswith("skills/") and ".." not in path
                ],
            }
            for key in ("skillId", "routeId", "error"):
                if isinstance(skills.get(key), str):
                    run["routing"]["skills"][key] = _text(skills[key], 160)
            if isinstance(skills.get("matchedTerms"), list):
                run["routing"]["skills"]["matchedTerms"] = _texts(skills["matchedTerms"])[:8]
    if isinstance(record.get("limits"), dict):
        run["limits"] = _numbers(record["limits"], "jobs", "maxMinutes", "maxIterations", "maxRounds",
                                 "runnerTimeoutSec", "plannerTimeoutSec", "reviewerTimeoutSec", "budgetUsd", "maxTokens")
    if isinstance(record.get("models"), dict):
        run["models"] = {stage: _text(record["models"].get(stage), 128) for stage in STAGES}
    run["iterations"] = [_iteration(entry) for entry in _objects(record.get("iterations"))]
    calls = [_call(source) for source in _objects(record.get("calls"))]
    if run["workflow"] == "autopilot":
        rounds = _objects(record.get("rounds"))
        run["rounds"] = [
            {**_numbers(entry, "round"), **_flags(entry, "passed"), "steps": _checks(entry.get("steps"))}
            for entry in rounds
        ]
        run["iterations"] = [
            {**_flags(entry, "passed"), "checks": entry["steps"]} for entry in run["rounds"]
        ]
        if not calls and run["runner"] in ("codex", "claude"):
            runner = record.get("runner")
            model = runner.get("model") if isinstance(runner, dict) else None
            calls = [_call({
                "stage": "builder", "model": model, "iteration": entry.get("round"), "usage": entry.get("usage"),
                "costUsd": entry.get("costUsd"), "exitCode": entry.get("runnerExitCode"),
                "timedOut": entry.get("runnerTimedOut"),
            }) for entry in rounds]
    run["calls"] = calls
    run["usage"] = _usage(calls, record.get("usage"))
    recorded = record.get("usageByStage")
    if calls or not isinstance(recorded, dict):
        recorded = {}
    stages = (*STAGES, "unknown") if any(call["stage"] == "unknown" for call in calls) else STAGES
    run["usageByStage"] = {
        stage: _usage([call for call in calls if call["stage"] == stage], recorded.get(stage)) for stage in stages
    }
    return run


def get_run(workspace: Path, run_id: str) -> dict:
    """Read exactly one journal, including runs outside the recent-history window."""
    return _detail(_read_run(workspace, run_id))


def _assessment(data: dict) -> dict:
    result = _flags(data, "eligible")
    item = data.get("item")
    if isinstance(item, dict) and isinstance(item.get("goal"), str):
        result["goal"] = _text(item["goal"])
    metrics = data.get("metrics")
    if isinstance(metrics, dict):
        values = _counts(metrics, "runs", "succeeded", "failed", "reworkRuns", "extraIterations")
        for field in ("successRate", "costUsd", "meanDurationMs"):
            value = metrics.get(field)
            if value is None or (work_queue._number(value) and value >= 0 and (field != "successRate" or value <= 1)):
                values[field] = value
        result["metrics"] = values
    return result


def _evolution(workspace: Path) -> dict:
    data = _journal(workspace, "evolution.json")
    result = {
        **_choices(data, phase=EVOLUTION_PHASES, outcome=EVOLUTION_OUTCOMES, source=("discovery", "queue", "self", "audit")),
        **_identifiers(data, updatedAt=TIMESTAMP, cycleId=RUN_ID, baseCommit=COMMIT, itemId=ITEM_ID,
                       runId=RUN_ID, candidateCommit=COMMIT, every=INTERVAL, nextAt=TIMESTAMP),
        **_reason(data),
    }
    discovery = data.get("discovery")
    if isinstance(discovery, dict):
        result["discovery"] = {
            **_choices(discovery, outcome=EVOLUTION_OUTCOMES), **_reason(discovery),
            "items": [{
                "itemId": item["itemId"], "goal": _text(item.get("goal")),
                "acceptanceCriteria": _texts(item.get("acceptanceCriteria")),
            } for item in _objects(discovery.get("items")) if _identifier(item.get("itemId"), ITEM_ID)],
        }
    if isinstance(data.get("assessment"), dict):
        result["assessment"] = _assessment(data["assessment"])
    evaluation = data.get("evaluation")
    if isinstance(evaluation, dict):
        result["evaluation"] = {
            **_flags(evaluation, "approved"), **_reason(evaluation),
            **_choices(evaluation, status=("improved", "regressed", "unchanged", "blocked", "stopped", "refused")),
        }
    delivery = data.get("delivery")
    if isinstance(delivery, dict):
        result["delivery"] = {
            **_flags(delivery, "merged", "deployed", "released"),
            **_identifiers(delivery, candidateCommit=COMMIT),
        }
    if isinstance(data.get("promotion"), dict):
        result["promotion"] = _choices(
            data["promotion"], status=("ready", "deployed", "healthy", "published", "health_failed", "rolled_back")
        )
    return result


def _recent(workspace: Path, limit: int, selected: str = "") -> dict:
    result = {"queue": [], "runs": [], "run": None}
    try:
        result["queue"] = _queue(workspace)
    except (OSError, RuntimeError, ValueError):
        result["error"] = "Cannot read the project queue or item state"
    try:
        directory = _local(state.home(), "projects", state.project_key(workspace), "runs")
        names = (path.name for path in directory.iterdir() if _identifier(path.name, RUN_ID))
        recent = heapq.nlargest(limit + 5, names)
        recent.sort(key=lambda name: (name[:16], (directory / name).lstat().st_mtime_ns), reverse=True)
    except FileNotFoundError:
        recent = []
    except (OSError, RuntimeError, ValueError):
        recent = []
        result["error"] = "Cannot read the project history"
    for run_id in recent:
        try:
            record = _read_run(workspace, run_id)
            if limit > 1 and (run_id == selected or (not selected and not result["runs"])):
                result["run"] = _detail(record)
        except (KeyError, ValueError):
            result.setdefault("error", "Some run journals are unavailable")
            continue
        result["runs"].append(_summary(record))
        if len(result["runs"]) == limit:
            break
    if selected and not result["run"]:
        result["run"] = get_run(workspace, selected)
    return result


def project_detail(workspace: Path, run_id: str = "") -> dict:
    """Return recent history with one selected journal and the enabled queue."""
    if run_id != "" and not _identifier(run_id, RUN_ID):
        raise ValueError("Invalid run identifier")
    result = _recent(workspace, HISTORY_LIMIT, run_id)
    try:
        result["evolution"] = _evolution(workspace)
    except FileNotFoundError:
        pass
    except (OSError, RuntimeError, ValueError):
        result["evolution"] = None
        result.setdefault("error", "Cannot read the project evolution journal")
    return result


def project_summary(workspace: Path) -> dict:
    """Read just the latest run for each project in the overview."""
    view = _recent(workspace, 1)
    queue = view["queue"]
    pending = [item for item in queue if item["status"] in ("pending", "active")]
    summary = {
        "id": state.project_key(workspace), "name": _text(workspace.name), "stopped": state.stop_requested(workspace),
        "nextItem": {key: pending[0][key] for key in ("itemId", "digest")} if pending else None,
        "pending": len(pending), "blocked": sum(item["status"] == "blocked" for item in queue),
        "done": sum(item["status"] == "done" for item in queue),
        "latest": view["runs"][0] if view["runs"] else None,
    }
    if "error" in view:
        summary["error"] = view["error"]
    return summary
