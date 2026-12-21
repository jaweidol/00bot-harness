"""Assess local factory outcomes and compare two 00bot revisions on the same workload."""

from __future__ import annotations

import datetime as dt
import hashlib
import heapq
import math
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Optional

import autopilot
import autopilot_state as state
import factory_discovery
import factory_git
import factory_plan
import factory_postmortem
import factory_reports as reports
import token_usage
import work_queue


BOT_FILES = ("package.json", "runtime/factory.py", "runtime/harness.py")
INSTALL = "pnpm install --offline --frozen-lockfile --ignore-scripts"
OBJECTIVES = {
    "verification": "Reproduce failed factory checks and improve how the builder handles verification feedback.",
    "review": "Reduce review rework by carrying acceptance requirements into each builder assignment.",
    "conflict": "Reduce conflicting edits by improving task boundaries or scheduling dependent work in order.",
    "limit": "Reduce incomplete runs by budgeting planner, builder and reviewer work within the existing limits.",
    "failure": "Reproduce a failed factory run and improve successful completion of the same task.",
    "rework": "Reduce repeated factory iterations by preserving completed work and focusing retries on open issues.",
    "cache": "Reduce repeated uncached input by sharing stable prompt prefixes across calls at the same stage.",
}


def _bot_files(workspace: Path, commit: str) -> set[str]:
    factory_git.require_local_git()
    if not reports._identifier(commit, reports.COMMIT):
        return set()
    root = state.git(workspace, ["rev-parse", "--show-toplevel"], check=False)
    if root.returncode or Path(root.stdout.strip()).resolve() != workspace.resolve():
        return set()
    if state.git(workspace, ["cat-file", "-t", commit], check=False).stdout.strip() != "commit":
        return set()
    files = state.git(workspace, [
        "ls-tree", "-z", commit, "--", *BOT_FILES, "pnpm-lock.yaml",
    ], check=False)
    regular = {
        entry.partition("\t")[2] for entry in files.stdout.split("\0")
        if entry.startswith(("100644 blob ", "100755 blob "))
    }
    if files.returncode or not regular.issuperset(BOT_FILES):
        return set()
    manifest = state.git(workspace, ["show", f"{commit}:package.json"]).stdout
    try:
        package = work_queue._parse_json(manifest.encode(), "package.json")
    except ValueError:
        return set()
    return regular if package.get("name") == "00bot-harness" else set()


def self_verify(workspace: Path, base_commit: str) -> list[str]:
    """Prepare dependencies from the local store in each clean 00bot checkout."""
    return [INSTALL, "pnpm test"] if "pnpm-lock.yaml" in _bot_files(workspace, base_commit) else []


def _history(workspace: Path) -> tuple[list[dict], int]:
    directory = reports._local(state.home(), "projects", state.project_key(workspace), "runs")
    try:
        names = (entry.name for entry in directory.iterdir() if reports._identifier(entry.name, reports.RUN_ID))
        recent = heapq.nlargest(reports.HISTORY_LIMIT, names)
    except FileNotFoundError:
        return [], 0
    runs = []
    skipped = 0
    for name in recent:
        try:
            run = reports.get_run(workspace, name)
        except (KeyError, ValueError, OverflowError):
            skipped += 1
            continue
        if run["workflow"] == "factory" and not run.get("planOnly") and run["outcome"] in ("converged", "failed", "limit"):
            runs.append(run)
    return sorted(runs, key=lambda run: run.get("finishedAt", run["startedAt"] or ""), reverse=True), skipped


def _duration_ms(run: dict) -> Optional[int]:
    try:
        start, finish = (dt.datetime.fromisoformat(run[key].replace("Z", "+00:00")) for key in ("startedAt", "finishedAt"))
    except (KeyError, ValueError, AttributeError):
        return None
    return round((finish - start).total_seconds() * 1000) if finish >= start else None


def _retries(run: dict) -> int:
    count = run.get("iterationsExecuted")
    return max(0, (count if type(count) is int else len(run["iterations"])) - 1)


