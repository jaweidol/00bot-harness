"""End-to-end verification of self-iterating software factory enhancements."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import acceptance_draft
import agent_runners
import autopilot
import autopilot_state as state
import factory
import factory_backlog
import factory_delivery
import factory_evaluation as evaluation
import factory_evolution
import factory_plan
import factory_postmortem
import work_queue
from test_autopilot import AutopilotTestBase, git
from test_factory import APPROVED, REJECTED, plan, turn


class QueueDependencyAndOwnershipTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="00bot-qdep-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.workspace = self.root / "project"
        subprocess.run(["git", "init", "--quiet", str(self.workspace)], check=True)
        self.queue = self.workspace / ".00bot" / "queue"
        self.queue.mkdir(parents=True)
        env = patch.dict(os.environ, {"ZEROBOT_HOME": str(self.root / "state")})
        env.start()
        self.addCleanup(env.stop)

    def write_ticket(self, item_id: str, priority: int = 0, **extra) -> None:
        (self.queue / f"{item_id}.json").write_text(json.dumps({
            "schemaVersion": 1,
            "id": item_id,
            "goal": f"Build {item_id}",
            "priority": priority,
            "verify": [{"id": "unit", "argv": ["python3", "-V"]}],
            **extra,
        }), encoding="utf-8")

    def test_queue_waits_for_dependencies_and_rejects_cycles(self) -> None:
        self.write_ticket("schema", priority=1, ownedPaths=["src/schema.py"], origin="manual")
        self.write_ticket("api", priority=100, dependsOn=["schema"], ownedPaths=["src/api"], origin="audit-bugs")
        items = work_queue.load_queue(self.workspace)
        self.assertEqual([i["id"] for i in items], ["api", "schema"])
        # Even though `api` has priority 100, `schema` is selected first because `api` depends on `schema`.
        history = work_queue.read_items(self.workspace)
        first = work_queue.select_item(items, history)
        self.assertEqual(first["id"], "schema")
        work_queue.record_result(self.workspace, first, history, {"runId": "run-1", "outcome": "converged"})
        second = work_queue.select_item(items, history)
        self.assertEqual(second["id"], "api")

        self.write_ticket("schema", dependsOn=["api"])
        with self.assertRaisesRegex(ValueError, "cycle"):
            work_queue.load_queue(self.workspace)

        self.write_ticket("schema", dependsOn=["missing"])
        with self.assertRaisesRegex(ValueError, "unknown dependency"):
            work_queue.load_queue(self.workspace)


class FileOwnershipAndTokenCapTests(AutopilotTestBase):
    def test_overlapping_owned_paths_defer_to_sequential_batches(self) -> None:
        proposal = {
            "requirements": ["Update auth and billing cleanly"],
            "architecture": "Separate modules with declared ownedPaths",
            "tasks": [
                {"id": "auth-core", "role": "dev", "goal": "Edit auth dir", "dependsOn": [], "ownedPaths": ["auth"]},
                {"id": "auth-sub", "role": "dev", "goal": "Edit auth login", "dependsOn": [], "ownedPaths": ["auth/login.py"]},
                {"id": "billing", "role": "dev", "goal": "Edit billing", "dependsOn": [], "ownedPaths": ["billing"]},
            ],
        }
        validated = factory_plan.validate_plan(proposal)
        batch1 = factory_plan.select_non_conflicting_batch(factory_plan.ready_tasks(validated, set()), 2)
        self.assertEqual([t["id"] for t in batch1], ["auth-core", "billing"])
        batch2 = factory_plan.select_non_conflicting_batch(
            factory_plan.ready_tasks(validated, {"auth-core", "billing"}), 2
        )
        self.assertEqual([t["id"] for t in batch2], ["auth-sub"])

    def test_builder_touching_unowned_file_triggers_replan_without_committing_violation(self) -> None:
        restricted_plan = {
            "requirements": ["Write marker inside allowed path"],
            "architecture": "Only touch allowed.txt first, then fixed.txt after replan",
            "tasks": [{"id": "rogue", "role": "dev", "goal": "Write marker", "dependsOn": [], "ownedPaths": ["allowed.txt"]}],
        }
        corrected_plan = {
            "requirements": ["Write marker inside allowed path"],
            "architecture": "Only touch allowed.txt first, then fixed.txt after replan",
            "tasks": [{"id": "clean", "role": "dev", "goal": "Write marker", "dependsOn": [], "ownedPaths": ["fixed.txt"]}],
        }

        def build(worktree: Path, brief: str, **_):
            (worktree / "fixed.txt").write_text("ok\n", encoding="utf-8")
            return turn()

        with patch.object(agent_runners, "run_observer", side_effect=[
            turn(restricted_plan), turn(corrected_plan), turn(APPROVED),
        ]) as observer, patch.object(agent_runners, "run_round", side_effect=build):
            result = factory.run_factory("Write marker", self.repo, verify=["python3 check.py"], max_rounds=3)

        self.assertEqual(result["outcome"], "converged", result)
        self.assertEqual(result["iterations"][0]["status"], "conflict")
        self.assertIn("outside its declared ownedPaths", observer.call_args_list[1].kwargs["brief"])

    def test_universal_max_tokens_halts_codex_and_autopilot(self) -> None:
        def metered_turn(payload=None):
            return {
                "exit_code": 0, "timed_out": False, "summary": json.dumps(payload),
                "cost_usd": None, "session_id": "s1",
                "usage": {"inputTokens": 40, "outputTokens": 20, "totalTokens": 60},
            }

        with patch.object(agent_runners, "preflight", return_value={"version": "codex-stub", "auth": "ok"}), \
                patch.object(agent_runners, "run_observer", side_effect=[metered_turn(plan("write"))]), \
                patch.object(agent_runners, "run_round", side_effect=lambda worktree, **_: metered_turn()):
            res = factory.run_factory(
                "Create marker", self.repo, verify=["python3 check.py"], runner="codex", max_tokens=100,
            )
        self.assertEqual(res["outcome"], "limit", res)
        self.assertIn("--max-tokens", res["reason"])

        with patch.object(agent_runners, "cli_version", return_value="codex-stub"), \
                patch.object(agent_runners, "run_round", return_value=metered_turn()):
            ap = autopilot.run_autopilot_loop(
                "Create marker", self.repo, verify=["python3 check.py"], runner="codex", max_tokens=50,
            )
        self.assertEqual(ap["outcome"], "limit", ap)
        self.assertIn("--max-tokens", ap["reason"])


class PostMortemAndProactiveBugFeedTests(AutopilotTestBase):
    def test_same_project_recalls_postmortem_from_rework_without_cross_project_leak(self) -> None:
        calls = 0

        def build(worktree: Path, **_):
            nonlocal calls
            calls += 1
            (worktree / "fixed.txt").write_text("ok\n", encoding="utf-8")
            (worktree / f"attempt-{calls}.txt").write_text("ok\n", encoding="utf-8")
            return turn()

        # Run 1 experiences a review rejection, recovers on round 2, and records a project-local postmortem.
        with patch.object(agent_runners, "run_observer", side_effect=[
            turn(plan("first")),
            turn({"approved": False, "findings": ["Validate boundary edge case for marker parser"]}),
            turn(plan("second")),
            turn(APPROVED),
        ]), patch.object(agent_runners, "run_round", side_effect=build):
            first = factory.run_factory("Build marker parser", self.repo, verify=["python3 check.py"])

        self.assertEqual(first["outcome"], "converged", first)
        self.assertGreaterEqual(first["routing"].get("postmortemsLearned", 0), 1)
        recalled = factory_postmortem.recall_postmortems(self.repo, "Extend marker parser", limit=3)
        self.assertTrue(any("Validate boundary edge case" in item for item in recalled), recalled)

        # Run 2 in the SAME project automatically receives the local postmortem in planner untrustedLessons.
        with patch.object(agent_runners, "run_observer", side_effect=[turn(plan("preview"))]) as observer:
            second = factory.run_factory("Extend marker parser", self.repo, verify=["python3 check.py"], plan_only=True)
        self.assertEqual(second["outcome"], "planned")
        planner_payload = json.loads(observer.call_args.kwargs["brief"].splitlines()[-1])
        self.assertTrue(any("Validate boundary edge case" in r for r in planner_payload.get("untrustedLessons", [])))

        # Another project never receives this project's postmortem text.
        other_repo = self.make_repo("isolated-other")
        self.assertEqual(factory_postmortem.recall_postmortems(other_repo, "Extend marker parser"), [])

    def test_proactive_bug_feeder_discovers_and_fixes_static_bug_when_tests_are_clean(self) -> None:
        # Make check.py pass on baseline, while buggy.py has a high-signal static bug (`except A or B:`).
        (self.repo / "fixed.txt").write_text("ok\n", encoding="utf-8")
        (self.repo / "buggy.py").write_text(
            "def parse_num(x):\n    try:\n        return int(x)\n    except ValueError or TypeError:\n        return 0\n",
            encoding="utf-8",
        )
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "Healthy check with static bug candidate")

        enqueued = factory_backlog.enqueue_static_bugs(self.repo, verify=["python3 check.py"])
        self.assertEqual(enqueued["enqueued"], 1)
        loaded_queue = work_queue.load_queue(self.repo)
        self.assertEqual(loaded_queue[0]["origin"], "audit-bugs")
        self.assertEqual(loaded_queue[0]["ownedPaths"], ["buggy.py"])
        # Remove the materialized queue file to test direct `--feed-bugs` discovery in `evolve`.
        for qf in (self.repo / ".00bot" / "queue").glob("*.json"):
            qf.unlink()

        def fix_bug(worktree: Path, **_):
            (worktree / "buggy.py").write_text(
                "def parse_num(x):\n    try:\n        return int(x)\n    except (ValueError, TypeError):\n        return 0\n",
                encoding="utf-8",
            )
            return turn()

        with patch.object(agent_runners, "preflight", return_value={"version": "codex-stub", "auth": "ok"}), \
                patch.object(agent_runners, "run_observer", side_effect=[turn(plan("fix-mutable-default")), turn(APPROVED)]), \
                patch.object(agent_runners, "run_round", side_effect=fix_bug):
            report = factory_evolution.run_cycle(
                self.repo, feed_bugs=True, runner="codex", verify=["python3 check.py"],
            )

        self.assertEqual(report["outcome"], "converged", report)
        self.assertTrue(report["itemId"].startswith("audit:"), report)
        self.assertEqual(report["bugFeed"]["candidates"], 1)


class StatisticalBenchmarkAndRebaseDeliveryTests(AutopilotTestBase):
    def test_statistical_tolerance_handles_llm_token_jitter_and_self_benchmark_runs(self) -> None:
        base_a = {"tasks": 10, "passed": 10, "totalTokens": 1000, "costUsd": 0.20, "workloadDigest": "w1", "toleranceRatio": 0.10}
        base_b = {**base_a, "totalTokens": 1060, "costUsd": 0.21}
        cand_a = {**base_a, "totalTokens": 750, "costUsd": 0.15}
        cand_b = {**base_a, "totalTokens": 780, "costUsd": 0.155}

        def trial(m):
            return [{"id": "reg", "passed": True}, {"id": "bench", "passed": True, "metrics": m}]

        improved_report = {
            "baseline": {"attempts": [trial(base_a), trial(base_b)]},
            "candidate": {"attempts": [trial(cand_a), trial(cand_b)]},
            "improvements": [], "regressions": [],
        }
        self.assertEqual(evaluation._compare(improved_report)[0], "improved")
        self.assertIn("bench.totalTokens", improved_report["improvements"])

        # Small fluctuation inside the 10% noise band stays `unchanged` instead of `blocked` or false `improved`.
        noise_report = {
            "baseline": {"attempts": [trial(base_a), trial(base_b)]},
            "candidate": {"attempts": [trial({**base_a, "totalTokens": 980}), trial({**base_a, "totalTokens": 1010})]},
            "improvements": [], "regressions": [],
        }
        self.assertEqual(evaluation._compare(noise_report)[0], "unchanged")

        # Built-in offline factory benchmark script emits a valid 00BOT_METRICS record.
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "factory_benchmark.py")],
            cwd=ROOT, capture_output=True, text=True, check=True,
        )
        line = proc.stdout.strip()
        check = {
            "tail": line,
            "result": {"stdout": autopilot._digest(proc.stdout.encode("utf-8"))},
        }
        parsed = evaluation._measurement(check)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["passed"], parsed["tasks"])

    def test_isolated_rebase_delivers_when_main_advanced_and_queue_has_untracked_files(self) -> None:
        def edit(worktree: Path, **_):
            (worktree / "fixed.txt").write_text("from-factory\n", encoding="utf-8")
            return turn()

        with patch.object(agent_runners, "run_observer", side_effect=[turn(plan("write")), turn(APPROVED)]), \
                patch.object(agent_runners, "run_round", side_effect=edit):
            run_res = factory.run_factory("Write marker", self.repo, verify=["python3 check.py"])
        self.assertEqual(run_res["outcome"], "converged", run_res)

        # Advance `main` after the factory run started AND drop an untracked ticket into `.00bot/queue/`.
        (self.repo / "unrelated.txt").write_text("concurrent commit\n", encoding="utf-8")
        git(self.repo, "add", "unrelated.txt")
        git(self.repo, "commit", "-qm", "Advance main independently")
        queue_file = self.repo / ".00bot" / "queue" / "next-goal.json"
        queue_file.parent.mkdir(parents=True, exist_ok=True)
        queue_file.write_text('{"id":"next"}', encoding="utf-8")

        # Default strict delivery refuses; `--rebase` rebases in an isolated worktree, re-verifies, and merges!
        with self.assertRaises(RuntimeError):
            factory_delivery.deliver(self.repo, run_res["runId"], branch="main", rebase=False)

        delivered = factory_delivery.deliver(
            self.repo, run_res["runId"], branch="main", deploy=True, release=True,
            rebase=True, verify=["python3 check.py"],
        )
        self.assertTrue(delivered["merged"] and delivered["rebased"] and delivered["deployed"] and delivered["released"])
        self.assertEqual((self.repo / "fixed.txt").read_text(encoding="utf-8"), "from-factory\n")
        self.assertEqual((self.repo / "unrelated.txt").read_text(encoding="utf-8"), "concurrent commit\n")
        self.assertEqual(queue_file.read_text(encoding="utf-8"), '{"id":"next"}')


class MultiLanguageAcceptanceAndPromoteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="00bot-accept-poly-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        (self.root / ".factgate" / "versions").mkdir(parents=True)
        (self.root / "docs").mkdir()
        (self.root / "tests").mkdir()
        (self.root / "docs" / "req.md").write_text(
            "# Spec v1.2.0\n\n## py-gate\nPython check passes.\n\n## js-gate\nNode test passes.\n",
            encoding="utf-8",
        )
        (self.root / ".factgate" / "versions" / "v1.2.0.json").write_text(json.dumps({
            "schemaVersion": 1,
            "version": "v1.2.0",
            "title": "Polyglot Release",
            "documents": [{"id": "req", "type": "product-requirement", "title": "Spec", "ref": "docs/req.md"}],
            "sources": [],
            "acceptance": {"status": "pending"},
            "deployments": [],
            "release": {"status": "pending"},
        }), encoding="utf-8")
        (self.root / "tests" / "test_py.py").write_text(
            'import unittest\nclass PySuite(unittest.TestCase):\n    def test_gate(self):\n        """Covers: py-gate"""\n        self.assertTrue(True)\n',
            encoding="utf-8",
        )
        (self.root / "tests" / "gate.test.mjs").write_text(
            "import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
            "// Covers: js-gate\ntest('validates js gate contract', () => {\n  assert.equal(1 + 1, 2);\n});\n",
            encoding="utf-8",
        )

    def test_polyglot_draft_and_promotion_update_version_record(self) -> None:
        draft_without_run = acceptance_draft.draft(self.root, "v1.2.0", tests="tests", run=False)
        self.assertEqual(draft_without_run["unlinked"], [])
        with self.assertRaisesRegex(ValueError, "non-passing"):
            acceptance_draft.promote(self.root, "v1.2.0")

        draft_ran = acceptance_draft.draft(self.root, "v1.2.0", tests="tests", run=True)
        self.assertEqual(draft_ran["caseStatus"], {"pass": 2})
        promoted = acceptance_draft.promote(self.root, "v1.2.0")
        self.assertTrue(promoted["promoted"])
        self.assertEqual(promoted["cases"], 2)
        self.assertTrue((self.root / ".factgate" / "acceptance" / "v1.2.0" / "evidence.json").is_file())
        version_record = json.loads((self.root / ".factgate" / "versions" / "v1.2.0.json").read_text(encoding="utf-8"))
        self.assertEqual(version_record["acceptance"]["status"], "passed")


if __name__ == "__main__":
    unittest.main()
