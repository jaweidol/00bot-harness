# Tasks

Ordered. Each task names its check. Tests build temporary Git repositories with deliberately inconsistent legacy code.

- [x] 1. Standard resolution from `.editorconfig`, `pyproject.toml` and Prettier JSON, with language defaults and a named source per setting. Check: each source, precedence, and a messy repository that still resolves to the default.
- [x] 2. Python metrics and patterns in `quality_scan.py`. Check: one fixture per rule, with values and limits.
- [x] 3. JavaScript and TypeScript metrics and patterns in `quality_scan.mjs`. Check: one fixture per rule, and an unparsable file reported as a gap.
- [x] 4. Line checks against the standard. Check: tab, mixed, trailing, CRLF and length on new lines only.
- [x] 5. Classification with `--diff-base`: added lines, function matching, `new`, `worsened`, `legacy`, untracked files. Check: a legacy file full of problems where a clean change is `clean-change`, a change that copies legacy style is `new-findings`, and a function made worse is `worsened`.
- [x] 6. Legacy inventory next to the rule new code was held to. Check: counts on a mixed file.
- [x] 7. CLI `00bot audit quality`, `--fail-on-findings` exit codes and MCP `00bot_audit_quality`. Check: CLI exit 0, 1 and 2, and MCP call.
- [x] 8. Builder and reviewer rule in autopilot and factory prompts. Check: prompt tests.
- [x] 9. Document in `README.md`, `README.zh-CN.md`, `CHANGELOG.md` and the `00bot-audit` Skill. Check: `pnpm check:docs` and the Skill tests.
- [x] 10. Run release-relevant checks: `pnpm check:python`, `pnpm check:factgate`, both gate checks and `pnpm pack` with the package smoke.
