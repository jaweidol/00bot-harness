# 00bot-harness architecture and deep analysis

[简体中文](architecture.zh-CN.md) | [Documentation index](README.md)

This document describes the current `00bot-harness 1.0.0` structure. The project combines a Python bot control plane and a TypeScript delivery evidence plane in one repository, package, command surface, skill source, and verification workflow.

## 1. Architecture summary

The system is organized around five constraints.

1. Users work through one command surface. `00bot` is the primary entry point and FactGate lives under `00bot gate ...`.
2. Python owns bot design, four-probe verification, fleet healthchecks, MCP, Autopilot, Factory, the web UI, and platform exporters.
3. TypeScript owns delivery fact validation, including schemas, version records, acceptance evidence, Repair Cases, candidate reviews, and lifecycle derivation.
4. Python does not duplicate delivery rules. `factgate_bridge.py` invokes the built `dist/cli.js` so MCP, autopilot, and Python command surfaces receive the same result.
5. Delivery stages come from repository facts. Documents, sources, acceptance, production deployment, and release anchors prove separate stages.

## 2. System context

```mermaid
flowchart LR
  Human["Human operator"]
  Host["Agent host<br/>Codex, Claude, Cursor, Antigravity"]
  Bot["00bot-harness"]
  Repo["Git repository and project files"]
  SCM["GitHub / CI / release systems"]
  Deploy["Test, staging, and production systems"]
  LLM["Optional model services<br/>OpenAI, Anthropic, Gemini, xAI, Ollama"]
  Review["Optional Jev review service"]

  Human -->|"CLI, web UI"| Bot
  Host -->|"MCP JSON-RPC"| Bot
  Bot -->|"reads and writes local project state"| Repo
  Bot -->|"reads recorded source, CI, and release facts"| SCM
  Bot -->|"records deployment and release anchors"| Deploy
  Bot -->|"explicit calls only"| LLM
  Bot -->|"after explicit --send"| Review
```

The harness manages delivery facts. External systems create source, CI, deployment, and release facts. FactGate validates the references and constraints around those facts without replacing external authentication, execution, or authorization.

## 3. Containers and components

```mermaid
flowchart TB
  subgraph UserSurface["User surface"]
    C1["00bot"]
    C2["00bot-autopilot"]
    C3["00bot-mcp"]
    C4["00bot-factgate<br/>standalone entry"]
  end

  subgraph ControlPlane["00bot control plane · Python"]
    H["harness.py<br/>bot lifecycle"]
    A["autopilot.py<br/>closed-loop execution"]
    F["factory.py<br/>parallel tasks and review"]
    M["mcp_server.py<br/>MCP tool server"]
    W["web_ui.py<br/>dashboard and webhook"]
    L["llm_runner.py<br/>model runtime adapters"]
    SR["skill_router.py<br/>routing and bounded loading"]
  end

  subgraph DeliveryPlane["FactGate evidence plane · TypeScript"]
    CLI["dist/cli.js<br/>command entry"]
    REG["validate.ts<br/>config and project validation"]
    STA["status.ts<br/>stage derivation"]
    REP["repair.ts<br/>red-green-regression execution"]
    REV["review.ts<br/>candidate review"]
    JEV["adapters/jev.ts<br/>optional external review"]
    SCH["schemas.ts<br/>JSON Schema compiler"]
  end

  BR["factgate_bridge.py<br/>narrow Python-to-CLI bridge"]
  FACTS[("Repository facts<br/>config, versions, evidence, repairs, reviews")]
  FLEET[("Bot state<br/>fleet, lessons, transcripts")]
  SKILLS["skills/<br/>sole canonical skill source"]
  TEMPLATES["templates/default/<br/>non-skill starter files"]

  C1 --> H
  C1 -->|"gate namespace"| CLI
  H -->|"factory / tick --factory"| F
  F -->|"verification"| A
  C2 --> A
  C3 --> M
  C4 --> CLI
  H --> FLEET
  H --> L
  H --> SR
  F --> SR
  M --> SR
  SR --> SKILLS
  W --> H
  A --> H
  A --> BR
  M --> H
  M --> BR
  H --> BR
  BR --> CLI
  CLI --> REG
  REG --> SCH
  REG --> STA
  CLI --> REP
  CLI --> REV
  REV --> JEV
  REG --> FACTS
  STA --> FACTS
  REP --> FACTS
  REV --> FACTS
  H --> SKILLS
  CLI --> SKILLS
  CLI --> TEMPLATES
```