def _usage(runs: list[dict], stage: str = "") -> dict:
    calls = [call for run in runs for call in run["calls"] if not stage or call["stage"] == stage]
    usage = token_usage.summarize_usage([call["usage"] for call in calls])
    aggregates = [
        run["usageByStage"][stage] if stage else run["usage"] for run in runs if not run["calls"]
    ]
    for key in token_usage.COUNTERS:
        observed = [source[key] for source in [usage, *aggregates] if source.get(key) is not None]
        usage[key] = sum(observed) if observed else None
    return usage


def _metrics(runs: list[dict]) -> dict:
    outcomes = Counter(run["outcome"] for run in runs)
    statuses = Counter(entry.get("status") for run in runs for entry in run["iterations"])
    costs = [run["costUsd"] for run in runs if run.get("costUsd") is not None and run["costUsd"] >= 0]
    try:
        recorded_cost = math.fsum(costs) if costs else None
    except OverflowError:
        recorded_cost = None
    durations = [duration for run in runs if (duration := _duration_ms(run)) is not None]
    return {
        "runs": len(runs), "succeeded": outcomes["converged"], "failed": outcomes["failed"],
        "limited": outcomes["limit"], "successRate": outcomes["converged"] / len(runs) if runs else None,
        "verificationFailures": statuses["verification-failed"], "reviewRejections": statuses["changes-requested"],
        "conflicts": statuses["conflict"], "reworkRuns": sum(_retries(run) > 0 for run in runs),
        "extraIterations": sum(_retries(run) for run in runs),
        "costUsd": recorded_cost, "costRuns": len(costs),
        "durationRuns": len(durations), "meanDurationMs": sum(durations) / len(durations) if durations else None,
        "usage": _usage(runs), "usageByStage": {stage: _usage(runs, stage) for stage in reports.STAGES},
    }


def _signal(run: dict) -> Optional[str]:
    kinds = {"verification-failed": "verification", "changes-requested": "review", "conflict": "conflict"}
    for iteration in reversed(run["iterations"]):
        if iteration.get("status") in kinds:
            return kinds[iteration["status"]]
    if run["outcome"] == "limit":
        return "limit"
    if run["outcome"] == "failed":
        return "failure"
    if _retries(run):
        return "rework"
    for stage in reports.STAGES:
        usage = run["usageByStage"][stage]
        if (usage.get("cacheSamples") or 0) >= 2 and usage.get("cacheTokenRatio") == 0:
            return "cache"
    return None


def self_assessment(workspace: Path, *, base_commit: str) -> dict:
    """Suggest one pending objective from real project journals, without running a model."""
    eligible = bool(_bot_files(workspace, base_commit))
    result = {
        "eligible": eligible, "baseCommit": reports._identifier(base_commit, reports.COMMIT),
        "reason": "", "metrics": {}, "findings": [], "item": None,
    }
    if not eligible:
        result["reason"] = "Self-upgrade requires a committed 00bot-harness package and factory runtime."
        return result
    items_path = reports._local(state.home(), "projects", state.project_key(workspace), "items.json")
    if items_path.exists():
        reports._check_file(items_path)
    history = work_queue.read_items(workspace)
    recent, skipped = _history(workspace)
    runs = [run for run in recent if not run.get("itemId", "").startswith("self:")]
    result["metrics"] = {**_metrics(runs), "unavailableJournals": skipped}
    signals: dict[str, list[str]] = {}
    for run in recent:
        item_id = run.get("itemId", "")
        if item_id.startswith("self:"):
            entry = history.get(item_id, {})
            if entry.get("status") == "done" and entry.get("lastRunId") == run["runId"]:
                break
            continue
        category = _signal(run)
        if category:
            signals.setdefault(category, []).append(run["runId"])
    for category, evidence in signals.items():
        item_id = f"self:{category}"
        digest = hashlib.sha256(f"{item_id}:{evidence[0]}".encode()).hexdigest()
        local_notes = factory_postmortem.recall_postmortems(workspace, OBJECTIVES[category], limit=1)
        note_suffix = f" Local postmortem signal: {local_notes[0]}" if local_notes else ""
        goal = (
            f"Improve 00bot itself. {OBJECTIVES[category]} "
            f"Observed in {len(evidence)} recent factory run(s), latest {evidence[0]}.{note_suffix} "
            "Demonstrate the improvement on the same workload, preserve existing checks and add regression coverage."
        )
        result["findings"].append({
            "category": category, "itemId": item_id, "digest": digest, "goal": goal, "evidence": evidence, "verify": [],
        })
    result["item"] = work_queue.select_item(result["findings"], history)
    if not result["item"]:
        result["reason"] = "No pending improvement supported by recent factory runs."
    return result


