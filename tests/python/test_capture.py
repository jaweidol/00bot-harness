"""Capture: plans, host boundary, digest-only records, media checks and fix verdicts."""

from __future__ import annotations

import contextlib
import functools
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))

import capture
import harness

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
WEBM = b"\x1a\x45\xdf\xa3" + b"1" * 32


DIST = Path(__file__).resolve().parents[2] / "dist" / "index.js"


def schema_errors(name: str, value: dict) -> list:
    """Validate with the published FactGate validator, keeping Python and schemas/
    aligned."""
    script = (
        "import(process.argv[1]).then(({ validateSchema }) => {"
        " let input = '';"
        " process.stdin.on('data', c => input += c);"
        " process.stdin.on('end', () => console.log(JSON.stringify("
        "validateSchema(process.argv[2], JSON.parse(input)))));"
        " });"
    )
    done = subprocess.run(
        ["node", "-e", script, DIST.as_uri(), name],
        input=json.dumps(value),
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return json.loads(done.stdout)


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True
    ).stdout.strip()


def plan(**overrides) -> dict:
    value = {
        "schemaVersion": 1,
        "id": "login-error",
        "baseUrl": "http://127.0.0.1:3000",
        "steps": [
            {"id": "open", "action": "goto", "url": "/login"},
            {
                "id": "email",
                "action": "fill",
                "selector": "#email",
                "value": "user@example.invalid",
            },
            {
                "id": "message",
                "action": "expectText",
                "selector": ".error",
                "text": "Invalid password",
            },
        ],
    }
    value.update(overrides)
    return value


class CaptureTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="00bot-capture-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = self.tmp / "shop"
        self.repo.mkdir()
        git(self.repo, "init", "--quiet", "-b", "main")
        git(self.repo, "config", "user.name", "Test User")
        git(self.repo, "config", "user.email", "test@example.invalid")
        env = patch.dict(os.environ, {"ZEROBOT_HOME": str(self.tmp / "home")})
        env.start()
        self.addCleanup(env.stop)

    def write_plan(self, value=None, name="login.json") -> str:
        path = self.repo / ".00bot" / "capture" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(value if value is not None else plan()), encoding="utf-8"
        )
        return f".00bot/capture/{name}"

    def commit(self, message="change") -> str:
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "--quiet", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def cli(self, *args) -> tuple:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = harness.main(
                ["capture", *args, "--workspace", str(self.repo), "--json"]
            )
        text = out.getvalue().strip()
        return code, json.loads(text) if text else None


def fake_runner(fail_at=None, ready=True, video=True, blocked_requests=0, calls=None):
    """Stand in for the Node browser driver: write media files and report steps."""

    def call(spec, cwd, timeout):
        if calls is not None:
            calls.append(spec["mode"])
        if spec["mode"] == "preflight":
            return (
                {
                    "ready": ready,
                    "reasons": [] if ready else ["The browser does not launch"],
                    "playwright": "1.62.1",
                    "browser": "chromium 1",
                },
                "",
            )
        out = Path(spec["outDir"])
        steps, failed = [], False
        for index, step in enumerate(spec["steps"]):
            if failed:
                steps.append(
                    {"id": step["id"], "action": step["action"], "status": "not-run"}
                )
                continue
            name = f"step-{index + 1:02d}-{step['id']}.png"
            (out / name).write_bytes(PNG + step["id"].encode())
            status = "fail" if step["id"] == fail_at else "pass"
            entry = {
                "id": step["id"],
                "action": step["action"],
                "status": status,
                "durationMs": 5,
                "screenshot": name,
            }
            if status == "fail":
                entry["error"] = f"Expected text was not found in .error ({out})"
                failed = True
            steps.append(entry)
        result = {
            "blocked": False,
            "playwright": "1.62.1",
            "browser": "chromium 1",
            "steps": steps,
            "blockedRequests": blocked_requests,
        }
        if video:
            (out / "video.webm").write_bytes(WEBM)
            result["video"] = "video.webm"
        return result, ""

    return call