## 4. Command routing

```mermaid
flowchart LR
  argv["process.argv"] --> Router["bin/00bot.js"]
  Router -->|"zero arguments, --help, --version"| Local["local help and version"]
  Router -->|"gate ... (or factgate)"| TS["node dist/cli.js"]
  Router -->|"other bot commands"| PY["python3 runtime/harness.py"]

  Auto["bin/00bot-autopilot.js"] --> Autopilot["python3 runtime/autopilot.py"]
  MCPBin["bin/00bot-mcp.js"] --> MCP["python3 runtime/mcp_server.py"]
  Alias["00bot-factgate"] --> TS
```

The primary dispatcher has a small stable responsibility. Bot commands continue to use Python
argument parsing. FactGate commands use the Commander-based TypeScript CLI; `gate` and `factgate`
route to the same CLI. Long-running MCP and autopilot surfaces retain dedicated wrappers.

### Command responsibilities

| Entry | Runtime | Purpose |
| --- | --- | --- |
| `00bot design` | Python | Compile and verify the four-part bot contract |
| `00bot probe` | Python | Run four behavioral probes with read-back |
| `00bot routine-check` | Python | Audit wake frequency and token waste |
| `00bot transcript-check` | Python | Cluster repeated friction and propose fixes |
| `00bot export` | Python | Generate eight platform targets |
| `00bot gate check` | TypeScript | Validate a project and derive version stages |
| `00bot gate repair run` | TypeScript | Explicitly execute Repair Case argv checks |
| `00bot autopilot` / `00bot-autopilot` | Python | Run bounded build-and-verify rounds in an isolated worktree |
| `00bot factory` | Python | Plan a task graph, integrate parallel work and review the verified candidate |
| `00bot tick` | Python | Run due routines and select at most one work item per cycle |
| `00bot schedule print` | Python | Render a cron, launchd or GitHub Actions template |
| `00bot-mcp` | Python | Expose tools over stdio JSON-RPC |
| `00bot-factgate` | TypeScript | Standalone FactGate entry |

## 5. 00bot control plane

### 5.1 Bot lifecycle

```mermaid
flowchart LR
  Intake["short intake"] --> Lessons["load KEEP lessons"]
  Lessons --> Compile["compile four-part persona"]
  Compile --> Profile["write profile.json"]
  Profile --> Readback["disk read-back"]
  Readback --> Lint["rubric lint"]
  Lint --> Probes["four probes"]
  Probes --> Keep["Test-and-Keep"]
  Keep --> Export["export eight platform targets"]
  Keep --> Routine["register wake and healthcheck routines"]
```

The four-part description always contains Job, Not its job, Voice, and Wake & Silence. The four probes cover a typical request, an anti-job request, an approval card, and a quiet run.

### 5.2 Fleet state

| Data | Location | Nature |
| --- | --- | --- |
| Bot profile | `fleet/agents/<bot>/profile.json` | Local runtime state |
| Routine | `fleet/agents/<bot>/automations/` | Wake schedule |
| Transcript | `fleet/transcripts/` | Friction-analysis input |
| Lessons | `fleet/skill-lessons/` | TRY-to-KEEP ledger |
| Connector secret | `fleet/.secrets/` | Ignored local secret state |
| Export | `exports/<bot>/` | Regenerable platform output |

The table is relative to `ZEROBOT_DATA_DIR`, which defaults to the installation root. The CLI, MCP server and web UI read the same fleet paths. Profiles, lessons, transcripts and connector settings are user data. Python tests use temporary data directories. Autopilot keeps project locks and run records under `ZEROBOT_HOME`. See the [configuration reference](configuration.md).

### 5.3 Autopilot

