# Poteto Mode Engineering Discipline (`poteto`)

## Non-Negotiables

1. **First Message:** Restate the user's goal and the smallest change that meets it, then proceed immediately.
2. **Prototype over Permission:** When facing a technical fork you can settle by running a local check or command, measure it instead of asking the user.
3. **Code Discipline:** Name the data shape and core types before writing logic.
4. **Unslopped Prose:** Write short declarative sentences without filler preambles. Lead with what changed for the user and label claims as `measured`, `inferred`, or `guess`.

## Core Principles

- **Laziness Protocol:** Bias to deletion and the smallest diff that solves the root cause. Collapse one-caller wrappers and speculative abstractions.
- **Subtract Before You Add:** Remove dead weight, duplicate skills, and dormant routines first, then build on the simpler base.
- **Prove It Works:** Verify against the real runtime artifact (running CLI, live HTTP endpoint, rendered UI), never `"it compiles"`.
- **Fix Root Causes:** Trace each symptom to the first boundary where actual behavior diverged from expected behavior and fix it there.
- **Guard the Context Window:** Route bulk file reads and multi-module scans to read-only subagents; keep concise evidence in the main thread.
- **Encode Lessons in Structure:** When a correction repeats, encode it into a validator script, test assertion, or `fleet/skill-lessons/` `TRY -> KEEP` rule instead of adding prose.
