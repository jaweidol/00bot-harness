import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

function filesBelow(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const target = resolve(directory, entry.name);
    return entry.isDirectory() ? filesBelow(target) : [target];
  });
}

function templateDirectory(name: "default"): string {
  return fileURLToPath(new URL(`../templates/${name}`, import.meta.url));
}

function factgateSkillsDirectory(): string {
  return fileURLToPath(new URL("../skills", import.meta.url));
}

function bundledSkillSources(): Array<{ source: string; relativePath: string }> {
  const skillsRoot = factgateSkillsDirectory();
  return readdirSync(skillsRoot, { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && (entry.name === "00bot" || entry.name.startsWith("00bot-")))
    .sort((left, right) => left.name.localeCompare(right.name))
    .flatMap((entry) => {
      const skillRoot = resolve(skillsRoot, entry.name);
      return filesBelow(skillRoot).map((source) => ({
        source,
        relativePath: `.agents/skills/${entry.name}/${relative(skillRoot, source).split(sep).join("/")}`,
      }));
    });
}

export function initializeProject(root: string, codex = false): string[] {
  const defaultRoot = templateDirectory("default");
  const sources = [
    ...filesBelow(defaultRoot).map((source) => ({
      source,
      relativePath: relative(defaultRoot, source).split(sep).join("/"),
    })),
    ...(codex ? bundledSkillSources() : []),
  ];
  for (const item of sources) {
    if (existsSync(resolve(root, item.relativePath))) throw new Error(`refusing to overwrite ${item.relativePath}`);
  }
  const created: string[] = [];
  for (const item of sources) {
    const target = resolve(root, item.relativePath);
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, readFileSync(item.source));
    created.push(item.relativePath);
  }
  for (const directory of [".factgate/versions", ".factgate/acceptance", ".factgate/repairs", ".factgate/repair-runs", "openspec/changes"]) {
    mkdirSync(resolve(root, directory), { recursive: true });
  }
  return created;
}
