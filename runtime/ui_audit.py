"""Check browser viewports or a selected screen without writing to the project."""

from __future__ import annotations

import ipaddress
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Optional, Union
from urllib.parse import urlsplit

import autopilot_state as state
import capture

if TYPE_CHECKING:
    from ui_surfaces import Screen

KIND = "00bot-audit/ui-report"
PLATFORMS = ("android", "ios", "ios-simulator")
SOURCES = ("devtools", "simulator", "desktop", *PLATFORMS, "file")
USAGE = (
    "Web: 00bot audit ui http://localhost:3000 [--viewport both|desktop|mobile]\n"
    "  For another trusted site confirm in the terminal, or use the exact host:\n"
    "  00bot audit ui https://shop.invalid/ --allow-host shop.invalid\n"
    "Mini program: 00bot audit ui --project DIR "
    "[--source devtools|desktop|android|ios|ios-simulator|file]\n"
    "Native app: 00bot audit ui --app android|ios|ios-simulator --device ID\n"
    "  Open the test page first. Captures the current screen. "
    "For a saved image use --source file --target PATH.\n"
    "  Use --json for a report, --fail-on-findings for CI, "
    "or --baseline RUN_ID to compare screenshots.\n"
    "  For source review in chat use /00bot-audit ui. No page or device was opened."
)
VIEWPORTS = (
    {"name": "desktop", "width": 1440, "height": 900},
    {"name": "mobile", "width": 390, "height": 844},
)


def _host_name(value: str) -> str:
    if ":" in value:
        if value.startswith("[") and value.endswith("]"):
            value = value[1:-1]
        try:
            if "%" not in value:
                return ipaddress.IPv6Address(value).compressed
        except ValueError:
            pass
        raise ValueError("Expected an IPv6 address or a host without a port")
    try:
        name = value.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise ValueError("Invalid host name") from None
    if not re.fullmatch(r"[a-z0-9_][a-z0-9_.-]*", name):
        raise ValueError("Expected a host or IP without scheme, wildcard, port or path")
    return name


