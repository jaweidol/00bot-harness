# Code quality analysis with a fixed standard for new code

Target version: `v1.3.0`. Requirements: [`docs/requirements/v1.3.0.md`](../../../docs/requirements/v1.3.0.md).

## Problem

- `skills/00bot-audit/references/code-quality.md` is a prompt-only review guide. Nothing measures quality deterministically or compares a change with its base.
- `00bot audit bugs` finds correctness candidates, not maintainability problems, and treats every hit the same whether it is old or new.
- Autopilot and factory builders are told to make the smallest change, but not which style to write in. In a project with mixed formatting, the nearest code becomes the model, so legacy defects spread.

## Scope

`quality-analysis`, `house-standard`, `new-code-gate`, `legacy-inventory`, `builder-standard`.

## Non-goals

- No automatic reformatting or edits to legacy code.
- No replacement for the project's own linters or formatters; when they are configured, their settings define the standard.
- No new runtime dependency. Python uses the standard library; JavaScript and TypeScript use the existing `@babel/parser` dependency.
- No naming-convention, indentation-width or quote-style rules, because those depend on the surrounding block and belong to the project's formatter.

## Affected contracts

- New audit action `00bot audit quality`, reusing `--target`, `--diff-base`, `--fail-on-findings`, `--max-files`, `--max-depth`, `--timeout` and `--top`, and MCP tool `00bot_audit_quality`.
- New report kind `00bot-audit/quality-report`.
- Builder and reviewer prompt text gains one fixed rule each.
