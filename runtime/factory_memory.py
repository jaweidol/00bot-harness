"""Learn transferable practices from completed factory runs."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator, Optional

import autopilot_state as state


class MemoryUnavailable(RuntimeError):
    """The optional shared memory store could not be accessed."""


_DATABASE = "factory-memory.sqlite3"
_RUN_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{4}")
_COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
# Append to this sequence to preserve the persisted stack bit assignments.
_STACKS = (
    "Python", "Node.js", "JavaScript", "TypeScript", "pnpm", "Rust", "Go", "Ruby", "PHP",
    "Maven", "Gradle", "Docker", "Java", "Kotlin", "Swift", "C#", "C", "C++", "Vue", "Svelte",
)

# These bit assignments are persisted. Keep existing assignments when adding entries.
_VERIFIED_REVIEW = 1
_CHECK_REPAIR = 2
_REVIEW_REPAIR = 4
_CONFLICT_REPAIR = 8
_PARALLEL_BUILD = 16
_SHARED_CONTRACT = 32
_MULTIPLE_CHECKS = 64

_RULES = {
    _VERIFIED_REVIEW: (
        None,
        "Run acceptance checks and independent review against the same integrated candidate.",
    ),
    _CHECK_REPAIR: (
        r"\b(?:bug|defect|fix|regressions?|repair|fail\w*)\b|修[复復]|回[归歸]|故障|失[败敗]",
        "Preserve a failing check as reproduction evidence. Run it again after the targeted fix, then verify the full candidate.",
    ),
    _REVIEW_REPAIR: (
        r"\b(?:rework|review|audit|acceptance|findings?|feedback)\b|返工|[审審][查核阅閱]|[验驗]收",
        "Turn review findings into observable acceptance criteria and ask the independent reviewer to confirm each finding is resolved.",
    ),
    _CONFLICT_REPAIR: (
        r"\b(?:conflicts?|merge|integrat\w*|parallel|concurren\w*)\b|[冲衝]突|合[并併]|集成|整合|[并併並]行",
        "When parallel changes conflict, replan the remaining work with disjoint file ownership or assign shared files to a prerequisite task.",
    ),
    _PARALLEL_BUILD: (
        r"\b(?:parallel|concurren\w*|multi[- ]?(?:module|agent)|independent tasks)\b|[并併並]行|多模[块組]|多代理",
        "Run tasks with separate file ownership in isolated checkouts, then verify their integrated changes.",
    ),
    _SHARED_CONTRACT: (
        r"\b(?:apis?|schemas?|interfaces?|contracts?|frontend|backend|client|migration)\b|接口|介面|契[约約]|前[端台臺]|后端|後端|[迁遷]移",
        "Implement shared contracts before their consumers and verify representative inputs, responses and error cases through the affected entry points.",
    ),
    _MULTIPLE_CHECKS: (
        r"\b(?:tests?|build|check\w*|acceptance|verif\w*|release)\b|[测測][试試]|[验驗][证證收]|[构構]建|[发發]布",
        "Give each acceptance check a distinct purpose and preserve each result for independent review.",
    ),
}


def _objects(value: object) -> list[dict]:
    return [entry for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []


def _stack(project: object) -> int:
    names = project.get("stack") if isinstance(project, dict) else None
    if not isinstance(names, list):
        return 0
    return sum(1 << index for index, name in enumerate(_STACKS) if name in names)


def _project_digest(workspace: Path) -> bytes:
    # Do not use the per-project storage key, which includes the directory name.
    return hashlib.sha256(os.fsencode(os.path.realpath(workspace))).digest()


def _commit(value: object) -> bool:
    return isinstance(value, str) and _COMMIT.fullmatch(value) is not None


def _passed(value: dict) -> bool:
    exit_code = value.get("exitCode")
    return type(exit_code) is int and exit_code == 0 and value.get("timedOut") is False


def _approved_run(record: dict) -> Optional[tuple[str, list[dict]]]:
    run_id = record.get("runId")
    if (
        record.get("workflow") != "factory" or record.get("phase") != "finished"
        or record.get("outcome") != "converged" or record.get("planOnly") is not False
        or record.get("builderRan") is not True
        or not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id)
    ):
        return None
    base = record.get("base")
    candidate = record.get("candidateCommit")
    if not isinstance(base, dict) or not _commit(base.get("commit")) or not _commit(candidate):
        return None
    if base["commit"] == candidate:
        return None
    iterations = record.get("iterations")
    calls = record.get("calls")
    if not isinstance(iterations, list) or not iterations or not all(isinstance(item, dict) for item in iterations):
        return None
    if not isinstance(calls, list) or not calls or not isinstance(calls[-1], dict):
        return None
    final = iterations[-1]
    check_results = final.get("checks")
    review = final.get("review")
    batches = _objects(final.get("batches"))
    reviewer = calls[-1]
    if (
        final.get("status") != "approved" or not isinstance(review, dict)
        or review.get("approved") is not True or review.get("findings") != []
        or reviewer.get("stage") != "reviewer" or reviewer.get("iteration") != len(iterations)
        or not _passed(reviewer)
        or not batches or batches[-1].get("head") != candidate
        or not isinstance(check_results, list) or not check_results
        or not all(isinstance(check, dict) and check.get("passed") is True and _passed(check) for check in check_results)
    ):
        return None
    return run_id, iterations


def _observed_rules(iterations: list[dict], goal: object) -> set[int]:
    final = iterations[-1]
    rules = {_VERIFIED_REVIEW}
    final_checks = {check["id"] for check in final["checks"] if isinstance(check.get("id"), str)}
    for earlier in iterations[:-1]:
        status = earlier.get("status")
        if status == "conflict":
            rules.add(_CONFLICT_REPAIR)
        review = earlier.get("review")
        if (
            status == "changes-requested" and isinstance(review, dict)
            and review.get("approved") is False and review.get("findings")
        ):
            rules.add(_REVIEW_REPAIR)
        if status == "verification-failed" and any(
            check.get("passed") is False
            and check.get("timedOut") is False
            and isinstance(check.get("id"), str)
            and check["id"] in final_checks
            for check in _objects(earlier.get("checks"))
        ):
            rules.add(_CHECK_REPAIR)
    if len(final_checks) > 1:
        rules.add(_MULTIPLE_CHECKS)
    if any(
        isinstance(batch.get("tasks"), list) and len(batch["tasks"]) > 1
        and _commit(batch.get("head")) and batch["head"] != batch.get("base")
        for batch in _objects(final.get("batches"))
    ):
        rules.add(_PARALLEL_BUILD)
    plan = final.get("plan")
    if isinstance(plan, dict):
        context = " ".join(
            value[:4096] for value in (goal, plan.get("architecture")) if isinstance(value, str)
        )
        pattern = _RULES[_SHARED_CONTRACT][0]
        if pattern and re.search(pattern, context, re.IGNORECASE) and any(
            task.get("dependsOn") for task in _objects(plan.get("tasks"))
        ):
            rules.add(_SHARED_CONTRACT)
    return rules


@contextmanager
def _database(*, readonly: bool) -> Iterator[Optional[sqlite3.Connection]]:
    path = state.home() / _DATABASE
    try:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise MemoryUnavailable("Factory memory requires a regular state file.")
        if readonly and not path.exists():
            yield None
            return
        if not readonly:
            path.parent.mkdir(parents=True, exist_ok=True)
        mode = "ro" if readonly else "rwc"
        with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode={mode}", uri=True)) as connection:
            connection.execute("PRAGMA trusted_schema = OFF")
            yield connection
    except (OSError, sqlite3.Error) as exc:
        raise MemoryUnavailable("Factory memory storage is unavailable.") from exc


def learn(workspace: Path, record: dict) -> int:
    """Store rule evidence for one approved factory journal. Return the number of new observations."""
    approved = _approved_run(record)
    if approved is None:
        return 0
    run_id, iterations = approved
    rules = _observed_rules(iterations, record.get("goal"))
    stack = _stack(iterations[-1].get("project"))
    with _database(readonly=False) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS successful_runs (
                project BLOB NOT NULL,
                run BLOB NOT NULL,
                stack INTEGER NOT NULL,
                rules INTEGER NOT NULL,
                PRIMARY KEY (project, run)
            ) WITHOUT ROWID
        """)
        inserted = connection.execute(
            "INSERT INTO successful_runs VALUES (?, ?, ?, ?) ON CONFLICT(project, run) DO NOTHING",
            (_project_digest(workspace), hashlib.sha256(run_id.encode()).digest(), stack, sum(rules)),
        )
        return len(rules) if inserted.rowcount else 0


def recall(workspace: Path, project: dict, goal: str) -> list[str]:
    """Return up to three fixed practices supported by approved runs from other projects."""
    stack = _stack(project)
    origin = _project_digest(workspace)
    ranked = []
    with _database(readonly=True) as connection:
        if connection is None:
            return []
        # Read all practice counts from the same snapshot while writers continue to learn.
        connection.execute("BEGIN")
        if connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'successful_runs'"
        ).fetchone() is None:
            return []
        for rule, (pattern, advice) in _RULES.items():
            if pattern is not None and not re.search(pattern, goal[:4096], re.IGNORECASE):
                continue
            matching_projects, projects, runs = connection.execute("""
                SELECT COUNT(DISTINCT CASE WHEN stack & ? THEN project END), COUNT(DISTINCT project), COUNT(*)
                FROM successful_runs
                WHERE project != ? AND rules & ?
            """, (stack, origin, rule)).fetchone()
            if projects:
                ranked.append(((pattern is not None, matching_projects, projects, runs, -rule), advice))
    ranked.sort(reverse=True)
    return [advice for _, advice in ranked[:3]]
