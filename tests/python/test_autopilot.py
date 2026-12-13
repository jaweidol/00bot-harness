#!/usr/bin/env python3
"""P0 tests for safe autopilot runs: argv verification, worktree isolation, limits, honest runners.

Every test uses a temporary Git repository, a temporary ZEROBOT_HOME, and a stub `claude`
executable on PATH. No live agent, network, or user repository is touched.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import multiprocessing
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from typing import Optional
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import autopilot
import autopilot_state as state
import harness
from runtime_fixture import IsolatedFleetTestCase

STUB = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import json, os, sys, time
    from pathlib import Path
    args = sys.argv[1:]
    if args == ["--version"]:
        print("9.9.9 (Stub Claude)")
        sys.exit(0)
    state = Path(os.environ["STUB_STATE"])
    state.mkdir(parents=True, exist_ok=True)
    with (state / "argv.jsonl").open("a") as log:
        log.write(json.dumps(args) + "\\n")
    calls = len((state / "argv.jsonl").read_text().splitlines())
    mode = os.environ.get("STUB_MODE", "fix")
    if mode == "badflag":
        print("error: unknown option '--permission-mode'", file=sys.stderr)
        sys.exit(1)
    if mode == "sleep":
        time.sleep(2)
    if mode == "new-candidate":
        Path("draft.txt").write_text(str(calls))
        if calls == 3:
            Path("fixed.txt").write_text("ok\\n")
    if mode == "fix" or (mode == "fix-on-2" and calls >= 2):
        Path("fixed.txt").write_text("ok\\n")
    print(json.dumps({"type": "result", "is_error": False, "result": "stub round done",
                      "usage": {"input_tokens": 40, "cache_read_input_tokens": 60, "output_tokens": 10},
                      "session_id": "sess-1", "total_cost_usd": float(os.environ.get("STUB_COST", "0.1"))}))
    """
)

CHECK = "import pathlib, sys\nsys.exit(0 if pathlib.Path('fixed.txt').exists() else 1)\n"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True).stdout.strip()


def hold_project_lock(
    workspace: str,
    home: str,
    run_id: str,
    ready: str,
    release: str,
    abrupt: bool = False,
) -> None:
    os.environ["ZEROBOT_HOME"] = home
    with state.project_lock(Path(workspace), run_id, stale_after_sec=600):
        Path(ready).write_text("held\n", encoding="utf-8")
        if abrupt:
            os._exit(0)
        while not Path(release).exists():
            time.sleep(0.02)


