import { existsSync, readFileSync, readdirSync } from "node:fs";
import { extname, resolve } from "node:path";

import { describe, expect, it } from "vitest";

const skillsRoot = resolve("skills");

function unifiedSkillDirectories(root = skillsRoot): string[] {
  return readdirSync(root, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .sort();
}

function filesBelow(root: string, directory = root): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const target = resolve(directory, entry.name);
    return entry.isDirectory() ? filesBelow(root, target) : [target.slice(root.length + 1)];
  });
}

const textResourceExtensions = new Set([".json", ".js", ".md", ".mjs", ".py", ".sh", ".txt", ".yaml", ".yml"]);

function readSkillResource(file: string): string {
  return readFileSync(resolve(skillsRoot, file), "utf8");
}

describe("bundled 00bot-* skills", () => {
  it("ships one 00bot entry plus six specialist skills with zero legacy fragmentation", () => {
    const names = unifiedSkillDirectories();
    expect(names).toEqual([
      "00bot",
      "00bot-audit",
      "00bot-bot",
      "00bot-copy",
      "00bot-diagnose",
      "00bot-gate",
      "00bot-spec",
    ]);
  });

  it("uses valid 00bot-* skill frontmatter names", () => {
    for (const directory of unifiedSkillDirectories()) {
      const contents = readFileSync(resolve(skillsRoot, directory, "SKILL.md"), "utf8");
      expect(contents).toMatch(new RegExp(`^---\\r?\\nname: ${directory}\\r?\\ndescription: [\\s\\S]+?\\r?\\n---`));
    }
  });

  it("excludes private coordinates from every textual skill resource", () => {
    const textResources = filesBelow(skillsRoot).filter((file) => textResourceExtensions.has(extname(file)));
    expect(textResources.length).toBeGreaterThan(25);

    for (const file of textResources) {
      const contents = readSkillResource(file);
      expect(contents, file).not.toMatch(/https?:\/\//i);
      expect(contents, file).not.toMatch(/[a-z][a-z0-9+.-]*:\/\//i);
      expect(contents, file).not.toMatch(/\/Users\/|[A-Za-z]:\\Users\\/);
      expect(contents, file).not.toMatch(/(?:token|secret|password)\s*[:=]\s*\S+/i);
      expect(contents, file).not.toMatch(/\b[A-F0-9]{40}\b/);
      expect(contents, file).not.toMatch(/\b[A-Z0-9]{10}\b/);
      expect(contents, file).not.toMatch(/\b\d{2,4}\s*,\s*\d{2,4}\b/);
      expect(contents, file).not.toMatch(/\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/i);
      expect(contents, file).not.toMatch(/\b(?:[a-z0-9-]+\.)+(?:corp|internal|local)\b/i);
      expect(contents, file).not.toMatch(
        /(?:bundle|package)(?:\s+(?:id|identifier))?\s*[:=]\s*[a-z][a-z0-9-]*(?:\.[a-z0-9-]+){2,}/i,
      );
    }
  });

  it("links the MySQL review directly and keeps execution outside the audit", () => {
    const skill = readSkillResource("00bot-audit/SKILL.md");
    const reference = readSkillResource("00bot-audit/references/mysql-transactions.md");
    expect(skill).toContain("(references/mysql-transactions.md)");
    expect(reference).toContain("不执行 SQL");
    expect(reference).toContain("不压测");
    expect(reference).toContain("innodb_rollback_on_timeout");
    expect(reference).toContain("SKIP LOCKED");
    expect(reference).toContain("EXPLAIN ANALYZE");
  });

  it("encodes request-diagnosis evidence and confidence boundaries", () => {
    const skill = readSkillResource("00bot-diagnose/SKILL.md");
    const reqRef = readSkillResource("00bot-diagnose/references/request-diagnosis.md");
    expect(skill).toContain("first failing boundary");
    expect(reqRef).toContain("When a trace identifier is available");
    expect(reqRef).toContain("When no trace identifier is available");
    expect(reqRef).toContain("lower confidence");
    expect(skill).toContain("final error does not identify the root cause by itself");
    expect(skill).toContain("routing");
    expect(skill).toContain("authentication or authorization");
    expect(skill).toContain("deployment or version skew");
    expect(skill).toContain("infrastructure");
  });

  it("routes collaboration-message distillation to a bundled reference", () => {
    const skill = readSkillResource("00bot-copy/SKILL.md");
    const reference = readSkillResource("00bot-copy/references/collaboration-messages.md");
    expect(skill).toContain("`collaboration`");
    expect(skill).toContain("references/collaboration-messages.md");
    expect(reference).toContain("结果先行");
    expect(reference).toContain("信息守恒");
  });

  it("routes real-device work by platform and keeps layered outcomes independent", () => {
    const skill = readSkillResource("00bot-diagnose/SKILL.md");
    const android = readSkillResource("00bot-diagnose/references/android-mobile-mcp.md");
    const ios = readSkillResource("00bot-diagnose/references/ios-appium-xcuitest.md");

    expect(skill).toContain("ask whether to test Android or iOS");
    expect(skill).toContain("references/android-mobile-mcp.md");
    expect(skill).toContain("references/ios-appium-xcuitest.md");
    expect(skill).toContain("Success at one layer never proves a later layer");
    expect(skill).toContain("installing or uninstalling");
    expect(skill).toContain("code-signing");
    expect(skill).toContain("privileged tunnel");
    expect(skill).toContain("account credentials");
    expect(skill).toContain("mutating business or production data");

    expect(android).toContain("Mobile MCP");
    expect(android).toContain("actual package identifier");
    expect(android).toContain("Do not reuse old coordinates");
    expect(android).toContain("blocked");

    expect(ios).toContain("Appium");
    expect(ios).toContain("XCUITest");
    expect(ios).toContain("WebDriverAgent");
    expect(ios).toContain("RemoteXPC");
    expect(ios).toContain("WebView inspection is disabled");
    expect(ios).toContain("reachable, trusted, and unlocked");
  });

  it("routes focused verification separately from formal acceptance", () => {
    const skill = readSkillResource("00bot-gate/SKILL.md");
    const local = readSkillResource("00bot-gate/references/local-verification.md");

    expect(skill).toContain("references/local-verification.md");
    expect(skill).toContain("full acceptance of one registered version");
    expect(skill).toContain("continue deterministic and otherwise independent checks");
    expect(local).toContain("does not decide acceptance for an entire registered version");
    expect(local).toContain("Do not create or update a full-version Evidence Manifest");
  });

  it("keeps video observation distinct from runtime and root-cause evidence", () => {
    const skill = readSkillResource("00bot-diagnose/SKILL.md");
    const sources = readSkillResource("00bot-diagnose/references/video-sources.md");
    const review = readSkillResource("00bot-diagnose/references/video-frame-review.md");

    expect(skill).toContain("Actually inspect the frames or player");
    expect(skill).toContain("Use actual decoded-frame timestamps");
    expect(skill).toContain("cannot by itself establish touch coordinates, network requests");
    expect(sources).toContain("never a URL");
    expect(sources).toContain("intentionally omits the absolute source path");
    expect(review).toContain("before the transition, the divergent state, and the stable result or recovery");
    expect(review).toContain("Sampling cannot recover information the source never captured");
  });

  it("uses the repository skills tree as the only skill source", () => {
    expect(existsSync(resolve("templates/codex/.agents/skills"))).toBe(false);
    expect(unifiedSkillDirectories()).toHaveLength(7);
  });

  it("documents the short Chinese 00bot main entry", () => {
    const skill = readSkillResource("00bot/SKILL.md");
    const sidecar = readSkillResource("00bot/agents/openai.yaml");
    expect(skill).toContain("00bot 统一入口");
    expect(skill).toContain("00bot-audit");
    expect(skill).toContain("未经授权不改文件");
    expect(skill).toContain("需求分析与评审");
    expect(skill).toContain("跨平台功能测试");
    expect(sidecar).toContain('display_name: "00bot"');
    expect(sidecar).toContain("跨平台测试、性能与验收");
  });
});
