# Provider-Neutral Delivery Plans (`plan` · Read-Only Planning Contracts)

All four planning modes below are **strictly non-mutating** (zero production targets, zero gateway mutations, zero outbound messages, zero external imports without separate project-owned adapters and explicit authorization). For deep codebase SQL/security/test audits, use `00bot-audit` (`db`, `security`, `test`) instead.

## 1. Non-Production Test Fixture Plan (`fixture`)
Define target non-production environment, synthetic identifiers, initial state, allowed transitions, idempotency key, expected side effects, cleanup/expiry, and verification query before execution. Refuse production targets and real customer data. Pair multi-state transitions with `scenario-matrix.md`.

## 2. Notification State-Transition Matrix (`notification`)
Derive scenarios from the state machine and recipient rules: triggering transition, eligible recipient class, deduplication key, template variables, suppressed cases, expected delivery record, and observable evidence. Separate fixture setup, event firing, platform delivery, and user receipt using synthetic recipients only.

## 3. Changed Route Registration Plan (`route`)
Compare task diff against base commit to list newly added or materially changed externally reachable runtime routes (excluding declarations, tests, docs, SQL, and deleted files). Record normalized path, owning repository, authentication class, target environments, and post-registration verification evidence without mutating live gateways.

## 4. Hierarchical Admin Import Preview (`admin-import`)
Normalize tree input and distinguish initial full import from incremental update. Validate stable identifiers, unique codes/routes, parent references, ordering, leaf permissions, and empty grouping-node routes from synthetic or redacted data before any authorized write.

## 5. Read-Only Evidence Data Query Review (`data-evidence`)
Confirm authoritative source, environment, join keys, units, enum meanings, and time zone before running bounded read-only evidence queries. Reconcile aggregates with source counts, label delayed/missing data, and store only redacted or synthetic evidence in the repository.
