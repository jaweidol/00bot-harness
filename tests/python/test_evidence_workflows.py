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