```mermaid
sequenceDiagram
  actor U as User
  participant A as autopilot.py
  participant S as ZEROBOT_HOME state
  participant G as Git (run worktree)
  participant R as claude / codex
  participant V as Verification argv

  U->>A: goal, workspace, --verify steps
  A->>S: take project lock, check stop file
  A->>G: worktree on 00bot/<run-id> from base commit
  loop Each round, within rounds, minutes, and budget
    A->>R: brief in the invocation, cwd = worktree
    A->>V: run every step without a shell
    V-->>A: exit code, timeout flag, output digests
    A->>S: write run.json and sanitized tail
  end
  alt converged with edits
    A->>G: commit on the run branch, keep it for review
  else checks only or no edits
    A->>G: discard the temporary checkout and branch
  else failed, stopped, or limit
    A->>G: remove worktree and branch (unless --keep-failed)
  end
  A-->>U: outcome, branch, record path under $ZEROBOT_HOME
```

Each run starts from a resolved commit, by default the project's current `HEAD`. Uncommitted files and earlier unmerged candidates are outside that snapshot. The runner receives the brief through its invocation. Only `claude` and `codex` build candidates. `verify-only` runs the checks once.

The runner and verification subprocesses share the `--max-minutes` deadline. Each gets the smaller of its timeout and the remaining time. A candidate requires a successful builder and every verification step to pass within the limits. Before verification, 00bot stages the candidate in the isolated worktree. A check that modifies the candidate files or index fails the run. Untracked output from checks is excluded from the candidate commit.

Verification runs argv arrays with `shell=False`. Each step records exit status, timing, byte counts and SHA-256 digests. A sanitized failure excerpt in local state informs the next round. A retry with identical candidate files and failures ends the run early.

Stable instructions, KEEP lessons and checks precede round-specific feedback. The runners can resume a reported session within a run. Autopilot records model usage per builder round, while live probes record each request. Aggregates report coverage so missing counters stay visible. See the [configuration and usage fields](configuration.md).

### 5.4 Continuous operation

An external scheduler calls `00bot tick` once per window. `--every` repeats cycles serially in the foreground. `tick`, `autopilot` and `factory` share an OS-held project lock. A stop file, a competing lock holder or an idle cycle causes a silent return. A cycle with results emits one JSON line.

1. Read enabled five-field cron routines in fleet `automation.json` files. Run `transcript-healthcheck` and `routine-healthcheck` for the latest due local window. Persist `lastRunAt` in `routines.json` even for silent checks. Report unsupported routines once per project.
2. Select at most one enabled `.00bot/queue/<id>.json` by descending priority, then ascending ID. Explicit `--repair-run` also allows an eligible Repair Case after the queue. FactGate executes its targeted and regression checks through `gate repair run` and records passing clean candidate checks on the review branch.
3. Persist attempts in `items.json` under `$ZEROBOT_HOME/projects/<key>/`. Skip `done` items and those `blocked` by three consecutive failed runs until their content digest changes. A `verify-only` tick skips the item state update.

Repeated failure signatures can produce a reusable lesson. Rule matching normalizes case and whitespace, then compares the full rule. Another observation on the same bot increments its count. A win on a second bot can promote `TRY` to `KEEP`. See the [continuous Autopilot requirements](requirements/v1.1.0.md).

### 5.5 Software factory

`00bot factory` takes a goal directly. `00bot tick --factory` takes the goal and checks from one eligible queue item and records the whole run as one attempt.

1. **Plan.** A read-only audit summarizes the tracked technology stack, directories, test files and a sample of TODO/FIXME markers. The planner proposes requirements, architecture and 1–12 tasks. The host validates task IDs and dependencies, rejects cycles and returns the plan immediately for `--plan-only`.
2. **Build.** Each ready task in a batch gets a detached worktree at the same commit. The host integrates the batch in plan order and advances the local `00bot/<run-id>` branch only after the whole batch merges. Dependent tasks start from the integrated commit.
3. **Verify and review.** The host runs the user-supplied or detected checks as argv. If they pass, a new read-only session reviews the integrated diff and check results against the goal. The reviewer receives a bounded diff excerpt and can inspect the worktree.
4. **Replan or finish.** Conflicts, failed checks or review findings inform the next iteration within the shared limits. Successful changes yield one local branch for human review. FactGate derives acceptance and release separately from recorded evidence.

