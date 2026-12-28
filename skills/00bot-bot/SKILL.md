---
name: 00bot-bot
description: >-
  Coordinate project changes and bounded Factory delegation when the user asks to use 00bot
  (使用 00bot 开发功能、修复问题、自动编排、多 Agent 协作)
  or invokes 00bot-bot auto. Prefer explicitly named specialist skills. Also design and probe
  single-purpose bots, audit routine and transcript health, plan maintenance, configure the
  local webhook UI or apply poteto-mode (巡检单职责 Bot、定期维护、定时唤醒浪费、对话摩擦).
---

# 00bot project work and fleet

## `auto` — project requests, not fleet setup

Default for “使用 00bot 开发一个登录功能”. Honor explicit modes, current role and permissions. Questions, reviews and plans stay read-only. No automatic external actions or approvals.

- Tiny text/style fix: edit and check the direct effect. Stop.
- Ordinary change: implement, trace affected callers and a counterexample (`00bot-audit bugs`), verify behavior and regressions (`00bot-gate verify`), report gaps. Stop on success or stalled progress.
- Multi-module, frontend plus API, login, permissions, money, migrations or production risk: follow [auto](references/auto.md) before editing. Preview `00bot auto --goal … --json` once; only launch Factory within explicit delegation and budget limits. Workers never delegate.
- Missing checks or recurring failures: consult the same guide. Load specialist detail only where needed.

## Fleet modes — read only the matching guide

| Mode | Scope | Guide |
| :--- | :--- | :--- |
| `maintain` | Plan bounded recurring scans; never install or write remotely | [Maintenance](references/maintenance.md) |
| `design` / `probe` | 4-Part Bot Rubric and 4-probe Test-and-Keep | [Design](references/design-and-probes.md) |
| `healthcheck` | `00bot routine-check` or `00bot transcript-check` | [Health](references/fleet-healthchecks.md) |
| `ui` | Signed local dashboard, sender keys and untrusted webhook events | [UI](references/make-bot-ui.md) |
| `poteto` | Minimal diffs, plain prose and runtime proof | [Poteto](references/poteto-mode.md) |

## Fleet invariants

One job per bot; state and refuse adjacent anti-jobs. Empty scheduled/webhook wakes output only `<SILENT>`. Healthchecks rank findings before any user-selected fleet edits. Require a structured `SendToUser` / `ask_question` card with checked options before external writes, posts, spending or live mutations; never ask for a plain-text vote.
