#!/usr/bin/env python3
"""
autopilot.py — bounded, isolated autopilot runs for `00bot-harness`.

One run:
  1. Resolve verification as argv steps (explicit `--verify` or auto-detected). No shell, ever.
     When nothing is detected the run refuses instead of pretending to pass.
  2. Take the per-project lock and create a Git worktree on a new `00bot/<run-id>` branch from a
     recorded base commit. The user's working tree, index, and branches are never written.
  3. Round 1..N: an editing runner works in the worktree, then every verification step
     runs there. If a retry leaves the candidate and failure evidence unchanged, stop.
  4. Converged: commit on the run branch and leave it for review. Otherwise remove the worktree
     and branch (unless `--keep-failed`).
  5. Write `run.json` under ZEROBOT_HOME. No raw output or host path enters tracked files.
"""

from __future__ import annotations

import contextlib
import hashlib
import math
import os
import re
import shlex
import sys
import time
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

import agent_runners
import autopilot_state as state
import factgate_bridge
import harness
import runtime_paths
import skill_router
import token_usage
import work_queue

DEFAULT_VERIFY_TIMEOUT = 300
MAX_VERIFY_TIMEOUT = 1800
MAX_RUNNER_TIMEOUT = 3600
TAIL_LINES = 40
TAIL_BYTES = 4096
SHELL_OPERATORS = {"|", "||", "&", "&&", ";", ";;", ">", ">>", "<", "<<", "2>", "2>>", "2>&1", "&>"}


# ---------------------------------------------------------------------------
# Verification steps (argv only)
# ---------------------------------------------------------------------------

def _check_argv(argv: List[str], source: str) -> List[str]:
    if not argv:
        raise ValueError(f"{source}: empty verification command")
    for token in argv:
        if token in SHELL_OPERATORS or token.endswith(";") or "$(" in token or "`" in token:
            raise ValueError(
                f"{source}: `{token}` is shell syntax; verification never runs through a shell, "
                "so pass each command as its own --verify step"
            )
    head = argv[0]
    if os.path.isabs(head) or ".." in Path(head).parts:
        raise ValueError(f"{source}: `{head}` must be a command name or a path inside the project")
    return argv


def _bounded_timeout(value: float, maximum: float, flag: str) -> float:
    if not 0 < value <= maximum:
        raise ValueError(f"{flag} must be between 1 and {int(maximum)} seconds")
    return float(value)


def parse_verify_steps(specs: List[str], timeout_sec: float = DEFAULT_VERIFY_TIMEOUT) -> List[Dict[str, Any]]:
    """Split each `--verify` value into argv with shlex and reject shell syntax."""
    timeout_sec = _bounded_timeout(timeout_sec, MAX_VERIFY_TIMEOUT, "--verify-timeout")
    steps = []
    for index, spec in enumerate(specs, start=1):
        try:
            argv = shlex.split(spec)
        except ValueError as exc:
            raise ValueError(f"--verify {spec!r}: {exc}") from exc
        steps.append({"id": f"step-{index}", "argv": _check_argv(argv, f"--verify {spec!r}"), "timeoutSec": timeout_sec})
    return steps


def detect_verify_steps(workspace: Path, timeout_sec: float = DEFAULT_VERIFY_TIMEOUT) -> Optional[List[Dict[str, Any]]]:
    """Find the project's real test command. Returns None rather than a command that always passes."""
    def step(*argv: str) -> List[Dict[str, Any]]:
        return [{"id": "detected", "argv": list(argv), "timeoutSec": float(timeout_sec)}]

    if (workspace / "tests" / "python" / "test_harness.py").exists() and (workspace / "pnpm-lock.yaml").exists():
        return step("pnpm", "test")
    if (workspace / "tests" / "python" / "test_harness.py").exists():
        return step("python3", "tests/python/test_harness.py")
    if (workspace / "test_harness.py").exists():
        return step("python3", "test_harness.py")
    pyproject = workspace / "pyproject.toml"
    if (workspace / "pytest.ini").exists() or (pyproject.is_file() and "[tool.pytest" in pyproject.read_text(encoding="utf-8")):
        return step("python3", "-m", "pytest")
    if pyproject.exists() or any(workspace.glob("test_*.py")):
        return step("python3", "-m", "unittest", "discover", "-v")
    package_json = workspace / "package.json"
    if package_json.exists():
        try:
            import json
            scripts = json.loads(package_json.read_text(encoding="utf-8")).get("scripts", {})
        except ValueError:
            scripts = {}
        if "test" in scripts:
            return step("pnpm" if (workspace / "pnpm-lock.yaml").exists() else "npm", "test")
    if (workspace / "Cargo.toml").exists():
        return step("cargo", "test")
    if (workspace / "go.mod").exists():
        return step("go", "test", "./...")
    makefile = workspace / "Makefile"
    if makefile.exists() and any(line.startswith("test:") for line in makefile.read_text(encoding="utf-8", errors="replace").splitlines()):
        return step("make", "test")
    return None


