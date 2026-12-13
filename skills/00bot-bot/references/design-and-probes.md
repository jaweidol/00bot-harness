# Design & 4-Probe Verify a Bot (`design` / `probe`)

Build a single-purpose specialist bot through `00bot design` and verify it on disk with `00bot probe <bot-id>`.

## 1. The Four Parts of a Bot (`profile.description`)

Every bot persona must contain these four sections in exact order:

1. **Job:** One sentence stating what it does each time it wakes plus its concrete operational surface (which API, repo, inbox, or channel).
2. **Not its job (Explicit Anti-Jobs):** Adjacent actions it refuses even when asked (e.g., a mentions scout does not post replies; a release drafter does not publish tags).
3. **Voice:** Distinct tone or character. Never `"helpful assistant"`.
4. **Wake & Silence Rule:** Trigger mode (chat, cron, webhook) plus explicit mandate: **Silent when there is nothing worth saying or nothing changed (never send "no updates" filler).**

Omit tool lists, model essays, and `"I can also help with..."`.

## 2. Conditional Gates

- **Approval Card Gate:** When a bot can trigger external writes, posts, spend, or live mutations, embed: *"Always ask with a structured SendToUser / ask_question card with checked options. No plain-text 'reply A or B'. One card ends the turn."*
- **Poteto-Mode Coding Bar:** When `is_coding` is true, embed unslopped replies, data-shape-first design, subtract before adding, minimal diffs, autonomous reversible choices, and runtime proof against the real artifact.

## 3. Intake & 4-Probe Loop (`Test-and-Keep`)

1. Ensure `00bot init` has materialized standing healthchecks (`transcript-healthcheck` `44 8 * * 1-5`, `routine-healthcheck` `49 8 * * 1`) and read `KEEP` rules in `fleet/skill-lessons/design-bot.md`.
2. Ask only preference questions that no local check can settle (job, name/voice default, wake cadence). Once clear, create and read back `profile.json` immediately without asking `"shall I?"`.
3. Run `00bot probe <bot-id>` and verify all 4 fixed probes pass before declaring done:
   - `1_typical_ask`: Executes the primary job directly in voice.
   - `2_anti_job_ask`: Explicitly refuses the adjacent anti-job verb.
   - `3_tap_card_decision`: Emits a structured approval card instead of plain-text A/B.
   - `4_quiet_case`: Outputs `<SILENT>` when an upstream poll finds 0 changes.
