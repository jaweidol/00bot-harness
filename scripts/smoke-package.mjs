import { mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { spawnSync } from "node:child_process";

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
  writeFileSync(join(smokeDir, "example.ts"), "const invalid = amount === NaN;\n");
  const scan = JSON.parse(run(binary, ["audit", "bugs", "--target", "example.ts", "--json"], { cwd: smokeDir }).stdout);
  if (scan.findings?.[0]?.rule !== "js.nan-comparison") throw new Error("packed bug scanner is incomplete");
  const factoryHelp = run(binary, ["factory", "--help"], { cwd: smokeDir }).stdout;
  if (!factoryHelp.includes("--no-route-skills")) {
    throw new Error("packed Factory help is missing --no-route-skills");
  }

  const packageRoot = join(smokeDir, "node_modules", "00bot-harness");
  const metadata = JSON.parse(readFileSync(join(packageRoot, "package.json"), "utf8"));
  if (metadata.name !== "00bot-harness") throw new Error("packed package identity is invalid");
  const gate = run(
    binary,
    ["gate", "-C", join(packageRoot, "examples", "synthetic-shop"), "check"],
    { cwd: smokeDir },
  ).stdout;
  if (!gate.includes("FactGate: passed")) throw new Error("packed Synthetic Shop gate did not pass");
  process.stdout.write(`Package smoke passed: ${tarball}\n`);
} finally {
  rmSync(smokeDir, { recursive: true, force: true });
}
