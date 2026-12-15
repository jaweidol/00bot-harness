"""Exercise the software factory console over loopback HTTP with offline model replies."""

from __future__ import annotations

import http.client
import json
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from test_autopilot import AutopilotTestBase, git

import agent_runners
import autopilot
import autopilot_state as state
import factory
import factory_discovery
import web_ui


TOKEN = "test-factory-token"
PROJECTS = "/api/factory/projects"
ACTION = "/api/factory/action"


def reply(payload=None):
    return {
        "exit_code": 0, "timed_out": False, "summary": json.dumps(payload), "cost_usd": 0.01,
        "usage": {"inputTokens": 8, "outputTokens": 2, "cacheReadTokens": 3},
    }


def plan(task):
    return reply({
        "requirements": ["Create a completion marker"],
        "architecture": "Keep markers and notes in plain text files",
        "tasks": [{"id": task, "role": "developer", "goal": task, "dependsOn": []}],
    })


class FactoryUITests(AutopilotTestBase):
    def setUp(self):
        super().setUp()
        self.other_repo = self.make_repo("other-shop")
        self.server = web_ui.make_server(
            "127.0.0.1", 0, token=TOKEN, workspaces=[self.repo, self.other_repo],
            options={
                "runner": "claude", "verify": ["python3 check.py"], "model": "general",
                "core_model": "core", "fast_model": "fast", "reviewer_model": "review",
                "optimize_context": False, "reuse_lessons": False,
            },
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        try:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
        finally:
            super().tearDown()

    def request(self, path, *, data=None, token=TOKEN, origin=None):
        headers = {"X-00bot-Token": token} if token is not None else {}
        if origin is not None:
            headers["Origin"] = origin
        if data is not None:
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request("GET" if data is None else "POST", path,
                               body=None if data is None else json.dumps(data), headers=headers)
            response = connection.getresponse()
            body = response.read().decode("utf-8")
            if response.headers.get_content_type() == "application/json":
                body = json.loads(body)
            return response.status, body
        finally:
            connection.close()

    def project_ids(self):
        status, body = self.request(PROJECTS)
        self.assertEqual(status, 200, body)
        self.assertNotIn(str(self.tmp), json.dumps(body))
        projects = {project["name"]: project["id"] for project in body["projects"]}
        self.assertEqual(projects.keys(), {self.repo.name, self.other_repo.name})
        return projects[self.repo.name], projects[self.other_repo.name]

    @staticmethod
    def project_url(project, run_id=None):
        query = {"project": project}
        if run_id is not None:
            query["run"] = run_id
        return "/api/factory/project?" + urlencode(query)

    def post_run(self, project, goal, parent=None):
        data = {"project": project, "goal": goal, "requestId": str(uuid4()), "action": "run"}
        if parent is not None:
            data.update(action="rework", runId=parent)
        status, body = self.request(ACTION, data=data, origin=f"http://127.0.0.1:{self.port}")
        self.assertEqual(status, 202, body)

    def finished_dispatch(self, project):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            status, body = self.request(self.project_url(project))
            self.assertEqual(status, 200, body)
            if not body["dispatch"]["running"]:
                return body["dispatch"]
            time.sleep(0.025)
        self.fail(f"Factory run did not finish: {body}")

    def finished_run(self, project, *, previous=None):
        dispatch = self.finished_dispatch(project)
        self.assertIsNotNone(dispatch["runId"], dispatch)
        self.assertNotEqual(dispatch["runId"], previous)
        status, selected = self.request(self.project_url(project, dispatch["runId"]))
        self.assertEqual(status, 200, selected)
        return selected["run"]

    def test_evolution_actions_use_server_settings_and_reject_browser_overrides(self):
        project, _ = self.project_ids()
        config = self.request(PROJECTS)[1]["config"]
        self.assertEqual(config["models"], {
            "planner": "core", "reviewer": "review", "builder": "general", "core": "core", "fast": "fast",
        })
        for action in ("scan", "evolve"):
            data = {"action": action, "project": project, "requestId": str(uuid4())}
            with self.subTest(action=action):
                self.assertEqual(self.request(ACTION, data={"action": action, "project": project})[0], 400)
                self.assertEqual(self.request(ACTION, data={**data, "project": "unknown"})[0], 404)
                for field in ("verify", "base", "goal", "core_model", "scan_only", "deliver", "merge"):
                    self.assertEqual(self.request(ACTION, data={**data, field: "override"})[0], 400)
                response = {"outcome": "clean", "reason": "No work"}
                with patch("factory_evolution.run_cycle", return_value=response) as cycle:
                    status, body = self.request(ACTION, data=data)
                    self.assertEqual(status, 202, body)
                    result = self.finished_dispatch(project)
                    self.assertIsNone(result["runId"])
                    self.assertEqual((result["outcome"], result["reason"]), ("clean", "No work"))
                    self.assertTrue(self.request(ACTION, data=data)[1]["dispatch"]["duplicate"])
                    cycle.assert_called_once()
                    self.assertEqual(cycle.call_args.args, (self.repo.resolve(),))
                    options = cycle.call_args.kwargs
                    self.assertTrue(options["_lock_held"])
                    self.assertEqual(options["scan_only"], action == "scan")
                    self.assertEqual(options["verify"], ["python3 check.py"])
                    self.assertEqual((options["core_model"], options["fast_model"]), ("core", "fast"))
                    self.assertFalse(options["reuse_lessons"])
                    self.assertFalse(options["optimize_context"])

    def test_scan_reproduces_failure_without_dispatching_a_builder(self):
        project, other = self.project_ids()
        before = self.snapshot()
        data = {"action": "scan", "project": project, "requestId": str(uuid4())}
        with patch.object(agent_runners, "run_observer") as observer, \
                patch.object(agent_runners, "run_round") as builder:
            status, body = self.request(ACTION, data=data)
            self.assertEqual(status, 202, body)
            result = self.finished_dispatch(project)
            self.assertEqual(result["outcome"], "discovered", result)
            observer.assert_not_called()
            builder.assert_not_called()
        detail = self.request(self.project_url(project))[1]
        self.assertEqual(detail["runs"], [])
        cycle = detail["evolution"]
        self.assertEqual(cycle["baseCommit"], before["head"])
        self.assertEqual(cycle["discovery"]["outcome"], "discovered")
        self.assertTrue(cycle["discovery"]["items"][0]["itemId"].startswith("discovery:"))
        self.assertNotIn("python3 check.py", json.dumps(cycle))
        self.assertFalse(self.request(self.project_url(other))[1].get("evolution"))
        self.assertEqual(self.snapshot(), before)

    def test_evolve_repairs_discovered_failure_and_keeps_candidate_isolated(self):
        project, _ = self.project_ids()
        before = self.snapshot()
        data = {"action": "evolve", "project": project, "requestId": str(uuid4())}

        def repair(worktree, **kwargs):
            (worktree / "fixed.txt").write_text("ok\n", encoding="utf-8")
            return reply()

        replies = [plan("repair"), reply({"approved": True, "findings": []})]
        with patch.object(agent_runners, "run_observer", side_effect=replies), \
                patch.object(agent_runners, "run_round", side_effect=repair) as builder:
            status, body = self.request(ACTION, data=data)
            self.assertEqual(status, 202, body)
            run = self.finished_run(project)
            self.assertEqual(run["outcome"], "converged", run)
            builder.assert_called_once()
        cycle = self.request(self.project_url(project))[1]["evolution"]
        self.assertEqual((cycle["source"], cycle["runId"]), ("discovery", run["runId"]))
        self.assertEqual(cycle["itemId"], run["itemId"])
        self.assertEqual(git(self.repo, "show", run["candidateCommit"] + ":fixed.txt"), "ok")
        self.assertTrue(run["iterations"][-1]["review"]["approved"])
        self.assertTrue(run["iterations"][-1]["checks"][0]["passed"])
        self.assertEqual(self.snapshot(), before)

    def test_discovered_and_self_rework_bind_only_server_checks(self):
        project, _ = self.project_ids()
        checks = autopilot.parse_verify_steps(["python3 check.py"])
        for source in ("discovery", "self"):
            run_id = state.new_run_id()
            path = state.run_paths(self.repo, run_id)["run_dir"] / "run.json"
            record = {
                "runId": run_id, "workflow": "factory", "outcome": "converged",
                "candidateCommit": git(self.repo, "rev-parse", "HEAD"),
                "itemId": f"{source}:marker", "itemDigest": "a" * 64, "verifyDigest": "b" * 64,
                "selfUpgrade": True, "verify": [{"id": "untrusted", "argv": ["ignored"]}],
                "iterations": [{"checks": [{"id": "step-1", "passed": True}],
                                "review": {"approved": True, "findings": []}}],
            }
            data = {"project": project, "goal": "Follow up", "requestId": str(uuid4()),
                    "action": "rework", "runId": run_id}
            with self.subTest(source=source), patch.object(factory, "run_factory") as runner:
                state.write_json_atomic(path, record)
                self.assertEqual(self.request(ACTION, data=data)[0], 409)
                runner.assert_not_called()
                record["verifyDigest"] = factory_discovery._verify_digest(checks)
                state.write_json_atomic(path, record)
                runner.return_value = {"outcome": "converged", "runId": state.new_run_id()}
                self.assertEqual(self.request(ACTION, data=data)[0], 202)
                self.assertEqual(self.finished_dispatch(project)["outcome"], "converged")
                runner.assert_called_once()
                item = runner.call_args.kwargs["item"]
                self.assertEqual(item["verify"], checks)
                self.assertTrue(item["selfUpgrade"])

    def test_run_repairs_failed_check_then_rework_starts_at_candidate(self):
        project, other = self.project_ids()
        before = self.snapshot()
        approval = reply({"approved": True, "findings": []})

        def draft(worktree, **kwargs):
            (worktree / "draft.txt").write_text("started\n", encoding="utf-8")
            return reply()

        def repair(worktree, **kwargs):
            (worktree / "fixed.txt").write_text("ok\n", encoding="utf-8")
            return reply()

        def add_note(worktree, **kwargs):
            self.assertEqual(git(worktree, "rev-parse", "HEAD"), first["candidateCommit"])
            self.assertEqual((worktree / "fixed.txt").read_text(encoding="utf-8"), "ok\n")
            (worktree / "notes.txt").write_text("follow-up\n", encoding="utf-8")
            return reply()

        def build(**kwargs):
            return next(edits)(**kwargs)

        edits = iter((draft, repair, add_note))
        # A failed check goes straight to one fix builder, so the planner runs once per run.
        replies = [plan("draft"), approval, plan("note"), approval]
        synthetic_secret = "fixture-secret-value"
        goal = f"Create a completion marker\nSource: {self.repo}\ntoken={synthetic_secret}"
        with patch.object(agent_runners, "run_observer", side_effect=replies) as observer, \
                patch.object(agent_runners, "run_round", side_effect=build):
            self.post_run(project, goal)
            first = self.finished_run(project)
            self.assertEqual(first["outcome"], "converged", first)
            self.assertEqual([step["status"] for step in first["iterations"]], ["verification-failed", "approved"])
            failure, success = first["iterations"]
            self.assertFalse(failure["checks"][0]["passed"])
            self.assertEqual(failure["checks"][0]["exitCode"], 1)
            self.assertTrue(success["checks"][0]["passed"])
            self.assertTrue(success["review"]["approved"])
            self.assertEqual(first["usage"]["totalTokens"], 40)
            self.assertEqual(first["usageByStage"]["builder"]["totalTokens"], 20)
            self.assertEqual(first["costUsd"], 0.04)
            self.assertNotIn(str(self.repo), first["goal"])
            self.assertNotIn(synthetic_secret, first["goal"])
            self.assertEqual(observer.call_count, 2)

            status, body = self.request(self.project_url(other))
            self.assertEqual(status, 200, body)
            self.assertEqual(body["runs"], [])
            self.assertEqual(self.request(self.project_url(other, first["runId"]))[0], 404)

            self.post_run(project, "Add an operator note", parent=first["runId"])
            child = self.finished_run(project, previous=first["runId"])
            self.assertEqual(child["outcome"], "converged", child)
            self.assertEqual(child["parentRunId"], first["runId"])
            self.assertEqual(child["base"]["commit"], first["candidateCommit"])
            self.assertEqual(git(self.repo, "rev-parse", f"{child['candidateCommit']}^"), first["candidateCommit"])
            self.assertEqual(git(self.repo, "show", f"{child['candidateCommit']}:notes.txt"), "follow-up")

        status, body = self.request(ACTION, data={"project": project, "action": "accept", "runId": child["runId"]})
        self.assertEqual(status, 200, body)
        status, body = self.request(self.project_url(project, child["runId"]))
        self.assertEqual(status, 200, body)
        self.assertTrue(body["decision"]["acceptedAt"])
        self.assertEqual(body["run"]["outcome"], "converged")
        self.assertEqual(self.snapshot(), before)

    def test_factory_routes_require_token_and_allowlisted_projects(self):
        project, _ = self.project_ids()
        data = {"project": project, "goal": "Create a completion marker", "requestId": str(uuid4()), "action": "run"}
        self.assertEqual(self.request(PROJECTS, token=None)[0], 401)
        self.assertEqual(self.request(self.project_url(project), token="wrong")[0], 401)
        self.assertEqual(self.request(ACTION, data=data, token=None)[0], 401)
        self.assertEqual(self.request(ACTION, data=data, origin="http://foreign.invalid")[0], 403)

        outsider = self.make_repo("unregistered-shop")
        self.assertEqual(self.request(self.project_url(str(outsider)))[0], 404)
        self.assertEqual(self.request(ACTION, data={**data, "project": str(outsider)})[0], 404)
        for field, value in (("workspace", str(outsider)), ("verify", ["python3 other_check.py"])):
            with self.subTest(field=field):
                self.assertEqual(self.request(ACTION, data={**data, field: value})[0], 400)

        status, body = self.request(self.project_url(project))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["runs"], [])
        self.assertFalse(body["dispatch"]["running"])

    def test_factory_and_bot_pages_remain_available(self):
        status, home = self.request("/", token=None)
        self.assertEqual(status, 200)
        status, script = self.request("/factory/evolution.js", token=None)
        self.assertEqual(status, 200)
        self.assertIn("renderEvolution", script)
        status, bots = self.request("/bots", token=None)
        self.assertEqual(status, 200)
        self.assertIn("Make-Bot-UI Control Plane", bots)
        self.assertNotEqual(home, bots)


if __name__ == "__main__":
    unittest.main()