### 5.6 Automatic Skill routing and context budgets

`runtime/skill_router.py` builds a lightweight catalog from `skills/skill-routes.json`. A high-confidence intent selects at most one primary Skill and loads its entry excerpt plus references declared by that route. A low-confidence task returns `none` and injects no Skill body. Independent Skill intents inside the ambiguity margin return `clarify` instead of silently choosing one workflow. Implementation, edit, repair and refactor requests require an explicit Skill by default, with narrow route-level exceptions, so domain nouns cannot trigger an unintended workflow.

Factory routes once per Run. Planning, every parallel Builder and the Reviewer reuse the same capsule. The default capsule is capped at 3,200 characters, and retries keep the same stable prefix so Prompt Cache identity does not drift when candidate text changes. Live bot turns use a 2,400-character default, placing the request-specific capsule in the current user message while the system prompt stays stable. Catalog scans are cached by file modification time and size and automatically rebuild after a source change. Platform routes select references from task signals, record unused declarations in `omittedReferences`, and calculate savings against all declared bodies. Run records retain the routing decision, matched terms, loaded and saved character counts, source hashes and prefix hash. `chars_div_4` is explicitly marked as an estimate. Provider-reported input, cache-read, cache-write and output counters remain the only measured evidence for billing and cache hit rates.

The router rejects absolute paths, `..` escapes and cross-Skill references, and accepts only declared one-hop resources. The CLI exposes `skills catalog`, `skills route` and `skills context`. MCP exposes `00bot_skill_route` and `00bot_skill_context`. Factory can disable automatic injection with `--no-route-skills`.

## 6. FactGate evidence plane

### 6.1 Validation components

```mermaid
flowchart TB
  Check["validateProject()"]
  Config["validateConfig()"]
  Schema["validateSchema()"]
  Version["validateVersion()"]
  Evidence["validateEvidence()"]
  Status["deriveVersionStatus()"]
  Repair["validateRepairCase()"]
  Review["validateReview()"]
  Result["ProjectValidation"]

  Check --> Config
  Config --> Schema
  Check --> Version
  Version --> Schema
  Version --> Evidence
  Evidence --> Schema
  Evidence --> Status
  Status --> Result
  Check --> Repair
  Check --> Review
  Repair --> Result
  Review --> Result
```

Validation has three layers.

1. JSON Schema checks fields, enums, formats, required properties, additional properties, and string patterns.
2. Semantic validation checks cross-file references, duplicate IDs, path existence, document coverage, stage prerequisites, and evidence completeness.
3. The CLI owns command arguments, file boundaries, exit codes, JSON output, and explicit execution commands.

### 6.2 Lifecycle gate

```mermaid
stateDiagram-v2
  [*] --> planned
  planned --> specified: documents, primary document, and OpenSpec are ready
  planned --> planned: any specification fact is missing
  specified --> implemented: every required repository has submitted or merged source
  specified --> planned: specification becomes invalid
  implemented --> verified: manifest is complete and every case passes
  implemented --> specified: source facts become invalid
  verified --> released: production deployment, release anchor, and time exist
  verified --> implemented: acceptance evidence becomes invalid
  released --> verified: production or acceptance facts become invalid
```

FactGate uses the same release conditions for diagnostics and the derived stage. Each required repository needs a successful production deployment with a concrete anchor. The release needs its own concrete anchor and timestamp. Whitespace and case-insensitive `pending` are invalid anchors. The diagram assumes `requireAcceptanceBeforeRelease` is enabled. When disabled, acceptance can remain pending.

### 6.3 Release sequence

```mermaid
sequenceDiagram
  actor U as User
  participant B as 00bot
  participant R as Repository facts
  participant D as FactGate
  participant S as Source, CI, deployment, and release systems

  U->>B: request implementation or release
  B->>R: register requirements, OpenSpec, source, and acceptance files
  B->>S: perform authorized external actions
  S-->>R: return deployment and release anchors
  B->>D: 00bot gate check
  D->>R: read config, versions, evidence, repairs, and reviews
  D-->>B: diagnostics and derived stage
  B-->>U: report the highest evidence-backed stage
```

