import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { resolveConfigPath } from "../src/config-file.js";
import { repairRunsPath } from "../src/repair.js";
import { validateProject } from "../src/validate.js";
import { config, createValidProject } from "./helpers.js";

describe("project config", () => {
  it("reads factgate.config.json", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-config-"));
    createValidProject(root);
    expect(resolveConfigPath(root)).toBe(join(root, "factgate.config.json"));
    expect(validateProject(root).ok).toBe(true);
  });

  it("reports a missing factgate.config.json", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-noconfig-"));
    const [diagnostic] = validateProject(root).diagnostics;
    expect(diagnostic?.code).toBe("config.missing");
    expect(diagnostic?.message).toContain("factgate.config.json");
  });

  it("keeps repair runs next to the configured repairs folder", () => {
    expect(repairRunsPath({ paths: { ...config.paths, repairs: ".factgate/repairs" } })).toBe(".factgate/repair-runs");
    expect(repairRunsPath({ paths: { ...config.paths, repairs: "evidence/repairs" } })).toBe("evidence/repair-runs");
    expect(repairRunsPath({ paths: { ...config.paths, repairRuns: "evidence/runs" } })).toBe("evidence/runs");
  });
});
