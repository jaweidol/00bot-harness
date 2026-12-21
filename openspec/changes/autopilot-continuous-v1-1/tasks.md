# Tasks

Ordered. Each task names its check. Tests use temporary Git repositories and stub `claude` / `codex` executables on `PATH`; no live agent or network call.

## P0: safe single run

- [x] 1. Add `autopilot_state.py`: `ZEROBOT_HOME` resolution, per-project partition key from the hashed real path, atomic JSON write, process-owned file lock, stop-file check. Check: unit tests for partition key stability, cross-process contention, recovery after owner exit, same-name bot isolation, stop file in project and home.
- [x] 2. Replace verification: argv steps, operator rejection, bounded timeouts, process-group kill, digest-only step results, sanitized untracked tail. Check: tests prove `shell=False` (an argument containing `;` is passed literally or rejected), timeout yields `timedOut: true`, step results contain no raw output.
- [x] 3. Rewrite auto-detection to return argv steps or `None`; remove `py_compile`, `true`, and `ccopy_cli.py` branches; refuse with exit 2 when `None`. Check: one test per marker plus the empty-project refusal.
- [x] 4. Add worktree lifecycle: base commit resolution, `git worktree add -b 00bot/<run-id>`, commit on convergence, removal and branch deletion on failure, `--keep-failed`. Check: tests show the user's branch, index, working tree, and `HEAD` unchanged byte-for-byte after converged and failed runs; converged run leaves exactly one new branch with one commit; dirty main tree is reported and excluded.
- [x] 5. Remove project writes: `AGENTS.md` and `.claude/agents/` sync, `docs/evidence/v0.1.0/verification-log.md`, `00BOT_AUTOPILOT_REPORT.md`, implicit `init_factgate_layout`. Gate status is read only when `factgate.config.json` exists. Check: test with a pre-existing `AGENTS.md` asserts it is unchanged and no new tracked files appear outside the run branch.
- [x] 6. Add limits: `--max-rounds` (1–10), `--max-minutes`, `--runner-timeout`, `--budget-usd`, stop file between rounds. Check: tests for each limit producing outcome `limit` or `stopped` and a valid `run.json`.
- [x] 7. Restrict autopilot runners to `claude`, `codex`, `verify-only`; old choices fail with a message naming the replacement. Check: CLI tests for each old choice and for `verify-only` summary text.
- [x] 8. Write `run.json` after every round with no absolute paths. Check: test scans the record for the temporary directory path and home directory.

## P1: continuous operation

- [x] 9. Add `agent_runners.py` Claude runner: headless JSON, `--append-system-prompt`, `--permission-mode dontAsk`, Bash allowlist limited to declared argv, `--resume` from round 2, `--max-budget-usd` from remaining budget, version probe. Check: stub `claude` records its argv; tests assert the exact flags, resume on round 2, budget decrement, and `refused` on an unknown-option exit.
- [x] 10. Add the Codex runner with `--cd`, `--sandbox workspace-write`, `--json`, `-o`, `--model` and session resume. Check initial and resumed argv with a stub `codex`.
- [x] 11. Add queue item schema `schemas/autopilot-queue-item.schema.json` and a loader with validation errors that name the file and field. Check valid, invalid, disabled and duplicate-id fixtures.
- [x] 12. Track attempts, consecutive failures and blocked items by content digest. Check that three failing ticks block the item and editing the queue file reactivates it.
- [x] 13. Match five-field cron windows for `transcript-healthcheck` and `routine-healthcheck`. Check lists, ranges, steps, weekdays, `lastRunAt`, quiet windows and one-time unsupported reports.
- [x] 14. Select eligible Repair Cases on explicit `tick --repair-run`. Execute targeted and regression checks via `gate repair run` and commit clean evidence on the run branch. Check both commits and the original case in a synthetic-shop copy.
- [x] 15. Add `00bot tick` with one item per cycle, silent idle, lock and stop handling, a single summary line, exit codes 0/1/2 and a foreground `--every` loop. Check each path in `test_tick.py`.
- [x] 16. Add `00bot schedule print` for launchd, cron and GitHub Actions. Check generated templates and workspace placeholders.
- [x] 17. Normalize exact lesson matches, count repeats and use stable rules for recurring failures. Check substring collisions, duplicate counting and promotion on a second bot's success.

## Integration and documentation

- [x] 18. Wire the CLI in `harness.py` and `bin/00bot.js`, include the runtime modules in the package, and discover the Python suites. Check `tick --help` and `schedule print --cron` with `scripts/smoke-cli.mjs`.
- [x] 19. Update `README*.md`, `docs/architecture*.md`, `docs/configuration*.md` and `CHANGELOG.md` Unreleased, marking the autopilot CLI change as breaking. Check links with `pnpm check:docs`.
- [x] 20. Run release-relevant checks: `pnpm check:python`, `pnpm check:factgate`, `node bin/00bot.js gate -C examples/synthetic-shop check`, `node bin/00bot.js gate check`, `pnpm pack` plus a clean temporary-project smoke test of `tick` with a stub runner.
- [ ] 21. Record acceptance evidence in `.factgate/acceptance/v1.1.0/evidence.json` mapping every requirement to its cases, only after task 20 passes; update the version record with real source facts.