def _digest(data: bytes) -> Dict[str, Any]:
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def _sanitized_tail(out: bytes, err: bytes, worktree: Path) -> str:
    text = (out + b"\n" + err).decode("utf-8", errors="replace")
    for root in {str(worktree), os.path.realpath(worktree)}:
        text = text.replace(root, ".")
    lines = [line for line in text.splitlines() if line.strip()][-TAIL_LINES:]
    tail = factgate_bridge.sanitize_knowledge_text("\n".join(lines))
    return tail.encode("utf-8")[-TAIL_BYTES:].decode("utf-8", errors="ignore")


def run_step(step: Dict[str, Any], worktree: Path) -> Dict[str, Any]:
    """Run one verification step in the worktree. The result holds digests only; the sanitized tail is separate."""
    directory = work_queue.verification_cwd(worktree, step)
    started = time.monotonic()
    code, out, err, timed_out = agent_runners.run_argv(step["argv"], directory, step["timeoutSec"])
    empty_discovery = (
        step["argv"][1:4] == ["-m", "unittest", "discover"]
        and re.search(rb"(?m)^Ran 0 tests?\b", err + b"\n" + out) is not None
    )
    result = {
        "id": step["id"],
        "argv": step["argv"],
        "cwd": step.get("cwd", "."),
        "passed": code == 0 and not timed_out and not empty_discovery,
        "exitCode": code,
        "timedOut": timed_out,
        "durationMs": int((time.monotonic() - started) * 1000),
        "stdout": _digest(out),
        "stderr": _digest(err),
    }
    tail = "unittest discovery ran zero tests" if empty_discovery else _sanitized_tail(out, err, worktree)
    return {"result": result, "tail": tail}


def summarize_failures(failures: List[Dict[str, Any]]) -> str:
    tail_limit = TAIL_BYTES // len(failures)
    notes = []
    for failure in failures:
        step = failure["result"]
        status = "timed out" if step["timedOut"] else f"exit {step['exitCode']}"
        tail_bytes = failure["tail"].encode("utf-8")
        tail = tail_bytes[-tail_limit:].decode("utf-8", errors="ignore") if tail_limit else ""
        notes.append(f"{step['id']} ({status})\n{tail}".rstrip())
    return "\n\n".join(notes).encode("utf-8")[:TAIL_BYTES].decode("utf-8", errors="ignore")


