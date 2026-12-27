---
name: 00bot-bot
description: >-
  Design, verify, monitor, and host single-purpose bots with the 00bot harness:
  4-Part Bot Rubric intake, CreateAgent + 4-probe Test-and-Keep verification,
  Monday routine-healthcheck (token & wake waste), weekday transcript-healthcheck
  (friction clustering), scheduled maintenance planning (定期维护), local Make-Bot-UI signed webhook dashboard, and
  poteto-mode engineering discipline. Use when designing or auditing bots,
  checking routine or transcript health, configuring the local webhook UI, or
  applying poteto-mode discipline (当用户创建、评估、巡检单职责 Bot、优化定时唤醒 Token 浪费、扫描对话摩擦或配置本地 Webhook 面板时触发).
---

# 00bot Fleet & Meta-Bot Suite (`00bot-bot`)

Use `<skill-dir>` as the base directory and load only the reference matching the current request (1-hop progressive disclosure):

| Subcommand | Intent / Scope | Reference (`<skill-dir>`) |
| :--- | :--- | :--- |
| `maintain` | Plan bounded, scan-only recurring project checks; no installation or remote writes | [references/maintenance.md](references/maintenance.md) |
| `design` / `probe` | Design or refactor a single-purpose bot with the 4-Part Bot Rubric and run the 4-probe Test-and-Keep loop (`00bot design`, `00bot probe`) | [references/design-and-probes.md](references/design-and-probes.md) |
| `healthcheck` | Run `routine-healthcheck` (`00bot routine-check`) or `transcript-healthcheck` (`00bot transcript-check`) to cut token waste and cluster repeated friction | [references/fleet-healthchecks.md](references/fleet-healthchecks.md) |
| `ui` | Host or configure the local `web_ui.py` dashboard, `secret-request` sender-key isolation, and untrusted `<webhook_event>` wake relay | [references/make-bot-ui.md](references/make-bot-ui.md) |
| `poteto` | Apply Lauren Tan (`@poteto`)'s unslopped prose, Laziness Protocol, minimal diffs, and verified runtime proof discipline | [references/poteto-mode.md](references/poteto-mode.md) |

## Non-Negotiable Fleet Invariants

1. **Single Job + Explicit Anti-Jobs:** Every bot states one job on wake and explicit adjacent verbs it refuses even when asked. Never build multi-job `"helpful assistant"` bots.
2. **Silence on Empty Runs:** Scheduled or webhook wakes with zero actionable changes output `<SILENT>` and send zero filler messages.
3. **Structured Approval Cards Only:** Before any external write, post, spend, or live mutation, ask via a structured `SendToUser` / `ask_question` card with checked options. Never ask plain-text `"reply A or B"`.
4. **Report Before Mutating Fleet:** Healthchecks report ranked findings first and never create bots or edit another bot's routine until the user selects from the report.
