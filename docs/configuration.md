# Configuration reference

[简体中文](configuration.zh-CN.md)

`factgate.config.json` is the project entry point. All configured paths are relative to the repository root.

- `project`: stable project id and display name.
- `stableBranch`: the project's real stable branch; FactGate does not assume `main` or `master`.
- `repositories`: source repositories involved in delivery. Required repositories participate in implementation and production gates.
- `environments`: named environments classified as development, test, staging, or production.
- `documentTypes`: project-specific document categories accepted by version records.
- `paths`: locations for versions, acceptance evidence, repairs, and OpenSpec changes.
- `policies.requireOpenSpec`: requires a ready or later OpenSpec change before `specified`.
- `policies.requireAcceptanceBeforeRelease`: prevents `released` without verified acceptance.
- `policies.requireDedicatedWorktree`: records the collaboration policy for agent instructions; the validator does not create or delete worktrees.

## Records

One JSON file represents one version. Source and deployment records are per repository. Deployment environments must exist in configuration, commits use 7–40 hexadecimal characters, and all published releases need concrete non-`pending` anchors.

Evidence manifests must cover every registered document. Each document maps to requirements, each requirement maps to cases, passing and failing cases point to existing evidence files, and blocked or skipped cases explain why.

Each version document `ref` is either a repository-relative file or an absolute `http` or `https` URL. Local references must name an existing file whose real path remains inside the repository. FactGate does not fetch external URLs during checks.

Repair Cases use repository-relative paths and argv arrays. The runner verifies that the selected repository is currently checked out at the phase's declared commit before execution.

## Python runtime data

`ZEROBOT_DATA_DIR` selects the parent of `fleet/` and `exports/`. It defaults to the installation root so existing fleets remain available. Start the CLI, MCP server and web UI with the same absolute path to share a fleet. Changing the setting selects the data at the new location. Migrate existing files separately if needed.

```sh
export ZEROBOT_DATA_DIR="$HOME/.00bot/data"
00bot init --empty
00bot list --json
```

`ZEROBOT_HOME` holds project locks, run records and worktrees for Autopilot and Factory. It defaults to `~/.00bot`. FactGate reads delivery facts from the repository selected by `00bot gate -C <project-directory>`.

## Local factory console

`00bot ui` defaults to the current Git project and listens on `127.0.0.1:8765`. Repeat `--workspace` to register multiple trusted Git repositories. Use the link printed at startup to enter the console, and open `/bots` for the original bot dashboard. From the 00bot-harness checkout, `pnpm start` opens the console server and `python3 runtime/web_ui.py` serves the original dashboard on its own.

```sh
00bot ui --workspace . --workspace ../another-project --runner codex \
  --model gpt-6.3-astra --verify 'node --test'
```

The console defaults to `--runner codex`. To use an authenticated Claude Code CLI, set `--runner claude`. Choose a model available to the runner at startup with `--model NAME` and override the planner or reviewer with `--planner-model NAME` or `--reviewer-model NAME`. The defaults are `--jobs 2`, `--max-iterations 3`, and `--max-minutes 30`. The runner call and verification step timeouts are `--runner-timeout 900` and `--verify-timeout 300` in seconds. Use `--port` to change the listening port. Only Claude supports a budget such as `--budget-usd 2`.

- Start a new requirement immediately, run the next item in the current queue, or confirm automatic processing for up to 10 attempts. Each queued attempt starts independently from `HEAD`. Attempts in a batch share the `--max-minutes` limit and the `--budget-usd` allowance, if set. Three consecutive failures block the item. A batch ends if the queue changes or an attempt returns `stopped`, `refused`, or `limit`.
- Pause the project from the console to stop at the next safe point. Clear the pause, then start the next run manually. A project or global `STOP` file must be removed separately before a run can start.
- Open run history to see verification checks, the independent review, iterations, and usage and cache figures from individual runner calls. Request rework from the exact candidate commit of a passing factory run. Adoption records a local decision. Use the CLI for delivery.
- On the **持续迭代** page, start one scan or one evolution cycle and inspect the results. Use `00bot evolve` in the terminal for repeated cycles, self-upgrade, or delivery.

