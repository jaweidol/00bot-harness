"""Exercise the public evolution loop with isolated Git and an offline Codex stub."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tarfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import autopilot_state as state
import work_queue
from test_autopilot import AutopilotTestBase, git


CODEX = r"""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
if args == ["--version"]:
    print("codex-cli offline")
    sys.exit(0)

prompt = args[-1]
stage = prompt.splitlines()[0].removeprefix("00bot factory ")
mode = os.environ["STUB_MODE"]
assert args[0] == "exec" and "--json" in args
assert Path(args[args.index("--cd") + 1]).resolve() == Path.cwd()
assert args[args.index("--sandbox") + 1] == ("workspace-write" if stage == "builder" else "read-only")
model = args[args.index("--model") + 1]
state = Path(os.environ["STUB_STATE"])
state.mkdir(parents=True, exist_ok=True)
with (state / "argv.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps({"stage": stage, "model": model}) + "\n")

if stage == "planner":
    assert ("Add a completion marker" if mode == "queue-regression" else "failed twice") in prompt
    result = {
        "requirements": ["Return the correct completion count"],
        "architecture": "Keep the count in the existing module.",
        "tasks": [{"id": "count", "role": "developer", "goal": "Correct the completion count", "dependsOn": []}],
    }
elif stage == "builder":
    assert "count (developer)" in prompt
    path = Path("runtime/harness.py") if Path("runtime/harness.py").exists() else Path("count.py")
    if mode == "queue-regression":
        assert path.read_bytes() == b"TOTAL = 6\n"
        path.write_bytes(b"TOTAL = 5\n")
        Path("fixed.txt").write_text("done\n", encoding="utf-8")
    elif mode != "no-fix":
        assert path.read_bytes() == b"TOTAL = 5\n"
        path.write_bytes(b"TOTAL = 6\n")
    if mode == "change-check":
        with Path("check.py").open("a", encoding="utf-8") as script:
            script.write("# Candidate changed the verification script.\n")
    result = {"summary": "Corrected the count"}
elif stage == "reviewer":
    assert "passed=True" in prompt and "TOTAL = 6" in prompt
    result = {"approved": True, "findings": []}
else:
    sys.exit("Unexpected factory stage: " + stage)

Path(args[args.index("-o") + 1]).write_text(json.dumps(result), encoding="utf-8")
print(json.dumps({"type": "thread.started", "thread_id": "offline-" + str(os.getpid())}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 2}}))
"""


class FactoryEvolveCliTests(AutopilotTestBase):
    def setUp(self):
        super().setUp()
        stub = self.bin / "codex"
        stub.write_text(CODEX, encoding="utf-8")
        stub.chmod(0o755)
        self.source = "count.py"
        self.commit_fixture()

    def commit_fixture(self):
        (self.repo / self.source).write_bytes(b"TOTAL = 5\n")
        (self.repo / "check.py").write_text(
            f"import runpy\nassert runpy.run_path({self.source!r})['TOTAL'] == 6, 'Incorrect count'\n",
            encoding="utf-8",
        )
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "--quiet", "-m", "Add reproducible count check")

    def identify_bot_fixture(self):
        self.source = "runtime/harness.py"
        (self.repo / "runtime").mkdir()
        (self.repo / "runtime" / "factory.py").write_text("# Synthetic factory\n", encoding="utf-8")
        (self.repo / "package.json").write_text('{"name":"00bot-harness"}\n', encoding="utf-8")
        self.commit_fixture()

    def cli(self, *args):
        return subprocess.run(
            ["node", str(ROOT / "bin" / "00bot.js"), *args, "--workspace", "."],
            cwd=self.repo, capture_output=True, text=True, timeout=45,
        )

    def launch(self, *args):
        return self.cli(
            "evolve", "--runner", "codex", "--core-model", "high", "--fast-model", "low",
            "--verify", "python3 check.py", *args,
        )

    def evolve(self, *args):
        result = self.launch(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def assert_reproduced(self, report, base):
        discovery = report["discovery"]
        self.assertEqual(discovery["outcome"], "discovered")
        self.assertEqual(discovery["baseCommit"], base)
        first, second = discovery["attempts"]
        self.assertFalse(first[0]["passed"])
        self.assertFalse(second[0]["passed"])
        self.assertEqual(first[0]["failureSignature"], second[0]["failureSignature"])
        self.assertRegex(first[0]["failureSignature"], r"^sha256:[a-f0-9]{64}$")
        self.assertNotIn("argv", first[0])

    def test_two_cycles_discover_repair_deliver_and_leave_no_duplicate_dispatch(self):
        base = git(self.repo, "rev-parse", "HEAD")
        delivered, clean = self.evolve(
            "--every", "1s", "--cycles", "2", "--merge-branch", "main", "--deploy-local",
            "--health", "python3 check.py", "--release-local",
        )
        self.assertEqual((delivered["outcome"], clean["outcome"]), ("delivered", "clean"))
        self.assert_reproduced(delivered, base)
        commit = delivered["candidateCommit"]
        self.assertNotEqual(commit, base)
        self.assertEqual(delivered["baseCommit"], base)
        self.assertEqual(clean["baseCommit"], commit)
        self.assertEqual(clean["discovery"]["outcome"], "clean")
        self.assertEqual(git(self.repo, "rev-parse", "main"), commit)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(git(self.repo, "diff", "--name-only", base, commit), self.source)
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)

        receipt = delivered["delivery"]
        self.assertTrue(receipt["merged"] and receipt["deployed"] and receipt["released"])
        project = state.project_dir(self.repo)
        receipt_path = project / "runs" / delivered["runId"] / "delivery.json"
        self.assertEqual(json.loads(receipt_path.read_text(encoding="utf-8")), receipt)
        active = json.loads((project / "deployments" / "active.json").read_text(encoding="utf-8"))
        self.assertEqual(active["candidateCommit"], commit)
        self.assertTrue(active["health"][0]["passed"])
        self.assertEqual((self.home / active["path"] / self.source).read_bytes(), b"TOTAL = 6\n")
        release = receipt["release"]
        archive = self.home / release["archive"]
        self.assertEqual(release["version"], commit)
        self.assertEqual(release["sha256"], hashlib.sha256(archive.read_bytes()).hexdigest())
        with tarfile.open(archive) as bundle:
            self.assertEqual(bundle.extractfile(self.source).read(), b"TOTAL = 6\n")

        self.assertEqual(self.stub_calls(), [
            {"stage": "planner", "model": "high"}, {"stage": "builder", "model": "low"},
            {"stage": "reviewer", "model": "high"},
        ])
        item, = work_queue.read_items(self.repo).values()
        self.assertEqual((item["status"], item["attempts"], item["lastRunId"]), ("done", 1, delivered["runId"]))

    def test_scan_only_reproduces_failure_without_dispatch_or_delivery(self):
        before = self.snapshot()
        report, = self.evolve("--scan-only")
        self.assertEqual(report["outcome"], "discovered")
        self.assert_reproduced(report, before["head"])
        self.assertEqual(self.stub_calls(), [])
        self.assertEqual(work_queue.read_items(self.repo), {})
        self.assertEqual(self.snapshot(), before)

    def test_local_deployment_requires_explicit_merge_branch(self):
        before = self.snapshot()
        result = self.launch("--deploy-local")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("--merge-branch", result.stdout + result.stderr)
        self.assertEqual(self.stub_calls(), [])
        self.assertEqual(self.snapshot(), before)

    def test_self_upgrade_delivers_only_after_repeatable_baseline_and_candidate_evaluation(self):
        self.identify_bot_fixture()
        base = git(self.repo, "rev-parse", "HEAD")
        report, = self.evolve("--self-upgrade", "--merge-branch", "main", "--release-local")
        self.assertEqual(report["outcome"], "delivered")
        self.assert_reproduced(report, base)
        evaluation = report["evaluation"]
        self.assertEqual((evaluation["status"], evaluation["approved"]), ("improved", True))
        self.assertEqual(evaluation["baseCommit"], base)
        self.assertEqual(evaluation["candidateCommit"], report["candidateCommit"])
        self.assertEqual([attempt[0]["passed"] for attempt in evaluation["baseline"]["attempts"]], [False, False])
        self.assertEqual([attempt[0]["passed"] for attempt in evaluation["candidate"]["attempts"]], [True, True])
        self.assertEqual(git(self.repo, "rev-parse", "main"), report["candidateCommit"])
        self.assertTrue(report["delivery"]["released"])

    def test_self_upgrade_with_changed_verification_cannot_deliver(self):
        self.identify_bot_fixture()
        os.environ["STUB_MODE"] = "change-check"
        before = self.snapshot()
        result = self.launch(
            "--self-upgrade", "--max-iterations", "1", "--merge-branch", "main", "--deploy-local", "--release-local",
        )
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        report, = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(report["outcome"], "failed")
        self.assertEqual([call["stage"] for call in self.stub_calls()], ["planner", "builder"])
        self.assertEqual(self.snapshot(), before)
        project = state.project_dir(self.repo)
        self.assertFalse((project / "deployments" / "active.json").exists())
        self.assertFalse((project / "releases").exists())

    def test_deliver_rejects_self_upgrade_without_its_evaluation_record(self):
        self.identify_bot_fixture()
        before = self.snapshot()
        report, = self.evolve("--self-upgrade")
        self.assertEqual(report["outcome"], "converged")
        self.assertTrue(report["evaluation"]["approved"])
        self.assertEqual(self.snapshot(), before)

        project = state.project_dir(self.repo)
        journal = project / "runs" / report["runId"]
        (journal / "evaluation.json").unlink()
        result = self.cli("deliver", "--run-id", report["runId"], "--merge-branch", "main", "--release-local")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("reproducible improvement", result.stdout + result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((journal / "delivery.json").exists())
        self.assertFalse((project / "releases").exists())

    def test_queue_candidate_must_pass_project_and_item_checks(self):
        (self.repo / self.source).write_bytes(b"TOTAL = 6\n")
        queue = self.repo / ".00bot" / "queue"
        queue.mkdir(parents=True)
        (queue / "marker.json").write_text(json.dumps({
            "schemaVersion": 1, "id": "marker", "goal": "Add a completion marker",
            "verify": [{"id": "marker", "argv": ["python3", "queue_check.py"]}],
        }), encoding="utf-8")
        (self.repo / "queue_check.py").write_text(
            "from pathlib import Path\nassert Path('fixed.txt').read_text() == 'done\\n'\n", encoding="utf-8",
        )
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "--quiet", "-m", "Queue a marker on a healthy baseline")
        before = self.snapshot()
        os.environ["STUB_MODE"] = "queue-regression"

        result = self.launch("--max-iterations", "1", "--merge-branch", "main", "--deploy-local", "--release-local")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        report, = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual((report["outcome"], report["itemId"]), ("failed", "queue:marker"))
        self.assertEqual(report["discovery"]["outcome"], "clean")
        iteration, = self.record(report)["iterations"]
        self.assertEqual({step["id"]: step["passed"] for step in iteration["checks"]}, {"step-1": False, "marker": True})
        self.assertEqual([call["stage"] for call in self.stub_calls()], ["planner", "builder"])
        self.assertEqual(self.snapshot(), before)
        self.assertNotIn("delivery", report)

    def test_clean_self_upgrade_requires_measurable_benchmark_before_dispatch(self):
        self.identify_bot_fixture()
        os.environ["STUB_MODE"] = "no-fix"
        failed = self.launch("--max-iterations", "1")
        self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
        prior, = [json.loads(line) for line in failed.stdout.splitlines()]
        self.assertEqual(prior["outcome"], "failed")
        prior_calls = self.stub_calls()
        self.assertEqual([call["stage"] for call in prior_calls], ["planner", "builder"])
        (self.repo / self.source).write_bytes(b"TOTAL = 6\n")
        git(self.repo, "commit", "--quiet", "-am", "Fix the count outside the factory")
        before = self.snapshot()

        result = self.launch("--self-upgrade", "--merge-branch", "main", "--release-local")
        report, = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(report["outcome"], "blocked")
        self.assertEqual(report["discovery"]["outcome"], "clean")
        self.assertIsNotNone(report["assessment"]["item"])
        self.assertIn("00BOT_METRICS", report["reason"])
        self.assertEqual(self.stub_calls(), prior_calls)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
