# Design: code quality analysis with a fixed standard for new code

## Components

- `skills/00bot-audit/scripts/quality_scan.py`: scope (reusing `bug_scan.py` target checks, Git diff scope and safe reads), standard resolution, Python metrics with `ast` and `tokenize`, line checks, classification and the report.
- `skills/00bot-audit/scripts/quality_scan.mjs`: JavaScript and TypeScript function metrics and patterns with `@babel/parser`. One JSON array in, one JSON array out.
- `runtime/audit_bridge.py` `run_quality_scan`, `00bot audit quality`, MCP `00bot_audit_quality`.

## Limits

| Rule | Severity | Limit |
| --- | --- | --- |
| `function-length` | warning | more than 60 lines |
| `complexity` | error | cyclomatic complexity more than 10 |
| `nesting` | warning | nesting depth more than 4 |
| `parameters` | warning | more than 6 parameters |
| `swallowed-exception` | error | Python: a bare, `Exception` or `BaseException` handler whose body is only `pass` or `...`; JS/TS: an empty `catch` with no explanatory comment. A narrow handler such as `except ProcessLookupError: pass` or a commented empty `catch` is a documented, deliberate ignore. |
| `py.bare-except` | error | `except:` |
| `py.mutable-default` | error | list, dict or set literal or constructor as a default |
| `debugger` | error | `breakpoint()`, `pdb.set_trace()`, `debugger;` |
| `js.var` | warning | `var` declaration |
| `ts.any` | warning | explicit `any` |
| `ts.ignore` | warning | `@ts-ignore` comment |
| `style.tab-indent` | warning | tab indentation when the standard is spaces |
| `style.mixed-indent` | error | tabs and spaces in one line's indentation |
| `style.trailing-space` | warning | trailing spaces or tabs |
| `style.crlf` | warning | CRLF ending when the standard is LF |
| `style.line-length` | warning | longer than the standard's maximum |

Complexity counts 1 plus each `if`, `elif`, loop, `except`, conditional expression, `case`, boolean operator operand beyond the first, `&&`, `||`, `??`, `catch` and comprehension condition. Nesting counts nested control blocks inside a function.

## Standard resolution

For each language and setting, the first declared source wins:

1. `.editorconfig` sections matching the file (`[*]`, `[*.py]`, `[*.{js,ts}]`): `indent_style`, `end_of_line`, `trim_trailing_whitespace`, `max_line_length`.
2. Python: `pyproject.toml` `[tool.ruff] line-length`, then `[tool.black] line-length`.
3. JavaScript and TypeScript: `.prettierrc` or `.prettierrc.json`: `useTabs`, `printWidth`, `endOfLine`.
4. Language default: Python spaces, LF, 88 columns (Black and Ruff default); JavaScript and TypeScript spaces, LF, 80 columns (Prettier default); no trailing whitespace.

Each setting records `source`, for example `.editorconfig [*.py]` or `default: Black/Ruff`.

## Classification with `--diff-base`

- Line rules apply only to added lines from `git diff --unified=0 <base>` (plus every line of untracked files). Line findings elsewhere in scope are `legacy`.
- Function rules match functions by qualified name between the base blob and the current file. A finding is `new` when the function is new or the rule did not fire at the base, `worsened` when the metric value increased, and `legacy` otherwise.
- Pattern rules (for example `js.var`, `py.bare-except`) are `new` when their line is an added line, else `legacy`.
- Without `--diff-base`, everything is reported as `legacy` analysis.

## Report

```json
{
  "kind": "00bot-audit/quality-report", "schemaVersion": 1, "ok": true, "outcome": "new-findings",
  "scope": { "target": ".", "diffBase": "<tree>", "filesScanned": 3, "byLanguage": {"python": 2}, "unchanged": 5 },
  "standard": { "python": { "indent": {"value": "spaces", "source": "default: PEP 8"}, "...": {} } },
  "summary": { "new": 2, "worsened": 1, "legacy": 40, "errors": 1 },
  "findings": [ { "file": "app.py", "line": 12, "rule": "js.var", "class": "new", "severity": "warning",
                  "symbol": "load", "value": 14, "limit": 10, "baseValue": 11, "message": "..." } ],
  "legacy": { "byRule": {"js.var": 34}, "files": [ {"file": "app.js", "findings": 30} ] },
  "inventory": [ { "file": "app.js", "tabIndentLines": 40, "spaceIndentLines": 60, "crlfLines": 0, "varDeclarations": 34,
                   "newCodeHeldTo": "spaces, LF (default: Prettier)" } ],
  "gaps": {}
}
```

`findings` lists `new` and `worsened` first, then legacy, up to `--top`. Outcomes with `--diff-base`: `new-findings`, `clean-change`, `no-changes`. Without it: `findings`, `no-findings`. Incomplete coverage: `partial` (something scanned) or `inconclusive` (nothing scanned).

## Builder and reviewer rule

Autopilot instructions and the factory builder prompt add: write new and changed code to the project's declared formatter or linter settings, or the language's standard style when none is declared; do not copy inconsistent formatting or weak patterns from nearby legacy code; leave unrelated legacy code unchanged. The reviewer prompt adds: reject new code that copies legacy defects.
