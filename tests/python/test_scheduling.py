"""Offline checks for fleet cron windows and printable tick schedules."""

from __future__ import annotations

import datetime as dt
import json
import os
import plistlib
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import autopilot_state as state
import harness
import runtime_paths
import scheduling
from runtime_fixture import IsolatedFleetTestCase


class CronTests(unittest.TestCase):
    def test_latest_scheduled_minute(self) -> None:
        now = dt.datetime(2026, 12, 13, 9, 37, 58, tzinfo=dt.timezone.utc)
        for expression, expected in (
            ("* * * * *", "2026-12-13 09:37"),
            ("3,20,45 8,9 * * *", "2026-12-13 09:20"),
            ("0-45/10 9-17/2 * * *", "2026-12-13 09:30"),
            ("*/15 * * * 0", "2026-12-13 09:30"),
            ("*/15 * * * 7", "2026-12-13 09:30"),
            ("44 8 * * 1-5", "2026-12-11 08:44"),
            ("49 8 * * 1", "2026-12-07 08:49"),
            ("0 10 * * *", "2026-12-12 10:00"),
            ("0 12 1 1,3,7,11 *", "2026-11-01 12:00"),
            ("0 8 13 * 1", "2026-12-13 08:00"),
            ("0 8 1 * 5", "2026-12-11 08:00"),
        ):
            with self.subTest(expression=expression):
                result = scheduling.latest_cron_time(expression, now)
                self.assertEqual(result, dt.datetime.fromisoformat(expected + "+00:00"))

    def test_leap_year_and_impossible_date(self) -> None:
        now = dt.datetime(2104, 2, 28, tzinfo=dt.timezone.utc)
        self.assertEqual(scheduling.latest_cron_time("0 8 29 2 *", now), dt.datetime(2096, 2, 29, 8, tzinfo=now.tzinfo))
        self.assertIsNone(scheduling.latest_cron_time("0 8 31 2 *", now))

    def test_local_clock_changes(self) -> None:
        try:
            zone = ZoneInfo("America/New_York")
        except ZoneInfoNotFoundError:
            self.skipTest("time zone database unavailable")
        spring = dt.datetime(2026, 3, 8, 3, 5, tzinfo=zone)
        self.assertEqual(scheduling.latest_cron_time("30 2 * * *", spring), dt.datetime(2026, 3, 7, 2, 30, tzinfo=zone))
        fall = dt.datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1)
        latest = scheduling.latest_cron_time("0,30 1 * * *", fall)
        self.assertEqual(latest.timestamp(), fall.replace(minute=0).timestamp())

    def test_invalid_cron_fields(self) -> None:
        for expression in ("", "* * * *", "* * * * * *", "*/0 * * * *", "1,,4 * * * *",
                           "60 * * * *", "0 24 * * *", "* * 0 * *", "* * * 13 *", "* * * * 8", "* 5-3 * * *"):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                scheduling.cron_fields(expression)


