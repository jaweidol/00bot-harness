"""Draft FactGate acceptance evidence from requirement ids and real test runs.

The draft never becomes a fact on its own. It is written next to the manifest as
`evidence.draft.json` plus a readable report, and the version record is never touched. A person
(or a reviewed factory change) promotes it to `evidence.json` after checking the mapping.

Tests are linked to requirements in three ways, strongest first:
  mapped    `.factgate/acceptance/<version>/map.json`: {"requirement-id": ["test_module.Class.test_name"]}
  declared  a test docstring line such as `Covers: verify-argv, run-limits`
  suggested every word of the requirement id appears in the test name or docstring (a guess to confirm)
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

VERSION = re.compile(r"^v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)$")
REQUIREMENT_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
HEADING = re.compile(r"^##\s+([a-z0-9]+(?:-[a-z0-9]+)*)\s*$", re.MULTILINE)
DECLARED = re.compile(r"^\s*(?:(?://+|/\*+|\*)\s*)?(?:Covers|Requirements?):\s*([a-z0-9, -]+)", re.IGNORECASE | re.MULTILINE)
RESULT = re.compile(r"^(test\w*) \(([\w.]+)\)(?: \.\.\.|\n.*?\.\.\.) (ok|FAIL|ERROR|skipped.*?|expected failure)$",
                    re.MULTILINE)
JS_TEST = re.compile(
    r"""(?:(?://[^\n]*\n|/\*[\s\S]*?\*/\s*)*)\b(?:it|test)(?:\.only|\.skip)?\s*\(\s*(['"`])((?:\\.|(?!\1).)+)\1""",
    re.MULTILINE,
)
NODE_TAP_RESULT = re.compile(r"^(ok|not ok)\s+\d+\s+-\s+(.+?)(?:\s+#\s*(SKIP|TODO).*)?$", re.MULTILINE)
SOURCE_RANK = {"mapped": 0, "declared": 1, "suggested": 2}


def _inside(workspace: Path, relative: str) -> Path:
    path = (workspace / relative).resolve()
    if Path(relative).is_absolute() or not path.is_relative_to(workspace):
        raise ValueError(f"path must stay inside the project: {relative}")
    return path


def requirements(workspace: Path, version: str) -> List[Dict[str, str]]:
    """Read `## requirement-id` sections from the version's product requirement documents."""
    record = json.loads(_inside(workspace, f".factgate/versions/{version}.json").read_text(encoding="utf-8"))
    found: List[Dict[str, str]] = []
    for document in record.get("documents", []):
        ref = document.get("ref", "")
        if document.get("type") != "product-requirement" or not ref or re.match(r"https?://", ref):
            continue
        text = _inside(workspace, ref).read_text(encoding="utf-8")
        matches = list(HEADING.finditer(text))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            body = " ".join(text[match.end():end].split())
            first = re.split(r"(?<=[.!?])\s", body, maxsplit=1)[0] if body else match.group(1).replace("-", " ")
            found.append({"id": match.group(1), "documentId": document["id"], "description": first[:300]})
    if not found:
        raise ValueError(f"{version} has no `## requirement-id` sections in its product requirement documents")
    return found


def collect_tests(test_dir: Path, workspace: Optional[Path] = None) -> List[Dict[str, object]]:
    tests = []
    for path in sorted(test_dir.glob("test_*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, ValueError):
            continue
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test"):
                    doc = ast.get_docstring(item) or ""
                    declared = {rid.strip() for match in DECLARED.findall(doc) for rid in match.split(",") if rid.strip()}
                    tests.append({
                        "id": f"{path.stem}.{node.name}.{item.name}",
                        "kind": "python",
                        "file": path,
                        "text": f"{item.name} {doc}".lower().replace("_", " "),
                        "declared": declared,
                    })
    base = workspace.resolve() if workspace is not None else test_dir.resolve()
    js_patterns = ("*.test.ts", "*.spec.ts", "*.test.js", "*.spec.js", "*.test.mjs")
    js_files = sorted({p for pattern in js_patterns for p in test_dir.rglob(pattern) if p.is_file()})
    for path in js_files:
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rel = path.resolve().relative_to(base).as_posix()
        for match in JS_TEST.finditer(source):
            block = match.group(0)
            title = match.group(2).strip()
            declared = {
                rid.strip().rstrip("*/").strip()
                for found in DECLARED.findall(block)
                for rid in found.split(",")
                if rid.strip().rstrip("*/").strip()
            }
            tests.append({
                "id": f"{rel}::{title}",
                "kind": "js",
                "file": rel,
                "title": title,
                "text": f"{Path(rel).stem} {title}".lower().replace("_", " ").replace("-", " "),
                "declared": declared,
            })
    return tests


def _suggested(requirement_id: str, text: str) -> bool:
    words = [word for word in requirement_id.split("-") if len(word) >= 3]
    return bool(words) and all(re.search(r"\b" + re.escape(word[:5]), text) for word in words)


def link(workspace: Path, version: str, reqs: List[Dict[str, str]], tests: List[Dict[str, object]]) -> Dict[str, Dict[str, str]]:
    """Return {requirement id: {test id: source}} using the strongest available source per pair."""
    links: Dict[str, Dict[str, str]] = {req["id"]: {} for req in reqs}
    known = {str(test["id"]) for test in tests}

    def add(rid: str, tid: str, source: str) -> None:
        current = links[rid].get(tid)
        if current is None or SOURCE_RANK[source] < SOURCE_RANK[current]:
            links[rid][tid] = source

    map_path = _inside(workspace, f".factgate/acceptance/{version}/map.json")
    if map_path.is_file():
        mapping = json.loads(map_path.read_text(encoding="utf-8"))
        if not isinstance(mapping, dict):
            raise ValueError("map.json must be an object of requirement id to test ids")
        for rid, tids in mapping.items():
            if rid not in links or not isinstance(tids, list):
                raise ValueError(f"map.json: unknown requirement or invalid test list for {rid!r}")
            for tid in tids:
                if tid not in known:
                    raise ValueError(f"map.json: test {tid!r} was not found")
                add(rid, tid, "mapped")
    for test in tests:
        for rid in links:
            if rid in test["declared"]:
                add(rid, str(test["id"]), "declared")
    # A requirement that already has mapped or declared links keeps only those: name-based guesses
    # would add unrelated tests (and their failures) to a mapping a person has already confirmed.
    for test in tests:
        for rid in links:
            if not any(source != "suggested" for source in links[rid].values()) and _suggested(rid, str(test["text"])):
                add(rid, str(test["id"]), "suggested")
    return links


def _run_js_tests(workspace: Path, js_ids: List[str], timeout: float) -> Dict[str, str]:
    if not js_ids:
        return {}
    files = sorted({tid.split("::", 1)[0] for tid in js_ids})
    has_vitest = (workspace / "node_modules" / ".bin" / "vitest").exists()
    results: Dict[str, str] = {}
    if has_vitest:
        cmd = ["pnpm", "vitest", "run", "--reporter=json", *files] if (workspace / "pnpm-lock.yaml").exists() else [
            str(workspace / "node_modules" / ".bin" / "vitest"), "run", "--reporter=json", *files
        ]
        proc = subprocess.run(
            cmd, cwd=workspace, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, timeout=timeout, shell=False,
        )
        raw = proc.stdout.strip()
        start = raw.find("{")
        if start >= 0:
            try:
                report = json.loads(raw[start:])
                for suite in report.get("testResults", []):
                    suite_name = Path(suite.get("name", "")).resolve()
                    try:
                        rel = suite_name.relative_to(workspace.resolve()).as_posix()
                    except ValueError:
                        continue
                    for assertion in suite.get("assertionResults", []):
                        title = assertion.get("title", "")
                        st = assertion.get("status", "")
                        mapped = "pass" if st == "passed" else ("skipped" if st in ("skipped", "pending", "todo") else "fail")
                        results[f"{rel}::{title}"] = mapped
            except ValueError:
                pass
        return results

    js_only = [f for f in files if f.endswith((".js", ".mjs"))]
    for rel in js_only:
        proc = subprocess.run(
            ["node", "--test", "--test-reporter=tap", rel], cwd=workspace, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout, shell=False,
        )
        for outcome, title, directive in NODE_TAP_RESULT.findall(proc.stdout):
            status = "skipped" if directive else ("pass" if outcome == "ok" else "fail")
            results[f"{rel}::{title.strip()}"] = status
    return results


def run_tests(workspace: Path, test_dir: Path, test_ids: List[str], timeout: float) -> Dict[str, str]:
    """Run selected Python unittest and JS/TS test ids once and return pass, fail or skipped for each."""
    if not test_ids:
        return {}
    py_ids = [tid for tid in test_ids if "::" not in tid]
    js_ids = [tid for tid in test_ids if "::" in tid]
    results: Dict[str, str] = {}
    if py_ids:
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(test_dir), os.environ.get("PYTHONPATH", "")]))}
        process = subprocess.run(
            [sys.executable, "-m", "unittest", "-v", *sorted(py_ids)], cwd=workspace, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout,
        )
        for name, owner, outcome in RESULT.findall(process.stdout):
            owner = owner if owner.endswith("." + name) else f"{owner}.{name}"
            results[owner] = "pass" if outcome in ("ok", "expected failure") else (
                "skipped" if outcome.startswith("skipped") else "fail")
    if js_ids:
        results.update(_run_js_tests(workspace, js_ids, timeout))
    return results


