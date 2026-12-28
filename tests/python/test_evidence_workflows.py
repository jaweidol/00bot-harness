"""Offline workflow tests for scoped Skills, challenge responses and failure evidence."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))

import audit_evidence
import mcp_server
import skill_router


class EvidenceWorkflowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="00bot-observations-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def cli(self, *args, data=None, code=0):
        result = subprocess.run(
            ["node", str(ROOT / "bin/00bot.js"), *args, "--json"], cwd=self.root,
            env={**os.environ, "ZEROBOT_HOME": str(self.root / "state"), "ZEROBOT_DATA_DIR": str(self.root / "fleet")},
            input=json.dumps(data), text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return json.loads(result.stdout) if result.stdout else None

    def test_new_modes_select_one_bounded_reference_without_write_authority(self):
        for skill, route, task, resource in (
            ("audit", "triage", "批量故障归并", "triage.md"),
            ("audit", "flaky", "分析不稳定测试", "flaky.md"),
            ("spec", "goal", "量化目标", "goal.md"),
            ("spec", "interview", "找出需求盲区", "interview.md"),
            ("gate", "bootstrap", "生成项目自验证配方", "verification-bootstrap.md"),
            ("gate", "verify", "运行态验证", "local-verification.md"),
            ("gate", "learn", "重复纠正", "learn.md"),
            ("gate", "handoff", "风险交接", "report-template.md"),
            ("bot", "maintain", "定期维护", "maintenance.md"),
        ):
            for prompt in (task, f"/00bot-{skill} {route}", f"$00bot-{skill} {route}", f"@00bot-{skill} {route}"):
                with self.subTest(prompt=prompt):
                    packet = skill_router.route_and_load(prompt, max_chars=2400)
                    self.assertEqual(packet["decision"], "selected")
                    selected = packet["selected"]
                    self.assertEqual((selected["skillId"], selected["routeId"]), ("00bot-" + skill, route))
                    self.assertEqual(selected["mode"], "read-only")
                    self.assertFalse(selected["allowImplementation"])
                    self.assertLessEqual(len(packet["text"]), 2400)
                    self.assertEqual(Path(packet["references"][0]["path"]).name, resource)
        ordinary = skill_router.route_and_load("/00bot-audit bugs")
        self.assertEqual(len(ordinary["references"]), 1)
        for task in ("反证审查", "/00bot-audit bugs --challenge"):
            packet = skill_router.route_and_load(task, max_chars=2400)
            self.assertEqual(packet["selected"]["routeId"], "bugs")
            self.assertEqual([Path(item["path"]).name for item in packet["references"]], ["counter-review.md", "bug-hunt.md"])

    def test_auto_routes_by_scope_without_loading_six_guides_or_executing_steps(self):
        for task, level, limit in (
            ("使用00bot修改一个错别字", "quick", 200),
            ("用 00bot 修复分页问题，不要推送", "standard", 320),
            ("$00bot-bot 更新搜索功能", "standard", 320),
            ("$00bot-bot auto 跨模块重构搜索功能", "complex", 640),
            ("使用 00bot 开发一个登录功能", "high-risk", 680),
            ("@00bot-bot auto migrate payment records", "high-risk", 680),
            ("/00bot-bot auto 修复支付问题，检查重复纠正", "high-risk", 800),
        ):
            with self.subTest(task=task):
                packet = skill_router.route_and_load(task, max_chars=800)
                selected = packet["selected"]
                self.assertEqual(packet["decision"], "selected", packet)
                self.assertEqual((selected["skillId"], selected["routeId"]), ("00bot-bot", "auto"))
                self.assertEqual(selected["workflow"]["level"], level)
                self.assertEqual([item["path"] for item in packet["references"]], ["skills/00bot-bot/references/auto.md"])
                self.assertLessEqual(packet["chars"], limit)
                self.assertFalse(packet["truncated"])
                self.assertNotIn(task, packet["text"])
                self.assertEqual("--challenge" in packet["text"], level == "high-risk")
                self.assertEqual("00bot-gate verify" in packet["text"], level != "quick")
                self.assertEqual("00bot-spec goal" in packet["text"], level in ("complex", "high-risk"))
                self.assertEqual("00bot-gate learn" in packet["text"], "重复纠正" in task)
        task = "使用 00bot 开发一个登录功能"
        preview = self.cli("skills", "context", "--task", task, "--max-chars", "800")
        self.assertEqual(preview, mcp_server.handle_tool_call("00bot_skill_context", {"task": task, "max_chars": 800}))
        self.assertIn("never self-approve", preview["text"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_auto_preserves_questions_reviews_explicit_modes_and_allowlists(self):
        for task in ("如何实现登录？", "只读评估重构结果", "检查修复后的提交", "不要开发，先写方案", "先给个开发计划",
                     "review the fix", "do not implement this", "explain this code"):
            with self.subTest(task=task):
                decision = skill_router.route("使用 00bot " + task)
                self.assertNotIn("workflow", decision.get("selected") or {})
                packet = skill_router.route_and_load("$00bot-bot auto " + task)
                self.assertEqual(packet["selected"]["mode"], "read-only")
                self.assertFalse(packet["selected"]["allowImplementation"])
                self.assertNotIn("implement:", packet["text"])
        for task, route in (("使用 00bot 主动找 Bug", "bugs"), ("使用 00bot 图片质检", "image"),
                            ("请用/00bot-audit bugs 检查修复", "bugs"), ("/00bot-gate verify 修复后验证", "verify"),
                            ("/00bot-bot design 创建单职责 bot", "design")):
            self.assertEqual(skill_router.route(task, project=True)["selected"]["routeId"], route)
        self.assertEqual(skill_router.route("开发登录功能")["decision"], "none")
        denied = skill_router.route_and_load("使用 00bot 开发登录功能", allowed_skill_ids=["00bot-gate"])
        self.assertFalse(denied["contentLoaded"])
        limited = skill_router.route_and_load("使用 00bot 开发登录功能", allowed_skill_ids=["00bot-bot", "00bot-gate"])
        self.assertNotIn("00bot-audit", limited["text"])
        self.assertNotIn("00bot-spec", limited["text"])
        self.assertIn("00bot-gate verify", limited["text"])

    def test_auto_preview_and_skill_agree_without_model_or_workspace_access(self):
        for goal, mode, jobs in (
            ("修改登录页的错别字", "host", 0), ("修正按钮颜色错别字", "host", 0), ("调整按钮颜色", "host", 0),
            ("修复 API 并添加测试", "host", 0),
            ("重构内部缓存算法", "host", 0), ("开发登录功能", "factory", 1),
            ("跨模块重构搜索", "factory", 2), ("开发前后端结算功能和测试", "factory", 3),
            ("开发商城系统，包含商品、购物车、订单、支付、发货", "factory", 4),
            ("Implement UI and backend with database and tests", "factory", 4),
            ("开发前后端支付功能，不要开子 Agent", "host", 0),
            ("Fix login, no delegation", "host", 0), ("Fix login but do not commit", "host", 0),
        ):
            with self.subTest(goal=goal):
                task = "$00bot-bot auto " + goal
                dispatch = skill_router.route(task)["selected"]["workflow"]["dispatch"]
                self.assertEqual((dispatch["mode"], dispatch["jobs"]), (mode, jobs))
                self.assertEqual(dispatch["independentReview"], mode == "factory")
                report = self.cli("auto", "--goal", goal, "--workspace", "not-a-checkout")
                self.assertEqual(report["outcome"], "preview")
                self.assertEqual(report["dispatch"], dispatch)
                self.assertNotIn(goal, json.dumps(report, ensure_ascii=False))
        for limit, expected in ((1, 1), (8, 2)):
            report = self.cli("auto", "--goal", "开发前后端搜索", "--jobs", str(limit))
            self.assertEqual(report["dispatch"]["jobs"], expected)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_auto_execute_is_not_a_general_permission_to_run(self):
        for goal in ("如何实现登录？", "只读分析迁移", "审查支付修改", "show login code", "修改按钮颜色",
                     "不再优化支付", "不需要优化登录", "无需 修正登录逻辑", "禁止自动调整前后端接口",
                     "修复后端 API", "修改权限，不要多 agent", "/00bot-audit bugs 检查登录修复", "/00bot-gate repair"):
            with self.subTest(goal=goal):
                result = self.cli("auto", "--goal", goal, "--execute", "--verify", "false", "--runner", "codex",
                                  "--max-tokens", "100", code=2)
                self.assertEqual(result["outcome"], "refused")
                self.assertEqual(result["dispatch"]["jobs"], 0)
        for flags, missing in (([], "--runner"), (["--runner", "codex"], "--verify"),
                               (["--runner", "claude", "--verify", "false"], "--max-tokens"),
                               (["--jobs", "0"], "--jobs")):
            result = self.cli("auto", "--goal", "开发登录功能", "--execute", *flags, code=2)
            self.assertEqual(result["outcome"], "refused")
            self.assertIn(missing, result["reason"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_content_bound_counter_review_keeps_unseen_rows_and_rejects_stale_evidence(self):
        path = self.root / "demo.py"
        path.write_text("from pathlib import Path\nPath('executed').touch()\nassert (False, 'one')\nassert (False, 'two')\n")
        args = ["audit", "bugs", "--challenge", "--top", "1"]
        report = self.cli(*args)
        self.assertEqual(report["counterReview"]["unresolved"], 2)
        question = report["findings"][0]["challenge"]
        self.assertTrue(question["question"])
        decision = {"id": question["id"], "verdict": "refuted", "evidenceId": "fixture-1"}
        payload = {"decisions": [decision]}
        result = self.cli(*args, "--review-stdin", "--fail-on-findings", data=payload, code=1)
        self.assertEqual(result["counterReview"]["refuted"], 1)
        self.assertEqual(result["counterReview"]["unresolved"], 1)
        self.assertFalse(result["counterReview"]["independenceVerified"])
        self.assertEqual(result["findings"][0]["evidence"], "static")
        self.assertEqual(result, mcp_server.handle_tool_call("00bot_audit_bugs", {
            "workspace": str(self.root), "top_n": 1, "challenge": True, "review": payload,
        }))
        self.cli(*args, "--enqueue", code=2)
        self.cli(*args, "--review-stdin", data={"decisions": [decision, decision]}, code=2)
        self.cli(*args, "--review-stdin", data={"decisions": [{**decision, "verdict": "confirmed"}]}, code=2)
        path.write_text(path.read_text() + "pass\n")
        self.cli(*args, "--review-stdin", data=payload, code=2)
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_triage_and_flakiness_do_not_mix_revisions_or_count_blockers(self):
        rows = [{"id": name, "attempt": attempt, "cohort": revision, "status": status, "signature": "parse"}
                for name, attempt, revision, status in (
                    ("a", 1, "before", "failed"), ("a", 2, "before", "blocked"), ("a", 1, "after", "passed"),
                    ("b", 1, "before", "failed"), ("b", 2, "before", "failed"), ("c", 1, "after", "failed"),
                )]
        rows.append({"id": "d", "attempt": 1, "cohort": "before", "status": "failed"})
        payload = {"observations": rows}
        report = audit_evidence.summarize("triage", payload)
        self.assertEqual([len(group["members"]) for group in report["groups"]], [3, 1])
        self.assertEqual((report["ungroupedFailures"], report["blocked"]), (1, 1))
        self.assertFalse(report["rootCausesConfirmed"])
        results = audit_evidence.summarize("flaky", payload)["checks"]
        self.assertEqual([item["outcome"] for item in results].count("insufficient"), 4)
        self.assertEqual([item["outcome"] for item in results if item["id"] == "b"], ["repeated-failure"])
        for invalid in ([], [rows[0], rows[0]], [{**rows[0], "attempt": True}], [{**rows[0], "id": "raw text"}]):
            with self.assertRaises(ValueError):
                audit_evidence.summarize("triage", {"observations": invalid})
        for invalid in (b'{"rows":[],"rows":[]}', b"x" * (audit_evidence.MAX_INPUT + 1)):
            with self.assertRaises(ValueError):
                audit_evidence.read_input(io.BytesIO(invalid))

    def test_repeated_correction_suggestions_are_deduplicated_and_never_promoted(self):
        first = {"ruleId": "check-result", "evidenceId": "first", "cause": "objective"}
        second = {**first, "evidenceId": "second"}
        args = ["lessons", "--suggest-stdin"]
        self.assertEqual(self.cli(*args, data={"corrections": [first, first]})["proposals"], [])
        proposed = self.cli(*args, data={"corrections": [first, second]})
        self.assertTrue(proposed["needsApproval"])
        self.assertFalse(proposed["written"])
        self.assertEqual(proposed["proposals"][0]["proposal"], "add-deterministic-check")
        mixed = self.cli(*args, data={"corrections": [first, {**second, "cause": "context"}]})
        self.assertEqual(mixed["proposals"][0]["proposal"], "clarify-cause")
        self.cli(*args, "--add-rule", "not-allowed", code=2)
        self.assertFalse(list(self.root.rglob("*.md")))