class SchedulingTests(IsolatedFleetTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = runtime_paths.data.fleet.parent
        self.workspace = self.root / "shop"
        self.workspace.mkdir()
        self.home = self.root / "state dir"
        os.environ["ZEROBOT_HOME"] = str(self.home)
        self.now = dt.datetime(2026, 12, 14, 9, 7, 28, tzinfo=dt.timezone(dt.timedelta(hours=8)))
        self.record = self.home / "projects" / state.project_key(self.workspace) / "routines.json"

    def routine(self, name: str, cron: str = "*/15 * * * *", bot: str = "scout", **fields) -> None:
        directory = runtime_paths.data.agents / bot / "automations" / name
        directory.mkdir(parents=True, exist_ok=True)
        routine = {"name": name, "trigger": {"type": "cron", "cron": cron}, **fields}
        (directory / "automation.json").write_text(json.dumps(routine), encoding="utf-8")

    def test_due_once_including_silent_and_missed_windows(self) -> None:
        self.routine("transcript-healthcheck")
        self.routine("routine-healthcheck", enabled=False)
        self.routine("event", trigger={"type": "webhook"})
        with patch.object(harness, "run_transcript_healthcheck", return_value={"silent": True}) as check:
            self.assertEqual(scheduling.run_due_routines(self.workspace, self.now), [])
            self.assertEqual(scheduling.run_due_routines(self.workspace, self.now.replace(minute=14)), [])
            check.assert_called_once_with()
            records = json.loads(self.record.read_text(encoding="utf-8"))
            self.assertEqual(records, {"scout/transcript-healthcheck": {"lastRunAt": "2026-12-14T01:07:28Z"}})
            self.assertEqual(scheduling.run_due_routines(self.workspace, self.now.replace(hour=16, minute=15)), [])
            self.assertEqual(check.call_count, 2)
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_real_fleet_reports_counts_only(self) -> None:
        harness.bootstrap_harness(with_sample_fleet=True)
        result = scheduling.run_due_routines(self.workspace, self.now)
        self.assertIn({"name": "routine-healthcheck", "proposals": len(harness.run_routine_healthcheck()["flags"])}, result)
        transcripts = harness.run_transcript_healthcheck()["proposals"]
        self.assertIn({"name": "transcript-healthcheck", "proposals": len(transcripts)}, result)
        self.assertNotIn("sample_evidence", json.dumps(result))
        self.assertEqual(scheduling.run_due_routines(self.workspace, self.now), [])

    def test_unsupported_once_per_bot_and_project(self) -> None:
        for bot in ("one", "two"):
            self.routine("external", bot=bot, prompt="run an external command")
        expected = [{"name": "external", "status": "unsupported"}] * 2
        with patch("subprocess.run") as process:
            self.assertEqual(scheduling.run_due_routines(self.workspace, self.now), expected)
            tomorrow = self.now + dt.timedelta(days=1)
            self.assertEqual(scheduling.run_due_routines(self.workspace, tomorrow), [])
            self.assertEqual(scheduling.run_due_routines(self.root / "other" / "shop", tomorrow), expected)
            process.assert_not_called()

    def test_invalid_configuration_preserves_state(self) -> None:
        self.routine("transcript-healthcheck", "*/0 * * * *")
        with self.assertRaisesRegex(ValueError, r"scout/transcript-healthcheck trigger\.cron"):
            scheduling.run_due_routines(self.workspace, self.now)
        self.assertFalse(self.record.exists())
        self.record.write_text("bad", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "routines.json"):
            scheduling.run_due_routines(self.workspace, self.now)
        self.assertEqual(self.record.read_text(encoding="utf-8"), "bad")

    def test_completed_check_persisted_when_next_check_fails(self) -> None:
        self.routine("external")
        self.routine("routine-healthcheck")
        self.routine("transcript-healthcheck")
        with patch.object(harness, "run_routine_healthcheck", return_value={"silent": True}) as first:
            with patch.object(harness, "run_transcript_healthcheck", side_effect=OSError("read error")):
                with self.assertRaises(OSError):
                    scheduling.run_due_routines(self.workspace, self.now)
            with patch.object(harness, "run_transcript_healthcheck", return_value={"silent": True}) as second:
                self.assertEqual(scheduling.run_due_routines(self.workspace, self.now),
                                 [{"name": "external", "status": "unsupported"}])
                second.assert_called_once_with()
            first.assert_called_once_with()

    def test_template_snapshots(self) -> None:
        key = state.project_key(self.workspace)
        command = (
            f'log_dir="${{ZEROBOT_HOME:-$HOME/.00bot}}/projects/{key}" && mkdir -p "$log_dir" && '
            'exec 00bot tick --workspace "${ZEROBOT_WORKSPACE:?Set ZEROBOT_WORKSPACE}" >>"$log_dir/tick.log" 2>&1'
        )
        launchd = scheduling.schedule_template("launchd", self.workspace, "10s")
        self.assertEqual(plistlib.loads(launchd.encode()), {
            "Label": f"local.00bot.tick.{key}",
            "EnvironmentVariables": {"ZEROBOT_WORKSPACE": "/path/to/workspace"},
            "ProgramArguments": ["/bin/sh", "-c", command],
            "StartInterval": 10,
        })
        cron = scheduling.schedule_template("cron", self.workspace)
        self.assertEqual(cron, f'ZEROBOT_WORKSPACE="/path/to/workspace"\n*/15 * * * * {command}')
        actions = scheduling.schedule_template("github-actions", self.workspace, "2h")
        self.assertEqual(actions, (
            "name: 00bot tick\n"
            "on:\n"
            "  schedule:\n"
            "    - cron: '0 */2 * * *'\n"
            "permissions: {}\n"
            "jobs:\n"
            "  tick:\n"
            "    runs-on: [self-hosted, linux]\n"
            "    env:\n"
            "      ZEROBOT_WORKSPACE: ${{ vars.ZEROBOT_WORKSPACE }}\n"
            "    steps:\n"
            "      - run: |\n"
            f"          {command}"
        ))
        for template in (launchd, cron, actions):
            self.assertNotIn(str(self.root), template)
        self.assertFalse(self.home.exists())
        self.assertEqual(list(self.workspace.iterdir()), [])

    @unittest.skipUnless(os.name == "posix", "POSIX scheduler command")
    def test_quoted_workspace_and_log_append(self) -> None:
        workspace = self.root / "shop's 100% $(exit 7) & partner"
        workspace.mkdir()
        stub = self.root / "00bot"
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n', encoding="utf-8")
        stub.chmod(0o755)
        env = {**os.environ, "PATH": f"{self.root}:{os.environ['PATH']}", "ZEROBOT_WORKSPACE": str(workspace)}
        template = scheduling.schedule_template("cron", workspace)
        self.assertNotIn(str(workspace), template)
        command = template.splitlines()[1].split(maxsplit=5)[5]
        for _ in range(2):
            subprocess.run(["/bin/sh", "-c", command], env=env, check=True, timeout=5)
        log = self.home / "projects" / state.project_key(workspace) / "tick.log"
        self.assertEqual(log.read_text(encoding="utf-8").splitlines(), ["tick", "--workspace", str(workspace)] * 2)

    def test_intervals_and_scheduler_limits(self) -> None:
        for every, seconds in (("1s", 1), ("15m", 900), ("2h", 7200), ("1d", 86400)):
            self.assertEqual(scheduling.interval_seconds(every), seconds)
        for invalid in ("", "0m", "-1h", "5", "2.5s", "1h30m", "1m\n", "2m;exit", "999999999d"):
            with self.subTest(every=invalid), self.assertRaises(ValueError):
                scheduling.interval_seconds(invalid)
        self.assertIn("0 0 * * * ", scheduling.schedule_template("cron", self.workspace, "24h"))
        for kind, every in (("cron", "5s"), ("cron", "7m"), ("cron", "90m"), ("github-actions", "3m"), ("bad", "1h")):
            with self.subTest(kind=kind, every=every), self.assertRaises(ValueError):
                scheduling.schedule_template(kind, self.workspace, every)


if __name__ == "__main__":
    unittest.main()
