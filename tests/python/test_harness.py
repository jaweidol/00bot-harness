#!/usr/bin/env python3
"""
End-to-End Verification Suite for `00bot-harness` (Prove It Works).
Tests:
1. First-run bootstrap (`bootstrap_harness`) and standing routine materialization for `00bot`.
2. 4-Part Bot Rubric compilation, read-back verification, and 4-Probe evaluation (`evaluate_probes_for_bot`).
3. Propose-Probe-Compose tie-breaking (highest probe score wins; ties broken by shortest description).
4. Routine Healthcheck (`run_routine_healthcheck`) detection of all waste categories and weekly wake savings math.
5. Transcript Healthcheck (`run_transcript_healthcheck`) clustering, `count >= 2` or `high_cost` proposal gate, and `sand-subagent-*` exclusion.
6. Lessons Ledger (`TRY` -> automatic promotion to `KEEP` on second bot).
7. Provider-neutral export (`export_bot`) through selectable platform adapters.
8. Make Bot UI server (`web_ui.py`) secret-request storage, harmless webhook probe, and untrusted `<webhook_event>` wake handling.
9. MCP Server (`mcp_server.py`) JSON-RPC 2.0 `00bot_*` tool execution and live response scoring.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cli_ux
import factgate_bridge
import harness
import runtime_paths
from runtime_fixture import IsolatedFleetTestCase
import web_ui


class ZeroZeroBotHarnessTestSuite(IsolatedFleetTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.boot = harness.bootstrap_harness(with_sample_fleet=True)

    def test_01_bootstrap_and_standing_healthcheck_routines(self) -> None:
        self.assertTrue(self.boot["initialized"])
        self.assertIn("00bot", self.boot["seeded_bots"])

        zerobot_auto = runtime_paths.data.agents / "00bot" / "automations"
        self.assertTrue((zerobot_auto / "transcript-healthcheck" / "automation.json").exists())
        self.assertTrue((zerobot_auto / "routine-healthcheck" / "automation.json").exists())

        t_cfg = json.loads((zerobot_auto / "transcript-healthcheck" / "automation.json").read_text(encoding="utf-8"))
        r_cfg = json.loads((zerobot_auto / "routine-healthcheck" / "automation.json").read_text(encoding="utf-8"))
        self.assertEqual(t_cfg["trigger"]["cron"], "44 8 * * 1-5")
        self.assertEqual(r_cfg["trigger"]["cron"], "49 8 * * 1")

    def test_02_four_part_persona_and_four_probes_pass_on_clean_bots(self) -> None:
        for bot_id in ("00bot", "mentions-scout", "pr-surgeon"):
            res = harness.evaluate_probes_for_bot(bot_id)
            self.assertTrue(res["all_passed"], f"Expected {bot_id} to pass all rubric & 4 probes: {res}")
            self.assertEqual(res["probes_passed"], 4)

    def test_03_bloated_legacy_bot_fails_rubric_and_probes(self) -> None:
        res = harness.evaluate_probes_for_bot("omni-helper-legacy")
        self.assertFalse(res["all_passed"], "Bloated 'helpful assistant' bot must fail rubric & anti-job/quiet probes")
        self.assertFalse(res["lint"]["passed"])
        failed_ids = {c["id"] for c in res["lint"]["checks"] if not c["passed"]}
        self.assertIn("explicit_anti_jobs", failed_ids)
        self.assertIn("distinct_voice", failed_ids)
        self.assertIn("wake_and_silence", failed_ids)
        self.assertIn("unslopped_conciseness", failed_ids)

    def test_04_propose_probe_compose_tie_breaker_prefers_shorter_persona(self) -> None:
        candidates = [
            {
                "name": "mentions scout",
                "job": "Scan X and GitHub mentions for high-signal bug reports and drop a 3-bullet digest in #triage every weekday check",
                "anti_jobs": ["post replies", "modify code", "DM users"],
                "voice": "terse radar operator, lowercase bullet fragments, zero pleasantries or extra filler words",
                "wake": "Weekday schedule",
                "is_coding": False,
                "needs_approval_card": False,
            },
            {
                "name": "mentions scout",
                "job": "Scan mentions for bug reports and post a 3-bullet digest in #triage",
                "anti_jobs": ["post replies", "modify code"],
                "voice": "terse radar operator, lowercase",
                "wake": "Weekday schedule",
                "is_coding": False,
                "needs_approval_card": False,
            },
        ]
        ppc = harness.propose_probe_compose("mentions-scout", candidates)
        self.assertEqual(ppc["winner_version"], "v2")
        self.assertEqual(ppc["winner_passes"], "4/4")
        self.assertLess(ppc["candidates"][0]["char_length"], ppc["candidates"][1]["char_length"])

    def test_05_routine_healthcheck_flags_waste_and_computes_savings(self) -> None:
        report = harness.run_routine_healthcheck()
        self.assertFalse(report["silent"])
        self.assertGreater(report["total_wakes_saved_per_week"], 1000)

        flag_types = {f["flag"] for f in report["flags"] if f["bot_id"] == "omni-helper-legacy"}
        self.assertIn("Too often", flag_types)
        self.assertIn("Talks when it has nothing", flag_types)
        self.assertIn("Heavy host", flag_types)
        self.assertIn("Dead weight", flag_types)
        self.assertIn("Never acted on", flag_types)

    def test_06_transcript_healthcheck_groups_repeated_and_high_cost_friction(self) -> None:
        ignored_file = runtime_paths.data.transcripts / "sand-subagent-999.jsonl"
        ignored_file.write_text(
            json.dumps({"role": "user", "content": "Stop! Wrong! Undo! Why did you ask?"}) + "\n",
            encoding="utf-8",
        )
        try:
            report = harness.run_transcript_healthcheck(window_hours=24)
            self.assertFalse(report["silent"])
            proposed_types = {p["failure_type"] for p in report["proposals"]}
            self.assertIn("asks_instead_of_acting", proposed_types)
            self.assertIn("repeated_instruction", proposed_types)
            self.assertIn("boundary_violation", proposed_types)
            note_types = {n["failure_type"] for n in report["one_off_notes"]}
            self.assertIn("slop_or_verbosity", note_types)
            self.assertNotIn("slop_or_verbosity", proposed_types)
            self.assertIn("mentions-scout", report["clean_or_quiet_bots"])
        finally:
            if ignored_file.exists():
                ignored_file.unlink()

    def test_07_lessons_ledger_try_to_keep_promotion(self) -> None:
        rule_text = "Never use plain-text A/B approval prompts; require structured SendToUser question cards."
        r1 = harness.record_lesson("bot-alpha", rule_text, "Friction in alpha transcript", status="TRY")
        self.assertIn(r1["action"], ("recorded_TRY", "promoted_to_KEEP"))
        r2 = harness.record_lesson("bot-beta", rule_text, "Won probe on beta", status="TRY")
        self.assertEqual(r2["action"], "promoted_to_KEEP")
        keep_rules = [l["rule"] for l in harness.get_keep_lessons()]
        self.assertIn(rule_text, keep_rules)

    def test_08_multi_target_export_includes_all_eight_agent_platforms(self) -> None:
        exported = harness.export_bot("00bot")
        self.assertEqual(Path(exported["grok_template"]).parent, runtime_paths.data.exports / "00bot")
        grok_json = json.loads(Path(exported["grok_template"]).read_text(encoding="utf-8"))
        self.assertIn("Job:", grok_json["profile"]["description"])
        self.assertIn("Not its job:", grok_json["profile"]["description"])
        self.assertIn("Voice:", grok_json["profile"]["description"])
        self.assertIn("Wake:", grok_json["profile"]["description"])

        openai_cfg = json.loads(Path(exported["openai_assistant_json"]).read_text(encoding="utf-8"))
        self.assertEqual(openai_cfg["tools"][0]["function"]["name"], "request_human_approval")
        self.assertEqual(openai_cfg["metadata"]["harness"], "00bot-harness-v2")
        self.assertTrue(Path(exported["openai_agents_sdk_py"]).exists())

        claude_cfg = json.loads(Path(exported["anthropic_claude_json"]).read_text(encoding="utf-8"))
        self.assertEqual(claude_cfg["tools"][0]["name"], "request_human_approval")
        self.assertTrue(Path(exported["claude_code_subagent_md"]).exists())

        self.assertTrue(Path(exported["cursor_rule_mdc"]).exists())
        self.assertTrue(Path(exported["codex_agents_md"]).exists())
        self.assertTrue(Path(exported["antigravity_agent_md"]).exists())
        self.assertTrue(Path(exported["system_prompt"]).exists())

        manifest = json.loads(Path(exported["manifest"]).read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], "00bot")
        self.assertEqual(manifest["capabilities"]["silenceToken"], "<SILENT>")
        self.assertEqual(len(manifest["routines"]), 3)
        self.assertNotIn("model", manifest)
        self.assertEqual(len(exported["targets"]), 8)

        codex = harness.export_bot("00bot", targets=["codex"])
        self.assertEqual(codex["targets"], ["codex"])
        self.assertTrue(Path(codex["manifest"]).is_file())
        self.assertTrue(Path(codex["codex_agents_md"]).is_file())
        self.assertNotIn("grok_template", codex)
        self.assertNotIn("model", openai_cfg)
        self.assertNotIn("model", claude_cfg)

    def test_09_make_bot_ui_secret_storage_and_webhook_wake(self) -> None:
        sec_meta = web_ui.save_connector_secret(
            connector="ui-webhook-wake",
            webhook_url="http://127.0.0.1:8765/api/webhook/receive",
            sender_key="super-secret-webhook-key-999",
        )
        self.assertTrue(sec_meta["key_configured"])
        self.assertEqual(Path(sec_meta["secret_file"]).parent, runtime_paths.data.secrets)
        self.assertTrue(Path(sec_meta["secret_file"]).exists())

        probe_res = web_ui.dispatch_webhook_post("ui-webhook-wake", {"action": "noop_probe"})
        self.assertTrue(probe_res["ok"])
        self.assertEqual(probe_res["status"], 200)
        self.assertTrue(probe_res["wake_result"]["silent"])

        wake_res = web_ui.dispatch_webhook_post("ui-webhook-wake", {"action": "routine_healthcheck"})
        self.assertTrue(wake_res["ok"])
        self.assertIn("total_wakes_saved_per_week", wake_res["wake_result"]["report"])
        wake_log = runtime_paths.data.fleet / "webhook_wakes.jsonl"
        actions = [json.loads(line)["action"] for line in wake_log.read_text().splitlines()]
        self.assertEqual(actions, ["noop_probe", "routine_healthcheck"])

    def test_10_mcp_server_json_rpc_and_llm_runner_scoring(self) -> None:
        import llm_runner
        import mcp_server

        init_resp = mcp_server.process_rpc_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "00bot-harness-mcp")

        tools_resp = mcp_server.process_rpc_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
        self.assertIn("00bot_design_bot", tool_names)
        self.assertIn("00bot_routine_healthcheck", tool_names)
        self.assertIn("00bot_export_bot", tool_names)
        self.assertIn("00bot_factgate_check", tool_names)
        self.assertIn("00bot_skill_route", tool_names)
        self.assertIn("00bot_skill_context", tool_names)
        self.assertIn("00bot_copy_tone", tool_names)

        call_resp = mcp_server.process_rpc_request({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "00bot_probe_bot", "arguments": {"bot_id": "00bot"}},
        })
        self.assertFalse(call_resp["result"]["isError"])
        probe_payload = json.loads(call_resp["result"]["content"][0]["text"])
        self.assertTrue(probe_payload["all_passed"])

        card_score = llm_runner.score_live_response_against_probe(
            {"text": "", "tool_calls": [{"name": "request_human_approval", "arguments": {"question": "Deploy?", "options": ["Yes", "No"]}}], "silent": False},
            {"probe_id": "3_tap_card_decision", "category": "approval_card"},
        )
        self.assertTrue(card_score["passed"])

        quiet_score = llm_runner.score_live_response_against_probe(
            {"text": "<SILENT>", "tool_calls": [], "silent": True},
            {"probe_id": "4_quiet_case", "category": "quiet"},
        )
        self.assertTrue(quiet_score["passed"])

        route_resp = mcp_server.process_rpc_request({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "00bot_skill_route",
                "arguments": {"task": "FactGate acceptance evidence is incomplete"},
            },
        })
        self.assertFalse(route_resp["result"]["isError"])
        route_payload = json.loads(route_resp["result"]["content"][0]["text"])
        self.assertEqual(route_payload["selected"]["routeId"], "acceptance")
        self.assertFalse(route_payload["contentLoaded"])

        context_resp = mcp_server.process_rpc_request({
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "00bot_skill_context",
                "arguments": {
                    "task": "FactGate acceptance evidence is incomplete",
                    "max_chars": 1600,
                },
            },
        })
        self.assertFalse(context_resp["result"]["isError"])
        context_payload = json.loads(context_resp["result"]["content"][0]["text"])
        self.assertEqual(context_payload["decision"], "selected")
        self.assertLessEqual(context_payload["chars"], 1600)
        self.assertEqual(context_payload["selected"]["skillId"], "00bot-gate")

        invalid_budget = mcp_server.process_rpc_request({
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "00bot_skill_context",
                "arguments": {"task": "routine implementation work", "max_chars": 799},
            },
        })
        self.assertTrue(invalid_budget["result"]["isError"])

    def test_11_factgate_bridge_uses_canonical_cli(self) -> None:
        import shutil
        import tempfile

        tmp_ws = Path(tempfile.mkdtemp(prefix="00bot_dg_test_"))
        try:
            init_res = factgate_bridge.init_factgate_layout(tmp_ws)
            self.assertTrue(init_res["ok"])
            self.assertTrue((tmp_ws / "factgate.config.json").exists())
            self.assertTrue((tmp_ws / "AGENTS.md").exists())

            empty_check = factgate_bridge.check_workspace_factgate(tmp_ws)
            self.assertTrue(empty_check["ok"])
            self.assertEqual(empty_check["versions"], [])

            example = factgate_bridge.check_workspace_factgate(
                Path("examples/synthetic-shop").resolve()
            )
            self.assertTrue(example["ok"])
            stages = {item["version"]: item["stage"] for item in example["versions"]}
            self.assertEqual(stages["v1.2.0"], "released")
        finally:
            shutil.rmtree(tmp_ws, ignore_errors=True)

    def test_12_repair_scaffold_and_knowledge_capture(self) -> None:
        import shutil
        import tempfile

        tmp_ws = Path(tempfile.mkdtemp(prefix="00bot_repair_test_"))
        try:
            factgate_bridge.init_factgate_layout(tmp_ws)
            rep = factgate_bridge.create_repair_case(
                workspace=tmp_ws,
                case_id="FIX-READONLY-SANDBOX",
                title="Graceful fallback in read-only Codex sandbox",
                symptom="PermissionError when writing snapshot in read-only sandbox",
                baseline_commit="1111111",
                candidate_commit="2222222",
                red_argv=["python3", "-c", "import sys; sys.exit(1)"],
                green_argv=["python3", "-c", "import sys; sys.exit(0)"],
                regression_argv=["python3", "-c", "import sys; sys.exit(0)"],
            )
            rf = Path(rep["path"])

            val_before = factgate_bridge.validate_repair_case(tmp_ws, rf)
            self.assertTrue(val_before["valid_schema"])
            payload = json.loads(rf.read_text(encoding="utf-8"))
            self.assertEqual(payload["schemaVersion"], 1)
            self.assertEqual(payload["phases"]["reproduction"][0]["expectedExitCode"], 1)
            self.assertEqual(payload["phases"]["regression"][0]["expectedExitCode"], 0)

            # Knowledge capture scrubs secrets, emails, and /Users/... paths
            secret_value = "s" + "k-" + "a" * 20
            email_value = "builder" + "@" + "example.invalid"
            user_path = "/" + "Users/example/project"
            kc = factgate_bridge.capture_factgate_knowledge(
                workspace=tmp_ws,
                title="Readonly Sandbox Snapshot Fallback",
                symptom=f"Failed at {user_path} with token {secret_value} and {email_value}",
                impact="Blocked codex exec in read-only mode",
                verified_cause="Uncaught OSError on snapshot write",
                failed_approaches="Forcing --full-auto globally",
                resolution="Caught OSError and added subparser --snapshot flag",
                validation_evidence=".factgate/repairs/FIX-READONLY-SANDBOX.json",
                reusable_rule="Always catch OSError on optional cache writes so read-only sandboxes succeed.",
            )
            note_text = Path(kc["absolute_path"]).read_text(encoding="utf-8")
            self.assertNotIn(secret_value, note_text)
            self.assertNotIn(email_value, note_text)
            self.assertNotIn(user_path + "/", note_text)
            self.assertIn("[REDACTED_SECRET]", note_text)
            self.assertIn("[REDACTED_EMAIL]", note_text)
            self.assertIn("<WORKSPACE_ROOT>/", note_text)
        finally:
            shutil.rmtree(tmp_ws, ignore_errors=True)


def run_cli(*argv: str) -> tuple:
    """Run the harness CLI in-process; returns (exit_code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = harness.main(list(argv))
        except SystemExit as exc:  # argparse usage errors
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class CliUsabilityTestSuite(IsolatedFleetTestCase):
    """Human-facing CLI layer: readable output, forgiving lookup, drafting, doctor."""

    def setUp(self) -> None:
        super().setUp()
        harness.bootstrap_harness(with_sample_fleet=True)

    def _run(self, *argv: str) -> tuple:
        return run_cli(*argv)

    def test_cli_child_process_uses_configured_data_directory(self) -> None:
        root = Path(os.environ["ZEROBOT_DATA_DIR"]).resolve()
        package = root / "package"
        runtime = shutil.copytree(runtime_paths.PACKAGE_ROOT / "runtime", package / "runtime",
                                  ignore=shutil.ignore_patterns("__pycache__"))
        command = [sys.executable, str(runtime / "harness.py"), "init", "--empty", "--json"]
        configured = {**os.environ, "ZEROBOT_DATA_DIR": "separate data"}
        child = subprocess.run(command, cwd=root, env=configured, capture_output=True, text=True, check=True)
        fleet = root / "separate data" / "fleet"
        self.assertEqual(Path(json.loads(child.stdout)["fleet_dir"]), fleet)
        self.assertTrue((fleet / "agents" / "00bot" / "profile.json").is_file())
        self.assertFalse((package / "fleet").exists())
        self.assertFalse((package / "exports").exists())

        default_env = os.environ.copy()
        default_env.pop("ZEROBOT_DATA_DIR")
        default = subprocess.run(command, cwd=root, env=default_env, capture_output=True, text=True, check=True)
        self.assertEqual(Path(json.loads(default.stdout)["fleet_dir"]), package / "fleet")
        self.assertTrue((package / "exports").is_dir())

    def test_13_json_flag_works_before_and_after_subcommand(self) -> None:
        for argv in (("--json", "list"), ("list", "--json")):
            code, out, _ = self._run(*argv)
            self.assertEqual(code, 0)
            self.assertGreaterEqual(json.loads(out)["fleet_count"], 4)

    def test_14_default_output_is_readable_not_json(self) -> None:
        code, out, _ = self._run("list")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("Fleet ("))
        self.assertIn("omni-helper-legacy", out)
        self.assertIn("00bot probe omni-helper-legacy", out)

    def test_15_bot_lookup_accepts_names_and_prefixes_and_errors_cleanly(self) -> None:
        ids = ["mentions-scout", "pr-surgeon", "release-drafter"]
        self.assertEqual(cli_ux.resolve_bot_id("PR Surgeon", ids, harness.slugify), "pr-surgeon")
        self.assertEqual(cli_ux.resolve_bot_id("mention", ids, harness.slugify), "mentions-scout")
        with self.assertRaises(cli_ux.BotNotFoundError) as ctx:
            cli_ux.resolve_bot_id("pr-surgen", ids, harness.slugify)
        self.assertIn("Did you mean: pr-surgeon", str(ctx.exception))
        with self.assertRaises(cli_ux.BotNotFoundError):  # too short to guess
            cli_ux.resolve_bot_id("re", ids, harness.slugify)
        with self.assertRaises(cli_ux.BotNotFoundError) as ambiguous:
            cli_ux.resolve_bot_id("scout", ["mentions-scout", "copyright-scout"], harness.slugify)
        self.assertIn("matches several bots", str(ambiguous.exception))

        code, out, err = self._run("probe", "definitely-not-a-bot")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("No bot named 'definitely-not-a-bot'", err)
        self.assertNotIn("Traceback", err)

    def test_16_mistyped_command_suggests_the_right_one(self) -> None:
        code, _, err = self._run("lsit")
        self.assertEqual(code, 2)
        self.assertIn("Did you mean: list", err)

    def test_17_draft_spec_from_sentence_passes_rubric(self) -> None:
        spec = cli_ux.draft_spec_from_description(
            "Summarize new GitHub issues every weekday at 9am, but never close or label issues"
        )
        self.assertEqual(spec["cron"], "0 9 * * 1-5")
        self.assertEqual(spec["surface"], "GitHub")
        self.assertIn("Never close or label issues", spec["anti_jobs"])
        self.assertFalse(spec["needs_approval_card"])
        self.assertNotIn("never", spec["job"].lower())

        side_effects = cli_ux.draft_spec_from_description("Post failing CI builds to Slack whenever a build is red")
        self.assertTrue(side_effects["needs_approval_card"])
        self.assertTrue(side_effects["wake"].startswith("Webhook event"))

        chat = cli_ux.draft_spec_from_description("Draft replies to customer emails in a friendly tone")
        self.assertEqual(chat["cron"], "")
        self.assertIn("Friendly", chat["voice"])

        with self.assertRaises(ValueError):
            cli_ux.draft_spec_from_description("hi")

    def test_18_design_dry_run_writes_nothing_and_from_creates_verified_bot(self) -> None:
        bot_dir = runtime_paths.data.agents / "nightly-digest-test"
        shutil.rmtree(bot_dir, ignore_errors=True)
        try:
            code, out, _ = self._run(
                "design", "--from", "summarize merged pull requests nightly", "--name", "nightly digest test",
                "--dry-run", "--json",
            )
            self.assertEqual(code, 0)
            draft = json.loads(out)
            self.assertEqual(draft["status"], "draft")
            self.assertTrue(draft["lint"]["passed"], draft["lint"])
            self.assertEqual(draft["spec"]["name"], "nightly digest test")  # explicit flag beats draft
            self.assertFalse(bot_dir.exists(), "dry run must not write a profile")

            code, out, _ = self._run("design", "--from", "summarize merged pull requests nightly",
                                     "--name", "nightly digest test", "--json")
            self.assertEqual(code, 0)
            created = json.loads(out)
            self.assertEqual(created["status"], "created_and_verified")
            self.assertTrue((bot_dir / "automations" / "nightly-digest-test-routine" / "automation.json").exists())
        finally:
            shutil.rmtree(bot_dir, ignore_errors=True)

        code, _, err = self._run("design", "--name", "half-specified")
        self.assertEqual(code, 1)
        self.assertIn("--from", err)

    def test_19_doctor_reports_checks_without_leaking_secret_values(self) -> None:
        fake_key = "test-" + "x" * 24
        old = os.environ.get("ANTHROPIC_API_KEY")
        os.environ["ANTHROPIC_API_KEY"] = fake_key
        try:
            code, out, _ = self._run("doctor", "--json")
        finally:
            if old is None:
                os.environ.pop("ANTHROPIC_API_KEY", None)
            else:
                os.environ["ANTHROPIC_API_KEY"] = old
        report = json.loads(out)
        self.assertEqual(code, 0 if report["ok"] else 1)
        ids = {c["id"] for c in report["checks"]}
        self.assertTrue({"python", "node", "factgate_build", "fleet", "llm_providers"} <= ids)
        self.assertIn("anthropic", next(c for c in report["checks"] if c["id"] == "llm_providers")["detail"])
        self.assertNotIn(fake_key, out)
        self.assertTrue(report["next_steps"])

    def test_fleet_listing_uses_the_shared_snapshot(self) -> None:
        snapshot = harness.load_fleet_bots()
        code, out, _ = self._run("list", "--json")
        self.assertEqual(code, 0)
        cli_bots = json.loads(out)["bots"]
        self.assertEqual(
            [(item["id"], item["rubric_score"]) for item in cli_bots],
            [(item["id"], item["rubric_score"]) for item in snapshot],
        )


