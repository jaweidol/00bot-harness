"""Offline CLI tests for independent planning and review sessions."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))

import agent_runners


STUB = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import json
    import sys
    import time
    from pathlib import Path

    directory = Path(__file__).parent
    args = sys.argv[1:]
    with (directory / "calls.jsonl").open("a") as log:
        print(json.dumps(args), file=log)
    response = json.loads((directory / "response.json").read_text(encoding="utf-8"))
    time.sleep(response.get("delay", 0))
    if "message" in response:
        target = Path(args[args.index("-o") + 1])
        target.write_bytes(response["message"].encode("utf-8"))
    for event in response.get("events", []):
        print(json.dumps(event))
    print(response.get("error", ""), file=sys.stderr)
    raise SystemExit(response.get("status", 0))
    """
)


class ObserverTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="00bot-observer-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.worktree = self.root / "project"
        self.worktree.mkdir()
        self.scratch = self.root / "scratch"
        for runner in ("codex", "claude"):
            binary = self.root / runner
            binary.write_text(STUB, encoding="utf-8")
            binary.chmod(0o755)
        (self.root / "python3").symlink_to(sys.executable)
        environment = patch.dict(os.environ, {"PATH": str(self.root)})
        environment.start()
        self.addCleanup(environment.stop)

    def observe(self, runner: str, response: dict, **options) -> dict:
        (self.root / "response.json").write_text(json.dumps(response), encoding="utf-8")
        return agent_runners.run_observer(
            runner=runner, worktree=self.worktree, scratch_dir=self.scratch,
            brief="--review the change", timeout_sec=options.pop("timeout_sec", 5), **options,
        )

    def last_call(self) -> list:
        return json.loads((self.root / "calls.jsonl").read_text().splitlines()[-1])

    def test_codex_read_only_output_file_and_event_fallback(self) -> None:
        events = [
            {"type": "thread.started", "thread_id": "review-1"},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "event"}},
            {"type": "turn.completed", "usage": {"input_tokens": 14, "cached_input_tokens": 6, "output_tokens": 7}},
        ]
        text = "  " + "审" * 21844 + "\r\n"
        result = self.observe("codex", {"events": events, "message": text}, model="observer")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["summary"], text)
        self.assertEqual(result["session_id"], "review-1")
        self.assertEqual(result["usage"]["totalTokens"], 21)
        self.assertEqual(result["usage"]["cacheReadTokens"], 6)
        self.assertIsNone(result["cost_usd"])
        args = self.last_call()
        self.assertEqual(args[:5], ["exec", "--cd", str(self.worktree), "--sandbox", "read-only"])
        self.assertIn("--json", args)
        self.assertIn("--ephemeral", args)
        self.assertIn('approval_policy="never"', args)
        self.assertNotIn("--ignore-user-config", args)
        self.assertNotIn("resume", args)
        self.assertEqual(args[-4:], ["--model", "observer", "--", "--review the change"])
        self.assertFalse(Path(args[args.index("-o") + 1]).exists())
        result = self.observe("codex", {"events": events})
        self.assertEqual(result["summary"], "event")
        events.append({"type": "turn.failed"})
        failed = self.observe("codex", {"events": events, "message": "stale"})
        self.assertNotEqual(failed["exit_code"], 0)
        self.assertNotEqual(failed["summary"], "stale")
        self.assertEqual(list(self.worktree.iterdir()), [])

    def test_codex_usage_limit_is_classified_without_retaining_provider_details(self) -> None:
        event = {"type": "turn.failed", "error": {"message": "You’ve hit your usage limit. private details"}}
        result = self.observe("codex", {"events": [event], "status": 1})
        self.assertTrue(result.get("usage_limit"))
        self.assertNotIn("private details", json.dumps(result))
        event["error"]["message"] = "connection closed"
        self.assertFalse(self.observe("codex", {"events": [event], "status": 1}).get("usage_limit"))

    def test_claude_tool_allowlist_and_precise_budget(self) -> None:
        text = json.dumps({"plan": ["review"] * 500})
        payload = {
            "type": "result", "subtype": "success", "session_id": "plan-1", "total_cost_usd": 0.005,
            "result": text, "usage": {"input_tokens": 2, "cache_read_input_tokens": 3, "output_tokens": 5},
        }
        result = self.observe("claude", {"events": [payload]}, budget_usd=0.005, model="observer")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["session_id"], "plan-1")
        self.assertEqual(result["summary"], text)
        self.assertEqual(result["cost_usd"], 0.005)
        self.assertFalse(result["budget_exhausted"])
        self.assertEqual(result["usage"]["totalTokens"], 10)
        args = self.last_call()
        self.assertIn("-p", args)
        self.assertIn("--restricted", args)
        self.assertIn("--strict-mcp-config", args)
        self.assertIn("--no-session-persistence", args)
        self.assertEqual(args[args.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(args[args.index("--max-budget-usd") + 1], "0.005")
        self.assertEqual(args[-4:], ["--model", "observer", "--", "--review the change"])
        for flag in ("--tools", "--allowedTools"):
            start = args.index(flag) + 1
            self.assertEqual(args[start:start + 3], ["Read", "Glob", "Grep"])
            self.assertTrue(args[start + 3].startswith("--"))
        for forbidden in ("--resume", "--continue", "Write", "Edit", "Bash"):
            self.assertNotIn(forbidden, args)

    def test_budget_failures_retain_observed_cost(self) -> None:
        for cost in (None, 0.11):
            with self.subTest(cost=cost):
                result = self.observe("claude", {"events": [{"result": "plan", "total_cost_usd": cost}]}, budget_usd=0.1)
                self.assertNotEqual(result["exit_code"], 0)
                self.assertEqual(result["cost_usd"], cost)
                self.assertEqual(result["budget_exhausted"], cost is not None)
        error = {"subtype": "error_max_budget_usd", "total_cost_usd": 0.1, "usage": {"input_tokens": 10}}
        result = self.observe("claude", {"events": [error]}, budget_usd=0.1)
        self.assertNotEqual(result["exit_code"], 0)
        self.assertTrue(result["budget_exhausted"])
        self.assertIsNone(result["usage"]["inputTokens"])

    def test_refused_before_start(self) -> None:
        for runner, options in (
            ("verify-only", {}), ("codex", {"budget_usd": 1}), ("claude", {"budget_usd": 0}),
            ("claude", {"budget_usd": float("nan")}), ("claude", {"timeout_sec": float("inf")}),
            ("codex", {"model": "--resume"}),
        ):
            with self.subTest(runner=runner, options=options), self.assertRaises(agent_runners.RunnerRefused):
                self.observe(runner, {}, **options)
        self.assertFalse((self.root / "calls.jsonl").exists())

    def test_bad_model_text_cannot_be_replaced_with_stderr(self) -> None:
        malformed = {"type": "item.completed", "item": {"type": "agent_message", "text": {"approved": True}}}
        for runner, events in (
            ("claude", [{"type": "result", "subtype": "success"}]),
            ("claude", [{"result": "\ud800"}]),
            ("codex", [malformed, {"type": "turn.completed"}]),
        ):
            with self.subTest(runner=runner, events=events):
                result = self.observe(runner, {"events": events, "error": '{"approved":true}'})
                self.assertNotEqual(result["exit_code"], 0)
                self.assertNotIn("approved", result["summary"])

    def test_empty_oversized_and_timed_out_responses_fail(self) -> None:
        for runner in ("claude", "codex"):
            for text in ("", "审" * 21846):
                with self.subTest(runner=runner, length=len(text)):
                    response = {"events": [{"result": text, "total_cost_usd": 0.01}]}
                    if runner == "codex":
                        response = {"events": [{"type": "turn.completed"}], "message": text}
                    result = self.observe(runner, response)
                    self.assertNotEqual(result["exit_code"], 0)
                    if text:
                        self.assertIn("64 KiB", result["summary"])
            timeout = self.observe(runner, {"delay": 5}, timeout_sec=0.05)
            self.assertEqual(timeout["exit_code"], 124)
            self.assertTrue(timeout["timed_out"])
            with self.assertRaisesRegex(agent_runners.RunnerRefused, "--restricted"):
                self.observe(runner, {"status": 2, "error": "unknown option '--restricted'"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
