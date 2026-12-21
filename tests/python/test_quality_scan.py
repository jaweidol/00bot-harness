"""Quality scan: a fixed standard, metrics, and new code held to it in messy code."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))

import audit_bridge
import harness
import mcp_server

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime_fixture import IsolatedFleetTestCase  # noqa: E402

quality = audit_bridge._load_script_module(
    "zerobot_audit_quality",
    audit_bridge.AUDIT_SKILL_DIR / "scripts" / "quality_scan.py",
)

# Legacy code with every habit new code must not copy: tabs next to spaces, a
# swallowed exception, a bare except, var, trailing spaces, CRLF, and one function
# that is already too complex.
LEGACY_PY = (
    "def tangled(a, b, c):\n"
    "\tif a:\n"
    "\t\tif b:\n"
    "\t\t\tif c:\n"
    "\t\t\t\treturn 1\n"
    "\tif a or b or c or a and b:\n"
    "\t\treturn 2\n"
    "\tfor x in a:\n"
    "\t\tif x: return 3\n"
    "\twhile b:\n"
    "\t\tb -= 1\n"
    "\ttry:\n"
    "\t\tpass\n"
    "\texcept:\n"
    "\t\tpass\n"
    "\treturn 4 if c else 5\n"
    "\n"
    "def tidy(value):   \n"
    "    return value\n"
)
LEGACY_JS = (
    "var total = 0;\r\n"
    "function add(x) {\r\n"
    "\tvar y = x;\r\n"
    "    try { total += y; } catch (e) {}\r\n"
    "}\r\n"
)


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True
    ).stdout.strip()


class QualityTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Path(tempfile.mkdtemp(prefix="00bot-quality-")).resolve()
        self.addCleanup(shutil.rmtree, self.repo, True)
        git(self.repo, "init", "--quiet", "-b", "main")
        git(self.repo, "config", "user.name", "Test User")
        git(self.repo, "config", "user.email", "test@example.invalid")

    def write(self, name: str, text: str) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def commit(self) -> None:
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "--quiet", "-m", "change")

    def scan(self, **options) -> dict:
        options = quality.QualityOptions(**{"top_n": 500, **options})
        return quality.scan(self.repo, options)

    def rules(self, report: dict, cls: str) -> list:
        return sorted(
            (row["file"], row["line"], row["rule"])
            for row in report["findings"]
            if row["class"] == cls
        )

    def cli(self, *args) -> tuple:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = harness.main(
                ["audit", "quality", "--workspace", str(self.repo), "--json", *args]
            )
        return code, json.loads(out.getvalue())


class StandardTests(QualityTestBase):
    def test_defaults_ignore_the_majority_style_of_legacy_code(self) -> None:
        self.write("legacy.py", "def f():\n\treturn 1\n" * 50)
        standard = quality.resolve_standard(self.repo, "python")
        self.assertEqual(
            standard["indent"], {"value": "spaces", "source": "default: PEP 8"}
        )
        self.assertEqual(standard["maxLineLength"]["value"], 88)
        self.assertEqual(
            quality.resolve_standard(self.repo, "typescript")["maxLineLength"],
            {"value": 80, "source": "default: Prettier"},
        )

    def test_declared_settings_win_and_name_their_source(self) -> None:
        self.write("pyproject.toml", "[tool.ruff]\nline-length = 120\n")
        self.assertEqual(
            quality.resolve_standard(self.repo, "python")["maxLineLength"],
            {"value": 120, "source": "pyproject.toml [tool.ruff]"},
        )
        self.write(
            ".editorconfig",
            "root = true\n[*]\nend_of_line = crlf\n"
            "[*.{py,pyi}]\nindent_style = tab\nmax_line_length = 100\n",
        )
        python = quality.resolve_standard(self.repo, "python")
        self.assertEqual(
            python["indent"], {"value": "tabs", "source": ".editorconfig [*.{py,pyi}]"}
        )
        self.assertEqual(
            python["maxLineLength"]["value"],
            100,
            ".editorconfig is applied after pyproject.toml",
        )
        self.assertEqual(
            python["lineEnding"], {"value": "crlf", "source": ".editorconfig [*]"}
        )
        self.assertEqual(
            quality.resolve_standard(self.repo, "javascript")["indent"]["value"],
            "spaces",
        )

        self.write(
            ".prettierrc",
            json.dumps({"useTabs": True, "printWidth": 110, "endOfLine": "auto"}),
        )
        (self.repo / ".editorconfig").unlink()
        script = quality.resolve_standard(self.repo, "typescript")
        self.assertEqual(script["indent"], {"value": "tabs", "source": ".prettierrc"})
        self.assertEqual(
            (script["maxLineLength"]["value"], script["lineEnding"]["value"]),
            (110, "any"),
        )
        (self.repo / ".prettierrc").unlink()
        self.write("package.json", json.dumps({"prettier": {"printWidth": 100}}))
        self.assertEqual(
            quality.resolve_standard(self.repo, "javascript")["maxLineLength"],
            {"value": 100, "source": "package.json prettier"},
        )
        self.write(".editorconfig", "[*.js]\nmax_line_length = off\n")
        self.assertIsNone(
            quality.resolve_standard(self.repo, "javascript")["maxLineLength"]["value"]
        )


class MetricTests(QualityTestBase):
    def test_python_metrics_and_patterns(self) -> None:
        source = textwrap.dedent("""\
            import pdb

            class Shop:
                def method(self, a, b, c, d, e, f, g):
                    return a

            def deep(a):
                if a:
                    for x in a:
                        while x:
                            with open(x) as handle:
                                if handle:
                                    return 1
                elif a is None:
                    return 2

            def risky(items=[], *, cache={}, seen=set()):
                try:
                    breakpoint()
                except Exception:
                    pass
                except:
                    ...
                pdb.set_trace()
            """)
        analysis = quality.analyze_python(source)
        functions = {item["name"]: item for item in analysis["functions"]}
        self.assertEqual(functions["Shop.method"]["params"], 7, "self is not counted")
        self.assertEqual(
            (functions["deep"]["nesting"], functions["deep"]["complexity"]), (5, 6)
        )
        self.assertEqual(
            sorted(analysis["patterns"]),
            [
                ("debugger", 19),
                ("debugger", 24),
                ("py.bare-except", 22),
                ("py.mutable-default", 17),
                ("py.mutable-default", 17),
                ("py.mutable-default", 17),
                ("swallowed-exception", 20),
                ("swallowed-exception", 22),
            ],
        )

    def test_only_broad_or_bare_ignored_errors_count_as_swallowed(self) -> None:
        narrow = (
            "def stop(p):\n    try:\n        p.kill()\n"
            "    except (ProcessLookupError, OSError):\n        pass\n"
        )
        self.assertEqual(
            quality.analyze_python(narrow)["patterns"],
            [],
            "a narrow ignore is deliberate",
        )
        broad = narrow.replace("(ProcessLookupError, OSError)", "(OSError, Exception)")
        self.assertEqual(
            quality.analyze_python(broad)["patterns"], [("swallowed-exception", 4)]
        )

    def test_function_length_counts_every_line(self) -> None:
        long = "def long():\n" + "    x = 1\n" * 61
        self.assertEqual(quality.analyze_python(long)["functions"][0]["length"], 62)

    def test_script_metrics_patterns_and_unparsable_gap(self) -> None:
        self.write(
            "app.ts",
            textwrap.dedent("""\
            var legacy = 1;
            export class Cart {
              total(items: any, a, b, c, d, e, f) {
                for (const i of items) {
                  if (i) { if (a) { if (b) { if (c) { debugger; } } } }
                }
                return (a && b || c) ?? d;
              }
            }
            // @ts-ignore
            const run = () => { try { legacy++; } catch (error) {} };
            try { run(); } catch { /* optional: older runtimes lack this */ }
            """),
        )
        self.write("broken.js", "function (\n")
        report = self.scan()
        self.assertEqual(report["outcome"], "partial")
        self.assertEqual(report["gaps"], {"unparsed": 1})
        found = {
            (row["rule"], row["line"], row.get("symbol"), row.get("value"))
            for row in report["findings"]
        }
        for expected in [
            ("parameters", 3, "Cart.total", 7),
            ("nesting", 3, "Cart.total", 5),
            ("js.var", 1, None, None),
            ("ts.any", 3, None, None),
            ("debugger", 5, None, None),
            ("ts.ignore", 10, None, None),
            ("swallowed-exception", 11, None, None),
        ]:
            self.assertIn(expected, found)
        self.assertNotIn(
            ("swallowed-exception", 12, None, None),
            found,
            "a commented empty catch is deliberate",
        )
        complexity = quality.analyze_scripts(
            [(".ts", (self.repo / "app.ts").read_text())], time.monotonic() + 60
        )[0]
        self.assertEqual(
            next(f for f in complexity["functions"] if f["name"] == "Cart.total")[
                "complexity"
            ],
            9,
        )
        self.assertEqual(
            [f["name"] for f in complexity["functions"]], ["Cart.total", "run"]
        )

    def test_line_checks_follow_the_standard(self) -> None:
        standard = quality.resolve_standard(self.repo, "python")
        text = "\tx = 1\n\t  y = 2\nz = 3   \nw = 4\r\n" + "v" * 89 + "\n"
        rules = [
            (row["rule"], row["line"])
            for row in quality.line_findings(text, standard, None)
        ]
        self.assertEqual(
            rules,
            [
                ("style.tab-indent", 1),
                ("style.mixed-indent", 2),
                ("style.trailing-space", 3),
                ("style.crlf", 4),
                ("style.line-length", 5),
            ],
        )
        self.assertEqual(
            quality.line_findings(text, standard, {3}),
            [{"rule": "style.trailing-space", "line": 3, "setting": "trimTrailing"}],
        )
        self.write(
            ".editorconfig",
            "[*.py]\nindent_style = tab\nend_of_line = crlf\n"
            "trim_trailing_whitespace = false\n",
        )
        tabs = quality.resolve_standard(self.repo, "python")
        self.assertEqual(
            [row["rule"] for row in quality.line_findings(text, tabs, None)],
            ["style.mixed-indent", "style.line-length"],
        )


class NewCodeGateTests(QualityTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.write("legacy.py", LEGACY_PY)
        self.write("web/legacy.js", LEGACY_JS)
        self.commit()

    def test_clean_change_in_a_messy_project_passes_and_legacy_is_only_reported(
        self,
    ) -> None:
        with (self.repo / "legacy.py").open("a", encoding="utf-8") as handle:
            handle.write("\n\ndef total(values):\n    return sum(values)\n")
        with (self.repo / "web" / "legacy.js").open("ab") as handle:
            handle.write(b"export const double = (x) => x * 2;\n")
        report = self.scan(diff_base="HEAD")
        self.assertEqual(report["outcome"], "clean-change", report["findings"][:5])
        self.assertEqual(
            (report["summary"]["new"], report["summary"]["worsened"]), (0, 0)
        )
        legacy = report["legacy"]["byRule"]
        for rule in (
            "complexity",
            "py.bare-except",
            "swallowed-exception",
            "js.var",
            "style.tab-indent",
            "style.crlf",
        ):
            self.assertIn(rule, legacy)
        code, result = self.cli("--diff-base", "HEAD", "--fail-on-findings")
        self.assertEqual((code, result["outcome"]), (0, "clean-change"))

    def test_copying_legacy_style_is_new_even_though_the_file_already_does_it(
        self,
    ) -> None:
        with (self.repo / "legacy.py").open("a", encoding="utf-8") as handle:
            handle.write(
                "\ndef copied(x):\n\ttry:\n\t\treturn x   \n\texcept:\n\t\tpass\n"
            )
        with (self.repo / "web" / "legacy.js").open("ab") as handle:
            handle.write(b"var again = 1;\r\n")
        report = self.scan(diff_base="HEAD")
        self.assertEqual(report["outcome"], "new-findings")
        self.assertEqual(
            self.rules(report, "new"),
            [
                ("legacy.py", 22, "style.tab-indent"),
                ("legacy.py", 23, "style.tab-indent"),
                ("legacy.py", 23, "style.trailing-space"),
                ("legacy.py", 24, "py.bare-except"),
                ("legacy.py", 24, "style.tab-indent"),
                ("legacy.py", 24, "swallowed-exception"),
                ("legacy.py", 25, "style.tab-indent"),
                ("web/legacy.js", 6, "js.var"),
                ("web/legacy.js", 6, "style.crlf"),
            ],
        )
        self.assertEqual(report["findings"][0]["class"], "new")
        self.assertEqual(report["summary"]["errors"], 2)
        inventory = {row["file"]: row for row in report["inventory"]}
        self.assertEqual(inventory["web/legacy.js"]["varDeclarations"], 3)
        self.assertEqual(inventory["web/legacy.js"]["crlfLines"], 6)
        self.assertGreater(inventory["legacy.py"]["tabIndentLines"], 10)
        self.assertGreater(inventory["legacy.py"]["spaceIndentLines"], 0)
        self.assertIn(
            "spaces (default: PEP 8), LF (default: LF)",
            inventory["legacy.py"]["newCodeHeldTo"],
        )
        code, result = self.cli("--diff-base", "HEAD", "--fail-on-findings")
        self.assertEqual((code, result["summary"]["new"]), (1, 9))
        self.assertEqual(
            self.cli("--diff-base", "HEAD")[0], 0, "report-only by default"
        )

    def test_a_function_made_worse_is_worsened_and_a_new_breach_is_new(self) -> None:
        text = LEGACY_PY.replace(
            "\treturn 4 if c else 5\n",
            "\tif a and c:\n\t\treturn 6\n\treturn 4 if c else 5\n",
        )
        text = text.replace(
            "def tidy(value):   \n    return value\n",
            "def tidy(value):   \n"
            "    if value and value.a and value.b and value.c and value.d:\n"
            "        return 1\n"
            "    if value or value.e or value.f or value.g or value.h:\n"
            "        return 2\n"
            "    return value\n",
        )
        self.write("legacy.py", text)
        report = self.scan(diff_base="HEAD")
        worsened = [row for row in report["findings"] if row["class"] == "worsened"]
        self.assertEqual(
            [
                (row["symbol"], row["rule"], row["baseValue"], row["value"])
                for row in worsened
            ],
            [("tangled", "complexity", 14, 16)],
        )
        self.assertIn(("legacy.py", 20, "complexity"), self.rules(report, "new"))
        self.assertEqual(report["outcome"], "new-findings")

    def test_moved_or_renamed_functions_keep_their_legacy_status(self) -> None:
        self.write(
            "legacy.py",
            LEGACY_PY.replace(
                "def tangled(a, b, c):",
                "class Holder:\n    pass\n\n\ndef renamed(a, b, c):",
            ),
        )
        self.write(
            "web/legacy.js",
            LEGACY_JS + "function longer(a, b, c, d, e, f, g) { return a; }\n",
        )
        report = self.scan(diff_base="HEAD")
        moved = [row for row in report["findings"] if row.get("movedFrom")]
        self.assertEqual(
            {(row["symbol"], row["movedFrom"]) for row in moved},
            {("renamed", "tangled")},
        )
        self.assertNotIn(
            "complexity",
            {row["rule"] for row in report["findings"] if row["class"] == "new"},
        )
        self.assertIn(
            ("web/legacy.js", 6, "parameters"),
            self.rules(report, "new"),
            "a genuinely new function is still new",
        )

    def test_untracked_files_are_entirely_new_and_unchanged_files_are_skipped(
        self,
    ) -> None:
        self.write("fresh.py", "def fresh(a=[]):\n    return a\n")
        report = self.scan(diff_base="HEAD")
        self.assertEqual(report["scope"]["unchanged"], 2)
        self.assertEqual(
            self.rules(report, "new"), [("fresh.py", 1, "py.mutable-default")]
        )
        self.assertEqual(report["summary"]["legacy"], 0)
        (self.repo / "fresh.py").unlink()
        self.assertEqual(self.scan(diff_base="HEAD")["outcome"], "no-changes")


class InterfaceTests(QualityTestBase):
    def test_cli_errors_and_mcp_tool(self) -> None:
        self.write("a.py", "def a():\n    return 1\n")
        self.commit()
        code, result = self.cli("--target", "../outside")
        self.assertEqual((code, result["outcome"]), (2, "error"))
        code, result = self.cli("--diff-base", "no-such-ref")
        self.assertEqual(code, 2)
        code, result = self.cli()
        self.assertEqual(
            (code, result["outcome"], result["kind"]),
            (0, "no-findings", "00bot-audit/quality-report"),
        )
        self.assertIn(
            "00bot_audit_quality", {tool["name"] for tool in mcp_server.MCP_TOOLS}
        )
        report = mcp_server.handle_tool_call(
            "00bot_audit_quality", {"workspace": str(self.repo)}
        )
        self.assertEqual(
            (report["kind"], report["outcome"]),
            ("00bot-audit/quality-report", "no-findings"),
        )


class BuilderRuleTests(IsolatedFleetTestCase):
    def test_autopilot_builders_get_the_new_code_standard(self) -> None:
        import autopilot
        import factgate_bridge

        text = autopilot.build_instructions(
            "shop-builder", "Fix the cart", [{"id": "unit", "argv": ["pnpm", "test"]}]
        )
        self.assertIn(factgate_bridge.NEW_CODE_STANDARD, text)
        self.assertIn(
            "Do not copy inconsistent formatting", factgate_bridge.NEW_CODE_STANDARD
        )
        self.assertIn("plainest code that works", factgate_bridge.NEW_CODE_STANDARD)
        review = factgate_bridge.REVIEW_NEW_CODE_STANDARD
        self.assertIn("more complicated than the task needs", review)


if __name__ == "__main__":
    unittest.main(verbosity=2)
