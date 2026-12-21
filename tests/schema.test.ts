import { describe, expect, it } from "vitest";

import { validateSchema, type AutopilotQueueItem, type AutopilotVerificationStep } from "../src/index.js";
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
