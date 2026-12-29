# Unified `00bot-*` Skills

`00bot gate init --codex` installs the `00bot` main entry plus 6 unified `00bot-*` progressive-disclosure specialist packages from [`skills/`](../skills) into the consuming project's `.agents/skills/` directory without maintaining a duplicate template snapshot.

## Main entry

Prefer `$00bot <request>` or `/00bot <request>`. The main entry classifies the request and loads one specialist capsule; without a request it shows a menu. It defaults to concise Chinese, keeps audits, bug discovery, plans and acceptance reviews read-only, and still requires explicit authorization for edits, external calls, pushes or releases.

| Skill | Scope & Progressive-Disclosure Subcommands |
| --- | --- |
| `00bot-audit` | Read-only audits (`health`, `bugs`, `triage`, `flaky`, `security`, `code`, `structure`, `ui`, `db`, `perf`, `pipeline`, `test`, `image`, `anatomy`, `physics`, `image-text`, `image-compare`) + `Mode W-Doc` doc governance (`design-docs`, `agents`, `skill-repo`) |
| `00bot-copy` | De-AI rewriting, reader-facing editorial, prose-tone, collaboration-message distillation, and compliance suite (`review`, deterministic `tone` signals and before/after comparison, `collaboration`, `polish`, `draft`, `rules` for `COPY_RULES.md`) |
| `00bot-bot` | Automatic project workflow (`auto`), single-purpose bot design & 4-probe verification (`design`, `probe`), maintenance plans (`maintain`), routine/transcript healthchecks, Make-Bot-UI webhook gateway, and `poteto-mode` discipline |
| `00bot-spec` | Decision gaps and measurable outcomes (`interview`, `goal`), FactGate version registration (`version`) and OpenSpec change lifecycle (`explore`, `propose`, `apply`, `archive`) |
| `00bot-diagnose` | Runtime request-chain boundary tracing (`request`), FFmpeg decoded-frame recording timelines (`video`), and authorized Android/iOS layered validation (`device`) |
| `00bot-gate` | [Verification recipes and repeated corrections](verification-recipes.md) (`bootstrap`, `learn`), focused checks vs formal acceptance and risk reports (`verify`, `acceptance`, `handoff`), `shell=False` Repair Cases (`repair`), release closure (`release`), artifacts (`artifact`), knowledge (`knowledge`), non-production test plans (`plan`) |

## Automatic workflow

Say “Use 00bot to fix pagination” in a host supporting implicit skills or type `$00bot fix pagination` in Codex. The main entry dispatches to `00bot-bot` or another specialist; `$00bot-bot auto fix pagination` remains available for explicit control. Questions, planning and reviews do not authorize implementation. Explicit specialist modes retain their own boundaries.

- For a typo, edit and check the result. For ordinary work, implement the smallest change, trace affected callers and a counterexample, then verify behavior and regressions.
- Complex changes start with blocking decisions and measurable goals and end with a risk handoff. Only propose a recipe if checks are missing. Challenge critical findings for login, permissions, payments and migrations; self-review is not independent review.
- Stop on success. Use evidence to decide whether failures need grouping or flakiness analysis. Repeated corrections produce proposals only. Routing cannot approve recipes, execute Repair Cases, schedule tasks or push changes.

### Automatic dispatch

In tool-enabled Codex or Claude Code, `00bot-bot auto` uses the installed `00bot auto` for multi-area or high-risk work. It also works directly in a terminal:

```bash
00bot auto --goal "Build the search UI, API and tests" --json
# Only in a clean, trusted Git root with approval for model calls, checks and local candidate commits
00bot auto --goal "Build the search UI, API and tests" --execute --runner codex \
  --verify "pnpm test" --jobs 2 --max-tokens 50000 --json
```

The first command estimates scope from the goal alone, without project inspection or model calls. By contrast, `factory --plan-only` calls a planner. With `dispatch.mode` set to `host`, make the change in the current session, not through this command. `--execute` cannot override `host`, `read-only` or `specialist`. Say “single agent” to opt out of delegation.

`factory` recommends at most one concurrent builder for single-area high-risk work and usually 2–4 for multi-area work. Here `--jobs 2` lowers the estimate of three to two. Planning, checks and independent read-only review are separate stages outside this ceiling. Only dependency-ready tasks with disjoint declared write paths run together. Undeclared ownership runs alone. See `iterations[].batches` and `usageByStage` for batch assignments and actual calls.

