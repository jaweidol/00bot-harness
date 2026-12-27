"""Read-only counter-review and grouping of sanitized verification observations."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import BinaryIO, Optional

import work_queue

MAX_INPUT = 1024 * 1024


def read_input(stream: BinaryIO) -> dict:
    raw = stream.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ValueError("Expected at most 1 MiB of JSON")
    try:
        return work_queue._parse_json(raw, "observations")
    except ValueError:
        raise ValueError("Expected a JSON object with unique keys") from None


def _identifier(value: object) -> bool:
    return isinstance(value, str) and len(value) <= 128 and bool(work_queue.IDENTIFIER.fullmatch(value))


def suggest_lessons(payload: dict) -> dict:
    actions = {"context": "add-context", "routing": "fix-loading", "preference": "trial-skill-rule",
               "objective": "add-deterministic-check", "obsolete": "review-retirement"}
    corrections = payload.get("corrections")
    if not isinstance(corrections, list) or not 1 <= len(corrections) <= 2000:
        raise ValueError("Supply 1 to 2000 sanitized corrections")
    evidence = defaultdict(dict)
    for item in corrections:
        if not isinstance(item, dict) or set(item) != {"ruleId", "evidenceId", "cause"}:
            raise ValueError("Each correction needs ruleId, evidenceId and cause")
        rule, anchor, cause = item["ruleId"], item["evidenceId"], item["cause"]
        if not _identifier(rule) or not _identifier(anchor) or not isinstance(cause, str) or cause not in actions:
            raise ValueError("Invalid correction identifiers or cause")
        if evidence[rule].setdefault(anchor, cause) != cause:
            raise ValueError("Conflicting cause for one correction")
    proposals = []
    for rule, items in sorted(evidence.items()):
        if len(items) < 2:
            continue
        causes = set(items.values())
        action = actions[causes.pop()] if len(causes) == 1 else "clarify-cause"
        proposals.append({"ruleId": rule, "evidenceIds": sorted(items), "proposal": action})
    return {"proposals": proposals, "written": False, "needsApproval": bool(proposals)}


def challenge(report: dict, review: Optional[dict]) -> None:
    items = {row["challenge"]["id"]: row["challenge"] for row in report["findings"]}
    if review is not None:
        if not isinstance(review, dict) or set(review) != {"decisions"} or not isinstance(review["decisions"], list):
            raise ValueError("Expected a decisions array")
        reviewed = set()
        for decision in review["decisions"]:
            if not isinstance(decision, dict) or set(decision) != {"id", "verdict", "evidenceId"}:
                raise ValueError("Each decision needs id, verdict and evidenceId")
            key = decision["id"]
            if not _identifier(key) or key not in items or key in reviewed:
                raise ValueError("Unknown, stale or duplicate challenge id")
            if decision["verdict"] not in ("refuted", "survives", "unresolved") or not _identifier(decision["evidenceId"]):
                raise ValueError("Expected a counter-review verdict and a sanitized evidence identifier")
            items[key].update(decision)
            reviewed.add(key)
    counts = Counter(item["verdict"] for item in items.values())
    report["counterReview"] = {
        "source": "supplied" if review is not None else "pending",
        "refuted": counts["refuted"], "survives": counts["survives"],
        "unresolved": counts["unresolved"] + report["total"] - len(items),
        "independenceVerified": False, "projectCodeExecuted": False,
    }


def summarize(mode: str, payload: dict) -> dict:
    rows = payload.get("observations")
    if mode not in ("triage", "flaky") or not isinstance(rows, list) or not 1 <= len(rows) <= 2000:
        raise ValueError("Supply 1 to 2000 observations for triage or flaky")
    counts = defaultdict(Counter)
    groups = defaultdict(list)
    seen = set()
    ungrouped = blocked = 0
    for row in rows:
        if not isinstance(row, dict) or not all(_identifier(row.get(key)) for key in ("id", "cohort")):
            raise ValueError("Expected sanitized id and cohort identifiers")
        attempt, status, signature = row.get("attempt"), row.get("status"), row.get("signature")
        if type(attempt) is not int or attempt < 1 or status not in ("passed", "failed", "blocked"):
            raise ValueError("Each observation needs a positive attempt and passed, failed or blocked status")
        key = row["cohort"], row["id"], attempt
        if key in seen:
            raise ValueError("Duplicate attempt for the same check and cohort")
        seen.add(key)
        counts[key[:2]][status] += 1
        if status == "blocked":
            blocked += 1
        elif status == "failed":
            if signature is None:
                ungrouped += 1
            elif _identifier(signature):
                groups[key[0], signature].append({"id": key[1], "attempt": attempt})
            else:
                raise ValueError("Use sanitized failure signatures, not logs")
    report = {"kind": f"00bot-audit/{mode}", "samples": len(rows), "blocked": blocked}
    if mode == "triage":
        ordered = sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))
        return {**report, "ungroupedFailures": ungrouped, "rootCausesConfirmed": False,
                "groups": [{"cohort": cohort, "signature": signature, "members": members}
                           for (cohort, signature), members in ordered]}
    tests = []
    for (cohort, identifier), samples in sorted(counts.items()):
        passed, failed = samples["passed"], samples["failed"]
        if passed and failed:
            outcome = "flaky-candidate"
        elif passed + failed < 2:
            outcome = "insufficient"
        else:
            outcome = "repeated-failure" if failed else "no-failure-observed"
        tests.append({"cohort": cohort, "id": identifier, "passed": passed, "failed": failed,
                      "blocked": samples["blocked"], "outcome": outcome})
    return {**report, "checks": tests}
