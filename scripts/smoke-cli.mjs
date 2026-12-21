import { cpSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { spawnSync } from "node:child_process";

const cli = resolve("dist/cli.js");
const unifiedCli = resolve("bin/00bot.js");

function run(args, expected, env = process.env) {
  const result = spawnSync(process.execPath, [cli, ...args], { encoding: "utf8", env });
  if (result.status !== expected) {
    throw new Error(`00bot gate ${args.join(" ")} exited ${result.status}, expected ${expected}\n${result.stdout}\n${result.stderr}`);
  }
  return result.stdout;
}

const version = run(["--version"], 0).trim();
if (version !== "1.0.0") throw new Error(`CLI reported ${version}, expected 1.0.0`);
const unifiedVersion = spawnSync(process.execPath, [unifiedCli, "--version"], { encoding: "utf8" });
if (unifiedVersion.status !== 0 || unifiedVersion.stdout.trim() !== "00bot-harness 1.0.0") {
  throw new Error("unified 00bot CLI version check failed");
}
const unifiedExample = spawnSync(
  process.execPath,
  [unifiedCli, "gate", "-C", "examples/synthetic-shop", "check"],
  { encoding: "utf8" },
);
const factoryOptions = [
  "--core-model", "--fast-model", "--no-optimize-context", "--no-reuse-lessons", "--no-route-skills",
];
const deliveryOptions = ["--merge-branch", "--deploy-local", "--health", "--release-local", "--delivery-adapter", "--target"];
for (const [args, expected] of [
  [["--help"], ["00bot evolve", "00bot deliver", "00bot skills"]],
  [["factory", "--help"], ["--plan-only", ...factoryOptions]],
  [["ui", "--help"], ["--workspace", ...factoryOptions]],
  [["tick", "--help"], ["--factory", "--every", ...factoryOptions]],
  [["evolve", "--help"], ["--scan-only", "--cycles", "--every", "--self-upgrade", ...factoryOptions, ...deliveryOptions]],
  [["deliver", "--help"], ["--run-id", "--verify-timeout", ...deliveryOptions]],
  [["schedule", "print", "--cron", "--workspace", "."], ["00bot tick --workspace"]],
  [
    ["capture", "--help"],
    [
      "preflight",
      "--plan",
      "--phase",
      "--allow-host",
      "--baseline",
      "--candidate",
    ],
  ],
]) {
  const result = spawnSync(process.execPath, [unifiedCli, ...args], { encoding: "utf8" });
  if (result.status !== 0 || !expected.every((text) => result.stdout.includes(text))) {
    throw new Error(`00bot ${args.join(" ")} failed\n${result.stdout}\n${result.stderr}`);
  }
}
if (unifiedExample.status !== 0 || !unifiedExample.stdout.includes("v1.2.0: released")) {
  throw new Error(`unified 00bot gate command failed\n${unifiedExample.stdout}\n${unifiedExample.stderr}`);
}
for (const alias of ["factgate"]) {
  const result = spawnSync(
    process.execPath,
    [unifiedCli, alias, "-C", "examples/synthetic-shop", "check"],
    { encoding: "utf8" },
  );
  if (result.status !== 0 || !result.stdout.includes("v1.2.0: released")) {
    throw new Error(`unified 00bot ${alias} compatibility command failed\n${result.stdout}\n${result.stderr}`);
  }
}

const skillCatalog = spawnSync(process.execPath, [unifiedCli, "skills", "catalog", "--json"], {
  encoding: "utf8",
});
if (skillCatalog.status !== 0 || !skillCatalog.stdout.includes('"id": "00bot-gate"')) {
  throw new Error(`unified 00bot skills catalog failed\n${skillCatalog.stdout}\n${skillCatalog.stderr}`);
}
const skillRoute = spawnSync(
  process.execPath,
  [unifiedCli, "skills", "route", "--task", "FactGate acceptance evidence", "--json"],
  { encoding: "utf8" },
);
if (skillRoute.status !== 0 || !skillRoute.stdout.includes('"routeId": "acceptance"')) {
  throw new Error(`unified 00bot skill routing failed\n${skillRoute.stdout}\n${skillRoute.stderr}`);
}
const skillMenu = spawnSync(
  process.execPath,
  [unifiedCli, "skills", "route", "--skill", "00bot-audit", "--json"],
  { encoding: "utf8" },
);
if (skillMenu.status !== 0 || !skillMenu.stdout.includes('"decision": "menu"')) {
  throw new Error(`unified 00bot explicit Skill menu failed\n${skillMenu.stdout}\n${skillMenu.stderr}`);
}

const bugRoot = mkdtempSync(resolve(tmpdir(), "00bot-bug-scan-"));
writeFileSync(resolve(bugRoot, "example.ts"), "const hits = rows.filter(async row => row.active);\n");
const bugScan = spawnSync(process.execPath, [unifiedCli, "audit", "bugs", "--workspace", bugRoot, "--json"], {
  encoding: "utf8",
});
if (bugScan.status !== 0 || JSON.parse(bugScan.stdout).findings?.[0]?.rule !== "js.async-predicate") {
  throw new Error(`unified 00bot audit bugs failed\n${bugScan.stdout}\n${bugScan.stderr}`);
}

writeFileSync(resolve(bugRoot, "legacy.js"), "var total = 0;\n");
const qualityScan = spawnSync(
  process.execPath,
  [unifiedCli, "audit", "quality", "--workspace", bugRoot, "--json"],
  { encoding: "utf8" },
);
const quality = qualityScan.status === 0 ? JSON.parse(qualityScan.stdout) : {};
const qualityKind = quality.kind === "00bot-audit/quality-report";
if (!qualityKind || quality.legacy?.byRule?.["js.var"] !== 1) {
  const output = `${qualityScan.stdout}\n${qualityScan.stderr}`;
  throw new Error(`unified 00bot audit quality failed\n${output}`);
}

const visualReview = spawnSync(
  process.execPath,
  [unifiedCli, "audit", "anatomy", "--target", "docs/assets/factgate-avatar.png", "--json"],
  { encoding: "utf8" },
);
if (visualReview.status !== 2 || JSON.parse(visualReview.stdout).review?.checks?.hands?.status !== "pending") {
  throw new Error(`unified 00bot audit anatomy failed\n${visualReview.stdout}\n${visualReview.stderr}`);
}

const toneRoot = mkdtempSync(resolve(tmpdir(), "00bot-tone-report-"));
writeFileSync(resolve(toneRoot, "draft.md"), "说实话，先说结论：这是一段用于冒烟测试的短文。\n", "utf8");
const toneReport = spawnSync(
  process.execPath,
  [unifiedCli, "audit", "tone", "--workspace", toneRoot, "--target", "draft.md", "--json"],
  { encoding: "utf8" },
);
if (toneReport.status !== 0) {
  throw new Error(`unified 00bot audit tone failed\n${toneReport.stdout}\n${toneReport.stderr}`);
}
const parsedToneReport = JSON.parse(toneReport.stdout);
if (
  parsedToneReport.kind !== "00bot-copy/tone-report" ||
  parsedToneReport.schemaVersion !== "1.1" ||
  parsedToneReport.scope.files[0] !== "draft.md" ||
  typeof parsedToneReport.scope.lineMix?.proseShare !== "number" ||
  parsedToneReport.fileBreakdown?.[0]?.file !== "draft.md"
) {
  throw new Error("unified 00bot audit tone returned an unexpected report");
}

const self = run(["check"], 0);
if (!self.includes("v0.1.0: implemented")) throw new Error("self-check did not report implemented");

const example = run(["-C", "examples/synthetic-shop", "check"], 0);
if (!example.includes("v1.2.0: released")) throw new Error("synthetic example did not report released");

const initialized = mkdtempSync(resolve(tmpdir(), "00bot-factgate-cli-init-"));
run(["-C", initialized, "init", "--codex"], 0);
run(["-C", initialized, "init", "--codex"], 2);
run(["-C", initialized, "check"], 0);

const invalid = mkdtempSync(resolve(tmpdir(), "00bot-factgate-cli-invalid-"));
writeFileSync(resolve(invalid, "factgate.config.json"), "{}\n", "utf8");
run(["-C", invalid, "check"], 1);
run(["not-a-command"], 2);

const reviewRoot = mkdtempSync(resolve(tmpdir(), "00bot-factgate-cli-review-"));
cpSync(resolve("examples/synthetic-shop/reviews"), resolve(reviewRoot, "reviews"), { recursive: true });
const reviewArgs = ["-C", reviewRoot, "review", "validate", "reviews/hotfix.json", "--policy", "reviews/policy.json", "--json"];
const review = JSON.parse(run(reviewArgs, 0));
if (review.route !== "hotfix" || review.authorizesExternalAction !== false) throw new Error("invalid review route or authority");
const digests = JSON.parse(run(["-C", reviewRoot, "review", "digest", "reviews/hotfix.json", "--policy", "reviews/policy.json"], 0));
const reviewPath = resolve(reviewRoot, "reviews/hotfix.json");
const record = JSON.parse(readFileSync(reviewPath, "utf8"));
if (digests.candidateDigest !== record.checks[0].candidateDigest || !/^[a-f0-9]{64}$/.test(digests.policyDigest)) {
  throw new Error("review digest mismatch");
}
record.candidate.environmentId = "production";
writeFileSync(reviewPath, JSON.stringify(record));
const blocked = JSON.parse(run(reviewArgs, 1));
if (!blocked.diagnostics.some((item) => item.code === "review.hotfix")) throw new Error("production Hotfix was not blocked");
run(["-C", reviewRoot, "review", "validate", "../outside.json", "--policy", "reviews/policy.json"], 2);

// Jev smoke tests are strictly offline, including when the invoking shell has a key.
const jevPolicyPath = resolve(reviewRoot, "reviews/policy.json");
const jevPolicy = JSON.parse(readFileSync(jevPolicyPath, "utf8"));
jevPolicy.autoReview.enabled = true;
writeFileSync(jevPolicyPath, JSON.stringify(jevPolicy));
record.candidate.environmentId = "test";
record.candidate.mode = "delivery";
writeFileSync(reviewPath, JSON.stringify(record));
const nextDigest = JSON.parse(run(["-C", reviewRoot, "review", "digest", "reviews/hotfix.json", "--policy", "reviews/policy.json"], 0));
record.checks[0].candidateDigest = nextDigest.candidateDigest;
writeFileSync(reviewPath, JSON.stringify(record));
const jevArgs = ["-C", reviewRoot, "review", "jev", "reviews/hotfix.json", "--policy", "reviews/policy.json", "--json"];
const jevPreview = JSON.parse(run(jevArgs, 0));
if (jevPreview.sent !== false || !jevPreview.request?.questions?.ui_only) throw new Error("Jev preview is not local-only");
const noKey = { ...process.env, TYPESAFE_API_KEY: "" };
const jevFailure = JSON.parse(run([...jevArgs, "--send", "--output", "jev-output"], 1, noKey));
if (jevFailure.status !== "human-required" || !jevFailure.diagnostics.some((item) => item.code === "jev.credentials")) {
  throw new Error("missing Jev credentials did not fail closed");
}
const savedReview = JSON.parse(readFileSync(resolve(reviewRoot, jevFailure.record), "utf8"));
if (savedReview.decisions.length) throw new Error("missing credentials manufactured an approval");
run([...jevArgs, "--send", "--output", "jev-output"], 2, noKey);

console.log("CLI smoke check passed (exit codes 0, 1, and 2). ");
