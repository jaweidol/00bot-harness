# Bug discovery for every text file

Target version: `v1.4.0`. Requirements: [`docs/requirements/v1.4.0.md`](../../../docs/requirements/v1.4.0.md).

## Problem

- `skills/00bot-audit/scripts/bug_scan.py` walks only `.py`, `.js` and `.ts`-family files. Any other project returns `inconclusive` with `no_supported_files`.
- Language-independent defects, such as leftover merge-conflict markers and repeated JSON keys, are never checked.

## Scope

`all-files`, `conflict-marker`, `json-duplicate-key`.

## Non-goals

- No new language parsers and no new dependency. YAML and TOML duplicate keys are out of scope because the standard library has no YAML parser.
- No change to `audit quality`, which keeps its Python, JavaScript and TypeScript scope.
- No change to the existing rules or to `--diff-base` semantics.

## Affected contracts

- `scope.byLanguage` gains `otherText`.
- New rule id `conflict-marker`; `duplicate-key` now also comes from JSON files.
- `--target` accepts any file, not only a source file.
