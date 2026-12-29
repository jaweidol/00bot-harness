<p align="center">
  <img src="docs/assets/factgate-hero.webp" alt="00-Astro levitating satin-white AI core beside translucent cobalt and violet governance cards" width="100%" />
</p>

# `00bot-harness` User Guide

**Languages:** **English** | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md)

`00bot-harness` is an engineering toolkit for Antigravity, Claude Code, Codex, and Cursor. Pick the workflow that fits your task:

1. **Code and performance reviews (`00bot-audit`)**: Look for bugs, access control gaps, slow SQL, deadlocks, bottlenecks and missing tests without changing source files.
2. **[Cross-platform UI checks](#frontend-checks) and interaction regression tests (`00bot audit ui` / `00bot capture`)**: Check desktop and mobile web layouts and requests, inspect WeChat mini program and native iOS/Android screens, and compare screenshots. Use `capture` for scripted web interactions and assertions.
3. **Request, video and device diagnosis (`00bot-diagnose`)**: Trace failing requests, reconstruct a bug from a recording or check it on an Android or iOS device.
4. **Bug repair and delivery gates (`00bot gate`)**: Check reproduction, fix and regression evidence. Keep source, acceptance and release facts separate.
5. **Requirements and design (`00bot-spec`)**: Explore the scope of a change and document the proposal and tasks in OpenSpec.
6. **Bot design and fleet checks (`00bot-bot`)**: Design focused bots, probe their behavior and check scheduled tasks for token waste.
7. **Copy and compliance (`00bot-copy`)**: Check UI messages and guides against the product, remove jargon and polish the writing.

---

## 1. Install & Health Check (1 Minute)

```bash
cd /path/to/00bot-harness

# Build TypeScript gates, register `00bot` CLI in ~/.local/bin, and sync the 00bot entry plus 6 specialist skills
bash install.sh

# Verify Python, Node, FactGate build, and fleet setup
00bot doctor
```

Chat commands use `/00bot` for the main entry or `/00bot-*` for specialist modes. Terminal commands start with `00bot` and are not one-to-one equivalents. If `00bot audit --help` lacks `ui`, try `node bin/00bot.js audit ui` from this checkout and use `type -a 00bot` to check for an older installation.

---

## 2. Chat Slash / Natural-Language Skills (`$00bot` Main Entry)

Use **`$00bot`** or **`/00bot`** as the single main entry. It classifies the request and selects one of six progressive-disclosure specialist skills. It prefers concise Chinese, keeps audits and bug discovery read-only, and does not write or publish without explicit authorization. Calling `/00bot` with no task opens the specialist menu.

| Skill | When to Use | Example Invocations |
| :--- | :--- | :--- |
| **[00bot-audit](skills/00bot-audit/SKILL.md)** | Find bugs, review responsive layouts, security, SQL/indexes, concurrency, module structure, pipelines or documentation governance | `/00bot-audit` (menu)<br>`/00bot-audit bugs`<br>`/00bot-audit ui`<br>`/00bot-audit security db`<br>`/00bot-audit perf`<br>`/00bot-audit agents` |
| **[00bot-diagnose](skills/00bot-diagnose/SKILL.md)** | Trace failing API/gateway requests to the first failing boundary, extract timestamped video frames from bug recordings, or run Android/iOS real-device checks | `/00bot-diagnose request`<br>`/00bot-diagnose video`<br>`/00bot-diagnose device` |
| **[00bot-gate](skills/00bot-gate/SKILL.md)** | Validate acceptance manifests, run `red -> green -> regression` Repair Cases, close production releases, or capture sanitized knowledge notes | `/00bot-gate repair`<br>`/00bot-gate acceptance`<br>`/00bot-gate knowledge` |
| **[00bot-spec](skills/00bot-spec/SKILL.md)** | Register FactGate versions and run OpenSpec `explore -> propose -> apply -> archive` workflows | `/00bot-spec explore`<br>`/00bot-spec propose` |
| **[00bot-bot](skills/00bot-bot/SKILL.md)** | Route project changes by risk, design and probe single-purpose bots, audit routines, or host Make-Bot-UI | `$00bot-bot auto implement login`<br>`/00bot-bot design`<br>`/00bot-bot healthcheck` |
| **[00bot-copy](skills/00bot-copy/SKILL.md)** | Review tone and compliance, remove jargon, summarize handoffs, polish guides and maintain `COPY_RULES.md` | `/00bot-copy tone docs/guide.md`<br>`/00bot-copy review src/pages/`<br>`/00bot-copy collaboration`<br>`/00bot-copy polish README.md`<br>`/00bot-copy draft` |

### Context-aware Skill routing

Use `/00bot-audit focus src/orders` to limit a review to a module and its direct dependencies, or `/00bot-audit diff review uncommitted changes` to recheck a change against its baseline. These are [read-only review scopes](docs/codex-skills.md#focused-and-diff-reviews), not release gates. `/00bot-copy review public product pricing` loads guidance for the publication channel.

In chat say **“Use 00bot to implement login”**, invoke `$00bot implement login`, or explicitly invoke `$00bot-bot auto fix pagination`. The [automatic workflow](docs/codex-skills.md#automatic-workflow) keeps ordinary edits in your session and recommends Factory for multi-area or high-risk changes. Dispatch requires explicit permission, verification and a budget. For investigation alone, `$00bot find bugs` or `/00bot-audit bugs` stays read-only.

The runtime selects at most one primary route, prioritizing explicit specialist modes. Standalone routing previews still load no Skill bodies for ordinary coding requests without a 00bot invocation or strong intent. Factory, regular Autopilot runs and suitably configured live bots can recognize project goals directly. Previews show guidance, not execution.

```bash
00bot auto --goal "Build the search UI, API and tests" --json  # offline preview
00bot skills catalog --json
00bot skills context --task "Use 00bot to implement login"
00bot skills route --task "audit SQL indexes and migration risk" --json
00bot skills context --task "audit MySQL deadlocks" --json
00bot skills context --task "FactGate acceptance evidence is incomplete" --max-chars 2400
```

Use `/00bot-audit db MySQL` to [review InnoDB transactions](docs/codex-skills.md#mysql-transaction-review) against code and redacted evidence. The review distinguishes lock waits, pool queueing and uncertain commits without running SQL or a load test. `/00bot-audit db` keeps the general database review.

The routing map is [skills/skill-routes.json](skills/skill-routes.json). Catalog scans are cached and invalidated by file signatures so one request does not repeatedly parse the main entry and six Skill bodies. Factory runs use a 3,200-character capsule shared across planner, builders and reviewer so retries keep the same prefix. Live bot turns use up to 2,400 characters and place request-specific guidance in the user message while leaving the system prompt stable. Run records include the routing decision, loaded and omitted references, source/context sizes, saved characters and prefix SHA-256 alongside provider-reported input, cache-read, cache-write and output counters.

---

## 3. Terminal CLI Reference (`00bot`)

Use `--json` for structured results. `tick` emits one JSON line when it has work to report, and `schedule print` emits a scheduler template.

```bash
# Deterministic codebase probes (zero LLM tokens, zero file writes)
00bot audit menu --workspace /path/to/project
00bot audit governance --workspace /path/to/project
00bot audit governance --paths skills --exclude skills/archive --json
00bot audit artifacts --workspace /path/to/project

# Read-only Chinese prose-tone signals; --json emits machine-readable output
00bot audit tone --workspace /path/to/project --target README.md

# FactGate delivery & red-green-regression gates
00bot gate -C /path/to/project init --codex
00bot gate -C /path/to/project check
00bot gate -C /path/to/project repair validate .factgate/repairs/FIX-101.json
00bot gate -C /path/to/project repair run .factgate/repairs/FIX-101.json --phase reproduction

# Meta-bot design, probing, fleet healthchecks, export, and isolated worktree autopilot
00bot design --from "triage new high-signal GitHub bugs every weekday morning" --dry-run
00bot probe 00bot
00bot routine-check
00bot transcript-check
00bot export 00bot
00bot autopilot --workspace /path/to/project --goal "Fix failing unit tests and verify"
```

`audit tone` never calls a model, edits the draft, or infers authorship. Save a `--json` report before editing, then pass it to `--compare-json` after revision. The report records per-file counts and a source-line structure mix, then labels each comparison `direct`, `qualified`, or `blocked` so added or removed files and prose moved into lists, tables, quotes, or code blocks are not mistaken for style improvement.

### Frontend checks

**Web:** Supply the final HTTP(S) URL you are authorized to test. Both viewports run by default. Quote URLs containing `&`. Replace the `.invalid` placeholder with the actual hostname or IP.

```sh
00bot audit ui                                      # usage only, no port guessing
00bot audit ui http://localhost:3000                 # desktop and mobile
00bot audit ui 'https://shop.invalid/' --viewport mobile
00bot audit ui 'https://shop.invalid/' --allow-host shop.invalid --viewport desktop --json
00bot audit ui http://localhost:3000 --json --fail-on-findings
00bot audit ui http://localhost:3000 --baseline RUN_ID  # use a previous runId
```

- **Checks:** Chromium samples the page at 1440×900 and 390×844. Look for horizontal overflow, covered control centers, missing accessible names, console errors, uncaught exceptions and failed requests. The report includes suggestions and load and first contentful paint timings for this run, not a Lighthouse score, full accessibility certification or real-device test.
- **Host approval:** Except for `localhost`, `127.0.0.1`, `::1`, `.localhost` and `.test`, confirm a LAN or public IP or domain with `y` in an interactive terminal or supply the exact `--allow-host` name or IP (no scheme, port or path). JSON and unattended runs require the flag. Approval is never saved and wildcards are not supported.
- **Scope:** Page scripts run. Only same-origin GET/HEAD requests are allowed. Redirect responses, other origins, writes and WebSockets are blocked. Pages relying on third-party assets or login state may look incomplete. Use the final URL without credentials.

**WeChat mini programs and native apps:** First open the intended test screen. Choose one source. No automatic login, navigation, helper installation or business action. `--project` selects the mini program root; native apps do not need a mini program project.

```sh
00bot audit ui --project ./mini                         # WeChat DevTools simulator
00bot audit ui --project ./mini --source desktop        # select the mini program window on macOS
00bot audit ui --project ./mini --source android --device SERIAL
00bot audit ui --project ./mini --source ios --device UDID
00bot audit ui --app android --device SERIAL            # Android phone or emulator
00bot audit ui --app ios --device UDID                   # attached iPhone
00bot audit ui --app ios-simulator --device UDID         # booted Xcode simulator
00bot audit ui --app ios --source file --target shots/home.png
00bot audit ui --project ./mini --source file --target shots/home.png --baseline RUN_ID
```

- **DevTools:** Authorize the local `wechatide` CLI and open the project with `project.config.json`. Both `--source devtools` (default) and `--source simulator` capture its current simulator view. Other mini program sources also accept a root containing `app.json`.
- **Desktop WeChat:** macOS needs Screen Recording permission. Pick a window or pass `--window-id NUMBER`. Windows requires a decimal `--window-id HWND` and Pillow with `ImageGrab.grab(window=...)` support. There is no automatic full-desktop fallback.
- **Devices:** Use an exact serial from `adb devices`. Android mini programs must be in the foreground. For Android apps, `--package NAME` checks the foreground package. An unlocked, trusted iPhone needs a working `idevicescreenshot` service (`idevice_id -l` lists UDIDs). For the iOS simulator use a UDID from `xcrun simctl list devices booted`. Device images include the current screen. Hide notifications and check the selected page and build yourself; the project path does not prove what is on the device. To import a PNG, JPEG or WebP instead, use `--source file --target RELATIVE_PATH` inside the selected root.
- **Screen checks:** Detect a single color in the central 80% of the image height. `--baseline RUN_ID` compares pixels with the same workspace, source, file format and dimensions. Solid colors and pixel changes need inspection. `needs-review` is not a pass for controls, DOM, networking or interactions.

**Shared setup:** Screenshots and `report.json` stay under `$ZEROBOT_HOME/projects/<key>/ui-audits/<runId>/` (default root `~/.00bot`). Web and app checks also work from a non-repository home directory. Use `--workspace` to select a different workspace. Keep audit storage outside project trees. All modes use Chromium: run `pnpm install --frozen-lockfile` and `pnpm exec playwright-core install chromium` in the 00bot checkout or set `ZEROBOT_PLAYWRIGHT` to a trusted installation. A completed scan exits `0`, or `1` with findings and `--fail-on-findings`. Invalid input, unavailable tools or incomplete capture exits `2`. For source review only use `/00bot-audit ui` in chat.

### Find bugs without a prior report

```sh
00bot audit bugs --workspace .
00bot audit bugs --target src --json
00bot audit bugs --diff-base origin/main --fail-on-findings --json
```

`audit bugs` reads every text file in the working tree, whether committed, edited or new, and skips binary files. Any file is checked for leftover merge-conflict markers and any strict JSON file for repeated keys. Python, JavaScript and TypeScript also get syntax-tree rules. It does not run project code, tests or models. Each **candidate** has a location, an explanation and a verification suggestion. Use `/00bot-audit bugs` for a read-only review of the actual behavior contract, including cases that rules miss. A clean scan is not proof that the project has no bugs.

`--diff-base` uses a local Git reference without fetching. It checks **whole changed files**, not just new lines, plus non-ignored untracked sources. By default a completed scan exits `0`; `--fail-on-findings` makes candidates exit `1`. Incomplete coverage or invalid scope exits `2`. See [scope and limits](docs/codex-skills.md#bug-discovery). For an explicitly approved test run on committed code use `evolve --scan-only`; reserve `gate repair` for known defects.

### Check code quality without copying legacy habits

```sh
00bot audit quality --workspace .
00bot audit quality --diff-base origin/main --fail-on-findings --json
```

`audit quality` measures Python, JavaScript and TypeScript functions (length, complexity, nesting, parameters) and flags risky patterns such as swallowed exceptions, bare `except`, mutable defaults, `var`, `any` and debugger statements, plus tab indentation, trailing spaces, CRLF and over-long lines. New code is held to one standard: the project's declared settings (`.editorconfig`, `[tool.ruff]` or `[tool.black]` in `pyproject.toml`, Prettier), or the language's standard style when nothing is declared. The style that most existing code happens to use is never the standard, so a messy project does not lower the bar. Declare your settings if your project deliberately differs, for example `max_line_length = 120` in `.editorconfig`.

With `--diff-base`, each finding is `new` (added lines, or a function that is new or newly over a limit), `worsened` (a function already over a limit got worse) or `legacy`. `--fail-on-findings` exits `1` only for new or worsened findings, so old problems are reported but never block a change. The report's `inventory` lists the mixed legacy habits in each changed file next to the standard new code was held to. Autopilot and factory builders get the same rule in their instructions, along with an instruction to write the plainest code that works. Factory reviewers reject new code that copies legacy defects or is more complicated than the task needs.

### Review generated images

Attach the image in a vision-capable chat and use `/00bot-audit image` for 12 checks, `anatomy` for extra hands and proportions, `physics` for contact and perspective, or `image-text` for reading direction. Use `/00bot-audit image-compare` with both the original and edit. Without an image you can ask for generation constraints, not a verdict.

```sh
00bot audit anatomy --target scene.png --json
00bot audit image-compare --before original.png --target edited.png --json
```

The offline CLI prepares a [review template](docs/codex-skills.md#visual-review), not a visual prediction. Without observations it returns `needs-review` (exit `2`). It never uploads or edits an image.

### Capture visual evidence of a web page fix

Describe the steps that show a bug in a capture plan, a JSON file under `.00bot/capture/`. 00bot drives a local page in a headless browser, takes a screenshot after every step and records a video. Run it once on the commit with the bug (`baseline`, expected to fail) and once on the commit with the fix (`candidate`, expected to pass).

```sh
00bot capture preflight --plan .00bot/capture/login.json   # ready, or blocked with the reason
00bot capture run --plan .00bot/capture/login.json --phase baseline
00bot capture run --plan .00bot/capture/login.json --phase candidate
00bot capture compare --baseline <baseline record> --candidate <candidate record>
00bot capture verify <record>
```

`compare` returns `reproduced-and-fixed` only when the same plan failed at one clean commit and passed at a different clean commit. Screenshots and video stay under `ZEROBOT_HOME`. The record in the project (`.factgate/captures/` or `.00bot/captures/`) keeps only file names, SHA-256 digests and sizes, and `verify` checks that the local media still match. Plans use steps such as `goto`, `fill`, `click` and `expectText`, never scripts. Only `localhost`, `.localhost` and `.test` hosts are visited unless you pass `--allow-host`, and other requests are blocked and counted. Playwright is optional: install `playwright` or `playwright-core` in the project, or set `ZEROBOT_PLAYWRIGHT`. `capture run` exits `0` on pass, `1` on fail and `2` when blocked, so a Repair Case can use it as its reproduction command. Plans are committed with the project, so use test data only.

### Verify a project against a measurable goal

Start with `/00bot-spec interview` for decisions, `/00bot-spec goal` for thresholds and `/00bot-gate bootstrap` for the check plan. These chat modes do not run the project. In a trusted project:

```sh
00bot verify bootstrap --json
00bot verify plan --recipe checks.json --json
00bot verify run --recipe checks.json --approve REVIEWED_DIGEST --json
```

Review and save the draft as a new `checks.json` before the second command. Only `run` executes the recipe. See [examples, approval and exit codes](docs/verification-recipes.md). `00bot audit bugs --challenge` prepares counter-review without running the target. `audit triage` and `audit flaky` analyze existing results. Local checks are not formal acceptance.

### Run the software factory in your browser

From a trusted Git project, start the local console with an authenticated Codex CLI. Open the link printed at startup. From the 00bot-harness checkout, `pnpm start` also starts the console.

```sh
00bot ui --workspace . --verify 'node --test'
```

Start a new requirement immediately, run the next queued item, or confirm a batch. Inspect checks and the independent review before recording a local adoption decision. Use `/bots` for the bot dashboard. See the [console settings and queue controls](docs/configuration.md#local-factory-console).

### Run a queue with Autopilot

In a Git repository with an initial commit, save this example as `.00bot/queue/fix-login.json`. Adapt the goal and test command to your project. The test must run in a fresh checkout.

```json
{
  "schemaVersion": 1,
  "id": "fix-login",
  "goal": "Accept email addresses with a plus sign at login and add a regression test.",
  "verify": [{ "id": "login", "argv": ["node", "--test", "test/login.test.js"] }],
  "priority": 10,
  "enabled": true
}
```

Run one cycle with an installed, authenticated Codex CLI. Replace `gpt-6.3-astra` with a model ID configured for your runner. Add `--every 15m` to repeat in the foreground.

```sh
00bot tick --workspace . --runner codex --model gpt-6.3-astra
```

Each cycle runs due health checks and picks at most one item, highest priority first. Each item starts independently from `HEAD`. Review the resulting `00bot/<run-id>` branch before merging it. Create `.00bot/STOP` to pause the project before the next round or cycle.

The default runner is `claude`. Only Claude accepts `--budget-usd`. Use `--runner verify-only` to run checks and keep the item pending. For scheduler templates, Repair Cases and `--json` usage metrics, see the [configuration reference](docs/configuration.md).

### Plan and build a feature with `00bot factory`

Run this from a Git project with a committed login test and an authenticated Codex CLI. `--plan-only` calls the planner in read-only mode to preview the requirements, architecture and task dependencies.

```sh
00bot factory --workspace . --runner codex --plan-only --json \
  --goal 'Accept email addresses with a plus sign in the login form and API' \
  --verify 'node --test test/login.test.js'
```

Remove `--plan-only` to start a new run. Independent tasks run in parallel in separate Git worktrees. After the integrated changes pass the checks and a fresh read-only review, inspect the local `00bot/<run-id>` branch. Use `00bot tick --factory` for queued goals.

### Discover and fix regressions with `00bot evolve`

```sh
00bot evolve --workspace . --scan-only --verify 'node --test'
00bot evolve --workspace . --every 15m --cycles 3 --verify 'node --test'
```

The first command checks committed code. The second runs up to three foreground cycles, prioritizing reproducible failures and taking queued work when checks pass. In the console, use the **持续迭代** page to scan or run one cycle. See [continuous evolution and delivery](docs/configuration.md#continuous-evolution) for self-upgrade, local delivery, and external adapter setup.

---

## 4. MCP Tools (`runtime/mcp_server.py`)

Exposes 15 stdio JSON-RPC 2.0 tools across Antigravity, Claude Code, Codex, and Cursor:
- **Audit, Copy & Probes:** `00bot_audit_router`, `00bot_audit_bugs`, `00bot_audit_image`, `00bot_audit_governance`, `00bot_scan_artifacts`, `00bot_copy_tone`
- **Skill Context:** `00bot_skill_route`, `00bot_skill_context`
- **Delivery Gate:** `00bot_factgate_check`
- **Fleet & Persona:** `00bot_design_bot`, `00bot_probe_bot`, `00bot_routine_healthcheck`, `00bot_transcript_healthcheck`, `00bot_export_bot`, `00bot_record_lesson`

---

## 5. Repository & Documentation Map

Human readers only need this `README.md` (or [简体中文说明书](README.zh-CN.md)) and [docs/README.md](docs/README.md). The remaining `.md` files in the repository are machine-loaded skill references or historical release evidence:

- `bin/` — Unified CLI entrypoints (`00bot`, `00bot-autopilot`, `00bot-mcp`).
- `runtime/` — Python 3 control plane (`harness.py`, `autopilot.py`, `factory.py`, `cli_ux.py`, `mcp_server.py`, `web_ui.py`, `factgate_bridge.py`, `audit_bridge.py`).
- `src/` & `schemas/` — TypeScript FactGate core validators, lifecycle derivation, and public JSON Schemas.
- `skills/` — Canonical `00bot` main entry plus 6-package `00bot-*` specialist tree (`references/*.md` are loaded on-demand by agents, one file per subcommand).
- `docs/` — Deep architecture diagrams ([docs/architecture.md](docs/architecture.md), [docs/factgate.md](docs/factgate.md)) plus historical `requirements/` & `evidence/` records verified by `00bot gate check`.
- `examples/synthetic-shop/` — Synthetic end-to-end fixture used by CI and smoke tests.
- `tests/` — TypeScript Vitest suites (`tests/*.test.ts`) and Python end-to-end suites (`tests/python/`).

Run `pnpm check` to execute all TypeScript, Python, link, asset, and sensitive-content checks.
