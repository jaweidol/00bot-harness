import assert from "node:assert/strict";
import test from "node:test";

import { classifyFiles, parseNameStatus, planScope } from "./ci-scope.mjs";

const pull = { event: "pull_request", ref: "refs/pull/1/merge" };

test("documentation-only changes use the lightweight lane", () => {
  const result = classifyFiles(["README.zh-CN.md", "docs/architecture.md"]);
  assert.equal(result.full, false);
  assert.equal(result.docs, true);
  assert.equal(result.sensitive, true);
  assert.equal(result.python, false);
  assert.equal(result.factgate, false);
  assert.equal(result.package, true);
  assert.equal(result.matrix, false);
});

test("asset, Python and FactGate changes select only their required jobs", () => {
  const assets = classifyFiles(["docs/assets/factgate-hero.png"]);
  assert.equal(assets.assets, true);
  assert.equal(assets.docs, true);
  assert.equal(assets.package, true);
  assert.equal(assets.full, false);

  const python = classifyFiles(["runtime/skill_router.py", "tests/python/test_skill_router.py"]);
  assert.equal(python.python, true);
  assert.equal(python.factgate, false);
  assert.equal(python.package, false);

  const factgate = classifyFiles(["src/feature.ts", "tests/video-analysis.test.ts"]);
  assert.equal(factgate.factgate, true);
  assert.equal(factgate.package, true);
  assert.equal(factgate.python, false);
});

test("agent instructions and repository metadata use targeted gates", () => {
  const instructions = classifyFiles(["AGENTS.md"]);
  assert.equal(instructions.full, false);
  assert.equal(instructions.docs, true);
  assert.equal(instructions.factgate, true);
  assert.equal(instructions.package, true);

  const template = classifyFiles([".github/ISSUE_TEMPLATE/bug.yml"]);
  assert.equal(template.full, false);
  assert.equal(template.docs, true);
  assert.equal(template.package, false);
  assert.equal(template.matrix, false);
});

test("known mixed changes run both lanes without multiplying the platform matrix", () => {
  const result = classifyFiles(["README.md", "runtime/skill_router.py", "src/feature.ts"]);
  assert.deepEqual(result, {
    full: false,
    sensitive: true,
    docs: true,
    assets: false,
    python: true,
    factgate: true,
    package: true,
    matrix: false,
  });
});

test("protected, unknown, deleted, renamed and empty changes fail closed", () => {
  assert.equal(classifyFiles(["skills/skill-routes.json"]).full, true);
  assert.equal(classifyFiles(["package.json"]).full, true);
  assert.equal(classifyFiles([".github/workflows/ci.yml"]).full, true);
  assert.equal(classifyFiles(["scripts/ci-scope.mjs"]).full, true);
  assert.equal(classifyFiles(["new/unknown.file"]).full, true);
  assert.equal(classifyFiles([]).full, true);
  assert.equal(planScope([{ status: "D", path: "docs/old.md" }], pull).full, true);
  assert.equal(planScope([{ status: "R", oldPath: "docs/a.md", path: "docs/b.md" }], pull).full, true);
  assert.equal(planScope([], { ...pull, diffOk: false }).full, true);
});

test("main pushes and non-PR events always run the full cross-platform matrix", () => {
  for (const options of [
    { event: "push", ref: "refs/heads/main" },
    { event: "merge_group", ref: "refs/heads/main" },
    { event: "workflow_dispatch", ref: "refs/heads/main" },
  ]) {
    const result = planScope([{ status: "M", path: "README.md" }], options);
    assert.equal(result.full, true);
    assert.equal(result.matrix, true);
  }
});

test("git name-status parses normal and rename records without losing paths", () => {
  assert.deepEqual(parseNameStatus("M\0docs/a.md\0R100\0runtime/a.py\0runtime/b.py\0"), [
    { status: "M", path: "docs/a.md" },
    { status: "R", oldPath: "runtime/a.py", path: "runtime/b.py" },
  ]);
  assert.deepEqual(parseNameStatus("M\tdocs/a.md\nD\tdocs/old.md\n"), [
    { status: "M", path: "docs/a.md" },
    { status: "D", path: "docs/old.md" },
  ]);
});
