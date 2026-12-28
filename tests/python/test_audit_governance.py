"""Check the standalone validator and both 00bot adapters on disposable projects."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))

import audit_bridge
import mcp_server


class GovernanceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "project"
        self.root.mkdir()

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))
        return path

    def check(self, **options):
        return audit_bridge.run_governance_audit(self.root, **options)

    def test_scoped_discovery_matches_every_path_and_prunes_literal_prefixes(self):
        self.write("AGENTS.md", "# Rules")
        self.write("docs/notes.md", "[rules](../AGENTS.md)")
        self.write("docs/old/bad.md", "[bad](absent.md)")
        self.write("docs/older/good.md", "# OK")
        self.write("other/ignored.txt", "# Not Markdown")
        self.assertEqual(self.check(paths=["."])["checked_markdown_files"], ["AGENTS.md"])
        report = self.check(paths=["docs", "docs/notes.md"], exclude=["docs/old", "missing"])
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["checked_markdown_files"], ["docs/notes.md", "docs/older/good.md"])
        self.assertEqual(report["scope"]["exclude_hits"], {"docs/old": 1, "missing": 0})
        glob = self.check(paths=["docs"], exclude=["docs/old/**"])
        self.assertIn("glob pattern", glob["warnings"][0])
        self.assertIn("absent.md", glob["errors"][0])
        for target in ("other", "other/ignored.txt", "docs/old", "docs/old/bad.md"):
            with self.subTest(target=target):
                empty = self.check(paths=["AGENTS.md", target], exclude=["docs/old"])
                self.assertFalse(empty["ok"])
                self.assertIn("matched 0 supported targets", empty["errors"][0])
        self.assertFalse(self.check(paths=["docs", "no-such-target"])["ok"])

    def test_paths_stay_relative_and_symlinks_are_not_read(self):
        readme = self.write("README.md", "# Home")
        outside = self.root.parent / "outside.md"
        outside.write_text("[unreachable](not-in-scope.md)", encoding="utf-8")
        for value in ("", "../outside.md", "C:/foreign", str(readme), "bad\x00", 4):
            with self.subTest(value=value):
                self.assertFalse(self.check(paths=[value])["ok"])
                self.assertFalse(self.check(exclude=[value])["ok"])
        self.assertFalse(self.check(paths=[])["ok"])
        self.assertFalse(self.check(paths="README.md")["ok"])
        self.write("docs/local.md", "[out](../../outside.md)")
        self.assertIn("escapes repository root", self.check(paths=["docs"])["errors"][0])
        (self.root / "AGENTS.md").symlink_to(outside)
        self.assertFalse(self.check(paths=["AGENTS.md"])["ok"])
        self.assertEqual(self.check()["checked_markdown_files"], ["README.md"])

    def test_design_reports_shadowed_duplicate_paths_and_effective_metrics(self):
        raw = '{\r\n"primitive":[{"重":1,"重":2}],"primitive":{"x":4},"semantic":{}}'
        self.write("DESIGN.json", raw)
        report = self.check()
        self.assertEqual(report["error_count"], 2, report)
        self.assertIn("Duplicate JSON key 'primitive' in object '<root>'", report["errors"][0])
        self.assertIn("Duplicate JSON key '重' in object 'primitive[0]'", report["errors"][1])
        self.assertIn("component", report["warnings"][0])
        self.assertEqual(report["design_json_metrics"]["DESIGN.json"], {
            "bytes": len(raw.encode()), "lines": 2, "object_keys": 3, "max_depth": 3,
        })
        for invalid in ('{"primitive":NaN}', '{"semantic":[]}', '[]'):
            self.write("DESIGN.json", invalid)
            self.assertFalse(self.check()["ok"])

    def test_direct_sidecar_and_ancestor_reference_checks_are_not_lost_or_duplicated(self):
        skill = "demo/SKILL.md"
        sidecar = "demo/agents/openai.yaml"
        self.write(skill, "---\nname: demo\ndescription: Demo\n---\n# Example")
        self.write(sidecar, 'interface:\n  display_name: true\n  default_prompt: "Use $demo-extra"\n')
        for paths in ([skill], [sidecar], [skill, sidecar, "demo"], None):
            with self.subTest(paths=paths):
                report = self.check(paths=paths)
                self.assertEqual(report["checked_sidecars"], [sidecar])
                self.assertEqual(report["error_count"], 1, report)
                self.assertIn("display_name must be a string", report["errors"][0])
                self.assertIn("omits explicit '$demo'", report["warnings"][0])
        self.assertTrue(self.check(paths=[skill], exclude=["demo/agents"])["ok"])
        self.write(sidecar, 'interface:\n  display_name: " "\n  default_prompt: null\n')
        self.assertEqual(self.check(paths=[sidecar])["warning_count"], 2)
        self.write("demo/references/a.md", "`[skip](missing.md)` [b](b.md)")
        self.write("demo/references/b.md", "# Example")
        focused = self.check(paths=["demo/references/a.md"])
        self.assertTrue(focused["ok"], focused)
        self.assertIn("flat 1-hop", focused["warnings"][0])

    def test_cli_standalone_and_mcp_share_scoped_report_and_failure(self):
        self.write("docs/item.md", "# Current")
        self.write("docs/archive/item.md", "[outdated](gone.md)")
        commands = [
            [sys.executable, "-B", str(ROOT / "runtime/harness.py"), "audit", "governance", "--workspace"],
            [sys.executable, "-B", str(audit_bridge.AUDIT_SKILL_DIR / "scripts/verify_governance.py"), "--root"],
        ]
        for prefix, status in (("docs/archive", 0), ("docs", 1)):
            args = {"workspace": str(self.root), "paths": ["docs"], "exclude": [prefix]}
            report = mcp_server.handle_tool_call("00bot_audit_governance", args)
            self.assertEqual(report["ok"], status == 0)
            for command in commands:
                process = subprocess.run(
                    [*command, str(self.root), "--paths", "docs", "--exclude", prefix, "--json"],
                    capture_output=True, text=True, timeout=15, cwd=self.root,
                )
                self.assertEqual(process.returncode, status, process.stderr)
                self.assertEqual(json.loads(process.stdout), report)
        with self.assertRaises(ValueError):
            mcp_server.handle_tool_call("00bot_audit_governance", {**args, "paths": "docs"})

    def test_artifact_probe_reports_overlap_links_and_partial_coverage(self):
        artifact = self.write("data/source.txt", "synthetic")
        os.link(artifact, self.root / "data/copy.txt")
        (self.root / "data/link.txt").symlink_to(artifact)
        report = audit_bridge.run_artifact_probe(self.root, artifact_dirs=[str(self.root / "data")])
        self.assertEqual(len(report["overlapping_roots"]), 1)
        self.assertEqual(report["summary"]["unique_files"], 1)
        self.assertEqual(report["summary"]["hardlink_duplicates"], 1)
        self.assertEqual(report["summary"]["coverage_status"], "PARTIAL")
        limited = audit_bridge.run_artifact_probe(self.root, max_files=1)
        self.assertEqual(limited["summary"]["coverage_status"], "TRUNCATED")
        self.assertIn("max_files", limited["truncation_reasons"])