## Autopilot queue

From a Git repository with at least one commit, create `.00bot/queue/` and save one file per task as `<id>.json`. For example, `.00bot/queue/fix-login.json` can target a Node project with a login test.

```json
{
  "schemaVersion": 1,
  "id": "fix-login",
  "goal": "Accept email addresses with a plus sign at login and add a regression test.",
  "verify": [
    { "id": "login", "argv": ["node", "--test", "test/login.test.js"], "cwd": ".", "timeoutSec": 300 }
  ],
  "priority": 10,
  "enabled": true
}
```

Give each item a unique `id` and each verification step a unique ID within the item. Optional `dependsOn` (array of queue item IDs), `ownedPaths` (repository-relative path scopes), and `origin` (`manual`, `audit-bugs`, `self-upgrade`, `postmortem`) order dependent work without cycles. Use `00bot audit bugs --enqueue` to materialize static bug candidates into `.00bot/queue/`. Use one `argv` array per command. Each `cwd` is relative to the run worktree and must stay inside it. The default timeout is 300 seconds per step, with a maximum of 1800. See the [queue schema](../schemas/autopilot-queue-item.schema.json).

Choose one invocation. The first checks the selected queue item once. The second processes one item. The third polls locally until Ctrl+C or a stop file. Replace `gpt-6.3-astra` with a model ID configured for your Codex CLI.

```sh
00bot tick --workspace . --runner verify-only
00bot tick --workspace . --runner claude --budget-usd 2
00bot tick --workspace . --runner codex --model gpt-6.3-astra --every 15m
```

- `--runner verify-only` runs the checks once without a builder, commit or item state update. Use it separately from `--every` and `--repair-run`.
- `--runner claude` is the default. Only Claude accepts `--budget-usd`, a per-run budget based on reported cost. An in-flight request can exceed the balance. `--max-rounds`, `--max-minutes` and `--runner-timeout` bound editing runs.
- Each cycle runs due health checks, then selects at most one enabled item in descending `priority` order, breaking ties by ascending `id`. Defaults are `priority: 0` and `enabled: true`. Each job starts from its own snapshot of `HEAD`. Review the `00bot/<run-id>` branch and merge prerequisites before running dependent jobs.
- A successful run marks the item `done`. Three consecutive failed runs mark it `blocked`. Editing the source file so its content digest changes resets the item's history. The project state in `$ZEROBOT_HOME/projects/<key>/items.json` persists across restarts.
- Create `.00bot/STOP` in the project or `STOP` in `ZEROBOT_HOME` to halt before the next round or cycle. Remove the file to resume scheduling. An idle cycle, an existing stop file or a busy project lock gives a silent exit 0. A cycle with results emits one JSON line. A failed run exits 1 and a configuration error or refusal exits 2.

Use `00bot tick --workspace . --repair-run` to include FactGate Repair Cases when the queue has no eligible work. An active code case at `reported`, `reproduced` or `diagnosed` must declare both `targeted` and `regression` checks. `00bot gate repair run` executes those checks. After a source commit, both phases must pass on the clean candidate for their records to be committed separately on the review branch. The original case and its stage stay under your control.

## Software factory

From an existing Git project, run `00bot factory` with an authenticated Claude Code or Codex CLI on `PATH`. This example assumes the project has a committed `test.js` that checks the displayed checkout total.

```sh
00bot factory --workspace . --runner codex --goal 'Calculate and display the checkout total' \
  --verify 'node --test test.js' --jobs 2 --max-iterations 3 --json
```

Add `--plan-only` to stop after a read-only project audit and a planner call. The plan includes requirements, architecture and an acyclic dependency graph of up to 12 tasks. A full run builds independent tasks in separate worktrees and integrates them on one new local `00bot/<run-id>` branch.

