# Design: verifiable fix evidence for web pages

## Flow

```text
00bot capture run --plan .00bot/capture/login.json --phase baseline   (buggy commit, expect fail)
00bot capture run --plan .00bot/capture/login.json --phase candidate  (fixed commit, expect pass)
00bot capture compare --baseline <record> --candidate <record>        -> reproduced-and-fixed
00bot capture verify <record>                                         -> media digests match
```

The Python runtime (`runtime/capture.py`) validates the plan and host boundary, runs preflight, starts `node runtime/capture_runner.mjs` with `shell=False` and a bounded timeout, hashes the media and writes the record. The Node runner only drives the browser. It reads one JSON spec on stdin and prints one JSON result on stdout.

## Plan

```json
{
  "schemaVersion": 1,
  "id": "login-error",
  "baseUrl": "http://127.0.0.1:3000",
  "viewport": { "width": 1280, "height": 720 },
  "stepTimeoutMs": 10000,
  "video": true,
  "steps": [
    { "id": "open", "action": "goto", "url": "/login" },
    { "id": "email", "action": "fill", "selector": "#email", "value": "user@example.invalid" },
    { "id": "submit", "action": "click", "selector": "button[type=submit]" },
    { "id": "message", "action": "expectText", "selector": ".error", "text": "Invalid password" }
  ]
}
```

Actions and required fields: `goto` (`url`), `click` (`selector`), `fill` (`selector`, `value`), `press` (`selector`, `key`), `waitFor` (`selector`), `expectText` (`selector`, `text`), `expectVisible` (`selector`), `expectUrl` (`url`, matched as a substring of the current URL). Step ids are unique kebab-case. A plan has 1 to 100 steps. `stepTimeoutMs` is 1,000 to 120,000 (default 10,000). The plan digest is the SHA-256 of its canonical JSON (sorted keys, no whitespace).

## Host boundary

Allowed: `localhost`, `127.0.0.1`, `::1`, names ending in `.localhost` or `.test`, and each `--allow-host` value. `data:`, `blob:` and `about:` URLs are allowed. The base URL and every `goto` URL are checked before launch. During the run every request is routed: allowed requests continue, others are aborted and counted as `blockedRequests`.

## Runtime media

`$ZEROBOT_HOME/projects/<project-key>/captures/<run-id>/` holds `step-NN-<step-id>.png` and `video.webm`. Nothing in this folder is committed.

## Record

Written to `.factgate/captures/<plan-id>/<run-id>.json` when `factgate.config.json` exists, else `.00bot/captures/<plan-id>/<run-id>.json`.

```json
{
  "schemaVersion": 1, "kind": "00bot-capture",
  "planId": "login-error", "plan": ".00bot/capture/login.json", "planDigest": "<sha256>",
  "phase": "baseline", "runId": "<run-id>",
  "startedAt": "2026-12-21T10:00:00Z", "finishedAt": "2026-12-21T10:00:04Z",
  "revision": { "commit": "<sha>", "dirty": false },
  "tool": { "playwright": "1.62.1", "browser": "chromium 140.0" },
  "outcome": "fail", "failedStep": "message", "reasons": [],
  "steps": [
    { "id": "open", "action": "goto", "status": "pass", "durationMs": 310,
      "screenshot": { "file": "step-01-open.png", "sha256": "<sha256>", "bytes": 18234 } }
  ],
  "video": { "file": "video.webm", "sha256": "<sha256>", "bytes": 120044 },
  "blockedRequests": 0,
  "media": "$ZEROBOT_HOME/projects/<project-key>/captures/<run-id>"
}
```

`revision.dirty` ignores the capture record folders, so writing one record does not make the next run dirty. Step errors keep the first line of the browser error, capped at 300 characters, with the media folder path removed. Page text is never copied into the record except the plan's own expected text.

## Compare verdicts

`reproduced-and-fixed` requires: same `planDigest`; baseline `outcome` = `fail`; candidate `outcome` = `pass`; both `revision.commit` known, different and not dirty. Otherwise the verdict is `not-qualified` with every failed reason: `plan-changed`, `blocked`, `baseline-did-not-fail`, `candidate-did-not-pass`, `unknown-revision`, `dirty-revision`, `same-revision`. Compare also re-hashes local media when present and reports `media` as `verified`, `missing` or `changed`. Changed media disqualifies the verdict; missing media is reported but does not.

## Exit codes

`run`: 0 pass, 1 fail, 2 blocked or refused. `preflight`: 0 ready, 2 blocked. `verify`: 0 all match, 1 missing or changed. `compare`: 0 qualified, 1 not qualified.
