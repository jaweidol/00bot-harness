"""Local console for explicitly registered software factory workspaces."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import autopilot
import autopilot_state as state
import factory
import factory_discovery
import factory_dispatch
import factory_reports as reports
import work_queue
from factory_routing import ModelPolicy


ASSETS = {
    "/": ("index.html", "text/html"),
    "/factory/desk.css": ("desk.css", "text/css"),
    "/factory/desk.js": ("desk.js", "text/javascript"),
    "/factory/elements.js": ("elements.js", "text/javascript"),
    "/factory/evidence.js": ("evidence.js", "text/javascript"),
    "/factory/evolution.js": ("evolution.js", "text/javascript"),
}
ACTION_FIELDS = {
    "scan": {"requestId"},
    "evolve": {"requestId"},
    "run": {"requestId", "goal"},
    "rework": {"requestId", "runId", "goal"},
    "accept": {"runId"},
    "start": {"requestId", "itemId", "digest"},
    "auto": {"requestId", "itemId", "digest", "items"},
    "pause": set(),
    "resume": set(),
}


def _config(options: dict) -> dict:
    runner = options["runner"]
    jobs = options.get("jobs", 2)
    factory.validate_factory_options(runner, jobs)
    autopilot.validate_limits(runner, options.get("max_rounds", 3), options.get("max_minutes", 30),
                              options.get("runner_timeout", 900), options.get("budget_usd"))
    names = ("model", "planner_model", "reviewer_model", "core_model", "fast_model")
    policy = ModelPolicy(**{key: options.get(key, "") for key in names})
    models = {
        "builder": policy.model,
        "planner": policy.observer("planner").model,
        "reviewer": policy.observer("reviewer").model,
        "core": policy.core_model, "fast": policy.fast_model,
    }
    if any(not isinstance(name, str) or name.lstrip().startswith("-") for name in models.values()):
        raise ValueError("Invalid factory model")
    if any(type(options.get(key, True)) is not bool for key in (
        "optimize_context", "reuse_lessons", "route_skills", "direct_fix", "speculative_review", "parallel_checks",
    )):
        raise ValueError("Invalid factory routing settings")
    return {
        "runner": runner, "jobs": jobs, "maxIterations": options.get("max_rounds", 3),
        "maxMinutes": options.get("max_minutes", 30), "budgetUsd": options.get("budget_usd"),
        "autoLimit": factory_dispatch.MAX_AUTO_ATTEMPTS,
        "models": {key: reports._text(value, 128) for key, value in models.items()},
        "optimizeContext": options.get("optimize_context", True),
        "reuseLessons": options.get("reuse_lessons", True),
        "routeSkills": options.get("route_skills", True),
        "verifySteps": len(options.get("verify", [])),
    }


def _candidate(run: dict) -> Optional[str]:
    """Only offer product decisions on a checked and independently approved version."""
    if run["workflow"] != "factory" or run["outcome"] != "converged" or not run["iterations"]:
        return None
    last = run["iterations"][-1]
    if last.get("review", {}).get("approved") is not True:
        return None
    if not last["checks"] or not all(check.get("passed") is True for check in last["checks"]):
        return None
    return run.get("candidateCommit") or run.get("base", {}).get("commit")


def _decision(workspace: Path, run: dict, commit: str, *, accept: bool = False) -> Optional[dict]:
    # A business decision is independent of the run journal and FactGate evidence.
    path = reports._local(state.project_dir(workspace, create=False), "runs", run["runId"], "decision.json")
    if path.exists():
        reports._check_file(path)
        saved = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(saved, dict) or saved.get("commit") != commit:
            raise ValueError("Invalid decision")
        timestamp = saved.get("acceptedAt")
        if not isinstance(timestamp, str) or not reports.TIMESTAMP.fullmatch(timestamp):
            raise ValueError("Invalid decision time")
        return {"commit": commit, "acceptedAt": timestamp}
    if accept:
        decision = {"commit": commit, "acceptedAt": state.now_iso()}
        state.write_json_atomic(path, decision)
        return decision
    return None


def _continued_item(workspace: Path, run: dict, steps: list[dict]) -> Optional[dict]:
    """Rebind checked tasks to the queue or to the server's own verification arguments."""
    if not run.get("itemId"):
        return None
    if run["itemId"].startswith(("discovery:", "self:")):
        if not steps or not run.get("itemDigest") or factory_discovery._verify_digest(steps) != run.get("verifyDigest"):
            raise RuntimeError("无法确认原验证配置，请使用相同的 --verify 参数启动工作台后重试。")
        return {
            "itemId": run["itemId"], "digest": run["itemDigest"], "verify": steps,
            "selfUpgrade": run.get("selfUpgrade") is True or run["itemId"].startswith("self:"),
        }
    for item in work_queue.load_queue(workspace):
        if item["itemId"] == run["itemId"] and item["digest"] == run.get("itemDigest"):
            if run.get("selfUpgrade") is True:
                item["selfUpgrade"] = True
            return item
    raise RuntimeError("原队列任务的验证配置已变更，请核对后从队列重新运行。")


