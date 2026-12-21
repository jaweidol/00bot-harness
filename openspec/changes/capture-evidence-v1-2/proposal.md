# Verifiable fix evidence for web pages

Target version: `v1.2.0`. Requirements: [`docs/requirements/v1.2.0.md`](../../../docs/requirements/v1.2.0.md).

## Problem

00bot can prove that a check went from red to green, but not what a person would see. For a web page bug the strongest evidence is visual: the broken screen before the fix and the working screen after it, captured the same way both times.

Facts in the current source:

- `00bot-diagnose video` extracts frames from a recording someone already made. Nothing makes the recording.
- `00bot audit image-*` reviews an image a person supplies. Nothing captures one.
- Repair Cases record exit codes and output digests, with no visual evidence.
- Nothing reports whether this machine can capture at all before work starts.

## Scope

`capture-preflight`, `capture-plan`, `step-screenshots`, `local-media`, `host-boundary`, `fix-evidence`.

## Non-goals

- No terminal recording, mobile device capture or desktop screen recording.
- Playwright is not a runtime dependency. It is resolved from the project, from 00bot's own development install, or from `ZEROBOT_PLAYWRIGHT`.
- No upload of media anywhere, and no media files in the repository by default.
- No automatic edits to FactGate version, acceptance or release records. A person links capture records as acceptance evidence.
- No web UI or MCP tool in this version.

## Affected contracts

- New CLI: `00bot capture preflight|run|verify|compare`.
- New schemas: `schemas/capture-plan.schema.json`, `schemas/capture-record.schema.json`, registered in `src/schemas.ts`.
- New packaged runtime file: `runtime/capture_runner.mjs`.
- `capture run` exits 0 on pass, 1 on fail and 2 when blocked or refused, so a Repair Case can use it as an argv reproduction or regression command.