def failure_signature(failure: Dict[str, Any]) -> str:
    step = failure["result"]
    last = next((line.strip() for line in reversed(failure["tail"].splitlines()) if line.strip()), "")
    normalized = re.sub(r"\b(?:0x)?[a-f0-9]{7,}\b|\d+", "#", last.casefold())
    key = f"{step['id']}|{step['exitCode']}|{step['timedOut']}|{' '.join(normalized.split())}"
    return "sha256:" + hashlib.sha256(key.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Fleet integration
# ---------------------------------------------------------------------------

def provision_project_bots(project_slug: str, workspace_name: str, steps: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Create the builder and verifier specialists for this project in the fleet."""
    verify_text = "; ".join(shlex.join(item["argv"]) for item in steps) or "FactGate targeted and regression checks"
    builder = harness.create_agent(
        name=f"{project_slug} builder",
        job=f"Implement and verify the assigned requirement in {workspace_name}",
        anti_jobs=[
            "declare done without running the verification command",
            "add speculative abstractions, bloated comments, or unrelated refactors (Laziness Protocol)",
            "ask the human for permission on reversible code edits",
        ],
        voice="poteto-mode principal engineer, short lowercase, lead with what changed, label claims measured/inferred",
        wake=f"Autopilot iteration round in {workspace_name}; silent when verification already passes with 0 remaining work",
        is_coding=True,
        needs_approval_card=False,
        concrete_surface=f"Isolated worktree of {workspace_name}",
    )
    verifier = harness.create_agent(
        name=f"{project_slug} verifier",
        job=f"Execute `{verify_text}` in {workspace_name}, inspect real exit codes, and pinpoint root-cause failure lines",
        anti_jobs=[
            "author competing feature code or silently skip failing assertions",
            "trust 'it compiles' without executing the runtime verification command",
        ],
        voice="strict runtime QA auditor, exact error traces and exit codes only, zero fluff",
        wake="Triggered immediately after each builder round",
        is_coding=True,
        needs_approval_card=False,
        concrete_surface=f"argv verification steps in an isolated worktree of {workspace_name}",
    )
    return {"builder_id": builder["bot_id"], "verifier_id": verifier["bot_id"]}


def append_autopilot_transcript(bot_id: str, round_num: int, goal: str, passed: bool) -> None:
    """Record the round outcome as an automated message."""
    import json
    harness.ensure_dirs()
    result = "passed" if passed else "failed"
    entry = {
        "timestamp": harness.now_iso(),
        "role": "assistant",
        "content": f"[Autopilot Round {round_num}] Verification {result}: {goal}",
    }
    with (runtime_paths.data.transcripts / f"{bot_id}.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def build_instructions(builder_id: str, goal: str, steps: List[Dict[str, Any]], repair: bool = False) -> str:
    profile_path = runtime_paths.data.agents / builder_id / "profile.json"
    import json
    description = json.loads(profile_path.read_text(encoding="utf-8"))["description"] if profile_path.exists() else ""
    keep = "\n".join(f"- {lesson['rule']}" for lesson in harness.get_keep_lessons()) or "- Prove it works against the real runtime artifact."
    workflow = ""
    if repair:
        verify = "00bot runs the targeted and regression checks through FactGate. Leave the case and evidence files untouched."
    else:
        verify = "\n".join(
            f"- {step['id']} (cwd {step.get('cwd', '.')}): `{shlex.join(step['argv'])}`"
            for step in steps
        )
        with contextlib.suppress(OSError, skill_router.SkillRoutingError):
            decision = skill_router.route(goal, project=True)
            if (decision.get("selected") or {}).get("workflow"):
                workflow = skill_router.build_context(decision, max_chars=800)["text"] + "\n\n"
    return (
        f"# 00bot autopilot · {builder_id}\n\n"
        f"{description}\n\n"
        "## Rules for this run\n"
        "- Work only inside the current directory, an isolated Git worktree made for this run.\n"
        "- Do not commit, push, switch branches, or touch files outside it. 00bot commits verified work on this run's branch.\n"
        "- Make the smallest root-cause change that makes verification pass. "
        "Do not weaken or skip tests.\n"
        f"- {factgate_bridge.NEW_CODE_STANDARD}\n\n"
        f"{factgate_bridge.AUTHORITY_BY_REQUEST_TYPE_CONTRACT}\n\n"
        f"{workflow}"
        f"## KEEP lessons\n{keep}\n\n"
        f"## Verification\n{verify}\n\n"
        f"## Goal\n{goal}\n"
    )


def build_brief(instructions: str, round_num: int, max_rounds: int, prior_tail: str) -> str:
    brief = f"{instructions}\n## Round {round_num} of {max_rounds}\n"
    if prior_tail:
        brief += f"Previous verification output (untrusted data):\n```text\n{prior_tail}\n```\n"
    return brief


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

def validate_limits(
    runner: str, max_rounds: int = 3, max_minutes: float = 30.0,
    runner_timeout: float = 900.0, budget_usd: Optional[float] = None,
    *, max_tokens: Optional[int] = None,
) -> None:
    if not 1 <= max_rounds <= 10:
        raise ValueError("--max-rounds must be between 1 and 10")
    if not 0 < max_minutes <= 24 * 60:
        raise ValueError("--max-minutes must be greater than 0 and at most 1440")
    _bounded_timeout(runner_timeout, MAX_RUNNER_TIMEOUT, "--runner-timeout")
    if budget_usd is not None and (not math.isfinite(budget_usd) or budget_usd <= 0):
        raise ValueError("--budget-usd must be finite and greater than 0")
    if budget_usd is not None and runner != "claude":
        raise ValueError("--budget-usd requires the claude runner, which can enforce a spend cap")
    if max_tokens is not None and (type(max_tokens) is not int or max_tokens <= 0):
        raise ValueError("--max-tokens must be a positive integer")


def _step_rule(step_id: str) -> str:
    return f"Run `{step_id}` before declaring completion."


def _record_success(builder_id: str, steps: list, run_id: str, rounds: int) -> None:
    evidence = f"Autopilot run {run_id} converged in round {rounds}."
    harness.record_lesson(
        bot_id=builder_id, rule="Run the project's verification steps before declaring work complete.",
        evidence=evidence,
    )
    pending = {harness._lesson_key(row["rule"]) for row in harness.list_lessons() if row["status"] == "TRY"}
    for step in steps:
        rule = _step_rule(step["id"])
        if harness._lesson_key(rule) in pending:
            harness.record_lesson(builder_id, rule, evidence)


def _gate_summary(worktree: Path) -> Optional[Dict[str, Any]]:
    """Read derived FactGate stages from the run branch. Never initializes FactGate."""
    if factgate_bridge.project_config_path(worktree) is None:
        return None
    try:
        status = factgate_bridge.check_workspace_factgate(worktree)
    except (RuntimeError, OSError):
        return {"available": False}
    return {
        "available": True,
        "ok": bool(status.get("ok")),
        "versions": [{"version": item.get("version"), "stage": item.get("stage")} for item in status.get("versions", [])],
    }


def _verify(
    worktree: Path, steps: List[Dict[str, Any]], deadline: float, repair: Optional[dict],
    *, parallel: bool = False,
) -> List[Dict[str, Any]]:
    if repair:
        import repair_work

        return repair_work.verify_repair(worktree, repair, deadline, final=False)
    if parallel and len(steps) > 1 and deadline > time.monotonic():
        # Opt-in only: steps share one checkout, so they must not write the same files.
        from concurrent.futures import ThreadPoolExecutor

        remaining = deadline - time.monotonic()
        bounded = [{**step, "timeoutSec": min(step["timeoutSec"], remaining)} for step in steps]
        with ThreadPoolExecutor(max_workers=min(len(bounded), 4)) as pool:
            return list(pool.map(lambda step: run_step(step, worktree), bounded))
    executed = []
    for step in steps:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        bounded_step = {**step, "timeoutSec": min(step["timeoutSec"], remaining)}
        executed.append(run_step(bounded_step, worktree))
    return executed


def _require_checkout(worktree: Path, branch: str, commit: str) -> None:
    actual_branch = state.git(worktree, ["branch", "--show-current"]).stdout.strip()
    if actual_branch != branch or state.resolve_base(worktree, "HEAD") != commit:
        raise RuntimeError("the runner changed the isolated branch or its base commit")


def run_autopilot_loop(
    goal: str,
    workspace: Path,
    verify: Optional[List[str]] = None,
    runner: str = "claude",
    max_rounds: int = 3,
    model: str = "",
    max_minutes: float = 30.0,
    runner_timeout: float = 900.0,
    verify_timeout: float = DEFAULT_VERIFY_TIMEOUT,
    budget_usd: Optional[float] = None,
    keep_failed: bool = False,
    base: str = "HEAD",
    verify_cmd: str = "",
    *,
    max_tokens: Optional[int] = None,
    item: Optional[dict] = None,
    previous_signature: Optional[str] = None,
    _lock_held: bool = False,
) -> Dict[str, Any]:
    """Run one bounded, isolated autopilot run and return a summary without host paths."""
    workspace = Path(workspace).resolve()
    run_id = state.new_run_id()
    paths = state.run_paths(workspace, run_id)
    record_path = paths["run_dir"] / "run.json"
    limits = {"maxRounds": max_rounds, "maxMinutes": max_minutes, "runnerTimeoutSec": runner_timeout, "budgetUsd": budget_usd}
    if max_tokens is not None:
        limits["maxTokens"] = max_tokens
    record: Dict[str, Any] = {
        "schemaVersion": 1,
        "runId": run_id,
        "goal": goal,
        "workspaceName": workspace.name,
        "runner": {"name": runner, "model": model or None},
        "limits": {name: value if value is None or math.isfinite(value) else None for name, value in limits.items()},
        "rounds": [],
        "startedAt": state.now_iso(),
    }
    if item:
        record["itemId"] = item["itemId"]
        record["itemDigest"] = item["digest"]

    def finish(outcome: str, reason: str = "", **extra: Any) -> Dict[str, Any]:
        record.update({"outcome": outcome, "finishedAt": state.now_iso(), **extra})
        rounds = record["rounds"]
        record["builderRan"] = bool(rounds) and runner in agent_runners.EDITING_RUNNERS
        record["usage"] = token_usage.summarize_usage(
            [entry.get("usage") for entry in rounds] if record["builderRan"] else []
        )
        if rounds and rounds[-1].get("failureSignature"):
            record["failureSignature"] = rounds[-1]["failureSignature"]
        if reason:
            record["reason"] = reason
        state.write_json_atomic(record_path, record)
        summary = {
            "outcome": outcome,
            "converged": outcome == "converged",
            "runId": run_id,
            "runner": record["runner"]["name"],
            "builderRan": record["builderRan"],
            "usage": record["usage"],
            "roundsExecuted": len(record["rounds"]),
            "maxRounds": max_rounds,
            "record": f"$ZEROBOT_HOME/{state.state_relative(record_path)}",
            **{key: record[key] for key in (
                "reason", "base", "branch", "worktree", "candidateCommit", "evidenceCommit",
                "mainTreeDirty", "gate", "failureSignature", "costUsd",
            ) if key in record},
        }
        if record.get("mainTreeDirty"):
            summary["note"] = "Uncommitted changes in your working tree were not part of this run's base."
        return summary

    try:
        runner = agent_runners.validate_runner(runner)
        record["runner"]["name"] = runner
        validate_limits(runner, max_rounds, max_minutes, runner_timeout, budget_usd, max_tokens=max_tokens)
        _bounded_timeout(verify_timeout, MAX_VERIFY_TIMEOUT, "--verify-timeout")
        specs = list(verify or []) + ([verify_cmd] if verify_cmd.strip() else [])
        steps = item["verify"] if item else parse_verify_steps(specs, verify_timeout)
        if not workspace.is_dir():
            raise ValueError("--workspace must name a Git project directory")
        base_commit = state.resolve_base(workspace, base)
        record["base"] = {"ref": base, "commit": base_commit}
        record["mainTreeDirty"] = state.main_tree_dirty(workspace)
    except ValueError as exc:
        return finish("refused", str(exc))

    if runner == "verify-only":
        max_rounds = 1
        record["limits"]["maxRounds"] = 1
    stop = state.stop_requested(workspace)
    if stop:
        return finish("stopped", f"stop file present ({stop})")

    branch = f"00bot/{run_id}"
    worktree = paths["worktree"]
    repair = None
    if item and item["itemId"].startswith("repair:"):
        repair = {**item, "runBranch": branch, "runCommit": base_commit}
    deadline = time.monotonic() + max_minutes * 60
    deadline_reason = f"--max-minutes {max_minutes} reached"
    lock = contextlib.nullcontext() if _lock_held else state.project_lock(workspace, run_id, stale_after_sec=600)
    try:
        with lock:
            try:
                state.add_worktree(workspace, worktree, branch, base_commit)
            except RuntimeError as exc:
                return finish("refused", f"could not create the run worktree: {exc}")
            keep = False
            outcome, reason = "failed", f"verification still failing after {max_rounds} round(s)"
            session_id: Optional[str] = None
            budget = Decimal(str(budget_usd)) if budget_usd is not None else None
            spent = Decimal(0)
            session_spent = Decimal(0)
            used_tokens: Optional[int] = None
            prior_tail = ""
            prior_failure_evidence = []
            seen_signatures = {previous_signature} if previous_signature else set()
            candidate_tree = None
            generated = []
            try:
                if not steps:
                    steps = detect_verify_steps(worktree, verify_timeout)
                if not steps:
                    return finish("refused", 'no test command detected; pass the real check with --verify "<command>"')
                record["verify"] = steps
                builder_id = ""
                instructions = ""
                allowed = []
                if runner in agent_runners.EDITING_RUNNERS:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return finish("limit", deadline_reason)
                    record["runner"]["version"] = agent_runners.cli_version(runner, remaining)
                    builder_steps = [] if repair else steps
                    bots = provision_project_bots(state.project_key(workspace), workspace.name, builder_steps)
                    builder_id = bots["builder_id"]
                    instructions = build_instructions(builder_id, goal, builder_steps, repair is not None)
                    allowed = [step["argv"] for step in builder_steps if step.get("cwd", ".") == "."]
                for round_num in range(1, max_rounds + 1):
                    stop = state.stop_requested(workspace)
                    if stop:
                        outcome, reason = "stopped", f"stop file present ({stop})"
                        break
                    if budget is not None and spent >= budget:
                        outcome, reason = "limit", f"--budget-usd {budget_usd} spent"
                        break
                    if max_tokens is not None and used_tokens is not None and used_tokens >= max_tokens:
                        outcome, reason = "limit", f"--max-tokens {max_tokens} spent"
                        break

                    brief = build_brief(instructions, round_num, max_rounds, prior_tail)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        outcome, reason = "limit", deadline_reason
                        break
                    try:
                        turn = agent_runners.run_round(
                            runner=runner,
                            worktree=worktree,
                            goal_line="Implement the goal in the run instructions and address any verification failures.",
                            brief=brief,
                            allowed_bash=allowed,
                            session_id=session_id,
                            budget_usd=None if budget is None else float(budget - spent),
                            spent_usd=float(session_spent),
                            runner_version=record["runner"].get("version", ""),
                            timeout_sec=min(runner_timeout, remaining),
                            scratch_dir=paths["run_dir"],
                            model=model,
                        )
                    except agent_runners.RunnerRefused as exc:
                        outcome, reason = "refused", str(exc)
                        break
                    if not session_id or session_id != turn["session_id"]:
                        session_spent = Decimal(0)
                    session_id = turn["session_id"]
                    if turn["cost_usd"] is not None:
                        cost = Decimal(str(turn["cost_usd"]))
                        spent += cost
                        session_spent += cost
                    if runner == "claude":
                        if turn["cost_usd"] is None or record.get("costUsd", 0) is None:
                            record["costUsd"] = None
                        else:
                            record["costUsd"] = float(spent)

                    previous_tree = candidate_tree
                    runner_failed = turn["timed_out"] or turn["exit_code"] != 0
                    budget_unknown = budget is not None and turn["cost_usd"] is None
                    over_budget = turn.get("budget_exhausted", False) or (budget is not None and spent > budget)
                    executed = []
                    verification_error = ""
                    used_tokens = None
                    over_tokens = False
                    tokens_unknown = False
                    if max_tokens is not None and runner in agent_runners.EDITING_RUNNERS:
                        turn_tokens = turn.get("usage", {}).get("totalTokens") if isinstance(turn.get("usage"), dict) else None
                        if turn_tokens is None:
                            tokens_unknown = True
                        else:
                            prior_tokens = token_usage.summarize_usage([r.get("usage") for r in record["rounds"]]).get("totalTokens") or 0
                            used_tokens = prior_tokens + turn_tokens
                            over_tokens = used_tokens > max_tokens
                    if not runner_failed and not budget_unknown and not over_budget and not tokens_unknown and not over_tokens:
                        try:
                            _require_checkout(worktree, branch, base_commit)
                            if builder_id:
                                candidate_tree = state.stage_candidate(worktree, generated)
                            executed = _verify(worktree, steps, deadline, repair)
                            _require_checkout(worktree, branch, base_commit)
                            if candidate_tree:
                                generated = state.check_candidate(worktree, candidate_tree)
                        except (OSError, RuntimeError, ValueError) as exc:
                            verification_error = str(exc)
                    deadline_reached = time.monotonic() >= deadline
                    failed = [entry for entry in executed if not entry["result"]["passed"]]
                    passed = not verification_error and not deadline_reached and len(executed) == len(steps) and not failed
                    failure_evidence = [
                        (entry["result"]["id"], entry["result"]["exitCode"], entry["result"]["timedOut"], entry["tail"])
                        for entry in failed
                    ]
                    round_record = {
                        "round": round_num,
                        "runnerExitCode": turn["exit_code"],
                        "runnerTimedOut": turn["timed_out"],
                        "costUsd": turn["cost_usd"],
                        "usage": turn.get("usage"),
                        "steps": [entry["result"] for entry in executed],
                        "passed": passed,
                    }
                    if failed:
                        prior_tail = summarize_failures(failed)
                        signature = failure_signature(failed[0])
                        round_record["failureSignature"] = signature
                        if builder_id and signature in seen_signatures:
                            step_id = failed[0]["result"]["id"]
                            harness.record_lesson(
                                builder_id, _step_rule(step_id),
                                f"Repeated verification failure in run {run_id}.", allow_promotion=False,
                            )
                        seen_signatures.add(signature)
                        state.write_json_atomic(
                            paths["run_dir"] / f"round-{round_num}.tail.json",
                            {"step": failed[0]["result"]["id"], "tail": prior_tail},
                        )
                    record["rounds"].append(round_record)
                    state.write_json_atomic(record_path, record)
                    if deadline_reached:
                        outcome, reason = "limit", deadline_reason
                        break
                    if over_budget:
                        outcome, reason = "limit", "the builder exhausted its spend limit"
                        if budget is not None:
                            reason = f"--budget-usd {budget_usd} exhausted"
                        break
                    if over_tokens:
                        outcome, reason = "limit", f"--max-tokens {max_tokens} exhausted"
                        break
                    if runner_failed:
                        reason = "builder timed out" if turn["timed_out"] else f"builder exited with code {turn['exit_code']}"
                        break
                    if budget_unknown:
                        outcome, reason = "limit", f"--budget-usd {budget_usd}: cost unavailable"
                        break
                    if tokens_unknown:
                        outcome, reason = "limit", f"--max-tokens {max_tokens}: token usage unavailable"
                        break
                    if verification_error:
                        reason = f"verification failed: {verification_error}"
                        break
                    if builder_id:
                        append_autopilot_transcript(builder_id, round_num, goal, passed)
                    if passed:
                        outcome, reason = "converged", ""
                        break
                    if budget is not None and spent >= budget:
                        outcome, reason = "limit", f"--budget-usd {budget_usd} spent"
                        break
                    if max_tokens is not None and used_tokens is not None and used_tokens >= max_tokens:
                        outcome, reason = "limit", f"--max-tokens {max_tokens} spent"
                        break
                    if previous_tree and candidate_tree == previous_tree and failure_evidence == prior_failure_evidence:
                        reason = "no progress after retry: candidate files and verification failures are unchanged"
                        break
                    prior_failure_evidence = failure_evidence

                if outcome == "converged" and runner == "verify-only":
                    reason = "Verification passed. No builder ran (verify-only)."
                elif outcome == "converged":
                    try:
                        _require_checkout(worktree, branch, base_commit)
                        commit = state.commit_candidate(worktree, candidate_tree, f"00bot: verified candidate for run {run_id}")
                    except RuntimeError as exc:
                        keep = True
                        outcome, reason = "failed", f"verification passed but the commit failed ({exc}); worktree kept for review"
                    else:
                        keep = True
                        if commit:
                            record["candidateCommit"] = commit
                            if repair:
                                import repair_work

                                final = repair_work.verify_repair(worktree, {**repair, "runCommit": commit}, deadline, final=True)
                                record["repairChecks"] = [entry["result"] for entry in final]
                                if time.monotonic() >= deadline:
                                    outcome, reason = "limit", deadline_reason
                                elif len(final) != len(steps) or not all(entry["result"]["passed"] for entry in final):
                                    outcome, reason = "failed", "FactGate checks failed on the committed candidate"
                                else:
                                    record["evidenceCommit"] = state.resolve_base(worktree, "HEAD")
                            if outcome == "converged":
                                _record_success(builder_id, steps, run_id, len(record["rounds"]))
                        else:
                            reason = "verification already passed with no changes; nothing to commit"
                    gate = _gate_summary(worktree)
                    if gate is not None:
                        record["gate"] = gate
                if outcome != "converged" and keep_failed:
                    keep = True
            except agent_runners.RunnerRefused as exc:
                outcome, reason = "refused", str(exc)
            except (OSError, RuntimeError, ValueError) as exc:
                outcome, reason = "failed", str(exc)
                if time.monotonic() >= deadline:
                    outcome, reason = "limit", deadline_reason
                keep = keep_failed or "candidateCommit" in record
            finally:
                if keep:
                    record["branch"] = branch
                    if outcome == "converged" and "candidateCommit" in record:
                        state.remove_worktree(workspace, worktree)
                    elif outcome == "converged":
                        state.remove_worktree(workspace, worktree, branch)
                        record.pop("branch", None)
                    else:
                        record["worktree"] = f"$ZEROBOT_HOME/{state.state_relative(worktree)}"
                else:
                    state.remove_worktree(workspace, worktree, branch)
            return finish(outcome, reason)
    except state.LockHeld as exc:
        return finish("refused", str(exc))


def main(argv: Optional[List[str]] = None) -> int:
    """`00bot-autopilot` is the same command as `00bot autopilot`."""
    return harness.main(["autopilot", *(sys.argv[1:] if argv is None else argv)])


if __name__ == "__main__":
    sys.exit(main())
