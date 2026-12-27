# Measurable goal contract

Draft only. Bind one user-visible outcome to a workload, baseline revision, environment, unit, threshold, number of trials, invariants, forbidden changes and evidence per check. Keep unknown baselines pending. Name the regression check that can disprove success independently of performance.

Example: export the same 20k synthetic rows in at most 100 ms with byte-identical output. For whole-command latency use `maxDurationMs`, `repeat` and the approved baseline `stdoutSha256` in a verification recipe. If the target excludes startup, use an in-process benchmark that fails on the threshold instead. Require deterministic output and a separate regression check; never change the input or expected hash to fit a candidate.

State the allowed budget and stop on repeated identical failure with no source change, missing authority or blocked prerequisites. Preserve every failed trial. Provide the proposed checks and one counterexample, not an invented result. Only after approval may the caller pass the reviewed verifier as a Factory check.
