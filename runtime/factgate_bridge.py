#!/usr/bin/env python3
"""Python bridge from the 00bot runtime to the canonical FactGate CLI."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from runtime_paths import PACKAGE_ROOT

CLI_PATH = PACKAGE_ROOT / "dist" / "cli.js"
CONFIG_FILE = "factgate.config.json"


def project_config_path(workspace: Path) -> Optional[Path]:
    """Return the workspace's FactGate config, or None when the workspace is not initialized."""
    candidate = workspace / CONFIG_FILE
    return candidate if candidate.exists() else None


def _repairs_dir(workspace: Path) -> Path:
    config_path = project_config_path(workspace)
    if config_path is not None:
        configured = json.loads(config_path.read_text(encoding="utf-8")).get("paths", {}).get("repairs")
        if configured:
            target = workspace / configured
            _relative_path(workspace, target)  # reject paths that escape the workspace
            return target
    return workspace / ".factgate" / "repairs"

AUTHORITY_BY_REQUEST_TYPE_CONTRACT = """## Authority by Request Type & Git Protection
- **Diagnosis / Status / Review / Explanation:** Perform read-only inspection only. Do not implement fixes or mutate files unless requested.
- **Planning / OpenSpec Proposal:** Inspect the repository and create local specification artifacts (`openspec/changes/`); do not silently begin code implementation.
- **Implementation / Bug Fix:** Make scoped, reversible local edits and run proportionate verification (`red -> green -> regression` for defects).
- **External Writes / Publishing / Deployment:** Pushing, deploying, messaging, mutating remote data, or acting in production requires explicit authorization for the exact target.
- **Layered Blocker Isolation:** When a device, account, CAPTCHA, or external credential is blocked, stop ONLY the checks that depend on it. Mark that case `blocked` with an explicit note, continue independent local checks, and never report a draft, local preview, or blocked run as `verified` or `released`.
- **Git & User-Work Protection:** Preserve unrelated user changes. Never run destructive `git reset --hard`, `git clean`, or overwrite uncommitted user work to obtain a clean tree."""


# New code follows a fixed standard, never the habits of the legacy code around it.
NEW_CODE_STANDARD = (
    "Write new and changed code to the project's declared formatter and linter "
    "settings (.editorconfig, pyproject.toml, Prettier, ESLint), or to the "
    "language's standard style when none is declared. Do not copy inconsistent "
    "formatting or weak patterns from nearby legacy code, such as tab indentation, "
    "var, swallowed exceptions or over-long functions. Write the plainest code that "
    "works: no clever tricks, needless abstractions or speculative options. Leave "
    "unrelated legacy code unchanged."
)
REVIEW_NEW_CODE_STANDARD = (
    "Reject new or changed code that copies legacy defects or formatting instead "
    "of the declared or language-standard style, or that is more complicated than "
    "the task needs. Do not ask the change to fix unrelated legacy code."
)


def _run_cli(workspace: Path, args: List[str]) -> Dict[str, Any]:
    if not CLI_PATH.exists():
        raise RuntimeError(f"FactGate CLI is not built at {CLI_PATH}. Run `pnpm build` first.")
    command = [os.environ.get("NODE_BIN", "node"), str(CLI_PATH), "-C", str(workspace), *args]
    completed = subprocess.run(command, capture_output=True, text=True, shell=False)
    output = completed.stdout.strip()
    if completed.returncode not in (0, 1):
        detail = completed.stderr.strip() or output or f"exit code {completed.returncode}"
        raise RuntimeError(f"FactGate command failed: {detail}")
    try:
        return json.loads(output)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"FactGate returned invalid JSON: {output or completed.stderr.strip()}") from exc


