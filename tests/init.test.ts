import { mkdtempSync, readFileSync, readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { initializeProject } from "../src/init.js";

describe("init", () => {
  it("creates config and optional 00bot entry plus unified specialist skills", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-init-"));
    const created = initializeProject(root, true);
    expect(created.every((item) => !item.includes("\\"))).toBe(true);
    expect(created).toContain("factgate.config.json");
    expect(created).toContain("AGENTS.md");
    expect(readFileSync(join(root, "AGENTS.md"), "utf8")).toContain("FactGate facts");
    expect(readFileSync(join(root, ".agents/skills/00bot-spec/SKILL.md"), "utf8")).toContain("FactGate");
    expect(
      readdirSync(join(root, ".agents/skills"), { withFileTypes: true })
        .filter((entry) => entry.isDirectory())
        .map((entry) => entry.name)
        .sort(),
    ).toEqual([
      "00bot",
      "00bot-audit",
      "00bot-bot",
      "00bot-copy",
      "00bot-diagnose",
      "00bot-gate",
      "00bot-spec",
    ]);
    expect(created).toContain(".agents/skills/00bot/SKILL.md");
    expect(created).toContain(".agents/skills/00bot/references/router.md");
    expect(created).toContain(".agents/skills/00bot-audit/scripts/verify_governance.py");
    expect(created).toContain(".agents/skills/00bot-audit/references/bug-hunt.md");
    expect(created).toContain(".agents/skills/00bot-audit/references/mysql-transactions.md");
    expect(created).toContain(".agents/skills/00bot-audit/scripts/bug_scan.py");
    expect(created).toContain(".agents/skills/00bot-audit/scripts/bug_scan.mjs");
    expect(created).toContain(".agents/skills/00bot-audit/references/image-quality.md");
    expect(created).toContain(".agents/skills/00bot-audit/scripts/image_audit.py");
    expect(created).toContain(".agents/skills/00bot-gate/assets/report-template.md");
    expect(created).toContain(".agents/skills/00bot-gate/references/scenario-matrix.md");
    expect(created).toContain(".agents/skills/00bot-gate/references/local-verification.md");
    expect(created).toContain(".agents/skills/00bot-diagnose/SKILL.md");
    expect(created).toContain(".agents/skills/00bot-diagnose/references/video-frame-review.md");
    expect(created).toContain(".agents/skills/00bot-diagnose/scripts/extract-frames.mjs");
    expect(created).toContain(".agents/skills/00bot-diagnose/references/android-mobile-mcp.md");
    expect(created).toContain(".agents/skills/00bot-diagnose/references/ios-appium-xcuitest.md");
    expect(created).toContain(".agents/skills/00bot-copy/references/collaboration-messages.md");
  });

  it("refuses to overwrite existing files", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-init-safe-"));
    initializeProject(root, false);
    expect(() => initializeProject(root, false)).toThrow("refusing to overwrite");
  });
});
