import { describe, expect, it } from "vitest";

import { validateSchema, type AutopilotQueueItem, type AutopilotVerificationStep, type VerificationRecipe } from "../src/index.js";
import { config, evidence, version } from "./helpers.js";

describe("public schemas", () => {
  it("accepts valid records", () => {
    expect(validateSchema("config", config)).toEqual([]);
    expect(validateSchema("version", version)).toEqual([]);
    expect(validateSchema("evidence", evidence)).toEqual([]);
  });

  it("accepts product identifiers that start with digits", () => {
    const numericConfig = structuredClone(config);
    numericConfig.project.id = "00bot-harness";
    numericConfig.repositories[0]!.id = "00bot-harness";
    expect(validateSchema("config", numericConfig)).toEqual([]);

    const numericVersion = structuredClone(version);
    numericVersion.sources[0]!.repositoryId = "00bot-harness";
    expect(validateSchema("version", numericVersion)).toEqual([]);
  });

  it("rejects absolute repository paths", () => {
    const invalid = structuredClone(config);
    invalid.paths.versions = "/private/versions";
    expect(validateSchema("config", invalid).some((item) => item.code.includes("not"))).toBe(true);
  });

  it("rejects non-semver versions", () => {
    const invalid = structuredClone(version);
    invalid.version = "1.0";
    expect(validateSchema("version", invalid)).not.toEqual([]);
  });
});

describe("verification recipe schema", () => {
  const recipe: VerificationRecipe = {
    schemaVersion: 1,
    requiredEnv: ["TEST_PORT"],
    service: { argv: ["pnpm", "start"], port: 3000 },
    checks: [{ id: "login", argv: ["pnpm", "test"], requiresService: true, repeat: 2, maxDurationMs: 5000 }],
  };

  it("accepts approved-scope checks with independent output and timing constraints", () => {
    expect(validateSchema("verification-recipe", recipe)).toEqual([]);
    expect(validateSchema("verification-recipe", {
      schemaVersion: 1, checks: [{ id: "bytes", argv: ["node", "export.js"], stdoutSha256: "f".repeat(64) }],
    })).toEqual([]);
  });

  it.each([
    { checks: [] }, { checks: [...recipe.checks, ...recipe.checks] },
    { service: { argv: ["start"], port: null } }, { service: { argv: ["../start"], port: 5000 } },
    { service: undefined }, { requiredEnv: ["NAME=value"] }, { extra: "untrusted" },
    { checks: [{ ...recipe.checks[0], argv: ["../run"] }] },
    { checks: [{ ...recipe.checks[0], argv: ["run", "&&", "next"] }] },
    { checks: [{ ...recipe.checks[0], requiresService: false }] },
    { checks: [{ ...recipe.checks[0], repeat: 21 }] },
    { checks: Array.from({ length: 6 }, (_, index) => ({ ...recipe.checks[0], id: `id${index}`, repeat: 20 })) },
  ])("rejects incomplete or unsafe checks: %j", change => {
    expect(validateSchema("verification-recipe", { ...recipe, ...change })).not.toEqual([]);
  });
});

describe("autopilot queue schema", () => {
  const step: AutopilotVerificationStep = { id: "login", argv: ["pnpm", "test", "--", "login"] };
  const item: AutopilotQueueItem = {
    schemaVersion: 1,
    id: "fix-login",
    goal: "Accept plus signs in email addresses",
    verify: [step],
  };

  it("allows variable arguments and applies path rules to the executable", () => {
    expect(validateSchema("autopilot-queue-item", item)).toEqual([]);
    const extended: AutopilotQueueItem = {
      ...item,
      priority: 10,
      enabled: false,
      dependsOn: ["prepare-db"],
      ownedPaths: ["src/auth", "tests/auth.test.ts"],
      origin: "audit-bugs",
      verify: [
        { id: "basic", argv: ["make"], cwd: "." },
        { id: "more", argv: ["./scripts/test", "--", "../cases", "/route", "a|b;c"], cwd: "app", timeoutSec: 1800 },
      ],
    };
    expect(validateSchema("autopilot-queue-item", extended)).toEqual([]);
  });

  it.each([".", "/bin/tool", "../tool", "sub/../tool", "C:\\bin\\tool", "C:/tool", "~/tool"])(
    "rejects %s in argv[0] at its exact location",
    (executable) => {
      const verify = [step, { id: "other", argv: [executable, "--"] }];
      expect(validateSchema("autopilot-queue-item", { ...item, verify })).toMatchObject([
        { path: "/verify/1/argv/0", severity: "error" },
      ]);
    },
  );

  it("rejects repeated step ids", () => {
    const verify = [step, { ...step, argv: ["make", "test"] }];
    expect(validateSchema("autopilot-queue-item", { ...item, verify })).toMatchObject([{ path: "/verify/1/id" }]);
  });

  it.each([
    { argv: [] },
    { argv: "pnpm test" },
    { argv: ["pnpm", "&&", "other"] },
    { argv: ["pnpm", 1] },
    { cwd: "../escape" },
    { timeoutSec: 0 },
    { timeoutSec: 1801 },
    { shell: true },
  ])("rejects invalid verification fields %j", (fields) => {
    expect(validateSchema("autopilot-queue-item", { ...item, verify: [{ ...step, ...fields }] })).not.toEqual([]);
  });
});