| Option | Behavior |
| --- | --- |
| `--base HEAD` | Start from a committed snapshot. Set another commit or ref to change the base. |
| `--runner claude` or `--runner codex` | Claude is the default. `--model NAME` applies to all roles. Override planning and review with `--planner-model NAME` and `--reviewer-model NAME`. |
| `--verify 'node --test test.js'` | Each occurrence supplies one argv command executed directly. Add `--verify 'pnpm test:ui'` if the project provides that UI suite. Omit `--verify` to use Autopilot's test detection. A full run requires a check. |
| `--jobs 2`, `--max-iterations 3` | Defaults allow two concurrent builders (1–8) and three total iterations (1–10), including the first plan. Tasks may optionally declare `ownedPaths` to defer overlapping edits and block out-of-scope file modifications. |
| `--max-minutes 30`, `--runner-timeout 900` | Defaults allow 30 minutes for the run and up to 900 seconds per runner call. |
| `--planner-timeout 600`, `--reviewer-timeout 600` | Optional limits for each planning and review call. Both default to `--runner-timeout`, so builders can keep a longer limit than planning and review. Also accepted by `tick --factory`, `ui` and `evolve`. |
| `--no-direct-fix` | By default, a failed check goes straight to one fix builder with the failure, without a new plan. The planner runs again only if that fix also fails, or after a review rejection or merge conflict. This flag restores a new plan after every failed check. |
| `--speculative-review` | Opt-in. Start the read-only review while the checks run in their own checkout. The review is used only if every check passes, and is discarded (but still recorded and paid for) otherwise. Ignored with `--budget-usd`. Saves the review wait on passing iterations of projects with slow checks. |
| `--parallel-checks` | Opt-in. Run the `--verify` steps at the same time, up to four at once, in the same checkout. Use only when the steps do not write the same files. |
| `--verify-timeout 300` | Each verification step defaults to 300 seconds, with a maximum of 1800 seconds. |
| `--budget-usd 2` | Optional Claude budget in USD for the whole run. Planning, building and review share it. Parallel builders split the remaining allowance. In-flight requests can exceed the reported balance. |
| `--max-tokens 50000` | Optional host-enforced total token cap across all runners (including Claude and Codex). |
| `--keep-failed` | Keep the failed integration worktree and branch for inspection. |
| `--resume RUN_ID` | Reuse the saved plan of an earlier run with the same goal, such as a `--plan-only` run or one that timed out after planning, and skip the planner call. |
| `--json` | Inspect the outcome and aggregate `usage` across roles and iterations. On success, use `branch` and `candidateCommit` to review the changes locally. |

Merge conflicts, failed checks and findings from a fresh read-only review feed the next plan within the limits. A rejected candidate must change before another review. The run stops early if two consecutive iterations produce identical files and failure feedback. You decide when to merge, push and release the local candidate.

In the JSON summary, `record` points to `$ZEROBOT_HOME/projects/<key>/runs/<run-id>/run.json`. Each `calls[]` entry represents one runner invocation, which can involve multiple model requests. It records `stage`, `iteration`, `usage`, `costUsd` and, for builders, `task`. `usageByStage` groups usage by `planner`, `builder` and `reviewer`.

Each call also records `durationMs`, and a failed call records `failureClass` (`timeout`, `usage-limit`, `auth`, `budget` or `crash`) with a sanitized `errorTail`. The run records `durationMsByStage` and its own `failureClass`. Before planning, the factory checks that the runner is installed and, for Codex, signed in, so a signed-out CLI is refused in seconds. After a provider usage limit, the project pauses that runner until the time the provider names, or 15 minutes by default, and later runs and `tick --factory` cycles are refused without calling the runner. Delete `projects/<key>/cooldown.json` under `ZEROBOT_HOME` to retry sooner.

```sh
00bot stats --workspace .          # this project
00bot stats --all-projects --json  # every project under ZEROBOT_HOME
```

`00bot stats` summarizes run records: build runs that converged, median time to converge, minutes lost to runs that ended without a result, failure classes and time per stage. Use it as the before and after benchmark for changes to the factory.

### Acceptance drafts

```sh
00bot acceptance draft --version v1.1.0 --run
```

