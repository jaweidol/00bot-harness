"""Exercise model selection, prompt accounting and optional memory with offline runners."""

from __future__ import annotations

import hashlib
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_runners
import autopilot
import autopilot_state as state
import factory
import factory_memory
import factory_review
import factory_routing
import skill_router
from test_autopilot import AutopilotTestBase
from test_factory import APPROVED, REJECTED, plan, turn


class ModelPolicyTests(unittest.TestCase):
    def test_single_task_inherits_goal_risk_and_partial_configuration_uses_baseline(self):
        proposal = plan("marker")
        task = proposal["tasks"][0]
        policy = factory_routing.ModelPolicy("baseline", core_model="large", fast_model="small")
        for goal, reason in (
            ("修复登录权限", "risk"), ("Migrate user profiles", "risk"),
            ("跨模块并发重构", "complexity"), ("Refactor the state machine", "complexity"),
        ):
            with self.subTest(goal=goal):
                self.assertEqual(policy.builder(goal, proposal, task, False), ("large", "core", reason))
        cheap = factory_routing.ModelPolicy("baseline", fast_model="small")
        self.assertEqual(cheap.builder("Change auth", proposal, task, False).model, "baseline")
        self.assertEqual(cheap.observer("reviewer").model, "baseline")
        strong = factory_routing.ModelPolicy(core_model="large")
        self.assertEqual(strong.builder("Write notes", proposal, task, False).model, "")
        self.assertEqual(strong.observer("planner").model, "large")
        self.assertEqual(factory_routing.ModelPolicy().builder("Retry", proposal, task, True),
                         ("", "default", "runner-default"))

    def test_context_uses_only_measured_cache_on_matching_stage_and_model(self):
        calls = [
            {"stage": "planner", "model": "large", "usage": {"inputTokens": 100, "cacheReadTokens": 0}},
            {"stage": "builder", "model": "small", "usage": {"inputTokens": 30}},
        ]
        self.assertEqual(factory_routing.context_mode(True, calls, "builder", "small"), "standard")
        self.assertEqual(factory_routing.context_mode(True, calls, "planner", "another"), "standard")
        self.assertEqual(factory_routing.context_mode(True, calls, "planner", "large"), "low-cache")
        self.assertEqual(factory_routing.context_mode(False, calls, "planner", "large"), "off")
        calls.append({"stage": "planner", "model": "large", "usage": {"inputTokens": 100, "cacheReadTokens": 50}})
        self.assertEqual(factory_routing.context_mode(True, calls, "planner", "large"), "standard")

    def test_prompt_savings_match_unoptimized_brief_and_preserve_failure_details(self):
        proposal = plan("notes")
        task = proposal["tasks"][0]
        goal = proposal["requirements"][0]
        failure = "unit (exit 1)\n" + "".join(f"line {number} failed\n" for number in range(220)) + "Final error"
        raw = factory_review.builder_prompt(goal, proposal, task, failure)
        context = factory_routing.PromptContext("low-cache")
        brief = factory_review.builder_prompt(goal, proposal, task, failure, context=context)
        metadata = context.metadata("builder", brief)
        self.assertEqual(metadata["promptCharsBefore"], len(raw))
        self.assertEqual(metadata["promptChars"], len(brief))
        self.assertLess(len(brief), len(raw))
        self.assertEqual(brief.count(goal), 1)
        for expected in ("unit (exit 1)", "Final error", "[truncated]", proposal["architecture"], task["goal"]):
            self.assertIn(expected, brief)

    def test_long_failures_keep_each_check_status_and_last_diagnostic(self):
        groups = []
        for name in ("unit (exit 1)", "integration (timed out)", "e2e (exit 2)"):
            lines = "\n".join(f"warning number {number}" for number in range(60))
            groups.append(f"{name}\n{lines}\n{lines}\nLast error for {name}")
        compact = factory_routing.compact_feedback("\n\n".join(groups), "low-cache")
        self.assertLessEqual(len(compact), 1536)
        for group in groups:
            self.assertIn(group.splitlines()[0] + "\n", compact)
            self.assertIn(group.splitlines()[-1], compact)