def _confirm_host(host: str) -> bool:
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        return False
    print(f"Run page scripts on {host} for this audit only? Only if authorized [y/N] ",
          file=sys.stderr, end="", flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def _parse_host(url: str) -> str:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise ValueError("Invalid page URL or port") from None
    if not parsed.hostname or parsed.scheme not in ("http", "https") or port == 0:
        raise ValueError("Expected an HTTP(S) page such as http://localhost:3000")
    if parsed.username is not None or re.search(r"[\x00-\x20\\\x7f]", url):
        raise ValueError("Remove credentials, spaces or backslashes from the URL")
    return _host_name(parsed.hostname)


def _page_host(url: str, allow_host: Optional[str], interactive: bool) -> str:
    host = _parse_host(url)
    if allow_host is not None:
        if _host_name(allow_host) != host:
            raise ValueError("--allow-host must match the exact URL host or IP")
    elif not capture.host_allowed(url, []):
        if not interactive or not _confirm_host(host):
            raise ValueError(
                "For a site you are authorized to test, add --allow-host HOST "
                "(exact name or IP only)"
            )
    return host


@dataclass(frozen=True)
class WebPage:
    url: str
    viewport: str = "both"
    allow_host: Optional[str] = None
    interactive: bool = False

    def request(self) -> dict:
        views = [view for view in VIEWPORTS if self.viewport in ("both", view["name"])]
        if not views:
            raise ValueError("Use --viewport both, desktop or mobile")
        host = _page_host(self.url, self.allow_host, self.interactive)
        return {"url": self.url, "host": host, "viewports": views}


def _storage(workspace: Path, *, standalone: bool) -> Path:
    if not workspace.is_dir():
        raise ValueError("--workspace must be an existing directory")
    root = state.project_dir(workspace, create=False) / "ui-audits"
    projects = state.home().resolve() / "projects"
    expected = projects / state.project_key(workspace) / "ui-audits"
    home_dir = (standalone and workspace == Path.home().resolve()
                and not (workspace / ".git").exists()
                and projects.parent == workspace / ".00bot")
    inside = expected.is_relative_to(workspace)
    if root.resolve() != expected or (inside and not home_dir):
        raise ValueError("Use a separate ZEROBOT_HOME without project symlinks")
    return expected


def _baseline_dir(root: Path, run_id: str, filenames: list[str], limit: int) -> Path:
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{4}", run_id):
        raise ValueError("--baseline expects a previous audit ui run ID, not a path")
    folder = root / run_id
    for filename in filenames:
        shot = folder / filename
        if shot.resolve() != shot or not shot.is_file() or shot.stat().st_size > limit:
            raise ValueError("Missing, redirected or oversized baseline screenshot")
    return folder


def _verify_views(views: list[dict], folder: Path, filenames: list[str]) -> None:
    expected = [Path(filename).stem for filename in filenames]
    if [view.get("name") for view in views] != expected:
        raise ValueError("The runner did not return the requested views")
    for view, filename in zip(views, filenames):
        screenshot = folder / filename
        if not view.get("error") and not screenshot.is_file():
            view["error"] = "Screenshot missing"


def _report(
    result: dict, folder: Path, filenames: list[str], screen: Optional[Screen],
) -> dict:
    views = result.get("viewports", [])
    _verify_views(views, folder, filenames)
    completed = sum(not view.get("error") for view in views)
    total = sum(view["total"] for view in views)
    ok = completed == len(views)
    outcome = "findings" if total else "no-findings"
    if not ok:
        outcome = "partial" if completed else "blocked"
    report = {
        "kind": KIND, "ok": ok, "outcome": outcome, "total": total,
        "runId": folder.name, "media": f"$ZEROBOT_HOME/{state.state_relative(folder)}",
        "tool": result["tool"], "viewports": views,
    }
    if screen:
        if outcome == "no-findings":
            report["outcome"] = "needs-review"
        report["source"] = screen.source
        report["platform"] = screen.app or "mini-program"
        report["coverage"] = (
            "Screen pixels only: uniform content and optional baseline comparison. "
            "Verify the selected page and controls visually; "
            "no DOM, network or interaction checks."
        )
    return report


def _blocked(reason: str) -> dict:
    return {"kind": KIND, "ok": False, "outcome": "blocked", "error": reason}


def _prepare(workspace: Path, target: Union[WebPage, Screen], baseline: Optional[str]):
    screen = None if isinstance(target, WebPage) else target
    if screen is None:
        spec = target.request()
        filenames = [f"{view['name']}.png" for view in spec["viewports"]]
    else:
        screen.validate(workspace)
        spec = {}
        filenames = [screen.filename]
    root = _storage(workspace, standalone=screen is None or bool(screen.app))
    folder = root / state.new_run_id()
    if baseline is not None:
        limit = (16 if screen else 8) * 1024 * 1024
        spec["baselineDir"] = str(_baseline_dir(root, baseline, filenames, limit))
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    return spec, folder, filenames, screen


def run(
    workspace: Path, url: Union[str, WebPage, Screen], timeout: float, top: int,
    baseline: Optional[str],
) -> dict:
    if not 1 <= timeout <= 120 or not 1 <= top <= 500:
        raise ValueError("Use --timeout from 1 to 120 seconds and --top from 1 to 500")
    workspace = workspace.resolve()
    target = WebPage(url) if isinstance(url, str) else url
    spec, folder, filenames, screen = _prepare(workspace, target, baseline)
    spec.update(mode="ui", outDir=str(folder), timeoutMs=int(timeout * 1000), top=top)
    if screen:
        try:
            spec["screen"] = screen.acquire(workspace, folder, timeout)
        except RuntimeError as exc:
            return _blocked(str(exc))
    budget = 2 * len(filenames) * timeout + 15
    result, problem = capture.call_runner(spec, workspace, budget)
    if result is None or result.get("blocked"):
        reason = result["reason"] if result else problem
        return _blocked(reason)
    report = _report(result, folder, filenames, screen)
    if baseline is not None:
        report["baseline"] = baseline
    state.write_json_atomic(folder / "report.json", report)
    return report
