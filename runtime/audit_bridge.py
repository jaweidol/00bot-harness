#!/usr/bin/env python3
"""
audit_bridge.py — Native Python Control-Plane Bridge for `00bot-audit` & `00bot-copy`
inside `00bot-harness`.

Exposes audit and editorial workflows to the CLI and MCP without shell interpolation.
The JavaScript/TypeScript bug probe uses the package's Node parser.
"""

from __future__ import annotations

import importlib.util
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any, BinaryIO, Dict, List, Optional

from runtime_paths import PACKAGE_ROOT

AUDIT_SKILL_DIR = PACKAGE_ROOT / "skills" / "00bot-audit"
COPY_SKILL_DIR = PACKAGE_ROOT / "skills" / "00bot-copy"

IMAGE_AUDITS = {
    "image": "Check a generated image across 12 visual dimensions or plan generation constraints",
    "anatomy": "Trace limb ownership, extra hands, proportions, facial features and pose",
    "physics": "Check contact, support, occlusion, perspective and lighting",
    "image-text": "Check text and document orientation from the intended reader's viewpoint",
    "image-compare": "Compare an edit to the original for visible corrections and new defects",
}

AUDIT_SUBCOMMANDS: List[Dict[str, str]] = [
    {
        "subcommand": "health",
        "command": "/00bot-audit health",
        "mode": "Mode R",
        "domain": "Global workspace health check, unknown risk triage, and backlog prioritization",
        "reference": "skills/00bot-audit/references/health-check.md",
    },
    {
        "subcommand": "bugs",
        "command": "/00bot-audit bugs",
        "mode": "Mode R",
        "domain": "Find static bug candidates; --challenge prepares a counter-review without running project code",
        "reference": "skills/00bot-audit/references/bug-hunt.md",
    },
    {
        "subcommand": "triage",
        "command": "/00bot-audit triage",
        "mode": "Mode R",
        "domain": "Cluster sanitized failures by cohort and signature for root-cause analysis",
        "reference": "skills/00bot-audit/references/triage.md",
    },
    {
        "subcommand": "flaky",
        "command": "/00bot-audit flaky",
        "mode": "Mode R",
        "domain": "Find mixed results across comparable attempts, excluding blocked checks",
        "reference": "skills/00bot-audit/references/flaky.md",
    },
    {
        "subcommand": "security",
        "command": "/00bot-audit security",
        "mode": "Mode R",
        "domain": "Security boundaries, auth/tenant isolation, secret redaction, injection/SSRF, and AI tool safety",
        "reference": "skills/00bot-audit/references/security-boundary.md",
    },
    {
        "subcommand": "code",
        "command": "/00bot-audit code",
        "mode": "Mode R",
        "domain": "Code correctness, concurrency/precision edge cases, and unnecessary complexity subtraction",
        "reference": "skills/00bot-audit/references/code-quality.md",
    },
    {
        "subcommand": "structure",
        "command": "/00bot-audit structure",
        "mode": "Mode R",
        "domain": "Module ownership, monolith splitting, micro-file consolidation, and DAG dependency blueprint",
        "reference": "skills/00bot-audit/references/module-structure.md",
    },
    {
        "subcommand": "ui",
        "command": "/00bot-audit ui",
        "mode": "Mode R",
        "domain": "Frontend review; CLI: 00bot audit ui URL | --project DIR | --app OS",
        "reference": "skills/00bot-audit/references/frontend-ui-audit.md",
    },
    {
        "subcommand": "db",
        "command": "/00bot-audit db",
        "mode": "Mode R",
        "domain": "Schema/migrations, SQL/indexes, idempotency, MySQL/InnoDB transactions and data retention",
        "reference": "skills/00bot-audit/references/database-audit.md",
    },
    {
        "subcommand": "perf",
        "command": "/00bot-audit perf",
        "mode": "Mode R",
        "domain": "Application hot-path latency, batching, connection pools, event-loop blocking, and quota efficiency",
        "reference": "skills/00bot-audit/references/app-performance.md",
    },
    {
        "subcommand": "pipeline",
        "command": "/00bot-audit pipeline",
        "mode": "Mode R",
        "domain": "Artifact-producing batch/offline jobs, small-file fragmentation, and compute/IO decoupling",
        "reference": "skills/00bot-audit/references/pipeline-efficiency.md",
    },
    {
        "subcommand": "test",
        "command": "/00bot-audit test",
        "mode": "Mode R",
        "domain": "Test suite deduplication, high-risk coverage gaps, and fast incremental pre-commit gates",
        "reference": "skills/00bot-audit/references/test-and-gates.md",
    },
    *[{
        "subcommand": mode,
        "command": f"/00bot-audit {mode}",
        "mode": "Mode R",
        "domain": domain,
        "reference": "skills/00bot-audit/references/image-quality.md",
    } for mode, domain in IMAGE_AUDITS.items()],
    {
        "subcommand": "design-docs",
        "command": "/00bot-audit design-docs",
        "mode": "Mode W-Doc",
        "domain": "Create or refactor frontend PRODUCT.md, DESIGN.json, and DESIGN.md specifications",
        "reference": "skills/00bot-audit/references/frontend-design-docs.md",
    },
    {
        "subcommand": "agents",
        "command": "/00bot-audit agents",
        "mode": "Mode W-Doc",
        "domain": "Refactor business-project AGENTS.md, CLAUDE.md, GEMINI.md, and project-scoped skills",
        "reference": "skills/00bot-audit/references/agent-docs-business.md",
    },
    {
        "subcommand": "skill-repo",
        "command": "/00bot-audit skill-repo",
        "mode": "Mode W-Doc",
        "domain": "Audit and upgrade framework/tool workspaces whose primary deliverables are Skills, Prompts, or Subagents",
        "reference": "skills/00bot-audit/references/agent-skills-framework.md",
    },
]

