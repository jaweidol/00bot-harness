# Tasks

- [x] 1. Walk and target every file for `audit bugs` only; skip binary files; keep source limits and add text limits. Check: a mixed workspace, a binary-only workspace and an oversized text file.
- [x] 2. `conflict-marker` rule on every text file. Check: a conflict in a source file and in a non-source file, and no hit for lone markers or longer runs.
- [x] 3. `duplicate-key` for strict JSON with line numbers. Check: nested and minified objects, arrays, and a JSON-with-comments file that is skipped.
- [x] 4. `audit quality` keeps its source-only scope. Check: its tests.
- [x] 5. Document in `README.md`, `README.zh-CN.md`, `docs/codex-skills*.md`, the `bugs` workflow, the MCP description and `CHANGELOG.md`. Check: `pnpm check:docs` and the Skill tests.
- [x] 6. Run `pnpm check:python`, `pnpm check:factgate`, both gate checks and the new-code quality gate.
