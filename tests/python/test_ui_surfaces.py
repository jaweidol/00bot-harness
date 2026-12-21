"""Screen capture contracts with synthetic projects and no real devices."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from test_image_audit import png
from test_ui_audit import ROOT, UiAuditBase

import capture
import cli_ux
import harness
import ui_surfaces


class ScreenBase(UiAuditBase):
    def setUp(self):
        super().setUp()
        self.config = self.workspace / "project.config.json"
        self.config.write_text('{"compileType":"miniprogram"}', encoding="utf-8")

    def mini(self, *options):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = harness.main([
                "audit", "ui", "--project", str(self.workspace), *options, "--json",
            ])
        return code, json.loads(output.getvalue())


class ScreenTests(ScreenBase):
    def test_requires_exact_target_before_touching_any_tool(self):
        cases = [
            ("--source", "android"),
            ("--source", "android", "--device=-bad=id"),
            ("--source", "ios-simulator", "--device", "booted"),
            ("--source", "desktop", "--window-id", "0"),
            ("--source", "desktop", "--window-id", "12;invalid"),
            ("--source", "file", "--device", "private-id", "--target", "x.png"),
            ("--source", "file", "--target", "../outside.png"),
            ("--source", "file", "--target", str(self.workspace / "input.png")),
            ("--allow-host", "shop.invalid"), ("--app", "ios"),
            ("--viewport", "mobile"), ("--package", "demo.invalid"),
            ("http://localhost/",), ("--baseline", "../invalid"),
        ]
        with patch.object(ui_surfaces, "_capture", side_effect=AssertionError), \
                patch.object(capture, "call_runner", side_effect=AssertionError):
            for options in cases:
                with self.subTest(options=options):
                    code, result = self.mini(*options)
                    self.assertEqual((code, result["outcome"]), (2, "refused"))
                    self.assertNotIn("private-id", json.dumps(result))

    def test_invalid_configs_and_external_source_links_are_rejected(self):
        with patch.object(ui_surfaces, "_capture", side_effect=AssertionError):
            for text in ("{", "[]", '{"miniprogramRoot":"../"}',
                         '{"miniprogramRoot":"C:/outside"}', '{"compileType":"game"}'):
                self.config.write_text(text, encoding="utf-8")
                self.assertEqual(self.mini()[1]["outcome"], "refused")
            try:
                (self.workspace / "elsewhere").symlink_to(self.workspace.parent, True)
            except OSError:
                self.skipTest("symlinks unavailable")
            self.config.write_text('{"miniprogramRoot":"elsewhere"}', encoding="utf-8")
            self.assertEqual(self.mini()[1]["outcome"], "refused")
        self.assertFalse(self.home.exists())

    def test_devtools_and_simulator_only_request_a_project_screenshot(self):
        for options in ((), ("--source", "simulator")):
            with patch.object(subprocess, "run", side_effect=FileNotFoundError) as run:
                code, result = self.mini(*options)
            self.assertEqual((code, result["outcome"]), (2, "blocked"))
            self.assertIn("wechatide", result["error"])
            call = run.call_args
            self.assertEqual(call.args[0][:-1], [
                "wechatide", "-c", "00bot", "simulator_screenshot",
                "--project", str(self.workspace), "--path",
            ])
            self.assertTrue(Path(call.args[0][-1]).is_relative_to(self.home))
            self.assertFalse(call.kwargs["shell"])
            self.assertGreater(call.kwargs["timeout"], 0)

    def test_desktop_uses_only_a_selected_window(self):
        with patch.object(sys, "platform", "darwin"), \
                patch.object(ui_surfaces, "_run") as run:
            code, result = self.mini("--source", "desktop", "--window-id", "1234")
        self.assertEqual((code, result["outcome"]), (2, "blocked"))
        self.assertIn("-l1234", run.call_args.args[0])
        self.assertNotIn("1234", json.dumps(result))

    def test_android_never_captures_a_chat_or_a_different_package(self):
        with patch.object(ui_surfaces, "_run") as run:
            run.return_value = b"mCurrentFocus=Window{abc u0 com.tencent.mm/.ChatUI}"
            code, result = self.mini("--source", "android", "--device", "demo-1")
            self.assertEqual((code, result["outcome"]), (2, "blocked"))
            code, result = self.cli("--app", "android", "--device", "demo-1",
                                    "--package", "invalid.example")
            self.assertEqual((code, result["outcome"]), (2, "blocked"))
            self.assertEqual(run.call_count, 2)
            for call in run.call_args_list:
                self.assertIn("dumpsys", call.args[0])

    def test_android_rechecks_focus_and_discards_changed_screen(self):
        first = b"mCurrentFocus=Window{abc u0 com.tencent.mm/.AppBrandUI}"
        last = b"mCurrentFocus=Window{abc u0 com.tencent.mm/.ChatUI}"
        with patch.object(ui_surfaces, "_run", side_effect=[first, b"", last]) as run:
            code, report = self.mini("--source", "android", "--device", "demo-1")
        self.assertEqual((code, report["outcome"]), (2, "blocked"))
        self.assertEqual(run.call_args_list[1].args[0], [
            "adb", "-s", "demo-1", "exec-out", "screencap", "-p",
        ])
        self.assertFalse(list(self.home.rglob("*.png")))

    def test_ios_device_and_simulator_use_explicit_targets_without_logging_ids(self):
        cases = {
            "ios": ["idevicescreenshot", "-u", "private-id"],
            "ios-simulator": ["xcrun", "simctl", "io", "private-id", "screenshot",
                              "--type=png"],
        }
        for platform, prefix in cases.items():
            with patch.object(subprocess, "run", side_effect=FileNotFoundError) as run:
                code, result = self.cli("--app", platform, "--device", "private-id")
            self.assertEqual((code, result["outcome"]), (2, "blocked"))
            self.assertEqual(run.call_args.args[0][:-1], prefix)
            self.assertNotIn("private-id", json.dumps(result))

    def test_app_does_not_require_a_mini_project_or_run_device_input_as_code(self):
        self.config.unlink()
        cases = [
            ("--app", "android", "--source", "ios", "--device", "demo-1"),
            ("--app", "ios", "--device", "bad;serial"),
            ("--app", "ios", "--device", "demo-1", "--package", "invalid.app"),
            ("--device", "demo-1"), ("--source", "desktop"),
        ]
        with patch.object(ui_surfaces, "_run", side_effect=AssertionError):
            for options in cases:
                self.assertEqual(self.cli(*options)[1]["outcome"], "refused")
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired(
                ["private-text"], 1)):
            code, result = self.cli("--app", "ios", "--device", "demo-1")
        self.assertEqual((code, result["outcome"]), (2, "blocked"))
        self.assertIn("timed out", result["error"])
        self.assertNotIn("private-text", json.dumps(result))


@skipUnless(capture.preflight(ROOT)["ready"], "Playwright not installed")
class PixelTests(ScreenBase):
    def test_nonuniform_android_mini_screen_still_needs_review(self):
        focus = b"mCurrentFocus=Window{abc u0 com.tencent.mm/.AppBrandUI00}"
        image = ROOT / "docs" / "assets" / "factgate-avatar.png"

        def capture_screen(argv, cwd, timeout, hint, *, stdout):
            if "dumpsys" in argv:
                return focus
            self.assertEqual(argv[-3:], ["exec-out", "screencap", "-p"])
            stdout.write(image.read_bytes())

        with patch.object(ui_surfaces, "_run", side_effect=capture_screen):
            code, report = self.mini("--source", "android", "--device", "demo-1")
        self.assertEqual((code, report["outcome"]), (0, "needs-review"), report)
        self.assertEqual(report["platform"], "mini-program")
        self.assertEqual(report["source"], "android")
        self.assertNotIn("demo-1", json.dumps(report))

    def test_imported_screens_are_scoped_and_have_real_pixel_diffs(self):
        original = self.workspace / "example.png"
        original.write_bytes(png(0))
        options = ("--source", "file", "--target", original.name)
        code, first = self.mini(*options)
        self.assertEqual((code, first["outcome"]), (0, "findings"), first)
        view = first["viewports"][0]
        self.assertEqual(view["findings"][0]["rule"], "uniform-screen")
        self.assertNotIn("blockedRequests", view)
        self.assertIn("no DOM", cli_ux.render("audit", first))
        original.write_bytes(png(125))
        compare = (*options, "--baseline", first["runId"], "--fail-on-findings")
        code, report = self.mini(*compare, "--top", "1")
        self.assertEqual((code, report["total"]), (1, 2), report)
        self.assertEqual(report["viewports"][0]["changedPixels"], 6)
        self.assertEqual(len(report["viewports"][0]["findings"]), 1)
        self.assertEqual(self.cli("--app", "ios", *compare)[1]["outcome"], "refused")
        code, app = self.cli("--app", "android", *options)
        self.assertEqual((code, app["platform"]), (0, "android"))

    def test_mock_device_frame_goes_through_the_real_decoder(self):
        def screenshot(argv, cwd, timeout, hint):
            Path(argv[-1]).write_bytes(png(255))

        with patch.object(ui_surfaces, "_run", side_effect=screenshot):
            code, report = self.cli("--app", "ios", "--device", "private-device")
        self.assertEqual(code, 0, report)
        self.assertEqual(report["platform"], "ios")
        self.assertNotIn("private-device", json.dumps(report))
        self.assertNotIn(str(self.workspace), json.dumps(report))
        folder = Path(os.path.expandvars(report["media"]))
        self.assertEqual(json.loads((folder / "report.json").read_text()), report)
        self.assertEqual((folder / "app-ios.png").read_bytes(), png(255))