def _verification_changed(checkout: Path, base: str, candidate: str, steps: list[dict]) -> bool:
    checkout = checkout.resolve()
    protected = {
        "package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml", ".npmrc", "pyproject.toml",
        "pytest.ini", "setup.cfg", "tsconfig.json", "Makefile", "runtime/factory_evaluation.py",
        "runtime/factory_discovery.py",
    }
    for step in steps:
        argv = step["argv"]
        for argument in argv:
            if argument.startswith("-") or len(argument) > 1024:
                continue
            path = Path(argument)
            if not path.is_absolute() and ".." not in path.parts:
                protected.add(path.as_posix())
                if path.suffix in (".py", ".js", ".mjs", ".ts", ".sh") or argument == argv[0]:
                    resolved = work_queue._confined(checkout, checkout / path, "verification command")
                    protected.add(resolved.relative_to(checkout).as_posix())
        if "-m" in argv[:-1]:
            module = argv[argv.index("-m") + 1].replace(".", "/")
            protected.update((f"{module}.py", f"{module}/__main__.py"))
    changed = state.git(checkout, [
        "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-status", "-z", base, candidate, "--",
    ]).stdout.split("\0")
    for status, path in zip(changed[::2], changed[1::2]):
        name = Path(path).name
        if path in protected or path.startswith("scripts/") or name.startswith(("vitest.config.", "tsup.config.")):
            return True
        if name in ("conftest.py", "sitecustomize.py", "usercustomize.py"):
            return True
        if factory_plan.TEST_PATH.search(path.lower()) and (status != "A" or name == "__init__.py"):
            return True
    return False


def _measurement(check: dict) -> Optional[dict]:
    """Only a single, complete stdout record from an explicit benchmark can be scored."""
    marker = "00BOT_METRICS "
    line = check["tail"]
    if marker not in line:
        return None
    if not line.startswith(marker) or len(line.splitlines()) != 1:
        raise ValueError("Invalid benchmark record")
    if not any(autopilot._digest((line + ending).encode()) == check["result"]["stdout"] for ending in ("", "\n", "\r\n")):
        raise ValueError("Incomplete benchmark output")
    metrics = work_queue._parse_json(line[len(marker):].encode(), "metrics")
    if set(metrics) - {"workloadId", "tasks", "passed", "totalTokens", "costUsd", "durationMs", "toleranceRatio"}:
        raise ValueError("Unknown benchmark metric")
    identifier = reports._identifier(metrics.pop("workloadId", None))
    if not identifier or len(identifier) > 128:
        raise ValueError("Missing workload identifier")
    if type(metrics.get("tasks")) is not int or type(metrics.get("passed")) is not int:
        raise ValueError("Invalid workload counts")
    if not 0 <= metrics["passed"] <= metrics["tasks"] or not metrics["tasks"]:
        raise ValueError("Invalid benchmark success count")
    if "totalTokens" in metrics and type(metrics["totalTokens"]) is not int:
        raise ValueError("Invalid token count")
    if "toleranceRatio" in metrics:
        tol = metrics["toleranceRatio"]
        if not work_queue._number(tol) or not 0 <= tol <= 0.5:
            raise ValueError("Invalid benchmark toleranceRatio")
    if any(not work_queue._number(value) or value < 0 for value in metrics.values()):
        raise ValueError("Invalid benchmark counter")
    return {**metrics, "workloadDigest": hashlib.sha256(identifier.encode()).hexdigest()}


