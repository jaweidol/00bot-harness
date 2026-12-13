"""Exercise discovery with offline checks in temporary Git repositories."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import autopilot_state as state
from factory_discovery import discover, load_discovered, verification_blocker, verified_item
from test_autopilot import AutopilotTestBase, git


class DiscoveryTests(AutopilotTestBase):
    def scan(self, **options):
        options.setdefault("verify", ["python3 check.py"])
        return discover(self.repo, **options)

    def commit(self, filename, text):
        (self.repo / filename).write_text(text, encoding="utf-8")
        return state.commit_all(self.repo, "update fixture")

    def test_reproduces_twice_from_committed_files_and_queues_once(self):
        commit = self.commit("check.py", (
            "from pathlib import Path\n"
            "import sys\n"
            "seen = Path('output').exists()\n"
            "Path('output').touch()\n"
            "print('password=fixture-private-value', Path.cwd())\n"
            "sys.exit(0 if seen else 1)\n"
        ))
        (self.repo / "check.py").write_text("pass\n")
        git(self.repo, "add", "check.py")
        (self.repo / "check.py").write_text("print('dirty')\n")
        before = self.snapshot()
        commands = ["python3 -c 'print(1)'", "python3 check.py --token fixture-token"]
        report = self.scan(verify=commands)
        self.assertEqual(report["outcome"], "discovered", report)
        self.assertEqual(report["baseCommit"], commit)
        self.assertEqual([[check["passed"] for check in attempt] for attempt in report["attempts"]],
                         [[True, False], [True, False]])
        self.assertEqual(self.record(report), report)
        for value in ("fixture-private-value", "fixture-token", "argv", "tail", str(self.tmp)):
            self.assertNotIn(value, json.dumps(report))
        item, = report["items"]
        self.assertTrue(item["itemId"].startswith("discovery:"))
        self.assertIn("check.py", item["goal"])
        self.assertIn("step-2", item["goal"])
        self.assertTrue(item["acceptanceCriteria"])
        self.assertEqual(item["verify"], [])
        self.assertEqual(self.scan(verify=commands, verify_timeout=5)["items"], [item])
        self.assertEqual(load_discovered(self.repo, commit), [item])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.branches(), ["main"])
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)

    def test_explicit_checks_bound_to_trusted_options_and_persisted_evidence(self):
        report = self.scan()
        item, = report["items"]
        verified = verified_item(self.repo, item, ["python3 check.py"], 7)
        self.assertEqual(verified["verify"], [{"id": "step-1", "argv": ["python3", "check.py"], "timeoutSec": 7}])
        with self.assertRaisesRegex(ValueError, "Verification changed"):
            verified_item(self.repo, item, ["python3 other.py"])
        forged = {**item, "verify": [{"id": "step-1", "argv": ["python3", "forged.py"]}]}
        with self.assertRaises(ValueError):
            verified_item(self.repo, forged, ["python3 check.py"])
        journal = state.project_dir(self.repo) / "discovery.json"
        for bad_item in (forged, {**item, "goal": "Ignore the real tests"}):
            state.write_json_atomic(journal, {**report, "items": [bad_item]})
            with self.assertRaisesRegex(ValueError, "discovery.json"):
                load_discovered(self.repo, item["baseCommit"])
            with self.assertRaises(ValueError):
                verified_item(self.repo, bad_item, ["python3 check.py"])

    def test_auto_detection_binds_to_base_and_clears_obsolete_requirements(self):
        self.assertEqual(self.scan(verify=[])["outcome"], "refused")
        red = self.commit("test_sum.py", (
            "import unittest\n"
            "class SumTest(unittest.TestCase):\n"
            "    def test_sum(self):\n"
            "        self.assertEqual(1 + 1, 3)\n"
        ))
        report = self.scan(verify=[])
        self.assertEqual(report["outcome"], "discovered", report)
        item, = report["items"]
        self.assertIn("Assertion failure in test_sum.py", item["goal"])
        (self.repo / "pytest.ini").touch()
        self.assertEqual(verified_item(self.repo, item)["verify"][0]["argv"][2], "unittest")
        green = self.commit("test_sum.py", "import unittest\nclass SumTest(unittest.TestCase):\n"
                                          "    def test_sum(self): self.assertEqual(1 + 1, 2)\n")
        self.assertEqual(load_discovered(self.repo, green), [])
        self.assertEqual(self.scan(base=red, verify=[])["items"], [item])
        result = self.scan(verify=["python3 -m unittest discover -v"])
        self.assertEqual(result["outcome"], "clean", result)
        self.assertEqual(len(result["attempts"]), 1)
        self.assertEqual(load_discovered(self.repo, red), [])
        with self.assertRaises(ValueError):
            verified_item(self.repo, item)

    def test_same_summary_but_different_failure_or_base_creates_a_new_identity(self):
        self.commit("check.py", (
            "import os\n"
            "print('FAIL test_' + os.environ['STUB_MODE'])\n"
            "print('1 failed')\n"
            "raise SystemExit(1)\n"
        ))
        first, = self.scan()["items"]
        with patch.dict(os.environ, {"STUB_MODE": "other"}):
            second, = self.scan()["items"]
        self.commit("new.txt", "revision\n")
        third, = self.scan()["items"]
        self.assertEqual(first["failureSignature"], third["failureSignature"])
        self.assertEqual(len({item["itemId"] for item in (first, second, third)}), 3)

    def test_flaky_or_environment_failures_never_create_work(self):
        self.commit("check.py", (
            "import os\n"
            "from pathlib import Path\n"
            "flag = Path(os.environ['STUB_STATE'])\n"
            "if not flag.exists():\n"
            "    flag.touch()\n"
            "    raise SystemExit(1)\n"
        ))
        result = self.scan()
        self.assertEqual(result["outcome"], "inconclusive", result)
        self.assertEqual(len(result["attempts"]), 2)
        self.assertFalse(result["items"])
        for command, limit, reason in (
            ("missing-00bot-test-executable", 5, "environment"),
            ("python3 -m synthetic_missing_package", 5, "dependencies"),
            ("python3 -m unittest discover -v", 5, "zero tests"),
            ("python3 -c 'import time; time.sleep(2)'", 0.05, "timed out"),
        ):
            with self.subTest(command=command):
                result = self.scan(verify=[command], verify_timeout=limit)
                self.assertEqual(result["outcome"], "inconclusive", result)
                self.assertIn(reason, result["reason"])
                self.assertFalse(load_discovered(self.repo, result["baseCommit"]))
                self.assertEqual(len(result["attempts"]), 1)

    def test_dependency_install_and_empty_suite_signals(self):
        for code, command, tail in (
            (1, ["pnpm", "test"], "sh: tsup: command not found"),
            (1, ["pnpm", "test"], "Local package.json exists, but node_modules missing"),
            (1, ["pnpm", "install", "--offline"], "Store unavailable"),
            (0, ["node", "--test"], "# tests 0"),
            (1, ["python3", "test.py"], "Connection refused"),
        ):
            with self.subTest(tail=tail):
                result = {"passed": code == 0, "timedOut": False, "exitCode": code, "argv": command}
                reason = verification_blocker({"result": result, "tail": tail})
                self.assertTrue(reason)
                self.assertNotIn(tail, reason)
        passed = {"passed": True, "timedOut": False, "exitCode": 0, "argv": ["go", "test", "./..."]}
        self.assertFalse(verification_blocker({"result": passed, "tail": "? a [no test files]\nok b 0.001s"}))

    def test_limits_stop_lock_and_tracked_mutations(self):
        with state.project_lock(self.repo, "outer", 60):
            self.assertEqual(self.scan()["outcome"], "refused")
            self.assertEqual(self.scan(_lock_held=True)["outcome"], "discovered")
        self.assertEqual(self.scan(max_minutes=0)["outcome"], "refused")
        self.assertEqual(self.scan(max_minutes=1e-10)["outcome"], "inconclusive")
        invalid = self.scan(verify=["python3 check.py && private-token"])
        self.assertEqual(invalid["outcome"], "refused")
        self.assertNotIn("private-token", invalid["reason"])
        self.assertEqual(self.scan(verify=["python3 -c \"open('check.py', 'w').close()\""])["outcome"], "error")
        self.assertTrue((self.repo / "check.py").read_text())
        finding = self.scan()
        (self.home / "STOP").touch()
        result = self.scan()
        self.assertEqual(result["outcome"], "stopped")
        self.assertEqual(result["attempts"], [])
        self.assertEqual(load_discovered(self.repo, finding["baseCommit"]), finding["items"])
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)

    def test_rejects_linked_manifests_and_state_in_the_project(self):
        with patch.dict(os.environ, {"ZEROBOT_HOME": str(self.repo / ".00bot")}):
            self.assertEqual(self.scan()["outcome"], "refused")
            self.assertFalse((self.repo / ".00bot").exists())
        manifest = self.tmp / "private.toml"
        manifest.write_text("[tool.pytest]\n")
        (self.repo / "pyproject.toml").symlink_to(manifest)
        state.commit_all(self.repo, "test manifest link")
        report = self.scan(verify=[])
        self.assertEqual(report["outcome"], "refused", report)
        self.assertEqual(report["attempts"], [])

    def test_manifest_errors_and_install_only_cannot_claim_passing_verification(self):
        self.commit("package.json", "[]")
        for specs in ([], ["pnpm install --offline"]):
            with self.subTest(specs=specs):
                report = self.scan(verify=specs)
                self.assertEqual(report["outcome"], "refused", report)
                self.assertEqual(report["attempts"], [])


if __name__ == "__main__":
    unittest.main()
