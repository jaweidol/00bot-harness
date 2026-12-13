"""Verify factory lesson eligibility, retrieval, privacy and concurrent persistence."""

import multiprocessing
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))

import factory_memory


BASE = "a" * 40
CANDIDATE = "b" * 40
PRIVATE = "sensitive-coral-orchard"
REVIEW = "Run acceptance checks and independent review against the same integrated candidate."


def checked(identifier, *, passed=True, timed_out=False):
    return {"id": identifier, "passed": passed, "exitCode": 0 if passed else 1, "timedOut": timed_out}


def completed_run(number=0, stack="Python"):
    return {
        "workflow": "factory", "phase": "finished", "outcome": "converged", "builderRan": True, "planOnly": False,
        "runId": f"20260101T010101Z-{number:04x}", "base": {"commit": BASE}, "candidateCommit": CANDIDATE,
        "goal": PRIVATE,
        "calls": [
            {"stage": "builder", "iteration": 1, "exitCode": 0, "timedOut": False},
            {"stage": "reviewer", "iteration": 1, "exitCode": 0, "timedOut": False},
        ],
        "iterations": [{
            "status": "approved", "review": {"approved": True, "findings": []},
            "project": {"stack": [stack, PRIVATE], "directories": [PRIVATE]},
            "checks": [checked(PRIVATE)],
            "batches": [{"tasks": [PRIVATE], "base": BASE, "head": CANDIDATE}],
        }],
    }


def add_trace(record, **evidence):
    record["iterations"].insert(-1, evidence)
    record["calls"][-1]["iteration"] = len(record["iterations"])


def concurrent_learner(workspace, start, first):
    if not start.wait(10):
        raise RuntimeError("waiting for the concurrent memory test timed out")
    for number in range(first, first + 4):
        factory_memory.learn(workspace, completed_run(number))
    factory_memory.learn(workspace, completed_run())


class FactoryMemoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enter_temporary_directory())
        self.state = self.root / "state ? #"
        env = patch.dict(os.environ, {"ZEROBOT_HOME": str(self.state)})
        env.start()
        self.addCleanup(env.stop)
        self.source = self.root / f"source-{PRIVATE}"
        self.target = self.root / "target"
        self.database = self.state / "factory-memory.sqlite3"

    def enter_temporary_directory(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return directory.name

    def test_requires_finished_converged_candidate_with_checks_and_review(self):
        accepted = completed_run()

        def without_checks(record):
            record["iterations"][-1]["checks"] = []

        def failed_check(record):
            record["iterations"][-1]["checks"] = [checked("test", passed=False)]

        def rejected_review(record):
            record["iterations"][-1]["review"] = {"approved": False, "findings": [PRIVATE]}

        def different_candidate(record):
            record["iterations"][-1]["batches"][-1]["head"] = "c" * 40

        for change in (
            lambda record: record.update(outcome="failed"),
            lambda record: record.update(workflow="autopilot"),
            lambda record: record.update(phase="reviewing"),
            lambda record: record.update(planOnly=True),
            lambda record: record.update(candidateCommit=BASE),
            lambda record: record["calls"].pop(),
            lambda record: record["calls"][-1].update(timedOut=True),
            without_checks, failed_check, rejected_review, different_candidate,
        ):
            record = deepcopy(accepted)
            change(record)
            self.assertEqual(factory_memory.learn(self.source, record), 0, record)
        self.assertFalse(self.state.exists())
        self.assertEqual(factory_memory.learn(self.source, accepted), 1)

    def test_reuses_matching_successful_trace_once_and_only_across_projects(self):
        record = completed_run()
        add_trace(record, status="verification-failed", checks=[checked(PRIVATE, passed=False)])
        add_trace(record, status="changes-requested", review={"approved": False, "findings": [PRIVATE]})
        self.assertEqual(factory_memory.learn(self.source, record), 3)
        self.assertEqual(factory_memory.learn(self.source, record), 0)
        self.assertEqual(factory_memory.recall(self.source, {"stack": ["Python"]}, "fix and review"), [])

        advice = factory_memory.recall(self.target, {"stack": ["Python"]}, "修复回归和审查")
        self.assertEqual(len(advice), 3)
        self.assertIn("reproduction evidence", advice[0])
        self.assertIn("review findings", advice[1])
        self.assertEqual(advice[2], REVIEW)
        self.assertEqual(factory_memory.recall(self.target, {}, "Update the footer copy"), [REVIEW])
        self.assertNotIn(PRIVATE.encode(), self.database.read_bytes())
        self.assertNotIn(str(self.source).encode(), self.database.read_bytes())
        self.assertNotIn(record["runId"].encode(), self.database.read_bytes())
        self.assertNotIn(CANDIDATE.encode(), self.database.read_bytes())

    def test_ranks_matching_stack_then_distinct_projects(self):
        conflict = completed_run(stack="Rust")
        add_trace(conflict, status="conflict")
        for number in range(5):
            record = deepcopy(conflict)
            record["runId"] = f"20260101T010101Z-{number:04x}"
            factory_memory.learn(self.root / f"rust-{number % 2}", record)

        parallel = completed_run(stack="Python")
        parallel["iterations"][-1]["batches"][-1]["tasks"] = ["alpha", "beta"]
        factory_memory.learn(self.source, parallel)

        goal = "Run two tasks in parallel"
        self.assertTrue(factory_memory.recall(self.target, {"stack": ["Python"]}, goal)[0].startswith("Run tasks"))
        self.assertTrue(factory_memory.recall(self.target, {"stack": ["Rust"]}, goal)[0].startswith("When parallel"))
        self.assertTrue(factory_memory.recall(self.target, {}, goal)[0].startswith("When parallel"))

    def test_extracts_contract_order_and_multiple_checks(self):
        record = completed_run()
        final = record["iterations"][-1]
        final["plan"] = {"architecture": "Define API request and response types", "tasks": [
            {"id": "schema", "dependsOn": []}, {"id": "client", "dependsOn": ["schema"]},
        ]}
        final["checks"].append(checked("second"))
        self.assertEqual(factory_memory.learn(self.source, record), 3)
        advice = factory_memory.recall(self.target, {"stack": ["Python"]}, "Verify the frontend API")
        self.assertTrue(advice[0].startswith("Implement shared contracts"))
        self.assertTrue(advice[1].startswith("Give each acceptance check"))

    def test_storage_never_supplies_returned_text(self):
        self.assertEqual(factory_memory.recall(self.target, {}, "review"), [])
        self.assertFalse(self.state.exists())
        factory_memory.learn(self.source, completed_run())
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("ALTER TABLE successful_runs ADD COLUMN advice TEXT")
            connection.execute("UPDATE successful_runs SET advice = ?, stack = ?", (PRIVATE, PRIVATE))
        advice = factory_memory.recall(self.target, {"stack": [PRIVATE]}, "review")
        self.assertEqual(advice, [REVIEW])

    def test_reports_invalid_storage_with_fixed_message(self):
        self.database.mkdir(parents=True)
        with self.assertRaisesRegex(factory_memory.MemoryUnavailable, "regular state file"):
            factory_memory.recall(self.target, {}, "review")
        with self.assertRaisesRegex(factory_memory.MemoryUnavailable, "regular state file"):
            factory_memory.learn(self.source, completed_run())

    def test_concurrent_writers_preserve_all_distinct_runs(self):
        context = multiprocessing.get_context("spawn")
        start = context.Event()
        writers = [context.Process(target=concurrent_learner, args=(self.source, start, first))
                   for first in (1, 5, 9, 13)]
        try:
            for writer in writers:
                writer.start()
            start.set()
            for writer in writers:
                writer.join(15)
                self.assertEqual(writer.exitcode, 0)
        finally:
            for writer in writers:
                if writer.is_alive():
                    writer.terminate()
                    writer.join()
        with closing(sqlite3.connect(self.database)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM successful_runs").fetchone(), (17,))


if __name__ == "__main__":
    unittest.main()
