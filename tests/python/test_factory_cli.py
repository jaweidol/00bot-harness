"""Exercise the public factory and queue commands against an external, offline Node project."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import work_queue
from test_autopilot import AutopilotTestBase, git

GOAL = "Calculate and display a checkout total"
CHECK = """\
const assert = require('node:assert/strict');
const test = require('node:test');
const checkout = require('./checkout');

test('checkout displays the total for all units', () => {
  assert.equal(checkout(2, 3), 'Total 6', 'Incorrect checkout amount');
});
"""

CODEX = r"""#!/usr/bin/env python3
import json
import os
import sys
import time
from pathlib import Path

args = sys.argv[1:]
if args == ["--version"]:
    print("codex-cli offline")
    sys.exit(0)
if args == ["login", "status"]:
    print("Logged in using an API key")
    sys.exit(0)

state = Path(os.environ["STUB_STATE"])
state.mkdir(parents=True, exist_ok=True)
replan = os.environ["STUB_MODE"] == "replan"
dispatch = os.environ["STUB_MODE"] == "dispatch"
assert os.environ["ZEROBOT_WORKER"] == "1"
prompt = args[-1]
stage = prompt.splitlines()[0].removeprefix("00bot factory ")
if stage == "builder":
    stage += " " + prompt.split("\nAssigned task\n| ")[1].split()[0]
