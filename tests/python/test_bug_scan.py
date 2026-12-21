"""Read-only bug discovery on synthetic workspaces, without a Repair Case or test suite."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))

import audit_bridge
import cli_ux
import mcp_server


class BugScanTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="00bot-bugs-")
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name) / "project"
        self.workspace.mkdir()

    def write(self, name, text):
        path = self.workspace / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def scan(self, **options):
        return audit_bridge.run_bug_scan(self.workspace, **options)

    def cli(self, *options):
        result = subprocess.run(
            ["node", str(ROOT / "bin/00bot.js"), "audit", "bugs", "--workspace", str(self.workspace),
             "--json", *options], capture_output=True, text=True, timeout=20,
        )
        return result.returncode, json.loads(result.stdout)

    def test_reports_trigger_locations_not_source_or_execution_claims(self):
        self.write("src/orders.py", (
            "from pathlib import Path\nPath('unexpected').touch()\n"
            "mapping = {'private-fixture': 0,\n           'private-fixture': 1}\n"
            "assert (ready, 'not ready')\n"
            "if state == 'done' or 'pending': pass\n"
            "try: run()\nexcept ValueError or TypeError: pass\n"
        ))
        before = list(self.workspace.rglob("*"))
        report = self.scan()
        self.assertEqual(report["findings"], self.scan(target="src")["findings"])
        self.assertEqual(before, list(self.workspace.rglob("*")))
        self.assertEqual(report["outcome"], "candidates")
        self.assertEqual(report["total"], 4)
        self.assertEqual({item["line"] for item in report["findings"]}, {4, 5, 6, 8})
        for item in report["findings"]:
            self.assertEqual(item["file"], "src/orders.py")
            self.assertEqual(item["evidence"], "static")
            self.assertTrue(item["verify"])
        self.assertNotIn("private-fixture", json.dumps(report))
        self.assertNotIn(str(self.workspace), json.dumps(report))
        self.assertIn("src/orders.py:4", cli_ux.render("audit", report))

    def test_finds_commander_collision_and_async_and_comparison_errors(self):
        self.write("tool.ts", (
            "import { Command } from 'commander';\nconst root = new Command();\n"
            "root.version('2.0');\nconst child = root.command('group');\n"
            "child.command('check').requiredOption('--version <id>');\n"
            "const select = (values: number[]) => values.filter(async value => value > 0);\n"
        ))
        self.write("other.mjs", "if (amount === NaN) stop();\nawait jobs.forEach(async job => job());\n")
        report = self.scan()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["total"], 4)
        self.assertEqual({(row["file"], row["line"]) for row in report["findings"]}, {
            ("tool.ts", 5), ("tool.ts", 6), ("other.mjs", 1), ("other.mjs", 2),
        })
        collision, = [row for row in report["findings"] if row["rule"] == "js.commander-option-shadow"]
        self.assertEqual(collision["relatedLine"], 3)
        self.assertEqual(self.scan(target="tool.ts")["total"], 2)

    def test_no_false_hits_from_comments_strings_or_unrelated_commands(self):
        self.write("ok.py", "# assert (bad, 'x')\nassert ready, 'message'\nname = name or 'fallback'\n")
        self.write("ok.ts", (
            "import { Command } from 'commander';\nconst first = new Command().version('1');\n"
            "const second = new Command(); second.command('read').option('--version <id>');\n"
            "first.enablePositionalOptions().command('check').option('--version <id>');\n"
            "// jobs.filter(async () => false)\nconst example = `if (v === NaN) {}`;\n"
            "const good = jobs.filter(job => job.done);\n"
        ))
        report = self.scan()
        self.assertEqual(report["outcome"], "no-findings", report)
        self.assertEqual(report["scope"]["filesScanned"], 2)
        self.assertFalse(report["findings"])

    def test_preserves_other_results_when_a_file_cannot_be_parsed(self):
        self.write("good.ts", "const options = { size: 3, 'size': 4 };\n")
        self.write("broken.ts", "export const bad = ;\n")
        self.write("broken.py", "if: invalid\n")
        self.write("mask.py", "def mask():\n    try: raise ValueError\n    finally: return None\n")
        code, report = self.cli("--fail-on-findings")
        self.assertEqual(code, 2)
        self.assertEqual(report["outcome"], "partial")
        self.assertEqual(report["gaps"], {"unparsed": 2})
        self.assertEqual([item["rule"] for item in report["findings"]], ["duplicate-key", "py.finally-return"])

    def test_unsupported_or_over_budget_targets_do_not_claim_zero_bugs(self):
        (self.workspace / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
        self.assertEqual(self.cli()[0], 2)
        self.write("nested/demo.py", "pass\n")
        self.assertIn("max_depth", self.scan(max_depth=0)["gaps"])
        self.write("large.py", " " * (512 * 1024 + 1))
        self.assertIn("file_size", self.scan()["gaps"])
        self.assertEqual(self.cli("--target", "nested", "--fail-on-findings")[0], 0)

    def test_every_text_file_gets_the_language_neutral_rules(self):
        start, middle, end = "<" * 7, "=" * 7, ">" * 7
        conflict = f"{start} HEAD\nold\n{middle}\nnew\n{end} feature\n"
        self.write("cmd/main.go", "package main\n\n" + conflict)
        self.write("docs/notes.md", "# Notes\r\n" + conflict.replace("\n", "\r\n"))
        self.write("app.py", "x = 1\n" + conflict)
        # A lone marker, a longer run and markers out of order are not conflicts.
        self.write(
            "README.md",
            f"Title\n{middle}\n{start}< not a marker\n{end} quote\n{start}\n",
        )
        (self.workspace / "logo.png").write_bytes(b"\x89PNG\0" + conflict.encode())
        report = self.scan()
        rows = [(row["file"], row["line"], row.get("relatedLine"))
                for row in report["findings"]]
        self.assertEqual(rows, [
            ("app.py", 2, 6), ("cmd/main.go", 3, 7), ("docs/notes.md", 2, 6),
        ])
        rules = {row["rule"] for row in report["findings"]}
        self.assertEqual(rules, {"conflict-marker"})
        self.assertEqual(report["scope"]["byLanguage"], {"otherText": 3})
        self.assertEqual(report["gaps"], {"unparsed": 1})
        self.assertEqual(report["outcome"], "partial")
        self.assertEqual(self.scan(target="cmd/main.go")["total"], 1)

    def test_repeated_keys_in_strict_json_are_found_with_their_lines(self):
        self.write("package.json", (
            '{\n  "name": "demo",\n  "scripts": {"test": "a", "lint": "b"},\n'
            '  "items": [{"id": 1}, {"id": 2}],\n'
            '  "note": "a \\"quoted\\": value",\n'
            '  "scripts": {"test": "c", "test": "d"}\n}\n'
        ))
        self.write("data/min.json", '{"a":1,"b":{"a":2},"a":3}')
        self.write(
            "tsconfig.json", '{\n  // comments make this JSONC\n  "a": 1, "a": 2\n}\n'
        )
        report = self.scan()
        rows = [(row["file"], row["line"], row.get("relatedLine"), row["rule"])
                for row in report["findings"]]
        self.assertEqual(rows, [
            ("data/min.json", 1, 1, "duplicate-key"),
            ("package.json", 6, 3, "duplicate-key"),
            ("package.json", 6, 6, "duplicate-key"),
        ])
        self.assertEqual(report["outcome"], "candidates")
        self.assertEqual(report["scope"]["byLanguage"], {"otherText": 3})

    def test_text_files_have_their_own_size_limit(self):
        self.write("big.log", "x" * (8 * 1024 * 1024 + 1))
        self.write("small.txt", "fine\n")
        report = self.scan()
        self.assertEqual(report["gaps"], {"file_size": 1})
        self.assertEqual(report["outcome"], "partial")
        self.assertEqual(report["scope"]["filesScanned"], 1)

    def test_scope_excludes_links_sensitive_names_and_generated_files(self):
        for name in ("src/ok.py", "node_modules/dep.js", "dist/output.ts", "credentials.py", ".env.py", "secrets/key.py"):
            self.write(name, "pass\n" if name == "src/ok.py" else "assert (False, 'ignored')\n")
        outside = self.workspace.parent / "outside.py"
        outside.write_text("assert (False, 'outside')\n", encoding="utf-8")
        (self.workspace / "alias.py").symlink_to(outside)
        (self.workspace / "link").symlink_to(self.workspace.parent, target_is_directory=True)
        report = self.scan()
        self.assertEqual(report["scope"]["filesScanned"], 1, report)
        self.assertEqual(report["total"], 0)
        for target in ("../outside.py", str(outside), "link/outside.py", "alias.py", "credentials.py", ".env.py"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.scan(target=target)

    def test_diff_is_file_scoped_and_includes_untracked_sources(self):
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=self.workspace, text=True).strip()

        git("init", "-q")
        self.write("unchanged.py", "assert (ready, 'old')\n")
        self.write("changed.py", "pass\n")
        git("add", "--", "changed.py", "unchanged.py")
        tree = git("write-tree")
        self.assertEqual(self.scan(diff_base=tree)["outcome"], "no-changes")
        self.write("changed.py", "assert (ready, 'new')\n")
        self.write("new.py", "assert (ready, 'new')\n")
        self.write(".gitignore", "ignored.py\n")
        self.write("ignored.py", "assert (ready, 'ignored')\n")
        report = self.scan(diff_base=tree)
        self.assertEqual(report["scope"]["diffBase"], tree)
        self.assertEqual([row["file"] for row in report["findings"]], ["changed.py", "new.py"])
        self.assertEqual(self.scan(diff_base=tree, target="new.py")["total"], 1)
        with self.assertRaises(ValueError):
            self.scan(diff_base="--help")
        with self.assertRaises(ValueError):
            self.scan(diff_base="no-such-ref")

    def test_coverage_gaps_and_output_limits_are_not_clean_scans(self):
        self.assertEqual(self.scan()["outcome"], "inconclusive")
        self.write("first.py", "assert (False, 'a')\nassert (False, 'b')\n")
        self.write("second.py", "pass\n")
        report = self.scan(max_files=1)
        self.assertFalse(report["ok"])
        self.assertIn("max_files", report["gaps"])
        report = self.scan(top_n=1)
        self.assertEqual(report["total"], 2)
        self.assertEqual(len(report["findings"]), 1)
        self.write("extra.js", "if (n === NaN) fail();\n")
        with patch("subprocess.run", side_effect=FileNotFoundError):
            report = self.scan()
        self.assertFalse(report["ok"])
        self.assertEqual(report["total"], 2)
        self.assertIn("js_parser", report["gaps"])
        for options in ({"timeout_seconds": float("nan")}, {"top_n": 0}, {"max_files": -1}):
            with self.assertRaises(ValueError):
                self.scan(**options)

    def test_cli_and_mcp_share_read_only_results_and_ci_is_opt_in(self):
        self.write("demo.py", "assert (False, 'oops')\n")
        code, report = self.cli()
        self.assertEqual(code, 0)
        self.assertEqual(report["kind"], "00bot-audit/bug-report")
        self.assertEqual(self.cli("--fail-on-findings"), (1, report))
        self.assertEqual(self.cli("--target", "../escape.py")[0], 2)
        self.assertIn("00bot_audit_bugs", {tool["name"] for tool in mcp_server.MCP_TOOLS})
        self.assertEqual(mcp_server.handle_tool_call("00bot_audit_bugs", {"workspace": str(self.workspace)}), report)
