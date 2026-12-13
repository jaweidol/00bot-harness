import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { executeRepairPhase, runRepairPhase, validateRepairCase } from "../src/repair.js";
import type { RepairCase, RepairRunRecord } from "../src/types.js";
import { validateProject } from "../src/validate.js";
import { config, createValidProject, write } from "./helpers.js";

const RUNS = ".factgate/repair-runs";

function git(root: string, args: string[]): string {
  return execFileSync("git", args, { cwd: root, encoding: "utf8" }).trim();
}

function fixture(): { root: string; baseline: string; candidate: string } {
  const root = mkdtempSync(join(tmpdir(), "factgate-repair-"));
  git(root, ["init", "-b", "main"]);
  git(root, ["config", "core.hooksPath", "/dev/null"]);
  git(root, ["config", "user.name", "FactGate Test"]);
  git(root, ["config", "user.email", "test@example.invalid"]);
  write(root, "check.mjs", "process.exit(1);\n");
  git(root, ["add", "check.mjs"]);
  git(root, ["commit", "-m", "baseline"]);
  const baseline = git(root, ["rev-parse", "HEAD"]);
  write(root, "check.mjs", "console.log('fixed');\n");
  git(root, ["add", "check.mjs"]);
  git(root, ["commit", "-m", "candidate"]);
  return { root, baseline, candidate: git(root, ["rev-parse", "HEAD"]) };
}

function repair(root: string, baseline: string, candidate: string): RepairCase {
  return {
    schemaVersion: 1,
    id: "DEMO-101",
    title: "Retry is safe",
    stage: "verified",
    status: "done",
    classification: "code",
    baseline: { repository: ".", commit: baseline },
    candidate: { repository: ".", commit: candidate },
    symptom: { environment: "test", expected: "retry succeeds", actual: "retry fails" },
    phases: {
      reproduction: [{ id: "baseline-fails", command: [process.execPath, "check.mjs"], expectedExitCode: 1 }],
      targeted: [{ id: "candidate-passes", command: [process.execPath, "check.mjs"], expectedExitCode: 0, outputPattern: "fixed" }],
      regression: [{ id: "regression-passes", command: [process.execPath, "check.mjs"], expectedExitCode: 0 }],
    },
  };
}

