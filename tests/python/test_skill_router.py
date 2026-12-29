"""Verify deterministic Skill routing, bounded loading and path containment."""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))

import skill_router
import audit_bridge


class SkillCatalogTests(unittest.TestCase):
    def test_audit_and_copy_menu_routes_and_one_hop_resources_agree(self) -> None:
        catalog = {skill["id"]: skill for skill in skill_router.load_catalog()["skills"]}
        for name, menu in (("00bot-audit", audit_bridge.AUDIT_SUBCOMMANDS),
                           ("00bot-copy", audit_bridge.COPY_SUBCOMMANDS)):
            with self.subTest(skill=name):
                package = ROOT / "skills" / name
                entry = (package / "SKILL.md").read_text(encoding="utf-8")
                routes = {route["id"]: route for route in catalog[name]["routes"]}
                documented = re.findall(r"^\| `([a-z-]+)` \|", entry, re.MULTILINE)
                self.assertCountEqual(documented, list(routes))
                self.assertCountEqual(documented, [item["subcommand"] for item in menu])
                self.assertLess(len(entry.splitlines()), 250)
                for item in menu:
                    route = routes[item["subcommand"]]
                    self.assertIn(item["reference"], route["references"])
                    self.assertEqual(route["mode"], "read-only" if item["mode"] == "Mode R" else "doc-write")
                linked = set(re.findall(r"\(references/([^/)]+\.md)\)", entry))
                files = {path.name for path in (package / "references").glob("*.md")}
                self.assertEqual(linked, files)
                self.assertEqual({Path(path).name for route in routes.values() for path in route["references"]}, files)
                self.assertTrue((package / "LICENSE").is_file())

    def test_catalog_is_a_lightweight_menu_for_main_entry_and_six_skills(self) -> None:
        value = skill_router.catalog(ROOT)
        self.assertEqual(
            [skill["id"] for skill in value["skills"]],
            ["00bot", "00bot-audit", "00bot-bot", "00bot-copy", "00bot-diagnose", "00bot-gate", "00bot-spec"],
        )
        self.assertFalse(value["contentLoaded"])
        self.assertNotIn("text", value)
        for skill in value["skills"]:
            self.assertLessEqual(len(skill["description"]), 800)
            self.assertTrue(skill["subcommands"])

    def test_catalog_rejects_resources_outside_the_selected_skill(self) -> None:
        with tempfile.TemporaryDirectory(prefix="00bot-skill-root-") as temporary:
            root = Path(temporary)
            shutil.copytree(ROOT / "skills", root / "skills")
            manifest_path = root / "skills" / "skill-routes.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["skills"][0]["routes"][0]["references"] = ["skills/00bot-bot/references/poteto-mode.md"]
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(skill_router.SkillRoutingError, "outside the skill"):
                skill_router.load_catalog(root)

    def test_catalog_rejects_parent_traversal(self) -> None:
        with tempfile.TemporaryDirectory(prefix="00bot-skill-root-") as temporary:
            root = Path(temporary)
            shutil.copytree(ROOT / "skills", root / "skills")
            manifest_path = root / "skills" / "skill-routes.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["skills"][0]["routes"][0]["references"] = ["../outside.md"]
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(skill_router.SkillRoutingError, "stay below"):
                skill_router.load_catalog(root)

    def test_catalog_scan_is_reused_within_a_process(self) -> None:
        with tempfile.TemporaryDirectory(prefix="00bot-skill-root-") as temporary:
            root = Path(temporary)
            shutil.copytree(ROOT / "skills", root / "skills")
            skill_router._CATALOG_CACHE.clear()
            reads = []
            original = Path.read_text

            def counted(path, *args, **kwargs):
                reads.append(path)
                return original(path, *args, **kwargs)

            with mock.patch.object(Path, "read_text", new=counted):
                packet = skill_router.route_and_load(
                    "FactGate acceptance evidence coverage",
                    root=root,
                    max_chars=1600,
                )
            self.assertEqual(packet["decision"], "selected")
            self.assertLessEqual(sum(path.name == "SKILL.md" for path in reads), 8)