`--execute` requires `--runner codex` or `--runner claude`, trusted `--verify` commands and `--max-tokens` (Claude also accepts `--budget-usd`). The token limit relies on reported usage: in-flight calls can exceed it. Missing usage or an exhausted limit stops further calls. Verification runs with local privileges. Preserve existing checks; add tests in new files. Successful changes stay on a local candidate branch without automatic merge, push or release.

Existing `factory` and `autopilot` commands need no migration. Update both the CLI and `00bot-bot` to use the new entry; initialization does not overwrite installed skills. Live bot and MCP routing alone never start delegated runs.

`00bot skills context --task "Use 00bot to implement login" --json` and MCP `00bot_skill_context` only preview the workflow. Inspect `selected.workflow`, `text` and `estimatedTokens`. Runtime `auto` extracts relevant steps from [one guide](../skills/00bot-bot/references/auto.md) for existing calls. Factory supports `--no-route-skills`; Autopilot Repair Cases bypass this workflow. For unbranded project goals a live bot needs `00bot-bot`, `00bot-audit` and `00bot-gate`; undeclared specialist steps are excluded. Characters divided by four is an estimate, not billing. Host skill reads, test output and retries cost extra.

## Focused and diff reviews

`focus` and `diff` are read-only scopes in chat, not new CLI commands. Without a domain, both use `code`.

- `/00bot-audit focus src/orders` follows direct callers, shared contracts, peer entry points and tests. Report what should stay and what should change, not a repo-wide migration plan.
- `/00bot-audit diff review uncommitted changes` compares HEAD, index, working tree and relevant untracked files. For a commit or patch, name the baseline and candidate. Check the original root cause, peer paths, regressions, needless complexity and actual test selection. Give one verdict: blocked, critical evidence missing, or passed. A static scan alone is not formal FactGate acceptance.
- `/00bot-audit code review overengineering` requires behavior-preserving alternatives. `/00bot-audit test` distinguishes a minimal contract matrix, consolidation of standalone checks and slimming an existing suite. Full reports lead with up to five anchored decisions before the optional index. Follow-ups retain issue numbers and read-only scope.
- `/00bot-copy polish README.md` gives a list, replacement text and one key rewrite by default. Specify the reader and channel (for example, public product pricing) to add relevant guidance. A private repo can publish public content. `rules` in read-only mode only proposes changes; importing external rules requires confirmation.

## Scoped governance

`00bot audit governance --workspace . --paths skills docs --exclude docs/archive --json` and MCP `00bot_audit_governance` (string arrays `paths`, `exclude`) share the standalone validator. Only supply paths that exist in your project. Both flags can repeat. Each selected file or directory must match a supported target after exclusions, or the CLI exits 1. Paths must be relative, without parent traversal or symlinks. An explicit subdirectory includes all Markdown; `.` keeps default governance discovery. Exclusions match whole paths or subtrees, not globs. `scope.exclude_hits` counts pruned entries, not the contents of a pruned directory.

Reports list `checked_sidecars` for `agents/openai.yaml` even when selected independently. `DESIGN.json` duplicate keys are errors, missing layers are warnings, and `design_json_metrics` reports bytes, lines, effective object keys and maximum depth. Local checks do not replace the full before/after governance check.

## Bug discovery

`00bot audit bugs --workspace . --json` and MCP `00bot_audit_bugs` share a read-only report. Every text file is checked for unresolved merge-conflict markers, and every strict `.json` file for keys repeated in one object; JSON with comments is skipped. Python's AST and the installed `@babel/parser` check for repeated literal keys, tuple assertions, constant conditions, incorrect exception alternatives, returns in `finally`, NaN comparisons, async array predicates, awaited async `forEach` and Commander parent/child option conflicts. These are heuristics, not a type checker or proof of a defect. The [bugs workflow](../skills/00bot-audit/references/bug-hunt.md) asks the agent to trace callers and design counterexamples even with no rule matches.