describe("repair cases", () => {
  it("requires different baseline and candidate commits", () => {
    const { root, candidate } = fixture();
    const invalid = repair(root, candidate, candidate);
    expect(validateRepairCase(root, invalid).some((item) => item.code === "repair.red-green-commits")).toBe(true);
  });

  it("runs argv directly on the declared candidate commit", async () => {
    const { root, baseline, candidate } = fixture();
    const results = await runRepairPhase(root, repair(root, baseline, candidate), "targeted");
    expect(results).toHaveLength(1);
    expect(results[0]?.passed).toBe(true);
  });

  it("refuses to run reproduction on the wrong commit", async () => {
    const { root, baseline, candidate } = fixture();
    await expect(runRepairPhase(root, repair(root, baseline, candidate), "reproduction")).rejects.toThrow("requires");
  });

  it("records a clean run with digests instead of raw output", async () => {
    const { root, baseline, candidate } = fixture();
    const { record, recordPath } = await executeRepairPhase(root, repair(root, baseline, candidate), "targeted", { runsPath: RUNS });
    expect(recordPath).toBe(`${RUNS}/DEMO-101/targeted.json`);
    const saved = JSON.parse(readFileSync(join(root, recordPath ?? ""), "utf8")) as RepairRunRecord;
    expect(saved).toEqual(record);
    expect(saved.commit).toBe(candidate);
    expect(saved.cleanWorktree).toBe(true);
    expect(saved.passed).toBe(true);
    expect(saved.checks[0]?.stdoutSha256).toMatch(/^[0-9a-f]{64}$/);
    expect(JSON.stringify(saved)).not.toContain("fixed");
  });

  it("refuses a dirty worktree unless allowed, and never counts a dirty run", async () => {
    const { root, baseline, candidate } = fixture();
    write(root, "scratch.txt", "local edit\n");
    const caseRecord = repair(root, baseline, candidate);
    await expect(executeRepairPhase(root, caseRecord, "targeted", { runsPath: RUNS })).rejects.toThrow("clean working tree");
    const { record } = await executeRepairPhase(root, caseRecord, "targeted", { runsPath: RUNS, allowDirty: true });
    expect(record.cleanWorktree).toBe(false);
    const diagnostics = validateRepairCase(root, caseRecord, { runsPath: RUNS });
    expect(diagnostics.some((item) => item.code === "repair.run-dirty")).toBe(true);
  });

  it("derives verified only from recorded red, green, and regression runs", async () => {
    const { root, baseline, candidate } = fixture();
    const caseRecord = repair(root, baseline, candidate);
    const missing = validateRepairCase(root, caseRecord, { runsPath: RUNS }).map((item) => item.code);
    expect(missing.filter((code) => code === "repair.run-missing")).toHaveLength(3);

    git(root, ["checkout", "--quiet", baseline]);
    await executeRepairPhase(root, caseRecord, "reproduction", { runsPath: RUNS });
    git(root, ["checkout", "--quiet", candidate]);
    await executeRepairPhase(root, caseRecord, "targeted", { runsPath: RUNS });
    await executeRepairPhase(root, caseRecord, "regression", { runsPath: RUNS });
    expect(validateRepairCase(root, caseRecord, { runsPath: RUNS })).toEqual([]);

    const changed = structuredClone(caseRecord);
    changed.phases.regression.push({ id: "new-regression", command: [process.execPath, "check.mjs"], expectedExitCode: 0 });
    expect(validateRepairCase(root, changed, { runsPath: RUNS }).some((item) => item.code === "repair.run-stale")).toBe(true);

    const moved = repair(root, baseline, "abcdef1"); // candidate changed after the runs were recorded
    expect(validateRepairCase(root, moved, { runsPath: RUNS }).some((item) => item.code === "repair.run-commit")).toBe(true);
  });

  it("marks a check that exceeds its timeout as timed out and failed", async () => {
    const { root, baseline, candidate } = fixture();
    const slow = repair(root, baseline, candidate);
    slow.phases.targeted = [{
      id: "too-slow",
      command: [process.execPath, "-e", "setTimeout(() => {}, 10000)"],
      expectedExitCode: 0,
      timeoutMs: 1000,
    }];
    const [result] = await runRepairPhase(root, slow, "targeted");
    expect(result?.timedOut).toBe(true);
    expect(result?.passed).toBe(false);
  }, 15_000);

  it("allows candidate phases on a governance-only descendant of candidate.commit", async () => {
    const { root, baseline, candidate } = fixture();
    const caseRecord = repair(root, baseline, candidate);
    write(root, ".factgate/repairs/DEMO-101/case.json", `${JSON.stringify(caseRecord, null, 2)}\n`);
    git(root, ["add", ".factgate/repairs/DEMO-101/case.json"]);
    git(root, ["commit", "-m", "chore: bind candidate commit in repair case"]);
    const governanceHead = git(root, ["rev-parse", "HEAD"]);
    expect(governanceHead).not.toBe(candidate);

    const { record } = await executeRepairPhase(root, caseRecord, "targeted", { runsPath: RUNS });
    expect(record.passed).toBe(true);
    expect(record.commit).toBe(candidate);
    expect(record.cleanWorktree).toBe(true);

    const regressionRun = await executeRepairPhase(root, caseRecord, "regression", { runsPath: RUNS });
    expect(regressionRun.record.passed).toBe(true);
    expect(regressionRun.record.commit).toBe(candidate);

    git(root, ["checkout", "--quiet", baseline]);
    await executeRepairPhase(root, caseRecord, "reproduction", { runsPath: RUNS });
    git(root, ["checkout", "--quiet", governanceHead]);
    expect(validateRepairCase(root, caseRecord, { runsPath: RUNS })).toEqual([]);
  });

  it("rejects candidate phases when a follow-up commit modifies files outside .factgate/", async () => {
    const { root, baseline, candidate } = fixture();
    const caseRecord = repair(root, baseline, candidate);
    write(root, ".factgate/repairs/DEMO-101/case.json", `${JSON.stringify(caseRecord, null, 2)}\n`);
    write(root, "src/app.js", "export const touched = true;\n");
    git(root, ["add", ".factgate/repairs/DEMO-101/case.json", "src/app.js"]);
    git(root, ["commit", "-m", "chore: modify app and repair case"]);

    await expect(executeRepairPhase(root, caseRecord, "targeted", { runsPath: RUNS })).rejects.toThrow("requires");
  });

  it("rejects a repair-runs path inside the repairs path", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-runs-path-"));
    createValidProject(root);
    write(root, "factgate.config.json", JSON.stringify({
      ...config,
      paths: { ...config.paths, repairRuns: ".factgate/repairs/runs" },
    }));
    const result = validateProject(root);
    expect(result.diagnostics.some((item) => item.code === "config.repair-runs-path")).toBe(true);
  });
});
