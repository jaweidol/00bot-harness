import { readFile } from "node:fs/promises";
import { join } from "node:path";

const SUGGESTIONS = {
  "horizontal-overflow": "Check fixed widths, long words and flex minima.",
  "mobile-viewport": "Check the viewport meta tag for width=device-width.",
  "covered-control": "Check overlays, stacking order and pointer events.",
  "missing-name": "Give the control a visible label or an accessible name.",
  "console-error": "Reproduce in DevTools and inspect the first console error.",
  "page-error": "Check the first uncaught exception and its stack in DevTools.",
  "http-error": "Check the failing route or fixture in the Network panel.",
  "request-failed": "Check local server logs and cancelled requests.",
  "pixel-change": "Compare screenshots and rule out dynamic content.",
};

function addFinding(view, rule, message) {
  view.total++;
  if (view.findings.length < view.limit) {
    view.findings.push({ rule, message, suggestion: SUGGESTIONS[rule] });
  }
}

function permitted(url, origin) {
  const parsed = new URL(url);
  return parsed.origin === origin && !parsed.username && !parsed.password;
}

async function restrictRequests(context, spec, view) {
  const origin = new URL(spec.url).origin;
  const blocked = new WeakSet();
  const deny = (route) => {
    blocked.add(route.request());
    view.blockedRequests++;
    return route.abort("blockedbyclient");
  };
  await context.routeWebSocket("**/*", (socket) => {
    view.blockedRequests++;
    return socket.close();
  });
  await context.route("**/*", async (route, request) => {
    const read = ["GET", "HEAD"].includes(request.method());
    if (!read || !permitted(request.url(), origin)) {
      return deny(route);
    }
    let response;
    try {
      response = await route.fetch({
        maxRedirects: 0,
        timeout: spec.timeoutMs,
      });
    } catch {
      return route.abort("failed");
    }
    try {
      if ([301, 302, 303, 307, 308].includes(response.status())) {
        return await deny(route);
      }
      await route.fulfill({ response });
    } finally {
      await response.dispose();
    }
  });
  context.on("requestfailed", (request) => {
    if (blocked.has(request)) return;
    const type = request.resourceType();
    addFinding(view, "request-failed", `${type} request failed`);
  });
  context.on("response", (response) => {
    if (response.status() >= 400) {
      const type = response.request().resourceType();
      addFinding(view, "http-error", `${type}: HTTP ${response.status()}`);
    }
  });
}

function watchErrors(page, view) {
  page.on("pageerror", () => {
    addFinding(view, "page-error", "Uncaught page exception");
  });
  page.on("console", (message) => {
    if (message.type() !== "error") return;
    if (message.text().startsWith("Failed to load resource:")) return;
    const { lineNumber, columnNumber } = message.location();
    const location = `line ${lineNumber + 1}, column ${columnNumber + 1}`;
    addFinding(view, "console-error", `Console error at ${location}`);
  });
}

function inspectDocument(limit) {
  function centerIfCovered(control) {
    if (control.matches(':disabled, [aria-disabled="true"]')) return;
    if (control.closest("[inert]")) return;
    const visibility = { checkOpacity: true, checkVisibilityCSS: true };
    if (!control.checkVisibility(visibility)) return;
    const rect = control.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const centerX = Math.floor(rect.left + rect.width / 2);
    const centerY = Math.floor(rect.top + rect.height / 2);
    const hit = document.elementFromPoint(centerX, centerY);
    if (!hit || control.contains(hit) || hit.control === control) return;
    return [centerX, centerY];
  }

  const root = document.documentElement;
  const controls = document.querySelectorAll(
    'button, a[href], input, select, textarea, [role="button"], [role="link"]',
  );
  const covered = [];
  let count = 0;
  for (const control of controls) {
    const center = centerIfCovered(control);
    if (!center) continue;
    count++;
    if (covered.length < limit) covered.push(center);
  }
  const navigation = performance.getEntriesByType("navigation")[0];
  const paint = performance.getEntriesByName(
    "first-contentful-paint", "paint",
  )[0];
  const ms = (value) => Number.isFinite(value) ? Math.round(value) : null;
  return {
    width: root.clientWidth,
    overflow: Math.max(0, root.scrollWidth - root.clientWidth),
    covered, count,
    timings: {
      responseStartMs: ms(navigation?.responseStart),
      domContentLoadedMs: ms(navigation?.domContentLoadedEventEnd),
      loadMs: ms(navigation?.loadEventEnd),
      firstContentfulPaintMs: ms(paint?.startTime),
    },
  };
}

