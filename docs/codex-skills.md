# Unified `00bot-*` Skills

`00bot gate init --codex` installs the 6 unified `00bot-*` progressive-disclosure skill packages from [`skills/`](../skills) into the consuming project's `.agents/skills/` directory without maintaining a duplicate template snapshot.

| Skill | Scope & Progressive-Disclosure Subcommands |
| --- | --- |
| `00bot-audit` | 12-domain read-only codebase audit (`health`, `security`, `code`, `structure`, `ui`, `db`, `perf`, `pipeline`, `test`) + `Mode W-Doc` doc governance (`design-docs`, `agents`, `skill-repo`) + deterministic `verify_governance.py` & `scan_artifacts.py` probes |
| `00bot-copy` | Reader-facing editorial, prose-tone, and compliance suite (`review`, deterministic `tone` signals and before/after comparison, `polish`, `draft`, `rules` for `COPY_RULES.md`) |
| `00bot-bot` | Single-purpose bot design & 4-probe verification (`design`, `probe`), routine/transcript healthchecks, Make-Bot-UI webhook gateway, and `poteto-mode` discipline |
| `00bot-spec` | FactGate version registration (`version`) and OpenSpec change lifecycle (`explore`, `propose`, `apply`, `archive`) |
| `00bot-diagnose` | Runtime request-chain boundary tracing (`request`), FFmpeg decoded-frame recording timelines (`video`), and authorized Android/iOS layered validation (`device`) |
| `00bot-gate` | FactGate local vs formal acceptance (`verify`, `acceptance`, `handoff`), `shell=False` red-green-regression Repair Cases (`repair`), production release closure (`release`), artifact intake (`artifact`), knowledge capture (`knowledge`), and non-production fixture/notification/route/import plans (`plan`) |

## Safety boundary

Each top-level `SKILL.md` acts as a compact routing index and loads only the matching file under `references/` on demand. None of the skills bundle private connectors, credentials, or automatic production mutations; external writes, deployments, and device mutations always require explicit authorization and verifiable evidence. Initialization refuses to overwrite any existing file.
