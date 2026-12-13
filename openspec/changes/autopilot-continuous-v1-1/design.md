# Design: safe, continuous autopilot

## Data shapes

### Verification step

```json
{ "id": "unit", "argv": ["python3", "test_harness.py"], "timeoutSec": 300 }
```

`argv[0]` must be a bare executable name or a path relative to the worktree. No element is passed to a shell. `--verify "python3 test_harness.py"` is split with `shlex.split`; arguments containing shell operators (`&&`, `||`, `|`, `;`, `>`, `<`, backticks, `$(`) are rejected with a message to pass separate `--verify` steps. Timeout default 300 s, maximum 1800 s.

Auto-detection returns a list of steps or `None`:

| Marker | Steps |
| --- | --- |
| `test_harness.py` | `["python3", "test_harness.py"]` |
| `pytest.ini` / `pyproject.toml` / `test_*.py` | `["python3", "-m", "unittest", "discover", "-v"]` |
| `package.json` with `scripts.test` | `["npm", "test"]` (`pnpm` when `pnpm-lock.yaml` exists) |
| `Cargo.toml` | `["cargo", "test"]` |
| `go.mod` | `["go", "test", "./..."]` |
| `Makefile` with a `test:` target | `["make", "test"]` |

The `py_compile` and `true` fallbacks are removed. `None` means the run refuses with exit 2. The project-specific `ccopy_cli.py` branch is removed; such projects pass explicit steps or a queue item.

### Step result (digest-only)

```json
{
  "id": "unit", "argv": ["python3", "test_harness.py"],
  "exitCode": 0, "timedOut": false, "durationMs": 4120,
  "stdout": { "sha256": "…", "bytes": 1834 },
  "stderr": { "sha256": "…", "bytes": 0 }
}
```

Same digest convention as FactGate repair-run records. The sanitized tail (last 40 lines, at most 4 KB, passed through `factgate_bridge.sanitize_knowledge_text`) is written only to `<state>/runs/<run-id>/round-<n>.tail.txt` and fed to the next round's brief.

### Run record

`<state>/runs/<run-id>/run.json`, written atomically after every round:

```json
{
  "schemaVersion": 1,
  "runId": "20261124T101500Z-3f9a",
  "itemId": "queue:fix-login" ,
  "goal": "…",
  "workspaceName": "my-project",
  "base": { "ref": "HEAD", "commit": "<40-hex>" },
  "branch": "00bot/20261124T101500Z-3f9a",
  "runner": { "name": "claude", "version": "2.1.328" },
  "limits": { "maxRounds": 3, "maxMinutes": 30, "runnerTimeoutSec": 900, "budgetUsd": 2.0 },
  "rounds": [
    { "round": 1, "runnerExitCode": 0, "costUsd": 0.41, "steps": [/* step results */], "passed": false, "failureSignature": "sha256:…" }
  ],
  "outcome": "converged | failed | stopped | limit | refused",
  "candidateCommit": "<40-hex or absent>",
  "startedAt": "…", "finishedAt": "…"
}
```

No absolute paths: the workspace is identified by `workspaceName` plus the state partition key. `candidateCommit` exists only when a commit was actually created.

### Queue item

`<workspace>/.00bot/queue/<id>.json`, user-authored:

```json
{
  "schemaVersion": 1,
  "id": "fix-login",
  "goal": "Login form rejects valid emails with a plus sign",
  "verify": [{ "id": "login", "argv": ["pnpm", "test", "--", "login"] }],
  "priority": 10,
  "enabled": true
}
```

Validated by `schemas/autopilot-queue-item.schema.json`. Item attempt state lives in runtime state, never in the queue file, so the queue stays user-owned.

### Item state

`<state>/items.json`:

```json
{ "queue:fix-login": { "attempts": 2, "consecutiveFailures": 2, "status": "active | done | blocked", "lastRunId": "…", "lastSignature": "sha256:…" } }
```

An item becomes `blocked` after `maxConsecutiveFailures` (default 3). A blocked item is retried only when its queue file or Repair Case changes (content digest differs) or the user deletes its state entry.

### Tick summary

One JSON line on stdout, or nothing when idle:

```json
{ "tick": "20261124T101500Z", "routines": [{ "name": "routine-healthcheck", "proposals": 2 }], "item": "queue:fix-login", "runId": "…", "outcome": "converged", "branch": "00bot/…" }
```

## Runtime state layout

```text
$ZEROBOT_HOME (default ~/.00bot)
└── projects/<slug>-<sha256(realpath)[:8]>/
    ├── lock                 # {"pid", "startedAt", "runId"}
    ├── items.json
    ├── routines.json        # {"<bot>/<routine>": {"lastRunAt": "…"}}
    ├── runs/<run-id>/run.json, round-<n>.tail.txt
    └── worktrees/<run-id>/  # git worktree checkout, removed after the run
```

`<workspace>/.00bot/STOP` and `$ZEROBOT_HOME/STOP` both halt work. The state partition key hashes the real path, so the path itself is never stored.

## Run flow (P0)

1. Resolve verification steps; refuse (exit 2) when none.
2. Require a Git repository with at least one commit; resolve `--base` (default `HEAD`) to a commit with `git rev-parse --verify`.
3. Take the project lock. A lock older than `2 × maxMinutes` whose PID is not alive is stale and replaced.
4. `git worktree add -b 00bot/<run-id> <state>/worktrees/<run-id> <base-commit>`. All argv, `shell=False`.
5. For each round until a limit or the stop file:
   1. Build the brief: goal, verification argv, prior sanitized tail, KEEP lessons, the authority contract. Passed through the runner invocation only.
   2. Run the builder in the worktree.
   3. Run every verification step in the worktree; record digest-only results.
   4. All steps exit 0 → converged.
