"""Regression tests for the shared TRY / KEEP lessons ledger."""

import multiprocessing
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import harness
from runtime_fixture import IsolatedFleetTestCase


def record_observations(start, repetitions):
    start.wait(10)
    for _ in range(repetitions):
        harness.record_lesson("shop", "Check checkout", "Observed on shop")


class LessonLedgerTests(IsolatedFleetTestCase):
    def test_only_the_complete_normalized_rule_matches(self):
        harness.record_lesson("alpha", "Check checkout first", "Check checkout")
        harness.record_lesson("beta", "Check checkout", "Another observation")
        self.assertEqual(harness.get_keep_lessons(), [])
        result = harness.record_lesson("gamma", " CHECK\tCheckout  ", "Probe passed")
        self.assertEqual(result["action"], "promoted_to_KEEP")
        self.assertEqual(len(harness.list_lessons()), 2)
        promoted, = harness.get_keep_lessons()
        self.assertEqual(promoted["rule"], "Check checkout")
        self.assertEqual(promoted["bot"], "beta, gamma")
        self.assertIn("Another observation", promoted["evidence"])
        self.assertIn("Probe passed", promoted["evidence"])

    def test_repetition_counts_survive_promotion_and_later_observations(self):
        harness.record_lesson("alpha", "Prüfe Straße", "Initial observation")
        harness.record_lesson("alpha", "PRÜFE STRASSE", "Repeated observation")
        entry, = harness.list_lessons()
        self.assertEqual(entry["status"], "TRY")
        self.assertIn("(×2)", entry["evidence"])
        harness.record_lesson("beta", "Prüfe Straße", "Won a probe")
        harness.record_lesson("alpha", "Prüfe Straße", "Observed again", allow_promotion=False)
        entry, = harness.list_lessons()
        self.assertEqual(entry["status"], "KEEP")
        self.assertEqual(entry["bot"], "alpha, beta")
        self.assertIn("Initial observation", entry["evidence"])
        self.assertIn("Won a probe", entry["evidence"])
        self.assertIn("(×4)", entry["evidence"])

    def test_failure_observations_do_not_promote_until_a_second_bot_wins(self):
        for bot in ("alpha", "beta", "beta"):
            harness.record_lesson(bot, "Check checkout", f"Failure on {bot}", allow_promotion=False)
        self.assertEqual(harness.get_keep_lessons(), [])
        harness.record_lesson("alpha", "Check checkout", "First bot passed")
        self.assertEqual(harness.get_keep_lessons(), [])
        result = harness.record_lesson("beta", "Check checkout", "Second bot passed")
        self.assertEqual(result["action"], "promoted_to_KEEP")
        entry, = harness.list_lessons()
        self.assertEqual(entry["status"], "KEEP")
        self.assertIn("Failure on beta", entry["evidence"])
        self.assertIn("Second bot passed", entry["evidence"])

    def test_updates_legacy_rows_without_losing_notes_or_breaking_the_table(self):
        path = harness.get_lessons_path()
        with path.open("a", encoding="utf-8") as ledger:
            ledger.write("Manual note\n")
            ledger.write("| 2025-01-01 | TRY | alpha | Check Date --- carefully | First |\n")
            ledger.write("| 2025-01-02 | TRY | alpha | Check Date --- carefully | Second |\n")
        harness.record_lesson("alpha", "Check Date --- carefully", "Third")
        harness.record_lesson("beta", "Check A | B", "Passed | OK\nStill one row", "KEEP")
        first, second = harness.list_lessons()
        self.assertEqual(first["date"], "2025-01-01")
        self.assertIn("First", first["evidence"])
        self.assertIn("Second", first["evidence"])
        self.assertIn("(×3)", first["evidence"])
        self.assertIn("Manual note\n", path.read_text(encoding="utf-8"))
        self.assertEqual(second["status"], "KEEP")
        self.assertEqual(second["rule"], "Check A | B")
        self.assertEqual(second["evidence"], "Passed | OK Still one row")

    def test_failed_atomic_replacement_preserves_prior_evidence(self):
        harness.record_lesson("alpha", "Check checkout", "First")
        path = harness.get_lessons_path()
        before = path.read_bytes()
        with patch("os.replace", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                harness.record_lesson("beta", "Check checkout", "Probe passed")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(harness.get_keep_lessons(), [])

    def test_concurrent_writers_share_the_same_ledger(self):
        context = multiprocessing.get_context("spawn")
        start = context.Event()
        writers = [context.Process(target=record_observations, args=(start, 8)) for _ in range(4)]
        for writer in writers:
            writer.start()
        start.set()
        for writer in writers:
            writer.join(15)
            if writer.is_alive():
                writer.terminate()
                writer.join()
            self.assertEqual(writer.exitcode, 0)
        entry, = harness.list_lessons()
        self.assertIn("(×32)", entry["evidence"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