FactGate does not deploy and does not query every external system to guess facts. The user or integration layer records real commits, deployment results, and release anchors.

## 7. Data model

```mermaid
erDiagram
  CONFIG ||--o{ VERSION_RECORD : maps
  CONFIG ||--o{ REPOSITORY : declares
  CONFIG ||--o{ ENVIRONMENT : declares
  VERSION_RECORD ||--|| EVIDENCE_MANIFEST : references
  VERSION_RECORD ||--o{ SOURCE_FACT : contains
  VERSION_RECORD ||--o{ DEPLOYMENT_FACT : contains
  VERSION_RECORD ||--|| RELEASE_FACT : contains
  EVIDENCE_MANIFEST ||--o{ DOCUMENT_COVERAGE : contains
  EVIDENCE_MANIFEST ||--o{ REQUIREMENT : contains
  EVIDENCE_MANIFEST ||--o{ TEST_CASE : contains
  REQUIREMENT ||--o{ TEST_CASE : covers
  TEST_CASE ||--o{ EVIDENCE_ARTIFACT : cites
  REPAIR_CASE ||--o{ REPAIR_CHECK : declares
  REVIEW_POLICY ||--o{ REVIEW_RECORD : governs
```

These are file-contract relationships rather than database foreign keys. Semantic validators enforce references, duplicate handling, paths, and stage constraints.

### 7.1 Delivery records

| Record | Key facts | Highest fact it can support |
| --- | --- | --- |
| `factgate.config.json` | Project, repositories, environments, paths, policies | Prerequisite for every record |
| Version Record | Documents, OpenSpec, sources, deployments, release | Progressive stage derivation |
| Evidence Manifest | Document to requirement to case to artifact | `verified` |
| Repair Case | baseline, candidate, red, green, regression | Repair conclusion |
| Review Policy | Scope, checks, reviewers, automatic-review boundaries | Candidate review rules |
| Review Record | Candidate digest, checks, approval, rejection | Review evidence |

### 7.2 Repair Case execution

```mermaid
flowchart LR
  Case["Repair Case JSON"] --> Validate["schema and semantic validation"]
  Validate --> Head["verify baseline or candidate HEAD"]
  Head --> Spawn["spawn(argv, shell=false)"]
  Spawn --> Timeout["bounded timeout"]
  Timeout --> Match["check exit code and outputPattern"]
  Match --> Record["digest-only run record<br/>repair-runs/case/phase.json"]
```

`00bot gate check` validates Repair Cases without executing their commands. Only an explicit `00bot gate repair run` executes a declared check. It refuses a dirty working tree unless `--allow-dirty` is passed and writes a run record with the commit, exit codes, and output digests, never raw output. A case reaches `verified` or `closed` only when passing, clean, current records exist for baseline reproduction and candidate targeted and regression phases.

## 8. Source-of-truth matrix

| Area | Authority | Generated or mirrored form | Rule |
| --- | --- | --- | --- |
| Package identity | `package.json` | npm tarball | Keep name, version, and bin entries aligned |
| Delivery rules | `src/` and `schemas/` | `dist/`, CLI JSON | Edit source and contracts |
| Bot contract | `harness.py` and `fleet/agents/` | Export files | Require read-back and probes |
| Skills | `skills/` | consumer `.agents/skills/` | Keep one repository source tree |
| Non-skill starter files | `templates/default/` | consumer project root | Initialization refuses overwrite |
| Version facts | `.factgate/versions/` | status output | Record real commits and environments |
| Acceptance facts | `.factgate/acceptance/` and artifacts | stage conclusion | pass and fail cite artifacts |
| OpenSpec | `openspec/changes/` | version references | Plan evidence, not implementation |
| Historical releases | `docs/requirements/` and `docs/evidence/` | traceability pages | Preserve time-specific repository and version facts |
| Local output | Bot profiles and source code | `exports/`, `dist/` | Regenerate from the corresponding inputs |

