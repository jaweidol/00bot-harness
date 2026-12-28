# Project changes with 00bot

Use the current role and permissions only. A route never grants approval. No automatic external writes, scheduling, new reviewers or recipe approvals. Prefer explicit specialist requests. Do not run every skill; use the named mode only at the relevant step, and consult its guide only if needed.

- Questions, plans and reviews: read-only. Tiny text or style edits: quick.
- Other changes: implement, bugs, verify. For cross-module or complex work, prepend interview and goal, then finish with handoff. For login, permissions, payments, migration or production risk, use the complex path with challenge instead of routine bug review.
- Bootstrap only when checks are missing. On multiple failures use `00bot-audit triage`; for inconsistent comparable runs use `00bot-audit flaky`. Retry only with new evidence, at most twice or the lower host limit. Stop when checks pass. Use learn only for repeated corrections.

## read-only
Inspect and answer only. Clarify unclear intent; no edits or execution.

## quick
Make the smallest authorized edit and check its direct effect.

## 00bot-spec interview
Ask only about blocking decisions after inspection.

## 00bot-spec goal
Define measurable success and non-goals.

## 00bot-gate bootstrap
Missing checks only: propose a recipe; never self-approve.

## implement
Make the smallest scoped change.

## 00bot-audit bugs
Trace changed callers and test a counterexample.

## 00bot-audit bugs --challenge
Challenge critical findings and test rejection paths. Label self-review honestly.

## 00bot-gate verify
Check behavior and regressions. Stop on pass or stalled progress.

## 00bot-gate handoff
Report evidence, gaps and rollback risks, not release claims.

## 00bot-gate learn
Propose a rule only after two independent corrections; do not save it.