class AutopilotTestBase(IsolatedFleetTestCase):
    def setUp(self) -> None:
        super().setUp()
        harness.ensure_dirs()
        self.tmp = Path(tempfile.mkdtemp(prefix="00bot-autopilot-"))
        self.home = self.tmp / "home"
        self.bin = self.tmp / "bin"
        self.stub_state = self.tmp / "stub"
        self.bin.mkdir()
        stub = self.bin / "claude"
        stub.write_text(STUB, encoding="utf-8")
        stub.chmod(0o755)
        self._env = {key: os.environ.get(key) for key in ("ZEROBOT_HOME", "PATH", "STUB_STATE", "STUB_MODE", "STUB_COST")}
        os.environ["ZEROBOT_HOME"] = str(self.home)
        os.environ["PATH"] = f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}"
        os.environ["STUB_STATE"] = str(self.stub_state)
        os.environ["STUB_MODE"] = "fix"
        os.environ.pop("STUB_COST", None)
        self.repo = self.make_repo("shop")

    def tearDown(self) -> None:
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_repo(self, name: str, parent: Optional[Path] = None) -> Path:
        repo = (parent or self.tmp) / name
        repo.mkdir()
        git(repo, "init", "--quiet", "-b", "main")
        git(repo, "config", "user.name", "Test User")
        git(repo, "config", "user.email", "test@example.invalid")
        (repo / "check.py").write_text(CHECK, encoding="utf-8")
        (repo / "AGENTS.md").write_text("# user-owned rules\nkeep me\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "--quiet", "-m", "base")
        return repo

    def run_ap(self, **kwargs):
        options = {"goal": "make check pass", "workspace": self.repo, "verify": ["python3 check.py"], "runner": "claude"}
        options.update(kwargs)
        return autopilot.run_autopilot_loop(**options)

    def record(self, result) -> dict:
        return json.loads((self.home / result["record"].replace("$ZEROBOT_HOME/", "")).read_text(encoding="utf-8"))

    def stub_calls(self) -> list:
        log = self.stub_state / "argv.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def branches(self) -> list:
        return [line.strip() for line in git(self.repo, "branch", "--format=%(refname:short)").splitlines()]

    def snapshot(self) -> dict:
        return {
            "head": git(self.repo, "rev-parse", "HEAD"),
            "branch": git(self.repo, "symbolic-ref", "--short", "HEAD"),
            "status": git(self.repo, "status", "--porcelain"),
            "index": (self.repo / ".git" / "index").read_bytes(),
            "agents": (self.repo / "AGENTS.md").read_bytes(),
            "files": sorted(p.name for p in self.repo.iterdir()),
        }

    def wait_for_file(self, path: Path, process: multiprocessing.Process, timeout: float = 10) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if path.exists():
                return
            if not process.is_alive():
                self.fail(f"lock process exited {process.exitcode} before reporting ownership")
            time.sleep(0.02)
        self.fail("timed out waiting for the child process to acquire the project lock")


class AutopilotP0Tests(AutopilotTestBase):
    # task 1
    def test_01_state_partition_lock_and_stop(self) -> None:
        key = state.project_key(self.repo)
        self.assertEqual(key, state.project_key(self.repo / "."))
        self.assertTrue(key.startswith("shop-"))
        self.assertNotIn(self.tmp.name, key)

        with state.project_lock(self.repo, "run-a", stale_after_sec=600):
            with self.assertRaises(state.LockHeld):
                with state.project_lock(self.repo, "run-b", stale_after_sec=600):
                    pass
        lock = state.project_dir(self.repo) / "lock"
        self.assertTrue(lock.exists())
        with state.project_lock(self.repo, "run-c", stale_after_sec=600):
            self.assertIn("run-c", lock.read_text())
        with state.project_lock(self.repo, "run-d", stale_after_sec=10):
            self.assertIn("run-d", lock.read_text())
        self.assertTrue(lock.exists())

        self.assertIsNone(state.stop_requested(self.repo))
        (self.repo / ".00bot").mkdir()
        (self.repo / ".00bot" / "STOP").write_text("")
        self.assertEqual(state.stop_requested(self.repo), ".00bot/STOP")
        shutil.rmtree(self.repo / ".00bot")
        (self.home / "STOP").write_text("")
        self.assertEqual(state.stop_requested(self.repo), "$ZEROBOT_HOME/STOP")

    def test_project_lock_is_process_owned_and_recovers_after_exit(self) -> None:
        context = multiprocessing.get_context("spawn")
        ready = self.tmp / "owner-ready"
        release = self.tmp / "owner-release"
        owner = context.Process(
            target=hold_project_lock,
            args=(str(self.repo), str(self.home), "owner", str(ready), str(release)),
        )
        owner.start()
        try:
            self.wait_for_file(ready, owner)
            with self.assertRaises(state.LockHeld):
                with state.project_lock(self.repo, "contender", stale_after_sec=0):
                    pass
        finally:
            release.write_text("release\n", encoding="utf-8")
            owner.join(10)
            if owner.is_alive():
                owner.terminate()
                owner.join(5)
        self.assertEqual(owner.exitcode, 0)

        crashed_ready = self.tmp / "crashed-ready"
        crashed = context.Process(
            target=hold_project_lock,
            args=(str(self.repo), str(self.home), "crashed", str(crashed_ready), str(self.tmp / "unused"), True),
        )
        crashed.start()
        crashed.join(10)
        self.assertEqual(crashed.exitcode, 0)
        self.assertTrue(crashed_ready.exists())
        with state.project_lock(self.repo, "after-crash", stale_after_sec=0):
            self.assertIn("after-crash", (state.project_dir(self.repo) / "lock").read_text())

    def test_project_bots_are_isolated_by_real_path(self) -> None:
        nested = self.tmp / "other"
        nested.mkdir()
        other = self.make_repo("shop", parent=nested)
        self.assertEqual(self.run_ap()["outcome"], "converged")
        self.assertEqual(self.run_ap(workspace=other)["outcome"], "converged")

        first_key = state.project_key(self.repo)
        second_key = state.project_key(other)
        self.assertNotEqual(first_key, second_key)
        for key in (first_key, second_key):
            self.assertTrue((harness.runtime_paths.data.agents / f"{key}-builder" / "profile.json").is_file())
            self.assertTrue((harness.runtime_paths.data.agents / f"{key}-verifier" / "profile.json").is_file())
            self.assertTrue((harness.runtime_paths.data.transcripts / f"{key}-builder.jsonl").is_file())
        self.assertFalse((harness.runtime_paths.data.agents / "shop-builder").exists())

    # task 2
    def test_02_verify_steps_are_argv_without_shell_digest_only_and_bounded(self) -> None:
        for bad in ["make && rm -rf x", "echo hi; rm x", "cat a | grep b", "echo $(id)", "/bin/echo x", "../evil run"]:
            with self.assertRaises(ValueError, msg=bad):
                autopilot.parse_verify_steps([bad])
        with self.assertRaises(ValueError):
            autopilot.parse_verify_steps(["python3 x.py"], timeout_sec=5000)

        steps = autopilot.parse_verify_steps(['python3 -c "import sys; print(sys.argv[1])" "a|b;c"'])
        outcome = autopilot.run_step(steps[0], self.repo)
        result = outcome["result"]
        self.assertEqual(result["exitCode"], 0)
        self.assertEqual(result["stdout"]["sha256"], hashlib.sha256(b"a|b;c\n").hexdigest())
        self.assertNotIn("a|b;c", json.dumps(result).replace(json.dumps(steps[0]["argv"])[1:-1], ""))
        self.assertEqual(set(result["stdout"]), {"sha256", "bytes"})

        slow = autopilot.parse_verify_steps(['python3 -c "import time; time.sleep(10)"'], timeout_sec=1)
        timed = autopilot.run_step(slow[0], self.repo)["result"]
        self.assertTrue(timed["timedOut"])
        self.assertEqual(timed["exitCode"], 124)
        self.assertLess(timed["durationMs"], 8000)

        missing = autopilot.run_step({"id": "m", "argv": ["no-such-00bot-cmd"], "timeoutSec": 5}, self.repo)["result"]
        self.assertEqual(missing["exitCode"], 127)

    # task 3
    def test_03_detection_returns_argv_or_none(self) -> None:
        empty = self.tmp / "empty"
        empty.mkdir()
        self.assertIsNone(autopilot.detect_verify_steps(empty))
        (empty / "notes.py").write_text("print(1)\n")
        self.assertIsNone(autopilot.detect_verify_steps(empty), "py_compile fallback must be gone")

        cases = {
            "harness": ({"test_harness.py": ""}, ["python3", "test_harness.py"]),
            "pyproj": ({"pyproject.toml": ""}, ["python3", "-m", "unittest", "discover", "-v"]),
            "npm": ({"package.json": '{"scripts": {"test": "vitest"}}'}, ["npm", "test"]),
            "pnpm": ({"package.json": '{"scripts": {"test": "vitest"}}', "pnpm-lock.yaml": ""}, ["pnpm", "test"]),
            "cargo": ({"Cargo.toml": ""}, ["cargo", "test"]),
            "go": ({"go.mod": ""}, ["go", "test", "./..."]),
            "make": ({"Makefile": "build:\n\ttrue\ntest:\n\ttrue\n"}, ["make", "test"]),
        }
        for name, (files, expected) in cases.items():
            folder = self.tmp / f"detect-{name}"
            folder.mkdir()
            for filename, content in files.items():
                (folder / filename).write_text(content)
            self.assertEqual(autopilot.detect_verify_steps(folder)[0]["argv"], expected, name)
        no_target = self.tmp / "detect-make-none"
        no_target.mkdir()
        (no_target / "Makefile").write_text("build:\n\ttrue\n")
        self.assertIsNone(autopilot.detect_verify_steps(no_target))

    # tasks 4 + 5 + 8
    def test_04_converged_run_commits_on_own_branch_and_never_touches_user_tree(self) -> None:
        (self.repo / "scratch.txt").write_text("user's uncommitted work\n")
        before = self.snapshot()
        base = before["head"]

        result = self.run_ap()

        self.assertEqual(result["outcome"], "converged", result)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.repo / "fixed.txt").exists())
        for written in ("00BOT_AUTOPILOT_REPORT.md", "docs", "factgate.config.json", ".claude"):
            self.assertFalse((self.repo / written).exists(), written)
        self.assertTrue(result["mainTreeDirty"])
        self.assertIn("not part of this run's base", result["note"])

        branch = result["branch"]
        self.assertTrue(branch.startswith("00bot/"))
        self.assertEqual(git(self.repo, "rev-list", "--count", f"{base}..{branch}"), "1")
        self.assertEqual(git(self.repo, "rev-parse", branch), result["candidateCommit"])
        self.assertIn("fixed.txt", git(self.repo, "show", "--name-only", "--format=", branch).splitlines())
        self.assertNotIn("scratch.txt", git(self.repo, "show", "--name-only", "--format=", branch))
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)

        text = json.dumps(self.record(result))
        for host_path in {str(self.tmp), os.path.realpath(self.tmp), str(Path.home())}:
            self.assertNotIn(host_path, text)
        self.assertNotIn(str(self.tmp), json.dumps(result))

    def test_05_failed_run_cleans_up_and_keep_failed_keeps(self) -> None:
        os.environ["STUB_MODE"] = "noop"
        before = self.snapshot()
        result = self.run_ap(max_rounds=2)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual(result["roundsExecuted"], 2)
        self.assertEqual(self.branches(), ["main"])
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)
        record = self.record(result)
        self.assertTrue(all(not r["passed"] for r in record["rounds"]))
        self.assertTrue(list((self.home / result["record"].replace("$ZEROBOT_HOME/", "")).parent.glob("round-*.tail.json")))

        kept = self.run_ap(max_rounds=1, keep_failed=True)
        self.assertEqual(kept["outcome"], "failed")
        self.assertIn(kept["branch"], self.branches())
        self.assertTrue((self.home / kept["worktree"].replace("$ZEROBOT_HOME/", "")).is_dir())

    def test_repeated_failure_stops_before_a_third_builder_round(self) -> None:
        os.environ["STUB_MODE"] = "noop"
        (self.repo / "second.py").write_text("raise SystemExit('second failure')\n", encoding="utf-8")
        git(self.repo, "add", "second.py")
        git(self.repo, "commit", "--quiet", "-m", "second check")

        with patch.object(harness, "run_transcript_healthcheck") as scan:
            result = self.run_ap(max_rounds=5, verify=["python3 check.py", "python3 second.py"])

        self.assertEqual(len(self.stub_calls()), 2)
        self.assertEqual((result["outcome"], result["roundsExecuted"]), ("failed", 2))
        self.assertIn("no progress", result["reason"])
        retry = self.stub_calls()[1]
        self.assertIn("second failure", retry[retry.index("--append-system-prompt") + 1])
        scan.assert_not_called()
        self.assertEqual(self.branches(), ["main"])

    def test_changed_untracked_candidate_can_keep_progressing_with_same_failure(self) -> None:
        os.environ["STUB_MODE"] = "new-candidate"
        result = self.run_ap(max_rounds=3)
        self.assertEqual((result["outcome"], result["roundsExecuted"]), ("converged", 3))

    def test_check_artifacts_are_excluded_even_across_retries(self) -> None:
        os.environ["STUB_MODE"] = "fix-on-2"
        check = """python3 -c "from pathlib import Path; Path('check log.txt').write_text('raw log')" """
        result = self.run_ap(verify=[check, "python3 check.py"])
        self.assertEqual(result["outcome"], "converged", result)
        self.assertEqual(git(self.repo, "diff", "--name-only", "HEAD", result["branch"]), "fixed.txt")
        verify_only = self.run_ap(verify=[check], runner="verify-only")
        self.assertEqual(verify_only["outcome"], "converged")
        self.assertFalse(verify_only["builderRan"])
        self.assertNotIn("candidateCommit", verify_only)
        self.assertNotIn("branch", verify_only)
        self.assertEqual(set(self.branches()), {"main", result["branch"]})

    def test_verification_cannot_change_candidate_or_branch(self) -> None:
        for step in [
            """python3 -c "from pathlib import Path; Path('fixed.txt').write_text('different')" """,
            "git switch --detach",
        ]:
            result = self.run_ap(verify=[step])
            self.assertEqual(result["outcome"], "failed", result)
            self.assertNotIn("candidateCommit", result)
            self.assertFalse(self.record(result)["rounds"][0]["passed"])
        self.assertEqual(self.branches(), ["main"])

    def test_detection_uses_committed_checkout_and_rejects_empty_discovery(self) -> None:
        (self.repo / "test_harness.py").write_text("print('ok')\n", encoding="utf-8")
        result = self.run_ap(verify=[])
        self.assertEqual(result["outcome"], "refused")
        self.assertEqual(self.stub_calls(), [])
        # Some Python versions exit 0 on empty discovery. Exercise this exact false positive.
        no_tests = (0, b"", b"Ran 0 tests in 0.000s\n\nOK\n", False)
        with patch.object(autopilot.agent_runners, "run_argv", return_value=no_tests):
            result = self.run_ap(verify=["python3 -m unittest discover -v"], runner="verify-only")
        self.assertEqual(result["outcome"], "failed", result)
        self.assertEqual(self.record(result)["rounds"][0]["steps"][0]["exitCode"], 0)
        tests = self.repo / "tests" / "python"
        tests.mkdir(parents=True)
        (tests / "test_harness.py").touch()
        (self.repo / "pnpm-lock.yaml").touch()
        self.assertEqual(autopilot.detect_verify_steps(self.repo)[0]["argv"], ["pnpm", "test"])

    def test_failed_or_unaccounted_builder_cannot_be_saved_by_a_green_check(self) -> None:
        for code, timed_out, cost, exhausted, expected in [
            (1, False, 0.1, False, "failed"),
            (124, True, None, False, "failed"),
            (1, False, 0.5, True, "limit"),
            (0, False, 1.1, False, "limit"),
            (0, False, None, False, "limit"),
        ]:
            with self.subTest(code=code, cost=cost, exhausted=exhausted):
                def builder(**kwargs):
                    (kwargs["worktree"] / "fixed.txt").write_text("ok\n", encoding="utf-8")
                    return {"exit_code": code, "timed_out": timed_out, "cost_usd": cost,
                            "budget_exhausted": exhausted, "session_id": None}

                with patch.object(autopilot.agent_runners, "run_round", side_effect=builder) as run:
                    result = self.run_ap(budget_usd=1.0)
                self.assertEqual(result["outcome"], expected, result)
                run.assert_called_once()
                self.assertNotIn("candidateCommit", result)
                self.assertEqual(self.record(result)["rounds"][0]["steps"], [])
                self.assertEqual(self.branches(), ["main"])

    def test_invalid_limits_keep_a_valid_run_record(self) -> None:
        for options in [{"budget_usd": float("nan")}, {"max_minutes": float("inf")},
                        {"runner_timeout": float("-inf")}, {"runner": "codex", "budget_usd": 1}]:
            result = self.run_ap(**options)
            self.assertEqual(result["outcome"], "refused")
            json.dumps(self.record(result), allow_nan=False)
        self.assertEqual(self.stub_calls(), [])

    # task 6
    def test_06_limits_stop_budget_and_wall_clock(self) -> None:
        (self.repo / ".00bot").mkdir()
        (self.repo / ".00bot" / "STOP").write_text("")
        stopped = self.run_ap()
        self.assertEqual((stopped["outcome"], stopped["roundsExecuted"]), ("stopped", 0))
        shutil.rmtree(self.repo / ".00bot")

        os.environ.update({"STUB_MODE": "noop", "STUB_COST": "1.0"})
        budget = self.run_ap(max_rounds=3, budget_usd=1.5)
        self.assertEqual((budget["outcome"], budget["roundsExecuted"]), ("limit", 2), budget)
        self.assertIn("--budget-usd", budget["reason"])

        os.environ["STUB_MODE"] = "sleep"
        clock = self.run_ap(max_rounds=3, max_minutes=0.01)
        self.assertEqual(clock["outcome"], "limit", clock)
        self.assertEqual(clock["roundsExecuted"], 1)
        self.assertTrue(self.record(clock)["rounds"][0]["runnerTimedOut"])

        for bad in ({"max_rounds": 11}, {"max_minutes": 0}, {"runner_timeout": 9999}, {"budget_usd": 0}):
            self.assertEqual(self.run_ap(**bad)["outcome"], "refused", bad)
        self.assertEqual(self.branches(), ["main"])

    def test_verification_steps_share_the_run_deadline(self) -> None:
        elapsed = 0.0
        timeouts = []

        def simulate_check(argv, cwd, timeout_sec):
            nonlocal elapsed
            timeouts.append(timeout_sec)
            duration = {"first": 4.0, "second": 20.0, "third": 1.0}[argv[0]]
            elapsed += min(duration, timeout_sec)
            timed_out = duration > timeout_sec
            return (124 if timed_out else 0), b"", b"", timed_out

        with patch.object(autopilot, "time") as clock, patch.object(autopilot.agent_runners, "run_argv", simulate_check):
            clock.monotonic.side_effect = lambda: elapsed
            result = self.run_ap(runner="verify-only", verify=["first", "second", "third"], max_minutes=0.25)

        self.assertEqual(result["outcome"], "limit", result)
        self.assertEqual(timeouts, [15.0, 11.0])
        record = self.record(result)
        self.assertEqual(len(record["rounds"]), 1)
        round_record = record["rounds"][0]
        self.assertFalse(round_record["passed"])
        self.assertEqual([(step["id"], step["timedOut"]) for step in round_record["steps"]],
                         [("step-1", False), ("step-2", True)])

    def test_step_timeout_with_run_time_remaining_is_a_verification_failure(self) -> None:
        with patch.object(autopilot.agent_runners, "run_argv", return_value=(124, b"", b"", True)) as run:
            result = self.run_ap(runner="verify-only", verify=["first", "second"], verify_timeout=1)

        self.assertEqual(result["outcome"], "failed", result)
        self.assertEqual([call.args[2] for call in run.call_args_list], [1, 1])
        self.assertTrue(all(step["timedOut"] for step in self.record(result)["rounds"][0]["steps"]))

    def test_runner_consuming_the_deadline_leaves_no_verification_steps(self) -> None:
        elapsed = 0.0

        def run_round(**options):
            nonlocal elapsed
            self.assertAlmostEqual(options["timeout_sec"], 0.3)
            elapsed += options["timeout_sec"]
            return {"exit_code": 124, "session_id": None, "cost_usd": None, "timed_out": True}

        with patch.object(autopilot, "time") as clock, patch.object(autopilot.agent_runners, "run_round", run_round):
            clock.monotonic.side_effect = lambda: elapsed
            result = self.run_ap(max_minutes=0.005)

        self.assertEqual((result["outcome"], result["roundsExecuted"]), ("limit", 1))
        final_round = self.record(result)["rounds"][0]
        self.assertEqual(final_round["steps"], [])
        self.assertFalse(final_round["passed"])

    # task 7
    def test_07_only_editing_runners_or_verify_only(self) -> None:
        local = self.run_ap(runner="local")
        self.assertEqual(local["outcome"], "refused")
        self.assertIn("verify-only", local["reason"])
        for provider in ("openai", "anthropic", "gemini", "xai", "ollama"):
            chat = self.run_ap(runner=provider)
            self.assertEqual(chat["outcome"], "refused", provider)
            self.assertIn("cannot edit files", chat["reason"])

        verify_only = self.run_ap(runner="verify-only", max_rounds=3)
        self.assertEqual((verify_only["outcome"], verify_only["roundsExecuted"]), ("failed", 1))
        self.assertEqual(self.stub_calls(), [])

        empty = self.make_repo("plain")
        (empty / "check.py").unlink()
        git(empty, "commit", "--quiet", "-am", "drop check")
        self.assertIn("--verify", self.run_ap(workspace=empty, verify=[])["reason"])
        not_git = self.tmp / "not-git"
        not_git.mkdir()
        self.assertIn("Git repository", self.run_ap(workspace=not_git)["reason"])

        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = harness.main(["autopilot", "--goal", "x", "--workspace", str(self.repo), "--runner", "local", "--json"])
        self.assertEqual(code, 2)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = harness.main(["autopilot", "--goal", "x", "--workspace", str(self.repo), "--verify", "python3 check.py", "--json"])
        self.assertEqual(code, 0)

    # task 9 (runner contract used by P0 limits)
    def test_08_claude_runner_flags_resume_and_unknown_flag(self) -> None:
        os.environ.update({"STUB_MODE": "fix-on-2"})
        result = self.run_ap(max_rounds=3, budget_usd=5)
        self.assertEqual((result["outcome"], result["roundsExecuted"]), ("converged", 2), result)
        first, second = self.stub_calls()
        for flag, value in (("--output-format", "json"), ("--permission-mode", "dontAsk")):
            self.assertEqual(first[first.index(flag) + 1], value)
        self.assertIn("Bash(python3 check.py)", first)
        self.assertNotIn("Bash", [arg for arg in first if arg == "Bash"])
        self.assertEqual(first[first.index("--max-budget-usd") + 1], "5.00")
        self.assertNotIn("--resume", first)
        self.assertEqual(second[second.index("--resume") + 1], "sess-1")
        self.assertEqual(second[second.index("--max-budget-usd") + 1], "4.90")
        self.assertEqual(self.record(result)["runner"]["version"], "9.9.9 (Stub Claude)")
        prompts = [args[args.index("--append-system-prompt") + 1] for args in (first, second)]
        self.assertEqual(prompts[0].split("## Round ")[0], prompts[1].split("## Round ")[0])
        self.assertEqual(sum(arg.count("make check pass") for arg in second), 1)
        self.assertEqual(result["usage"]["totalTokens"], 220)
        self.assertEqual(result["usage"]["cacheTokenRatio"], 0.6)
        self.assertEqual(result["costUsd"], 0.2)

        os.environ["STUB_MODE"] = "badflag"
        refused = self.run_ap()
        self.assertEqual(refused["outcome"], "refused")
        self.assertIn("unknown option", refused["reason"])
        self.assertEqual(sorted(self.branches()), sorted(["main", result["branch"]]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