def draft(workspace: Path, version: str, *, run: bool = False, tests: str = "tests/python",
          timeout: float = 900.0) -> Dict[str, object]:
    workspace = Path(workspace).resolve()
    if not VERSION.match(version):
        raise ValueError("--version must look like v1.2.3")
    test_dir = _inside(workspace, tests)
    reqs = requirements(workspace, version)
    found = collect_tests(test_dir, workspace=workspace) if test_dir.is_dir() else []
    links = link(workspace, version, reqs, found)
    selected = sorted({tid for tids in links.values() for tid in tids})
    results = run_tests(workspace, test_dir, selected, timeout) if run else {}
    folder = f".factgate/acceptance/{version}"
    report_ref = f"{folder}/draft-report.md"
    cases, requirement_rows, lines = [], [], []
    for req in reqs:
        rid, tids = req["id"], links[req["id"]]
        statuses = [results.get(tid, "not run") for tid in tids]
        if not tids:
            status, note = "blocked", "No test is linked to this requirement yet."
        elif not run:
            status, note = "skipped", "Draft without a test run. Rerun with --run."
        elif "fail" in statuses or "not run" in statuses:
            status, note = "fail", "At least one linked test failed or did not report."
        elif all(value == "skipped" for value in statuses):
            status, note = "skipped", "Every linked test was skipped."
        else:
            status, note = "pass", "Every linked test passed."
        if any(source == "suggested" for source in tids.values()):
            note += " Some links are name-based suggestions; confirm them in map.json or a `Covers:` docstring line."
        case_id = f"{rid}-acceptance"
        cases.append({"id": case_id, "title": req["description"][:120] or rid, "status": status,
                      "evidence": [report_ref], "note": note})
        requirement_rows.append({"id": rid, "description": req["description"] or rid, "caseIds": [case_id],
                                 "documentId": req["documentId"]})
        lines.append(f"## {rid}\n\n{req['description']}\n\nDraft status: **{status}**. {note}\n")
        lines.extend(f"- `{tid}` ({source}): {results.get(tid, 'not run')}" for tid, source in sorted(tids.items()))
        lines.append("")
    documents: Dict[str, List[str]] = {}
    for row in requirement_rows:
        documents.setdefault(row.pop("documentId"), []).append(row["id"])
    manifest = {
        "schemaVersion": 1, "version": version,
        "documents": [{"documentId": key, "requirementIds": value} for key, value in documents.items()],
        "requirements": requirement_rows, "cases": cases,
    }
    target = _inside(workspace, folder)
    target.mkdir(parents=True, exist_ok=True)
    header = (f"# Acceptance draft for {version}\n\nGenerated by `00bot acceptance draft`. This is a draft, not "
              "accepted evidence. Confirm each link, then promote `evidence.draft.json` to `evidence.json` "
              "and set the version's acceptance status yourself.\n\n")
    (target / "draft-report.md").write_text(header + "\n".join(lines), encoding="utf-8")
    (target / "evidence.draft.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    counts: Dict[str, int] = {}
    for case in cases:
        counts[case["status"]] = counts.get(case["status"], 0) + 1
    return {
        "version": version, "requirements": len(reqs), "linkedTests": len(selected), "ran": run,
        "caseStatus": counts, "unlinked": [req["id"] for req in reqs if not links[req["id"]]],
        "draft": f"{folder}/evidence.draft.json", "report": report_ref,
    }


def promote(workspace: Path, version: str) -> Dict[str, object]:
    """Promote a passing `evidence.draft.json` to canonical `evidence.json` and update the version record."""
    import factgate_bridge

    workspace = Path(workspace).resolve()
    if not VERSION.match(version):
        raise ValueError("--version must look like v1.2.3")
    folder = f".factgate/acceptance/{version}"
    draft_path = _inside(workspace, f"{folder}/evidence.draft.json")
    draft_report_path = _inside(workspace, f"{folder}/draft-report.md")
    version_path = _inside(workspace, f".factgate/versions/{version}.json")
    if not draft_path.is_file():
        raise FileNotFoundError(f"Acceptance draft not found: {folder}/evidence.draft.json")
    manifest = json.loads(draft_path.read_text(encoding="utf-8"))
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("Acceptance draft contains no test cases")
    non_passing = [c.get("id", "?") for c in cases if not isinstance(c, dict) or c.get("status") != "pass"]
    if non_passing:
        raise ValueError(
            f"Cannot promote acceptance draft with non-passing cases: {', '.join(map(str, non_passing[:8]))}"
        )
    evidence_rel = f"{folder}/evidence.json"
    report_rel = f"{folder}/report.md"
    if draft_report_path.is_file():
        report_text = draft_report_path.read_text(encoding="utf-8").replace(
            "# Acceptance draft for ", "# Acceptance report for "
        )
        _inside(workspace, report_rel).write_text(report_text, encoding="utf-8")
    promoted_cases = []
    for case in cases:
        ev = [report_rel if ref == f"{folder}/draft-report.md" else ref for ref in case.get("evidence", [])]
        promoted_cases.append({**case, "evidence": ev})
    promoted_manifest = {**manifest, "cases": promoted_cases}
    _inside(workspace, evidence_rel).write_text(json.dumps(promoted_manifest, indent=2) + "\n", encoding="utf-8")
    version_record = json.loads(version_path.read_text(encoding="utf-8"))
    version_record["acceptance"] = {
        "status": "passed",
        "evidence": evidence_rel,
        **({"report": report_rel} if draft_report_path.is_file() else {}),
    }
    version_path.write_text(json.dumps(version_record, indent=2) + "\n", encoding="utf-8")
    validation = None
    if factgate_bridge.project_config_path(workspace) is not None:
        validation = factgate_bridge.check_workspace_factgate(workspace)
    return {
        "version": version,
        "promoted": True,
        "cases": len(promoted_cases),
        "evidence": evidence_rel,
        "report": report_rel if draft_report_path.is_file() else None,
        "factgateOk": validation.get("ok") if isinstance(validation, dict) else None,
    }