COPY_SUBCOMMANDS: List[Dict[str, str]] = [
    {
        "subcommand": "review",
        "command": "/00bot-copy review",
        "mode": "Mode R",
        "domain": "Editorial copy audit: compliance redlines, de-jargoning, AI-ism removal, and code fact-checking",
        "reference": "skills/00bot-copy/references/copy-audit.md",
    },
    {
        "subcommand": "polish",
        "command": "/00bot-copy polish",
        "mode": "Mode R",
        "domain": "Structure diagnosis and full-text reader-centric copy polishing with ready-to-paste replacement",
        "reference": "skills/00bot-copy/references/copy-polish.md",
    },
    {
        "subcommand": "draft",
        "command": "/00bot-copy draft",
        "mode": "Mode R",
        "domain": "Draft user-facing README, product guide, or UI microcopy grounded in verified source code",
        "reference": "skills/00bot-copy/references/copy-draft.md",
    },
    {
        "subcommand": "tone",
        "command": "/00bot-copy tone",
        "mode": "Mode R",
        "domain": "Deterministic Chinese prose-tone signals, Markdown-aware scope, and optional before/after comparison",
        "reference": "skills/00bot-copy/references/tone-check.md",
    },
    {
        "subcommand": "collaboration",
        "command": "/00bot-copy collaboration",
        "mode": "Mode R",
        "domain": "Distill and audit collaboration status updates, handoffs, blockers, and agent output rules",
        "reference": "skills/00bot-copy/references/collaboration-messages.md",
    },
    {
        "subcommand": "rules",
        "command": "/00bot-copy rules",
        "mode": "Mode W-Doc",
        "domain": "Create or maintain project-local COPY_RULES.md compliance and tone playbook",
        "reference": "skills/00bot-copy/references/rules-governance.md",
    },
]

_MODULE_CACHE: Dict[str, ModuleType] = {}


