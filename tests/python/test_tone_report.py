"""Tests for the 00bot-copy prose-tone report."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skills" / "00bot-copy" / "scripts" / "tone_report.py"
sys.path.insert(0, str(ROOT / "runtime"))

import audit_bridge
import cli_ux
import mcp_server


def load_tone_module():
    module_name = "tone_report_under_test"
    cached = sys.modules.get(module_name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(module_name, SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError("Unable to load tone_report.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


tone = load_tone_module()


MARKDOWN_FIXTURE = """---
title: 示例稿
owner: 虚构团队
---
# 示例标题

> 引用中的「引用垫词」不进入正文统计。

- 列表里的「列表垫词」不进入正文统计。
- 表格外的普通列表项。

| 栏目 | 内容 |
| --- | --- |
| 示例 | 「表格垫词」不进入正文统计。 |

[参考]: https://example.invalid/reference

![示意图](diagram.png)

<!-- 「注释垫词」不进入正文统计。 -->

---

```text
说实话，先说结论：这是一段围栏内的「代码垫词」。
```

说实话，先说结论：不是照搬模板而是先核对事实。一个围绕核心问题展开并且不断补充背景条件与阅读线索的长定语说明需要读者停下判断主线。团队会逐项检查内容、证据、语气、节奏和读者预期，用来确认文本是否清楚。很多人看到指标下降就认为效果已经达成，却忘记修改后的句子仍然需要准确表达事实、限定关系与上下文判断。因此在复核时必须同时保留必要的对照信息和真实判断；如果某一句只是重复前提，可以删去；如果某个转折承担了区分条件的作用，则应留下。编辑还要检查相邻句的长度变化是否服务阅读，而不是为了制造波动而破坏原意。读者不会因为段落更短就更容易理解，信息次序清楚才真正有用。最后把改动放回原文通读，确认没有同义词轮换、事实漂移或语气失真。
"""


class ToneReportParsingTests(unittest.TestCase):
    def test_markdown_prose_scope_excludes_non_prose_blocks(self) -> None:
        parsed = tone.parse_document(MARKDOWN_FIXTURE, markdown_mode=True)
        self.assertEqual(
            parsed.counters,
            {
                "heading": 1,
                "list": 2,
                "table": 3,
                "quote": 1,
                "code": 3,
                "link": 1,
                "media": 1,
                "rule": 1,
                "html": 1,
            },
        )
        self.assertEqual(
            parsed.line_mix,
            {
                "prose": 1,
                "frontmatter": 4,
                "heading": 1,
                "list": 2,
                "table": 3,
                "quote": 1,
                "code": 3,
                "link": 1,
                "media": 1,
                "rule": 1,
                "html": 1,
            },
        )
        prose = " ".join(clean for lines in parsed.paragraphs for _, clean in lines)
        self.assertIn("不是照搬模板而是先核对事实", prose)
        for marker in ("引用垫词", "列表垫词", "表格垫词", "注释垫词", "代码垫词", "示例稿"):
            self.assertNotIn(marker, prose)

    def test_report_is_deterministic_and_has_versioned_schema(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tone-report-scope-") as temporary:
            root = Path(temporary)
            target = root / "example.md"
            target.write_text(MARKDOWN_FIXTURE, encoding="utf-8")

            first = tone.analyze_target(target, display_root=root)
            second = tone.analyze_target(target, display_root=root)

            self.assertEqual(first, second)
            self.assertEqual(first["kind"], "00bot-copy/tone-report")
            self.assertEqual(first["schemaVersion"], "1.1")
            self.assertEqual(first["scope"]["files"], ["example.md"])
            self.assertGreaterEqual(first["scope"]["cjkChars"], tone.MIN_ANALYSIS_CJK)
            self.assertFalse(first["methodology"]["authorshipInference"])
            self.assertEqual(first["methodology"]["approach"], "heuristic-style-review")
            self.assertEqual(first["scope"]["lineMix"]["prose"], 1)
            self.assertGreater(first["scope"]["lineMix"]["proseShare"], 0.0)
            self.assertEqual(first["fileBreakdown"][0]["file"], "example.md")
            self.assertIn("signals", first["fileBreakdown"][0])
            self.assertTrue(first["findings"])
            self.assertTrue(
                all(
                    finding.get("findingKey", "").startswith("tk-")
                    for finding in first["findings"]
                )
            )

            categories = set(first["counts"]["byCategory"])
            self.assertTrue(
                {
                    "opening_filler",
                    "announcement_colon",
                    "contrast_frame",
                    "long_premodifier",
                    "stacked_enumeration",
                }.issubset(categories)
            )
            excerpts = " ".join(
                finding["excerpt"] + " " + finding["sentence"]
                for finding in first["findings"]
            )
            for marker in ("引用垫词", "列表垫词", "表格垫词", "注释垫词", "代码垫词"):
                self.assertNotIn(marker, excerpts)

            prose_start = MARKDOWN_FIXTURE.index("说实话，先说结论：不是照搬")
            expected_line = MARKDOWN_FIXTURE[:prose_start].count("\n") + 1
            focus = [item for item in first["findings"] if item["level"] == "focus"]
            self.assertEqual(focus[0]["line"], expected_line)

    def test_finding_keys_distinguish_repeated_matches_on_the_same_line(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tone-report-keys-") as temporary:
            target = Path(temporary) / "repeat.md"
            target.write_text(
                "先说结论：第一项，先说结论：第二项。\n",
                encoding="utf-8",
            )
            first = tone.analyze_target(target)
            second = tone.analyze_target(target)
            keys = [
                finding["findingKey"]
                for finding in first["findings"]
                if finding["category"] == "announcement_colon"
            ]
            self.assertEqual(len(keys), 2)
            self.assertEqual(len(set(keys)), 2)
            self.assertEqual(
                keys,
                [
                    finding["findingKey"]
                    for finding in second["findings"]
                    if finding["category"] == "announcement_colon"
                ],
            )

    def test_short_text_skips_statistical_density_findings(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tone-report-short-") as temporary:
            target = Path(temporary) / "short.md"
            target.write_text("说实话，先给结论：这是短稿。\n", encoding="utf-8")
            report = tone.analyze_target(target)
            self.assertTrue(report["scope"]["shortText"])
            self.assertEqual(report["counts"]["byCategory"].get("opening_filler"), 1)
            for category in (
                "em_dash_density",
                "semicolon_density",
                "exclamation_density",
                "enumeration_density",
                "rhythm_uniform",
                "long_sentence_share",
            ):
                self.assertNotIn(category, report["counts"]["byCategory"])

    def test_analysis_never_modifies_the_target(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tone-report-readonly-") as temporary:
            target = Path(temporary) / "draft.md"
            original = MARKDOWN_FIXTURE.encode("utf-8")
            target.write_bytes(original)

            tone.analyze_target(target)

            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(tone.analyze_target(target)["scope"]["files"], ["draft.md"])


class ToneComparisonTests(unittest.TestCase):
    def test_before_after_comparison_reports_metric_and_signal_deltas(self) -> None:
        before_text = (
            "说实话，先说结论：不是照搬模板而是保留事实。\n\n"
            "说实话，先说结论：不是堆砌句子而是说明条件。\n"
        )
        after_text = "材料已经核对，下一步安排可以直接查看。\n"
        with tempfile.TemporaryDirectory(prefix="tone-report-compare-") as temporary:
            root = Path(temporary)
            before_dir = root / "before"
            after_dir = root / "after"
            before_dir.mkdir()
            after_dir.mkdir()
            before_file = before_dir / "draft.md"
            after_file = after_dir / "draft.md"
            before_file.write_text(before_text, encoding="utf-8")
            after_file.write_text(after_text, encoding="utf-8")

            before = tone.analyze_target(before_file, display_root=before_dir)
            after = tone.analyze_target(after_file, display_root=after_dir)
            comparison = tone.compare_reports(before, after)
            after["comparison"] = comparison

            self.assertTrue(comparison["scope"]["sameFiles"])
            self.assertEqual(comparison["validity"]["level"], "direct")
            self.assertEqual(comparison["validity"]["codes"], [])
            self.assertLess(comparison["total"]["delta"], 0)
            self.assertLess(comparison["byLevel"][0]["delta"], 0)
            markdown = tone.render_markdown(after)
            self.assertIn("## 前后对比", markdown)
            self.assertIn("信号总数：", markdown)
            self.assertNotIn("两次扫描的文件范围不同", markdown)
            terminal = cli_ux.render("audit", after)
            self.assertIn("before/after:", terminal)
            self.assertIn("平均句长:", terminal)

    def test_comparison_warns_when_file_scope_changed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tone-report-scope-change-") as temporary:
            root = Path(temporary)
            before_dir = root / "before"
            after_dir = root / "after"
            before_dir.mkdir()
            after_dir.mkdir()
            (before_dir / "one.md").write_text("第一份材料。\n", encoding="utf-8")
            (after_dir / "one.md").write_text("第一份材料。\n", encoding="utf-8")
            (after_dir / "two.md").write_text("第二份材料。\n", encoding="utf-8")

            before = tone.analyze_target(before_dir, display_root=before_dir)
            after = tone.analyze_target(after_dir, display_root=after_dir)
            after["comparison"] = tone.compare_reports(before, after)

            self.assertFalse(after["comparison"]["scope"]["sameFiles"])
            self.assertEqual(after["comparison"]["scope"]["sharedFiles"], ["one.md"])
            self.assertEqual(after["comparison"]["scope"]["addedFiles"], ["two.md"])
            self.assertEqual(after["comparison"]["scope"]["removedFiles"], [])
            self.assertEqual(after["comparison"]["validity"]["level"], "blocked")
            self.assertIn("file-set-changed", after["comparison"]["validity"]["codes"])
            self.assertTrue(after["comparison"]["sharedScope"]["available"])
            self.assertEqual(after["comparison"]["sharedScope"]["fileCount"], 1)
            self.assertIn(
                "两次扫描的文件范围不同",
                tone.render_markdown(after),
            )

    def test_file_set_change_blocks_comparison_even_when_file_counts_match(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tone-report-renamed-") as temporary:
            root = Path(temporary)
            before = root / "before.md"
            after = root / "after.md"
            before.write_text("材料已经核对。\n", encoding="utf-8")
            after.write_text("材料已经核对。\n", encoding="utf-8")

            comparison = tone.compare_reports(
                tone.analyze_target(before, display_root=root),
                tone.analyze_target(after, display_root=root),
            )
            self.assertEqual(comparison["scope"]["before"]["fileCount"], 1)
            self.assertEqual(comparison["scope"]["after"]["fileCount"], 1)
            self.assertFalse(comparison["scope"]["sameFiles"])
            self.assertEqual(comparison["scope"]["addedFiles"], ["after.md"])
            self.assertEqual(comparison["scope"]["removedFiles"], ["before.md"])
            self.assertEqual(comparison["validity"]["level"], "blocked")

    def test_structure_change_marks_comparison_qualified(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tone-report-structure-") as temporary:
            root = Path(temporary)
            before_dir = root / "before"
            after_dir = root / "after"
            before_dir.mkdir()
            after_dir.mkdir()
            before_file = before_dir / "draft.md"
            after_file = after_dir / "draft.md"
            before_file.write_text(
                "# 标题\n\n说实话，先说结论：材料已经核对，下一步安排可以直接查看。\n",
                encoding="utf-8",
            )
            after_file.write_text(
                "# 标题\n\n- 说实话，先说结论：材料已经核对，下一步安排可以直接查看。\n",
                encoding="utf-8",
            )

            before = tone.analyze_target(before_file, display_root=before_dir)
            after = tone.analyze_target(after_file, display_root=after_dir)
            after["comparison"] = tone.compare_reports(before, after)

            self.assertTrue(after["comparison"]["scope"]["sameFiles"])
            self.assertEqual(after["comparison"]["structure"]["status"], "changed")
            self.assertEqual(after["comparison"]["validity"]["level"], "qualified")
            self.assertIn("line-mix-changed", after["comparison"]["validity"]["codes"])
            changed = {
                row["key"]: row["delta"]
                for row in after["comparison"]["structure"]["lineMix"]
                if row["delta"] != 0
            }
            self.assertEqual(changed, {"list": 1})
            markdown = tone.render_markdown(after)
            self.assertIn("结构行数发生变化", markdown)
            self.assertIn("结构行变化", markdown)
            terminal = cli_ux.render("audit", after)
            self.assertIn("comparability: qualified", terminal)
            self.assertIn("structure changed (列表 +1)", terminal)

    def test_legacy_baseline_without_line_mix_is_qualified(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tone-report-legacy-") as temporary:
            root = Path(temporary)
            target = root / "draft.md"
            target.write_text("材料已经核对。\n", encoding="utf-8")
            before = tone.analyze_target(target, display_root=root)
            legacy = json.loads(json.dumps(before, ensure_ascii=False))
            legacy["schemaVersion"] = "1.0"
            legacy["scope"].pop("lineMix", None)
            legacy.pop("fileBreakdown", None)
            legacy_path = root / "legacy.json"
            legacy_path.write_text(
                json.dumps(legacy, ensure_ascii=False),
                encoding="utf-8",
            )

            loaded = tone.load_report(legacy_path)
            comparison = tone.compare_reports(loaded, before)
            self.assertEqual(comparison["validity"]["fileSet"], "matched")
            self.assertEqual(comparison["structure"]["status"], "unknown")
            self.assertEqual(comparison["validity"]["level"], "qualified")
            self.assertEqual(comparison["validity"]["codes"], ["line-mix-unknown"])
            self.assertFalse(comparison["sharedScope"]["available"])


class ToneBoundaryAndIntegrationTests(unittest.TestCase):
    def test_standalone_script_emits_json_and_refuses_unsafe_output_paths(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tone-report-cli-") as temporary:
            root = Path(temporary)
            target = root / "draft.md"
            target.write_text(MARKDOWN_FIXTURE, encoding="utf-8")
            original = target.read_bytes()

            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(target), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            report = json.loads(run.stdout)
            self.assertEqual(report["kind"], "00bot-copy/tone-report")

            same_target = subprocess.run(
                [sys.executable, str(SCRIPT), str(target), "--out", str(target)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(same_target.returncode, 2)
            self.assertIn("must not overwrite", same_target.stderr)
            self.assertEqual(target.read_bytes(), original)

            inside_directory = subprocess.run(
                [sys.executable, str(SCRIPT), str(root), "--out", str(root / "report.md")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(inside_directory.returncode, 2)
            self.assertIn("outside the inspected target", inside_directory.stderr)
            self.assertFalse((root / "report.md").exists())

    def test_invalid_inputs_fail_cleanly_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tone-report-errors-") as temporary:
            root = Path(temporary)
            binary = root / "data.json"
            binary.write_text("{}\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(binary)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("Markdown or plain text", result.stderr)
            self.assertNotIn("Traceback", result.stderr)

    def test_malformed_baseline_fields_fail_cleanly_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tone-report-bad-baseline-") as temporary:
            root = Path(temporary)
            target = root / "draft.md"
            target.write_text("材料已经核对。\n", encoding="utf-8")
            baseline = tone.analyze_target(target, display_root=root)
            baseline["scope"]["cjkChars"] = []
            baseline_path = root / "bad-baseline.json"
            baseline_path.write_text(
                json.dumps(baseline, ensure_ascii=False),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(ValueError, "invalid scope.cjkChars"):
                tone.load_report(baseline_path)

            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    str(target),
                    "--compare-json",
                    str(baseline_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("invalid scope.cjkChars", result.stderr)
            self.assertNotIn("Traceback", result.stderr)

    def test_runtime_wrapper_confines_targets_and_accepts_baseline_json(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tone-report-wrapper-") as temporary:
            root = Path(temporary)
            target = root / "guide.md"
            target.write_text(MARKDOWN_FIXTURE, encoding="utf-8")
            baseline = root / "baseline.json"
            baseline.write_text(
                json.dumps(tone.analyze_target(target, display_root=root), ensure_ascii=False),
                encoding="utf-8",
            )

            report = audit_bridge.run_tone_report(
                root,
                target="guide.md",
                compare_json="baseline.json",
            )
            self.assertEqual(report["kind"], "00bot-copy/tone-report")
            self.assertIn("comparison", report)
            self.assertTrue(report["comparison"]["scope"]["sameFiles"])

            with self.assertRaisesRegex(ValueError, "inside the workspace"):
                audit_bridge.run_tone_report(root, target="../outside.md")
            with self.assertRaisesRegex(ValueError, "workspace-relative"):
                audit_bridge.run_tone_report(root, target=str(target))

    def test_cli_and_mcp_expose_the_same_read_only_report(self) -> None:
        with tempfile.TemporaryDirectory(prefix="tone-report-surfaces-") as temporary:
            root = Path(temporary)
            target = root / "guide.md"
            target.write_text("说实话，先说结论：示例短文。\n", encoding="utf-8")

            cli = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "runtime" / "harness.py"),
                    "audit",
                    "tone",
                    "--workspace",
                    str(root),
                    "--target",
                    "guide.md",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cli.returncode, 0, cli.stderr)
            cli_report = json.loads(cli.stdout)
            self.assertEqual(cli_report["kind"], "00bot-copy/tone-report")

            tools = mcp_server.process_rpc_request(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            )
            names = {item["name"] for item in tools["result"]["tools"]}
            self.assertIn("00bot_copy_tone", names)

            call = mcp_server.process_rpc_request({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "00bot_copy_tone",
                    "arguments": {"workspace": str(root), "target": "guide.md"},
                },
            })
            self.assertFalse(call["result"]["isError"])
            mcp_report = json.loads(call["result"]["content"][0]["text"])
            self.assertEqual(mcp_report["kind"], "00bot-copy/tone-report")
            self.assertEqual(mcp_report["scope"]["files"], ["guide.md"])

            escaped = mcp_server.process_rpc_request({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "00bot_copy_tone",
                    "arguments": {"workspace": str(root), "target": "../outside.md"},
                },
            })
            self.assertTrue(escaped["result"]["isError"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