def _relative_path(workspace: Path, path: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(workspace.resolve()).as_posix()
    except ValueError as exc:
        raise ValueError(f"path must stay inside workspace: {path}") from exc


def init_factgate_layout(
    workspace: Path,
    version: str = "v0.1.0",
    title: str = "Evidence-Driven Delivery",
) -> Dict[str, Any]:
    """Create the canonical starter layout without overwriting existing AGENTS.md or config."""
    del version, title
    ws = workspace.resolve()
    if project_config_path(ws) is not None:
        return {"ok": True, "alreadyInitialized": True, "workspace": str(ws)}
    existing_agents_md: Optional[str] = None
    agents_md_path = ws / "AGENTS.md"
    if agents_md_path.exists():
        existing_agents_md = agents_md_path.read_text(encoding="utf-8")
        agents_md_path.unlink()
    try:
        res = _run_cli(ws, ["init", "--json"])
    finally:
        if existing_agents_md is not None:
            agents_md_path.write_text(existing_agents_md, encoding="utf-8")
    return res


def check_workspace_factgate(workspace: Path) -> Dict[str, Any]:
    """Validate a workspace in the canonical FactGate TypeScript core."""
    return _run_cli(workspace.resolve(), ["check", "--json"])


def validate_repair_case(workspace: Path, repair_file: Path) -> Dict[str, Any]:
    workspace = workspace.resolve()
    relative = _relative_path(workspace, repair_file)
    result = _run_cli(workspace, ["repair", "validate", relative, "--json"])
    return {
        "valid_schema": bool(result.get("ok")),
        "diagnostics": result.get("diagnostics", []),
    }


def create_repair_case(
    workspace: Path,
    case_id: str,
    title: str,
    symptom: str,
    baseline_commit: str,
    candidate_commit: Optional[str],
    red_argv: List[str],
    green_argv: Optional[List[str]] = None,
    regression_argv: Optional[List[str]] = None,
    cwd_rel: str = ".",
    expected: str = "The documented behavior succeeds.",
) -> Dict[str, Any]:
    """
    Create a canonical Repair Case record with argv-only checks.
    The case starts at stage `reported`: reproduction, diagnosis, and verification are facts that
    later runs must establish, so creation never claims them.
    """
    workspace = workspace.resolve()
    repairs_dir = _repairs_dir(workspace)
    repairs_dir.mkdir(parents=True, exist_ok=True)
    out_path = repairs_dir / f"{case_id}.json"
    if out_path.exists():
        raise FileExistsError(f"refusing to overwrite {out_path}")
    check_prefix = re.sub(r"[^a-z0-9]+", "-", case_id.lower()).strip("-")

    def checks(suffix: str, command: Optional[List[str]], exit_code: int) -> List[Dict[str, Any]]:
        if not command:
            return []
        return [{
            "id": f"{check_prefix}-{suffix}",
            "command": command,
            "cwd": cwd_rel,
            "expectedExitCode": exit_code,
            "timeoutMs": 120000,
        }]

    payload = {
        "schemaVersion": 1,
        "id": case_id,
        "title": title,
        "stage": "reported",
        "status": "active",
        "classification": "code",
        "baseline": {"repository": ".", "commit": baseline_commit},
        "symptom": {
            "environment": "test",
            "expected": expected,
            "actual": symptom,
        },
        "phases": {
            "reproduction": checks("reproduction", red_argv, 1),
            "targeted": checks("targeted", green_argv, 0),
            "regression": checks("regression", regression_argv, 0),
        },
    }
    if candidate_commit:
        payload["candidate"] = {"repository": ".", "commit": candidate_commit}
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"repair_case_id": case_id, "path": str(out_path), "payload": payload}


def resolve_commit(workspace: Path, ref: str) -> str:
    """Resolve a ref to a full commit SHA that really exists in the workspace repository."""
    completed = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        cwd=str(workspace), capture_output=True, text=True, shell=False,
    )
    sha = completed.stdout.strip()
    if completed.returncode != 0 or not sha:
        raise ValueError(f"'{ref}' is not a commit in {workspace.name}; pass a real commit or ref")
    return sha


