"""
Human-facing CLI layer for 00bot-harness.

Everything here is offline and deterministic:
- readable terminal rendering for each command (raw JSON stays available via --json),
- "did you mean" suggestions and forgiving bot-id resolution,
- drafting a 4-part bot spec from a one-sentence description (`design --from`),
- an environment `doctor` that reports what works and what to do next.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional


# ---------------------------------------------------------------------------
# Terminal styling
# ---------------------------------------------------------------------------

def _color_enabled() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    return sys.stdout.isatty()


def _wrap(code: str) -> Callable[[str], str]:
    def apply(text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if _color_enabled() else text
    return apply


bold = _wrap("1")
dim = _wrap("2")
green = _wrap("32")
yellow = _wrap("33")
red = _wrap("31")
cyan = _wrap("36")


def mark(passed: Optional[bool]) -> str:
    if passed is None:
        return yellow("!")
    return green("✓") if passed else red("✗")


def truncate(text: str, width: int = 72) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: width - 1] + "…"


# ---------------------------------------------------------------------------
# Suggestions and bot-id resolution
# ---------------------------------------------------------------------------

class BotNotFoundError(LookupError):
    """Raised when a bot query matches nothing or is ambiguous."""


def suggest(word: str, choices: Iterable[str], limit: int = 3) -> List[str]:
    return difflib.get_close_matches(word, list(choices), n=limit, cutoff=0.5)


def resolve_bot_id(query: str, available: Iterable[str], slugify: Callable[[str], str]) -> str:
    """
    Resolve a user-typed bot reference to an existing bot id.
    Order: exact id, slugified name, unique prefix, unique substring.
    """
    ids = sorted(set(available))
    if query in ids:
        return query
    slug = slugify(query)
    if slug in ids:
        return slug

    # Fuzzy matching needs a few characters so a stray letter never silently picks a bot.
    matchers = (lambda i: i.startswith(slug), lambda i: slug in i) if len(slug) >= 3 else ()
    for matcher in matchers:
        hits = [i for i in ids if matcher(i)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise BotNotFoundError(f"'{query}' matches several bots: {', '.join(hits)}. Use the full id.")

    close = suggest(slug, ids)
    hint = f" Did you mean: {', '.join(close)}?" if close else ""
    listing = " Run `00bot list` to see the fleet." if ids else " The fleet is empty; run `00bot init` first."
    raise BotNotFoundError(f"No bot named '{query}'.{hint}{listing}")


# ---------------------------------------------------------------------------
# Smart drafting: one sentence -> 4-part bot spec
# ---------------------------------------------------------------------------

_LEAD_INS = re.compile(
    r"^(?:please\s+)?(?:(?:i|we)\s+(?:want|need|would like)\s+)?"
    r"(?:(?:a|an|the)\s+)?(?:bot|agent|assistant)?\s*(?:that|which|who|to)?\s*",
    re.IGNORECASE,
)

# verb stem -> (role noun, default voice, read_only)
_ROLES: List[tuple] = [
    (("watch", "monitor", "track", "scan", "poll"), "watcher", "Terse sentinel: one line per change, facts first", True),
    (("summar", "digest", "recap", "brief"), "digest", "Crisp editor: bullets, no preamble, newest first", True),
    (("triag", "sort", "label", "classif", "route"), "triager", "Calm dispatcher: names the bucket and the reason in one line", True),
    (("review", "audit", "check", "verify", "inspect", "lint"), "auditor", "Blunt reviewer: cites the exact line, states the fix", True),
    (("remind", "nudge", "follow up", "chase"), "nudger", "Friendly but brief: one reminder, one link, no guilt", True),
    (("draft", "write", "compose", "reply", "respond"), "drafter", "Plain-spoken writer: short sentences, the user's own tone", False),
    (("fix", "patch", "refactor", "implement", "repair"), "surgeon", "Surgical engineer: smallest diff, proves it with a test", False),
    (("schedul", "book", "plan"), "scheduler", "Efficient coordinator: proposes concrete times, never chats", False),
]

_SURFACES = [
    ("github", "GitHub"), ("gitlab", "GitLab"), ("pull request", "GitHub pull requests"), ("pr", "GitHub pull requests"),
    ("ci", "the CI pipeline"), ("slack", "Slack"), ("discord", "Discord"), ("gmail", "Gmail"), ("inbox", "the inbox"),
    ("email", "email"), ("jira", "Jira"), ("linear", "Linear"), ("calendar", "the calendar"), ("notion", "Notion"),
    ("rss", "RSS feeds"), ("x.com", "X"), ("twitter", "X"), ("reddit", "Reddit"), ("sentry", "Sentry"), ("repo", "the repository"),
]

_CODING_WORDS = ("code", "repo", "pull request", " pr", "pr ", "ci ", " ci", "test", "bug", "refactor", "commit", "build", "lint")
_SIDE_EFFECT_WORDS = ("send", "post", "publish", "email ", "reply", "merge", "deploy", "delete", "pay", "book", "push", "comment", "open issue", "file issue")
_TONES = ("terse", "friendly", "formal", "blunt", "playful", "calm", "concise", "warm", "dry", "witty")

_STOP = {
    "a", "an", "the", "and", "or", "of", "for", "to", "in", "on", "at", "my", "our", "me", "us", "with", "from",
    "every", "each", "new", "any", "all", "that", "this", "it", "its", "when", "whenever", "then", "into", "about",
    "daily", "weekly", "hourly", "morning", "evening", "night", "day", "week", "hour", "weekday", "weekdays",
}


def _first_sentence(text: str) -> str:
    parts = re.split(r"(?<=[.!?])\s+", text.strip(), maxsplit=1)
    return parts[0].strip().rstrip(".!?")


def _detect_schedule(text: str) -> Optional[Dict[str, str]]:
    t = text.lower()
    hour = 9
    m = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", t)
    minute = "0"
    if m:
        hour = int(m.group(1)) % 24
        minute = str(int(m.group(2))) if m.group(2) else "0"
        if m.group(3) == "pm" and hour < 12:
            hour += 12
        if m.group(3) == "am" and hour == 12:
            hour = 0
    days = {"monday": 1, "tuesday": 2, "wednesday": 3, "thursday": 4, "friday": 5, "saturday": 6, "sunday": 0}
    if re.search(r"\b(every|each)\s+hour\b|\bhourly\b", t):
        return {"cron": "0 * * * *", "label": "hourly"}
    for name, num in days.items():
        if re.search(rf"\b(every|each|on)\s+{name}s?\b", t):
            return {"cron": f"{minute} {hour} * * {num}", "label": f"every {name.title()} at {hour:02d}:{int(minute):02d}"}
    if re.search(r"\bweekdays?\b|\bevery\s+work(ing)?\s*day\b|\bbusiness days?\b", t):
        return {"cron": f"{minute} {hour} * * 1-5", "label": f"weekdays at {hour:02d}:{int(minute):02d}"}
    if re.search(r"\bweekly\b|\bevery\s+week\b", t):
        return {"cron": f"{minute} {hour} * * 1", "label": f"weekly on Monday at {hour:02d}:{int(minute):02d}"}
    if re.search(r"\bevening\b|\bnight(ly)?\b", t) and not m:
        hour = 18
    if re.search(r"\bdaily\b|\bevery\s+(day|morning|evening|night)\b|\beach\s+(day|morning)\b|\bnightly\b", t) or m:
        return {"cron": f"{minute} {hour} * * *", "label": f"daily at {hour:02d}:{int(minute):02d}"}
    return None


def _detect_event(text: str) -> Optional[str]:
    m = re.search(r"\b(?:when(?:ever)?|on(?: every| each)?|after)\s+(?:a |an |the )?(new\s+[\w\s-]{2,40}?|[\w-]+\s+(?:is|are)\s+[\w-]+|push|merge|deploy|release)\b", text, re.IGNORECASE)
    return m.group(1).strip() if m else None


def _explicit_anti_jobs(text: str) -> List[str]:
    found = []
    for m in re.finditer(r"\b(?:but\s+)?(?:never|don't|do not|must not|should not|not)\s+([a-z][^,.;]{3,60})", text, re.IGNORECASE):
        clause = m.group(1).strip()
        if clause.lower().startswith(("its job", "a bot")):
            continue
        found.append("Never " + clause)
    return found


def _strip_trailing_clauses(job: str) -> str:
    job = re.split(r",?\s+\b(?:but\s+)?(?:never|don't|do not|must not|should not)\b", job, maxsplit=1, flags=re.IGNORECASE)[0]
    return job.strip().rstrip(",;")


def draft_spec_from_description(text: str) -> Dict[str, Any]:
    """
    Turn a plain-language request into a 4-part rubric spec.
    Returns the spec plus `inferred`, a list of the guesses made, so the caller can show them for review.
    """
    raw = " ".join(text.split())
    if len(raw) < 8:
        raise ValueError("Describe the bot in at least one short sentence, e.g. \"summarize new GitHub issues every weekday morning\".")
    lower = f" {raw.lower()} "
    inferred: List[str] = []

    job = _strip_trailing_clauses(_LEAD_INS.sub("", _first_sentence(raw), count=1))
    job = job[:1].upper() + job[1:] if job else raw
    first_word = job.split()[0].lower() if job.split() else ""

    role = ("bot", "Direct operator: states the result first, no filler", True)
    for stems, noun, voice, read_only in _ROLES:
        if any(first_word.startswith(s) or f" {s}" in lower[:60] for s in stems):
            role = (noun, voice, read_only)
            break
    role_noun, default_voice, read_only = role

    surface = ""
    for needle, label in _SURFACES:
        if re.search(rf"(?<![\w.]){re.escape(needle)}(?![\w])", lower):
            surface = label
            break
    if surface:
        inferred.append(f"surface: {surface}")

    tone = next((t for t in _TONES if re.search(rf"\b{t}\b", lower)), None)
    voice = f"{tone.title()} and to the point: leads with the result" if tone else default_voice
    inferred.append(f"voice: {voice}")

    schedule = _detect_schedule(raw)
    event = None if schedule else _detect_event(raw)
    if schedule:
        wake = f"Cron schedule ({schedule['label']}, `{schedule['cron']}`)"
        cron = schedule["cron"]
    elif event:
        wake = f"Webhook event: {event}"
        cron = ""
    else:
        wake = "Chat: wakes when a user messages it directly"
        cron = ""
    inferred.append(f"wake: {wake}")

    is_coding = any(w in lower for w in _CODING_WORDS)
    needs_approval_card = (not read_only) or any(w in lower for w in _SIDE_EFFECT_WORDS)
    if is_coding:
        inferred.append("coding bot: poteto-mode bar applied")
    if needs_approval_card:
        inferred.append("side effects detected: approval card required")

    where = surface or "connected systems"
    anti_jobs = _explicit_anti_jobs(raw)
    if read_only:
        anti_jobs += [f"Editing, merging, or deleting anything on {where}", "Sending messages outside its own report channel"]
    else:
        anti_jobs += ["Acting on anything outside the stated job", "Executing side effects without an approval card"]
    anti_jobs.append("Making product or priority decisions for the user")
    seen = set()
    anti_jobs = [a for a in anti_jobs if not (a.lower() in seen or seen.add(a.lower()))]

    tokens = [w for w in re.findall(r"[a-z0-9]+", job.lower()) if w not in _STOP and len(w) > 1]
    obj = next((w for w in tokens[1:] if w not in {"github", "slack", "gmail"}), tokens[0] if tokens else "task")
    name = f"{obj} {role_noun}" if role_noun != "bot" else f"{obj} bot"
    inferred.insert(0, f"name: {name}")

    return {
        "name": name,
        "job": job,
        "anti_jobs": anti_jobs,
        "voice": voice,
        "wake": wake,
        "surface": surface,
        "cron": cron,
        "is_coding": is_coding,
        "needs_approval_card": needs_approval_card,
        "inferred": inferred,
    }


# ---------------------------------------------------------------------------
# Doctor
# ---------------------------------------------------------------------------

PROVIDER_ENV = {
    "openai": ["OPENAI_API_KEY"],
    "anthropic": ["ANTHROPIC_API_KEY"],
    "gemini": ["GEMINI_API_KEY"],
    "xai": ["XAI_API_KEY"],
}


def _check(cid: str, status: str, detail: str, fix: str = "") -> Dict[str, str]:
    return {"id": cid, "status": status, "detail": detail, "fix": fix}


def _tool_version(cmd: str) -> Optional[str]:
    path = shutil.which(cmd)
    if not path:
        return None
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=5)
        return (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr) else "installed"
    except (OSError, subprocess.TimeoutExpired):
        return "installed"


def run_doctor(base_dir: Path, agents_dir: Path, lint: Callable[[Dict[str, Any]], Dict[str, Any]]) -> Dict[str, Any]:
    """Offline environment and fleet health report. Reads env var names only, never values."""
    checks: List[Dict[str, str]] = []

    py = sys.version_info
    checks.append(_check(
        "python", "ok" if py >= (3, 9) else "fail", f"Python {py.major}.{py.minor}.{py.micro}",
        "" if py >= (3, 9) else "Install Python 3.9 or newer.",
    ))

    node = _tool_version("node")
    checks.append(_check("node", "ok" if node else "fail", node or "node not found on PATH",
                         "" if node else "Install Node.js 22.19+ to use `00bot gate`."))

    built = (base_dir / "dist" / "cli.js").exists()
    checks.append(_check("factgate_build", "ok" if built else "warn",
                         "FactGate CLI built" if built else "dist/cli.js missing",
                         "" if built else "Run `pnpm install && pnpm build` in the package root."))

    bots: List[Dict[str, Any]] = []
    if agents_dir.exists():
        for pf in sorted(agents_dir.glob("*/profile.json")):
            try:
                bots.append(json.loads(pf.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                checks.append(_check(f"profile:{pf.parent.name}", "fail", f"Unreadable profile: {pf.parent.name}/profile.json",
                                     "Fix or delete the corrupt profile."))
    if not bots:
        checks.append(_check("fleet", "warn", "No bots in the fleet yet", "Run `00bot init` to seed the sample fleet."))
    else:
        failing = [b.get("id", "?") for b in bots if not lint(b)["passed"]]
        checks.append(_check(
            "fleet", "warn" if failing else "ok",
            f"{len(bots)} bots, {len(bots) - len(failing)} pass the 4-part rubric"
            + (f"; failing: {', '.join(failing)}" if failing else ""),
            f"Run `00bot probe {failing[0]}` to see what to fix." if failing else "",
        ))

    configured = [p for p, names in PROVIDER_ENV.items() if any(os.environ.get(n) for n in names)]
    ollama = bool(shutil.which("ollama"))
    if ollama:
        configured.append("ollama (local)")
    checks.append(_check(
        "llm_providers", "ok" if configured else "warn",
        f"Live providers available: {', '.join(configured)}" if configured else "No LLM API keys found in the environment",
        "" if configured else "Optional: export OPENAI_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY, or XAI_API_KEY for `00bot run` and live probes.",
    ))

    agent_clis = [c for c in ("claude", "codex") if shutil.which(c)]
    checks.append(_check(
        "autopilot_runners", "ok" if agent_clis else "warn",
        f"Agent CLIs on PATH: {', '.join(agent_clis)}" if agent_clis else "No claude/codex CLI on PATH (autopilot can only run --runner verify-only)",
        "" if agent_clis else "Optional: install Claude Code or Codex for `00bot autopilot --runner claude|codex`.",
    ))

    fails = [c for c in checks if c["status"] == "fail"]
    next_steps = [c["fix"] for c in checks if c["fix"] and c["status"] != "ok"]
    if not next_steps:
        next_steps = ["00bot design --from \"<what the bot should do>\" --dry-run"]
    return {"ok": not fails, "checks": checks, "next_steps": next_steps}


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def _next(lines: List[str], steps: List[str]) -> None:
    if steps:
        lines.append("")
        lines.append(bold("Next"))
        lines.extend(f"  {cyan('$')} {s}" if s.startswith("00bot ") else f"  - {s}" for s in steps)


def _render_list(d: Dict[str, Any]) -> List[str]:
    bots = d.get("bots", [])
    if not bots:
        return ["Fleet is empty.", "", f"  {cyan('$')} 00bot init"]
    w = max(len(b["id"] or "") for b in bots)
    lines = [bold(f"Fleet ({d['fleet_count']} bots)"), ""]
    for b in bots:
        tags = []
        if b.get("is_coding"):
            tags.append("coding")
        if b.get("routines_count"):
            tags.append(f"{b['routines_count']} routine{'s' if b['routines_count'] != 1 else ''}")
        tag = dim(f" [{', '.join(tags)}]") if tags else ""
        lines.append(f"  {mark(b['rubric_passed'])} {b['id']:<{w}}  {dim(b['rubric_score'])}  {truncate(b['job'], 60)}{tag}")
    failing = [b["id"] for b in bots if not b["rubric_passed"]]
    _next(lines, [f"00bot probe {failing[0]}"] if failing else ["00bot doctor"])
    return lines


def _render_lint(lint: Dict[str, Any]) -> List[str]:
    lines = [bold(f"Rubric {lint['score']}")]
    for c in lint["checks"]:
        detail = "" if c["passed"] else dim(f" — {truncate(c['detail'], 70)}")
        lines.append(f"  {mark(c['passed'])} {c['name']}{detail}")
    return lines


def _render_probe(d: Dict[str, Any]) -> List[str]:
    verdict = green("PASS") if d["all_passed"] else red("FAIL")
    lines = [f"{bold(d.get('name') or d['bot_id'])} ({d['bot_id']})  {verdict}", ""]
    lines += _render_lint(d["lint"])
    lines += ["", bold(f"Probes {d['probes_passed']}/{d['probes_total']}")]
    for r in d["probe_results"]:
        lines.append(f"  {mark(r['passed'])} {r['probe_id']:<22} {dim(truncate(r['reason'], 60))}")
    for r in d.get("live_probe_results", []):
        lines.append(f"  {mark(r.get('passed'))} live:{r.get('probe_id', '?')}")
    if not d["all_passed"]:
        _next(lines, [f"00bot design --from \"<clearer one-sentence job>\" --name \"{d.get('name') or d['bot_id']}\" --dry-run"])
    else:
        _next(lines, [f"00bot export {d['bot_id']}"])
    return lines


def _render_design(d: Dict[str, Any]) -> List[str]:
    if d.get("status") == "draft":
        s = d["spec"]
        lines = [bold(f"Draft: {s['name']}") + dim("  (dry run, nothing written)"), ""]
        lines.append(f"  {bold('Job')}       {s['job']}")
        lines.append(f"  {bold('Not job')}   " + f"\n  {' ' * 10}".join(s["anti_jobs"]))
        lines.append(f"  {bold('Voice')}     {s['voice']}")
        lines.append(f"  {bold('Wake')}      {s['wake']}")
        if s.get("surface"):
            lines.append(f"  {bold('Surface')}   {s['surface']}")
        flags = [f for f, on in (("coding", s["is_coding"]), ("approval-card", s["needs_approval_card"])) if on]
        if flags:
            lines.append(f"  {bold('Flags')}     {', '.join(flags)}")
        for note in s.get("inferred", []):
            if note.startswith("warning:"):
                lines.append(f"  {yellow('!')} {note[len('warning: '):]}")
        lines += [""] + _render_lint(d["lint"])
        if d.get("quick_command"):
            _next(lines, [d["quick_command"]])
            lines.append(dim("  To change any part, pass --name/--job/--anti-job/--voice/--wake to override the draft."))
        else:
            _next(lines, [d["create_command"]])
        return lines
    v = d["verification"]
    ok = d["status"] == "created_and_verified"
    lines = [f"{mark(ok)} {bold(d['bot_id'])} {'created and verified' if ok else 'created with warnings'}",
             dim(f"  {d['profile_path']}")]
    if d.get("created_routines"):
        lines.append(dim(f"  routines: {', '.join(d['created_routines'])}"))
    lines += [""] + _render_lint(v["lint"])
    lines.append(f"{bold('Probes')} {v['probes_passed']}/{v['probes_total']}")
    _next(lines, [f"00bot probe {d['bot_id']}", f"00bot export {d['bot_id']}"])
    return lines


def _render_routine(d: Dict[str, Any]) -> List[str]:
    head = bold(f"Routine healthcheck: {d['routines_scanned']} routines across {d['bots_scanned']} bots")
    if d["silent"]:
        return [head, "", f"  {mark(True)} No waste found."]
    lines = [head, f"  {yellow(str(d['total_wakes_saved_per_week']))} wakes/week can be saved", ""]
    for f in d["flags"]:
        lines.append(f"  {mark(None)} {f['bot_id']}/{f['routine']}  {bold(f['flag'])}  {dim('saves ' + str(f['wakes_saved_per_week']) + '/wk')}")
        lines.append(dim(f"      {truncate(f['fix'], 80)}"))
    return lines


def _render_transcript(d: Dict[str, Any]) -> List[str]:
    lines = [bold(f"Transcript healthcheck: {d['bots_scanned']} bots, last {d['window_hours']}h")]
    if d["silent"] and not d["one_off_notes"]:
        return lines + ["", f"  {mark(True)} No repeated friction."]
    lines.append("")
    for p in d["proposals"]:
        cost = red(" high-cost") if p.get("high_cost") else ""
        lines.append(f"  {mark(None)} {bold(p['failure_type'])} x{p['count']}{cost}  {dim(', '.join(p.get('affected_bots', [])))}")
        lines.append(f"      {p['tag']}: {p['proposal']} {dim('— ' + truncate(p['recommended_fix'], 60))}")
        if p.get("sample_evidence"):
            lines.append(dim(f"      {truncate(p['sample_evidence'], 90)}"))
    if d["one_off_notes"]:
        lines.append(dim(f"  {len(d['one_off_notes'])} one-off note(s) below the proposal threshold"))
    return lines


def _render_lessons(d: Dict[str, Any]) -> List[str]:
    if "written" in d:
        return [json.dumps(d, indent=2, ensure_ascii=False)]
    if "lessons" in d:
        rows = d["lessons"]
        if not rows:
            return ["No lessons recorded yet.", "", f"  {cyan('$')} 00bot lessons --add-rule \"<rule>\" --bot <id>"]
        lines = [bold(f"Lessons ({len(rows)})")]
        for r in rows:
            status = r.get("status", "?")
            badge = green(status) if status == "KEEP" else yellow(status)
            lines.append(f"  {badge:<6} {truncate(r.get('rule', ''), 70)}  {dim(r.get('bot', ''))}")
        return lines
    return [f"{mark(True)} {d.get('action', 'recorded')}: {d.get('rule', '')}", dim(f"  {d.get('ledger', '')}")]


def _render_export(d: Dict[str, Any]) -> List[str]:
    lines = [bold("Exported")]
    for k, v in d.items():
        lines.append(f"  {k:<28} {dim(str(v))}")
    return lines


def _render_init(d: Dict[str, Any]) -> List[str]:
    lines = [f"{mark(True)} Harness initialized at {dim(d['fleet_dir'])}"]
    if d.get("seeded_bots"):
        lines.append(f"  seeded: {', '.join(d['seeded_bots'])}")
    _next(lines, ["00bot list", "00bot doctor"])
    return lines


def _render_doctor(d: Dict[str, Any]) -> List[str]:
    icon = {"ok": mark(True), "warn": mark(None), "fail": mark(False)}
    lines = [bold("00bot doctor"), ""]
    for c in d["checks"]:
        lines.append(f"  {icon[c['status']]} {c['id']:<18} {c['detail']}")
    _next(lines, d["next_steps"])
    return lines


def _render_run(d: Dict[str, Any]) -> List[str]:
    if d.get("silent"):
        return [dim("<silent: nothing worth saying>")]
    text = d.get("text") or d.get("output") or d.get("reply") or ""
    lines = [text] if text else []
    for call in d.get("tool_calls", []) or []:
        lines.append(dim(f"[tool] {json.dumps(call, ensure_ascii=False)}"))
    return lines or [json.dumps(d, indent=2, ensure_ascii=False)]


RENDERERS: Dict[str, Callable[[Dict[str, Any]], List[str]]] = {
    "list": _render_list,
    "probe": _render_probe,
    "design": _render_design,
    "routine-check": _render_routine,
    "transcript-check": _render_transcript,
    "lessons": _render_lessons,
    "export": _render_export,
    "init": _render_init,
    "doctor": _render_doctor,
    "run": _render_run,
}


def _render_ui_view(view: Dict[str, Any]) -> List[str]:
    label = f"{view['name']} {view['width']}x{view['height']}"
    summary = f"  {bold(label)}  candidates={view['total']}"
    if "blockedRequests" in view:
        summary += f"  blocked requests={view['blockedRequests']}"
    lines = [summary]
    if "error" in view:
        lines.append(red(f"    {view['error']}"))
    if "timings" in view:
        timings = view["timings"]
        load = timings["loadMs"]
        paint = timings["firstContentfulPaintMs"]
        total = f"{load} ms" if load is not None else "n/a"
        fcp = f"{paint} ms" if paint is not None else "n/a"
        lines.append(f"    Load: {total}  FCP: {fcp}")
    if view.get("busyAtSample"):
        lines.append(yellow("    Network still active; late changes may be missing."))
    if "changedPixels" in view:
        lines.append(f"    Changed pixels: {view['changedPixels']}")
    for item in view["findings"]:
        lines.append(f"    {cyan(item['rule'])}: {item['message']}")
        lines.append(f"      {item['suggestion']}")
    shown = len(view["findings"])
    if view["total"] > shown:
        lines.append(f"    Showing {shown} of {view['total']}; increase --top.")
    return lines


def _render_ui_audit(data: Dict[str, Any]) -> List[str]:
    if "usage" in data:
        return [data["usage"]]
    if "error" in data:
        return [red(f"UI audit {data['outcome']}: {data['error']}")]
    lines = [
        f"{bold('UI audit')}  {data['outcome']}  candidates={data['total']}  "
        f"run={data['runId']}",
        f"  Screenshots and report.json: {data['media']}",
        "  Default ZEROBOT_HOME: ~/.00bot",
    ]
    if data.get("baseline"):
        lines.append(f"  Baseline: {data['baseline']}")
    if data.get("coverage"):
        lines.append(f"  {data['coverage']}")
    for view in data["viewports"]:
        lines.extend(_render_ui_view(view))
    return lines


def _render_image_audit(data: Dict[str, Any]) -> List[str]:
    if "error" in data:
        return [red(f"Image review: {data['error']}")]
    review = data["review"]
    lines = [
        f"{bold('Image review')}  {review['mode']}  {data['outcome']}",
        f"  {data['boundary']}",
    ]
    for role in ("before", "target"):
        if role in data:
            image = data[role]
            lines.append(
                f"  {role}: {image['path']}  {image['width']}x{image['height']}  "
                f"SHA-256 {image['sha256']}"
            )
    for name, question in data["questions"].items():
        check = review["checks"][name]
        lines.append(f"  {name} [{check['status']}]: {check['evidence'] or question}")
    if data["outcome"] == "needs-review":
        lines.append(
            "  Use --json for the review template. After visual inspection, "
            "pass only review to --review-stdin."
        )
    return lines


def _render_audit(data: Dict[str, Any]) -> List[str]:
    if data.get("kind") == "00bot-audit/ui-report":
        return _render_ui_audit(data)
    if data.get("kind") == "00bot-audit/image-report":
        return _render_image_audit(data)
    if data.get("kind") == "00bot-audit/bug-report":
        if "error" in data:
            return [red(f"Bug scan: {data['error']}")]
        scope = data["scope"]
        lines = [
            f"{bold('Bug scan')}  files={scope['filesScanned']}  candidates={data['total']}  scope={scope['target']}",
            "  Static signals only. No project code executed; no bugs confirmed.",
        ]
        if scope.get("diffBase"):
            lines.append(f"  Changed files vs tree {scope['diffBase'][:12]}")
        if "counterReview" in data:
            review = data["counterReview"]
            lines.append(f"  Counter-review ({review['source']}): refuted={review['refuted']} "
                         f"survives={review['survives']} unresolved={review['unresolved']}")
        if data["gaps"]:
            lines.append(yellow("  Coverage gaps: " + ", ".join(f"{key}={count}" for key, count in data["gaps"].items())))
        for row in data["findings"]:
            related = f" (also line {row['relatedLine']})" if "relatedLine" in row else ""
            lines.extend([
                f"  {bold(row['file'])}:{row['line']}{related}  {cyan(row['rule'])}",
                f"    {row['message']}",
                f"    Verify: {row['verify']}",
            ])
            if "challenge" in row:
                item = row["challenge"]
                lines.append(f"    Challenge ({item['verdict']}): {item['question']}")
        if data["total"] > len(data["findings"]):
            lines.append(f"  Showing {len(data['findings'])} of {data['total']}; narrow --target or increase --top.")
        return lines
    if data.get("kind") == "00bot-copy/tone-report":
        scope = data.get("scope", {})
        counts = data.get("counts", {})
        levels = counts.get("byLevel", {})
        lines = [
            f"{bold('Tone Report')}  files={scope.get('fileCount', 0)}  "
            f"cjk={scope.get('cjkChars', 0)}  paragraphs={scope.get('proseParagraphs', 0)}  "
            f"sentences={scope.get('proseSentences', 0)}",
            f"  signals: total={counts.get('total', 0)}  focus={levels.get('focus', 0)}  "
            f"review={levels.get('review', 0)}  info={levels.get('info', 0)}",
        ]
        if scope.get("shortText"):
            lines.append("  short text: statistical rhythm and density findings are skipped")
        findings = data.get("findings", [])
        total = int(counts.get("total", len(findings)))
        level_labels = {"focus": "FOCUS", "review": "REVIEW", "info": "INFO"}
        if findings:
            lines.append("")
            for finding in findings[:12]:
                location = f"{finding.get('file', '?')}:{finding.get('line', 1)}"
                lines.append(
                    f"  {level_labels.get(finding.get('level', ''), 'INFO'):<6} "
                    f"{bold(finding.get('label', ''))}  {dim(location)}"
                )
                lines.append(f"         {truncate(finding.get('excerpt', ''), 100)}")
                lines.append(f"         {dim('复核:')} {truncate(finding.get('suggestion', ''), 120)}")
            if total > 12:
                lines.append(f"  … 另有 {total - 12} 条，使用 --json 查看完整报告")
        comparison = data.get("comparison")
        if isinstance(comparison, dict):
            total = comparison.get("total", {})
            compared_scope = comparison.get("scope", {})
            validity = comparison.get("validity", {})
            structure = comparison.get("structure", {})
            lines.extend([
                "",
                f"  before/after: {total.get('before', 0)} → {total.get('after', 0)} "
                f"({total.get('delta', 0):+d})",
            ])
            if isinstance(validity, dict) and validity.get("level"):
                lines.append(f"  comparability: {validity.get('level')}")
            if compared_scope and compared_scope.get("fileSetKnown") is False:
                lines.append("  warning: the two scans' file sets cannot be confirmed")
            elif compared_scope and not compared_scope.get("sameFiles", True):
                lines.append("  warning: the two scans covered different file sets")
            changed_structure = [
                row
                for row in (structure.get("lineMix", []) if isinstance(structure, dict) else [])
                if isinstance(row, dict) and row.get("delta", 0) != 0
            ]
            if changed_structure:
                summary = ", ".join(
                    f"{row.get('label', row.get('key', ''))} {row.get('delta', 0):+d}"
                    for row in changed_structure[:4]
                )
                lines.append(f"  warning: structure changed ({summary})")
            for metric in comparison.get("metrics", []):
                delta = metric.get("delta")
                if isinstance(delta, (int, float)) and abs(delta) > 0.0005:
                    lines.append(
                        f"    {metric.get('label', '')}: {metric.get('before')} → "
                        f"{metric.get('after')} ({delta:+g})"
                    )
        return lines
    if "audit_subcommands" in data:
        rec = data.get("recommended", {})
        lines = [
            f"{bold('00bot-audit & 00bot-copy Menu')}  {dim(data.get('workspace', ''))}",
            f"  Recommended 00bot-audit: {cyan(', '.join(rec.get('00bot_audit', [])))}",
            f"  Recommended 00bot-copy:  {cyan(', '.join(rec.get('00bot_copy', [])))}",
            "",
            bold("  00bot-audit subcommands:"),
        ]
        for item in data["audit_subcommands"]:
            lines.append(f"    {item['subcommand']:<12} [{item['mode']}] {truncate(item['domain'], 64)}")
        lines.append("")
        lines.append(bold("  00bot-copy subcommands:"))
        for item in data.get("copy_subcommands", []):
            lines.append(f"    {item['subcommand']:<12} [{item['mode']}] {truncate(item['domain'], 64)}")
        return lines
    if "checked_skills" in data:
        ok = bool(data.get("ok"))
        lines = [
            f"{mark(ok)} {bold('Governance Check')}  skills={len(data.get('checked_skills', []))}  "
            f"sidecars={len(data.get('checked_sidecars', []))}  designs={len(data.get('checked_design_json', []))}  "
            f"docs={len(data.get('checked_markdown_files', []))}  "
            f"errors={len(data.get('errors', []))}  warnings={len(data.get('warnings', []))}"
        ]
        for prefix, hits in data.get("scope", {}).get("exclude_hits", {}).items():
            lines.append(f"  Excluded {prefix}: {hits} matching entries")
        for path, metrics in data.get("design_json_metrics", {}).items():
            lines.append(f"  {path}: " + "  ".join(f"{key}={value}" for key, value in metrics.items()))
        for err in data.get("errors", []):
            lines.append(f"  {red('ERROR')} {err}")
        for warn in data.get("warnings", []):
            lines.append(f"  {yellow('WARN')}  {warn}")
        return lines
    if "summary" in data and "size_buckets" in data:
        s = data["summary"]
        lines = [
            f"{mark(bool(data.get('ok')))} {bold('Artifact Probe')}  "
            f"entries={s.get('entries_visited')}  logical_files={s.get('logical_files')}  "
            f"bytes={s.get('logical_bytes')}"
        ]
        return lines
    return [json.dumps(data, indent=2, ensure_ascii=False)]


RENDERERS["audit"] = _render_audit


def _dispatch_line(dispatch: Dict[str, Any]) -> str:
    review = " + independent review" if dispatch["independentReview"] else ""
    return f"{dispatch['mode']} ({dispatch['reason']})  max parallel builders: {dispatch['jobs']}{review}"


def _render_auto(data: Dict[str, Any]) -> List[str]:
    lines = [bold(f"00bot auto: {data['outcome']}")]
    dispatch = data.get("dispatch")
    if dispatch:
        lines.append(_dispatch_line(dispatch))
    if data.get("skillId"):
        lines.append(f"{data['skillId']}/{data['routeId'] or 'menu'}  {data.get('level') or ''}".rstrip())
    if data.get("reason"):
        lines.append(data["reason"])
    if data["outcome"] == "preview":
        lines.append("Preview only. No model calls or edits.")
        if dispatch["mode"] == "factory":
            lines.append("With approval: --execute --runner codex|claude --verify COMMAND --max-tokens N")
        elif dispatch["mode"] == "host":
            lines.append("Keep the change in the current session. No delegated run needed.")
    for iteration in data.get("iterations", []):
        batches = " → ".join(" + ".join(batch) for batch in iteration["batches"])
        lines.append(f"{iteration['status']}: {batches or 'no builders'}")
    if data.get("record"):
        lines.append(f"Tokens: {data['usage']['totalTokens']}  Record: {data['record']}")
    if data.get("candidateCommit"):
        lines.append(f"Local candidate: {data['branch']}  {data['candidateCommit']}")
    return lines


def _render_skills(data: Dict[str, Any]) -> List[str]:
    if "skills" in data and "contentLoaded" in data:
        lines = [
            bold(f"Skills ({len(data.get('skills', []))})  {dim('lightweight catalog')}"),
            "",
        ]
        for skill in data.get("skills", []):
            routes = ", ".join(skill.get("subcommands", []))
            lines.append(f"  {cyan(skill.get('id', '?')):<16} {truncate(routes, 84)}")
        lines.extend([
            "",
            dim("Run: 00bot skills route --task \"...\""),
            dim("Load: 00bot skills context --task \"...\" --max-chars 4200"),
        ])
        return lines
    routing = data.get("routing", data)
    selected = routing.get("selected") or {}
    decision = routing.get("decision", data.get("decision", "none"))
    lines = [bold(f"Skill route: {decision}")]
    if selected:
        lines.append(
            f"  {cyan(selected.get('skillId', '?'))}/{selected.get('routeId', 'menu')}  "
            f"{dim(selected.get('mode', ''))}"
        )
        if selected.get("references"):
            lines.append(f"  references: {', '.join(selected['references'])}")
        if selected.get("workflow"):
            workflow = selected["workflow"]
            lines.append(f"  {workflow['level']}: {' → '.join(workflow['steps'])}")
            if workflow.get("dispatch"):
                lines.append(f"  {_dispatch_line(workflow['dispatch'])}")
    candidates = routing.get("candidates", [])
    if candidates and decision != "selected":
        lines.append(f"  candidates: {', '.join(item.get('skillId', '?') + '/' + (item.get('routeId') or 'menu') for item in candidates)}")
    if data.get("text"):
        lines.extend([
            "",
            bold("Bounded capsule"),
            data["text"],
            "",
            dim(
                f"chars={data.get('chars')} saved={data.get('savedChars', 0)} "
                f"estimatedTokens={data.get('estimatedTokens')} ({data.get('estimatedTokenMethod')})"
            ),
        ])
    return lines


RENDERERS["skills"] = _render_skills
RENDERERS["auto"] = _render_auto


def render(cmd: str, data: Dict[str, Any]) -> str:
    renderer = RENDERERS.get(cmd)
    if renderer is None:
        return json.dumps(data, indent=2, ensure_ascii=False)
    try:
        return "\n".join(renderer(data))
    except (KeyError, TypeError, ValueError):
        # Never hide data because a renderer met an unexpected shape.
        return json.dumps(data, indent=2, ensure_ascii=False)
