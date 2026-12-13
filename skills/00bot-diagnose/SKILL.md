---
name: 00bot-diagnose
description: >-
  Runtime failure diagnosis and real-device validation suite: trace page, API,
  webhook, and multi-service failures to the first failing boundary (request),
  build timestamped decoded-frame timelines from recordings with extract-frames.mjs
  (video), and run authorized Android Mobile MCP or iOS Appium/XCUITest layered
  real-device checks (device). Use when diagnosing runtime request errors,
  inspecting bug recordings, or validating on physical Android/iOS devices; do not
  use for static repository audits or video editing (当用户排查接口/网关请求故障链路、分析 Bug 录屏时间线或执行经授权的 Android/iOS 真机分层测试时触发).
---

# 00bot Runtime & Device Diagnosis (`00bot-diagnose`)

Diagnosis is read-only unless explicit authorization is granted for a specific device or test action. Load only the reference matching the target layer:

| Subcommand | Diagnostic Layer | Reference (`<skill-dir>`) |
| :--- | :--- | :--- |
| `request` | Page, API, gateway, webhook, or multi-service failure: isolate the **first failing boundary** without editing code or replaying mutating writes | [references/request-diagnosis.md](references/request-diagnosis.md) |
| `video` | Visual, timing, or interaction failure in a recording: decode frame timestamps with `scripts/extract-frames.mjs` and inspect actual frames | [references/video-sources.md](references/video-sources.md) + [references/video-frame-review.md](references/video-frame-review.md) |
| `device` | Authorized physical Android or iOS validation across independent device, native, WebView, and H5 layers | Android: [references/android-mobile-mcp.md](references/android-mobile-mcp.md) · iOS: [references/ios-appium-xcuitest.md](references/ios-appium-xcuitest.md) |

## Cross-Layer Rules

### 1. Request Boundary Discipline (`request`)
- Separate user-visible client state, transport status, business-envelope status, and downstream dependency status; the final error does not identify the root cause by itself.
- When a trace identifier is available, follow entry-to-downstream spans to the earliest divergence. When no trace identifier is available, correlate bounded Network captures and logs with lower confidence and never invent a trace relationship.
- Classify into `routing`, `authentication or authorization`, `parameter or validation`, `application code`, `data state or data integrity`, `downstream dependency`, `deployment or version skew`, or `infrastructure`.

### 2. Video Observation Discipline (`video`)
- Actually inspect the frames or player (`node <skill-dir>/scripts/extract-frames.mjs doctor` and `extract <video>`). Use actual decoded-frame timestamps and state sampling density.
- Video observation cannot by itself establish touch coordinates, network requests, server state, persistent writes, or root cause; hand bounded time windows and visible divergence to `request` mode (`references/request-diagnosis.md`).

### 3. Real-Device Authorization & Layer Independence (`device`)
- If the platform is not stated and cannot be established from the active device context, ask whether to test Android or iOS before interacting with a device (load only that platform's runbook).
- Obtain explicit authorization before installing or uninstalling apps/helpers, changing code-signing or trust settings, starting a privileged tunnel, entering account credentials/secrets, or mutating business or production data.
- Report four layers independently (`Device connection`, `Native automation`, `WebView discovery`, `H5 assertion`): **Success at one layer never proves a later layer.** Return `blocked` when a device is locked, WebView inspection is disabled, or an unauthorized write is required.