def _load_script_module(module_key: str, script_path: Path) -> ModuleType:
    if module_key in _MODULE_CACHE:
        return _MODULE_CACHE[module_key]
    if not script_path.is_file():
        raise FileNotFoundError(f"Required 00bot-audit script not found: {script_path}")
    spec = importlib.util.spec_from_file_location(module_key, str(script_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load module spec for {script_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_key] = mod
    spec.loader.exec_module(mod)
    _MODULE_CACHE[module_key] = mod
    return mod


def inspect_workspace_traits(workspace: Path) -> Dict[str, Any]:
    """Bounded top-level + shallow directory inspection for `00bot-audit` & `00bot-copy` Menu Mode."""
    root = workspace.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Workspace directory does not exist: {root}")

    top_entries = {p.name for p in root.iterdir()}
    has_skill_deliverables = (root / "skills").is_dir() or (root / "SKILL.md").is_file() or (root / "plugin.json").is_file()
    has_agent_docs = any(
        (root / name).is_file() for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md")
    ) or (root / ".agents").is_dir() or (root / ".claude").is_dir()
    has_frontend = any(
        (root / name).exists()
        for name in ("DESIGN.json", "DESIGN.md", "PRODUCT.md", "vite.config.ts", "vite.config.js", "next.config.ts", "next.config.mjs", "pages.json")
    ) or any((root / d).is_dir() for d in ("web", "frontend", "ui", "pages", "components"))
    has_db = any(
        (root / d).is_dir()
        for d in ("migrations", "sql", "db", "prisma", "drizzle", "mapper", "init_data")
    ) or any(root.glob("**/mapper/*.xml"))
    has_pipeline = any(
        (root / d).is_dir() for d in ("artifacts", "pipelines", "jobs", "data", "output", "exports")
    )
    has_tests = any(
        (root / d).is_dir() for d in ("tests", "test", "__tests__", "spec")
    ) or any(root.glob("test_*.py"))
    has_readme = (root / "README.md").is_file()
    has_copy_rules = (root / "COPY_RULES.md").is_file()

    return {
        "workspace": str(root),
        "top_entries_count": len(top_entries),
        "has_skill_deliverables": has_skill_deliverables,
        "has_agent_docs": has_agent_docs,
        "has_frontend": has_frontend,
        "has_db": has_db,
        "has_pipeline": has_pipeline,
        "has_tests": has_tests,
        "has_readme": has_readme,
        "has_copy_rules": has_copy_rules,
    }


def build_audit_menu(workspace: Path) -> Dict[str, Any]:
    """Builds the context-aware `00bot-audit` + `00bot-copy` menu and recommended subcommands."""
    traits = inspect_workspace_traits(workspace)
    recommended_audit: List[str] = []

    if traits["has_skill_deliverables"]:
        recommended_audit.append("skill-repo")
    elif traits["has_agent_docs"]:
        recommended_audit.append("agents")

    if traits["has_db"]:
        recommended_audit.extend(["db", "perf"])
    if traits["has_frontend"]:
        recommended_audit.append("ui")
    if traits["has_pipeline"] and len(recommended_audit) < 3:
        recommended_audit.append("pipeline")
    if traits["has_tests"] and len(recommended_audit) < 3:
        recommended_audit.append("test")
    if "security" not in recommended_audit and len(recommended_audit) < 3:
        recommended_audit.append("security")
    if not recommended_audit:
        recommended_audit = ["health", "security", "code"]

    recommended_copy: List[str] = []
    if traits["has_readme"]:
        recommended_copy.extend(["review", "polish"])
    else:
        recommended_copy.append("draft")
    if not traits["has_copy_rules"]:
        recommended_copy.append("rules")

    return {
        "ok": True,
        "workspace": traits["workspace"],
        "detected_traits": traits,
        "permission_gates": {
            "Mode R": "Strictly read-only (zero workspace file edits, zero DB writes, zero credential literal reads).",
            "Mode W-Doc": "Controlled doc-only edits (git status pre-check + verify_governance pre/post validation + no auto-commit).",
        },
        "recommended": {
            "00bot_audit": recommended_audit[:3],
            "00bot_copy": recommended_copy[:2],
        },
        "audit_subcommands": AUDIT_SUBCOMMANDS,
        "copy_subcommands": COPY_SUBCOMMANDS,
        "factgate_handoff": {
            "reproducible_defect": "00bot gate repair-create / 00bot-gate repair (shell=False argv red-green-regression)",
            "architecture_change": "00bot-spec propose -> apply -> archive",
            "post_fix_learning": "00bot gate capture-knowledge + 00bot lessons (TRY -> KEEP)",
        },
    }


def run_governance_audit(workspace: Path) -> Dict[str, Any]:
    """Runs `00bot-audit/scripts/verify_governance.py` deterministically against `workspace`."""
    root = workspace.resolve()
    if not root.is_dir():
        return {
            "ok": False,
            "root": str(root),
            "checked_skills": [],
            "checked_markdown_files": [],
            "checked_design_json": [],
            "errors": [f"Target root does not exist or is not a directory: {root}"],
            "warnings": [],
        }
    mod = _load_script_module(
        "zerobot_audit_verify_governance",
        AUDIT_SKILL_DIR / "scripts" / "verify_governance.py",
    )
    return mod.run_validation(root)


def run_bug_scan(
    workspace: Path, target: str = ".", diff_base: Optional[str] = None,
    max_files: int = 200_000, max_depth: int = 12, timeout_seconds: float = 15.0, top_n: int = 15,
    challenge: bool = False, review: Optional[dict] = None,
) -> Dict[str, Any]:
    if type(challenge) is not bool or (review is not None and not challenge):
        raise ValueError("A counter-review requires challenge=true")
    mod = _load_script_module("zerobot_audit_bugs", AUDIT_SKILL_DIR / "scripts" / "bug_scan.py")
    report = mod.scan(workspace, target=target, diff_base=diff_base, max_files=max_files,
                      max_depth=max_depth, timeout_seconds=timeout_seconds, top_n=top_n, challenge=challenge)
    if challenge:
        import audit_evidence
        audit_evidence.challenge(report, review)
    return report


def run_quality_scan(workspace: Path, **options: Any) -> Dict[str, Any]:
    """Options are QualityOptions fields; invalid values raise ValueError."""
    path = AUDIT_SKILL_DIR / "scripts" / "quality_scan.py"
    mod = _load_script_module("zerobot_audit_quality", path)
    return mod.scan(workspace, mod.QualityOptions(**options))


def run_image_audit(
    workspace: Path, target: str, mode: str = "image", before: Optional[str] = None,
    review: Optional[dict] = None, review_stream: Optional[BinaryIO] = None,
) -> Dict[str, Any]:
    mod = _load_script_module("zerobot_audit_image", AUDIT_SKILL_DIR / "scripts" / "image_audit.py")
    if review_stream is not None:
        review = mod.read_review(review_stream)
    return mod.audit(workspace, target=target, mode=mode, before=before, review=review)


def read_ui_frame(workspace: Path, target: str) -> tuple[bytes, int, int]:
    script = AUDIT_SKILL_DIR / "scripts" / "image_audit.py"
    mod = _load_script_module("zerobot_audit_image", script)
    return mod.read_frame(workspace, target)


def run_tone_report(
    workspace: Path,
    target: str = ".",
    compare_json: str = "",
) -> Dict[str, Any]:
    """Run the read-only `00bot-copy` prose-tone report inside one workspace."""
    root = workspace.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Workspace directory does not exist: {root}")

    target_raw = (target or ".").strip() or "."
    target_path = Path(target_raw).expanduser()
    if target_path.is_absolute():
        raise ValueError("--target must be a workspace-relative path")
    resolved_target = (root / target_path).resolve()
    try:
        resolved_target.relative_to(root)
    except ValueError as exc:
        raise ValueError("--target must stay inside the workspace") from exc

    mod = _load_script_module(
        "00bot_copy_tone_report",
        COPY_SKILL_DIR / "scripts" / "tone_report.py",
    )
    report = mod.analyze_target(resolved_target, display_root=root)
    if compare_json:
        baseline_path = Path(compare_json).expanduser()
        if not baseline_path.is_absolute():
            baseline_path = root / baseline_path
        baseline = mod.load_report(baseline_path.resolve())
        report["comparison"] = mod.compare_reports(baseline, report)
    return report


def run_artifact_probe(
    workspace: Path,
    artifact_dirs: Optional[List[str]] = None,
    script_dirs: Optional[List[str]] = None,
    exclude_dirs: Optional[List[str]] = None,
    max_files: int = 200_000,
    max_depth: int = 12,
    timeout_seconds: float = 15.0,
    top_n: int = 15,
) -> Dict[str, Any]:
    """Runs `00bot-audit/scripts/scan_artifacts.py` bounded `O_NOFOLLOW` metadata probe against `workspace`."""
    root = workspace.resolve()
    mod = _load_script_module(
        "zerobot_audit_scan_artifacts",
        AUDIT_SKILL_DIR / "scripts" / "scan_artifacts.py",
    )
    start_mono = time.monotonic()
    repo_root, roots, overlapping_roots = mod.resolve_roots(str(root), artifact_dirs or [])
    resolved_scripts = mod.resolve_explicit_script_dirs(repo_root, str(root), script_dirs or [])
    excluded = frozenset(mod.DEFAULT_EXCLUDE_DIRS).union(exclude_dirs or [])
    return mod.run_probe(
        repo_root=repo_root,
        roots=roots,
        overlapping_roots=overlapping_roots,
        script_dirs=resolved_scripts,
        excluded_dirs=excluded,
        max_files=max_files,
        max_depth=max_depth,
        timeout_seconds=timeout_seconds,
        top_n=top_n,
        start_mono=start_mono,
    )