model = args[args.index("--model") + 1] if "--model" in args else None
with (state / "argv.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps({"stage": stage, "cwd": str(Path.cwd()), "model": model}) + "\n")

assert args[0] == "exec" and "--json" in args
assert Path(args[args.index("--cd") + 1]).resolve() == Path.cwd()
sandbox = "workspace-write" if stage.startswith("builder ") else "read-only"
assert args[args.index("--sandbox") + 1] == sandbox

def task(identifier, role, goal, depends=()):
    return {"id": identifier, "role": role, "goal": goal, "dependsOn": list(depends)}

finding = "Document the checkout arguments"
if stage == "planner":
    if finding in prompt:
        tasks = [task("docs", "docs", finding)]
    elif "Incorrect checkout amount" in prompt:
        tasks = [task("fix", "backend", "Multiply unit price by quantity")]
    else:
        tasks = [
            task("api", "backend", "Compute the amount"),
            task("frontend", "frontend", "Render the total"),
            task("wire", "integration", "Connect the modules", ["api", "frontend"]),
        ]
        if dispatch:
            assert "At most 2 builders" in prompt and "ownedPaths" in prompt
            for entry, filename in zip(tasks, ["api.js", "frontend.js", "checkout.js"]):
                entry["ownedPaths"] = [filename]
    result = {"requirements": ["Display the computed total"], "architecture": "CommonJS modules", "tasks": tasks}
elif stage == "reviewer":
    assert Path("checkout.js").is_file()
    assert "checkout.js" in prompt and "node --test test.js" in prompt
    assert "passed=True" in prompt
    approved = not replan or Path("README.md").is_file()
    result = {"approved": approved, "findings": [] if approved else [finding]}
else:
    identifier = stage.removeprefix("builder ")
    if (replan or dispatch) and identifier in ("api", "frontend"):
        peer = "frontend" if identifier == "api" else "api"
        (state / identifier).touch()
        deadline = time.monotonic() + 5
        while not (state / peer).exists():
            if time.monotonic() >= deadline:
                sys.exit("Independent builders did not run concurrently")
            time.sleep(0.02)
        assert not Path(peer + ".js").exists()
    if identifier in ("api", "fix"):
        operator = "+" if replan and identifier == "api" else "*"
        Path("api.js").write_text(f"module.exports = (price, units) => price {operator} units;\n")
    elif identifier == "frontend":
        Path("frontend.js").write_text("module.exports = amount => 'Total ' + amount;\n")
    elif identifier == "wire":
        assert Path("api.js").is_file() and Path("frontend.js").is_file()
        Path("checkout.js").write_text("module.exports = (...args) => require('./frontend')(require('./api')(...args));\n")
    elif identifier == "docs":
        Path("README.md").write_text("checkout(price, units)\n")
    else:
        sys.exit("Unexpected factory stage " + stage)
    result = {"summary": "Implemented " + identifier}

Path(args[args.index("-o") + 1]).write_text(json.dumps(result), encoding="utf-8")
print(json.dumps({"type": "thread.started", "thread_id": "offline-" + str(os.getpid())}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 2}}))
"""


class FactoryCliTests(AutopilotTestBase):
    def setUp(self) -> None:
        super().setUp()
        stub = self.bin / "codex"
        stub.write_text(CODEX, encoding="utf-8")
        stub.chmod(0o755)
        (self.repo / "test.js").write_text(CHECK, encoding="utf-8")
        git(self.repo, "add", "test.js")
        git(self.repo, "commit", "--quiet", "-m", "Specify checkout behavior")

    def cli(self, *args, runner="codex", code=0):
        process = subprocess.run(
            ["node", str(ROOT / "bin" / "00bot.js"), *args, "--workspace", str(self.repo), "--runner", runner],
            cwd=self.tmp, capture_output=True, text=True, timeout=45,
        )
        self.assertEqual(process.returncode, code, process.stdout + process.stderr)
        if not process.stdout:
            self.assertEqual(process.stderr, "")
            return None
        result = json.loads(process.stdout)
        self.assertIsInstance(result, dict)
        return result

    def factory(self, *args, jobs=2, iterations=3, code=0):
        return self.cli(
            "factory", "--goal", GOAL, "--verify", "node --test test.js", "--model", "test",
            "--jobs", str(jobs), "--max-iterations", str(iterations), "--json", *args, code=code,
        )

    def assert_checkout_preserved(self, before, *branches):
        self.assertEqual(self.snapshot(), before)
        self.assertCountEqual(self.branches(), ["main", *branches])
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)

    def auto(self, *args, tokens=60, code=0, goal="开发前后端结算和测试"):
        return self.cli("auto", "--goal", goal, "--execute", "--verify", "node --test test.js",
                        "--max-tokens", str(tokens), "--json", *args, code=code)

    def test_auto_dispatch_honors_ceiling_dependencies_and_independent_review(self):
        os.environ["STUB_MODE"] = "dispatch"
        before = self.snapshot()
        result = self.auto("--jobs", "2")
        self.assertEqual(result["outcome"], "converged", result)
        self.assertEqual(result["dispatch"]["jobs"], 2)
        self.assertEqual(result["routing"]["skills"]["workflow"]["dispatch"], result["dispatch"])
        self.assertTrue(result["iterations"][0]["approved"])
        self.assertEqual(result["iterations"][0]["batches"], [["api", "frontend"], ["wire"]])
        calls = self.stub_calls()
        self.assertEqual([calls[0]["stage"], calls[-1]["stage"]], ["planner", "reviewer"])
        self.assertEqual(result["usage"]["totalTokens"], 60)
        self.assertEqual(self.record(result)["dispatch"], result["dispatch"])
        self.assert_checkout_preserved(before, result["branch"])

    def test_auto_unknown_ownership_runs_alone_and_exact_cap_blocks_reviewer(self):
        before = self.snapshot()
        result = self.auto(tokens=48, code=1)
        self.assertEqual(result["outcome"], "limit")
        self.assertEqual(result["iterations"][0]["batches"], [["api"], ["frontend"], ["wire"]])
        self.assertEqual([entry["stage"] for entry in self.stub_calls()],
                         ["planner", "builder api", "builder frontend", "builder wire"])
        self.assertNotIn("candidateCommit", result)
        self.assert_checkout_preserved(before)

    def test_high_risk_exact_cap_after_planning_does_not_launch_builders(self):
        before = self.snapshot()
        result = self.auto(tokens=12, code=1, goal="Implement login")
        self.assertEqual(result["outcome"], "limit")
        self.assertEqual(result["dispatch"]["jobs"], 1)
        self.assertEqual([entry["stage"] for entry in self.stub_calls()], ["planner"])
        self.assertEqual(result["iterations"][0]["batches"], [])
        self.assert_checkout_preserved(before)

    def test_auto_refuses_nested_runs_dirty_trees_and_unbounded_spend_before_planning(self):
        before = self.snapshot()
        with patch.dict(os.environ, ZEROBOT_WORKER="1"):
            self.assertIn("nested", self.auto(code=2)["reason"])
        self.assertIn("--max-tokens", self.auto(tokens=0, code=2)["reason"])
        self.assertIn("--budget-usd", self.auto("--budget-usd", "1", code=2)["reason"])
        self.assert_checkout_preserved(before)
        (self.repo / "notes.txt").write_text("pending draft", encoding="utf-8")
        before = self.snapshot()
        self.assertIn("clean", self.auto(code=2)["reason"])
        self.assertEqual((self.repo / "notes.txt").read_text(), "pending draft")
        self.assert_checkout_preserved(before)
        (self.repo / ".00bot").mkdir()
        (self.repo / ".00bot" / "STOP").touch()
        before = self.snapshot()
        self.assertEqual(self.auto(code=1)["outcome"], "stopped")
        self.assertEqual(self.stub_calls(), [])
        self.assert_checkout_preserved(before)

    def test_parallel_build_replans_from_verification_and_review(self):
        os.environ["STUB_MODE"] = "replan"
        (self.repo / "notes.txt").write_text("user draft", encoding="utf-8")
        before = self.snapshot()
        result = self.factory()
        self.assertEqual((result["outcome"], result["iterationsExecuted"]), ("converged", 3))
        first, second, third = result["iterations"]
        self.assertEqual(first["status"], "verification-failed")
        self.assertTrue(first["failedChecks"])
        self.assertEqual((second["status"], second["approved"]), ("changes-requested", False))
        self.assertEqual((third["status"], third["approved"]), ("approved", True))
        calls = self.stub_calls()
        stages = [call["stage"] for call in calls]
        self.assertEqual(stages[0], "planner")
        self.assertCountEqual(stages[1:3], ["builder api", "builder frontend"])
        self.assertNotEqual(calls[1]["cwd"], calls[2]["cwd"])
        self.assertNotIn(str(self.repo.resolve()), [call["cwd"] for call in calls])
        # The failed check goes straight to a fix builder; the review rejection still triggers a new plan.
        self.assertEqual(stages[3:], [
            "builder wire", "builder fix", "reviewer", "planner", "builder docs", "reviewer",
        ])
        self.assertEqual({call["model"] for call in calls}, {"test"})
        self.assertEqual(result["usage"]["samples"], len(calls))
        self.assertEqual(result["usage"]["totalTokens"], 12 * len(calls))
        self.assertEqual(result["usage"]["cacheTokenRatio"], 0.4)
        self.assertEqual({stage: usage["samples"] for stage, usage in result["usageByStage"].items()},
                         {"planner": 2, "builder": 5, "reviewer": 2})
        record = self.record(result)
        self.assertEqual(record["usage"], result["usage"])
        self.assertEqual(record["usageByStage"], result["usageByStage"])
        batches = [batch["tasks"] for batch in record["iterations"][0]["batches"]]
        self.assertEqual(batches, [["api", "frontend"], ["wire"]])
        self.assertNotIn(str(self.tmp.resolve()), json.dumps(record))
        branch = result["branch"]
        self.assertEqual(git(self.repo, "rev-parse", branch), result["candidateCommit"])
        self.assertCountEqual(git(self.repo, "diff", "--name-only", "HEAD", branch).splitlines(), [
            "api.js", "frontend.js", "checkout.js", "README.md",
        ])
        self.assertIn("price * units", git(self.repo, "show", branch + ":api.js"))
        self.assertEqual((self.repo / "notes.txt").read_text(encoding="utf-8"), "user draft")
        self.assert_checkout_preserved(before, branch)

    def test_plan_only_returns_dependencies_without_building(self):
        (self.repo / "ui").mkdir()
        (self.repo / "ui" / "spec.js").write_text("require('../test.js');\n", encoding="utf-8")
        git(self.repo, "add", "ui/spec.js")
        git(self.repo, "commit", "--quiet", "-m", "Include checkout in UI specs")
        before = self.snapshot()
        result = self.factory("--plan-only")
        self.assertEqual(result["outcome"], "planned")
        self.assertEqual(result["project"]["tests"]["files"], 2)
        dependencies = {task["id"]: task["dependsOn"] for task in result["plan"]["tasks"]}
        self.assertEqual(dependencies, {"api": [], "frontend": [], "wire": ["api", "frontend"]})
        self.assertEqual([call["stage"] for call in self.stub_calls()], ["planner"])
        self.assertNotIn("candidateCommit", result)
        self.assert_checkout_preserved(before)

    def test_failed_checks_exhaust_iterations_without_a_candidate(self):
        os.environ["STUB_MODE"] = "replan"
        before = self.snapshot()
        result = self.factory(iterations=1, code=1)
        self.assertIn(result["outcome"], ("failed", "limit"))
        self.assertEqual(result["iterationsExecuted"], 1)
        self.assertNotIn("candidateCommit", result)
        self.assertNotIn("reviewer", [call["stage"] for call in self.stub_calls()])
        self.assert_checkout_preserved(before)

    def test_invalid_worker_limit_refuses_before_planning(self):
        before = self.snapshot()
        self.assertEqual(self.factory(jobs=0, code=2)["outcome"], "refused")
        self.assertEqual(self.stub_calls(), [])
        self.assert_checkout_preserved(before)

    def test_factory_tick_refuses_incompatible_modes_even_when_idle(self):
        for runner, flags in [("codex", ["--repair-run"]), ("verify-only", [])]:
            with self.subTest(runner=runner, flags=flags):
                result = self.cli("tick", "--factory", *flags, runner=runner, code=2)
                self.assertEqual(result["outcome"], "refused")
        self.assertEqual(self.stub_calls(), [])
        self.assertEqual(work_queue.read_items(self.repo), {})

    def test_factory_tick_completes_the_item_once_then_stays_silent(self):
        queue = self.repo / ".00bot" / "queue"
        queue.mkdir(parents=True)
        item = queue / "checkout.json"
        item.write_text(json.dumps({
            "schemaVersion": 1, "id": "checkout", "goal": GOAL,
            "verify": [{"id": "unit", "argv": ["node", "--test", "test.js"]}],
        }), encoding="utf-8")
        original = item.read_bytes()
        before = self.snapshot()
        result = self.cli("tick", "--factory")
        self.assertEqual((result["item"], result["status"], result["attempts"]), ("queue:checkout", "done", 1))
        entry = work_queue.read_items(self.repo)["queue:checkout"]
        self.assertEqual((entry["status"], entry["candidateCommit"]), ("done", result["candidateCommit"]))
        calls = self.stub_calls()
        self.assertEqual((calls[0]["stage"], calls[-1]["stage"]), ("planner", "reviewer"))
        self.assertIsNone(self.cli("tick", "--factory"))
        self.assertEqual(self.stub_calls(), calls)
        self.assertEqual(item.read_bytes(), original)
        self.assert_checkout_preserved(before, result["branch"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
