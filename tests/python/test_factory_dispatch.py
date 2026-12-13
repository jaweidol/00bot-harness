"""Exercise the local factory dispatcher against temporary queues and offline runners."""

from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_runners
import autopilot_state as state
import factory
import factory_dispatch
import tick
import work_queue
from test_autopilot import AutopilotTestBase, git
from test_factory import plan, turn


def result(outcome="converged", cost=None):
    return {"runId": state.new_run_id(), "outcome": outcome, "costUsd": cost}


class FactoryDispatchTests(AutopilotTestBase):
    def setUp(self):
        super().setUp()
        self.dispatch = factory_dispatch.FactoryDispatch({"model": "local", "verify": ["python3 check.py"]})

    def enqueue(self, key, goal="Write a marker"):
        state.write_json_atomic(self.repo / ".00bot" / "queue" / f"{key}.json", {
            "schemaVersion": 1, "id": key, "goal": goal,
            "verify": [{"id": "check", "argv": ["python3", "check.py"]}],
        })

    def request(self, action="auto"):
        items = [{"itemId": item["itemId"], "digest": item["digest"]} for item in work_queue.load_queue(self.repo)]
        data = {"action": action, "requestId": "test", **items[0]}
        if action == "auto":
            data["items"] = items
        return data

    def finish(self, workspace=None):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status = self.dispatch.status(workspace or self.repo)
            if not status["running"]:
                self.assertFalse(status["locked"])
                return status
            time.sleep(0.01)
        self.fail("Factory worker did not finish")

    def test_status_distinguishes_live_lock_from_stale_metadata_without_writing(self):
        self.assertFalse(self.dispatch.status(self.repo)["locked"])
        self.assertFalse(self.home.exists())
        request = {"action": "run", "goal": "Do the work", "requestId": "first"}
        with state.project_lock(self.repo, "cli", 30) as path:
            self.assertTrue(self.dispatch.status(self.repo)["locked"])
            with self.assertRaises(state.LockHeld):
                self.dispatch.action(self.repo, request)
        stale = path.read_bytes()
        self.assertFalse(self.dispatch.status(self.repo)["locked"])
        self.assertEqual(path.read_bytes(), stale)

    def test_one_worker_per_project_and_durable_request_deduplication(self):
        other = self.make_repo("other")
        started = threading.Event()
        release = threading.Event()

        def run(workspace, **options):
            if workspace == self.repo.resolve():
                started.set()
                release.wait(5)
            return result()

        data = {"action": "run", "goal": "Write a marker", "requestId": "same", "model": "ignored",
                "base": "other", "verify": ["ignored"], "workspace": "ignored"}
        with patch.object(factory, "run_factory", side_effect=run) as runner:
            try:
                self.assertTrue(self.dispatch.action(self.repo, data)["running"])
                self.assertTrue(started.wait(3))
                self.assertTrue(self.dispatch.status(self.repo)["locked"])
                self.assertTrue(self.dispatch.action(self.repo, data)["duplicate"])
                with self.assertRaises(RuntimeError):
                    self.dispatch.action(self.repo, {**data, "requestId": "second"})
                self.dispatch.action(other, data)
                self.assertEqual(self.finish(other)["outcome"], "converged")
            finally:
                release.set()
                self.finish()
            restarted = factory_dispatch.FactoryDispatch({})
            self.assertTrue(restarted.action(self.repo, data)["duplicate"])
            with self.assertRaises(RuntimeError):
                restarted.action(self.repo, {**data, "goal": "Something else"})
            self.assertEqual(runner.call_count, 2)
            options = runner.call_args_list[0].kwargs
            self.assertEqual(options["verify"], ["python3 check.py"])
            self.assertEqual(options["model"], "local")
            self.assertNotIn("base", options)

    def test_pause_during_planning_stops_at_safe_point_and_preserves_external_stops(self):
        self.enqueue("first")
        self.enqueue("second")

        def pause(**kwargs):
            self.dispatch.action(self.repo, {"action": "pause"})
            return turn(plan("write"))

        with patch.object(agent_runners, "run_observer", side_effect=pause), \
                patch.object(agent_runners, "run_round") as builder:
            self.dispatch.action(self.repo, self.request())
            status = self.finish()
            self.assertTrue(status["paused"])
            self.assertIsNone(status["stop"])
            self.assertEqual(status["outcome"], "stopped")
            self.assertIsNone(tick.run_tick(self.repo, factory=True))
            builder.assert_not_called()
        self.assertEqual(work_queue.read_items(self.repo), {})
        self.assertEqual(self.branches(), ["main"])
        self.assertTrue(factory_dispatch.FactoryDispatch({}).status(self.repo)["paused"])
        for marker in (self.home / "STOP", self.repo / ".00bot" / "STOP"):
            marker.write_text("user-owned")
            status = self.dispatch.action(self.repo, {"action": "resume"})
            self.assertFalse(status["paused"])
            self.assertTrue(status["stop"])
            self.assertEqual(marker.read_text(), "user-owned")
            with self.assertRaises(RuntimeError):
                self.dispatch.action(self.repo, {**self.request(), "requestId": "another"})

    def test_start_checks_priority_and_digest_and_does_not_replay_failures(self):
        self.enqueue("second")
        stale = self.request("start")
        self.enqueue("first")
        with patch.object(factory, "run_factory", return_value=result("failed")) as runner:
            with self.assertRaisesRegex(RuntimeError, "Queue changed"):
                self.dispatch.action(self.repo, stale)
            stale = self.request("start")
            self.enqueue("first", "Updated goal")
            with self.assertRaisesRegex(RuntimeError, "Queue changed"):
                self.dispatch.action(self.repo, stale)
            data = self.request("start")
            self.dispatch.action(self.repo, data)
            self.assertEqual(self.finish()["outcome"], "failed")
            self.assertTrue(self.dispatch.action(self.repo, data)["duplicate"])
            runner.assert_called_once()
        history = work_queue.read_items(self.repo)
        self.assertEqual(list(history), ["queue:first"])
        self.assertEqual(history["queue:first"]["attempts"], 1)

    def test_auto_parks_failures_and_ignores_unconfirmed_tail(self):
        self.enqueue("first")
        self.enqueue("second")
        data = self.request()
        self.enqueue("third")
        replies = [result("failed") for _ in range(work_queue.MAX_CONSECUTIVE_FAILURES)] + [result()]
        with patch.object(factory, "run_factory", side_effect=replies) as runner:
            self.dispatch.action(self.repo, data)
            status = self.finish()
            self.assertEqual(status["attempts"], len(replies))
            self.assertEqual(runner.call_count, len(replies))
        history = work_queue.read_items(self.repo)
        self.assertEqual(history["queue:first"]["status"], "blocked")
        self.assertEqual(history["queue:second"]["status"], "done")
        self.assertNotIn("queue:third", history)

    def test_auto_rechecks_queue_under_lock_after_every_attempt(self):
        self.enqueue("first")
        self.enqueue("second")

        def change(**kwargs):
            self.enqueue("second", "Different task")
            return result()

        with patch.object(factory, "run_factory", side_effect=change) as runner:
            self.dispatch.action(self.repo, self.request())
            status = self.finish()
            self.assertEqual(status["outcome"], "refused")
            self.assertIn("Queue changed", status["reason"])
            runner.assert_called_once()
        self.assertEqual(list(work_queue.read_items(self.repo)), ["queue:first"])

    def test_auto_stops_on_refusal_and_shutdown(self):
        self.enqueue("first")
        self.enqueue("second")
        with patch.object(factory, "run_factory", return_value=result("refused")) as runner:
            self.dispatch.action(self.repo, self.request())
            self.assertEqual(self.finish()["outcome"], "refused")
            runner.assert_called_once()

        def close(**kwargs):
            self.dispatch.close()
            return result()

        with patch.object(factory, "run_factory", side_effect=close) as runner:
            self.dispatch.action(self.repo, {**self.request(), "requestId": "again"})
            self.assertEqual(self.finish()["outcome"], "stopped")
            runner.assert_called_once()
        self.assertNotIn("queue:second", work_queue.read_items(self.repo))

    def test_auto_stops_between_items_when_global_stop_appears(self):
        self.enqueue("first")
        self.enqueue("second")

        def stop(**kwargs):
            (self.home / "STOP").touch()
            return result()

        with patch.object(factory, "run_factory", side_effect=stop) as runner:
            self.dispatch.action(self.repo, self.request())
            status = self.finish()
            self.assertEqual(status["outcome"], "stopped")
            self.assertEqual(status["stop"], "$ZEROBOT_HOME/STOP")
            runner.assert_called_once()
        self.assertEqual(list(work_queue.read_items(self.repo)), ["queue:first"])

    def test_failed_thread_start_releases_lock_and_allows_retry(self):
        data = {"action": "run", "goal": "Write a marker", "requestId": "retry"}
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("unavailable")):
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                self.dispatch.action(self.repo, data)
        self.assertFalse(self.dispatch.status(self.repo)["locked"])
        with patch.object(factory, "run_factory", return_value=result()) as runner:
            self.dispatch.action(self.repo, data)
            self.assertEqual(self.finish()["outcome"], "converged")
            runner.assert_called_once()

    def test_auto_shares_limits_and_stops_if_cost_is_missing(self):
        for key in ("first", "second", "third"):
            self.enqueue(key)
        self.dispatch = factory_dispatch.FactoryDispatch({"budget_usd": 0.3, "max_minutes": 1})
        with patch.object(factory, "run_factory", side_effect=[result(cost=0.1), result()]) as runner:
            self.dispatch.action(self.repo, self.request())
            self.assertEqual(self.finish()["outcome"], "limit")
            first, second = runner.call_args_list
            self.assertEqual(first.kwargs["budget_usd"], 0.3)
            self.assertEqual(second.kwargs["budget_usd"], 0.2)
            self.assertLess(second.kwargs["max_minutes"], 1)
        self.assertNotIn("queue:third", work_queue.read_items(self.repo))

    def test_auto_has_a_finite_attempt_cap(self):
        for index in range(factory_dispatch.MAX_AUTO_ATTEMPTS + 1):
            self.enqueue(f"item-{index:02d}")
        with patch.object(factory, "run_factory", side_effect=lambda **kwargs: result()) as runner:
            self.dispatch.action(self.repo, self.request())
            self.assertEqual(self.finish()["outcome"], "limit")
            self.assertEqual(runner.call_count, factory_dispatch.MAX_AUTO_ATTEMPTS)

    def test_auto_stops_when_first_run_consumes_budget(self):
        self.enqueue("first")
        self.enqueue("second")
        self.dispatch = factory_dispatch.FactoryDispatch({"budget_usd": 0.15})
        with patch.object(factory, "run_factory", return_value=result(cost=0.15)) as runner:
            self.dispatch.action(self.repo, self.request())
            self.assertEqual(self.finish()["outcome"], "limit")
            runner.assert_called_once()

    def test_rework_uses_trusted_contract_and_leaves_queue_history_alone(self):
        self.enqueue("first")
        item, = work_queue.load_queue(self.repo)
        data = {
            "action": "rework", "goal": "Complete previous work", "requestId": "again",
            "base": git(self.repo, "rev-parse", "HEAD"), "parent_run_id": state.new_run_id(), "item": item,
        }
        with patch.object(factory, "run_factory", return_value=result()) as runner:
            with self.assertRaises(ValueError):
                self.dispatch.action(self.repo, {**data, "base": "main"})
            self.dispatch.action(self.repo, data)
            self.assertEqual(self.finish()["outcome"], "converged")
            self.assertTrue(self.dispatch.action(self.repo, data)["duplicate"])
            runner.assert_called_once()
            for key in ("goal", "base", "parent_run_id", "item"):
                self.assertEqual(runner.call_args.kwargs[key], data[key])
        self.assertEqual(work_queue.read_items(self.repo), {})


if __name__ == "__main__":
    unittest.main()
