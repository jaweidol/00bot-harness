---
name: 00bot-gate
description: >-
  FactGate evidence-driven delivery, acceptance, red-green-regression repair,
  scoped runtime verification recipes, recurring correction review and risk handoffs
  (自验证配方、运行态验证、重复纠正、风险交接),
  release closure, artifact intake, knowledge capture, and pre-delivery test/route
  planning suite. Use when validating Document → Requirement → Case → Evidence
  coverage, preparing acceptance handoffs, running shell=False Repair Cases
  (00bot gate repair), closing production releases from deployment anchors,
  registering evidence artifacts, capturing sanitized repository knowledge notes,
  or planning deterministic non-production fixtures/notifications/route/import
  checks (当用户执行 FactGate 验收证据校验、红绿回归 Repair Case、生产发布门禁、证据制品登记、修复经验沉淀或非生产夹具/通知/路由计划时触发).
---

# 00bot FactGate Delivery & Repair Suite (`00bot-gate`)

`00bot gate` (`src/`) is the sole authority for FactGate lifecycle derivation (`planned -> specified -> implemented -> verified -> released`). Load only the reference required for the current gate action:

| Subcommand | Gate / Workflow | Reference (`<skill-dir>`) |
| :--- | :--- | :--- |
| `bootstrap` | Draft a project-specific start and verification recipe without running or installing anything | [references/verification-bootstrap.md](references/verification-bootstrap.md) |
| `learn` | Turn repeated corrections into proposed, testable rules; no automatic edits or promotion | [references/learn.md](references/learn.md) |
| `verify` | Focused verification of a single page, API, or defect **without** creating or updating a full-version Evidence Manifest | [references/local-verification.md](references/local-verification.md) |
| `acceptance` | Full acceptance of one registered version (`Document -> Requirement -> Case -> Evidence`) and `00bot gate acceptance validate` | [references/execution-checklist.md](references/execution-checklist.md) + [references/evidence-and-conclusions.md](references/evidence-and-conclusions.md) |
| `handoff` | Risk-first engineering handoff or acceptance report preserving existing case states; never send externally | [assets/report-template.md](assets/report-template.md) + [references/evidence-and-conclusions.md](references/evidence-and-conclusions.md) |
| `repair` | Reproducible `red -> green -> regression` Repair Cases (`.factgate/repairs/`) executed via `00bot gate repair run` (`shell=False` argv arrays) | [references/repair-and-knowledge.md](references/repair-and-knowledge.md) |
| `release` | Production release closure from per-repo deployment anchors + candidate review gates (`00bot gate review`) | [references/candidate-review.md](references/candidate-review.md) |
| `knowledge` / `artifact` | Sanitized 7-part repository knowledge capture (`docs/knowledge/` + `00bot lessons`) and local/public evidence artifact intake | [references/repair-and-knowledge.md](references/repair-and-knowledge.md) |
| `plan` | Non-production test fixtures, notification transition matrices, changed route registration plans, and hierarchical import previews | [references/delivery-plans.md](references/delivery-plans.md) + [references/scenario-matrix.md](references/scenario-matrix.md) |

## Core Gate Rules

1. **Focused vs Formal Acceptance:** Do not start or update formal version acceptance merely because `"test"` was mentioned; use `verify` (`references/local-verification.md`) for scoped checks and `acceptance` only for full acceptance of one registered version.
2. **Independent Blocker Isolation:** A blocked device, account, environment, or dependency stops only the cases that require it; **continue deterministic and otherwise independent checks** within the authorized scope, and never promote partial coverage to `passed`.
3. **Acceptance != Release:** Treat acceptance and production release as separate gates. `released` requires verified acceptance plus concrete deployment and release anchors per required repository.
4. **Zero Duplicate Code Audits:** Deep read-only SQL/index/lifecycle audits, security boundary reviews, and test-suite deduplication belong to `00bot-audit` (`db`, `security`, `test`); `00bot-gate` owns the FactGate JSON contracts, evidence manifests, and execution records.