def run_repair_phase(workspace: Path, repair_file: Path, phase: str = "all") -> Dict[str, Any]:
    """Execute declared checks through the canonical CLI, never through a shell."""
    workspace = workspace.resolve()
    relative = _relative_path(workspace, repair_file)
    phase_map = {
        "red": "reproduction",
        "green": "targeted",
        "all": "all",
        "reproduction": "reproduction",
        "targeted": "targeted",
        "regression": "regression",
    }
    canonical_phase = phase_map.get(phase)
    if canonical_phase is None:
        raise ValueError(f"Unknown repair phase: {phase}")
    phases = ["reproduction", "targeted", "regression"] if canonical_phase == "all" else [canonical_phase]
    results = {
        item: _run_cli(workspace, ["repair", "run", relative, "--phase", item, "--json"])
        for item in phases
    }
    return {
        "repair_case_id": json.loads(repair_file.read_text(encoding="utf-8")).get("id"),
        "executed_phases": results,
        "verified": all(result.get("ok", False) for result in results.values()),
    }


def sanitize_knowledge_text(text: str) -> str:
    """Remove common credentials, personal identifiers, private URLs, and host paths."""
    scrubbed = text
    scrubbed = re.sub(r"s[k]-\w{10,}", "[REDACTED_SECRET]", scrubbed)
    scrubbed = re.sub(r"Bearer\s+[A-Za-z0-9._~+/=-]+", "[REDACTED_SECRET]", scrubbed)
    scrubbed = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z0-9.-]+", "[REDACTED_EMAIL]", scrubbed)
    scrubbed = re.sub(r"https?://[^\s<>)]+", "[REDACTED_URL]", scrubbed)
    scrubbed = re.sub(r"(?:/Users|/home)/[^/\s]+/", "<WORKSPACE_ROOT>/", scrubbed)
    scrubbed = re.sub(r"[A-Za-z]:\\Users\\[^\\\s]+\\", "<WORKSPACE_ROOT>/", scrubbed)
    return scrubbed


def capture_factgate_knowledge(
    workspace: Path,
    title: str,
    symptom: str,
    impact: str,
    verified_cause: str,
    failed_approaches: str,
    resolution: str,
    validation_evidence: str,
    reusable_rule: str,
    bot_id: str = "00bot",
) -> Dict[str, Any]:
    """Write a sanitized seven-part note and update the local TRY -> KEEP ledger."""
    import harness

    workspace = workspace.resolve()
    knowledge_dir = workspace / "docs" / "knowledge"
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    note_rel = f"docs/knowledge/{harness.slugify(title)}.md"
    note_path = workspace / note_rel
    sanitize = sanitize_knowledge_text
    note_md = (
        f"# Knowledge Note: {sanitize(title)}\n\n"
        f"- **Date:** `{dt.date.today().isoformat()}`\n"
        f"- **Captured by Bot:** `{bot_id}`\n\n"
        f"## 1. Symptom\n{sanitize(symptom)}\n\n"
        f"## 2. Impact\n{sanitize(impact)}\n\n"
        f"## 3. Verified Root Cause\n{sanitize(verified_cause)}\n\n"
        f"## 4. Failed Approaches Worth Avoiding\n{sanitize(failed_approaches)}\n\n"
        f"## 5. Final Resolution\n{sanitize(resolution)}\n\n"
        f"## 6. Validation Evidence\n{sanitize(validation_evidence)}\n\n"
        f"## 7. Reusable Rule (`00bot` TRY -> KEEP Ledger)\n"
        f"> {sanitize(reusable_rule)}\n"
    )
    note_path.write_text(note_md, encoding="utf-8")
    ledger = harness.record_lesson(
        bot_id=bot_id,
        rule=sanitize(reusable_rule),
        evidence=f"Knowledge note `{note_rel}` ({sanitize(validation_evidence)})",
        status="TRY",
    )
    return {"knowledge_note": note_rel, "absolute_path": str(note_path), "ledger_update": ledger}