class CapturePlanTests(CaptureTestBase):
    def test_valid_plan_gets_defaults_and_a_stable_digest(self) -> None:
        ref = self.write_plan()
        loaded, relative, digest = capture.load_plan(self.repo, ref)
        self.assertEqual(relative, ".00bot/capture/login.json")
        self.assertEqual(
            (loaded["viewport"], loaded["stepTimeoutMs"], loaded["video"]),
            ({"width": 1280, "height": 720}, 10_000, True),
        )
        reordered = {key: plan()[key] for key in reversed(list(plan()))}
        self.write_plan(reordered)
        self.assertEqual(capture.load_plan(self.repo, ref)[2], digest)
        self.write_plan(plan(stepTimeoutMs=20_000))
        self.assertNotEqual(capture.load_plan(self.repo, ref)[2], digest)

    def test_invalid_plans_name_the_file_and_field(self) -> None:
        cases = [
            (
                plan(steps=[{"id": "a", "action": "eval", "script": "x"}]),
                "steps[0].action",
            ),
            (plan(steps=[{"id": "a", "action": "click"}]), "steps[0].selector"),
            (
                plan(
                    steps=[{"id": "a", "action": "goto", "url": "/", "selector": "b"}]
                ),
                "steps[0].selector: not used",
            ),
            (
                plan(
                    steps=[
                        {"id": "a", "action": "goto", "url": "/"},
                        {"id": "a", "action": "goto", "url": "/"},
                    ]
                ),
                "steps[1].id: duplicate",
            ),
            (plan(steps=[]), ".steps"),
            (plan(id="Login Error"), ".id"),
            (plan(baseUrl="file:///etc/passwd"), ".baseUrl"),
            (plan(viewport={"width": 10, "height": 720}), "viewport.width"),
            (plan(stepTimeoutMs=True), "stepTimeoutMs"),
            (plan(command=["rm"]), ".command: unknown field"),
        ]
        for value, field in cases:
            with self.subTest(field=field):
                ref = self.write_plan(value)
                with self.assertRaisesRegex(
                    capture.CaptureRefused,
                    r"\.00bot/capture/login\.json.*"
                    + field.replace("[", r"\[").replace("]", r"\]"),
                ):
                    capture.load_plan(self.repo, ref)
        (self.repo / "outside.json").write_text("{}", encoding="utf-8")
        for ref in ("../outside.json", "/etc/hosts", ".00bot/capture/missing.json"):
            with self.subTest(ref=ref), self.assertRaises(capture.CaptureRefused):
                capture.load_plan(self.repo, ref)
        (self.repo / ".00bot" / "capture" / "bad.json").write_text(
            "{", encoding="utf-8"
        )
        with self.assertRaisesRegex(capture.CaptureRefused, "invalid JSON"):
            capture.load_plan(self.repo, ".00bot/capture/bad.json")

    def test_host_boundary(self) -> None:
        for url in (
            "http://localhost:3000/",
            "http://127.0.0.1/",
            "http://[::1]:8080/",
            "https://shop.localhost/",
            "https://shop.test/a",
            "data:text/plain,x",
            "about:blank",
        ):
            self.assertTrue(capture.host_allowed(url, []), url)
        for url in (
            "https://example.com/",
            "http://10.0.0.5/",
            "file:///etc/passwd",
            "https://shop.test.example.com/",
        ):
            self.assertFalse(capture.host_allowed(url, []), url)
        self.assertTrue(
            capture.host_allowed(
                "https://staging.example.com/", ["staging.example.com"]
            )
        )

        external = plan(baseUrl="https://example.com")
        with self.assertRaisesRegex(
            capture.CaptureRefused, "outside the capture boundary"
        ):
            capture.check_hosts(capture.validate_plan(external, "p"), [])
        capture.check_hosts(
            capture.validate_plan(external, "p"),
            capture.normalize_hosts(["Example.com"]),
        )
        escape = plan(
            steps=[{"id": "away", "action": "goto", "url": "https://example.com/"}]
        )
        with self.assertRaisesRegex(
            capture.CaptureRefused, "step away navigates outside"
        ):
            capture.check_hosts(capture.validate_plan(escape, "p"), [])
        for bad in ("https://x.test", "x.test/path", ""):
            with self.assertRaises(capture.CaptureRefused):
                capture.normalize_hosts([bad])

        ref = self.write_plan(external)
        code, result = self.cli("run", "--plan", ref)
        self.assertEqual((code, result["outcome"]), (2, "refused"))
        self.assertFalse(
            (self.tmp / "home" / "projects").exists()
            and any((self.tmp / "home" / "projects").rglob("*.png"))
        )


