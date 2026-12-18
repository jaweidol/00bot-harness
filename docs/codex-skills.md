# Unified `00bot-*` Skills

`00bot gate init --codex` installs the 6 unified `00bot-*` progressive-disclosure skill packages from [`skills/`](../skills) into the consuming project's `.agents/skills/` directory without maintaining a duplicate template snapshot.

| Skill | Scope & Progressive-Disclosure Subcommands |
| --- | --- |
| `00bot-audit` | Read-only audits (`health`, `bugs`, `security`, `code`, `structure`, `ui`, `db`, `perf`, `pipeline`, `test`) + `Mode W-Doc` doc governance (`design-docs`, `agents`, `skill-repo`) + bug, governance and artifact probes |
| `00bot-copy` | Reader-facing editorial, prose-tone, and compliance suite (`review`, deterministic `tone` signals and before/after comparison, `polish`, `draft`, `rules` for `COPY_RULES.md`) |
| `00bot-bot` | Single-purpose bot design & 4-probe verification (`design`, `probe`), routine/transcript healthchecks, Make-Bot-UI webhook gateway, and `poteto-mode` discipline |
| `00bot-spec` | FactGate version registration (`version`) and OpenSpec change lifecycle (`explore`, `propose`, `apply`, `archive`) |
| `00bot-diagnose` | Runtime request-chain boundary tracing (`request`), FFmpeg decoded-frame recording timelines (`video`), and authorized Android/iOS layered validation (`device`) |
| `00bot-gate` | FactGate local vs formal acceptance (`verify`, `acceptance`, `handoff`), `shell=False` red-green-regression Repair Cases (`repair`), production release closure (`release`), artifact intake (`artifact`), knowledge capture (`knowledge`), and non-production fixture/notification/route/import plans (`plan`) |

## Bug discovery

`00bot audit bugs --workspace . --json` and MCP `00bot_audit_bugs` share a read-only report. Python's AST and the installed `@babel/parser` check for repeated literal keys, tuple assertions, constant conditions, incorrect exception alternatives, returns in `finally`, NaN comparisons, async array predicates, awaited async `forEach` and Commander parent/child option conflicts. These are heuristics, not a type checker or proof of a defect. The [bugs workflow](../skills/00bot-audit/references/bug-hunt.md) asks the agent to trace callers and design counterexamples even with no rule matches.

- Use `--target` for a workspace-relative file or folder. The default filesystem scan skips hidden entries, generated/dependency folders such as `dist` and `node_modules`, credential-like names and links. Only UTF-8 Python, JS/JSX and TS/TSX sources are in scope. Full scans do not consult Git ignore files.
- `--diff-base HEAD` requires a Git root and compares current source bytes with the resolved tree (`scope.diffBase`); line-ending changes count. Deleted files are not scanned. No changes to supported sources gives `no-changes`.
- `--max-files` counts visited entries (default 200000); `--max-depth` defaults to 12, `--timeout` to 15 seconds (cooperative). Limits are 512 KiB per file and 16 MiB for source input. `--top` caps displayed rows (default 15, maximum 500), not `total` or CI decisions.
- `ok` describes scan completion, not correctness. Each finding gives `file`, `line`, optional `relatedLine`, `rule`, `evidence: static`, `message` and `verify`, not source text. `partial` and `inconclusive` include `gaps` (limits, unreadable or unparsed input, unavailable parser, or no supported files). Narrow the scope or restore missing dependencies before relying on the result. No cases, queues or acceptance records are created.

## Safety boundary

Each top-level `SKILL.md` acts as a compact routing index and loads only the matching file under `references/` on demand. None of the skills bundle private connectors, credentials, or automatic production mutations; external writes, deployments, and device mutations always require explicit authorization and verifiable evidence. Initialization refuses to overwrite any existing file.
