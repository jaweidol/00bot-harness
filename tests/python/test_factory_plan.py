"""Offline checks for factory project summaries and task graphs."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))

import factory_plan


class ProjectInspectionTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="00bot-plan-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.repo = self.root / "project"
        subprocess.run(["git", "init", "--quiet", str(self.repo)], check=True)

    def track(self, files: dict[str, str]) -> None:
        for name, content in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        subprocess.run(["git", "update-index", "--add", "--", *files], cwd=self.repo, check=True)

    def test_project_signals_only_use_tracked_regular_files(self) -> None:
        self.track({
            "web/package.json": "{}",
            "web/login.test.ts": "// TODO synthetic detail\n",
            "api/service.py": "# FIXME synthetic detail\n",
            "tests/test_login.py": "pass\n",
            ".env": "synthetic detail",
            "secrets/hidden.go": "// TODO synthetic detail\n",
            "vendor/generated.rs": "// TODO generated\n",
        })
        (self.repo / "api/service.py").write_text("pass\n", encoding="utf-8")
        (self.repo / "untracked.rb").write_text("# TODO\n", encoding="utf-8")
        outside = self.root / "outside"
        outside.write_text("// TODO synthetic detail\n", encoding="utf-8")
        (self.repo / "linked.java").symlink_to(outside)
        subprocess.run(["git", "update-index", "--add", "linked.java"], cwd=self.repo, check=True)
        summary = factory_plan.inspect_project(self.repo)
        self.assertEqual(summary["stack"], ["Node.js", "Python", "TypeScript"])
        self.assertEqual(summary["directories"], ["web", "api", "tests"])
        self.assertEqual(summary["tests"], {"files": 2})
        self.assertEqual(summary["debtSignals"], {"sampledSourceFiles": 3, "todoFixmeLines": 2})
        self.assertFalse(summary["truncated"])
        for sensitive in ("synthetic detail", "secrets", ".env", str(self.root), "linked.java"):
            self.assertNotIn(sensitive, json.dumps(summary))

    def test_summary_is_bounded_and_repeatable(self) -> None:
        self.track({f"module-{index:02d}/main.py": "# TODO\n" for index in range(25)})
        with patch.object(factory_plan, "MAX_FILES", 20), patch.object(factory_plan, "MAX_DEBT_SAMPLE", 5):
            summary = factory_plan.inspect_project(self.repo)
            self.assertEqual(summary, factory_plan.inspect_project(self.repo))
        self.assertTrue(summary["truncated"])
        self.assertEqual(len(summary["directories"]), 16)
        self.assertEqual(summary["debtSignals"], {"sampledSourceFiles": 5, "todoFixmeLines": 5})

    def test_missing_index_is_distinct_from_no_matches(self) -> None:
        self.track({"src/main.py": "pass\n"})
        self.assertEqual(factory_plan.inspect_project(self.repo)["debtSignals"]["todoFixmeLines"], 0)
        with self.assertRaisesRegex(ValueError, "tracked files"):
            factory_plan.inspect_project(self.root)

    def test_prompt_supplies_data_and_verification_ids_only(self) -> None:
        project = {"stack": ["Python"]}
        steps = [{"id": "unit", "argv": ["check", "synthetic detail"]}]
        prompt = factory_plan.planning_prompt("登录\n重试", project, steps, "invalid response")
        self.assertTrue(prompt.startswith("00bot factory planner\n"))
        for phrase in ("read-only", "acceptance", "frontend/backend contract", "parallel", "dependsOn"):
            self.assertIn(phrase, prompt)
        self.assertNotIn("synthetic detail", prompt)
        self.assertEqual(json.loads(prompt.splitlines()[-1]), {
            "goal": "登录\n重试", "project": project, "verificationStepIds": ["unit"], "feedback": "invalid response",
        })


def task(identifier: str, *dependencies: str) -> dict:
    return {"id": identifier, "role": "builder", "goal": "Support retries", "dependsOn": list(dependencies)}


class PlanValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = {
            "requirements": ["Retry on timeout"],
            "architecture": "Python service with a `retry()` handler",
            "tasks": [task("contract")],
        }

    def test_normalization_and_parallel_frontiers_keep_plan_order(self) -> None:
        self.plan["tasks"] = [
            task("integration", "ui", "api"), task("ui", "contract"), task("api", "contract"), task("contract"),
        ]
        self.plan["tasks"][0].update(role=" QA ", goal="  验证重试上限  ")
        plan = factory_plan.validate_plan(self.plan)
        self.assertEqual(plan["tasks"][0]["goal"], "验证重试上限")
        self.assertEqual(plan["tasks"][0]["role"], "QA")
        self.assertEqual(self.plan["tasks"][0]["role"], " QA ")
        for completed, expected in [
            (set(), ["contract"]),
            ({"contract"}, ["ui", "api"]),
            ({"contract", "ui"}, ["api"]),
            ({"contract", "ui", "api"}, ["integration"]),
            ({"contract", "ui", "api", "integration"}, []),
        ]:
            ready = factory_plan.ready_tasks(plan, completed)
            self.assertEqual([item["id"] for item in ready], expected)

    def test_plan_shape_and_payload_limits(self) -> None:
        tasks = [task(f"task-{index}") for index in range(12)]
        self.assertEqual(factory_plan.validate_plan({**self.plan, "tasks": tasks})["tasks"], tasks)
        for field, invalid in {
            "requirements": [None, "text", [], [""], [1], ["same", " same "]],
            "architecture": [None, [], " ", "a\x00b", "a" * factory_plan.MAX_PLAN_CHARS, "git push origin"],
            "tasks": [None, "text", [], [{}], [None], [*tasks, task("extra")]],
            "command": [["check"]],
        }.items():
            for value in invalid:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    factory_plan.validate_plan({**self.plan, field: value})
        with self.assertRaises(ValueError):
            factory_plan.validate_plan({"tasks": [task("contract")]})

    def test_task_validation_rejects_commands_and_invalid_fields(self) -> None:
        for field, invalid in {
            "id": [None, "Bad", "bad/id", "bad--id", "bad-", "-bad", "1abc", "a" * 65],
            "role": ["", False, {}, "\ud800"],
            "goal": [[], "  ", "rm -rf scratch", "sh -c 'check'"],
            "dependsOn": ["api", {}, [None], [[]]],
            "argv": [["check"]],
            "shell": [True],
            "command": ["check"],
        }.items():
            for value in invalid:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    factory_plan.validate_plan({**self.plan, "tasks": [{**task("contract"), field: value}]})

    def test_graph_rejects_duplicate_missing_and_cyclic_dependencies(self) -> None:
        for reason, tasks in [
            ("duplicate task", [task("api"), task("api")]),
            ("duplicate dependency", [task("api"), task("ui", "api", "api")]),
            ("unknown dependency", [task("ui", "missing")]),
            ("itself", [task("api", "api")]),
            ("cycle", [task("ready"), task("api", "contract"), task("contract", "ui"), task("ui", "api")]),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                factory_plan.validate_plan({**self.plan, "tasks": tasks})


if __name__ == "__main__":
    unittest.main()