class SkillRouteTests(unittest.TestCase):
    def test_focused_and_diff_reviews_use_existing_read_only_domains(self) -> None:
        cases = {
            "/00bot-audit focus src/orders": ("code", "直接影响链"),
            "review this diff": ("code", "关键项未验证"),
            "独立验收未提交的重构改动和新增文件": ("code", "相关未跟踪文件"),
            "只读评估路由层的权限判断是否太分散": ("structure", "权威函数"),
            "code review for overengineering": ("code", "契约等价"),
            "检查过度设计": ("code", "门禁反噬"),
            "跨页交互一致性检查": ("ui", "第三方运行时注入"),
            "大表瘦身": ("db", "新旧编码"),
            "多级缓存收益": ("perf", "条件命中率"),
            "梳理影子检查与轻装测试契约矩阵": ("test", "防同表自证"),
            "审计首屏数据裁剪": ("security", "可读字段"),
            "/00bot-audit ui diff 复核页面": ("ui", "存在阻断项"),
        }
        for task, (route, expected) in cases.items():
            with self.subTest(task=task):
                packet = skill_router.route_and_load(task, max_chars=2400)
                self.assertEqual(packet["decision"], "selected", packet["routing"])
                self.assertEqual(packet["selected"]["routeId"], route)
                self.assertEqual(packet["selected"]["mode"], "read-only")
                self.assertIn(expected, packet["text"])
                self.assertEqual(len(packet["references"]), 1)
        self.assertEqual(skill_router.route("实现一个过度设计审计面板")["decision"], "none")

    def test_read_only_downgrade_is_visible_in_both_decision_and_capsule(self) -> None:
        for command in ("/00bot-audit agents", "/00bot-audit design-docs", "$00bot-audit skill-repo",
                        "@00bot-copy rules"):
            for qualifier in ("只读评估，先别改", "read-only review", "仅评估，不落盘"):
                with self.subTest(command=command, qualifier=qualifier):
                    packet = skill_router.route_and_load(f"{command} {qualifier}", max_chars=1600)
                    self.assertEqual(packet["selected"]["mode"], "read-only")
                    self.assertFalse(packet["selected"]["allowImplementation"])
                    self.assertIn("Mode: read-only", packet["text"])
                    self.assertNotIn("Mode: doc-write", packet["text"])
            self.assertEqual(skill_router.route(f"{command} 更新规范")["selected"]["mode"], "doc-write")

    def test_copy_presets_load_only_for_matching_channels_and_routes(self) -> None:
        presets = "skills/00bot-copy/references/compliance-presets.md"
        for route in ("review", "draft", "polish", "rules", "tone", "collaboration"):
            for label in ("量化选股", "公开产品定价页", "medical claims", "内部工程手册"):
                with self.subTest(route=route, label=label):
                    packet = skill_router.route_and_load(f"/00bot-copy {route} {label}")
                    self.assertEqual(packet["selected"]["routeId"], route)
                    self.assertEqual(presets in [item["path"] for item in packet["references"]],
                                     route not in ("tone", "collaboration") and label != "内部工程手册")

    def test_explicit_routes_beat_natural_language(self) -> None:
        decision = skill_router.route("/00bot-gate repair reproducible checkout defect")
        self.assertEqual(decision["decision"], "selected")
        self.assertEqual(
            (decision["selected"]["skillId"], decision["selected"]["routeId"]),
            ("00bot-gate", "repair"),
        )
        self.assertFalse(decision["contentLoaded"])

    def test_main_entry_dispatches_to_one_specialist_route(self) -> None:
        cases = {
            "$00bot 主动找当前项目的 bug": ("00bot-audit", "bugs"),
            "/00bot 检查图片里的多余手和头身比例": ("00bot-audit", "anatomy"),
            "$00bot 需求分析评审": ("00bot-spec", "interview"),
            "$00bot 产品设计和技术方案": ("00bot-spec", "propose"),
            "$00bot 开发一个登录功能": ("00bot-bot", "auto"),
            "$00bot 跨平台功能测试": ("00bot-diagnose", "device"),
            "$00bot 跨平台性能分析": ("00bot-audit", "perf"),
            "@00bot 验收修复后的证据": ("00bot-gate", "acceptance"),
            "$00bot 去掉提示词里的 AI 腔": ("00bot-copy", "tone"),
        }
        for task, expected in cases.items():
            with self.subTest(task=task):
                decision = skill_router.route(task)
                self.assertEqual(decision["decision"], "selected", decision)
                self.assertEqual(
                    (decision["selected"]["skillId"], decision["selected"]["routeId"]), expected
                )
                self.assertEqual(decision["selected"]["mainSkill"], "00bot")

    def test_bare_main_entry_returns_specialist_menu(self) -> None:
        decision = skill_router.route("$00bot")
        self.assertEqual(decision["decision"], "menu")
        self.assertEqual(decision["selected"]["skillId"], "00bot")
        self.assertIsNone(decision["selected"]["routeId"])
        self.assertEqual(
            [item["skillId"] for item in decision["menu"]],
            ["00bot-audit", "00bot-bot", "00bot-copy", "00bot-diagnose", "00bot-gate", "00bot-spec"],
        )

    def test_chinese_and_english_tasks_route_to_one_primary_skill(self) -> None:
        cases = {
            "主动找一下当前项目的 bug": ("00bot-audit", "bugs"),
            "主动找 Bug": ("00bot-audit", "bugs"),
            "找项目中有哪些 bug": ("00bot-audit", "bugs"),
            "find bugs in this project": ("00bot-audit", "bugs"),
            "/00bot-audit bugs": ("00bot-audit", "bugs"),
            "audit SQL indexes and migration risk": ("00bot-audit", "db"),
            "前端页面体检": ("00bot-audit", "ui"),
            "微信小程序界面体检": ("00bot-audit", "ui"),
            "iOS App 界面体检": ("00bot-audit", "ui"),
            "跨平台界面体检": ("00bot-audit", "ui"),
            "跨平台性能分析": ("00bot-audit", "perf"),
            "跨平台功能测试": ("00bot-diagnose", "device"),
            "Web、小程序、iOS、Android 功能测试": ("00bot-diagnose", "device"),
            "检查页面移动端适配": ("00bot-audit", "ui"),
            "check responsive layout": ("00bot-audit", "ui"),
            "检查接口报错并定位首个失败边界": ("00bot-diagnose", "request"),
            "FactGate 验收证据覆盖不完整": ("00bot-gate", "acceptance"),
            "创建单职责 bot 并跑四段式探针": ("00bot-bot", "design"),
            "polish user-facing documentation": ("00bot-copy", "polish"),
            "帮我去 AI 味并做文风体检": ("00bot-copy", "tone"),
            "蒸馏协作状态报告与交接文本规则": ("00bot-copy", "collaboration"),
            "OpenSpec proposal for a new version": ("00bot-spec", "propose"),
        }
        for task, expected in cases.items():
            with self.subTest(task=task):
                decision = skill_router.route(task)
                self.assertEqual(decision["decision"], "selected", decision)
                self.assertEqual(
                    (decision["selected"]["skillId"], decision["selected"]["routeId"]),
                    expected,
                )

    def test_image_routes_use_only_the_visual_workflow_and_keep_explicit_scope(self) -> None:
        cases = {
            "image": ["图片质检", "visual QA", "生成前防错", "/00bot-audit image 检查头身比例和多余的手"],
            "anatomy": ["检查图片里有没有多余的手", "头身比例是否正常", "check the image for extra hands"],
            "physics": ["检查这张图有没有穿模", "image physics"],
            "image-text": ["检查图片里的表格方向", "text orientation"],
            "image-compare": ["修图前后对比", "compare image edits", "/00bot-audit image-compare 多余手和头肩比例"],
        }
        for mode, tasks in cases.items():
            for task in [f"/00bot-audit {mode}", *tasks]:
                with self.subTest(task=task):
                    packet = skill_router.route_and_load(task, max_chars=2400)
                    self.assertEqual(packet["decision"], "selected", packet)
                    self.assertEqual(packet["selected"]["routeId"], mode)
                    self.assertEqual(packet["selected"]["mode"], "read-only")
                    self.assertEqual([item["path"] for item in packet["references"]],
                                     ["skills/00bot-audit/references/image-quality.md"])
                    self.assertIn("needs-review", packet["text"])
                    self.assertIn("肩→肘→腕→手", packet["text"])
        self.assertEqual(skill_router.route("performance review of image loading")["selected"]["routeId"], "perf")

    def test_mysql_signals_extend_only_the_read_only_database_route(self) -> None:
        for task in (
            "/00bot-audit db MySQL", "MySQL 事务优化", "排查 MySQL 死锁和锁等待", "分析InnoDB热点写入",
            "分析 MySQL 慢查询", "排查 MySQL COMMIT 超时", "检查 InnoDB 事务隔离级别", "分析 MySQL 连接池超时",
            "audit MySQL deadlocks", "MySQL transaction optimization", "diagnose InnoDB lock waits",
            "analyze MySQL slow queries", "MySQL hot row contention",
        ):
            with self.subTest(task=task):
                decision = skill_router.route(task)
                self.assertEqual(decision["decision"], "selected", decision)
                selected = decision["selected"]
                self.assertEqual((selected["skillId"], selected["routeId"], selected["mode"]),
                                 ("00bot-audit", "db", "read-only"))
                self.assertFalse(selected["allowImplementation"])
                self.assertEqual(selected["references"], [
                    "skills/00bot-audit/references/mysql-transactions.md",
                    "skills/00bot-audit/references/database-audit.md",
                ])
        explicit = skill_router.route("/00bot-audit perf MySQL 连接池耗尽")
        self.assertEqual(explicit["selected"]["routeId"], "perf")

    def test_generic_database_reviews_do_not_assume_mysql(self) -> None:
        for task in (
            "/00bot-audit db", "数据库审计", "检查事务幂等和重复扣款", "诊断连接池耗尽",
            "分析慢 SQL 和事务性能", "audit PostgreSQL indexes and SQL queries", "audit SQL indexes for MySQLish",
        ):
            with self.subTest(task=task):
                packet = skill_router.route_and_load(task)
                self.assertEqual(packet["decision"], "selected", packet["routing"])
                self.assertEqual(packet["selected"]["routeId"], "db")
                self.assertEqual([item["path"] for item in packet["references"]],
                                 ["skills/00bot-audit/references/database-audit.md"])
                self.assertNotIn("mysql-transactions.md", packet["text"])
                self.assertNotIn("innodb_rollback_on_timeout", packet["text"])

    def test_routine_implementation_does_not_load_an_audit_skill(self) -> None:
        for task in (
            "implement continuous integration optimization",
            "implement security review dashboard",
            "build repair case export endpoint",
            "refactor repository health checks",
            "实现主动找 bug 的能力",
            "实现前端体检面板",
            "实现图片质检界面",
            "add a visual QA workflow",
            "resize an image for the landing page",
            "fix a bug in the audit handler",
            "实现 MySQL 订单写入",
            "build a MySQL deadlock dashboard",
            "Python 线程死锁",
            "What version of MySQL is installed?",
        ):
            with self.subTest(task=task):
                decision = skill_router.route(task)
                self.assertEqual(decision["decision"], "none", decision)
                self.assertIsNone(decision["selected"])

    def test_multiple_high_confidence_skills_require_clarification(self) -> None:
        decision = skill_router.route("design a bot and audit security")
        self.assertEqual(decision["decision"], "clarify", decision)
        self.assertIsNone(decision["selected"])
        self.assertGreaterEqual(len(decision["candidates"]), 2)

    def test_bare_explicit_skill_returns_a_menu_without_content(self) -> None:
        decision = skill_router.route("/00bot-audit")
        self.assertEqual(decision["decision"], "menu")
        self.assertIsNone(decision["selected"]["routeId"])
        packet = skill_router.build_context(decision)
        self.assertEqual(packet["chars"], 0)
        self.assertFalse(packet["contentLoaded"])
        explicit = skill_router.route("", explicit_skill="00bot-audit")
        self.assertEqual(explicit["decision"], "menu")

    def test_profile_allowlist_prevents_unrelated_skill_loading(self) -> None:
        decision = skill_router.route(
            "audit SQL indexes and migration risk",
            allowed_skill_ids=["00bot-gate"],
        )
        self.assertEqual(decision["decision"], "none")
        with self.assertRaisesRegex(skill_router.SkillRoutingError, "unknown Skill"):
            skill_router.route("anything", explicit_skill="not-a-skill")