async function inspectLayout(page, view) {
  const documentInfo = await page.evaluate(inspectDocument, view.limit);
  view.timings = documentInfo.timings;
  if (view.name === "mobile" && documentInfo.width > view.width + 1) {
    const size = `${documentInfo.width}px on a ${view.width}px screen`;
    addFinding(view, "mobile-viewport", `Layout viewport is ${size}`);
  }
  if (documentInfo.overflow > 1) {
    const overflow = `${documentInfo.overflow}px past the layout viewport`;
    addFinding(view, "horizontal-overflow", `Document extends ${overflow}`);
  }
  for (const [centerX, centerY] of documentInfo.covered) {
    const point = `(${centerX}, ${centerY})`;
    addFinding(view, "covered-control", `Control center covered at ${point}`);
  }
  view.total += documentInfo.count - documentInfo.covered.length;
}

async function inspectNames(context, page, view) {
  const session = await context.newCDPSession(page);
  const { nodes } = await session.send("Accessibility.getFullAXTree");
  const roles = new Set([
    "button", "link", "textbox", "combobox", "checkbox", "radio", "switch",
  ]);
  for (const node of nodes) {
    const role = node.role?.value;
    if (!node.ignored && roles.has(role) && !node.name?.value?.trim()) {
      addFinding(view, "missing-name", `Unnamed ${role} in accessibility tree`);
    }
  }
}

async function comparePixels({ before, after, width, height }) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  async function pixels(source) {
    const image = new Image();
    image.src = `data:image/png;base64,${source}`;
    await image.decode();
    if (image.width !== width || image.height !== height) {
      throw new Error("Screenshot dimensions changed");
    }
    context.drawImage(image, 0, 0);
    const rgba = context.getImageData(0, 0, width, height).data;
    return new Uint32Array(rgba.buffer);
  }
  const original = await pixels(before);
  const current = await pixels(after);
  let changed = 0;
  for (let index = 0; index < original.length; index++) {
    if (original[index] !== current[index]) changed++;
  }
  return changed;
}

async function compareScreenshot(browser, spec, view, screenshot) {
  const blank = await browser.newPage();
  try {
    const path = join(spec.baselineDir, view.screenshot);
    view.changedPixels = await blank.evaluate(comparePixels, {
      before: await readFile(path, "base64"),
      after: screenshot.toString("base64"),
      width: view.width,
      height: view.height,
    });
    if (view.changedPixels) {
      const message = `${view.changedPixels} pixels differ from the baseline`;
      addFinding(view, "pixel-change", message);
    }
  } finally {
    await blank.close();
  }
}

async function inspectViewport(browser, spec, viewport) {
  const view = {
    ...viewport, total: 0, findings: [], blockedRequests: 0, limit: spec.top,
  };
  const mobile = view.name === "mobile";
  const context = await browser.newContext({
    viewport: { width: view.width, height: view.height },
    isMobile: mobile,
    hasTouch: mobile,
    serviceWorkers: "block",
    acceptDownloads: false,
  });
  let failure = "Browser setup failed. Use Playwright with WebSocket routing.";
  try {
    await restrictRequests(context, spec, view);
    const page = await context.newPage();
    watchErrors(page, view);
    failure = "Start the local frontend and use its final URL (no redirects).";
    await page.goto(spec.url, { waitUntil: "load", timeout: spec.timeoutMs });
    try {
      await page.waitForLoadState("networkidle", { timeout: 1500 });
    } catch (error) {
      if (error.name !== "TimeoutError") throw error;
      view.busyAtSample = true;
    }
    failure = "Measurement failed. Check for navigation or old Chromium.";
    await inspectLayout(page, view);
    await inspectNames(context, page, view);
    failure = "Could not save the viewport screenshot.";
    const file = `${view.name}.png`;
    const shot = await page.screenshot({
      path: join(spec.outDir, file),
      timeout: spec.timeoutMs,
    });
    view.screenshot = file;
    failure = "Baseline comparison failed. Check PNG files and viewport sizes.";
    if (spec.baselineDir) await compareScreenshot(browser, spec, view, shot);
  } catch {
    view.error = failure;
  } finally {
    await context.close();
  }
  delete view.limit;
  return view;
}

export async function auditUi(spec, loaded) {
  if (!loaded) {
    const reason = "Install Playwright with 00bot or set ZEROBOT_PLAYWRIGHT.";
    return { blocked: true, reason };
  }
  const target = new URL(spec.url);
  const host = target.hostname.replace(/^\[|\]$/g, "");
  if (host !== spec.host || !permitted(spec.url, target.origin)) {
    return { blocked: true, reason: "Ambiguous local page URL" };
  }
  let browser;
  try {
    browser = await loaded.module.chromium.launch({
      headless: true, timeout: 10000,
    });
  } catch {
    const reason = "Chromium could not launch. In the 00bot checkout run: " +
      "pnpm exec playwright-core install chromium";
    return { blocked: true, reason };
  }
  try {
    const tool = {
      playwright: loaded.version,
      browser: `chromium ${browser.version()}`,
    };
    const viewports = [];
    for (const viewport of spec.viewports) {
      viewports.push(await inspectViewport(browser, spec, viewport));
    }
    return { tool, viewports };
  } finally {
    await browser.close();
  }
}
