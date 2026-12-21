"""Run a bounded desktop/mobile browser check without writing to the project."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import autopilot_state as state
import capture

KIND = "00bot-audit/ui-report"
USAGE = (
    "Start your local frontend, then run: 00bot audit ui http://localhost:3000\n"
    "  Use --json for a report, --fail-on-findings for CI, "
    "or --baseline RUN_ID to compare screenshots.\n"
    "  For source review in chat use /00bot-audit ui. No browser was opened."
)
VIEWPORTS = (
    {"name": "desktop", "width": 1440, "height": 900},
    {"name": "mobile", "width": 390, "height": 844},
)


def _local_host(url: str) -> str:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise ValueError("Invalid local page URL or port") from None
    if not parsed.hostname or parsed.scheme not in ("http", "https") or port == 0:
        raise ValueError("Expected an HTTP(S) page such as http://localhost:3000")
    if parsed.username is not None or re.search(r"[\x00-\x20\\\x7f]", url):
        raise ValueError("Remove credentials, spaces or backslashes from the URL")
    if not capture.host_allowed(url, []):
        raise ValueError("Use a trusted loopback, .localhost or .test page")
    return parsed.hostname


def _storage(workspace: Path) -> Path:
    if not workspace.is_dir():
        raise ValueError("--workspace must be an existing directory")
    root = state.project_dir(workspace, create=False) / "ui-audits"
    projects = state.home().resolve() / "projects"
    expected = projects / state.project_key(workspace) / "ui-audits"
    if root.resolve() != expected or expected.is_relative_to(workspace):
        raise ValueError("Use a separate ZEROBOT_HOME without project symlinks")
    return expected


def _baseline_dir(root: Path, run_id: str) -> Path:
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{4}", run_id):
        raise ValueError("--baseline expects a previous audit ui run ID, not a path")
    folder = root / run_id
    for viewport in VIEWPORTS:
        shot = folder / f"{viewport['name']}.png"
        if (shot.resolve() != shot or not shot.is_file()
                or shot.stat().st_size > 8 * 1024 * 1024):
            raise ValueError("Missing, redirected or oversized baseline screenshot")
    return folder


def _report(result: dict, folder: Path) -> dict:
    views = result.get("viewports", [])
    if [view.get("name") for view in views] != [view["name"] for view in VIEWPORTS]:
        raise ValueError("The browser did not return both viewports")
    for view in views:
        screenshot = folder / f"{view['name']}.png"
        if not view.get("error") and not screenshot.is_file():
            view["error"] = "Screenshot missing"
    completed = sum(not view.get("error") for view in views)
    total = sum(view["total"] for view in views)
    ok = completed == len(views)
    outcome = "findings" if total else "no-findings"
    if not ok:
        outcome = "partial" if completed else "blocked"
    return {
        "kind": KIND, "ok": ok, "outcome": outcome, "total": total,
        "runId": folder.name, "media": f"$ZEROBOT_HOME/{state.state_relative(folder)}",
        "tool": result["tool"], "viewports": views,
    }


def run(
    workspace: Path, url: str, timeout: float, top: int, baseline: Optional[str]
) -> dict:
    if not 1 <= timeout <= 120 or not 1 <= top <= 500:
        raise ValueError("Use --timeout from 1 to 120 seconds and --top from 1 to 500")
    host = _local_host(url)
    workspace = workspace.resolve()
    root = _storage(workspace)
    folder = root / state.new_run_id()
    spec = {
        "mode": "ui", "url": url, "host": host, "viewports": VIEWPORTS,
        "outDir": str(folder), "timeoutMs": int(timeout * 1000), "top": top,
    }
    if baseline is not None:
        spec["baselineDir"] = str(_baseline_dir(root, baseline))
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    budget = 2 * len(VIEWPORTS) * timeout + 15
    result, problem = capture.call_runner(spec, workspace, budget)
    if result is None or result.get("blocked"):
        reason = result["reason"] if result else problem
        return {"kind": KIND, "ok": False, "outcome": "blocked", "error": reason}
    report = _report(result, folder)
    if baseline is not None:
        report["baseline"] = baseline
    state.write_json_atomic(folder / "report.json", report)
    return report