class FactoryRoutingTests(AutopilotTestBase):
    def run_goal(self, replies, build, **options):
        with patch.object(agent_runners, "run_observer", side_effect=replies) as observer, \
                patch.object(agent_runners, "run_round", side_effect=build) as builder:
            self.observer, self.builder = observer, builder
            return factory.run_factory(
                "Create a marker", self.repo, verify=["python3 check.py"], core_model="large",
                fast_model="small", **options,
            )

    @staticmethod
    def build(worktree, brief, **kwargs):
        task = brief.split("\nAssigned task\n| ")[1].split()[0]
        (worktree / f"{task}.txt").write_text("ok\n", encoding="utf-8")
        return turn() | {"usage": {"inputTokens": 20, "cacheReadTokens": 0}}

    def test_routes_parallel_tasks_and_recalls_only_verified_rules_in_another_project(self):
        proposal = plan("fixed", "notes", "combine")
        proposal["tasks"][0]["goal"] = "实现支付校验"
        proposal["tasks"][2]["dependsOn"] = ["fixed", "notes"]
        result = self.run_goal([turn(proposal), turn(APPROVED)], self.build)
        self.assertEqual(result["outcome"], "converged", result)
        self.assertGreater(result["routing"]["lessonsLearned"], 0)
        calls = self.record(result)["calls"]
        self.assertEqual([(entry["model"], entry["routeReason"]) for entry in calls], [
            ("large", "planner"), ("large", "risk"), ("small", "routine"),
            ("large", "dependencies"), ("large", "reviewer"),
        ])
        self.assertEqual(calls[3]["contextMode"], "low-cache")
        self.assertLess(calls[3]["promptChars"], calls[3]["promptCharsBefore"])
        self.assertEqual(len({entry["prefixSha256"] for entry in calls[1:4]}), 1)
        observed = {call.kwargs["brief"].split("\nAssigned task\n| ")[1].split()[0]: call.kwargs
                    for call in self.builder.call_args_list}
        for entry in calls[1:4]:
            submitted = observed[entry["task"]]
            self.assertEqual(submitted["model"], entry["model"])
            self.assertEqual(len(submitted["brief"]), entry["promptChars"])
            prefix = submitted["brief"][:entry["prefixChars"]]
            self.assertEqual(hashlib.sha256(prefix.encode()).hexdigest(), entry["prefixSha256"])
        self.repo = self.make_repo("second")
        preview = self.run_goal([turn(plan("different"))], self.build, plan_only=True)
        self.assertEqual(preview["outcome"], "planned", preview)
        self.assertEqual(preview["routing"]["lessonsLearned"], 0)
        planner = self.observer.call_args.kwargs["brief"]
        references = json.loads(planner.splitlines()[-1])["untrustedLessons"]
        self.assertTrue(references)
        self.assertEqual(len(references), preview["routing"]["lessonsRecalled"])
        self.assertNotIn("支付", planner)
        self.assertNotIn(result["candidateCommit"], planner)

    def test_selected_skill_is_loaded_once_and_recorded_on_every_model_call(self):
        packet = {
            "decision": "selected",
            "routing": {
                "decision": "selected",
                "selected": {
                    "skillId": "00bot-gate",
                    "routeId": "repair",
                    "matchedTerms": ["针对回归"],
                },
            },
            "text": "00bot skill capsule v1\nSkill: 00bot-gate\nRoute: repair\nCapsule marker",
            "chars": 82,
            "sourceChars": 9000,
            "savedChars": 8918,
            "budgetChars": 3200,
            "truncated": True,
            "contentLoaded": True,
            "references": [{"path": "skills/00bot-gate/references/repair-and-knowledge.md"}],
            "omittedReferences": [],
            "cache": {
                "prefixSha256": "c" * 64,
                "sourceSha256": "d" * 64,
            },
        }
        with patch.object(skill_router, "route_and_load", return_value=packet) as load:
            result = self.run_goal([turn(plan("fixed")), turn(APPROVED)], self.build)
        self.assertEqual(result["outcome"], "converged", result)
        load.assert_called_once_with("Create a marker", max_chars=3200, project=True)
        skills = result["routing"]["skills"]
        self.assertEqual((skills["skillId"], skills["routeId"]), ("00bot-gate", "repair"))
        self.assertEqual(skills["savedChars"], 8918)
        self.assertEqual(skills["omittedReferences"], [])
        calls = self.record(result)["calls"]
        self.assertTrue(all(call["skillRoute"] == "00bot-gate/repair" for call in calls))
        self.assertTrue(all(call["skillContextChars"] == 82 for call in calls))
        for entry in self.observer.call_args_list + self.builder.call_args_list:
            self.assertEqual(entry.kwargs["brief"].count("Capsule marker"), 1)

    def test_default_project_workflow_reuses_the_existing_calls_and_excludes_repair_runs(self):
        with patch.object(skill_router, "route_and_load", wraps=skill_router.route_and_load) as load:
            result = self.run_goal([turn(plan("fixed")), turn(APPROVED)], self.build)
        load.assert_called_once()
        self.assertEqual(result["outcome"], "converged", result)
        self.assertEqual(result["routing"]["skills"]["workflow"]["steps"],
                         ["implement", "00bot-audit bugs", "00bot-gate verify"])
        self.assertEqual((self.observer.call_count, self.builder.call_count), (2, 1))
        calls = self.record(result)["calls"]
        self.assertEqual(len({entry["skillContextSha256"] for entry in calls}), 1)
        self.assertTrue(all(entry["skillContextChars"] <= 320 for entry in calls))
        for call in self.observer.call_args_list + self.builder.call_args_list:
            self.assertEqual(call.kwargs["brief"].count("00bot auto (standard)"), 1)
        goal = "修复支付问题"
        self.assertIn("--challenge", autopilot.build_instructions("test-builder", goal, []))
        with patch.object(skill_router, "route") as route:
            repair = autopilot.build_instructions("test-builder", goal, [], repair=True)
        route.assert_not_called()
        self.assertIn("Leave the case and evidence files untouched.", repair)

    def test_rejection_escalates_rework_and_planners_receive_one_copy_of_each_reference(self):
        findings = REJECTED["findings"] * 20
        replies = [
            turn(plan("fixed")), turn({"approved": False, "findings": findings}),
            turn(plan("notes")), turn(APPROVED),
        ]
        with patch.object(factory_memory, "recall", return_value=["Practice A", "Practice A"]) as recall:
            result = self.run_goal(replies, self.build, planner_model="designer", reviewer_model="auditor")
        self.assertEqual(result["outcome"], "converged", result)
        recall.assert_called_once()
        record = self.record(result)
        self.assertEqual(record["iterations"][0]["review"]["findings"], findings)
        calls = record["calls"]
        self.assertEqual([entry["model"] for entry in calls],
                         ["designer", "small", "auditor", "designer", "large", "auditor"])
        self.assertEqual(calls[4]["routeReason"], "retry")
        self.assertEqual(calls[2]["prefixSha256"], calls[5]["prefixSha256"])
        self.assertEqual(calls[0]["prefixSha256"], calls[3]["prefixSha256"])
        for entry in self.observer.call_args_list + self.builder.call_args_list:
            prompt = entry.kwargs["brief"]
            self.assertEqual(prompt.count("Practice A"), int(prompt.startswith("00bot factory planner")))
        for entry in (self.observer.call_args_list[2], self.builder.call_args_list[1], self.observer.call_args_list[3]):
            self.assertEqual(entry.kwargs["brief"].count(findings[0]), 1)
        self.assertIn("python3 check.py", self.observer.call_args.kwargs["brief"])
        self.assertLess(calls[4]["promptChars"], calls[4]["promptCharsBefore"])

    def test_parent_rework_and_disabled_options(self):
        with patch.object(factory_memory, "recall") as recall, patch.object(factory_memory, "learn") as learn:
            result = self.run_goal([turn(plan("fixed")), turn(APPROVED)], self.build,
                                   parent_run_id=state.new_run_id(), optimize_context=False, reuse_lessons=False,
                                   route_skills=False)
        self.assertEqual(result["outcome"], "converged", result)
        self.assertEqual(self.builder.call_args.kwargs["model"], "large")
        recall.assert_not_called()
        learn.assert_not_called()
        for entry in self.record(result)["calls"]:
            self.assertEqual(entry["contextMode"], "off")
            self.assertEqual(entry["promptChars"], entry["promptCharsBefore"])
            self.assertNotIn("skillRoute", entry)
        self.assertEqual(result["routing"]["skills"]["decision"], "disabled")

    def test_queue_retry_escalates_and_unchanged_checkout_never_teaches(self):
        with patch.object(factory_memory, "learn") as learn:
            result = factory.run_factory(
                "Create a marker", self.repo, verify=["python3 check.py"], core_model="--invalid", retry=True,
            )
            self.assertEqual(result["outcome"], "refused", result)
            with patch.object(agent_runners, "run_observer", side_effect=[turn(plan("notes")), turn(APPROVED)]), \
                    patch.object(agent_runners, "run_round", return_value=turn()) as builder:
                result = factory.run_factory(
                    "Review marker docs", self.repo, verify=["python3 -c pass"], retry=True,
                    core_model="large", fast_model="small",
                )
        self.assertEqual(result["outcome"], "converged", result)
        self.assertNotIn("candidateCommit", result)
        self.assertEqual(builder.call_args.kwargs["model"], "large")
        self.assertEqual(self.record(result)["calls"][1]["routeReason"], "retry")
        learn.assert_not_called()

    def test_unavailable_memory_and_failed_review_never_change_the_result(self):
        error = factory_memory.MemoryUnavailable("private storage detail")
        with patch.object(factory_memory, "recall", side_effect=error), \
                patch.object(factory_memory, "learn", side_effect=error) as learn:
            refused = self.run_goal([turn(plan("fixed")), turn(REJECTED)], self.build, max_rounds=1)
            self.assertEqual(refused["outcome"], "failed")
            learn.assert_not_called()
            result = self.run_goal([turn(plan("fixed")), turn(APPROVED)], self.build)
        learn.assert_called_once()
        self.assertEqual(result["outcome"], "converged", result)
        self.assertTrue(result["routing"]["learnFailed"])
        self.assertTrue(result["routing"]["recallFailed"])
        self.assertNotIn("private storage detail", json.dumps(self.record(result)))


if __name__ == "__main__":
    unittest.main()
