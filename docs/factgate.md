<p align="center">
  <img src="assets/factgate-hero.webp" alt="00-Astro levitating satin-white AI core beside translucent cobalt-violet architecture cards and an emerald check ring" width="100%" />
</p>

# FactGate

[简体中文](factgate.zh-CN.md)

[![CI](https://github.com/jaweidol/00bot-harness/actions/workflows/ci.yml/badge.svg)](https://github.com/jaweidol/00bot-harness/actions/workflows/ci.yml)

**Evidence-driven software delivery.** FactGate turns specifications, source commits, acceptance evidence, repair checks, and production deployment anchors into explicit gates that both humans and coding agents can verify.

> FactGate is integrated into `00bot-harness` v1.0.0 as the project's TypeScript delivery subsystem.

## Why FactGate?

Software delivery often collapses different claims into one vague “done.” FactGate keeps them separate:

```text
planned -> specified -> implemented -> verified -> released
```

- A proposal is not implementation.
- A green test is not acceptance coverage.
- Acceptance is not production release.
- A preview URL is not a production deployment anchor.
- A repair needs reproducible red, green, and regression evidence.

FactGate records facts and derives the highest defensible stage. It does not deploy software, call business services, send messages, or run an agent platform.

## Quick start

```sh
pnpm install --frozen-lockfile
pnpm build
node bin/00bot.js gate init --codex
node bin/00bot.js gate check
node bin/00bot.js gate status
```

Initialization is non-destructive: existing files are never overwritten. The generated project contains `factgate.config.json`, a reusable `AGENTS.md` harness contract, `.factgate/`, `openspec/changes/`, and 20 optional, provider-neutral Codex skills covering the full delivery workflow, including request-chain diagnosis, recording-based visual diagnosis, and authorized real-device test guidance.

The canonical FactGate skills live in [`skills/`](../skills) alongside the 00bot skills. Initialization reads that tree directly and writes the selected skill resources to the consuming project's `.agents/skills/` directory. There is no second template snapshot to keep synchronized.

## Commands

| Command | Purpose |
| --- | --- |
| `00bot gate init [--codex]` | Create a safe starter layout |
| `00bot gate check [--json]` | Validate every configured gate |
| `00bot gate status [--json]` | Show derived lifecycle stages |
| `00bot gate version validate [path]` | Validate version records |
| `00bot gate acceptance validate <path> --version <path>` | Validate evidence coverage |
| `00bot gate repair validate [path]` | Validate Repair Cases |
| `00bot gate repair run <path> --phase <phase> [--allow-dirty]` | Run declared argv checks without a shell and record the result |

Use `-C <directory>` before a command to target another project.

`00bot-factgate` is the standalone FactGate command.

### Repair run records

`repair run` refuses a dirty working tree (FactGate's own run directory excluded) unless `--allow-dirty` is passed. Each run writes `<paths.repairRuns>/<case>/<phase>.json` (default: a `repair-runs` folder next to `paths.repairs`, such as `.factgate/repair-runs`; validated by `schemas/repair-run.schema.json`) with the commit, timestamps, clean-tree flag, exit codes, timeout flags, and SHA-256 digests and byte counts of stdout and stderr. Raw output is never stored. `paths.repairRuns` must not be inside `paths.repairs`.

A case whose stage is `verified` or `closed` must have a passing, clean run record for `reproduction` on the baseline commit and for `targeted` and `regression` on the candidate commit, covering every currently declared check. Missing, failed, dirty, stale, or wrong-commit records are reported as `repair.run-*` diagnostics. `check` reads these records and never executes repair commands. Records are files, so commit them and rely on Git history for tamper evidence.

## JavaScript and TypeScript API

```ts
import { defineConfig, deriveVersionStatus, validateProject } from "00bot-harness/factgate";

const config = defineConfig({
  schemaVersion: 1,
  // typed project configuration
});

const result = validateProject(process.cwd());
```

The package exports `FactGateConfig`, `VersionRecord`, `EvidenceManifest`, `RepairCase`, `Diagnostic`, schema validation, project validation, and status derivation.

## Explore the workflow

[`examples/synthetic-shop`](../examples/synthetic-shop) is a fictional two-repository project with an applied OpenSpec change, complete evidence coverage, a verified Repair Case, and concrete synthetic deployment anchors.

```sh
00bot gate -C examples/synthetic-shop check
```

Read the [architecture](architecture.md), [configuration reference](configuration.md), [Codex skill catalog](codex-skills.md), and [brand guide](brand.md) next.

## Contributing and security

Issues and pull requests are welcome. See [CONTRIBUTING.md](../CONTRIBUTING.md), [SECURITY.md](../SECURITY.md), and [CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md). FactGate is clean-room work; its origin and inspiration are documented in [PROVENANCE.md](../PROVENANCE.md).

## Candidate review workflows

Opt into complete-candidate reviews, non-production Hotfix, bounded automatic-review evidence, and reviewed test integrations. Run `00bot gate review validate` or register records in `check`. The offline validator never authorizes external actions. See [review workflows](review-workflows.md).

### Optional Jev integration

Preview a minimal request with `00bot gate review jev`; explicitly add `--send` to call TypeSafe using an environment-provided key. [Setup, privacy and failure behavior](jev.md). Core checks stay offline.