Reads the `## requirement-id` sections of the version's product requirement documents, links each requirement to Python (`unittest`) and JavaScript/TypeScript (`vitest` / `node --test`) tests, runs the linked tests with `--run`, and writes `.factgate/acceptance/<version>/evidence.draft.json` and `draft-report.md`. Links come from `.factgate/acceptance/<version>/map.json`, from a `Covers: requirement-id` docstring or comment line, or, as an unconfirmed suggestion, from the requirement's words appearing in a test name. A requirement with no linked test is `blocked`. Once every case passes, `00bot acceptance promote --version v1.1.0` promotes the draft to `evidence.json` and updates the version record.

```sh
00bot tick --factory --workspace . --runner codex --every 15m
```

Each cycle processes at most one ordinary queue item with its declared checks, retry rules and saved state. `--max-rounds` sets the total factory iterations per attempt. `--factory` is mutually exclusive with `--repair-run` and `--runner verify-only`.

### Model routing and reusable lessons

`factory`, `tick --factory`, `ui`, and `evolve` accept `--core-model NAME` and `--fast-model NAME`. The core model handles planning, independent review, and risky, complex, dependency-heavy, or retried build tasks. Routine builds can use the fast model. Explicit planner and reviewer overrides take precedence. Unassigned roles fall back to `--model` or the runner default.

Use `--no-optimize-context` to turn off adaptive prompt compaction and `--no-reuse-lessons` to turn off learning and recalling practices from passing factory runs. Shared memory uses fixed practices supported by prior runs and stores project and run hashes and rule indicators.

## Continuous evolution

```sh
00bot evolve --workspace . --scan-only --verify 'node --test'
00bot evolve --workspace . --every 15m --cycles 3 --verify 'node --test'
```

`evolve` uses Codex by default and accepts the factory runner, model, verification, parallelism, iteration, timeout, and Claude budget options. It runs one cycle by default. `--every 15m` repeats in the foreground, indefinitely if `--cycles N` is omitted. Limits apply per cycle. Use Ctrl+C or the project stop controls to halt.

- Each cycle starts from the committed revision and runs verification in a clean checkout. A failure must reproduce in a second fresh checkout to become a repair requirement. The requirement is deduplicated by commit, verification commands, and failure signature. Environmental blockers and inconsistent failures yield `inconclusive`.
- With clean checks, a normal cycle may run the next manually queued task (or proactively scan committed source with `--feed-bugs` when the queue is empty). `--scan-only` ends after verification. `--self-upgrade` uses recent local factory history and project-local postmortem lessons to propose improvements when checks are clean and requires a committed `00bot-harness` checkout.
- Queue candidates must pass both the project scan and the task checks. On a green baseline, self-upgrade returns `blocked` before model dispatch unless the scan shows a measurable objective and a separate regression check. Running `--self-upgrade --merge-branch main --every 15m` from the source checkout being upgraded reloads that runtime each cycle.
- Self-upgrade requires passing factory verification and independent review, then a repeatable improvement in two clean baseline trials and two candidate trials. Existing checks and evaluator inputs must be preserved. An explicit benchmark supplied via `--verify` (for example `python3 scripts/factory_benchmark.py`) must write one complete stdout line such as `00BOT_METRICS {"workloadId":"login","tasks":10,"passed":10,"totalTokens":1200,"costUsd":0.04,"durationMs":3000}`. Optional `"toleranceRatio"` (`0.0`–`0.5`) or `--tolerance-ratio` bounds acceptable token/cost sampling jitter while requiring significant improvement beyond the noise band. Use the same workload and fields across trials, with an independent regression check. `totalTokens`, `costUsd`, and `durationMs` are optional. Approval requires a reproducible check fix, more passed tasks, fewer tokens, or lower cost, with no measured regression. Duration is informational.

### Deliver a reviewed candidate

```sh
00bot deliver --workspace . --run-id "$run_id" --merge-branch main \
  --deploy-local --health 'node --test' --release-local
```