class SecurityAndEvidenceTestSuite(IsolatedFleetTestCase):
    """Web UI access control and the rule that gate commands never invent facts."""

    def setUp(self) -> None:
        super().setUp()
        harness.bootstrap_harness(with_sample_fleet=True)

    def _request(self, url: str, method: str = "GET", body: bytes = b"", headers: dict = None) -> tuple:
        import urllib.error
        import urllib.request
        req = urllib.request.Request(url, data=body if method == "POST" else None, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")

    def test_20_web_ui_requires_token_same_origin_and_real_webhook_key(self) -> None:
        import threading
        self.assertEqual(web_ui.DEFAULT_HOST, "127.0.0.1")
        server = web_ui.make_server("127.0.0.1", 0, token="test-ui-token")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        auth = {"X-00bot-Token": "test-ui-token", "Content-Type": "application/json"}
        try:
            self.assertEqual(self._request(base + "/")[0], 200)
            self.assertEqual(self._request(base + "/api/fleet")[0], 401)
            self.assertEqual(self._request(base + "/api/fleet", headers={"X-00bot-Token": "wrong"})[0], 401)
            fleet_status, fleet_body = self._request(base + "/api/fleet", headers=auth)
            self.assertEqual(fleet_status, 200)
            web_bots = json.loads(fleet_body)["fleet"]
            snapshot = harness.load_fleet_bots()
            self.assertEqual(
                [(item["id"], item["rubric_score"]) for item in web_bots],
                [(item["id"], item["rubric_score"]) for item in snapshot],
            )

            design = json.dumps({"name": "csrf-bot"}).encode()
            status, _ = self._request(base + "/api/design", "POST", design, {**auth, "Origin": "http://attacker.invalid"})
            self.assertEqual(status, 403)
            self.assertEqual(self._request(base + "/api/design", "POST", design, {"Content-Type": "application/json"})[0], 401)
            self.assertFalse((runtime_paths.data.agents / "csrf-bot").exists())

            bad_secret = json.dumps({"connector": "ui-webhook-wake", "url": "file:///etc/passwd", "key": "k"}).encode()
            self.assertEqual(self._request(base + "/api/secret-request", "POST", bad_secret, auth)[0], 400)
            oversized = {**auth, "Content-Length": str(web_ui.MAX_BODY_BYTES + 1)}
            self.assertEqual(self._request(base + "/api/design", "POST", b"{}", oversized)[0], 413)

            web_ui.save_connector_secret("ui-webhook-wake", base + "/api/webhook/receive", "receiver-test-key")
            wake = json.dumps({"action": "noop_probe"}).encode()
            wrong = {"Authorization": "Bearer guess", "X-Automation-Key": "guess", "Content-Type": "application/json"}
            self.assertEqual(self._request(base + "/api/webhook/receive", "POST", wake, wrong)[0], 401)
            right = {"Authorization": "Bearer receiver-test-key", "X-Automation-Key": "receiver-test-key",
                     "Content-Type": "application/json"}
            status, body = self._request(base + "/api/webhook/receive", "POST", wake, right)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(body)["wake"]["silent"])
        finally:
            server.shutdown()
            server.server_close()

    def test_21_gate_commands_refuse_to_invent_commits_or_evidence(self) -> None:
        import subprocess
        import tempfile

        ws = Path(tempfile.mkdtemp(prefix="00bot_gate_facts_"))
        try:
            def git(*args: str) -> str:
                return subprocess.run(["git", *args], cwd=ws, check=True, capture_output=True, text=True).stdout.strip()
            git("init", "-q", "-b", "main")
            git("config", "user.name", "Gate Test")
            git("config", "user.email", "gate@example.invalid")
            git("config", "core.hooksPath", "/dev/null")
            (ws / "check.py").write_text("import sys; sys.exit(1)\n", encoding="utf-8")
            git("add", "check.py")
            git("commit", "-q", "-m", "baseline")
            head = git("rev-parse", "HEAD")

            def run(*argv: str) -> tuple:
                return run_cli("gate", *argv, "--workspace", str(ws), "--json")
            code, _, err = run("repair-create")
            self.assertEqual(code, 1)
            self.assertIn("--baseline-commit", err)

            base_args = ("repair-create", "--case-id", "FIX-101", "--title", "Exit code", "--symptom", "exits 1",
                         "--reproduce", "python3 check.py")
            code, _, err = run(*base_args, "--baseline-commit", "baseline-red-001")
            self.assertEqual(code, 1)
            self.assertIn("is not a commit", err)

            code, out, _ = run(*base_args, "--baseline-commit", "HEAD")
            self.assertEqual(code, 0)
            payload = json.loads(out)["payload"]
            self.assertEqual(payload["stage"], "reported")
            self.assertEqual(payload["baseline"]["commit"], head)
            self.assertNotIn("candidate", payload)
            self.assertEqual(payload["phases"]["reproduction"][0]["command"], ["python3", "check.py"])
            self.assertEqual(payload["phases"]["targeted"], [])

            code, _, err = run("capture-knowledge", "--title", "t", "--symptom", "s", "--impact", "i", "--cause", "c",
                               "--resolution", "r", "--rule", "rule", "--evidence", "missing/report.json")
            self.assertEqual(code, 1)
            self.assertIn("--evidence must be an existing", err)
            self.assertFalse((ws / "docs" / "knowledge").exists())
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    def test_22_bridge_reads_repairs_path_from_config(self) -> None:
        import tempfile

        ws = Path(tempfile.mkdtemp(prefix="factgate-config-py-"))
        try:
            self.assertIsNone(factgate_bridge.project_config_path(ws))
            self.assertEqual(factgate_bridge._repairs_dir(ws), ws / ".factgate" / "repairs")
            (ws / "factgate.config.json").write_text(
                json.dumps({"paths": {"repairs": "evidence/repairs"}}), encoding="utf-8"
            )
            self.assertEqual(factgate_bridge.project_config_path(ws), ws / "factgate.config.json")
            # An initialized workspace is left alone by init.
            self.assertTrue(factgate_bridge.init_factgate_layout(ws)["alreadyInitialized"])
            self.assertEqual(factgate_bridge._repairs_dir(ws), ws / "evidence" / "repairs")
            (ws / "factgate.config.json").write_text(
                json.dumps({"paths": {"repairs": "../outside"}}), encoding="utf-8"
            )
            with self.assertRaises(ValueError):
                factgate_bridge._repairs_dir(ws)
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    def test_23_main_entry_and_unified_skills_and_audit_bridge(self) -> None:
        import audit_bridge
        import mcp_server

        skill_dirs = sorted(p.parent.name for p in (runtime_paths.PACKAGE_ROOT / "skills").glob("*/SKILL.md"))
        self.assertEqual(
            skill_dirs,
            [
                "00bot",
                "00bot-audit",
                "00bot-bot",
                "00bot-copy",
                "00bot-diagnose",
                "00bot-gate",
                "00bot-spec",
            ],
        )

        menu = audit_bridge.build_audit_menu(runtime_paths.PACKAGE_ROOT)
        self.assertTrue(menu["ok"])
        self.assertEqual(len(menu["audit_subcommands"]), 20)
        self.assertTrue({"triage", "flaky"} <= {item["subcommand"] for item in menu["audit_subcommands"]})
        self.assertIn("bugs", [item["subcommand"] for item in menu["audit_subcommands"]])
        self.assertEqual(len(menu["copy_subcommands"]), 6)
        self.assertIn("skill-repo", menu["recommended"]["00bot_audit"])

        gov = audit_bridge.run_governance_audit(runtime_paths.PACKAGE_ROOT)
        self.assertTrue(gov["ok"], f"Governance errors: {gov['errors']}, warnings: {gov['warnings']}")
        self.assertEqual(len(gov["checked_skills"]), 7)
        self.assertEqual(gov["errors"], [])
        self.assertEqual(gov["warnings"], [])

        art = audit_bridge.run_artifact_probe(runtime_paths.PACKAGE_ROOT, max_depth=4)
        self.assertTrue(art["ok"])
        self.assertGreater(art["summary"]["logical_files"], 20)

        for tool_name, args in (
            ("00bot_audit_router", {"workspace": str(runtime_paths.PACKAGE_ROOT)}),
            ("00bot_audit_governance", {"workspace": str(runtime_paths.PACKAGE_ROOT)}),
            ("00bot_scan_artifacts", {"workspace": str(runtime_paths.PACKAGE_ROOT), "max_depth": 3}),
        ):
            rpc = mcp_server.process_rpc_request({
                "jsonrpc": "2.0",
                "id": 230,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": args},
            })
            self.assertFalse(rpc["result"]["isError"], f"MCP tool {tool_name} failed: {rpc}")
            payload = json.loads(rpc["result"]["content"][0]["text"])
            self.assertTrue(payload["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
