# Learn from repeated corrections

Use only authorized, sanitized examples. Identify independent occurrences of the same missed contract, not two copies of one report. Require two occurrences before proposing a recurring rule. A single costly incident calls for immediate review, not automatic promotion. Do not copy conversation text into the repository.

Check existing guidance and its loading path first. Classify each cause: `context` (missing facts), `routing` (missed guidance), `preference` (subjective choice), `objective` (deterministic check), `obsolete` (retire a rule). Give `00bot lessons --suggest-stdin --json` records like `{"corrections":[{"ruleId":"verify-first","evidenceId":"run-1","cause":"objective"}]}`. Mixed causes require clarification.

Return a proposal with the two evidence IDs, trigger, scope, smallest change, counterexample, probe and expiry condition. Ask before recording. Only bot persona rules belong in `00bot lessons`; start at TRY after approval and require a successful probe on another bot before KEEP. Project decisions and regression tests stay project-specific. Never edit instructions, promote a rule or create a task automatically.
