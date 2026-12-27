# Scheduled maintenance plan

Plan only. Select one trusted repository, approved check, cadence, cycle limit, time budget, owner and stop condition. Separate static review from running project tests. Do not register a schedule or assume permission to run code, edit the queue, contact a provider or open a PR.

For example, after approval `00bot evolve --workspace . --scan-only --every 15m --cycles 3 --verify 'pnpm test'` runs foreground checks on committed code. This is not a cloud job. `.00bot/STOP` pauses subsequent work. A new checkout needs its own dependencies. `tick` can run queued builders and is not a read-only substitute.

Compare failure signatures with existing local reports and supplied PR summaries. Report new failures, flaky candidates, blockers and changed coverage. Stay quiet for unchanged healthy routine runs. For intermittent cases propose bounded repeated trials in an approved recipe; do not retry until green. Handoff the revision, worktree state, evidence and next check. Any fix, remote handoff, push, PR or merge needs separate authority.