## 9. Dependency rules

```mermaid
flowchart LR
  BIN["bin/"] --> PY["Python runtime"]
  BIN --> DIST["dist/"]
  PY --> BRIDGE["factgate_bridge.py"]
  BRIDGE --> DIST
  DIST --> SCHEMAS["schemas/"]
  DIST --> INIT["src/init.ts"]
  INIT --> SKILLS["skills/"]
  INIT --> TEMPLATES["templates/default/"]
  TESTS["tests/ and test_harness.py"] --> PY
  TESTS --> DIST
```

The allowed dependency direction is entry point to runtime, Python adapter to public CLI, CLI to schemas and fact files, and initializer to the canonical skill source. Python must not duplicate stage derivation, maintain a second skill tree, or perform undeclared background downloads.

## 10. Trust boundaries

### 10.1 Paths

Delivery paths are relative to the project root. `resolveInside()` rejects absolute paths and lexical `..` escapes. Environments with untrusted symbolic links need an additional threat-model review of real target paths.

### 10.2 Command execution

Repair Case commands are untrusted argv arrays. The executor uses no shell and checks working directory, git HEAD, exit code, output pattern, and timeout. Autopilot verification steps follow the same rule: argv lists, no shell, bounded timeouts, and a working directory inside the run's worktree.

### 10.3 Network

Core `check`, `status`, schema, and stage derivation remain offline. The web UI binds to `127.0.0.1` by default and requires a per-run token and a same-origin request on every API call; `--host 0.0.0.0` is an explicit opt-in that stays token-gated. Model probes, autopilot runners, and Jev review are explicit external actions. Jev defaults to a preview and sends a bounded summary only with `--send`.

### 10.4 Authority

Candidate review records can prove that a candidate digest and policy satisfy the recorded rules. They do not authenticate reviewer identity or grant push, deploy, release, or production write access.

### 10.5 Initialization

`00bot gate init` checks every destination before writing and refuses partial overwrite. Skills come only from `skills/00bot` and `skills/00bot-*`. A consumer `.agents/skills/` directory is a generated copy.

## 11. Quality-attribute analysis

| Attribute | Current position | Main mechanism | Consideration |
| --- | --- | --- | --- |
| Correctness | Strong | Schema, semantic references, stage rules, tests | Depends on the truth of written facts |
| Traceability | Strong | Separate document, source, acceptance, deployment, and release facts | Historical records need time semantics |
| Security | Moderate-to-strong | Path checks, argv execution, timeouts, offline default, explicit send | Autopilot runner agents act with the invoking user's authority inside their worktree |
| Maintainability | Strong | One validator core, one skill source, unified commands, one fleet snapshot | The host manages long-term scheduling and log rotation |
| Portability | Moderate-to-strong | Node 22/24 and Python 3.12 CI matrix | Local model CLIs and platform installers need separate checks |
| Extensibility | Moderate-to-strong | Schema and adapter layers | New fact types require types, schema, tests, and docs |
| Observability | Moderate | Structured diagnostics, JSON output, report files | No unified event log or metrics sink |

### 11.1 CI risk tiers

`.github/workflows/ci.yml` first classifies pull-request changes with `scripts/ci-scope.mjs`. Repository documentation runs sensitive-content, documentation-link and packaged-content checks without the Python suite or platform matrix. Asset changes add the asset check. `AGENTS.md` also runs the FactGate suite that reads it. Python, FactGate and packaging jobs run only when their affected surfaces change. Pushes to main, merge queues, manual full runs and protected-path changes use the complete Ubuntu, macOS and Windows matrix on Node 22 and 24.

The cross-platform matrix runs type checking, FactGate tests, builds and CLI smoke. The full Python suite runs once in the canonical Ubuntu job. Unknown paths, an empty diff, deletions, renames and classifier failures force Full. High-coupling inputs such as workflows, dependency locks, shared schemas, the CLI and test infrastructure also force Full. A bootstrap check inside the workflow forces Full when the classifier or workflow itself changes, without trusting the modified classifier. A `required` aggregation job always executes, requires every classifier output to be a complete boolean and accepts actual success for every selected gate. Only a gate explicitly classified as unnecessary may be skipped. This shortens feedback for documentation and isolated modules without weakening the merge gate.

