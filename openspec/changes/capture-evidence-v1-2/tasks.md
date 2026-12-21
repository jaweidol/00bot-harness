# Tasks

Ordered. Each task names its check. Unit tests use a stub runner and need no browser. The end-to-end test serves a local page and runs only when preflight reports `ready`.

- [x] 1. Add `schemas/capture-plan.schema.json` and `schemas/capture-record.schema.json`, registered in `src/schemas.ts`. Check: schema tests accept the design examples and reject an unknown action and an absolute media path.
- [x] 2. Add plan loading and validation in `runtime/capture.py` with file-and-field errors and a canonical digest. Check: valid plan, every action's required fields, duplicate step id, plan outside the workspace.
- [x] 3. Add the host boundary. Check: loopback, `.localhost`, `.test`, `--allow-host`, refused external base URL and `goto`.
- [x] 4. Add `runtime/capture_runner.mjs` (Playwright resolution, preflight, steps, per-step screenshots, video, request routing, sanitized errors). Check: end-to-end test.
- [x] 5. Add `capture run`: preflight, bounded `shell=False` runner process, media hashing, record writing, revision and dirty state that ignores record folders, exit codes. Check: stub-runner tests for pass, fail, blocked, timeout and no host paths in the record.
- [x] 6. Add `capture verify` and `capture compare`. Check: tampered and missing media, every compare reason, and a qualified verdict.
- [x] 7. Wire `00bot capture` in `harness.py`, package `runtime/capture_runner.mjs`, and add a CLI smoke. Check: `capture --help` and `capture preflight --json`.
- [x] 8. End-to-end: a local page with a bug at one commit and the fix at the next, baseline fails, candidate passes, compare qualifies, verify matches. Check: `test_capture.CaptureEndToEndTests`.
- [x] 9. Document in `README.md`, `README.zh-CN.md` and `CHANGELOG.md`. Check: `pnpm check:docs`.
- [x] 10. Run release-relevant checks: `pnpm check:python`, `pnpm check:factgate`, both gate checks and `pnpm pack` with the package smoke.
