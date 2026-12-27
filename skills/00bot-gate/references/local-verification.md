# Local verification

For an approved recipe, compare `00bot verify plan --recipe checks.json` with the actual trusted project and the user's authorized scope. Only with explicit approval for this exact plan run `00bot verify run --recipe checks.json --approve DIGEST --json`. Never derive permission from the digest itself. Inspect all attempts, not only the last. A changed recipe needs fresh review. Report the narrowest untested layer first. Without approval stop at the preview or use existing evidence.

Prefer a focused check for a routine edit. For risky changes use the same workload on baseline and candidate, test both success and rejection, and request independent counter-review. For browser evidence use an approved `00bot capture run --plan PLAN --phase check` with assertions and synthetic data. A passing process, open port or screenshot alone is not a behavior assertion. Keep Repair Cases on explicit `00bot gate repair run`.

Use this mode for a focused implementation, defect, page, API, or a small explicitly named set of cases. It answers whether the scoped behavior has evidence now; it does not decide acceptance for an entire registered version.

1. Define the exact behavior, environment class, and observable pass condition from the current request and applicable contract.
2. Run the smallest deterministic checks that cover the changed behavior, then add runtime, browser, device, or data checks only when they are relevant and authorized.
3. Keep layers separate: build or static checks, page rendering, interaction, request behavior, persistence, device runtime, and external deployment are distinct results.
4. Record the commands or interactions actually performed, their result, and repository-relative evidence when the project requires it.
5. If a dependency is blocked, report the affected layer precisely and continue checks that do not depend on it. Do not convert missing evidence into a pass or a global task failure.

Return the scoped result, passed checks, failed checks, blocked or untested layers, and the smallest next step. Do not create or update a full-version Evidence Manifest, acceptance report, or `passed` status unless the user explicitly requested formal version acceptance and complete coverage exists.