def benchmark_ready(scan: dict) -> bool:
    """Use the clean discovery sample to check for a measurable goal and a separate regression."""
    attempts = scan.get("attempts")
    if not isinstance(attempts, list) or not attempts or not isinstance(attempts[0], list):
        return False
    objective = regression = False
    for check in attempts[0]:
        if not isinstance(check, dict) or check.get("passed") is not True or check.get("blocker"):
            return False
        if check.get("setup"):
            continue
        if "metrics" not in check:
            regression = True
            continue
        metrics = check["metrics"]
        if not isinstance(metrics, dict) or not reports._identifier(metrics.get("workloadDigest"), reports.DIGEST):
            return False
        tasks, passed = metrics.get("tasks"), metrics.get("passed")
        if type(tasks) is not int or type(passed) is not int or tasks <= 0 or not 0 <= passed <= tasks:
            return False
        spend = [metrics.get(key) for key in ("totalTokens", "costUsd")]
        if passed < tasks or any(work_queue._number(value) and value > 0 for value in spend):
            objective = True
    return objective and regression


def _trial(
    workspace: Path, checkout: Path, commit: str, steps: list[dict], deadline: float,
    evidence: list[dict], explicit: bool,
) -> str:
    tree = state.git(checkout, ["rev-parse", "HEAD^{tree}"]).stdout.strip()
    for step in steps:
        if state.stop_requested(workspace):
            return "Evaluation stopped."
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "Evaluation reached its time limit."
        check = autopilot.run_step({**step, "timeoutSec": min(step["timeoutSec"], remaining)}, checkout)
        factory_git.check_position(checkout, "", commit)
        state.check_candidate(checkout, tree)
        entry = factory_discovery._evidence(checkout, check)
        entry.pop("source", None)
        evidence.append(entry)
        if entry.get("blocker"):
            return entry["blocker"]
        if factory_discovery._preparation(step["argv"]):
            entry["setup"] = True
            if not entry["passed"]:
                return "Dependency preparation failed."
        elif explicit:
            try:
                measurement = _measurement(check)
            except ValueError:
                return "Invalid benchmark. Supply one complete 00BOT_METRICS record on stdout."
            if measurement:
                entry["metrics"] = measurement
    return ""


def _within_tolerance(left: float, right: float, tolerance: float) -> bool:
    if tolerance <= 0:
        return left == right
    scale = max(abs(float(left)), abs(float(right)), 1e-9)
    return abs(float(left) - float(right)) / scale <= tolerance


def _compare(report: dict, tolerance_ratio: float = 0.0) -> tuple[str, str]:
    regression_checks = 0
    for first, repeat, candidate, confirmation in zip(*report["baseline"]["attempts"], *report["candidate"]["attempts"]):
        if first.get("setup"):
            continue
        step = first["id"]
        if not candidate["passed"] or not confirmation["passed"]:
            report["regressions"].append(f"{step}.checks")
            continue
        if first.get("failureSignature") != repeat.get("failureSignature"):
            return "blocked", "Baseline failure did not reproduce."
        measurements = [entry.get("metrics") for entry in (first, repeat, candidate, confirmation)]
        if not any(measurements):
            regression_checks += 1
            if not first["passed"]:
                report["improvements"].append(f"{step}.checks")
            continue
        if not all(measurements) or not first["passed"] or not repeat["passed"]:
            return "blocked", "Missing or failed benchmark."
        before, repeated, after, confirmed = measurements
        if any(
            set(sample) != set(before) or sample["workloadDigest"] != before["workloadDigest"]
            or sample["tasks"] != before["tasks"]
            or sample.get("toleranceRatio") != before.get("toleranceRatio")
            for sample in measurements[1:]
        ):
            return "blocked", "The benchmark workload or measured fields changed."
        tol = max(float(tolerance_ratio), float(before.get("toleranceRatio", 0.0)))
        for metric in ("passed", "totalTokens", "costUsd"):
            if metric not in before:
                continue
            metric_tol = 0.0 if metric == "passed" else tol
            if (not _within_tolerance(before[metric], repeated[metric], metric_tol)
                    or not _within_tolerance(after[metric], confirmed[metric], metric_tol)):
                return "blocked", "Benchmark counters did not reproduce."
            if metric_tol == 0.0:
                if before[metric] != after[metric]:
                    better = (after[metric] > before[metric]) == (metric == "passed")
                    report["improvements" if better else "regressions"].append(f"{step}.{metric}")
            else:
                base_mean = (float(before[metric]) + float(repeated[metric])) / 2.0
                cand_mean = (float(after[metric]) + float(confirmed[metric])) / 2.0
                if cand_mean < base_mean * (1.0 - metric_tol):
                    report["improvements"].append(f"{step}.{metric}")
                elif cand_mean > base_mean * (1.0 + metric_tol):
                    report["regressions"].append(f"{step}.{metric}")
    if report["regressions"]:
        return "regressed", "A candidate check failed or a measured outcome regressed."
    if not regression_checks:
        return "blocked", "An independent regression check is required alongside benchmarks."
    if not report["improvements"]:
        return "unchanged", "No reproducible improvement in checks, completed tasks, tokens or cost."
    return "improved", "Improvement reproduced on fresh checkouts and all candidate checks passed."


