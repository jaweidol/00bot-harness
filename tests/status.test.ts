import { mkdtempSync, rmSync, symlinkSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { deriveVersionStatus } from "../src/status.js";
import { validateEvidence, validateProject, validateVersion } from "../src/validate.js";
import { config, createValidProject, evidence, version, write } from "./helpers.js";

describe("delivery gates", () => {
  it("derives released only from complete evidence and deployment facts", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-valid-"));
    createValidProject(root);
    const result = validateProject(root);
    expect(result.ok).toBe(true);
    expect(result.versions).toHaveLength(1);
    expect(result.versions[0]?.stage).toBe("released");
  });

  it("blocks a published release without every required production deployment", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-release-"));
    createValidProject(root);
    const invalid = structuredClone(version);
    invalid.deployments = invalid.deployments.filter((item) => item.repositoryId === "web-app");
    const status = deriveVersionStatus(config, invalid, root, true);
    expect(status.stage).toBe("verified");
    expect(status.diagnostics.some((item) => item.code === "release.production-evidence")).toBe(true);
  });

  it.each([" PeNdInG ", "   "])("requires a concrete release anchor even when published (%j)", (anchor) => {
    const root = mkdtempSync(join(tmpdir(), "factgate-release-"));
    createValidProject(root);
    const record = structuredClone(version);
    record.release.anchor = anchor;
    const status = validateVersion(root, config, record);
    expect(status.stage).toBe("verified");
    expect(status.diagnostics.map((item) => item.code)).toContain("release.anchor-required");
  });

  it.each([" PeNdInG ", "   "])("requires a concrete deployment anchor per required repository (%j)", (anchor) => {
    const root = mkdtempSync(join(tmpdir(), "factgate-release-"));
    createValidProject(root);
    const record = structuredClone(version);
    record.deployments = record.deployments.map((deployment) =>
      deployment.repositoryId === "order-api" ? { ...deployment, anchor } : deployment,
    );
    const status = validateVersion(root, config, record);
    expect(status.stage).toBe("verified");
    expect(status.diagnostics.map((item) => item.code)).toEqual(
      expect.arrayContaining(["version.deployment-anchor", "release.production-evidence"]),
    );
  });

  it("counts a concrete deployment when the same repository also has an incomplete record", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-release-"));
    createValidProject(root);
    const record = structuredClone(version);
    record.deployments.unshift({ ...record.deployments[0]!, anchor: "pending" });
    const status = validateVersion(root, config, record);
    expect(status.stage).toBe("released");
    expect(status.diagnostics.map((item) => item.code)).toEqual(["version.deployment-anchor"]);
  });

  it("can report a published release with acceptance pending when policy allows it", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-release-"));
    createValidProject(root);
    const record = structuredClone(version);
    record.acceptance = { status: "pending" };
    const projectConfig = structuredClone(config);
    projectConfig.policies.requireAcceptanceBeforeRelease = false;
    const status = validateVersion(root, projectConfig, record);
    expect(status.stage).toBe("released");
    expect(status.diagnostics).toEqual([]);
  });

  it("requires complete document coverage", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-evidence-"));
    createValidProject(root);
    const invalid = structuredClone(evidence);
    invalid.documents = [];
    const diagnostics = validateEvidence(root, version, invalid);
    expect(diagnostics.some((item) => item.code === "evidence.document-missing" || item.code.startsWith("schema."))).toBe(true);
  });

  it("requires every local document reference to exist", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-document-"));
    createValidProject(root);
    rmSync(join(root, "docs/requirements/checkout.md"));
    const status = validateVersion(root, config, version);
    expect(status.stage).toBe("planned");
    expect(status.diagnostics.map((item) => item.code)).toContain("version.document-reference-missing");
  });

  it("allows an external HTTPS document reference without a network read", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-document-"));
    createValidProject(root);
    const record = structuredClone(version);
    record.documents[0]!.ref = "https://example.invalid/requirements/checkout.md";
    const status = validateVersion(root, config, record);
    expect(status.stage).toBe("released");
    expect(status.diagnostics).toEqual([]);
  });

  it("rejects unsupported document reference schemes", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-document-"));
    createValidProject(root);
    const record = structuredClone(version);
    record.documents[0]!.ref = "git+https://example.invalid/requirements/checkout.md";
    const status = validateVersion(root, config, record);
    expect(status.stage).toBe("planned");
    expect(status.diagnostics.map((item) => item.code)).toContain("version.document-reference-scheme");
  });

  it("rejects a local document symlink that resolves outside the repository", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-document-"));
    createValidProject(root);
    const outside = mkdtempSync(join(tmpdir(), "factgate-outside-"));
    write(outside, "checkout.md", "# Outside\n");
    symlinkSync(outside, join(root, "linked-docs"), "junction");
    const record = structuredClone(version);
    record.documents[0]!.ref = "linked-docs/checkout.md";
    const status = validateVersion(root, config, record);
    expect(status.stage).toBe("planned");
    expect(status.diagnostics.map((item) => item.code)).toContain("version.document-reference-path");
  });

  it("does not accept unchecked OpenSpec tasks as applied", () => {
    const root = mkdtempSync(join(tmpdir(), "factgate-openspec-"));
    createValidProject(root);
    write(root, "openspec/changes/reliable-checkout/tasks.md", "- [ ] Finish implementation\n");
    const status = deriveVersionStatus(config, version, root, true);
    expect(status.stage).toBe("planned");
    expect(status.diagnostics.some((item) => item.code === "openspec.tasks-incomplete")).toBe(true);
  });
});
