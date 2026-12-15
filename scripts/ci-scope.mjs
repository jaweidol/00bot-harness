#!/usr/bin/env node

import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const DOC = /^(?:README(?:\.[^.]+)?\.md|CHANGELOG\.md|SECURITY\.md|CODE_OF_CONDUCT\.md|PROVENANCE\.md|THIRD_PARTY_NOTICES\.md|AGENTS\.md|docs\/[^/].*\.(?:md|mdx))$/i;
const ASSET = /^docs\/assets\/.+/i;
const META_DOC = /^\.github\/(?:ISSUE_TEMPLATE\/.+|PULL_REQUEST_TEMPLATE\.md)$/i;
const PYTHON = /^(?:runtime\/.*\.py|tests\/python\/.*\.py|pyproject\.toml)$/i;
const FACTGATE = /^(?:src\/.*\.ts|tests\/[^/]+\.test\.ts|templates\/.*|examples\/.*|agents\/.*|schemas\/.*|factgate\.config\.json|plugin\.json)$/i;
const SKILL = /^skills\/.+/i;
const PACKAGE_ONLY = /^(?:\.claude-plugin\/.*|\.cursor-plugin\/.*|mcp_config\.json)$/i;
const PACKAGED_DOC = /^(?:README(?:\.[^.]+)?\.md|AGENTS\.md|PROVENANCE\.md|THIRD_PARTY_NOTICES\.md|docs\/.+)$/i;
const CRITICAL = [
  /^\.github\/(?!ISSUE_TEMPLATE\/|PULL_REQUEST_TEMPLATE\.md$)/i,
  /^scripts\//i,
  /^package\.json$/i,
  /^pnpm-lock\.yaml$/i,
  /^pnpm-workspace\.yaml$/i,
  /^tsconfig(?:\.[^.]+)?\.json$/i,
  /^tsup\.config\./i,
  /^vitest\.config\./i,
  /^install\.sh$/i,
  /^Dockerfile$/i,
  /^skills\/skill-routes\.json$/i,
  /^schemas\//i,
  /^tests\/helpers\.ts$/i,
  /^src\/(?:types|schemas|validate|cli|init|status)\.ts$/i,
  /^runtime\/(?:factory_evaluation|factory_discovery|factory_git|factory_delivery|factory_evolution|tick|agent_runners|autopilot_state|work_queue)\.py$/i,
];

function scope(full, values = {}) {
  const enabled = {
    docs: false,
    assets: false,
    python: false,
    factgate: false,
    package: false,
    matrix: false,
    ...values,
  };
  return {
    full,
    sensitive: true,
    ...enabled,
    ...(full ? {
      docs: true,
      assets: true,
      python: true,
      factgate: true,
      package: true,
      matrix: true,
    } : {}),
  };
}

function classification(path) {
  if (ASSET.test(path)) return "asset";
  if (DOC.test(path)) return "docs";
  if (META_DOC.test(path)) return "docs";
  if (PYTHON.test(path)) return "python";
  if (SKILL.test(path)) return "skill";
  if (FACTGATE.test(path)) return "factgate";
  if (PACKAGE_ONLY.test(path)) return "package";
  return "unknown";
}

export function classifyFiles(paths) {
  if (!Array.isArray(paths) || paths.length === 0) return scope(true);
  if (paths.length > 80) return scope(true);
  if (paths.some(path => CRITICAL.some(pattern => pattern.test(path)))) return scope(true);
  const kinds = new Set(paths.map(classification));
  if (kinds.has("unknown")) return scope(true);
  const instructionDocs = paths.some(path => /^AGENTS\.md$/i.test(path));
  const packagedDocs = paths.some(path => PACKAGED_DOC.test(path));
  return scope(false, {
    docs: kinds.has("docs") || kinds.has("asset"),
    assets: kinds.has("asset"),
    python: kinds.has("python"),
    factgate: kinds.has("factgate") || kinds.has("skill") || instructionDocs,
    package: kinds.has("factgate") || kinds.has("skill") || kinds.has("package") || packagedDocs,
  });
}

export function planScope(entries, { event = "", ref = "", diffOk = true } = {}) {
  if (event !== "pull_request" || ref === "refs/heads/main" || !diffOk) return scope(true);
  if (!Array.isArray(entries) || entries.length === 0) return scope(true);
  if (entries.some(entry => entry.status === "D" || entry.oldPath)) return scope(true);
  const paths = entries.map(entry => entry.path);
  if (paths.some(path => CRITICAL.some(pattern => pattern.test(path)))) return scope(true);
  return classifyFiles(paths);
}

export function parseNameStatus(data) {
  if (data.includes("\0")) {
    const fields = data.split("\0").filter(Boolean);
    const entries = [];
    for (let index = 0; index < fields.length;) {
      const status = fields[index++];
      if (!/^[ACDMRTUXB][0-9]*$/.test(status)) throw new Error("invalid git name-status record");
      if (status.startsWith("R") || status.startsWith("C")) {
        const oldPath = fields[index++];
        const path = fields[index++];
        if (!oldPath || !path) throw new Error("incomplete rename record");
        entries.push({ status: status[0], oldPath, path });
      } else {
        const path = fields[index++];
        if (!path) throw new Error("incomplete git name-status record");
        entries.push({ status: status[0], path });
      }
    }
    return entries;
  }
  return data.split(/\r?\n/).filter(Boolean).map((line) => {
    const [status, ...parts] = line.split("\t");
    if (!/^[ACDMRTUXB][0-9]*$/.test(status) || parts.length === 0) {
      throw new Error("invalid git name-status line");
    }
    if (status.startsWith("R") || status.startsWith("C")) {
      if (parts.length !== 2) throw new Error("incomplete rename line");
      return { status: status[0], oldPath: parts[0], path: parts[1] };
    }
    if (parts.length !== 1) throw new Error("invalid git name-status path");
    return { status: status[0], path: parts[0] };
  });
}

function gitEntries(base, head) {
  if (!base || !head || base.startsWith("-") || head.startsWith("-")) {
    return { entries: [], ok: false };
  }
  const result = spawnSync(
    "git",
    ["diff", "--name-status", "-z", "--find-renames", `${base}...${head}`],
    { encoding: "utf8", maxBuffer: 8 * 1024 * 1024 },
  );
  if (result.status !== 0 || result.error) return { entries: [], ok: false };
  try {
    return { entries: parseNameStatus(result.stdout), ok: true };
  } catch {
    return { entries: [], ok: false };
  }
}

function argument(name, fallback = "") {
  const index = process.argv.indexOf(`--${name}`);
  return index >= 0 && process.argv[index + 1] ? process.argv[index + 1] : fallback;
}

function main() {
  const explicit = argument("files");
  let entries;
  let diffOk = true;
  if (explicit) {
    try {
      const files = explicit === "-"
        ? readFileSync(0, "utf8").split(/\r?\n/).filter(Boolean)
        : readFileSync(explicit, "utf8").split(/\r?\n/).filter(Boolean);
      entries = files.map(path => ({ status: "M", path }));
    } catch {
      entries = [];
      diffOk = false;
    }
  } else {
    const diff = gitEntries(argument("base"), argument("head"));
    entries = diff.entries;
    diffOk = diff.ok;
  }
  const result = planScope(entries, {
    event: argument("event"),
    ref: argument("ref"),
    diffOk,
  });
  if (process.argv.includes("--json")) {
    process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
  } else {
    process.stdout.write(Object.entries(result).map(([key, value]) => `${key}=${value}`).join("\n") + "\n");
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) main();
