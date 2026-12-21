#!/usr/bin/env node
// Drive one capture plan in a headless browser. Reads one JSON spec on stdin
// and prints one JSON result on stdout. Validation, host policy decisions,
// hashing and records live in capture.py; this process only drives the
// browser and writes media into the folder it is given.

import { createRequire } from "node:module";
import { existsSync, readdirSync, renameSync } from "node:fs";
import { join } from "node:path";

const ERROR_CHARS = 300;
const PACKAGES = ["playwright", "playwright-core"];
const LOCAL_HOSTS = ["localhost", "127.0.0.1", "::1"];
const MISSING_PLAYWRIGHT =
  "Playwright is not installed: add playwright or playwright-core to the " +
  "project, or set ZEROBOT_PLAYWRIGHT";

// ZEROBOT_PLAYWRIGHT first, then the project's own install, then ours.
function playwrightCandidates(workspace) {
  const own = createRequire(import.meta.url);
  const candidates = [];
  if (process.env.ZEROBOT_PLAYWRIGHT) {
    candidates.push([process.env.ZEROBOT_PLAYWRIGHT, own]);
  }
  if (workspace) {
    const project = createRequire(join(workspace, "package.json"));
    candidates.push(...PACKAGES.map((name) => [name, project]));
  }
  candidates.push(...PACKAGES.map((name) => [name, own]));
  return candidates;
}

function packageVersion(name, resolver) {
  const manifest = PACKAGES.includes(name)
    ? `${name}/package.json`
    : join(name, "package.json");
  try {
    return resolver(manifest).version;
  } catch {
    return "unknown"; // The version is informational only.
  }
}

function tryLoad(name, resolver) {
  try {
    const module = resolver(resolver.resolve(name));
    return module?.chromium ? module : null;
  } catch {
    return null; // Not installed here; the next candidate is tried.
  }
}

function loadPlaywright(workspace) {
  for (const [name, resolver] of playwrightCandidates(workspace)) {
    const module = tryLoad(name, resolver);
    if (module) return { module, version: packageVersion(name, resolver) };
  }
  return null;
}

function parseUrl(url) {
  try {
    return new URL(url);
  } catch {
    return null; // An unparsable URL is outside the boundary.
  }
}

function hostAllowed(url, allowHosts) {
  const parsed = parseUrl(url);
  if (!parsed) return false;
  if (["data:", "blob:", "about:"].includes(parsed.protocol)) return true;
  const web = ["http:", "https:", "ws:", "wss:"].includes(parsed.protocol);
  if (!web) return false;
  const host = parsed.hostname.replace(/^\[|\]$/g, "").toLowerCase();
  const local = LOCAL_HOSTS.includes(host) || /\.(localhost|test)$/.test(host);
  return local || allowHosts.includes(host);
}

function cleanError(error, outDir) {
  const lines = String(error?.message ?? error).split("\n");
  const first = lines.find((line) => line.trim()) ?? "error";
  return first.split(outDir).join("<media>").slice(0, ERROR_CHARS);
}

