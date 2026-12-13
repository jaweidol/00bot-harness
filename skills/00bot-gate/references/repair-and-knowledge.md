# Repair Cases, Artifact Intake, Acceptance Handoff & Knowledge Capture

## 1. Reproducible Repair Cases (`repair`)

Use `.factgate/repairs/<case-id>.json` for reproducible code defects where `red -> green -> regression` proof is meaningful:
- Keep all commands as untrusted `argv` string arrays (`shell=False`) and all paths repository-relative.
- Keep configuration, data, dependency, environment, and test-infrastructure failures distinct from code defects.
- Validate first (`00bot gate repair validate`), then execute explicitly via `00bot gate repair run <case> --phase <reproduction|targeted|regression>` on a clean working tree.
- `verified` and `closed` require a failing baseline commit (`reproduction`), a different passing candidate commit (`targeted` + `regression`), and committed digest-only records under `.factgate/repair-runs/`. Never hand-edit run records.

## 2. Evidence Artifact Intake (`artifact`)

Resolve one local or public evidence artifact, verify media type, size, checksum, provenance, and absence of credentials or personal data, then copy into a repository-relative evidence path when authorized. Never upload to external CDNs or private services. Register the relative path in `.factgate/acceptance/<version>/evidence.json` and run `00bot gate check`.

## 3. Acceptance Handoff (`handoff`)

Summarize scope, environment anchors, `passed` / `failed` / `blocked` / `skipped` counts, known limitations, exact branch/commit source anchors, and the report path from the canonical Evidence Manifest without changing case states, altering permissions, or sending external messages. Reuse reachable commits covering the scope rather than creating empty commits.

## 4. Sanitized Knowledge Capture (`knowledge`)

Extract 7 fields into `docs/knowledge/<slug>.md` via `00bot gate capture-knowledge`:
1. Symptom
2. Impact
3. Verified cause
4. Failed approaches worth avoiding
5. Final resolution
6. Repository-relative validation evidence path
7. Reusable rule (promote recurring rules to `00bot lessons` `TRY -> KEEP`)

Scrub credentials, personal data, emails, private hosts, and local user paths before saving.
