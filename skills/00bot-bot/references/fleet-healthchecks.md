# Fleet Routine & Transcript Healthchecks (`healthcheck`)

Both standing healthchecks are strictly **read-only until the user picks fixes** from the report. On scheduled runs with 0 qualifying findings (`silent: true`), emit `<SILENT>` and nothing else.

## 1. Routine Healthcheck (`00bot routine-check` · Mondays 8:49)

Audit `fleet/agents/*/automations/*/automation.json` across five waste flags and sort worst-first by **Estimated Wakes Saved / Week**:

1. **Too often:** Cron denser than hourly (e.g., every 10–15 minutes = 96–144 wakes/day). Propose weekday working-hours hourly (`0 9-17 * * 1-5`) or an event/webhook trigger.
2. **Talks when it has nothing:** Missing an explicit silence rule on empty runs or sending `"no changes today"` filler.
3. **Heavy host:** Frequent routine attached to a bot with `chat_history_turns >= 50`, dragging large context history on every wake. Propose moving it to a fresh specialist bot.
4. **Dead weight:** Paused for `>= 14` days, past its end date, or duplicating another routine prompt.
5. **Never acted on:** No user reply or action on its output in `>= 14` days.

## 2. Transcript Healthcheck (`00bot transcript-check` · Weekdays 8:44)

Scan `fleet/transcripts/*.jsonl` (skipping `sand-subagent-*`, ordered by `mtime`) for user friction signals:
- Direct corrections (`"no"`, `"stop"`, `"wrong"`, `"undo"`, `"not what I asked"`)
- Repeated instructions (`"I said"`, `"for the second time"`, `"again"`)
- Autonomy failures (`"why did you ask"`, `"just do it"`, `"you could have checked"`)
- Boundary violations (`"that's not your job"`, `"don't post"`, `"don't send"`)
- Verbosity / slop (`"too verbose"`, `"cut the fluff"`, `"unslop"`)

**Proposal threshold:** Propose a `skill`, `bot`, or `routine` **only** when a failure cluster occurs `>= 2` times or a single incident had `high_cost: true`. Put isolated low-cost annoyances in `one_off_notes`.