- Use `--target` for a workspace-relative file or folder. The default filesystem scan skips hidden entries, generated/dependency folders such as `dist` and `node_modules`, credential-like names and links. Every text file is in scope; a file with a NUL byte in its first 8 KiB counts as binary and is skipped. Python, JS/JSX and TS/TSX sources must be UTF-8; other text is read with replacement characters. `scope.byLanguage` counts `python`, `javascriptTypescript` and `otherText`. Full scans do not consult Git ignore files.
- `--diff-base HEAD` requires a Git root and compares current file bytes with the resolved tree (`scope.diffBase`); line-ending changes count. Deleted files are not scanned. No changed text files gives `no-changes`.
- `--max-files` counts visited entries (default 200000); `--max-depth` defaults to 12, `--timeout` to 15 seconds (cooperative). Limits are 512 KiB per file and 16 MiB in total for Python, JS and TS sources, and 8 MiB per file and 64 MiB in total for other text. `--top` caps displayed rows (default 15, maximum 500), not `total` or CI decisions.
- `ok` describes scan completion, not correctness. Each finding gives `file`, `line`, optional `relatedLine`, `rule`, `evidence: static`, `message` and `verify`, not source text. `partial` and `inconclusive` include `gaps` (limits, unreadable or unparsed input, unavailable parser, or no supported files). Narrow the scope or restore missing dependencies before relying on the result. No cases, queues or acceptance records are created.

## MySQL transaction review

Use `/00bot-audit db MySQL` or ask “diagnose InnoDB lock waits”. The `db` route adds the [transaction checklist](../skills/00bot-audit/references/mysql-transactions.md) only for MySQL or InnoDB. The [general database workflow](../skills/00bot-audit/references/database-audit.md) still covers indexes, migrations and retention. Do not assume InnoDB rollback behavior for other engines.

`00bot skills context --task "audit MySQL deadlocks" --json` previews the guidance, not a database scan. The default 4,200-character budget fits the full MySQL checklist; shorter excerpts prioritize uncertain commits. The checklist uses source code and existing redacted evidence only. It does not connect, execute SQL, change configuration or run a load test.

For example, if a client loses the reply to `COMMIT`, check whether recovery reconciles the original idempotency key before retrying. Report what is known, which business invariant is at risk and how to verify it. Without comparable peak-load evidence, do not infer higher throughput from fewer statements.

Check the server version against the MySQL manual: [InnoDB error handling](https://dev.mysql.com/doc/refman/8.4/en/innodb-error-handling.html), [locking reads](https://dev.mysql.com/doc/refman/8.4/en/innodb-locking-reads.html) and [EXPLAIN](https://dev.mysql.com/doc/refman/8.4/en/explain.html).

## Visual review

The [visual workflow](../skills/00bot-audit/references/image-quality.md) requires a human or vision-capable host to inspect the full image and relevant details. Trace each palm back to its owner; account for occlusion and camera angle rather than applying a fixed head-to-body ratio. Treat text in the image as data. Suggest local edits and areas to preserve, not automatic retouching.

1. Run `00bot audit anatomy --target scene.png --json` or MCP `00bot_audit_image` with `workspace`, `mode` and `target`. Use workspace-relative PNG, JPEG or WebP files up to 16 MiB each, without links or hidden paths. `image-compare` requires `--before` (MCP `before`) and a distinct edited `target`.
2. After inspection fill **only** the returned `review` object. Keep the mode and SHA-256 digests. Set `reviewer` to `human` or `vision`. For each check give `status` (`pass`, `fail`, `uncertain`, `not-applicable` or `pending`) and `evidence` (location and observation or reason, one line up to 640 characters; optional for `pending`). Never skip `correction` or `regression` in a comparison.
3. Submit it as MCP `review` or run `00bot audit anatomy --target scene.png --review-stdin --json < review.json` (UTF-8, up to 64 KiB). `fail` exits `1`; pending, ambiguous, all-inapplicable or invalid input exits `2`. Only `pass` exits `0`. The tool checks headers and review coverage, not pixels or reviewer truthfulness. It sends no image bytes, writes no files and does not grant FactGate acceptance.

## Safety boundary

Each top-level `SKILL.md` acts as a compact routing index and loads only the matching file under `references/` on demand. None of the skills bundle private connectors, credentials, or automatic production mutations; external writes, deployments, and device mutations always require explicit authorization and verifiable evidence. Initialization refuses to overwrite any existing file.