class CaptureRunTests(CaptureTestBase):
    def run_cli(self, runner, *args):
        with patch.object(capture, "_call_runner", side_effect=runner):
            return self.cli("run", *args)

    def test_pass_writes_a_digest_only_record_without_host_paths(self) -> None:
        ref = self.write_plan()
        commit = self.commit()
        code, result = self.run_cli(
            fake_runner(), "--plan", ref, "--phase", "candidate"
        )
        self.assertEqual(
            (code, result["outcome"], result["failedStep"]), (0, "pass", None)
        )
        self.assertTrue(result["recordPath"].startswith(".00bot/captures/login-error/"))
        record_text = (self.repo / result["recordPath"]).read_text(encoding="utf-8")
        record = json.loads(record_text)
        self.assertEqual(record["revision"], {"commit": commit, "dirty": False})
        self.assertEqual(record["phase"], "candidate")
        self.assertEqual([step["status"] for step in record["steps"]], ["pass"] * 3)
        self.assertEqual(
            set(record["steps"][0]["screenshot"]), {"file", "sha256", "bytes"}
        )
        self.assertEqual(record["video"]["bytes"], len(WEBM))
        self.assertTrue(record["media"].startswith("$ZEROBOT_HOME/projects/shop-"))
        for host_path in {str(self.tmp), os.path.realpath(self.tmp), str(Path.home())}:
            self.assertNotIn(host_path, record_text)
        self.assertEqual(
            capture.revision(self.repo)["dirty"],
            False,
            "a written record must not dirty the next run",
        )

        (self.repo / "factgate.config.json").write_text("{}", encoding="utf-8")
        self.commit("adopt factgate")
        _, second = self.run_cli(fake_runner(), "--plan", ref)
        self.assertTrue(
            second["recordPath"].startswith(".factgate/captures/login-error/")
        )

    def test_failed_step_stops_and_reports_not_run_steps(self) -> None:
        ref = self.write_plan()
        self.commit()
        code, result = self.run_cli(
            fake_runner(fail_at="email", blocked_requests=2),
            "--plan",
            ref,
            "--phase",
            "baseline",
        )
        self.assertEqual(
            (code, result["outcome"], result["failedStep"]), (1, "fail", "email")
        )
        self.assertEqual(
            [step["status"] for step in result["steps"]], ["pass", "fail", "not-run"]
        )
        self.assertIn("screenshot", result["steps"][1])
        self.assertNotIn("screenshot", result["steps"][2])
        self.assertIn("<path>", result["steps"][1]["error"])
        self.assertEqual(result["blockedRequests"], 2)

    def test_blocked_preflight_records_reasons_and_never_runs_the_browser(self) -> None:
        ref = self.write_plan()
        calls = []
        code, result = self.run_cli(
            fake_runner(ready=False, calls=calls), "--plan", ref
        )
        self.assertEqual((code, result["outcome"]), (2, "blocked"))
        self.assertEqual(result["reasons"], ["The browser does not launch"])
        self.assertEqual(calls, ["preflight"])
        self.assertEqual(result["revision"], {"commit": None, "dirty": None})
        self.assertTrue((self.repo / result["recordPath"]).is_file())

    def test_missing_video_and_screenshot_are_reported(self) -> None:
        ref = self.write_plan()

        def runner(spec, cwd, timeout):
            result, problem = fake_runner(video=False)(spec, cwd, timeout)
            if spec["mode"] == "capture":
                result["steps"][0]["screenshot"] = "../escape.png"
            return result, problem

        _, result = self.run_cli(runner, "--plan", ref)
        self.assertEqual(result["reasons"], ["video was requested but not produced"])
        self.assertTrue(result["steps"][0]["screenshotMissing"])
        self.assertNotIn("video", result)

    @unittest.skipUnless(DIST.is_file(), "dist/ is not built; run pnpm build")
    def test_plans_and_every_record_outcome_match_the_public_schemas(self) -> None:
        ref = self.write_plan()
        self.assertEqual(schema_errors("capture-plan", plan()), [])
        self.assertEqual(
            schema_errors("capture-plan", json.loads((self.repo / ref).read_text())), []
        )
        records = [self.run_cli(fake_runner(), "--plan", ref)[1]]
        self.commit()
        records.append(
            self.run_cli(
                fake_runner(fail_at="email"), "--plan", ref, "--phase", "baseline"
            )[1]
        )
        records.append(self.run_cli(fake_runner(ready=False), "--plan", ref)[1])
        self.assertEqual(
            [record["outcome"] for record in records], ["pass", "fail", "blocked"]
        )
        for record in records:
            stored = json.loads(
                (self.repo / record["recordPath"]).read_text(encoding="utf-8")
            )
            self.assertEqual(schema_errors("capture-record", stored), [], stored)

    def test_runner_process_has_no_shell_and_a_bounded_timeout(self) -> None:
        sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]
        with patch.object(capture, "_runner_argv", return_value=sleeper):
            result, problem = capture._call_runner({"mode": "capture"}, self.repo, 0.5)
        self.assertIsNone(result)
        self.assertIn("timed out", problem)
        echo = [
            sys.executable,
            "-c",
            "import sys, json; spec = json.load(sys.stdin); "
            "print(json.dumps({'ready': True, 'reasons': [], 'echo': spec['mode']}))",
        ]
        with patch.object(capture, "_runner_argv", return_value=echo):
            result, problem = capture._call_runner(
                {"mode": "preflight; rm -rf /"}, self.repo, 10
            )
        self.assertEqual((result["echo"], problem), ("preflight; rm -rf /", ""))
        with patch.object(
            capture, "_runner_argv", side_effect=FileNotFoundError("node")
        ):
            self.assertFalse(capture.preflight(self.repo)["ready"])