// A documented capture plan and the record of its failing baseline run.
const plan = {
  schemaVersion: 1,
  id: "login-error",
  baseUrl: "http://127.0.0.1:3000",
  viewport: { width: 1280, height: 720 },
  steps: [
    { id: "open", action: "goto", url: "/login" },
    {
      id: "email",
      action: "fill",
      selector: "#email",
      value: "user@example.invalid",
    },
    {
      id: "message",
      action: "expectText",
      selector: ".error",
      text: "Invalid password",
    },
  ],
};
const sha = "a".repeat(64);
const runId = "20261221T100000Z-ab12";
const record = {
  schemaVersion: 1,
  kind: "00bot-capture",
  planId: "login-error",
  plan: ".00bot/capture/login.json",
  planDigest: sha,
  phase: "baseline",
  runId,
  startedAt: "2026-12-21T10:00:00Z",
  finishedAt: "2026-12-21T10:00:04Z",
  revision: { commit: "b".repeat(40), dirty: false },
  tool: { playwright: "1.62.1", browser: "chromium 151.0" },
  outcome: "fail",
  failedStep: "message",
  reasons: [],
  steps: [
    {
      id: "open",
      action: "goto",
      status: "pass",
      durationMs: 310,
      screenshot: { file: "step-01-open.png", sha256: sha, bytes: 18234 },
    },
    {
      id: "message",
      action: "expectText",
      status: "fail",
      durationMs: 5000,
      error: "Expected text was not found in .error",
    },
  ],
  video: { file: "video.webm", sha256: sha, bytes: 120044 },
  blockedRequests: 1,
  media: `$ZEROBOT_HOME/projects/shop-1a2b3c4d/captures/${runId}`,
};

describe("capture schemas", () => {
  it("accepts the documented plan and record", () => {
    expect(validateSchema("capture-plan", plan)).toEqual([]);
    expect(validateSchema("capture-record", record)).toEqual([]);
  });

  const planErrors = (change: object) =>
    validateSchema("capture-plan", { ...plan, ...change });
  const recordErrors = (change: object) =>
    validateSchema("capture-record", { ...record, ...change });

  it("rejects script actions, unused fields and non-web base URLs", () => {
    const script = { id: "x", action: "eval", script: "1" };
    const unused = { id: "x", action: "goto", url: "/", selector: "a" };
    expect(planErrors({ steps: [script] })).not.toEqual([]);
    expect(planErrors({ steps: [unused] })).not.toEqual([]);
    expect(planErrors({ baseUrl: "file:///etc/passwd" })).not.toEqual([]);
  });

  it("rejects host paths and raw media locations in records", () => {
    const hostMedia = "/var/state/.00bot/projects/x/captures/y";
    const escapingVideo = { ...record.video, file: "../video.webm" };
    expect(recordErrors({ media: hostMedia })).not.toEqual([]);
    expect(recordErrors({ plan: "/abs/login.json" })).not.toEqual([]);
    expect(recordErrors({ video: escapingVideo })).not.toEqual([]);
    expect(recordErrors({ outcome: "accepted" })).not.toEqual([]);
  });
});
