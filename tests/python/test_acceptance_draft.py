"""Acceptance drafts link requirement ids to tests and record real results without claiming acceptance."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))

import acceptance_draft

REQUIREMENTS = """# Demo v9.9.9

## safe-argv
Checks run as argv lists without a shell.

## stop-file
A stop file halts work before the next round.

## audit-trail
Every run keeps a record.

## nothing-tests-this
No test covers this yet.
"""

DEMO_TESTS = '''import unittest


class DemoTests(unittest.TestCase):
    def test_commands_are_lists(self):
        """Covers: safe-argv"""
        self.assertTrue(True)

    def test_stop_file_halts_the_loop(self):
        self.assertTrue(True)

    def test_records_are_written(self):
        self.assertEqual(1, 2)
'''


class AcceptanceDraftTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="00bot-acceptance-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / ".factgate" / "versions").mkdir(parents=True)
        (self.root / "docs").mkdir()
        (self.root / "tests" / "python").mkdir(parents=True)
        self.record = {
            "schemaVersion": 1, "version": "v9.9.9", "title": "Demo",
            "documents": [{"id": "demo", "type": "product-requirement", "title": "Demo", "ref": "docs/demo.md"}],
            "sources": [], "acceptance": {"status": "pending"}, "deployments": [], "release": {"status": "pending"},
        }
        (self.root / ".factgate" / "versions" / "v9.9.9.json").write_text(json.dumps(self.record), encoding="utf-8")
        (self.root / "docs" / "demo.md").write_text(REQUIREMENTS, encoding="utf-8")
        (self.root / "tests" / "python" / "test_demo.py").write_text(DEMO_TESTS, encoding="utf-8")
        self.folder = self.root / ".factgate" / "acceptance" / "v9.9.9"

    def write_map(self, mapping) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "map.json").write_text(json.dumps(mapping), encoding="utf-8")

    def test_draft_links_tests_runs_them_and_never_claims_acceptance(self):
        self.write_map({"audit-trail": ["test_demo.DemoTests.test_records_are_written"]})
        result = acceptance_draft.draft(self.root, "v9.9.9", run=True)
        self.assertEqual(result["unlinked"], ["nothing-tests-this"])
        self.assertEqual(result["caseStatus"], {"pass": 2, "fail": 1, "blocked": 1})
        manifest = json.loads((self.folder / "evidence.draft.json").read_text(encoding="utf-8"))
        status = {case["id"]: case["status"] for case in manifest["cases"]}
        self.assertEqual(status, {
            "safe-argv-acceptance": "pass", "stop-file-acceptance": "pass",
            "audit-trail-acceptance": "fail", "nothing-tests-this-acceptance": "blocked",
        })
        self.assertIn("suggestion", next(c["note"] for c in manifest["cases"] if c["id"] == "stop-file-acceptance"))
        self.assertEqual(manifest["documents"], [{"documentId": "demo", "requirementIds": [
            "safe-argv", "stop-file", "audit-trail", "nothing-tests-this"]}])
        report = (self.folder / "draft-report.md").read_text(encoding="utf-8")
        self.assertIn("`test_demo.DemoTests.test_commands_are_lists` (declared): pass", report)
        self.assertIn("(mapped): fail", report)
        self.assertFalse((self.folder / "evidence.json").exists())
        record = json.loads((self.root / ".factgate" / "versions" / "v9.9.9.json").read_text(encoding="utf-8"))
        self.assertEqual(record, self.record)

    def test_confirmed_links_replace_name_based_suggestions(self):
        self.write_map({"stop-file": ["test_demo.DemoTests.test_records_are_written"]})
        links = acceptance_draft.link(
            self.root, "v9.9.9", acceptance_draft.requirements(self.root, "v9.9.9"),
            acceptance_draft.collect_tests(self.root / "tests" / "python"),
        )
        self.assertEqual(links["stop-file"], {"test_demo.DemoTests.test_records_are_written": "mapped"})
        self.assertEqual(links["safe-argv"], {"test_demo.DemoTests.test_commands_are_lists": "declared"})
        result = acceptance_draft.draft(self.root, "v9.9.9")
        manifest = json.loads((self.folder / "evidence.draft.json").read_text(encoding="utf-8"))
        self.assertNotIn("suggestion", " ".join(case["note"] for case in manifest["cases"]))
        self.assertEqual(result["unlinked"], ["audit-trail", "nothing-tests-this"])

    def test_without_a_run_linked_cases_stay_skipped(self):
        result = acceptance_draft.draft(self.root, "v9.9.9")
        self.assertFalse(result["ran"])
        self.assertEqual(result["caseStatus"], {"skipped": 2, "blocked": 2})

    def test_invalid_inputs_are_refused(self):
        with self.assertRaisesRegex(ValueError, "v1.2.3"):
            acceptance_draft.draft(self.root, "latest")
        with self.assertRaisesRegex(ValueError, "inside the project"):
            acceptance_draft.draft(self.root, "v9.9.9", tests="../elsewhere")
        self.write_map({"audit-trail": ["test_demo.DemoTests.test_missing"]})
        with self.assertRaisesRegex(ValueError, "was not found"):
            acceptance_draft.draft(self.root, "v9.9.9")


if __name__ == "__main__":
    unittest.main()
