"""Failure classes, provider cooldowns, runner preflight, plan resume and run statistics."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_runners
import factory_telemetry as telemetry
from test_autopilot import AutopilotTestBase
from test_factory_cli import CHECK, CODEX, GOAL, git

LIMITED = r"""#!/usr/bin/env python3
import os
import sys
from pathlib import Path

args = sys.argv[1:]
mode = os.environ.get("STUB_MODE")
if mode == "limit" and args[:1] == ["exec"]:
    sys.stderr.write("ERROR: You've hit your usage limit. Try again in 2 hours.\n")
    sys.exit(1)
if mode == "signed-out" and args == ["login", "status"]:
    print("Not logged in")
    sys.exit(1)
os.execv(sys.executable, [sys.executable, str(Path(__file__).with_name("codex-real")), *args])
"""


class ClassifyTests(unittest.TestCase):
    def test_runner_turns_are_classified(self):
        cases = [
            ({"exit_code": 124, "timed_out": True, "summary": "Codex timed out."}, "timeout"),
            ({"exit_code": 1, "timed_out": False, "budget_exhausted": True}, "budget"),
            ({"exit_code": 1, "timed_out": False, "summary": "You've hit your usage limit."}, "usage-limit"),
            ({"exit_code": 1, "timed_out": False, "summary": "429 Too Many Requests"}, "usage-limit"),
            ({"exit_code": 1, "timed_out": False, "summary": "Not logged in. Run codex login."}, "auth"),
            ({"exit_code": 1, "timed_out": False, "summary": "panicked at src/main.rs"}, "crash"),
            ({"exit_code": 0, "timed_out": False, "summary": "done"}, None),
        ]
        for turn, expected in cases:
            with self.subTest(turn=turn):
                self.assertEqual(telemetry.classify(turn), expected)

    def test_older_run_reasons_are_classified(self):
        self.assertEqual(telemetry.classify_reason("limit", "builder timed out"), "timeout")
        self.assertEqual(telemetry.classify_reason("limit", "--max-minutes reached"), "timeout")
        self.assertEqual(telemetry.classify_reason("failed", "Model provider usage limit reached"), "usage-limit")
        self.assertEqual(telemetry.classify_reason("failed", "planner exited with code 1"), "crash")
        self.assertEqual(telemetry.classify_reason("refused", "`codex` is not signed in"), "auth")
        self.assertIsNone(telemetry.classify_reason("converged", ""))
        self.assertIsNone(telemetry.classify_reason("planned", ""))

    def test_retry_after_is_parsed_and_bounded(self):
        self.assertEqual(telemetry.retry_after_sec("Try again in 2 hours."), 7200)
        self.assertEqual(telemetry.retry_after_sec("rate limited, retry in 30 seconds"), 60)
        self.assertEqual(telemetry.retry_after_sec("Try again in 90 hours"), telemetry.MAX_COOLDOWN_SEC)
        self.assertEqual(telemetry.retry_after_sec("usage limit"), telemetry.DEFAULT_COOLDOWN_SEC)


class CooldownAndStatsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="00bot-telemetry-"))
        self._home = os.environ.get("ZEROBOT_HOME")
        os.environ["ZEROBOT_HOME"] = str(self.tmp / "home")
        self.workspace = self.tmp / "project"
        self.workspace.mkdir()

    def tearDown(self) -> None:
        if self._home is None:
            os.environ.pop("ZEROBOT_HOME", None)
        else:
            os.environ["ZEROBOT_HOME"] = self._home

    def test_cooldown_applies_to_its_runner_until_it_expires(self):
        self.assertIsNone(telemetry.active_cooldown(self.workspace, "codex"))
        telemetry.set_cooldown(self.workspace, "codex", "usage limit", 600)
        self.assertEqual(telemetry.active_cooldown(self.workspace, "codex")["runner"], "codex")
        self.assertIsNone(telemetry.active_cooldown(self.workspace, "claude"))
        telemetry.set_cooldown(self.workspace, "codex", "usage limit", -1)
        self.assertIsNone(telemetry.active_cooldown(self.workspace, "codex"))
        telemetry.cooldown_path(self.workspace).write_text("{broken", encoding="utf-8")
        self.assertIsNone(telemetry.active_cooldown(self.workspace, "codex"))

    def test_summary_counts_wasted_time_and_stage_durations(self):
        def record(run_id, outcome, seconds, plan_only=False, reason="", calls=()):
            return {
                "workflow": "factory", "runId": run_id, "outcome": outcome, "planOnly": plan_only,
                "startedAt": "2026-12-15T00:00:00Z", "finishedAt": f"2026-12-15T00:{seconds // 60:02d}:{seconds % 60:02d}Z",
                "reason": reason, "calls": list(calls),
            }

        summary = telemetry.summarize([
            record("a", "converged", 120, calls=[
                {"stage": "planner", "durationMs": 30000}, {"stage": "builder", "durationMs": 60000},
            ]),
            record("b", "limit", 900, reason="builder timed out"),
            record("c", "failed", 4, plan_only=True, reason="planner exited with code 1"),
            record("d", "planned", 40, plan_only=True),
            {"workflow": "factory", "runId": "e", "startedAt": "2026-12-15T00:00:00Z"},
        ])
        self.assertEqual((summary["runs"], summary["unfinished"], summary["buildRuns"]), (5, 1, 2))
        self.assertEqual((summary["converged"], summary["convergenceRate"]), (1, 0.5))
        self.assertEqual(summary["medianSecondsToConverge"], 120)
        self.assertEqual((summary["wallSeconds"], summary["wastedSeconds"]), (1064, 904))
        self.assertEqual(summary["failureClasses"], {"timeout": 1, "crash": 1})
        self.assertEqual(summary["stageSeconds"], {"builder": 60.0, "planner": 30.0})
        self.assertIn("Build runs converged: 1 of 2 (50%)", telemetry.format_stats({**summary, "cooldowns": []}))


class PreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="00bot-preflight-"))
        self._path = os.environ["PATH"]
        os.environ["PATH"] = f"{self.tmp}{os.pathsep}{self._path}"

    def tearDown(self) -> None:
        os.environ["PATH"] = self._path

    def stub(self, status_output: str, status_code: int) -> None:
        path = self.tmp / "codex"
        path.write_text(
            "#!/usr/bin/env python3\nimport sys\n"
            "if sys.argv[1:] == ['--version']:\n    print('codex-cli 9.9.9')\n    sys.exit(0)\n"
            f"print({status_output!r})\nsys.exit({status_code})\n",
            encoding="utf-8",
        )
        path.chmod(0o755)

    def test_signed_out_codex_is_refused_before_any_work(self):
        self.stub("Not logged in", 1)
        with self.assertRaisesRegex(agent_runners.RunnerRefused, "not signed in"):
            agent_runners.preflight("codex", 30)

    def test_signed_in_and_unknown_answers_proceed(self):
        self.stub("Logged in using ChatGPT", 0)
        self.assertEqual(agent_runners.preflight("codex", 30), {"version": "codex-cli 9.9.9", "auth": "ok"})
        self.stub("error: unrecognized subcommand", 2)
        self.assertEqual(agent_runners.preflight("codex", 30)["auth"], "unknown")

    def test_missing_binary_is_refused(self):
        os.environ["PATH"] = str(self.tmp / "empty")
        with self.assertRaisesRegex(agent_runners.RunnerRefused, "not on PATH"):
            agent_runners.preflight("codex", 30)


class FactoryTelemetryCliTests(AutopilotTestBase):
    def setUp(self) -> None:
        super().setUp()
        (self.bin / "codex-real").write_text(CODEX, encoding="utf-8")
        stub = self.bin / "codex"
        stub.write_text(LIMITED, encoding="utf-8")
        stub.chmod(0o755)
        (self.repo / "test.js").write_text(CHECK, encoding="utf-8")
        git(self.repo, "add", "test.js")
        git(self.repo, "commit", "--quiet", "-m", "Specify checkout behavior")

    def cli(self, *args, code=0, json_output=True):
        import subprocess

        process = subprocess.run(
            ["node", str(ROOT / "bin" / "00bot.js"), *args, *(["--json"] if json_output else [])],
            cwd=self.tmp, capture_output=True, text=True, timeout=45,
        )
        self.assertEqual(process.returncode, code, process.stdout + process.stderr)
        return json.loads(process.stdout) if json_output else process.stdout

    def factory(self, *args, goal=GOAL, code=0):
        return self.cli(
            "factory", "--goal", goal, "--verify", "node --test test.js", "--model", "test", "--jobs", "2",
            "--max-iterations", "1", "--workspace", str(self.repo), "--runner", "codex", *args, code=code,
        )

    def test_every_call_records_its_duration_and_stats_report_it(self):
        result = self.factory()
        self.assertEqual(result["outcome"], "converged")
        record = self.record(result)
        self.assertTrue(record["calls"])
        self.assertTrue(all(isinstance(call["durationMs"], int) for call in record["calls"]))
        self.assertEqual(set(record["durationMsByStage"]), {"planner", "builder", "reviewer"})
        self.assertEqual(record["runnerAuth"], "ok")
        stats = self.cli("stats", "--workspace", str(self.repo))
        self.assertEqual((stats["buildRuns"], stats["converged"], stats["runsWithStageTiming"]), (1, 1, 1))
        self.assertIn("Build runs converged: 1 of 1", self.cli("stats", "--workspace", str(self.repo), json_output=False))

    def test_usage_limit_pauses_the_project_and_the_next_run_refuses_without_calling_the_runner(self):
        os.environ["STUB_MODE"] = "limit"
        failed = self.factory(code=1)
        self.assertEqual((failed["outcome"], failed["failureClass"]), ("failed", "usage-limit"))
        self.assertEqual(self.record(failed)["calls"][0]["failureClass"], "usage-limit")
        self.assertIn("until", failed["cooldown"])
        os.environ["STUB_MODE"] = "fix"
        calls = len(self.stub_calls())
        refused = self.factory(code=2)
        self.assertEqual((refused["outcome"], refused["failureClass"]), ("refused", "usage-limit"))
        self.assertIn("paused until", refused["reason"])
        self.assertEqual(len(self.stub_calls()), calls)

    def test_signed_out_runner_refuses_before_planning(self):
        os.environ["STUB_MODE"] = "signed-out"
        result = self.factory(code=2)
        self.assertEqual((result["outcome"], result["failureClass"]), ("refused", "auth"))
        self.assertEqual(self.stub_calls(), [])

    def test_resume_reuses_the_saved_plan_and_skips_the_planner(self):
        planned = self.factory("--plan-only")
        self.assertEqual(planned["outcome"], "planned")
        self.assertEqual([call["stage"] for call in self.stub_calls()], ["planner"])
        resumed = self.factory("--resume", planned["runId"])
        self.assertEqual((resumed["outcome"], resumed["resumedFrom"]), ("converged", planned["runId"]))
        stages = [call["stage"] for call in self.stub_calls()]
        self.assertEqual(stages.count("planner"), 1)
        self.assertIn("reviewer", stages)
        other = self.factory("--resume", planned["runId"], goal="A different goal", code=2)
        self.assertEqual(other["outcome"], "refused")
        self.assertIn("different goal", other["reason"])


if __name__ == "__main__":
    unittest.main()
