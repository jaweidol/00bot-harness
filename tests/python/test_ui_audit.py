"""Web UI audit: CLI boundaries, desktop/mobile browser samples and pixel changes."""

from __future__ import annotations

import contextlib
import http.server
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))

import autopilot_state as state
import capture
import cli_ux
import harness
import ui_audit


class UiAuditBase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="00bot-ui-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.workspace = root / "project"
        self.workspace.mkdir()
        self.home = root / "state"
        environment = patch.dict(os.environ, {"ZEROBOT_HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)

    def cli(self, *options):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = harness.main([
                "audit", "ui", *options, "--workspace", str(self.workspace), "--json",
            ])
        return code, json.loads(output.getvalue())


class UiAuditTests(UiAuditBase):
    def test_no_url_explains_the_terminal_command_without_probing_ports(self):
        with patch.object(capture, "call_runner", side_effect=AssertionError):
            code, report = self.cli()
        self.assertEqual((code, report["outcome"]), (0, "usage"))
        self.assertFalse(self.home.exists())
        result = subprocess.run(
            ["node", str(ROOT / "bin/00bot.js"), "audit", "ui"],
            cwd=self.workspace, capture_output=True, text=True, timeout=15, check=True,
        )
        self.assertIn("00bot audit ui http://localhost:3000", result.stdout)
        self.assertIn("/00bot-audit ui", result.stdout)

    def test_invalid_options_or_targets_are_refused_without_opening_a_browser(self):
        local = "http://localhost:3000"
        cases = [
            ("file:///tmp/page.html",), ("https://outside.invalid",),
            ("http://localhost:65536",), ("http://[::1",),
            ("http://secret-text@localhost",), ("http://bad.invalid\\@localhost",),
            (local, "--timeout", "nan"), (local, "--top", "0"),
            (local, "--baseline", "../outside"), (local, "--diff-base", "HEAD"),
            (local, "--enqueue"), ("--fail-on-findings",), ("--target", "src"),
        ]
        with patch.object(capture, "call_runner", side_effect=AssertionError):
            for options in cases:
                with self.subTest(options=options):
                    code, result = self.cli(*options)
                    self.assertEqual((code, result["outcome"]), (2, "refused"))
                    self.assertNotIn("secret-text", json.dumps(result))
        self.assertFalse(self.home.exists())

    def test_state_directory_cannot_write_inside_target(self):
        with patch.dict(os.environ, {"ZEROBOT_HOME": str(self.workspace / "state")}):
            code, report = self.cli("http://localhost")
        self.assertEqual((code, report["outcome"]), (2, "refused"))
        self.assertFalse(list(self.workspace.iterdir()))

    def test_external_hosts_require_an_exact_one_time_confirmation(self):
        hosts = [
            ("https://Shop.invalid:8443/", "SHOP.invalid", "shop.invalid"),
            ("http://192.0.2.7/", "192.0.2.7", "192.0.2.7"),
            ("http://10.0.0.7:8000/", "10.0.0.7", "10.0.0.7"),
            ("https://[2001:db8::1]/", "[2001:db8::1]", "2001:db8::1"),
            ("https://例子.invalid/", "例子.invalid", "xn--fsqu00a.invalid"),
        ]
        with patch.object(capture, "call_runner", return_value=(None, "stub")) as run:
            for url, allowed, expected in hosts:
                with self.subTest(host=expected):
                    code, report = self.cli(url, "--allow-host", allowed)
                    self.assertEqual((code, report["error"]), (2, "stub"))
                    self.assertEqual(run.call_args.args[0]["host"], expected)
                    self.assertEqual(self.cli(url)[1]["outcome"], "refused")
            self.assertEqual(run.call_count, len(hosts))

    def test_bad_host_confirmations_do_not_open_or_disclose_the_url(self):
        url = "https://shop.invalid/?private-text"
        cases = [
            (url, "*"), (url, "invalid"), (url, "https://shop.invalid/"),
            (url, "shop.invalid:443"), (url, "shop.invalid/path"),
            ("https://private-text@shop.invalid", "shop.invalid"),
            ("https://shop.invalid.evil.invalid/", "shop.invalid"),
            ("http://127.0.0.1/", "shop.invalid"),
        ]
        with patch.object(capture, "call_runner", side_effect=AssertionError):
            for target, allowed in cases:
                code, result = self.cli(target, "--allow-host", allowed)
                self.assertEqual((code, result["outcome"]), (2, "refused"))
                self.assertNotIn("private-text", json.dumps(result))
        self.assertFalse(self.home.exists())

    def test_terminal_prompt_is_scoped_and_does_not_print_page_secrets(self):
        target = "https://shop.invalid/private-path?private-value"
        for answer, allowed in (("y\n", True), ("\n", False), ("no\n", False)):
            terminal, prompt = io.StringIO(answer), io.StringIO()
            with patch.object(sys, "stdin", terminal), \
                    patch.object(sys, "stderr", prompt), \
                    patch.object(terminal, "isatty", return_value=True), \
                    patch.object(prompt, "isatty", return_value=True):
                if allowed:
                    host = ui_audit._page_host(target, None, True)
                    self.assertEqual(host, "shop.invalid")
                else:
                    with self.assertRaisesRegex(ValueError, "--allow-host"):
                        ui_audit._page_host(target, None, True)
            self.assertIn("shop.invalid", prompt.getvalue())
            self.assertNotIn("private", prompt.getvalue())

    def test_home_shell_can_use_its_default_state_but_not_a_project_or_link(self):
        root = self.workspace / ".00bot"
        runner = patch.object(capture, "call_runner", return_value=(None, "stub"))
        with patch.object(Path, "home", return_value=self.workspace), \
                patch.dict(os.environ, {"ZEROBOT_HOME": ""}), runner as run:
            self.assertEqual(self.cli("http://localhost")[1]["error"], "stub")
            directory = Path(run.call_args.args[0]["outDir"])
            self.assertTrue(directory.is_relative_to(root))
            (self.workspace / ".git").mkdir()
            self.assertEqual(self.cli("http://localhost")[1]["outcome"], "refused")
            run.assert_called_once()

    def test_baseline_must_belong_to_this_workspace_and_cannot_be_redirected(self):
        run_id = "20250101T000000Z-1234"
        root = self.home / "projects" / state.project_key(self.workspace)
        folder = root / "ui-audits" / run_id
        folder.mkdir(parents=True)
        target = self.workspace / "desktop.png"
        target.write_bytes(b"unrelated file")
        try:
            (folder / "desktop.png").symlink_to(target)
        except OSError:
            self.skipTest("This platform cannot create symlinks")
        (folder / "mobile.png").write_bytes(b"image")
        with patch.object(capture, "call_runner", side_effect=AssertionError):
            code, result = self.cli("http://localhost", "--baseline", run_id)
        self.assertEqual((code, result["outcome"]), (2, "refused"))
        self.assertIn("redirected", result["error"])

    def test_unavailable_browser_and_missing_screenshot_do_not_pass(self):
        with patch.object(capture, "call_runner", return_value=(None, "timed out")):
            code, report = self.cli("http://localhost")
        self.assertEqual((code, report["outcome"]), (2, "blocked"))
        self.assertIn("timed out", cli_ux.render("audit", report))

        def incomplete(spec, cwd, timeout):
            (Path(spec["outDir"]) / "desktop.png").write_bytes(b"image")
            views = [dict(view, total=0) for view in spec["viewports"]]
            return {"viewports": views, "tool": {}}, ""

        with patch.object(capture, "call_runner", side_effect=incomplete):
            code, report = self.cli("http://[::1]:8080")
        self.assertEqual((code, report["outcome"]), (2, "partial"))
        self.assertFalse(report["ok"])
        self.assertIn("Screenshot", report["viewports"][1]["error"])


PAGE = b"""<!doctype html><meta name="viewport" content="width=device-width">
<link rel="icon" href="data:,"><title>Test</title>
<style>body {margin:0} button {width:60px;height:40px}</style>
<button>Go</button>"""
BUGS = b"""<div style="width:700px">private-page-text</div>
<div style="position:fixed;inset:0 auto auto 0;width:90px;height:50px"></div>
<button></button><img src="/missing?private-query" alt="">
<script>
console.error('private-console');
fetch('/unsafe', {method:'POST'}).catch(() => {});
fetch('/redirect').catch(() => {});
fetch('/disconnect').catch(() => {});
fetch('https://outside.invalid/').catch(() => {});
throw new Error('private-exception');
</script>"""


class PageHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.server.writes.append(self.path)
        self.send_error(405)

    def do_GET(self):
        self.server.agents.append(self.headers.get("User-Agent", ""))
        if self.path == "/disconnect":
            self.close_connection = True
            return
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/unsafe")
            self.end_headers()
            return
        if self.path == "/unsafe":
            self.server.writes.append(self.path)
        if self.path.startswith("/missing"):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(self.server.page)


@unittest.skipUnless(capture.preflight(ROOT)["ready"], "Playwright not installed")
class BrowserTests(UiAuditBase):
    def setUp(self):
        super().setUp()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), PageHandler)
        self.server.writes = []
        self.server.agents = []
        self.server.page = PAGE
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/"

    def test_single_viewport_keeps_the_request_boundary_after_opt_in(self):
        self.server.page = PAGE + BUGS
        for name in ("desktop", "mobile"):
            self.server.agents.clear()
            with patch.object(capture, "LOCAL_HOSTS", ()):
                code, result = self.cli(
                    self.url, "--allow-host", "127.0.0.1", "--viewport", name,
                )
            self.assertEqual(code, 0, result)
            self.assertEqual(len(result["viewports"]), 1)
            view = result["viewports"][0]
            self.assertEqual(view["name"], name)
            self.assertEqual("Mobile" in self.server.agents[0], name == "mobile")
            self.assertGreaterEqual(view["blockedRequests"], 3)
            self.assertEqual(self.server.writes, [])
            directory = self.home / result["media"].split("/", 1)[1]
            self.assertEqual(list(directory.glob("*.png")), [directory / f"{name}.png"])

    def test_viewports_errors_privacy_and_policy(self):
        self.server.page = PAGE + BUGS
        code, report = self.cli(self.url + "?private-url", "--fail-on-findings")
        self.assertEqual((code, report["outcome"]), (1, "findings"), report)
        self.assertNotIn("private-", json.dumps(report))
        self.assertNotIn(str(self.workspace), json.dumps(report))
        self.assertEqual(self.server.writes, [])
        self.assertEqual(list(self.workspace.iterdir()), [])
        folder = self.home / report["media"].split("/", 1)[1]
        self.assertEqual(json.loads((folder / "report.json").read_text()), report)
        for view in report["viewports"]:
            image = (folder / view["screenshot"]).read_bytes()
            self.assertEqual(image[:8], b"\x89PNG\r\n\x1a\n")
            size = struct.unpack(">II", image[16:24])
            self.assertEqual(size, (view["width"], view["height"]))
            self.assertGreaterEqual(view["blockedRequests"], 3)
            self.assertGreaterEqual(view["timings"]["loadMs"], 0)
            rules = {finding["rule"] for finding in view["findings"]}
            expected = {
                "page-error", "console-error", "http-error", "request-failed",
                "covered-control", "missing-name",
            }
            if view["name"] == "mobile":
                expected.add("horizontal-overflow")
            self.assertEqual(rules, expected, view)
            self.assertTrue(all(item["suggestion"] for item in view["findings"]))
        rendered = cli_ux.render("audit", report)
        self.assertIn("desktop 1440x900", rendered)
        self.assertIn("mobile 390x844", rendered)

    def test_visual_baseline_compares_each_size_and_keeps_counts_beyond_top(self):
        code, baseline = self.cli(self.url)
        self.assertEqual((code, baseline["outcome"]), (0, "no-findings"), baseline)
        self.server.page = PAGE + b"""<style>
        @media(max-width:500px){body{background:red}}
        </style>"""
        code, report = self.cli(self.url, "--baseline", baseline["runId"])
        self.assertEqual((code, report["outcome"]), (0, "findings"), report)
        desktop, mobile = report["viewports"]
        self.assertEqual(desktop["changedPixels"], 0)
        self.assertGreater(mobile["changedPixels"], 0)
        self.assertEqual(mobile["findings"][0]["rule"], "pixel-change")
        self.server.page = PAGE + BUGS
        code, report = self.cli(self.url, "--top", "1")
        self.assertEqual(code, 0)
        for view in report["viewports"]:
            self.assertEqual(len(view["findings"]), 1)
            self.assertGreater(view["total"], 1)

    def test_refused_navigation_is_not_a_clean_scan(self):
        code, report = self.cli(self.url + "redirect")
        self.assertEqual((code, report["outcome"]), (2, "blocked"), report)
        self.assertEqual(self.server.writes, [])
        self.assertIn("final URL", cli_ux.render("audit", report))
