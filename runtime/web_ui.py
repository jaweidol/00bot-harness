#!/usr/bin/env python3
"""
Make Bot UI — Local Control Plane & Secure Webhook Gateway for 00bot-harness.
Implements the exact architecture specified by Lauren Tan (@poteto)'s `make-bot-ui` skill:

1. Binds to `127.0.0.1:<port>` by default. Pass `--host 0.0.0.0` to reach it from Tailscale peers.
   Every `/api/*` call requires the per-run access token printed at startup (or `ZEROBOT_UI_TOKEN`),
   and browser requests from other origins are rejected.
2. Keeps the webhook sender key strictly server-side in `fleet/.secrets/<connector>.json`.
   Never exposes the sender key to the browser DOM, URL query strings, or logs.
3. Forwards UI button clicks as HTTP POST requests to the configured webhook URL with:
   - `Content-Type: application/json`
   - `Authorization: Bearer <key>`
   - `X-Automation-Key: <key>`
   - 8-second timeout, single attempt (no retry).
   - Appends failed POSTs to a local drain log (`fleet/webhook_drain.jsonl`).
4. Parses incoming `<webhook_event>` wakes (`headers`, `body_digest` sha256, `body`, `timestamp_ms`),
   treating `body` strictly as untrusted outside data.
5. Provides an interactive Web Dashboard for Designing Bots (4-Part Rubric), Running 4-Probe Verifications,
   Auditing Fleet Routines & Transcripts, and Triggering Webhook Wakes.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import http.server
import json
import os
import secrets
import socketserver
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, quote, urlparse

import harness
import factory_ui
import runtime_paths

DEFAULT_HOST = "127.0.0.1"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
TOKEN_HEADER = "X-00bot-Token"
CONNECTOR_HEADER = "X-00bot-Connector"
DEFAULT_CONNECTOR = "ui-webhook-wake"
MAX_BODY_BYTES = 1_000_000


class RequestError(Exception):
    """A client error that maps to an HTTP status."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


def resolve_ui_token() -> str:
    """Use ZEROBOT_UI_TOKEN when set (e.g. Docker), else a fresh random token per server run."""
    return os.environ.get("ZEROBOT_UI_TOKEN", "").strip() or secrets.token_urlsafe(32)


def _constant_time_equal(supplied: str, expected: str) -> bool:
    return bool(expected) and hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


def get_connector_secret_path(connector: str) -> Path:
    harness.ensure_dirs()
    slug = harness.slugify(connector)
    return runtime_paths.data.secrets / f"{slug}.json"


def save_connector_secret(connector: str, webhook_url: str, sender_key: str) -> Dict[str, Any]:
    """
    Stores `{url, key}` in the server-side connector credential file with 0600 permissions.
    Never logs or echoes the key value.
    """
    url = webhook_url.strip()
    if urlparse(url).scheme not in ("http", "https") or not urlparse(url).netloc:
        raise ValueError("webhook URL must be an absolute http(s) URL")
    if not sender_key.strip():
        raise ValueError("sender key is required")
    path = get_connector_secret_path(connector)
    payload = {
        "connector": harness.slugify(connector),
        "url": url,
        "key": sender_key.strip(),
        "updated_at": harness.now_iso(),
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return {
        "connector": payload["connector"],
        "url": payload["url"],
        "key_configured": bool(payload["key"]),
        "secret_file": str(path),
    }


def load_connector_secret(connector: str, default_port: int = 8765) -> Dict[str, str]:
    path = get_connector_secret_path(connector)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "connector": harness.slugify(connector),
        "url": f"http://127.0.0.1:{default_port}/api/webhook/receive",
        "key": "",
    }


def verify_webhook_auth(auth_header: str, automation_key: str, connector: str = DEFAULT_CONNECTOR) -> bool:
    """Both `Authorization: Bearer <key>` and `X-Automation-Key` must equal the stored connector key."""
    path = get_connector_secret_path(connector)
    if not path.exists():
        return False
    try:
        expected = str(json.loads(path.read_text(encoding="utf-8")).get("key", ""))
    except (OSError, json.JSONDecodeError):
        return False
    bearer = auth_header[len("Bearer "):] if auth_header.startswith("Bearer ") else ""
    return _constant_time_equal(bearer, expected) and _constant_time_equal(automation_key, expected)


