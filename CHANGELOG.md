# Changelog

## Unreleased

- Adapt `repo-audit-skills` at `947a0b5` into `00bot-audit` and `00bot-copy`. Focused and diff reviews distinguish blockers from missing evidence. Governance CLI/MCP now accept scoped paths and literal exclusions, reject empty selections, validate standalone sidecars and detect duplicate design tokens. Copy review selects guidance by audience and channel.
- `00bot audit bugs` and MCP `00bot_audit_bugs` now read every text file, not only Python, JavaScript and TypeScript. Any file is checked for unresolved merge-conflict markers (`conflict-marker`), and any strict JSON file for keys repeated in one object (`duplicate-key`). Binary files are skipped; Python, JS and TS keep their syntax-tree rules. A project in another language now gets a real scan instead of `inconclusive`. `scope.byLanguage` gains `otherText`, and `--target` accepts any file.
- Add `00bot audit quality` and MCP `00bot_audit_quality`. It measures function length, complexity, nesting and parameters, flags risky patterns and line style for Python, JavaScript and TypeScript, and holds new code to the project's declared settings or the language standard, never to the majority style of legacy code. With `--diff-base` each finding is `new`, `worsened` or `legacy`; `--fail-on-findings` fails only on new or worsened ones. Autopilot and factory builders are told the same rule and to write the plainest code that works; factory reviewers reject new code that copies legacy defects or is more complicated than the task needs.
- Add `00bot capture` for visual evidence of web page fixes. `preflight` reports whether this machine can capture. `run` drives a local page through a declared plan with a screenshot after every step and a video of the run. `compare` derives `reproduced-and-fixed` only from a failing baseline and a passing candidate on the same plan at two clean commits, and `verify` re-hashes the media. Media stays under `ZEROBOT_HOME`; project records keep only digests. Requests outside `localhost`, `.localhost`, `.test` and `--allow-host` are blocked. Playwright stays optional. New schemas: `capture-plan` and `capture-record`.
- Add five read-only visual review modes to `00bot-audit`. The offline CLI and MCP `00bot_audit_image` check coverage and bind human or vision observations to the exact image or before/after pair.
- Add read-only bug discovery via `00bot audit bugs`, `/00bot-audit bugs` and MCP `00bot_audit_bugs`. Inspect Python, JS and TS source without executing it, optionally limit to changed files with `--diff-base`, and opt into CI failure on candidates with `--fail-on-findings`.
- Run the Python test modules in parallel processes (`scripts/run_python_tests.py`, used by `pnpm check:python`); `pnpm check:python:serial` keeps the one-process run. Add `00bot acceptance draft` to link requirement ids to tests, run them and write a draft Evidence Manifest and report that a person confirms before it becomes acceptance evidence. A requirement with links in `map.json` or a `Covers:` line no longer gets extra name-based suggestions, so unrelated tests cannot decide its draft status.
- Smoke-test one packed `00bot tick` in a throwaway Git project with a stub `claude` (`pnpm check:package-smoke`). The check confirms the run converges on a `00bot/` branch from the base commit and leaves the user's branch unchanged.
- Make factory runs fail fast and report where time goes. Each runner call records `durationMs` and, on failure, a `failureClass` and sanitized error tail. A preflight refuses a missing or signed-out runner before planning. A provider usage limit pauses that runner for the project instead of failing every scheduled cycle. `00bot factory --resume RUN_ID` reuses a saved plan for the same goal. `00bot stats` reports convergence, time lost to failed runs, failure classes and time per stage.
- Add `--planner-timeout` and `--reviewer-timeout` so planning and review calls can have their own limits instead of sharing `--runner-timeout` with builders.
- Send a failed check straight to one fix builder instead of calling the planner again; replan only if that fix fails too, after a review rejection or a merge conflict (`--no-direct-fix` restores the old behavior). Add opt-in `--speculative-review`, which reviews while checks run and discards the review if a check fails, and opt-in `--parallel-checks` for independent `--verify` steps.
- Add a read-only prose-tone workflow through `00bot-copy tone`, `00bot audit tone`, and MCP `00bot_copy_tone`. It reports deterministic Chinese prose signals, per-file counts and source-line structure mix, stable finding keys, and scope-aware before/after comparison with `direct` / `qualified` / `blocked` validity when file sets or excluded Markdown structures change. It makes no model calls or authorship inference.
- Add `00bot factory` to plan a feature, build independent tasks in parallel Git worktrees and verify the integrated changes before a fresh read-only review. Use `--plan-only` to inspect the plan or `00bot tick --factory` to process one queued goal per cycle. Successful changes land on a local review branch.
- Harden Autopilot project isolation. Project bot IDs now include the real-path project key, and the per-project lock is owned by an operating-system file descriptor so contention is refused and crashed owners recover without deleting another process's lock. The CLI and web API now project fleet listings from one shared profile-and-rubric snapshot. Version documents now require existing repository-local files or explicit `http(s)` references, with local real paths constrained to the repository.
- **Breaking change to the Autopilot CLI.** Choose `--runner claude` (default), `codex` or `verify-only`. Move chat providers to `00bot run` and replace `local` with `verify-only` for checks. Repeat `--verify` for separate argv steps. `--verify-cmd` accepts one step. Autopilot requires explicit or detected checks and runs them without a shell.
- Isolate each Autopilot run on a `00bot/<run-id>` branch for review. Only verified edits produce a candidate commit. Project files such as `AGENTS.md` and `.claude/agents/` stay user-owned. FactGate initialization requires an explicit command. Local run records and output digests under `ZEROBOT_HOME` (default `~/.00bot`) replace `00BOT_AUTOPILOT_REPORT.md` and Autopilot logs in `docs/evidence/`.
- Bound runs with `--max-rounds`, `--max-minutes`, `--runner-timeout` and the `.00bot/STOP` or `$ZEROBOT_HOME/STOP` file. Claude Code runs headless with JSON output, `--permission-mode dontAsk`, declared Bash checks and optional `--budget-usd`. Codex uses `workspace-write` and JSON events. Both runners support session reuse within a run.
- Add `00bot tick` for due fleet health checks and one queued task per cycle. Persist attempts, block items after three consecutive failures and retry on content changes. `--repair-run` opts into FactGate Repair Cases through `gate repair run`. `--every` polls locally. `00bot schedule print` emits cron, launchd or GitHub Actions templates for manual installation.
- Report token usage and cache coverage per builder round and per live request. Live probes expose both aggregate `usage` and `live_probe_results[].usage`. Reuse stable prompt prefixes and count repeated lessons by normalized rule text.
- Rename ProofGate to FactGate, because every lifecycle stage is derived only from recorded facts. `00bot gate` is unchanged. The names are now `00bot-factgate`, `00bot-harness/factgate`, `FactGateConfig`, `factgate.config.json`, `.factgate/`, `factgate_bridge.py`, the `00bot_factgate_check` MCP tool, `FACTGATE_DENYLIST`, the `factgate-jev-1` Jev prompt identifier, and the `skills/factgate-*` skills. The hero artwork shows the new name.
- Remove every legacy alias: the `00bot proofgate` and `00bot delivery` namespaces, the `00bot-proofgate` and `00bot-deliveryguard` commands, the `00bot-harness/proofgate` and `00bot-harness/deliveryguard` exports, the `ProofGateConfig` type, the `00bot_proofgate_check` and `00bot_delivery_check` MCP tools, and `PROOFGATE_DENYLIST`. This is a breaking change: rename existing project configs to `factgate.config.json`. Historical release records keep their original names.
- Bind the web UI to `127.0.0.1` by default and require a per-run token (`X-00bot-Token`, opened through the printed `#token=` URL or `ZEROBOT_UI_TOKEN`), a same-origin request, and a 1 MB body cap on every API call. `/api/webhook/receive` authenticates with the stored connector key. Connector secrets reject non-HTTP(S) URLs and empty keys, and the built-in fallback key is removed.
- Remove invented defaults from the Python `gate` actions. `repair-create` requires a case ID, title, symptom, a baseline commit that resolves in Git, and a reproduction command. `capture-knowledge` requires every field and an existing workspace-relative evidence path. Initialization now uses the canonical ProofGate layout.
- Persist repair runs as digest-only records under `paths.repairRuns` (default: a `repair-runs` folder next to `paths.repairs`, schema `schemas/repair-run.schema.json`). `repair run` refuses a dirty working tree unless `--allow-dirty` is passed, terminates checks that time out, and never stores raw output. Repair Cases at `verified` or `closed` now need passing, clean, current run records for the baseline reproduction and the candidate targeted and regression phases. This is a breaking change for existing cases at those stages until their runs are recorded.