class CaptureEvidenceTests(CaptureTestBase):
    def capture(self, fail_at=None, phase="check", runner=None) -> dict:
        with patch.object(
            capture, "_call_runner", side_effect=runner or fake_runner(fail_at=fail_at)
        ):
            return capture.run_capture(self.repo, ".00bot/capture/login.json", phase)

    def test_verify_detects_changed_and_missing_media(self) -> None:
        self.write_plan()
        record = self.capture()
        code, report = self.cli("verify", record["recordPath"])
        self.assertEqual((code, report["media"]), (0, "verified"))
        media = capture.media_dir(self.repo, record["runId"])
        (media / record["steps"][0]["screenshot"]["file"]).write_bytes(PNG + b"edited")
        code, report = self.cli("verify", record["recordPath"])
        self.assertEqual((code, report["media"]), (1, "changed"))
        shutil.rmtree(media)
        self.assertEqual(
            self.cli("verify", record["recordPath"])[1]["media"], "missing"
        )
        with self.assertRaises(capture.CaptureRefused):
            capture.read_record(self.repo, ".00bot/capture/login.json")

    def test_compare_qualifies_only_a_clean_reproduced_fix(self) -> None:
        self.write_plan()
        (self.repo / "page.html").write_text("bug", encoding="utf-8")
        self.commit("bug")
        baseline = self.capture(fail_at="message", phase="baseline")
        (self.repo / "page.html").write_text("fix", encoding="utf-8")
        self.commit("fix")
        candidate = self.capture(phase="candidate")
        code, verdict = self.cli(
            "compare",
            "--baseline",
            baseline["recordPath"],
            "--candidate",
            candidate["recordPath"],
        )
        self.assertEqual(
            (code, verdict["verdict"], verdict["reasons"]),
            (0, "reproduced-and-fixed", []),
        )
        self.assertEqual(verdict["baseline"]["failedStep"], "message")
        self.assertEqual(
            verdict["media"], {"baseline": "verified", "candidate": "verified"}
        )

        def reasons(base, cand):
            return capture.compare(self.repo, base["recordPath"], cand["recordPath"])[
                "reasons"
            ]

        self.assertEqual(
            reasons(candidate, candidate), ["baseline-did-not-fail", "same-revision"]
        )
        self.assertIn("candidate-did-not-pass", reasons(baseline, baseline))
        (self.repo / "page.html").write_text("uncommitted", encoding="utf-8")
        dirty = self.capture(phase="candidate")
        self.assertEqual(reasons(baseline, dirty), ["dirty-revision"])
        (self.repo / "page.html").write_text("fix", encoding="utf-8")
        self.write_plan(plan(stepTimeoutMs=20_000))
        self.commit("slower plan")
        self.assertEqual(
            reasons(baseline, self.capture(phase="candidate")), ["plan-changed"]
        )
        blocked = self.capture(runner=fake_runner(ready=False))
        self.assertEqual(reasons(baseline, blocked)[:2], ["plan-changed", "blocked"])
        media = capture.media_dir(self.repo, candidate["runId"])
        (media / "video.webm").write_bytes(WEBM + b"edited")
        self.assertEqual(reasons(baseline, candidate), ["media-changed"])
        shutil.rmtree(media)
        missing = capture.compare(
            self.repo, baseline["recordPath"], candidate["recordPath"]
        )
        self.assertEqual(
            (missing["verdict"], missing["media"]["candidate"]),
            ("reproduced-and-fixed", "missing"),
        )