## 12. Architecture roadmap

Project isolation and fleet inspection now use shared foundations.

- Autopilot bot IDs include `project_key`, so same-name repositories keep separate profiles and transcripts.
- The project lock is owned by an open file descriptor. A competing process is refused, while an exited or crashed owner releases the lock through the operating system.
- `load_fleet_bots()` reads profiles, counts routines and runs rubric lint once. The CLI and web API project their existing response fields from that snapshot.
- Version document references accept repository-relative local files or absolute `http(s)` URLs. Local files must exist and their real paths must remain inside the repository.

Long workflows rely on command output and report files. The observability roadmap includes an optional structured event stream with offline operation by default.

## 13. Repository map

```text
00bot-harness/
├── bin/                     # unified command and stable routing
├── src/                     # canonical FactGate TypeScript implementation
├── schemas/                 # public JSON Schema
├── skills/                  # sole canonical skill source
├── templates/default/       # non-skill starter files
├── .factgate/              # current version, acceptance, and repair facts
├── openspec/changes/        # change proposals and tasks
├── examples/synthetic-shop/ # synthetic end-to-end fixture
├── docs/                    # current guidance and historical evidence
├── runtime/                 # Python control plane, protocol entry points and adapters
│   ├── runtime_paths.py     # installation resources and fleet data locations
│   ├── harness.py           # bot lifecycle and CLI
│   ├── autopilot.py         # execution limits and verification
│   ├── autopilot_state.py   # project locks, records and worktrees
│   ├── factory.py           # planning, task batches, verification and review
│   ├── tick.py              # single cycle and foreground loop
│   ├── scheduling.py        # due routines and scheduler templates
│   ├── work_queue.py        # queue validation, selection and attempts
│   ├── repair_work.py       # opt-in FactGate Repair Cases
│   ├── token_usage.py       # model counters and coverage
│   ├── skill_router.py      # Skill catalog, routing and bounded loading
│   └── factgate_bridge.py   # calls dist/cli.js
├── tests/                   # FactGate tests
│   └── python/              # control plane and Autopilot suites
└── package.json             # package identity, dependencies, and commands
```

Builds generate `dist/` and dependency installation populates `node_modules/`. Operators control fleet data retention and migration.

## 14. Architecture decisions

| Decision | Reason | Result |
| --- | --- | --- |
| TypeScript is the only delivery validator | Prevent drift between Python and TypeScript stage rules | Python calls the CLI through one bridge |
| `skills/` is the only skill source | Remove synchronization between `.agents` and template mirrors | Initialization copies resources on demand |
| `00bot gate` is the primary namespace | Unify product identity and help | The standalone `00bot-factgate` command shares the same CLI |
| Validation and execution are separate | Keep normal checks read-only and offline | Repair execution requires an explicit subcommand |
| Stages derive from facts | Prevent drafts from being manually marked verified or released | Current stages can move backward when facts become invalid |
| Historical records keep original time semantics | Published facts remain traceable | The docs index separates history from current guidance |

## 15. Build and verification

```sh
pnpm install --frozen-lockfile
pnpm build
pnpm check
node bin/00bot.js gate -C examples/synthetic-shop check
pnpm pack --pack-destination artifacts
```

`pnpm check` covers TypeScript typing and contracts, the FactGate tests, CLI exit codes, documentation links, brand assets, sensitive-content scanning, Python compilation, and the control plane and Autopilot suites. Release packaging also needs a clean installation, `00bot gate init --codex`, generated-skill counts, and an MCP initialize smoke test.

## 16. Related documents

- [Documentation index](README.md)
- [FactGate integration](factgate.md)
- [Configuration reference](configuration.md)
- [Codex skill catalog](codex-skills.md)
- [Candidate review workflows](review-workflows.md)
- [Jev adapter](jev.md)
- [Upstream lineage](source-lineage.md)