6. Converged: if the worktree has changes, `git add -A` and `git commit` on the run branch with message `00bot: <goal> (run <run-id>)`; record `candidateCommit`. Remove the worktree checkout; keep the branch. No changes → outcome `converged` with no candidate commit (the goal already held).
7. Not converged: remove the worktree and delete the branch, unless `--keep-failed`.
8. Write `run.json`, release the lock, print a summary that names the branch and the run record path relative to `ZEROBOT_HOME`.

The user's working tree, index, and current branch are never read for writing. Uncommitted user changes are not part of the base; the summary says so when the main tree is dirty.

## Runners (P0 + P1)

`agent_runners.py` exposes:

```python
class RunnerResult(TypedDict):
    exit_code: int; session_id: Optional[str]; cost_usd: Optional[float]; summary: str
def run_round(runner: str, worktree: Path, brief: str, allowed_bash: List[List[str]], session_id: Optional[str], limits: Limits) -> RunnerResult
```

**claude** (minimum 2.1.x; version from `claude --version`):

```text
claude -p <goal line>
  --output-format json
  --append-system-prompt <brief>
  --permission-mode dontAsk
  --allowedTools Read Edit Write Glob Grep "Bash(<argv joined>)" …
  --max-budget-usd <remaining budget>       # only when --budget-usd is set
  --resume <session_id>                     # rounds ≥ 2
```

`cwd` is the worktree. The JSON result supplies `session_id`, `is_error`, and cost. Budget is decremented by reported cost; when exhausted the run ends with outcome `limit`.

**codex** (minimum 0.170):

```text
codex exec --cd <worktree> --sandbox workspace-write --json -o <state>/runs/<id>/codex-last.txt <brief>
codex exec resume <session_id> …            # rounds ≥ 2, when the JSON stream reports a session id
```

`--full-auto` is no longer used. Spend is not reported, so only time and round limits apply.

**verify-only**: no builder; runs steps once; outcome reflects the steps; summary states that no builder ran.

Each runner probes its CLI version once per run. A non-zero exit with an unknown-option message is reported as `refused` with the flag named, not as a code failure.

Per-round timeout default 900 s (`--runner-timeout`, maximum 3600 s). Timeouts kill the process group.

## Tick (P1)

`tick.py`, `00bot tick --workspace <dir> [--runner claude] [--every 15m]`:

1. Stop file present → exit 0, no output.
2. Lock held by a live process → exit 0, no output.
3. Due routines: for each enabled cron routine in fleet `automation.json`, compute the most recent scheduled time ≤ now with a small 5-field cron matcher (minute, hour, day-of-month, month, day-of-week; `*`, lists, ranges, steps). Due when that time is later than `lastRunAt`. Built-in actions: `transcript-healthcheck` → `harness.run_transcript_healthcheck`, `routine-healthcheck` → `harness.run_routine_healthcheck`. Record `lastRunAt` even when silent. Unknown routine names are reported once per routine.
4. Select one item: enabled queue items not `blocked`/`done`, by priority then id; then Repair Cases in stage `reported`/`reproduced`/`diagnosed` whose targeted and regression checks exist, verification = targeted + regression argv with their declared `cwd` and timeouts.
5. Run one autopilot run (P0 flow). For a Repair Case, after convergence and commit, run `00bot gate repair run <case> --phase targeted` and `--phase regression` inside the worktree; commit the resulting run records on the run branch. The Repair Case stage and candidate are not edited.
6. Update `items.json`; queue items become `done` on convergence.
7. Print the summary line only when a routine produced proposals or an item ran.

`--every <interval>` loops steps 1–7 in the foreground with `time.sleep`, exits on the stop file or SIGINT, and never overlaps cycles.

Exit codes: 0 idle or success, 1 an item ran and did not converge, 2 configuration or refusal.

## Scheduling (P1)

`00bot schedule print --launchd | --cron | --github-actions --workspace <dir> [--every 15m]` prints a template to stdout. The templates call the installed `00bot tick` with an explicit workspace and log to `$ZEROBOT_HOME/projects/<key>/tick.log` with rotation left to the scheduler. Nothing is installed or enabled by 00bot.

## Lessons (P1)

- Rules recorded by autopilot come from a fixed vocabulary keyed by cause class, for example `verify-step-failed:<step id>` → "Run `<step id>` before declaring completion." Raw error text never enters a rule.
- Failure signature = SHA-256 of the normalized last non-empty line of the sanitized tail (digits and hex runs masked). A failure lesson is recorded only when the same signature appears in two rounds or two ticks for the same item.
- `record_lesson` matches on `casefold` + collapsed whitespace exact rule text. Same bot + same rule increments `(×n)` in the evidence column instead of appending. Different bot + TRY → KEEP, unchanged.

## Module layout

| File | Change |
| --- | --- |
| `autopilot.py` | P0 run flow; drop AGENTS.md sync, evidence log, implicit FactGate init, root report |
| `agent_runners.py` | New: claude, codex, verify-only runners |
| `autopilot_state.py` | New: state paths, lock, atomic JSON, run/item records, worktree helpers |
| `tick.py` | New: tick cycle, cron matcher, work selection, `--every` |
| `harness.py` | CLI wiring for `autopilot`, `tick`, `schedule print`; lesson matching |
| `schemas/autopilot-queue-item.schema.json` | New queue item contract |
| `bin/00bot.js`, `package.json` `files` | Ship the new modules |

Python stays standard-library only.