BUGGY_PAGE = """<!doctype html><html><body>
<form><input id="email"><button id="go" type="button">Sign in</button></form>
<p class="error"></p>
<img src="http://tracker.example.invalid/pixel.png" alt="">
<script>
document.getElementById("go").addEventListener("click", () => {
  const value = document.getElementById("email").value;
  document.querySelector(".error").textContent =
    value.includes("+") ? "Unknown error" : "Invalid password";
});
</script></body></html>
"""
FIXED_PAGE = BUGGY_PAGE.replace(
    'value.includes("+") ? "Unknown error" : "Invalid password"', '"Invalid password"'
)


def login_plan(port: int) -> dict:
    """Type an address with a plus sign and expect the right error message."""
    email = {"selector": "#email", "value": "user+tag@example.invalid"}
    message = {"selector": ".error", "text": "Invalid password"}
    return plan(
        baseUrl=f"http://127.0.0.1:{port}",
        viewport={"width": 640, "height": 400},
        stepTimeoutMs=5000,
        steps=[
            {"id": "open", "action": "goto", "url": "/login.html"},
            {"id": "email", "action": "fill", **email},
            {"id": "submit", "action": "click", "selector": "#go"},
            {"id": "message", "action": "expectText", **message},
        ],
    )


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


@unittest.skipUnless(
    capture.preflight(Path(__file__).resolve().parents[2])["ready"],
    "capture preflight is not ready here (Playwright or its browser is missing)",
)
class CaptureEndToEndTests(CaptureTestBase):
    """Real browser, real local page: the bug reproduces at one commit and is
    fixed at the next."""

    def serve(self, site: Path) -> int:
        """Serve `site` on a free local port for this test; return the port."""
        handler = functools.partial(_QuietHandler, directory=str(site))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def assert_media(self, record: dict) -> None:
        """Every step has a real PNG and the run has a real WebM video, unchanged."""
        verified = self.cli("verify", record["recordPath"])[1]
        self.assertEqual(verified["media"], "verified")
        media = capture.media_dir(self.repo, record["runId"])
        steps = record["steps"]
        shots = [step["screenshot"]["file"] for step in steps if "screenshot" in step]
        self.assertEqual(len(shots), 4)
        for name in shots:
            self.assertEqual((media / name).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        video = media / record["video"]["file"]
        self.assertEqual(video.read_bytes()[:4], b"\x1a\x45\xdf\xa3")
        self.assertGreater(record["video"]["bytes"], 1000)

    def test_real_baseline_fails_candidate_passes_and_compare_qualifies(self) -> None:
        site = self.repo / "site"
        site.mkdir()
        (site / "login.html").write_text(BUGGY_PAGE, encoding="utf-8")
        self.write_plan(login_plan(self.serve(site)))
        bug_commit = self.commit("login page with plus-sign bug")
        code, baseline = self.cli(
            "run", "--plan", ".00bot/capture/login.json", "--phase", "baseline"
        )
        self.assertEqual(
            (code, baseline["outcome"], baseline["failedStep"]),
            (1, "fail", "message"),
            baseline,
        )
        self.assertGreaterEqual(
            baseline["blockedRequests"], 1, "the external pixel must be blocked"
        )

        (site / "login.html").write_text(FIXED_PAGE, encoding="utf-8")
        fix_commit = self.commit("accept plus signs")
        code, candidate = self.cli(
            "run", "--plan", ".00bot/capture/login.json", "--phase", "candidate"
        )
        self.assertEqual((code, candidate["outcome"]), (0, "pass"), candidate)

        code, verdict = self.cli(
            "compare",
            "--baseline",
            baseline["recordPath"],
            "--candidate",
            candidate["recordPath"],
        )
        self.assertEqual(
            (code, verdict["verdict"]), (0, "reproduced-and-fixed"), verdict
        )
        self.assertEqual(
            (verdict["baseline"]["commit"], verdict["candidate"]["commit"]),
            (bug_commit, fix_commit),
        )
        for record in (baseline, candidate):
            self.assert_media(record)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), fix_commit)
        if DIST.is_file():
            for record in (baseline, candidate):
                stored = json.loads(
                    (self.repo / record["recordPath"]).read_text(encoding="utf-8")
                )
                self.assertEqual(schema_errors("capture-record", stored), [], stored)


if __name__ == "__main__":
    unittest.main(verbosity=2)
