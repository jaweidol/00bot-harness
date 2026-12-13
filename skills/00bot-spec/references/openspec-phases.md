# FactGate Version & OpenSpec Phase Contracts

## 1. Version Registration (`version`)

Read `factgate.config.json` before creating or updating `.factgate/versions/<version>.json`. Register:
- The full semantic version identifier;
- Exactly one primary requirement document (`primary: true`) plus every supporting document;
- All affected `repositoryId` entries;
- The linked OpenSpec `changeId` and repository-relative `path`.

Record only facts that already exist on disk or in Git history. Run `00bot gate version validate` and `00bot gate check` after editing.

## 2. Explore (`explore` · Read-Only)

Investigate current behavior, constraints, affected repositories, and plausible options. Reading code and existing artifacts is allowed; code implementation is out of scope. End with confirmed facts, unresolved questions, risks, and a recommendation. Do not advance the FactGate version or fabricate source evidence.

## 3. Propose (`propose`)

Resolve one `changeId` and one target version:
1. Write `openspec/changes/<change-id>/proposal.md` covering problem statement, scope, explicit non-goals, affected contracts, risks, and acceptance criteria.
2. Add `design.md` only when architectural trade-offs or cross-repository boundaries require explanation.
3. Write ordered, verifiable tasks in `openspec/changes/<change-id>/tasks.md`; never mark tasks complete in advance.
4. Link the change in `.factgate/versions/<version>.json` (`status: "ready"` once both `proposal.md` and `tasks.md` exist), keeping source and acceptance facts empty until produced.

## 4. Apply (`apply`)

Read `proposal.md`, optional `design.md`, `tasks.md`, `AGENTS.md`, and the linked FactGate version before editing:
1. Implement the smallest coherent unfinished task set while preserving unrelated user changes.
2. Run proportionate verification for the touched modules.
3. Check off a task in `tasks.md` only after its implementation and local verification pass.
4. Record exact `repositoryId`, `branch`, and `commit` source facts only when those revisions exist. Stop on contract conflicts, missing authorization, or unverifiable cross-repository dependencies.

## 5. Archive (`archive`)

1. Confirm every required task in `tasks.md` is checked and all referenced artifacts exist.
2. Compare implemented behavior against `proposal.md` and document any deliberate divergence.
3. Validate the linked FactGate version (`00bot gate check`) before moving the change into the repository's archive directory.
4. Keep unresolved risks visible rather than silently archiving incomplete items. Archiving closes the specification workflow; formal acceptance and production release remain separate gates in `00bot-gate`.
