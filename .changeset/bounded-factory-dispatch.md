---
"00bot-harness": minor
---

Add offline `00bot auto --goal` previews and opt-in Factory dispatch with explicit checks, usage limits and conservative parallel file ownership. Stop before starting another Factory call at the exact reported token limit.

No migration is required for existing commands. Update the CLI and `00bot-bot` skill together to use automatic dispatch. The new `--execute` mode requires an approved runner, verification command and usage cap.