## 1.0.0 - 2026-11-24

- Rename the integrated delivery subsystem to ProofGate, with `00bot gate` as the primary command, `00bot-harness/proofgate` as the canonical API export, `proofgate.config.json` as the project entry point, and `.proofgate/` as the evidence layout.
- Keep `00bot delivery`, `00bot proofgate`, `00bot-proofgate`, `00bot-deliveryguard`, `00bot-harness/deliveryguard`, `00bot_delivery_check`, and the historical Evidence Manifest paths as compatibility surfaces while all current documentation uses ProofGate.
- Integrate the complete TypeScript validators, API, JSON Schemas, tests, reviews, repair workflows, 20 ProofGate skills, examples, evidence, and documentation directly into `00bot-harness`.
- Add bilingual architecture diagrams and a deep analysis of command flow, lifecycle gates, data authority, trust boundaries, quality attributes, and current risks.
- Introduce an original friendly robotic gatekeeper puppy with glossy blue eyes, a welcoming raised paw, rounded aqua-lit ears, and a bright porcelain, navy, and aqua brand system.
- Keep one canonical skill tree under `skills/`; initialization copies the `skills/proofgate-*` subtree directly instead of maintaining a duplicate template snapshot.
- Make the TypeScript validators the only ProofGate implementation and route Python-based MCP, autopilot, and compatibility commands through `proofgate_bridge.py`.
- Unify the package identity, command entry points, schemas, configuration, assets, and GitHub workflows under `00bot-harness`; no nested repository, submodule, or external ProofGate dependency is used.

