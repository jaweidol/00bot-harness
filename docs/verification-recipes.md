# Measurable goals and risk-first handoffs

[简体中文](verification-recipes.zh-CN.md) · [Recipe schema](../schemas/verification-recipe.schema.json)

In chat, `/00bot-spec interview` checks the project before asking one consequential question at a time. `/00bot-spec goal` defines the workload, threshold, invariants, regression checks and stop conditions. `/00bot-gate bootstrap` drafts the recipe. These are Skill prompts, not terminal commands. Use `$00bot-spec goal` on hosts that support it. Preview a route with `00bot skills context --task '/00bot-gate verify' --json`.

## Preview before execution

1. `00bot verify bootstrap --json` prints a draft, without installs, project execution or file writes. Check inferred test and start scripts, variable names from `.env.example`, optional variables and fixtures. Fill empty `checks`, replace a `null` port and add a dependent behavioral check, or omit `service`.
2. Save a reviewed draft as a new `checks.json` in a trusted project. `00bot verify plan --recipe checks.json --json` validates it and prints the recipe and file digest. Review scripts, dependencies, capture plans and side effects. Never put credentials in the recipe or arguments.
3. After explicit approval, replace the placeholder in `00bot verify run --recipe checks.json --approve REVIEWED_DIGEST --json`. Never pipe the preview into automatic approval. The digest binds recipe bytes, not the approver, code, dependencies or environment. Recheck trust after changes. Execution takes place in `--workspace` with local privileges, **not in a sandbox**. Use an isolated trusted test project without production credentials.

Try this synthetic example in an empty Node project. Its output is exactly three bytes, `abc`:

```json
{
  "schemaVersion": 1,
  "checks": [{
    "id": "export",
    "argv": ["node", "-e", "process.stdout.write('abc')"],
    "repeat": 3,
    "timeoutSec": 5,
    "maxDurationMs": 2000,
    "stdoutSha256": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
  }]
}
```

Measure the baseline on the same workload and pin its reviewed digest, never the candidate's. `maxDurationMs` measures whole-command latency including startup. For internal timing, use a dedicated benchmark that asserts its own limit. `repeat` accepts 1–20 attempts per check, up to 32 checks and 100 attempts in total. Attempts share the workspace and service; reset fixtures in the check. A later pass never erases failure. Blockers stop further attempts for that check. `timeoutSec` must be positive and at most 1800; defaults are 300 for checks and 30 for service startup. `.00bot/STOP` prevents subsequent attempts.

## Application checks

Example optional `service`: `{"argv":["pnpm","run","start"],"port":3000,"timeoutSec":30}`. Use a foreground POSIX process configured to bind only to loopback. The runner refuses an occupied port, waits for TCP readiness on `127.0.0.1` and cleans up its process group on exit. Readiness does not prove identity. Mark dependent checks `requiresService: true` and assert product-specific success and rejection paths. Independent checks still run if startup fails. Global `requiredEnv` names are prerequisites for every check, not variable values.

A browser check can use `argv: ["00bot","capture","run","--plan",".00bot/capture/login.json","--phase","check"]`. Review the plan, assertions, synthetic inputs and local evidence writes separately. Verification receipts include statuses, timings and digests, not raw command output. Exit 0 means all attempts passed, 1 means a failure, 2 means refused or blocked. Failures and blockers may coexist. No formal acceptance, repair or release facts are created. `00bot gate check` never executes recipes. Repair Cases still require explicit `00bot gate repair run`.

## Evidence workflows

- `/00bot-audit bugs --challenge` or `00bot audit bugs --challenge --json` prepares rule-specific counter-questions without executing project code or calling a model. Arrange an independent reviewer separately. Repeat the same scan with `--review-stdin` and `{"decisions":[{"id":"CURRENT_ID","verdict":"refuted","evidenceId":"guard-1"}]}`. Use `refuted`, `survives` or `unresolved`. Retain the referenced evidence. The tool does not authenticate reviewers or prove reproduction. Changed files invalidate old IDs. Omitted and undisplayed rows stay unresolved. `--fail-on-findings` still considers all original candidates. Counter-review cannot enqueue.
- Feed saved receipts to `00bot audit triage --observations-stdin --json < result.json` or `00bot audit flaky --observations-stdin --json < result.json`. Sanitized external example: `{"observations":[{"cohort":"rev1-ci","id":"login","attempt":1,"status":"failed","signature":"parse-body"}]}`. A cohort must share revision, environment and fixture conditions; each run is separate by default. Equal signatures are leads, not proven causes. Only mixed `passed` and `failed` attempts on the same check indicate possible flakiness. `blocked` does not count. In chat use `/00bot-audit triage` or `/00bot-audit flaky`.
- `/00bot-gate learn` reviews repeated corrections. `00bot lessons --suggest-stdin --json` accepts `{"corrections":[{"ruleId":"verify-first","evidenceId":"run-1","cause":"objective"}]}`. Two distinct evidence IDs per rule are required for a proposal. Causes: `context`, `routing`, `preference`, `objective`, `obsolete`. No ledger writes.
- `/00bot-bot maintain` plans bounded `evolve --scan-only` runs without installing a scheduler. `/00bot-gate handoff` reports rollback risk, tested and untested behaviors, decisions, deviations and one reproducible check. No automatic cloud jobs, pushes, PRs or merges.
