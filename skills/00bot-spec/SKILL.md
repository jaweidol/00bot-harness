---
name: 00bot-spec
description: >-
  Register planned software versions in FactGate and coordinate OpenSpec changes
  across explore, propose, apply, and archive without overstating delivery progress.
  Interview for unresolved decisions or frame a measurable goal (需求采访、需求盲区、量化目标).
  Use when registering a version in factgate.config.json / .factgate/versions/,
  exploring a potential software change read-only, drafting an OpenSpec proposal
  and task list, applying OpenSpec tasks with honest source facts, or archiving
  a completed specification workflow (当用户进行 FactGate 版本立项登记或推进 OpenSpec explore/propose/apply/archive 规格流程时触发).
---

# 00bot Version & OpenSpec Workflow (`00bot-spec`)

Coordinate FactGate version registration and OpenSpec change lifecycle while keeping specification intent strictly separate from source commits, formal acceptance, and production release.

For `interview` and `goal` load only the linked guide. For the other phases read [references/openspec-phases.md](references/openspec-phases.md):

| Subcommand / Mode | Allowed Writes | Gate Rule |
| :--- | :--- | :--- |
| `interview` | Read-only | [Decision gaps](references/interview.md): inspect first and ask one consequential question at a time. |
| `goal` | Read-only | [Measurable outcomes](references/goal.md): draft a testable contract, not an implementation or approval. |
| `version` | `.factgate/versions/<version>.json` | Register semantic version, primary & supporting documents, repositories, and linked OpenSpec change; validate with `00bot gate version validate`. |
| `explore` | Read-only (capture notes only if requested) | Investigate constraints, affected repositories, and options without implementing code or advancing FactGate stages. |
| `propose` | `openspec/changes/<change-id>/proposal.md`, `tasks.md` (+ optional `design.md`) | State problem, scope, non-goals, affected contracts, risks, and ordered verifiable tasks. Set OpenSpec status to `ready` only when both exist. |
| `apply` | Scoped code & checked items in `tasks.md` | Implement the smallest coherent unfinished task set, run risk-matched checks, and record exact branch/commit source facts only when they actually exist. Set OpenSpec status to `applied` only when no unchecked tasks remain. |
| `archive` | Move completed change to repository archive path | Confirm all tasks are checked, record any deliberate divergence from the proposal, and run `00bot gate check` before archiving. |

## Core Truth Boundaries

- OpenSpec describes intent and task progress; it never substitutes for source commits, formal acceptance (`00bot-gate`), or production deployment anchors.
- Never invent branches, commits, reports, URLs, timestamps, or release status; missing facts stay empty or `pending`.
