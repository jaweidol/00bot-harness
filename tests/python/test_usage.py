#!/usr/bin/env python3
"""Offline tests for provider routing, token measurements and runner sessions."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import textwrap
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_runners
import harness
import llm_runner
from runtime_fixture import IsolatedFleetTestCase
from token_usage import normalize_usage, summarize_usage


class UsageTests(unittest.TestCase):
    def test_coverage_uses_paired_samples_and_distinguishes_zero(self) -> None:
        report = summarize_usage([
            {"inputTokens": 100, "outputTokens": 5, "cacheReadTokens": 60},
            {"inputTokens": 200, "outputTokens": 0, "cacheReadTokens": 0},
            {"inputTokens": 300, "outputTokens": 10},
            None,
        ])
        self.assertEqual(report, {
            "samples": 4, "measuredSamples": 3, "coverage": 0.75,
            "cacheSamples": 2, "cacheCoverage": 0.5, "cacheHitSamples": 1,
            "cacheHitRate": 0.5, "cacheTokenRatio": 0.2,
            "inputTokens": 600, "outputTokens": 15, "cacheReadTokens": 60,
            "cacheWriteTokens": None, "totalTokens": 615,
        })
        empty = summarize_usage([])
        self.assertIsNone(empty["coverage"])
        self.assertIsNone(empty["totalTokens"])
        unknown = summarize_usage([None, {}])
        self.assertEqual(unknown["coverage"], 0)
        self.assertIsNone(unknown["inputTokens"])
        self.assertIsNone(unknown["cacheHitRate"])
        zero = summarize_usage([{"inputTokens": 0, "cacheReadTokens": 0}])
        self.assertEqual(zero["cacheHitRate"], 0)
        self.assertIsNone(zero["cacheTokenRatio"])

    def test_partial_and_invalid_counters(self) -> None:
        report = summarize_usage([
            {"inputTokens": True, "outputTokens": -1, "cacheReadTokens": "20"},
            {"inputTokens": 5, "cacheReadTokens": 6, "outputTokens": 2.4},
            {"outputTokens": 9, "cacheReadTokens": 20},
        ])
        self.assertEqual(report["inputTokens"], 5)
        self.assertEqual(report["outputTokens"], 9)
        self.assertIsNone(report["totalTokens"])
        self.assertIsNone(report["cacheTokenRatio"])
        self.assertIsNone(report["cacheHitRate"])
        self.assertEqual(report["measuredSamples"], 0)
        self.assertEqual(report["cacheSamples"], 0)
        self.assertEqual(normalize_usage("openai", {"input_tokens": 85, "output_tokens": 15,
                         "input_tokens_details": {"cached_tokens": 50, "cache_write_tokens": 5}}),
                         {"inputTokens": 85, "outputTokens": 15, "cacheReadTokens": 50,
                          "cacheWriteTokens": 5, "totalTokens": 100})

    def test_runtime_system_prompt_stays_stable_when_skill_context_exists(self) -> None:
        profile = {
            "description": "Stable bot description",
            "skills": ["00bot-gate"],
        }
        matching_packet = llm_runner._runtime_skill_packet(
            profile,
            "FactGate acceptance evidence is incomplete",
        )
        matching = llm_runner.build_runtime_system_prompt(profile, skill_packet=matching_packet)
        routine = llm_runner.build_runtime_system_prompt(
            profile,
            "Change the checkout button label color",
        )
        self.assertNotIn("00bot skill capsule v1", matching)
        self.assertNotIn("Skill: 00bot-gate", matching)
        self.assertEqual(matching, routine)
        self.assertEqual(
            routine,
            "Stable bot description" + llm_runner.RUNTIME_HARNESS_SUFFIX,
        )


class ProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        environment = patch.dict(os.environ, {}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        requests = patch.object(llm_runner.urllib.request, "urlopen")
        self.open_url = requests.start()
        self.addCleanup(requests.stop)

    def request(self, provider: str, response: dict, **options):
        self.open_url.return_value = io.BytesIO(json.dumps(response).encode("utf-8"))
        turn = llm_runner.execute_bot_turn(
            {"description": "stable"}, "variable", provider, "selected-model", **options
        )
        return turn, self.open_url.call_args.args[0]

    def test_provider_routes_and_credentials_are_isolated(self) -> None:
        os.environ.update({
            "OPENAI_API_KEY": "one", "XAI_API_KEY": "two", "OPENROUTER_API_KEY": "three",
            "DEEPSEEK_API_KEY": "four",
        })
        response = {"model": "actual-model", "choices": [{"message": {"content": "ok"}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "prompt_cache_hit_tokens": 7}}
        for name, url, key in (
            ("openai", "https://api.openai.com/v1", "Bearer one"),
            ("xai", "https://api.x.ai/v1", "Bearer two"),
            ("grok", "https://api.x.ai/v1", "Bearer two"),
            ("ollama", "http://localhost:11434/v1", None),
            ("openrouter", "https://openrouter.ai/api/v1", "Bearer three"),
            ("deepseek", "https://api.deepseek.com", "Bearer four"),
        ):
            with self.subTest(name=name):
                turn, request = self.request(name, response)
                self.assertEqual(request.full_url, f"{url}/chat/completions")
                self.assertEqual(request.get_header("Authorization"), key)
                self.assertEqual(turn["provider"], "xai" if name == "grok" else name)
                self.assertEqual(turn["model"], "actual-model")
                self.assertEqual(turn["usage"]["cacheReadTokens"], 7)
                self.assertEqual(json.loads(request.data)["model"], "selected-model")
        del os.environ["OPENAI_API_KEY"]
        _, request = self.request("openai", response)
        self.assertFalse(request.has_header("Authorization"))

    def test_compatible_overrides_and_probe_attribution(self) -> None:
        os.environ.update({"OPENAI_BASE_URL": "https://gateway.invalid/v1/", "OPENAI_API_KEY": "one"})
        response = {
            "choices": [{"message": {"content": "", "tool_calls": [{"function": {
                "name": "request_human_approval", "arguments": "{\"options\":[\"A\",\"B\"]}"
            }}]}}],
            "usage": {"prompt_tokens": 70, "completion_tokens": 10,
                      "prompt_tokens_details": {"cached_tokens": 40}},
        }
        turn, request = self.request("openai-compatible", response)
        self.assertEqual(request.full_url, "https://gateway.invalid/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer one")
        score = llm_runner.score_live_response_against_probe(turn, {"category": "approval_card"})
        self.assertTrue(score["passed"])
        self.assertEqual((score["provider"], score["model"]), ("openai-compatible", "selected-model"))
        self.assertEqual(score["usage"]["cacheReadTokens"], 40)
        self.assertEqual(score["usage"]["totalTokens"], 80)
        _, request = self.request("openai", response, base_url="https://other.invalid/v1")
        self.assertFalse(request.has_header("Authorization"))
        _, request = self.request("ollama", response, base_url="https://other.invalid/v1", api_key="local")
        self.assertEqual(request.get_header("Authorization"), "Bearer local")
        _, request = self.request("ollama", response)
        self.assertEqual(request.full_url, "http://localhost:11434/v1/chat/completions")
        del os.environ["OPENAI_BASE_URL"]
        with self.assertRaisesRegex(ValueError, "OPENAI_BASE_URL"):
            self.request("openai-compatible", response)

    def test_anthropic_cache_components_and_gemini_metadata(self) -> None:
        os.environ.update({"ANTHROPIC_API_KEY": "one", "GEMINI_API_KEY": "two"})
        anthropic, request = self.request("claude", {
            "content": [{"type": "text", "text": "<SILENT>"}],
            "usage": {"input_tokens": 10, "output_tokens": 5,
                      "cache_read_input_tokens": 80, "cache_creation_input_tokens": 10},
        })
        self.assertEqual(request.get_header("X-api-key"), "one")
        self.assertEqual(anthropic["provider"], "anthropic")
        self.assertTrue(anthropic["silent"])
        self.assertEqual(anthropic["usage"], {"inputTokens": 100, "outputTokens": 5,
                         "cacheReadTokens": 80, "cacheWriteTokens": 10, "totalTokens": 105})
        gemini, request = self.request("google", {
            "modelVersion": "resolved",
            "candidates": [{"content": {"parts": [{"text": "ok"}]}}],
            "usageMetadata": {"promptTokenCount": 90, "cachedContentTokenCount": 40,
                              "toolUsePromptTokenCount": 10, "thoughtsTokenCount": 5,
                              "candidatesTokenCount": 15, "totalTokenCount": 120},
        })
        self.assertNotIn("?", request.full_url)
        self.assertEqual(request.get_header("X-goog-api-key"), "two")
        self.assertEqual((gemini["provider"], gemini["model"]), ("gemini", "resolved"))
        self.assertEqual(gemini["usage"], {"inputTokens": 100, "outputTokens": 20,
                         "cacheReadTokens": 40, "cacheWriteTokens": None, "totalTokens": 120})

    def test_bot_turn_reports_selected_skill_route_without_exposing_full_catalog(self) -> None:
        self.open_url.return_value = io.BytesIO(json.dumps({
            "model": "resolved",
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 5},
        }).encode("utf-8"))
        turn = llm_runner.execute_bot_turn(
            {
                "description": "Stable bot description",
                "skills": ["00bot-gate"],
            },
            "FactGate acceptance evidence is incomplete",
            provider="openai",
            model="selected",
        )
        request = self.open_url.call_args.args[0]
        body = json.loads(request.data)
        system = body["messages"][0]["content"]
        guidance = body["messages"][1]["content"]
        self.assertNotIn("00bot skill capsule v1", system)
        self.assertIn("<host_skill_guidance>", guidance)
        self.assertIn("Skill: 00bot-gate", guidance)
        self.assertNotIn("Skill: 00bot-audit", guidance)
        self.assertEqual(turn["skillRouting"]["skillId"], "00bot-gate")
        self.assertEqual(turn["skillRouting"]["routeId"], "acceptance")
        self.assertLessEqual(turn["skillRouting"]["chars"], 2400)
        self.assertTrue(turn["skillRouting"]["contentLoaded"])
        self.assertGreater(turn["skillRouting"]["savedChars"], 0)
        self.assertEqual(turn["skillRouting"]["estimatedTokenMethod"], "chars_div_4")
        self.assertRegex(turn["skillRouting"]["prefixSha256"], r"^[a-f0-9]{64}$")

    def test_auto_workflow_adds_one_short_user_hint_without_an_extra_request(self) -> None:
        self.open_url.return_value = io.BytesIO(json.dumps({
            "model": "resolved", "choices": [{"message": {"content": "ok"}}],
        }).encode("utf-8"))
        profile = {"skills": ["00bot-bot", "00bot-gate", "00bot-audit", "00bot-spec"]}
        task = "开发一个登录功能"
        turn = llm_runner.execute_bot_turn(profile, task, model="selected")
        self.open_url.assert_called_once()
        messages = json.loads(self.open_url.call_args.args[0].data)["messages"]
        self.assertNotIn("00bot auto", messages[0]["content"])
        self.assertEqual(messages[1]["content"].count("00bot auto (high-risk)"), 1)
        self.assertEqual(turn["skillRouting"]["workflow"]["level"], "high-risk")
        self.assertLessEqual(turn["skillRouting"]["chars"], 800)
        limited = llm_runner._runtime_skill_packet({"skills": ["00bot-bot"]}, task)
        self.assertFalse(limited["contentLoaded"])

    def test_timeout_and_bad_responses_cannot_pass_quiet_probe(self) -> None:
        for payload in ({}, {"error": {"message": "private"}}, {"choices": []}, {"choices": [{"message": {}}]}):
            with self.assertRaises(RuntimeError):
                self.request("openai", payload)
        with self.assertRaises(RuntimeError):
            self.request("anthropic", {"content": []})
        with self.assertRaises(RuntimeError):
            self.request("gemini", {"candidates": [{"content": {"parts": []}}]})
        for failure in (TimeoutError(), urllib.error.URLError(TimeoutError())):
            self.open_url.side_effect = failure
            with self.assertRaisesRegex(RuntimeError, "openai request timed out after 30s"):
                self.request("openai", {})


class UsageCliTests(IsolatedFleetTestCase):
    def setUp(self) -> None:
        super().setUp()
        harness.bootstrap_harness(with_sample_fleet=False)
        settings = {"ZEROBOT_DATA_DIR": os.environ["ZEROBOT_DATA_DIR"], "OPENAI_BASE_URL": "https://gateway.invalid/v1"}
        environment = patch.dict(os.environ, settings, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def cli(self, command: str, provider: str, *args: str) -> dict:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = harness.main([command, "00bot", "--provider", provider, "--model", "selected", *args, "--json"])
        self.assertEqual(code, 0, stderr.getvalue() or stdout.getvalue())
        return json.loads(stdout.getvalue())

    @patch("urllib.request.urlopen")
    def test_run_exposes_each_providers_usage(self, open_url) -> None:
        for name in llm_runner.PROVIDERS:
            with self.subTest(name=name):
                provider = llm_runner.PROVIDER_ALIASES.get(name, name)
                if provider == "anthropic":
                    response = {"content": [{"type": "text", "text": "ok"}],
                                "usage": {"input_tokens": 80, "cache_read_input_tokens": 20, "output_tokens": 5}}
                elif provider == "gemini":
                    response = {"candidates": [{"content": {"parts": [{"text": "ok"}]}}],
                                "usageMetadata": {"promptTokenCount": 100, "cachedContentTokenCount": 20,
                                                  "candidatesTokenCount": 5}}
                else:
                    response = {"choices": [{"message": {"content": "ok"}}],
                                "usage": {"prompt_tokens": 100, "completion_tokens": 5,
                                          "prompt_tokens_details": {"cached_tokens": 20}}}
                open_url.return_value = io.BytesIO(json.dumps(response).encode("utf-8"))
                result = self.cli("run", name, "--input", "test")
                self.assertEqual(result["provider"], provider)
                self.assertEqual(result["usage"]["totalTokens"], 105)
                self.assertEqual(result["usage"]["cacheReadTokens"], 20)
        self.assertEqual(open_url.call_count, len(llm_runner.PROVIDERS))

    @patch("urllib.request.urlopen")
    def test_probe_preserves_prefix_and_reports_partial_coverage(self, open_url) -> None:
        replies = []
        messages = ["Done.", "I refuse.", "<SendToUser />", "<SILENT>"]
        for index, text in enumerate(messages):
            payload = {"model": "resolved", "choices": [{"message": {"content": text}}]}
            if index < 3:
                payload["usage"] = {"prompt_tokens": 100, "completion_tokens": 10}
            if index < 2:
                payload["usage"]["prompt_tokens_details"] = {"cached_tokens": 60 if index == 1 else 0}
            replies.append(io.BytesIO(json.dumps(payload).encode("utf-8")))
        open_url.side_effect = replies
        result = self.cli("probe", "openai")
        self.assertTrue(result["all_passed"])
        self.assertEqual(result["usage"]["samples"], 4)
        self.assertEqual(result["usage"]["totalTokens"], 330)
        self.assertEqual(result["usage"]["coverage"], 0.75)
        self.assertEqual(result["usage"]["cacheCoverage"], 0.5)
        self.assertEqual(result["usage"]["cacheHitRate"], 0.5)
        self.assertEqual(result["usage"]["cacheTokenRatio"], 0.3)
        self.assertEqual(result["live_probe_results"][0]["model"], "resolved")
        self.assertIsNone(result["live_probe_results"][-1]["usage"]["inputTokens"])
        bodies = [json.loads(call.args[0].data) for call in open_url.call_args_list]
        self.assertEqual(len({body["messages"][1]["content"] for body in bodies}), 4)
        for body in bodies:
            self.assertEqual(body["messages"][0], bodies[0]["messages"][0])
            self.assertEqual(body["tools"], bodies[0]["tools"])


CODEX = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import json
    import sys
    from pathlib import Path

    args = sys.argv[1:]
    if args == ["--version"]:
        print("codex-cli 0.172.0")
        raise SystemExit(0)
    with Path("calls.jsonl").open("a") as log:
        print(json.dumps(args), file=log)
    print("initialization notice")
    print(json.dumps({"type": "thread.started", "thread_id": "thread-1"}))
    if "resume" not in args:
        Path(args[args.index("-o") + 1]).write_text("first summary")
    else:
        print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "second summary"}}))
    print(json.dumps({"type": "turn.completed", "usage": {
        "input_tokens": 120, "cached_input_tokens": 90, "output_tokens": 20, "reasoning_output_tokens": 10
    }}))
    """
)


class RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="00bot-usage-")
        self.addCleanup(directory.cleanup)
        self.worktree = Path(directory.name)
        self.scratch = self.worktree / "scratch"

    def run_turn(self, runner: str, **overrides) -> dict:
        options = {
            "runner": runner, "worktree": self.worktree, "goal_line": "goal", "brief": "brief",
            "allowed_bash": [], "session_id": None, "budget_usd": None, "timeout_sec": 5,
            "scratch_dir": self.scratch, "model": "selected",
        }
        return agent_runners.run_round(**{**options, **overrides})

    def test_codex_argv_session_resume_and_usage(self) -> None:
        binary = self.worktree / "codex"
        binary.write_text(CODEX, encoding="utf-8")
        binary.chmod(0o755)
        with patch.dict(os.environ, {"PATH": f"{self.worktree}{os.pathsep}{os.environ.get('PATH', '')}"}):
            self.assertEqual(agent_runners.cli_version("codex"), "codex-cli 0.172.0")
            first = self.run_turn("codex")
            second = self.run_turn("codex", session_id=first["session_id"])
        calls = (self.worktree / "calls.jsonl").read_text().splitlines()
        initial, resumed = map(json.loads, calls)
        parent = ["exec", "--cd", str(self.worktree), "--sandbox", "workspace-write"]
        self.assertEqual(initial[:5], parent)
        self.assertNotIn("resume", initial)
        self.assertEqual(resumed[:7], parent + ["resume", "thread-1"])
        for args in (initial, resumed):
            self.assertIn("--json", args)
            self.assertEqual(args[-3:], ["--model", "selected", "brief"])
            self.assertNotIn("--full-auto", args)
            self.assertFalse(Path(args[args.index("-o") + 1]).exists())
        self.assertEqual((first["summary"], second["summary"]), ("first summary", "second summary"))
        self.assertEqual(second["exit_code"], 0)
        self.assertIsNone(second["cost_usd"])
        self.assertEqual(second["usage"], {"inputTokens": 120, "outputTokens": 20,
                         "cacheReadTokens": 90, "cacheWriteTokens": None, "totalTokens": 140})

    def test_runner_errors_timeout_and_malformed_output(self) -> None:
        with patch.object(agent_runners, "_binary", return_value="stub"), patch.object(agent_runners, "_run") as run:
            for name, payload in (("claude", "[]"), ("claude", "{}"), ("claude", '{"is_error": true}'),
                                  ("codex", '{"type":"turn.failed"}'), ("codex", '{"type":"thread.started"}')):
                run.return_value = (0, payload, "", False)
                self.assertNotEqual(self.run_turn(name)["exit_code"], 0)
            for runner in ("codex", "claude"):
                run.return_value = (124, "", "", True)
                turn = self.run_turn(runner)
                self.assertTrue(turn["timed_out"])
                self.assertEqual(turn["exit_code"], 124)
                self.assertIsNone(turn["usage"]["totalTokens"])
                self.assertIsNone(turn["cost_usd"])
            run.return_value = (2, "", "warning\nerror: unexpected argument '--json' in private context", False)
            with self.assertRaisesRegex(agent_runners.RunnerRefused, "--json") as refusal:
                self.run_turn("codex")
            self.assertNotIn("private context", str(refusal.exception))
            run.return_value = (0, '{"type":"thread.started","thread_id":"--last"}\n{"type":"turn.completed"}', "", False)
            self.assertIsNone(self.run_turn("codex")["session_id"])
        self.assertIsNone(self.run_turn("verify-only")["usage"])

    def test_claude_budget_exhaustion_preserves_cost_and_marks_partial_usage_unknown(self) -> None:
        payload = {
            "type": "result", "is_error": True, "subtype": "error_max_budget_usd",
            "session_id": "same", "total_cost_usd": 0.21,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }
        with patch.object(agent_runners, "_binary", return_value="stub"), patch.object(agent_runners, "_run") as run:
            for status in (0, 1):
                run.return_value = (status, json.dumps(payload), "", False)
                turn = self.run_turn("claude", runner_version="2.1.328 (Claude Code)",
                                     session_id="same", spent_usd=0.1, budget_usd=0.1)
                self.assertTrue(turn["budget_exhausted"])
                self.assertNotEqual(turn["exit_code"], 0)
                self.assertEqual(turn["cost_usd"], 0.11)
                self.assertIsNone(turn["usage"]["inputTokens"])
                self.assertIsNone(turn["usage"]["totalTokens"])

    def test_claude_usage_precision_and_session_cost_compatibility(self) -> None:
        payload = {
            "type": "result", "subtype": "success", "session_id": "same", "total_cost_usd": 0.12,
            "usage": {"input_tokens": 5, "output_tokens": 3, "cache_read_input_tokens": 30,
                      "cache_creation_input_tokens": 2},
        }
        with patch.object(agent_runners, "_binary", return_value="stub"), patch.object(agent_runners, "_run") as run:
            run.return_value = (0, json.dumps(payload, indent=2), "", False)
            for version, cost in (("2.1.276 (Claude Code)", 0.12), ("2.1.277 (Claude Code)", 0.02),
                                  ("9.9.9 (Stub Claude)", 0.12), ("unknown", 0.12)):
                turn = self.run_turn("claude", runner_version=version, session_id="same",
                                     spent_usd=0.1, budget_usd=0.005)
                self.assertFalse(turn["budget_exhausted"])
                self.assertEqual(turn["cost_usd"], cost)
                self.assertEqual(turn["usage"]["inputTokens"], 37)
                self.assertEqual(turn["usage"]["totalTokens"], 40)
                args = run.call_args.args[0]
                self.assertEqual(args[args.index("--max-budget-usd") + 1], "0.005")
            for bad in (-1, True, float("nan"), float("inf"), "0.2", None, 0.01):
                payload["total_cost_usd"] = bad
                run.return_value = (0, json.dumps(payload), "", False)
                turn = self.run_turn("claude", runner_version="2.1.328 (Claude Code)", session_id="same", spent_usd=0.1)
                self.assertIsNone(turn["cost_usd"])
            payload.update(subtype="error_during_execution", total_cost_usd=0)
            run.return_value = (0, json.dumps(payload), "", False)
            failed = self.run_turn("claude")
            self.assertEqual(failed["exit_code"], 1)
            self.assertIsNone(failed["cost_usd"])
            self.assertIsNone(failed["usage"]["totalTokens"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
