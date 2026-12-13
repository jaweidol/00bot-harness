import { execFileSync, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import { dirname, isAbsolute, posix, relative } from "node:path";
import { performance } from "node:perf_hooks";

import { error, hasErrors } from "./diagnostics.js";
import { readJson, resolveInside } from "./io.js";
import { validateSchema } from "./schemas.js";
import type { Diagnostic, FactGateConfig, RepairCase, RepairPhase, RepairRunRecord, RepairRunResult } from "./types.js";

export const DEFAULT_REPAIR_RUNS_PATH = ".factgate/repair-runs";
export const REPAIR_PHASES: readonly RepairPhase[] = ["reproduction", "targeted", "regression"];

/** Captured output kept in memory per stream; digests always cover the full stream. */
const OUTPUT_CAPTURE_LIMIT = 1024 * 1024;
/** Grace period between SIGTERM and SIGKILL after a check times out. */
const KILL_GRACE_MS = 5_000;

const stageIndex = new Map(["reported", "reproduced", "diagnosed", "resolved", "verified", "closed"].map((item, index) => [item, index]));
const VERIFIED_STAGE = 4;

export interface RepairValidationOptions {
  /** When set, `verified` and `closed` cases must have passing, clean run records under this path. */
  runsPath?: string;
}

export interface RepairRunOptions {
  /** When set, the phase result is persisted as a run record under this path. */
  runsPath?: string;
  /** Run even if the working tree has uncommitted changes; the record is marked unclean and never counts as evidence. */
  allowDirty?: boolean;
}

export interface RepairPhaseExecution {
  record: RepairRunRecord;
  results: RepairRunResult[];
  recordPath?: string;
}

/** Configured runs folder, else a `repair-runs` folder next to `paths.repairs`. */
export function repairRunsPath(config: Pick<FactGateConfig, "paths">): string {
  return config.paths.repairRuns ?? posix.join(posix.dirname(config.paths.repairs.split("\\").join("/")), "repair-runs");
}

export function repairRunRelativePath(runsPath: string, caseId: string, phase: RepairPhase): string {
  return `${runsPath.replace(/\/+$/, "")}/${caseId}/${phase}.json`;
}

function expectedRef(repair: RepairCase, phase: RepairPhase): RepairCase["baseline"] {
  return phase === "reproduction" ? repair.baseline : repair.candidate;
}

/** Short and full SHAs of the same commit compare equal. */
function sameCommit(a: string, b: string): boolean {
  const left = a.toLowerCase();
  const right = b.toLowerCase();
  return left.startsWith(right) || right.startsWith(left);
}

function validateRunEvidence(root: string, repair: RepairCase, runsPath: string): Diagnostic[] {
  const diagnostics: Diagnostic[] = [];
  for (const phase of REPAIR_PHASES) {
    const relativePath = repairRunRelativePath(runsPath, repair.id, phase);
    let file: string;
    try {
      file = resolveInside(root, relativePath);
    } catch (cause) {
      diagnostics.push(error("repair.run-path", String(cause), relativePath));
      continue;
    }
    if (!existsSync(file)) {
      diagnostics.push(error(
        "repair.run-missing",
        `${repair.id} is ${repair.stage} but has no recorded ${phase} run; execute \`00bot gate repair run --phase ${phase}\``,
        relativePath,
      ));
      continue;
    }
    let record: RepairRunRecord;
    try {
      record = readJson<RepairRunRecord>(file);
    } catch (cause) {
      diagnostics.push(error("repair.run-read", String(cause), relativePath));
      continue;
    }
    const schemaDiagnostics = validateSchema("repair-run", record).map((item) => ({ ...item, path: relativePath }));
    if (hasErrors(schemaDiagnostics)) {
      diagnostics.push(...schemaDiagnostics);
      continue;
    }
    const ref = expectedRef(repair, phase);
    if (record.caseId !== repair.id || record.phase !== phase) {
      diagnostics.push(error("repair.run-case", `run record belongs to ${record.caseId}/${record.phase}`, relativePath));
    }
    if (!ref || record.repository !== ref.repository || !sameCommit(record.commit, ref.commit)) {
      const want = phase === "reproduction" ? "baseline" : "candidate";
      diagnostics.push(error("repair.run-commit", `${phase} run was recorded at ${record.commit}, not the ${want} commit`, relativePath));
    }
    if (!record.cleanWorktree) {
      diagnostics.push(error("repair.run-dirty", `${phase} run had uncommitted changes and cannot prove the commit`, relativePath));
    }
    const declared = repair.phases[phase].map((item) => item.id).sort();
    const recorded = record.checks.map((item) => item.checkId).sort();
    if (declared.join("\n") !== recorded.join("\n")) {
      diagnostics.push(error("repair.run-stale", `${phase} run does not cover the currently declared checks; run it again`, relativePath));
    }
    if (!record.passed || record.checks.length === 0 || record.checks.some((item) => !item.passed)) {
      diagnostics.push(error("repair.run-failed", `${phase} run did not pass`, relativePath));
    }
  }
  return diagnostics;
}

export function validateRepairCase(root: string, repair: RepairCase, options: RepairValidationOptions = {}): Diagnostic[] {
  const diagnostics = validateSchema("repair-case", repair);
  if (hasErrors(diagnostics)) return diagnostics;
  const stage = stageIndex.get(repair.stage) ?? 0;
  if (stage >= 1 && !repair.baseline) diagnostics.push(error("repair.baseline-required", `${repair.stage} requires baseline`));
  if (stage >= 3 && !repair.candidate) diagnostics.push(error("repair.candidate-required", `${repair.stage} requires candidate`));
  if (stage >= VERIFIED_STAGE) {
    if (!repair.baseline || !repair.candidate || repair.baseline.commit === repair.candidate.commit) {
      diagnostics.push(error("repair.red-green-commits", `verified repair requires different baseline and candidate commits`));
    }
    for (const phase of REPAIR_PHASES) {
      if (repair.phases[phase].length === 0) diagnostics.push(error("repair.phase-required", `verified repair requires ${phase} checks`));
    }
  }
  for (const gitRef of [repair.baseline, repair.candidate]) {
    if (!gitRef) continue;
    try {
      if (!existsSync(resolveInside(root, gitRef.repository))) {
        diagnostics.push(error("repair.repository-missing", `repair repository does not exist`, gitRef.repository));
      }
    } catch (cause) {
      diagnostics.push(error("repair.repository-path", String(cause), gitRef.repository));
    }
  }
  for (const phase of Object.values(repair.phases)) {
    for (const check of phase) {
      if (check.outputPattern) {
        try {
          new RegExp(check.outputPattern, "m");
        } catch (cause) {
          diagnostics.push(error("repair.output-pattern", `invalid outputPattern: ${String(cause)}`, check.id));
        }
      }
    }
  }
  if (repair.stage === "closed" && repair.status === "active") {
    diagnostics.push(error("repair.closed-status", `closed repair cannot remain active`));
  }
  // Verified is a derived fact: it needs recorded red-green-regression runs, not just a declared stage.
  if (options.runsPath !== undefined && stage >= VERIFIED_STAGE && !hasErrors(diagnostics)) {
    diagnostics.push(...validateRunEvidence(root, repair, options.runsPath));
  }
  return diagnostics;
}

function git(cwd: string, args: string[]): string {
  return execFileSync("git", args, { cwd, encoding: "utf8" }).trim();
}

/** True when `actualHead` descends from `expectedCommit` and only `.factgate/` changed between them. */
function isGovernanceOnlyDescendant(repositoryRoot: string, expectedCommit: string, actualHead: string): boolean {
  try {
    execFileSync("git", ["merge-base", "--is-ancestor", expectedCommit, actualHead], {
      cwd: repositoryRoot,
      stdio: "ignore",
    });
    return git(repositoryRoot, ["diff", "--name-only", expectedCommit, actualHead, "--", ".", ":(exclude).factgate"]) === "";
  } catch {
    return false;
  }
}

/** True when the repository has no uncommitted or untracked changes, ignoring FactGate's own run records. */
function isCleanWorktree(repositoryRoot: string, runsDirectory: string | undefined): boolean {
  const args = ["status", "--porcelain", "--untracked-files=all", "--", "."];
  if (runsDirectory) {
    const fromRepository = relative(repositoryRoot, runsDirectory);
    if (fromRepository && !fromRepository.startsWith("..") && !isAbsolute(fromRepository)) {
      args.push(`:(exclude)${fromRepository}`);
    }
  }
  return git(repositoryRoot, args) === "";
}

class BoundedCapture {
  private readonly hash = createHash("sha256");
  private text = "";
  bytes = 0;

  push(chunk: Buffer): void {
    this.hash.update(chunk);
    this.bytes += chunk.length;
    if (this.text.length < OUTPUT_CAPTURE_LIMIT) {
      this.text += chunk.toString("utf8").slice(0, OUTPUT_CAPTURE_LIMIT - this.text.length);
    }
  }

  get output(): string {
    return this.text;
  }

  digest(): string {
    return this.hash.digest("hex");
  }
}

async function runCheck(root: string, repository: string, check: RepairCase["phases"]["targeted"][number]): Promise<RepairRunResult> {
  const repositoryRoot = resolveInside(root, repository);
  const cwd = check.cwd ? resolveInside(repositoryRoot, check.cwd) : repositoryRoot;
  const [command, ...args] = check.command;
  if (!command) throw new Error(`repair check ${check.id} has no command`);
  const started = performance.now();
  return await new Promise((resolveResult) => {
    const child = spawn(command, args, { cwd, shell: false, stdio: ["ignore", "pipe", "pipe"] });
    const stdout = new BoundedCapture();
    const stderr = new BoundedCapture();
    let spawnError = "";
    let timedOut = false;
    let killTimer: NodeJS.Timeout | undefined;
    child.stdout.on("data", (chunk: Buffer) => stdout.push(chunk));
    child.stderr.on("data", (chunk: Buffer) => stderr.push(chunk));
    const timer = setTimeout(() => {
      timedOut = true;
      child.kill("SIGTERM");
      killTimer = setTimeout(() => child.kill("SIGKILL"), KILL_GRACE_MS);
      killTimer.unref();
    }, check.timeoutMs ?? 120_000);
    child.on("error", (cause) => {
      spawnError = cause.message;
    });
    child.on("close", (exitCode) => {
      clearTimeout(timer);
      if (killTimer) clearTimeout(killTimer);
      const stderrText = spawnError ? `${stderr.output}${spawnError}` : stderr.output;
      const outputMatches = check.outputPattern ? new RegExp(check.outputPattern, "m").test(`${stdout.output}\n${stderrText}`) : true;
      resolveResult({
        checkId: check.id,
        passed: !timedOut && exitCode === check.expectedExitCode && outputMatches,
        exitCode,
        timedOut,
        stdout: stdout.output,
        stderr: stderrText,
        stdoutSha256: stdout.digest(),
        stderrSha256: stderr.digest(),
        stdoutBytes: stdout.bytes,
        stderrBytes: stderr.bytes,
        durationMs: Math.round(performance.now() - started),
      });
    });
  });
}

/** Run one phase on its declared commit, and persist the result when `runsPath` is given. */
export async function executeRepairPhase(
  root: string,
  repair: RepairCase,
  phase: RepairPhase,
  options: RepairRunOptions = {},
): Promise<RepairPhaseExecution> {
  const diagnostics = validateRepairCase(root, repair);
  if (hasErrors(diagnostics)) throw new Error(diagnostics.map((item) => item.message).join("; "));
  const expected = expectedRef(repair, phase);
  if (!expected) throw new Error(`${phase} requires ${phase === "reproduction" ? "baseline" : "candidate"}`);
  const repository = resolveInside(root, expected.repository);
  const actualHead = git(repository, ["rev-parse", "HEAD"]);
  let recordedCommit = actualHead;
  if (!sameCommit(actualHead, expected.commit)) {
    if (phase === "reproduction" || !isGovernanceOnlyDescendant(repository, expected.commit, actualHead)) {
      throw new Error(`${phase} requires ${expected.commit}, current HEAD is ${actualHead}`);
    }
    recordedCommit = git(repository, ["rev-parse", expected.commit]);
  }
  const runsDirectory = options.runsPath !== undefined ? resolveInside(root, options.runsPath) : undefined;
  const cleanWorktree = isCleanWorktree(repository, runsDirectory);
  if (!cleanWorktree && !options.allowDirty) {
    throw new Error(
      `${phase} requires a clean working tree at ${expected.commit}; commit or set aside local changes ` +
        `(--allow-dirty runs anyway, but the run will not count as evidence)`,
    );
  }

  const startedAt = new Date().toISOString();
  const results: RepairRunResult[] = [];
  for (const check of repair.phases[phase]) results.push(await runCheck(root, expected.repository, check));
  const record: RepairRunRecord = {
    schemaVersion: 1,
    caseId: repair.id,
    phase,
    repository: expected.repository,
    commit: recordedCommit,
    cleanWorktree,
    startedAt,
    finishedAt: new Date().toISOString(),
    passed: results.length > 0 && results.every((item) => item.passed),
    checks: results.map(({ stdout: _stdout, stderr: _stderr, ...check }) => check),
  };

  if (options.runsPath === undefined) return { record, results };
  const relativePath = repairRunRelativePath(options.runsPath, repair.id, phase);
  const recordPath = resolveInside(root, relativePath);
  mkdirSync(dirname(recordPath), { recursive: true });
  writeFileSync(recordPath, `${JSON.stringify(record, null, 2)}\n`);
  return { record, results, recordPath: relativePath };
}

export async function runRepairPhase(
  root: string,
  repair: RepairCase,
  phase: RepairPhase,
  options: RepairRunOptions = {},
): Promise<RepairRunResult[]> {
  return (await executeRepairPhase(root, repair, phase, options)).results;
}