`evolve` accepts the same delivery options to deliver a successful candidate in its cycle. Check out the named local branch with a clean working tree at the recorded base and keep the reviewed `00bot/<run-id>` branch at its recorded commit. By default, delivery fast-forwards only; pass `--rebase` to rebase onto an advanced target branch inside an isolated worktree, re-run verification checks, and ignore untracked `.00bot/queue/` files. `--deploy-local` stores a versioned snapshot, and any `--health` commands run against its copy before activation. `--release-local` stores a commit-addressed archive. Rerun `deliver` for the same run and branch to resume from its receipt. Local delivery records remain under `ZEROBOT_HOME`.

External promotion requires `--deploy-local --release-local --delivery-adapter NAME --target NAME` and a verified local snapshot. Install the executable on an absolute `PATH` entry outside the project and its state directory. The adapter receives `<stage> --target NAME --artifact PATH --sha256 DIGEST --run RUN_ID` and on success prints one JSON object to stdout with `ok: true`, `stage`, `target`, `runId`, `sha256`, and a short `anchor` identifier. The stages are `deploy`, `health`, and `publish`. Failed or interrupted health triggers `rollback`.

If the result of deploy, publish, or rollback is unconfirmed, reconcile it with the target before resuming. Save the matching receipt as `<stage>.receipt.json` alongside `promotion.json` in that run's state directory, then retry `deliver` with the same run, branch, adapter, and target. The receipt advances that stage without dispatching it again.

## Scheduling

`schedule print` writes a template to stdout. Review it and install it with your scheduler. The default interval is `15m`.

```sh
00bot schedule print --cron --workspace . --every 15m
00bot schedule print --launchd --workspace . --every 15m
00bot schedule print --github-actions --workspace . --every 15m
```

Set `ZEROBOT_WORKSPACE` to the absolute path of the same checkout used to generate the template. Replace `/path/to/workspace` in cron or launchd. For GitHub Actions, set `vars.ZEROBOT_WORKSPACE` and use a self-hosted Linux runner with that checkout. Provide `00bot` and the authenticated runner on `PATH`, and use the same `ZEROBOT_HOME` and `ZEROBOT_DATA_DIR` as the CLI.

The templates call `tick` with its default runner. To use the factory workflow for queued goals, insert `--factory` after `tick` in the generated command. To use Codex, add `--runner codex --model "$MODEL_ID"` and set `MODEL_ID` in the job environment. Configure rotation for `projects/<key>/tick.log` under `ZEROBOT_HOME` on the scheduler host.

Use a positive integer with `s`, `m`, `h` or `d`. Cron templates accept whole minutes dividing an hour or whole hours dividing a day. The GitHub Actions template requires at least five minutes.

## Reading model usage

With an existing bot and a configured provider, set `MODEL_ID` to a supported model name and run a single turn or a live probe.

```sh
00bot run 00bot --provider openai --model "$MODEL_ID" --input "Summarize the bot's job" --json
00bot probe 00bot --provider openai --model "$MODEL_ID" --json
```

`run --json` reports `usage` for one request. Live `probe --json` aggregates all requests in `usage` and exposes each in `live_probe_results[].usage`. `autopilot --json` summarizes `usage` across builder rounds, each of which may include several model requests. The per-round breakdown is in `rounds[].usage` in `$ZEROBOT_HOME/projects/<key>/runs/<run-id>/run.json`.

| Field | Interpretation |
| --- | --- |
| `inputTokens`, `outputTokens`, `totalTokens` | Observed counts. Input includes cached tokens. `cacheReadTokens` and `cacheWriteTokens` describe that input. |
| `coverage`, `cacheCoverage` | Fractions of `samples` with both input and output counts (`measuredSamples`) and with both input and cache-read counts (`cacheSamples`), respectively. |
| `cacheHitRate` | Fraction of cache-measurable samples with a positive cache read. |
| `cacheTokenRatio` | Cache-read tokens divided by input tokens across cache-measurable samples. |

Missing counts and ratios with no denominator are `null`. Aggregates include only observed values. For example, if two of four samples report input/cache reads of 100/60 and 200/0, `cacheCoverage` is 0.5, `cacheHitRate` is 0.5 and `cacheTokenRatio` is 0.2. Stable instructions and tools precede changing input to allow prefix reuse. Actual cache reads depend on the provider. `costUsd` records the Claude-reported round cost when available.