async function poll(check, timeout, message) {
  const deadline = Date.now() + timeout;
  while (!(await check())) {
    if (Date.now() >= deadline) throw new Error(message);
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
}

const target = (page, step) => page.locator(step.selector).first();

async function expectText(page, step, timeout) {
  await target(page, step).waitFor({ state: "attached", timeout });
  const found = async () =>
    ((await target(page, step).textContent()) ?? "").includes(step.text);
  const message = `Expected text was not found in ${step.selector}`;
  await poll(found, timeout, message);
}

const STEPS = {
  goto: (page, step, timeout, baseUrl) =>
    page.goto(new URL(step.url, baseUrl).toString(), {
      timeout,
      waitUntil: "load",
    }),
  click: (page, step, timeout) => target(page, step).click({ timeout }),
  fill: (page, step, timeout) =>
    target(page, step).fill(step.value, { timeout }),
  press: (page, step, timeout) =>
    target(page, step).press(step.key, { timeout }),
  waitFor: (page, step, timeout) =>
    target(page, step).waitFor({ state: "visible", timeout }),
  expectVisible: (page, step, timeout) =>
    target(page, step).waitFor({ state: "visible", timeout }),
  expectText,
  expectUrl: (page, step, timeout) =>
    poll(
      async () => page.url().includes(step.url),
      timeout,
      "The page URL did not match the expected value",
    ),
};

async function runStep(page, step, baseUrl, timeout) {
  const action = STEPS[step.action];
  if (!action) throw new Error(`Unsupported action ${step.action}`);
  await action(page, step, timeout, baseUrl);
}

async function preflight(spec) {
  const loaded = loadPlaywright(spec.workspace);
  if (!loaded) return { ready: false, reasons: [MISSING_PLAYWRIGHT] };
  const reasons = [];
  let browser = null;
  try {
    const launched = await loaded.module.chromium.launch({ headless: true });
    browser = `chromium ${launched.version()}`;
    await launched.close();
  } catch (error) {
    reasons.push(
      `The browser does not launch: ${cleanError(error, "\u0000")}. ` +
        `Install it with the Playwright CLI for version ${loaded.version}.`,
    );
  }
  const ready = reasons.length === 0;
  return { ready, reasons, playwright: loaded.version, browser };
}

// Every request outside the boundary is aborted and counted.
async function openContext(browser, spec, result) {
  const options = { viewport: spec.viewport };
  if (spec.video) {
    options.recordVideo = { dir: spec.outDir, size: spec.viewport };
  }
  const context = await browser.newContext(options);
  await context.route("**/*", async (route) => {
    if (hostAllowed(route.request().url(), spec.allowHosts)) {
      return route.continue();
    }
    result.blockedRequests += 1;
    return route.abort("blockedbyclient");
  });
  return context;
}

async function screenshot(page, spec, entry, index) {
  const number = String(index + 1).padStart(2, "0");
  const file = `step-${number}-${entry.id}.png`;
  try {
    const path = join(spec.outDir, file);
    await page.screenshot({ path, timeout: spec.stepTimeoutMs });
    entry.screenshot = file;
  } catch (error) {
    entry.screenshotError = cleanError(error, spec.outDir);
  }
}

async function attemptStep(page, spec, step) {
  const entry = { id: step.id, action: step.action, status: "pass" };
  const started = Date.now();
  try {
    await runStep(page, step, spec.baseUrl, spec.stepTimeoutMs);
  } catch (error) {
    entry.status = "fail";
    entry.error = cleanError(error, spec.outDir);
  }
  entry.durationMs = Date.now() - started;
  return entry;
}

// Steps after the first failure are reported as not run.
async function runSteps(page, spec) {
  const steps = [];
  let failed = false;
  for (const [index, step] of spec.steps.entries()) {
    if (failed) {
      steps.push({ id: step.id, action: step.action, status: "not-run" });
      continue;
    }
    const entry = await attemptStep(page, spec, step);
    failed = entry.status === "fail";
    await screenshot(page, spec, entry, index);
    steps.push(entry);
  }
  return steps;
}

// The recording is final only after its context closes.
async function saveVideo(video, spec, result) {
  const recorded = video ? await video.path() : null;
  if (recorded && existsSync(recorded)) {
    renameSync(recorded, join(spec.outDir, "video.webm"));
    result.video = "video.webm";
  }
  const extra = readdirSync(spec.outDir).filter(
    (name) => name.endsWith(".webm") && name !== "video.webm",
  );
  if (extra.length) result.extraFiles = extra.length;
}

async function capture(spec) {
  const loaded = loadPlaywright(spec.workspace);
  if (!loaded) {
    return { blocked: true, reasons: ["Playwright is not installed"] };
  }
  const browser = await loaded.module.chromium.launch({ headless: true });
  const result = {
    blocked: false,
    playwright: loaded.version,
    browser: `chromium ${browser.version()}`,
    steps: [],
    blockedRequests: 0,
  };
  const context = await openContext(browser, spec, result);
  const page = await context.newPage();
  result.steps = await runSteps(page, spec);
  const video = page.video();
  await context.close();
  await browser.close();
  await saveVideo(video, spec, result);
  return result;
}

async function main() {
  let input = "";
  for await (const chunk of process.stdin) input += chunk;
  const spec = JSON.parse(input);
  if (spec.mode === "ui") {
    const { auditUi } = await import("./ui_audit.mjs");
    const result = await auditUi(spec, loadPlaywright()).catch(() => ({
      blocked: true,
      reason: "UI browser failed. Check the URL and Playwright installation.",
    }));
    process.stdout.write(`${JSON.stringify(result)}\n`);
    return;
  }
  const run = spec.mode === "preflight" ? preflight : capture;
  process.stdout.write(`${JSON.stringify(await run(spec))}\n`);
}

main().catch((error) => {
  const output = { error: cleanError(error, "\u0000") };
  process.stdout.write(`${JSON.stringify(output)}\n`);
  process.exitCode = 1;
});