The entries below record the upstream DeliveryGuard history that is integrated into this release.

## 0.5.0 - 2026-09-21

- Add an explicit, optional Jev adapter and preview-first CLI with bounded requests, strict Noul parsing, fail-closed routing and non-overwriting evidence records.
- Keep core validation offline; document payload disclosure, provider setup and live-verification limits in English and Chinese.

## 0.4.0 - 2026-09-21

- Add optional provider-neutral candidate review schemas, TypeScript API and `review digest` / `review validate` commands.
- Bind checks and approvals to complete candidates and policies; support non-production Hotfix, bounded automatic-review evidence and human-reviewed integration records.
- Include registered review records in project checks without changing lifecycle derivation or granting external-action authorization.
- Add bilingual integration and trust-boundary documentation, synthetic examples, and bundled review/handoff guidance.

## 0.3.0 - 2026-09-08

- Expand `init --codex` from 19 to 20 clean-room, provider-neutral delivery workflow skills.
- Add recording-based visual diagnosis with bounded source handling, timestamp-preserving frame extraction, dense transition review, and explicit pixel-evidence limits.
- Route focused local verification separately from formal full-version acceptance and report-only handoff.
- Preserve progress across independent checks when one environment, device, account, or tool layer is blocked.
- Keep personal workflow, local debuggers, and unsupported automation out of installed repository contracts by default.

## 0.2.0 - 2026-08-28

- Expand `init --codex` from 17 to 19 clean-room, provider-neutral delivery workflow skills.
- Add trace-first request diagnosis that separates client, transport, application-envelope, and downstream states.
- Add a single cross-platform real-device testing skill with conditionally loaded Android Mobile MCP and iOS Appium/XCUITest runbooks.
- Extend skill-resource mirror, sensitive-coordinate, initialization, routing, blocker, and authorization-gate checks.

All notable changes follow Semantic Versioning.

## 0.1.0 - Unreleased

- Initial developer preview of version, acceptance, repair, OpenSpec, and release gates.
- Added CLI, TypeScript API, JSON schemas, Codex skills, synthetic example, and original brand assets.
- Added reusable acceptance evidence guidance, synthetic fixture-planning guidance, and 17 clean-room workflow skills.
- Installed the same skill suite at repository-root `.agents/skills` and added a sanitized initializer `AGENTS.md` contract.
