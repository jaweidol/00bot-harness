# Safe, continuous autopilot

Target version: `v1.1.0`. Requirements: [`docs/requirements/v1.1.0.md`](../../../docs/requirements/v1.1.0.md).

## Problem

Autopilot (`autopilot.py`, `00bot autopilot`) runs one goal for at most three rounds and stops. It cannot run unattended safely, and nothing makes it run again.

Facts measured in the current source:

- `run_verification_gate` runs a free-form string with `shell=True`. The repository rule for repair checks is argv with `shell=False`.
- Auto-detection falls back to `true`, so a project with no detected checks always "passes".
- After the loop, up to 500 characters of raw verification output are written to `docs/evidence/v0.1.0/verification-log.md` and `00BOT_AUTOPILOT_REPORT.md`; the report also contains the absolute workspace path.
- `sync_workspace_agent_files` overwrites the project's `AGENTS.md` and `.claude/agents/<bot>.md` every round.
- `init_factgate_layout` is called on every project after the loop, creating FactGate files the user did not ask for.
- The builder edits the user's working tree directly. No branch, worktree, or rollback.
- The `local` runner does no work and returns exit 0. API providers return chat text that is never applied, yet a following pass is credited to them.
- The Codex runner passes `--full-auto`, which codex-cli 0.170.0 no longer lists. The Claude runner is bare `claude -p` with a 120 s timeout, no tool limits, and no structured output.
- Failure lessons embed raw error text, so they almost never match across bots and accumulate as unpromotable TRY rows. Matching is substring-based.
- Healthcheck routines are declared with cron triggers and audited, but nothing executes them.
- Fleet state lives under the install directory, which a reinstall replaces.

## Scope

P0, safety of a single run: `verify-argv`, `evidence-hygiene`, `workspace-preservation`, `worktree-isolation`, `run-limits`, `honest-runners`.

P1, continuous operation: `agent-runners`, `tick-cycle`, `work-selection`, `routine-execution`, `lesson-quality`, `runtime-state`, `scheduling`.

## Non-goals

- No resident daemon, service installer, or automatic scheduler installation.
- No automatic merge, push, pull request, deploy, or message.
- No automatic edits to FactGate version, acceptance, or release records. Repair-run records produced inside a run's worktree are committed on the run branch for human review only.
- No changes to the TypeScript FactGate core contracts.
- Web UI run pages, Grok template import, and handbook template adoption (P2) are out of scope.
- Moving existing `fleet/` bot profiles out of the install directory is out of scope; only new runtime state moves.

## Affected contracts

- `00bot autopilot` CLI: `--verify-cmd` string is replaced by repeatable `--verify` argv steps; `--runner` choices become `claude`, `codex`, `verify-only` (breaking); new `--max-minutes`, `--runner-timeout`, `--budget-usd`, `--keep-failed`, `--base`.
- New commands: `00bot tick`, `00bot schedule print`.
- New project files (user-authored, optional): `.00bot/queue/*.json`, `.00bot/STOP`.
- New runtime state under `ZEROBOT_HOME`.
- Autopilot no longer writes `AGENTS.md`, `.claude/agents/`, `00BOT_AUTOPILOT_REPORT.md`, or `docs/evidence/` in projects.
- Lessons ledger rows keep their five columns; evidence text gains an occurrence count.

## Risks

- Breaking CLI change for existing autopilot scripts. Mitigation: clear error naming the replacement flag; CHANGELOG entry.
- Agent CLI flags change between versions. Mitigation: record CLI version per run and fail clearly on unsupported flags; tests stub the binaries.
- A worktree per run costs disk and checkout time on large repositories. Mitigation: worktrees removed on completion; base commit reused.
- An allowlisted agent can still make harmful edits inside its worktree. Mitigation: edits never reach user branches without human merge.
- Unattended spend. Mitigation: spend cap where supported, wall-clock cap, round cap, blocked-after-N-failures, stop file.

## Acceptance criteria

Each requirement in `docs/requirements/v1.1.0.md` has at least one automated case in `test_harness.py` (or a new Python test module) using a temporary Git repository and stubbed agent binaries, plus the release-relevant checks in `AGENTS.md`. Acceptance evidence is recorded in `.factgate/acceptance/v1.1.0/` only after those cases run.