class Console:
    def __init__(self, workspaces: list[Path], options: Optional[dict]):
        settings = {"runner": "codex", **(options or {})}
        self._steps = autopilot.parse_verify_steps(
            settings.get("verify", []), settings.get("verify_timeout", autopilot.DEFAULT_VERIFY_TIMEOUT),
        )
        self.config = _config(settings)
        self.dispatch = factory_dispatch.FactoryDispatch(settings)
        self.projects = {}
        for path in workspaces:
            root = Path(path).resolve()
            if not root.is_dir():
                raise ValueError(f"Missing project directory: {path}")
            git = state.git(root, ["rev-parse", "--show-toplevel"], check=False)
            if git.returncode or Path(git.stdout.strip()).resolve() != root:
                raise ValueError(f"--workspace must be a Git project root: {path}")
            key = state.project_key(root)
            if key in self.projects and self.projects[key] != root:
                raise ValueError("Conflicting project identifiers")
            self.projects[key] = root

    def _workspace(self, key: str) -> Path:
        if not isinstance(key, str) or key not in self.projects:
            raise KeyError("Unknown project")
        workspace = self.projects[key]
        if not workspace.is_dir() or workspace.resolve() != workspace:
            raise RuntimeError("项目目录已变更，请重新启动工作台。")
        reports._local(state.home(), "projects", key)
        return workspace

    @staticmethod
    def _status(status: dict) -> dict:
        if status.get("reason"):
            status["reason"] = reports._text(status["reason"].partition("\n")[0], 512)
        return status

    def projects_view(self) -> dict:
        projects = []
        for key, root in self.projects.items():
            try:
                workspace = self._workspace(key)
                summary = reports.project_summary(workspace)
                summary["dispatch"] = self._status(self.dispatch.status(workspace))
                projects.append(summary)
            except (ValueError, RuntimeError, OSError):
                projects.append({"id": key, "name": reports._text(root.name), "error": "项目状态无法读取"})
        return {"projects": projects, "config": self.config}

    def project_view(self, key: str, run_id: str = "") -> dict:
        workspace = self._workspace(key)
        detail = reports.project_detail(workspace, run_id)
        run = detail["run"]
        candidate = _candidate(run) if run else None
        detail.update(
            id=key, dispatch=self._status(self.dispatch.status(workspace)), candidate=candidate,
            decision=_decision(workspace, run, candidate) if candidate else None,
        )
        return detail

    def action(self, data: dict) -> tuple[int, dict]:
        action = data.get("action")
        if not isinstance(action, str) or action not in ACTION_FIELDS:
            raise ValueError("Unknown action")
        if set(data) != {"project", "action"} | ACTION_FIELDS[action]:
            raise ValueError("Unexpected or missing fields")
        workspace = self._workspace(data["project"])
        payload = {key: value for key, value in data.items() if key != "project"}
        if "requestId" in payload and not reports.RUN_ID.fullmatch(
            payload["requestId"] if isinstance(payload["requestId"], str) else ""
        ):
            raise ValueError("Invalid request identifier")
        if "goal" in payload:
            goal = payload["goal"]
            if not work_queue._text(goal) or len(goal) > 4000:
                raise ValueError("Invalid goal")
            payload["goal"] = goal.strip()
        if action in ("accept", "rework"):
            run = reports.get_run(workspace, payload.pop("runId"))
            commit = _candidate(run)
            if not commit or state.resolve_base(workspace, commit) != commit:
                raise RuntimeError("请先选择通过验证和独立审查的工厂候选版本。")
            if action == "accept":
                return 200, {"decision": _decision(workspace, run, commit, accept=True)}
            item = _continued_item(workspace, run, self._steps)
            payload.update(base=commit, parent_run_id=run["runId"], item=item)
        status = self._status(self.dispatch.action(workspace, payload))
        return (200 if action in ("pause", "resume") else 202), {"dispatch": status}
