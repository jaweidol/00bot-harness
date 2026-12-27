"""End-to-end local verification on synthetic projects."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))

import verification


class VerificationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="00bot-recipe-")
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name).resolve()
        self.path = self.project / "checks.json"
        self.env = {**os.environ, "ZEROBOT_HOME": str(self.project / "state")}
        self.step = {"id": "export", "argv": ["node", "sample.js"], "timeoutSec": 5}
        (self.project / "sample.js").write_text(
            "require('fs').writeFileSync('ran', 'yes');process.stdout.write('verified');", encoding="utf-8",
        )

    def cli(self, *args, code=0, payload=None):
        result = subprocess.run(["node", str(ROOT / "bin/00bot.js"), *args, "--json"], cwd=self.project,
                                capture_output=True, text=True, timeout=20, env=self.env,
                                input=json.dumps(payload) if payload is not None else None)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def plan(self, checks, **options):
        self.path.write_text(json.dumps({"schemaVersion": 1, "checks": checks, **options}), encoding="utf-8")
        plan = self.cli("verify", "plan", "--recipe", self.path.name)
        self.assertFalse(plan["executed"])
        self.assertEqual(plan["digest"], hashlib.sha256(self.path.read_bytes()).hexdigest())
        return plan["digest"]

    def run_plan(self, digest, code=0):
        return self.cli("verify", "run", "--recipe", self.path.name, "--approve", digest, code=code)

    def test_bootstrap_reads_only_declarations_and_requires_review(self):
        scripts = {"start": "node sample.js", "test": "node sample.js"}
        (self.project / "package.json").write_text(json.dumps({"scripts": scripts}))
        (self.project / ".env.example").write_text("PORT=not-public\nexport DEMO=hidden\nPORT=hidden\n")
        (self.project / ".env").write_text("REAL_VALUE=not-public")
        draft = self.cli("verify", "bootstrap")
        self.assertEqual(draft["requiredEnv"], ["DEMO", "PORT"])
        self.assertEqual(draft["checks"][0]["argv"], ["pnpm", "test"])
        self.assertEqual(draft["service"]["argv"], ["pnpm", "run", "start"])
        self.assertNotIn("hidden", json.dumps(draft))
        self.assertNotIn("not-public", json.dumps(draft))
        self.assertFalse(self.path.exists())
        with self.assertRaisesRegex(ValueError, "port"):
            verification.validate(self.project, draft)
        digest = self.plan([self.step])
        self.cli("verify", "run", "--recipe", self.path.name, code=2)
        self.path.write_bytes(self.path.read_bytes() + b"\n")
        self.assertEqual(self.run_plan(digest, code=2)["outcome"], "refused")
        self.assertFalse((self.project / "ran").exists())

    def test_refuses_ambiguous_empty_or_unbounded_recipes(self):
        for step in ({"repeat": True}, {"repeat": 21}, {"timeoutSec": 1801}, {"maxDurationMs": 0},
                     {"cwd": "../escape"}, {"argv": ["/bin/echo"]}, {"argv": ["node", "&&", "echo"]},
                     {"requiresService": True}, {"stdoutSha256": "wrong"}, {"unexpected": 1}):
            with self.subTest(step=step), self.assertRaises(ValueError):
                verification.validate(self.project, {"schemaVersion": 1, "checks": [{**self.step, **step}]})
        for checks in ([], [self.step, self.step], [{**self.step, "id": str(index), "repeat": 20} for index in range(6)]):
            with self.assertRaises(ValueError):
                verification.validate(self.project, {"schemaVersion": 1, "checks": checks})
        self.path.write_text('{"schemaVersion":1,"checks":[],"checks":[]}')
        self.cli("verify", "plan", "--recipe", self.path.name, code=2)
        self.cli("verify", "plan", "--recipe", "../checks.json", code=2)
        self.cli("verify", "plan", "--recipe", str(self.path), code=2)

    @unittest.skipUnless(os.name == "posix", "symlink support")
    def test_symlinked_inputs_and_cwd_cannot_escape(self):
        (self.project / "outside").symlink_to(self.project.parent, target_is_directory=True)
        (self.project / "package.json").symlink_to(self.project / "sample.js")
        self.cli("verify", "bootstrap", code=2)
        with self.assertRaises(ValueError):
            verification.validate(self.project, {"schemaVersion": 1, "checks": [{**self.step, "cwd": "outside"}]})
        self.path.symlink_to(self.project / "sample.js")
        self.cli("verify", "plan", "--recipe", self.path.name, code=2)

    def test_checks_bytes_and_duration_on_every_attempt_without_exposing_output(self):
        expected = hashlib.sha256(b"verified").hexdigest()
        digest = self.plan([{**self.step, "repeat": 2, "stdoutSha256": expected, "maxDurationMs": 5000}])
        report = self.run_plan(digest)
        self.assertEqual(report["outcome"], "passed")
        self.assertFalse(report["formalAcceptance"])
        self.assertNotIn("verified", json.dumps(report))
        self.assertEqual([row["stdoutSha256"] for row in report["observations"]], [expected, expected])
        failed = self.run_plan(self.plan([{**self.step, "stdoutSha256": "0" * 64, "maxDurationMs": 1}]), code=1)
        self.assertEqual(failed["observations"][0]["missed"], ["maxDurationMs", "stdoutSha256"])

    def test_repeat_keeps_first_failure_and_feeds_both_audits(self):
        (self.project / "sample.js").write_text(
            "const fs = require('fs');const ready = fs.existsSync('ran');fs.writeFileSync('ran','yes');"
            "process.exit(ready ? 0 : 1);", encoding="utf-8",
        )
        report = self.run_plan(self.plan([{**self.step, "repeat": 3}]), code=1)
        self.assertEqual(report["outcome"], "failed")
        results = self.cli("audit", "flaky", "--observations-stdin", payload=report)
        self.assertEqual(results["checks"][0]["outcome"], "flaky-candidate")
        self.assertEqual(results["checks"][0]["passed"], 2)
        grouped = self.cli("audit", "triage", "--observations-stdin", payload=report)
        self.assertEqual(grouped["groups"][0]["members"], [{"id": "export", "attempt": 1}])

    def test_dependency_timeout_and_empty_tests_are_blocked_without_hiding_independent_checks(self):
        steps = [self.step, {"id": "missing", "argv": ["no-such-command-00bot"]},
                 {"id": "slow", "argv": ["node", "-e", "setTimeout(() => {}, 5000)"], "timeoutSec": 0.1},
                 {"id": "empty", "argv": ["node", "-e", "console.log('Ran 0 tests')"]}]
        report = self.run_plan(self.plan(steps), code=2)
        self.assertEqual(report["byStatus"], {"passed": ["export"], "blocked": ["empty", "missing", "slow"], "failed": []})

    def test_env_and_stop_prevent_execution(self):
        digest = self.plan([self.step], requiredEnv=["RECIPE_SYNTHETIC_REQUIRED"])
        self.env.pop("RECIPE_SYNTHETIC_REQUIRED", None)
        self.assertEqual(self.run_plan(digest, code=2)["missingEnv"], ["RECIPE_SYNTHETIC_REQUIRED"])
        self.env["RECIPE_SYNTHETIC_REQUIRED"] = "synthetic"
        (self.project / ".00bot").mkdir()
        (self.project / ".00bot/STOP").touch()
        self.assertEqual(self.run_plan(digest, code=2)["outcome"], "refused")
        self.assertFalse((self.project / "ran").exists())

    @unittest.skipUnless(os.name == "posix", "managed services require POSIX process groups")
    def test_real_server_accept_and_reject_then_cleanup_even_on_failure(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        (self.project / "serve.js").write_text(
            "require('http').createServer((req, res) => { res.statusCode = req.url === '/' ? 200 : 404; res.end(); })"
            ".listen(Number(process.argv[2]),'127.0.0.1');", encoding="utf-8",
        )
        (self.project / "probe.js").write_text(
            "require('http').get({host:'127.0.0.1',port:process.argv[2],path:process.argv[3]},"
            "res => process.exit(res.statusCode === Number(process.argv[4]) ? 0 : 1));", encoding="utf-8",
        )
        service = {"argv": ["node", "serve.js", str(port)], "port": port, "timeoutSec": 5}
        checks = [{"id": label, "argv": ["node", "probe.js", str(port), route, code], "requiresService": True}
                  for label, route, code in (("happy", "/", "200"), ("reject", "/absent", "404"))]
        self.assertEqual(self.run_plan(self.plan(checks, service=service))["outcome"], "passed")
        self.assertFalse(verification._listening(port))
        checks[1]["argv"][-1] = "200"
        report = self.run_plan(self.plan(checks, service=service), code=1)
        self.assertEqual(report["byStatus"]["failed"], ["reject"])
        self.assertFalse(verification._listening(port))

    def test_occupied_port_blocks_only_dependent_steps(self):
        service = {"argv": ["node", "sample.js"], "port": 8000}
        dependent = {**self.step, "id": "smoke", "requiresService": True}
        with patch.object(verification, "_listening", return_value=True):
            digest = self.plan([dependent, self.step], service=service)
            report, code = verification.execute(self.project, "run", self.path.name, digest)
        self.assertEqual(code, 2)
        self.assertEqual(report["byStatus"]["passed"], ["export"])
        self.assertEqual(report["byStatus"]["blocked"], ["smoke"])
