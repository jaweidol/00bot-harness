import { chmodSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, join, resolve } from "node:path";
import { spawnSync } from "node:child_process";
import { pathToFileURL } from "node:url";

function run(command, args, options = {}) {
  const result = spawnSync(command, args, {
    encoding: "utf8",
    maxBuffer: 16 * 1024 * 1024,
    ...options,
  });
  if (result.error || result.status !== 0) {
    const detail = [result.stdout, result.stderr].filter(Boolean).join("\n");
    throw new Error(`${command} ${args.join(" ")} failed\n${detail}`);
  }
  return result;
}

// One packed `tick` against a throwaway Git project with a stub `claude` on PATH: no live agent, no network.
const STUB_CLAUDE = `#!/usr/bin/env python3
import json, sys
from pathlib import Path
if sys.argv[1:] == ["--version"]:
    print("0.0.0 (Stub Claude)")
    sys.exit(0)
Path("fixed.txt").write_text("ok\\n")
print(json.dumps({"type": "result", "is_error": False, "result": "stub round done", "session_id": "smoke",
                  "usage": {"input_tokens": 1, "output_tokens": 1}, "total_cost_usd": 0}))
`;

function smokeTick(binary, smokeDir) {
  const project = join(smokeDir, "project");
  const stubBin = join(smokeDir, "stub-bin");
  mkdirSync(project);
  mkdirSync(stubBin);
  writeFileSync(join(stubBin, "claude"), STUB_CLAUDE);
  chmodSync(join(stubBin, "claude"), 0o755);
  const env = {
    ...process.env,
    PATH: `${stubBin}${delimiter}${process.env.PATH ?? ""}`,
    ZEROBOT_HOME: join(smokeDir, "home"),
    ZEROBOT_DATA_DIR: join(smokeDir, "data"),
    GIT_AUTHOR_NAME: "Smoke", GIT_AUTHOR_EMAIL: "smoke@example.invalid",
    GIT_COMMITTER_NAME: "Smoke", GIT_COMMITTER_EMAIL: "smoke@example.invalid",
  };
  const git = (...args) => run("git", args, { cwd: project, env }).stdout.trim();
  git("init", "--quiet", "-b", "main");
  writeFileSync(join(project, "check.py"),
    "import pathlib, sys\nsys.exit(0 if pathlib.Path('fixed.txt').exists() else 1)\n");
  git("add", "-A");
  git("commit", "--quiet", "-m", "base");
  const base = git("rev-parse", "HEAD");
  mkdirSync(join(project, ".00bot", "queue"), { recursive: true });
  writeFileSync(join(project, ".00bot", "queue", "fix.json"), JSON.stringify({
    schemaVersion: 1, id: "fix", goal: "Make the check pass",
    verify: [{ id: "unit", argv: ["python3", "check.py"] }],
  }));

  const output = run(binary, ["tick", "--workspace", project], { cwd: smokeDir, env }).stdout.trim();
  const summary = JSON.parse(output);
  if (summary.outcome !== "converged" || summary.status !== "done" || !summary.branch?.startsWith("00bot/")) {
    throw new Error(`packed tick did not converge: ${output}`);
  }
  if (git("rev-parse", "HEAD") !== base || git("rev-parse", `${summary.branch}^`) !== base) {
    throw new Error("packed tick moved the user's branch or did not branch from the base commit");
  }
  if ([smokeDir, realpathSync(smokeDir)].some(path => output.includes(path))) {
    throw new Error("packed tick summary contains an absolute host path");
  }
  const again = run(binary, ["tick", "--workspace", project], { cwd: smokeDir, env }).stdout.trim();
  if (again !== "") throw new Error(`packed tick was not silent with nothing to do: ${again}`);
}

const requested = process.argv.slice(2).find(argument => argument.endsWith(".tgz"));
const artifactDir = resolve("artifacts");
const tarball = requested
  ? resolve(requested)
  : join(artifactDir, readdirSync(artifactDir)
    .filter(name => name.endsWith(".tgz"))
    .sort()
    .at(-1));

const smokeDir = mkdtempSync(join(tmpdir(), "00bot-pack-smoke-"));
try {
  writeFileSync(
    join(smokeDir, "package.json"),
    JSON.stringify({ name: "00bot-pack-smoke", private: true }, null, 2) + "\n",
  );
  run("npm", ["install", "--ignore-scripts", "--no-audit", "--no-fund", tarball], {
    cwd: smokeDir,
    env: { ...process.env, npm_config_cache: join(smokeDir, ".npm-cache") },
  });

  const binary = join(smokeDir, "node_modules", ".bin", "00bot");
  const catalog = JSON.parse(run(binary, ["skills", "catalog", "--json"], { cwd: smokeDir }).stdout);
  if (catalog.contentLoaded !== false || catalog.skills?.length !== 6) {
    throw new Error("packed Skill catalog is incomplete");
  }
  const mysql = JSON.parse(run(binary, ["skills", "context", "--task", "audit MySQL deadlocks", "--json"], {
    cwd: smokeDir,
  }).stdout);
  if (mysql.selected?.routeId !== "db" || mysql.selected.mode !== "read-only" ||
      !mysql.references?.some(item => item.path === "skills/00bot-audit/references/mysql-transactions.md" && !item.truncated)) {
    throw new Error("packed MySQL review is missing or truncated");
  }
  writeFileSync(join(smokeDir, "example.ts"), "const invalid = amount === NaN;\n");
  const scan = JSON.parse(run(binary, ["audit", "bugs", "--target", "example.ts", "--json"], { cwd: smokeDir }).stdout);
  if (scan.findings?.[0]?.rule !== "js.nan-comparison") throw new Error("packed bug scanner is incomplete");
  const factoryHelp = run(binary, ["factory", "--help"], { cwd: smokeDir }).stdout;
  if (!factoryHelp.includes("--no-route-skills")) {
    throw new Error("packed Factory help is missing --no-route-skills");
  }

  const packageRoot = join(smokeDir, "node_modules", "00bot-harness");
  const ui = run(binary, ["audit", "ui", "--json"], { cwd: smokeDir });
  if (JSON.parse(ui.stdout).outcome !== "usage") {
    throw new Error("packed UI audit command is missing");
  }
  await import(pathToFileURL(join(packageRoot, "runtime", "ui_audit.mjs")));
  const metadata = JSON.parse(readFileSync(join(packageRoot, "package.json"), "utf8"));
  if (metadata.name !== "00bot-harness") throw new Error("packed package identity is invalid");
  const gate = run(
    binary,
    ["gate", "-C", join(packageRoot, "examples", "synthetic-shop"), "check"],
    { cwd: smokeDir },
  ).stdout;
  if (!gate.includes("FactGate: passed")) throw new Error("packed Synthetic Shop gate did not pass");
  smokeTick(binary, smokeDir);
  process.stdout.write(`Package smoke passed: ${tarball}\n`);
} finally {
  rmSync(smokeDir, { recursive: true, force: true });
}