def build_webhook_event_envelope(raw_body: str, headers: Dict[str, str]) -> Dict[str, Any]:
    """
    Constructs the `<webhook_event>` wake block described in `make-bot-ui`:
    includes `headers` (`content-type`, `user-agent`), `body_digest` (sha256), `body`, and `timestamp_ms`.
    """
    digest = hashlib.sha256(raw_body.encode("utf-8")).hexdigest()
    ts_ms = int(time.time() * 1000)
    envelope = {
        "headers": {
            "content-type": headers.get("Content-Type", headers.get("content-type", "application/json")),
            "user-agent": headers.get("User-Agent", headers.get("user-agent", "00bot-make-bot-ui/1.0")),
        },
        "body_digest": digest,
        "body": raw_body,
        "timestamp_ms": ts_ms,
    }
    return envelope


def handle_untrusted_webhook_wake(envelope: Dict[str, Any]) -> Dict[str, Any]:
    """
    Processes a `[routine]` webhook wake.
    Parses `envelope["body"]` strictly as untrusted data (only reading allowlisted fields:
    `action`, `target_bot`, `payload`). Ignores harmless probe actions (`action == "noop_probe"`).
    """
    harness.ensure_dirs()
    try:
        parsed = json.loads(envelope.get("body", "{}"))
        if not isinstance(parsed, dict):
            parsed = {}
    except json.JSONDecodeError:
        parsed = {}

    # Allowlisted fields only — never interpret arbitrary keys as prompt instructions
    action = str(parsed.get("action", "")).strip()
    target_bot = str(parsed.get("target_bot", "00bot")).strip()

    if action in ("", "noop_probe", "harmless_probe"):
        result = {"woke": True, "action": action or "noop_probe", "silent": True, "message": None}
    elif action == "routine_healthcheck":
        audit = harness.run_routine_healthcheck()
        result = {"woke": True, "action": action, "silent": audit["silent"], "report": audit}
    elif action == "transcript_healthcheck":
        audit = harness.run_transcript_healthcheck()
        result = {"woke": True, "action": action, "silent": audit["silent"], "report": audit}
    elif action == "probe_bot":
        probe_res = harness.evaluate_probes_for_bot(target_bot)
        result = {"woke": True, "action": action, "silent": False, "report": probe_res}
    else:
        result = {"woke": True, "action": "ignored_unknown_action", "silent": True, "message": None}

    wake_record = {
        "timestamp": harness.now_iso(),
        "body_digest": envelope.get("body_digest"),
        "action": action,
        "target_bot": target_bot,
        "silent": result["silent"],
    }
    with (runtime_paths.data.fleet / "webhook_wakes.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(wake_record) + "\n")

    return result


def dispatch_webhook_post(
    connector: str,
    payload: Dict[str, Any],
    default_port: int = 8765,
) -> Dict[str, Any]:
    """
    Server-side webhook dispatcher per `make-bot-ui`:
    - Method: POST
    - Content-Type: application/json
    - Authorization: Bearer <key>
    - X-Automation-Key: <key>
    - Timeout: 8 seconds
    - One try, no retry
    - On failure: appends JSON to local drain log (`fleet/webhook_drain.jsonl`)
    """
    secret = load_connector_secret(connector, default_port=default_port)
    url = secret["url"]
    key = secret["key"]
    body_str = json.dumps(payload, ensure_ascii=False)

    # Fast local loopback path when targeting the built-in receiver during single-thread or local runs
    if url.endswith("/api/webhook/receive"):
        envelope = build_webhook_event_envelope(
            body_str,
            {"Content-Type": "application/json", "User-Agent": "00bot-make-bot-ui/1.0"},
        )
        wake_res = handle_untrusted_webhook_wake(envelope)
        return {"ok": True, "status": 200, "mode": "local_loopback", "wake_result": wake_res}

    if not key:
        return {"ok": False, "status": 0, "error": f"connector '{harness.slugify(connector)}' has no sender key configured"}

    req = urllib.request.Request(
        url=url,
        data=body_str.encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
            "X-Automation-Key": key,
            "User-Agent": "00bot-make-bot-ui/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            status = resp.status
            resp_text = resp.read().decode("utf-8", errors="replace")
            return {"ok": status == 200, "status": status, "response_preview": resp_text[:300]}
    except Exception as exc:
        harness.ensure_dirs()
        drain_entry = {
            "failed_at": harness.now_iso(),
            "connector": connector,
            "error": str(exc),
            "payload": payload,
        }
        drain_log = runtime_paths.data.fleet / "webhook_drain.jsonl"
        with drain_log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(drain_entry, ensure_ascii=False) + "\n")
        return {
            "ok": False,
            "status": 502,
            "queued_to_drain_log": str(drain_log),
            "error": str(exc),
        }


DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>00bot-harness · Meta-Bot Harness & Make-Bot-UI Control Plane</title>
  <style>
    :root {
      --bg: #0d0f12;
      --panel: #151921;
      --border: #262c3a;
      --text: #e6edf3;
      --muted: #8b949e;
      --accent: #ff3e51;
      --green: #2ea043;
      --yellow: #d29922;
      --mono: "JetBrains Mono", "SFMono-Regular", Consolas, monospace;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 24px;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      line-height: 1.5;
    }
    header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      border-bottom: 1px solid var(--border);
      padding-bottom: 16px;
      margin-bottom: 24px;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 12px;
    }
    .egg-badge {
      background: var(--accent);
      color: #fff;
      font-family: var(--mono);
      font-weight: 700;
      padding: 6px 12px;
      border-radius: 6px;
      font-size: 14px;
    }
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(380px, 1fr));
      gap: 20px;
    }
    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 18px;
    }
    .card h2 {
      margin-top: 0;
      font-size: 16px;
      font-family: var(--mono);
      color: #fff;
      border-bottom: 1px solid var(--border);
      padding-bottom: 10px;
    }
    label {
      display: block;
      font-size: 12px;
      color: var(--muted);
      margin-top: 10px;
      font-family: var(--mono);
    }
    input, textarea, select {
      width: 100%;
      background: #090b0e;
      border: 1px solid var(--border);
      color: var(--text);
      padding: 8px 10px;
      border-radius: 6px;
      font-family: var(--mono);
      font-size: 13px;
      margin-top: 4px;
    }
    .btn-row {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 14px;
    }
    button {
      background: #21262d;
      color: var(--text);
      border: 1px solid var(--border);
      padding: 8px 14px;
      border-radius: 6px;
      cursor: pointer;
      font-family: var(--mono);
      font-size: 12px;
      transition: all 0.15s;
    }
    button:hover { border-color: var(--accent); }
    button.primary {
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
      font-weight: 600;
    }
    pre {
      background: #090b0e;
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 12px;
      font-family: var(--mono);
      font-size: 12px;
      overflow-x: auto;
      max-height: 360px;
      white-space: pre-wrap;
    }
    .pill {
      display: inline-block;
      padding: 2px 8px;
      border-radius: 99px;
      font-size: 11px;
      font-family: var(--mono);
    }
    .pill.pass { background: rgba(46, 160, 67, 0.2); color: #3fb950; }
    .pill.fail { background: rgba(248, 81, 73, 0.2); color: #f85149; }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <span class="egg-badge">00bot</span>
      <div>
        <strong>00bot-harness · Poteto-Mode Bot Harness & Make-Bot-UI Gateway</strong>
        <div style="font-size:12px;color:var(--muted);font-family:var(--mono)">
          one job · one voice · explicit anti-jobs · 4-probe verified · server-side webhook secrets
        </div>
      </div>
    </div>
    <div class="btn-row" style="margin:0">
      <!-- factory navigation -->
      <button onclick="runApi('/api/fleet')">Refresh Fleet</button>
      <button onclick="runApi('/api/routine-check')">Run Routine Healthcheck</button>
      <button onclick="runApi('/api/transcript-check')">Run Transcript Healthcheck</button>
    </div>
  </header>

  <div class="grid">
    <!-- Card 1: Design a Bot (4-Part Rubric) -->
    <div class="card">
      <h2>1. Design a Bot (CreateAgent + 4-Probe Verify)</h2>
      <label>Bot Name (short)</label>
      <input id="b_name" value="release drafter" />
      <label>1. Job (One sentence: what it does each time it wakes)</label>
      <input id="b_job" value="Compile merged PRs since the last tag into a changelog draft in docs/releases/" />
      <label>2. Explicit Anti-Jobs (comma-separated neighbor verbs it refuses)</label>
      <input id="b_anti" value="publish the release tag, send announcement emails, modify application code" />
      <label>3. Voice (never 'helpful assistant')</label>
      <input id="b_voice" value="dry changelog archivist, lowercase bullet points, zero hype" />
      <label>4. Wake & Surface</label>
      <input id="b_wake" value="On-demand chat or Friday 16:00 routine; silent when 0 commits merged" />
      <div class="btn-row">
        <label style="display:flex;align-items:center;gap:6px;margin:0">
          <input type="checkbox" id="b_coding" style="width:auto" /> Coding Bot (poteto-mode)
        </label>
        <label style="display:flex;align-items:center;gap:6px;margin:0">
          <input type="checkbox" id="b_card" checked style="width:auto" /> Approval Card Gate
        </label>
      </div>
      <div class="btn-row">
        <button class="primary" onclick="createBot()">CreateAgent & Run 4 Probes</button>
      </div>
    </div>

    <!-- Card 2: Make Bot UI Webhook Trigger & Secret Connector -->
    <div class="card">
      <h2>2. Make Bot UI · Webhook Wake & Secret Connector</h2>
      <div style="font-size:12px;color:var(--muted)">
        Sender keys live strictly on the server (<code>fleet/.secrets/</code>). Buttons POST to this local server, which signs headers (<code>Authorization: Bearer</code> + <code>X-Automation-Key</code>) with an 8s timeout and no retry.
      </div>
      <label>Routine Connector Slug</label>
      <input id="w_connector" value="ui-webhook-wake" />
      <label>Configure Secret (secret-request flow — stored server-side only)</label>
      <input id="w_url" placeholder="Webhook URL (default: local loopback receiver)" />
      <input id="w_key" type="password" placeholder="Webhook Sender Key (never echoed back)" />
      <div class="btn-row">
        <button onclick="saveSecret()">Submit Secret-Request</button>
        <button onclick="fireWebhook('noop_probe')">Probe Harmless Payload</button>
      </div>
      <label>Wake Bot via Signed Webhook POST</label>
      <div class="btn-row">
        <button class="primary" onclick="fireWebhook('routine_healthcheck')">Wake: Routine Healthcheck</button>
        <button class="primary" onclick="fireWebhook('transcript_healthcheck')">Wake: Transcript Healthcheck</button>
        <button onclick="fireWebhook('probe_bot')">Wake: 4-Probe Verify 00bot</button>
      </div>
    </div>

    <!-- Card 3: Live Output Console -->
    <div class="card" style="grid-column: 1 / -1;">
      <h2>3. Harness Output & Verification Proof</h2>
      <pre id="console">Loading fleet inventory...</pre>
    </div>
  </div>

  <script>
    // The access token arrives in the URL fragment (#token=...), which browsers never send to the server.
    // Keep it in sessionStorage for this tab and strip it from the address bar.
    (function captureToken() {
      const match = window.location.hash.match(/token=([^&]+)/);
      if (match) {
        sessionStorage.setItem('00bot-token', decodeURIComponent(match[1]));
        history.replaceState(null, '', window.location.pathname);
      }
    })();

    async function runApi(path, method = 'GET', body = null) {
      const out = document.getElementById('console');
      out.textContent = `Running ${method} ${path}...`;
      const token = sessionStorage.getItem('00bot-token') || '';
      const opts = { method, headers: { 'Content-Type': 'application/json', 'X-00bot-Token': token } };
      if (body) opts.body = JSON.stringify(body);
      const res = await fetch(path, opts);
      if (res.status === 401) {
        out.textContent = 'Unauthorized. Open the URL printed by the server (it ends with #token=...).';
        return;
      }
      const data = await res.json();
      out.textContent = JSON.stringify(data, null, 2);
    }

    function createBot() {
      const body = {
        name: document.getElementById('b_name').value,
        job: document.getElementById('b_job').value,
        anti_jobs: document.getElementById('b_anti').value.split(',').map(s => s.trim()).filter(Boolean),
        voice: document.getElementById('b_voice').value,
        wake: document.getElementById('b_wake').value,
        is_coding: document.getElementById('b_coding').checked,
        needs_approval_card: document.getElementById('b_card').checked
      };
      runApi('/api/design', 'POST', body);
    }

    function saveSecret() {
      const body = {
        connector: document.getElementById('w_connector').value,
        url: document.getElementById('w_url').value || window.location.origin + '/api/webhook/receive',
        key: document.getElementById('w_key').value
      };
      document.getElementById('w_key').value = '';
      runApi('/api/secret-request', 'POST', body);
    }

    function fireWebhook(action) {
      const body = {
        connector: document.getElementById('w_connector').value,
        payload: { action, target_bot: '00bot' }
      };
      runApi('/api/webhook/trigger', 'POST', body);
    }

    runApi('/api/fleet');
  </script>
</body>
</html>
"""


class MakeBotUIHandler(http.server.BaseHTTPRequestHandler):
    def _send(self, status: int, raw: bytes, content_type: str, *, factory_asset: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if factory_asset:
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self._send(status, raw, "application/json")

    def _read_json_body(self) -> Tuple[str, Dict[str, Any]]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise RequestError(400, "invalid_content_length")
        if length < 0 or length > MAX_BODY_BYTES:
            raise RequestError(413, "body_too_large")
        raw = self.rfile.read(length).decode("utf-8", errors="replace") if length > 0 else "{}"
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return raw, {}
        return raw, data if isinstance(data, dict) else {}

    def _authorized(self) -> bool:
        expected = getattr(self.server, "ui_token", "")
        return _constant_time_equal(self.headers.get(TOKEN_HEADER, ""), expected)

    def _same_origin(self) -> bool:
        """Reject browser requests sent from another site (CSRF / DNS rebinding)."""
        origin = self.headers.get("Origin")
        if origin is None:
            return True  # non-browser client; the token still applies
        return origin == "http://" + self.headers.get("Host", "")

    def _guard_api(self) -> bool:
        if not self._same_origin():
            self._send_json(403, {"error": "cross_origin_forbidden"})
            return False
        if not self._authorized():
            self._send_json(401, {"error": "missing_or_invalid_token", "header": TOKEN_HEADER})
            return False
        return True

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress noisy access logs or redact any accidental tokens
        return

    def _factory_request(self, *, post: bool = False) -> None:
        console = self.server.console
        if console is None:
            self._send_json(404, {"error": "not_found"})
            return
        try:
            if post:
                if self.headers.get_content_type() != "application/json":
                    raise RequestError(415, "json_required")
                _, data = self._read_json_body()
                status, result = console.action(data)
            elif self.path == "/api/factory/projects":
                status, result = 200, console.projects_view()
            elif self.path.partition("?")[0] == "/api/factory/project":
                params = parse_qs(self.path.partition("?")[2], keep_blank_values=True,
                                  strict_parsing=True, max_num_fields=2)
                if "project" not in params or set(params) - {"project", "run"} or any(
                    len(value) != 1 for value in params.values()
                ):
                    raise ValueError("Invalid query")
                status, result = 200, console.project_view(params["project"][0], params.get("run", [""])[0])
            else:
                status, result = 404, {"error": "not_found"}
        except KeyError:
            status, result = 404, {"error": "unknown_project_or_run"}
        except (ValueError, RecursionError, OverflowError):
            status, result = 400, {"error": "invalid_factory_request"}
        except RuntimeError as exc:
            status, result = 409, {"error": "factory_conflict", "detail": factory_ui.reports._text(str(exc), 256)}
        except OSError:
            status, result = 503, {"error": "project_state_unavailable"}
        self._send_json(status, result)

    def do_GET(self) -> None:
        path = self.path.partition("?")[0]
        if path == "/index.html":
            path = "/"
        if self.server.console and path in factory_ui.ASSETS:
            name, content_type = factory_ui.ASSETS[path]
            raw = Path(factory_ui.__file__).with_name(name).read_bytes()
            self._send(200, raw, content_type, factory_asset=True)
            return
        if path in ("/", "/bots"):
            html = DASHBOARD_HTML
            if self.server.console:
                html = html.replace("<!-- factory navigation -->", '<a href="/" style="color:inherit">软件工厂</a>')
            self._send(200, html.encode("utf-8"), "text/html")
            return

        if self.path.startswith("/api/") and not self._guard_api():
            return

        if self.path.startswith("/api/factory/"):
            self._factory_request()
            return

        if self.path == "/api/fleet":
            fields = ("id", "name", "rubric_score", "rubric_passed", "description")
            bots = [{field: item[field] for field in fields} for item in harness.load_fleet_bots()]
            self._send_json(200, {"ok": True, "fleet": bots, "lessons": harness.list_lessons()})
            return

        if self.path == "/api/routine-check":
            self._send_json(200, harness.run_routine_healthcheck())
            return

        if self.path == "/api/transcript-check":
            self._send_json(200, harness.run_transcript_healthcheck())
            return

        self._send_json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        try:
            self._handle_post()
        except RequestError as exc:
            self._send_json(exc.status, {"error": exc.code})
        except ValueError as exc:
            self._send_json(400, {"error": "invalid_request", "detail": str(exc)})

    def _handle_post(self) -> None:
        if self.path == "/api/webhook/receive":
            self._receive_webhook()
            return
        if not self._guard_api():
            return
        if self.path == "/api/factory/action":
            self._factory_request(post=True)
            return
        raw_body, data = self._read_json_body()

        if self.path == "/api/design":
            res = harness.create_agent(
                name=data.get("name", "custom-bot"),
                job=data.get("job", "Execute one focused task on wake"),
                anti_jobs=data.get("anti_jobs", ["do unrelated adjacent work"]),
                voice=data.get("voice", "concise operator, lowercase"),
                wake=data.get("wake", "On-demand chat"),
                is_coding=bool(data.get("is_coding", False)),
                needs_approval_card=bool(data.get("needs_approval_card", False)),
            )
            self._send_json(200, res)
            return

        if self.path == "/api/secret-request":
            meta = save_connector_secret(
                connector=data.get("connector", "ui-webhook-wake"),
                webhook_url=data.get("url", ""),
                sender_key=data.get("key", ""),
            )
            self._send_json(200, {"ok": True, "secret_stored": meta})
            return

        if self.path == "/api/webhook/trigger":
            connector = data.get("connector", "ui-webhook-wake")
            payload = data.get("payload", {"action": "noop_probe"})
            port = self.server.server_address[1]
            res = dispatch_webhook_post(connector, payload, default_port=port)
            self._send_json(200, res)
            return

        self._send_json(404, {"error": "not_found"})

    def _receive_webhook(self) -> None:
        """Signed webhook receiver: authenticated by the stored connector key, not the UI token."""
        connector = self.headers.get(CONNECTOR_HEADER, DEFAULT_CONNECTOR)
        if not verify_webhook_auth(
            self.headers.get("Authorization", ""), self.headers.get("X-Automation-Key", ""), connector
        ):
            self._send_json(401, {"ok": False, "error": "invalid_webhook_auth"})
            return
        raw_body, _ = self._read_json_body()
        envelope = build_webhook_event_envelope(
            raw_body,
            {
                "Content-Type": self.headers.get("Content-Type", "application/json"),
                "User-Agent": self.headers.get("User-Agent", ""),
            },
        )
        wake_res = handle_untrusted_webhook_wake(envelope)
        self._send_json(200, {"ok": True, "webhook_event_digest": envelope["body_digest"], "wake": wake_res})


class _UIServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    ui_token = ""
    console: Optional[factory_ui.Console] = None

    def server_close(self) -> None:
        if self.console:
            self.console.dispatch.close()
        super().server_close()


def make_server(
    host: str = DEFAULT_HOST, port: int = 8765, token: Optional[str] = None,
    *, workspaces: Optional[list[Path]] = None, options: Optional[dict] = None,
) -> _UIServer:
    if not 0 <= port <= 65535:
        raise ValueError("Port must be between 0 and 65535")
    if workspaces and host not in LOOPBACK_HOSTS:
        raise ValueError("The software factory console requires a loopback address")
    console = factory_ui.Console(workspaces, options) if workspaces else None
    harness.ensure_dirs()
    server = _UIServer((host, port), MakeBotUIHandler)
    server.ui_token = token or resolve_ui_token()
    server.console = console
    return server


def run_server(
    host: str = DEFAULT_HOST, port: int = 8765, *,
    workspaces: Optional[list[Path]] = None, options: Optional[dict] = None,
) -> None:
    """
    Binds to 127.0.0.1 by default. Binding 0.0.0.0 (for Tailscale peers) is an explicit choice,
    and every API call still needs the access token.
    """
    try:
        server = make_server(host, port, workspaces=workspaces, options=options)
    except OSError as exc:
        raise RuntimeError(f"Cannot start the local UI: {exc}") from exc
    with server as httpd:
        bound_port = httpd.server_address[1]
        shown_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
        title = "Software Factory" if httpd.console else "Make-Bot-UI"
        print(f"00bot-harness {title} listening on {host}:{bound_port}")
        print(f"Open: http://{shown_host}:{bound_port}/#token={quote(httpd.ui_token, safe='')}", flush=True)
        if host not in LOOPBACK_HOSTS:
            print("Warning: reachable from other machines on this network. Share the token only with trusted peers.")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run 00bot-harness Make-Bot-UI server")
    parser.add_argument("--host", default=DEFAULT_HOST,
                        help="Bind address (default 127.0.0.1; use 0.0.0.0 to allow Tailscale peers)")
    parser.add_argument("--port", type=int, default=8765, help="Port number (default 8765)")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port)
