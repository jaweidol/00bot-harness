<p align="center">
  <img src="docs/assets/factgate-hero.webp" alt="00-Astro levitating satin-white AI core beside translucent cobalt and violet governance cards" width="100%" />
</p>

# `00bot-harness` User Guide

**Languages:** **English** | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md)

`00bot-harness` is a self-contained AI engineering governance and meta-bot toolkit compatible with Antigravity, Claude Code, Codex, and Cursor. It combines four practical capabilities in one dependency-light package:

1. **Read-Only Codebase & Governance Audits (`00bot-audit`)**: Inspect security boundaries, slow SQL & sharding routes, high-concurrency bottlenecks, monolith module splits, batch artifact pipelines, and `AGENTS.md` / `DESIGN.json` / `SKILL.md` standards without touching application source code.
2. **De-AI, Code-Grounded Copy, Tone, Collaboration & Compliance Review (`00bot-copy`)**: Detect and minimally rewrite mechanical AI-writing signals, fact-check, de-jargon, run deterministic Chinese prose-tone checks with optional before/after signals, distill collaboration and agent-output rules, polish, or draft user-facing READMEs, UI microcopy, product guides, and `COPY_RULES.md` compliance rules against real code.
3. **Evidence-Driven Delivery & Bug Repair (`FactGate` / `00bot gate`)**: Enforce non-overridable delivery stages (`planned -> specified -> implemented -> verified -> released`) and `shell=False` red-green-regression Repair Cases.
4. **Single-Purpose Bot Design & Fleet Hygiene (`00bot` Control Plane)**: Draft focused bots from one sentence, verify them with 4 behavioral probes, audit cron token waste, and export to 8 agent platforms.

---

## 1. Install & Health Check (1 Minute)

```bash
cd /path/to/00bot-harness

# Build TypeScript gates, register `00bot` CLI in ~/.local/bin, and sync the 6 unified 00bot-* skills
bash install.sh

# Verify Python, Node, FactGate build, and fleet setup
00bot doctor
```

---

## 2. Chat Slash / Natural-Language Skills (6 Unified `00bot-*` Packages)

All workflows are consolidated into **6 progressive-disclosure skills** (calling `/00bot-audit` or `/00bot-copy` with no arguments opens a read-only recommendation menu first):

| Skill | When to Use | Example Invocations |
| :--- | :--- | :--- |
| **[00bot-audit](skills/00bot-audit/SKILL.md)** | Find new bugs, check repo health, review auth/tenant security, SQL/indexes, concurrency, module structure, pipelines, or documentation governance | `/00bot-audit` (menu)<br>`/00bot-audit bugs`<br>`/00bot-audit security db`<br>`/00bot-audit perf`<br>`/00bot-audit agents` |
| **[00bot-copy](skills/00bot-copy/SKILL.md)** | Detect/de-AI mechanical writing signals, audit UI copy & READMEs for jargon/AI-isms/compliance, run a read-only prose-tone check, distill collaboration handoff/status rules, polish prose, draft user guides from code, or maintain `COPY_RULES.md` | `/00bot-copy tone docs/guide.md`（de-AI detection）<br>`/00bot-copy review src/pages/`<br>`/00bot-copy collaboration`<br>`/00bot-copy polish README.md`<br>`/00bot-copy draft` |
| **[00bot-diagnose](skills/00bot-diagnose/SKILL.md)** | Trace failing API/gateway requests to the first failing boundary, extract timestamped video frames from bug recordings, or run Android/iOS real-device checks | `/00bot-diagnose request`<br>`/00bot-diagnose video`<br>`/00bot-diagnose device` |
| **[00bot-spec](skills/00bot-spec/SKILL.md)** | Register FactGate versions and run OpenSpec `explore -> propose -> apply -> archive` workflows | `/00bot-spec explore`<br>`/00bot-spec propose` |
| **[00bot-gate](skills/00bot-gate/SKILL.md)** | Validate acceptance manifests, run `red -> green -> regression` Repair Cases, close production releases, or capture sanitized knowledge notes | `/00bot-gate repair`<br>`/00bot-gate acceptance`<br>`/00bot-gate knowledge` |
| **[00bot-bot](skills/00bot-bot/SKILL.md)** | Design 4-part single-purpose bots, run 4-probe checks, audit routine/transcript waste, or host Make-Bot-UI | `/00bot-bot design`<br>`/00bot-bot healthcheck` |

### Context-aware Skill routing

The runtime no longer injects every Skill into every request. It first inspects the task, selects at most one high-confidence `00bot-*` route, and loads only that entry plus its declared one-hop references inside a fixed character budget. Routine coding tasks with no strong match load zero Skill bodies. Implementation, edit and refactor requests require explicit Skill selection before automatic injection, so nouns such as "security", "review" or "repair" cannot load an entire workflow into an implementation task. Near-equal independent Skill intents return `clarify`, and platform-specific references such as Android or iOS are selected from task signals.

```bash
00bot skills catalog --json
00bot skills route --task "audit SQL indexes and migration risk" --json
00bot skills context --task "audit MySQL deadlocks" --json
00bot skills context --task "FactGate acceptance evidence is incomplete" --max-chars 2400
```

Use `/00bot-audit db MySQL` to [review InnoDB transactions](docs/codex-skills.md#mysql-transaction-review) against code and redacted evidence. The review distinguishes lock waits, pool queueing and uncertain commits without running SQL or a load test. `/00bot-audit db` keeps the general database review.

The routing map is [skills/skill-routes.json](skills/skill-routes.json). Catalog scans are cached and invalidated by file signatures so one request does not repeatedly parse all six Skill bodies. Factory runs use a 3,200-character capsule shared across planner, builders and reviewer so retries keep the same prefix. Live bot turns use up to 2,400 characters and place request-specific guidance in the user message while leaving the system prompt stable. Run records include the routing decision, loaded and omitted references, source/context sizes, saved characters and prefix SHA-256 alongside provider-reported input, cache-read, cache-write and output counters.

---

## 3. Terminal CLI Reference (`00bot`)

Use `--json` for structured results. `tick` emits one JSON line when it has work to report, and `schedule print` emits a scheduler template.

```bash
# Deterministic codebase probes (zero LLM tokens, zero file writes)
00bot audit menu --workspace /path/to/project
00bot audit governance --workspace /path/to/project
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
- `skills/` — Canonical 6-package `00bot-*` skill tree (`references/*.md` are loaded on-demand by agents, one file per subcommand).
- `docs/` — Deep architecture diagrams ([docs/architecture.md](docs/architecture.md), [docs/factgate.md](docs/factgate.md)) plus historical `requirements/` & `evidence/` records verified by `00bot gate check`.
- `examples/synthetic-shop/` — Synthetic end-to-end fixture used by CI and smoke tests.
- `tests/` — TypeScript Vitest suites (`tests/*.test.ts`) and Python end-to-end suites (`tests/python/`).

Run `pnpm check` to execute all TypeScript, Python, link, asset, and sensitive-content checks.