class SkillContextTests(unittest.TestCase):
    def test_mysql_priority_rules_survive_short_capsules(self) -> None:
        for budget in (800, 2400, 3200, 4200):
            with self.subTest(budget=budget):
                packet = skill_router.route_and_load("/00bot-audit db InnoDB", max_chars=budget)
                self.assertLessEqual(packet["chars"], budget)
                self.assertIn("只读", packet["text"])
                self.assertIn("COMMIT", packet["text"])
                self.assertIn("原幂等键", packet["text"])
                if budget >= 2400:
                    for term in ("死锁", "锁等待超时", "条件更新", "连接池"):
                        self.assertIn(term, packet["text"])
                if budget == 4200:
                    self.assertFalse(packet["references"][0]["truncated"])
                    self.assertIn("p95/p99", packet["text"])

    def test_context_loads_only_the_selected_route_within_a_character_budget(self) -> None:
        decision = skill_router.route("/00bot-audit security")
        first = skill_router.build_context(decision, max_chars=1600)
        second = skill_router.build_context(decision, max_chars=1600)
        self.assertEqual(first, second)
        self.assertLessEqual(first["chars"], 1600)
        self.assertTrue(first["contentLoaded"])
        self.assertTrue(first["truncated"])
        self.assertEqual(first["selected"]["skillId"], "00bot-audit")
        self.assertEqual(first["selected"]["routeId"], "security")
        self.assertEqual(first["references"][0]["path"], "skills/00bot-audit/references/security-boundary.md")
        self.assertNotIn(str(ROOT), first["text"])
        self.assertGreater(first["savedChars"], 0)
        self.assertRegex(first["cache"]["prefixSha256"], r"^[a-f0-9]{64}$")
        self.assertRegex(first["cache"]["sourceSha256"], r"^[a-f0-9]{64}$")

    def test_route_and_load_keeps_the_decision_alongside_the_capsule(self) -> None:
        packet = skill_router.route_and_load(
            "FactGate repair case needs red green regression evidence",
            max_chars=2000,
        )
        self.assertEqual(packet["decision"], "selected")
        self.assertEqual(packet["routing"]["selected"]["routeId"], "repair")
        self.assertLessEqual(packet["chars"], 2000)
        self.assertEqual(packet["estimatedTokenMethod"], "chars_div_4")
        self.assertGreaterEqual(packet["estimatedTokens"], 1)

    def test_platform_reference_selection_is_signal_driven(self) -> None:
        packet = skill_router.route_and_load(
            "run a real-device test on iOS with Appium and XCUITest",
            max_chars=800,
        )
        self.assertEqual(packet["routing"]["selected"]["routeId"], "device")
        loaded = [item["path"] for item in packet["references"]]
        self.assertEqual(loaded, ["skills/00bot-diagnose/references/ios-appium-xcuitest.md"])
        self.assertEqual(
            packet["omittedReferences"],
            ["skills/00bot-diagnose/references/android-mobile-mcp.md"],
        )
        self.assertGreater(packet["sourceChars"], sum(item["sourceChars"] for item in packet["references"]))

    def test_budget_contract_is_valid_even_without_a_selected_skill(self) -> None:
        with self.assertRaisesRegex(skill_router.SkillRoutingError, "maxChars"):
            skill_router.route_and_load("routine implementation work", max_chars=799)

    def test_a_different_route_produces_a_different_stable_prefix(self) -> None:
        security = skill_router.route_and_load("/00bot-audit security", max_chars=1600)
        database = skill_router.route_and_load("/00bot-audit db", max_chars=1600)
        self.assertNotEqual(
            security["cache"]["prefixSha256"],
            database["cache"]["prefixSha256"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