def _evaluate(
    workspace: Path, report: dict, specs: list[str], timeout: float, deadline: float,
    tolerance_ratio: float = 0.0,
) -> tuple[str, str]:
    base, candidate = report["baseCommit"], report["candidateCommit"]
    if not base or not candidate or not _bot_files(workspace, base) or not _bot_files(workspace, candidate):
        return "refused", "Evaluation requires two committed 00bot-harness revisions."
    if state.git(workspace, ["merge-base", "--is-ancestor", base, candidate], check=False).returncode:
        return "refused", "Candidate is not based on the assessed commit."
    if state.git(workspace, ["diff", "--quiet", "--no-ext-diff", base, candidate, "--"], check=False).returncode == 0:
        return "unchanged", "Candidate and baseline have the same source tree."
    steps = autopilot.parse_verify_steps(specs or self_verify(workspace, base), timeout)
    with tempfile.TemporaryDirectory(prefix="00bot-evaluate-") as temporary:
        path = Path(temporary).resolve() / "checkout"
        for side, commit in (("baseline", base), ("candidate", candidate)):
            for attempt in range(2):
                if state.stop_requested(workspace):
                    return "stopped", "Evaluation stopped."
                with factory_git.task_checkout(workspace, path, commit) as checkout:
                    if side == "baseline" and attempt == 0:
                        steps = steps or factory_discovery._detect(checkout, timeout)
                        if not steps or all(factory_discovery._preparation(step["argv"]) for step in steps):
                            return "blocked", "No verification detected. Supply --verify."
                        report["verifyDigest"] = factory_discovery._verify_digest(steps)
                        if _verification_changed(checkout, base, candidate, steps):
                            return "refused", "Candidate changes an existing test, evaluator or verification command."
                    evidence = []
                    report[side]["attempts"].append(evidence)
                    blocker = _trial(workspace, checkout, commit, steps, deadline, evidence, bool(specs))
                    if state.stop_requested(workspace):
                        return "stopped", "Evaluation stopped."
                    if blocker or time.monotonic() >= deadline:
                        return "blocked", blocker or "Evaluation reached its time limit."
    return _compare(report, tolerance_ratio)


def evaluate_candidate(
    workspace: Path, base_commit: str, candidate_commit: str, *, verify: Optional[list[str]] = None,
    verify_timeout: float = 300, max_minutes: float = 30, tolerance_ratio: float = 0.0,
) -> dict:
    """Compare detached revisions while the coordinator holds the project lock."""
    report = {
        "schemaVersion": 1, "startedAt": state.now_iso(),
        "baseCommit": reports._identifier(base_commit, reports.COMMIT),
        "candidateCommit": reports._identifier(candidate_commit, reports.COMMIT),
        "baseline": {"attempts": []}, "candidate": {"attempts": []},
        "improvements": [], "regressions": [],
    }
    try:
        if not work_queue._number(tolerance_ratio) or not 0.0 <= tolerance_ratio <= 0.5:
            raise ValueError("tolerance_ratio must be between 0 and 0.5")
        autopilot.validate_limits("verify-only", max_minutes=max_minutes)
        deadline = time.monotonic() + max_minutes * 60
        status, reason = _evaluate(workspace.resolve(), report, verify or [], verify_timeout, deadline, tolerance_ratio)
    except ValueError:
        status, reason = "refused", "Invalid evaluation limits or verification configuration."
    except (RuntimeError, OSError):
        status, reason = "blocked", "Could not verify the revisions in clean detached Git checkouts."
    report.update(status=status, reason=reason, approved=status == "improved", finishedAt=state.now_iso())
    return report
