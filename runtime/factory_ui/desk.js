import { badge, el, fmt, money, shortHash } from "./elements.js";
import { renderEvidence } from "./evidence.js";
import { renderEvolution, renderEvolutionControls } from "./evolution.js";

const byId = id => document.getElementById(id);
const dialog = byId("action-dialog");
const labels = {
  converged: ["已收敛", "good"], planned: ["规划完成", "blue"], running: ["运行中", "blue"],
  failed: ["运行失败", "bad"], refused: ["启动受阻", "warn"], stopped: ["已停止", "warn"],
  limit: ["已达上限", "warn"], unknown: ["状态未知", "neutral"],
  starting: ["准备中", "blue"], planning: ["规划中", "blue"], building: ["开发中", "blue"],
  verifying: ["验证中", "blue"], reviewing: ["独立审查中", "blue"],
  pending: ["待执行", "neutral"], active: ["待重试", "warn"], blocked: ["已阻塞", "bad"], done: ["已完成", "good"],
};
const pages = { desk: "工作台", evolution: "持续迭代", queue: "任务队列", tests: "测试验收", retry: "返工回放", usage: "Token 用量" };
const actions = {
  run: ["新建需求", "开始开发"], rework: ["退回修改", "启动返工"], accept: ["采纳候选版本", "记录采纳"],
  start: ["执行下一项", "开始执行"], auto: ["自动处理队列", "开始自动处理"],
  pause: ["暂停项目", "确认暂停"], resume: ["解除暂停", "解除暂停"],
  scan: ["仅巡检", "开始巡检"], evolve: ["运行一轮", "开始迭代"],
};
const selection = { project: "", run: "", round: null, page: "desk" };
let snapshot;
let project;
let config;
let detail;
let operation;
let submitting = false;
let timer;
let request;
let messageTimer;

const fragment = new URLSearchParams(location.hash.slice(1));
if (fragment.has("token")) {
  sessionStorage.setItem("00bot-token", fragment.get("token"));
  history.replaceState(null, "", location.pathname);
}

function showMessage(id, text = "") {
  byId(id).textContent = text;
  byId(id).hidden = !text;
  if (id === "message") {
    clearTimeout(messageTimer);
    if (text) messageTimer = setTimeout(() => showMessage("message"), 3500);
  }
}

async function api(route, data, signal) {
  const headers = { "X-00bot-Token": sessionStorage.getItem("00bot-token") || "" };
  if (data) headers["Content-Type"] = "application/json";
  const response = await fetch("/api/factory/" + route, {
    headers, method: data ? "POST" : "GET", body: data ? JSON.stringify(data) : undefined, signal,
  });
  const result = await response.json();
  if (response.ok) return result;
  const errors = {
    400: "请求或项目记录有误，请核对输入，并刷新当前项目。",
    401: "请使用启动工作台时终端打印的完整链接登录。",
    403: "请从工作台本机地址访问。",
    404: "找不到这个项目或运行记录，请重新选择。",
    409: "项目忙碌或队列已变更，请刷新后再试。",
  };
  throw new Error(result.detail || errors[response.status] || "项目暂时不可用，请稍后重试。");
}

function isBusy(status) {
  return status?.running || status?.locked;
}

function runnable() {
  const status = detail.dispatch;
  return !isBusy(status) && !status.paused && !status.stop;
}

function queued() {
  return detail.queue.filter(item => ["pending", "active"].includes(item.status));
}

function button(text, dataset, className = "", disabled = false) {
  const node = el("button", className, text);
  node.type = "button";
  Object.assign(node.dataset, dataset);
  node.disabled = disabled;
  return node;
}

function runLabel(run, status) {
  if (run.outcome !== "running") return labels[run.outcome] || labels.unknown;
  if (!isBusy(status)) return ["上次运行中断", "warn"];
  return labels[run.phase] || labels.running;
}

function date(value) {
  if (!value) return "—";
  return new Date(value).toLocaleString("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  });
}

function projectButton(item) {
  const status = item.dispatch;
  let description = `${item.pending} 项待处理`;
  if (!status) description = "暂不可用";
  else if (status.paused || status.stop) description = "已暂停";
  else if (isBusy(status)) description = "运行中";
  else if (item.blocked) description += ` · ${item.blocked} 项阻塞`;
  else if (item.latest && !item.pending) description = runLabel(item.latest, status)[0];
  const node = button(el("span", "", item.name), { project: item.id }, "project-link");
  node.append(el("small", "", description));
  node.title = item.id;
  node.setAttribute("aria-pressed", String(item.id === selection.project));
  if (isBusy(status)) node.classList.add("live");
  return node;
}

function renderConfig() {
  const description = [
    config.runner, `并行 ${config.jobs} 项`, `最多 ${config.maxIterations} 轮`, `${config.maxMinutes} 分钟`,
  ];
  if (config.budgetUsd != null) description.push(`预算 ${money(config.budgetUsd)}`);
  byId("config-heading").textContent = `运行设置　${description.join(" · ")}`;
  const models = [["规划", "planner"], ["开发", "builder"], ["独立审查", "reviewer"]];
  const tiers = [["核心模型", "core"], ["快速模型", "fast"]];
  byId("config").replaceChildren(
    ...models.map(([name, key]) => el("span", "", `${name} ・ ${config.models[key] || "执行器默认模型"}`)),
    ...tiers.filter(([, key]) => key in config.models)
      .map(([name, key]) => el("span", "", `${name} ・ ${config.models[key] || "未设置"}`)),
    el("span", "", config.verifySteps ? `新需求使用 ${config.verifySteps} 项指定检查` : "新需求自动检测验证步骤"));
}

function renderHeader() {
  const status = detail.dispatch;
  const queueCount = queued().length;
  byId("pending").textContent = queueCount || "";
  byId("project-key").textContent = project.id;
  const busy = isBusy(status);
  const stopped = status.paused || status.stop;
  const state = stopped ? badge(busy ? "正在暂停" : "已暂停", "warn")
    : busy ? badge("运行中", "blue") : badge("空闲");
  const controls = el("div", "row",
    button(status.paused ? "解除暂停" : "暂停项目", {action: status.paused ? "resume" : "pause"},
      "", Boolean((status.paused && busy) || (!status.paused && status.stop))));
  if (detail.run || selection.page !== "desk" || busy) {
    controls.append(button("＋ 新建需求", {action: "run"}, "primary", !runnable()));
  }
  byId("project-heading").replaceChildren(el("div", "row", el("h1", "", project.name), state), controls);
  const warnings = [];
  if (detail.error) warnings.push(detail.error);
  if (status.stop) warnings.push(`检测到 ${status.stop}，请先在本地检查停止文件。`);
  if (status.paused) warnings.push(busy ? "暂停请求已收到，当前调用结束后会在安全点停止。" : "项目已暂停。解除后可以手动派发任务。");
  if (status.running && status.action === "auto") {
    warnings.push(`自动处理队列中，已完成 ${status.attempts} 次运行。当前任务 ${status.itemId || "等待分配"}。`);
  }
  if (!busy && status.reason && status.reason !== detail.run?.reason && !stopped) warnings.push(status.reason);
  byId("warnings").hidden = !warnings.length;
  byId("warnings").replaceChildren(...warnings.map(text => el("div", "notice", text)));
}

function roundIndex() {
  const iterations = detail.run?.iterations || [];
  return iterations[selection.round] ? selection.round : iterations.length - 1;
}

function renderHistory() {
  const run = detail.run;
  byId("history").hidden = !run || ["queue", "evolution"].includes(selection.page);
  if (!run) return;
  const runs = [...detail.runs];
  if (!runs.some(entry => entry.runId === run.runId)) runs.push(run);
  byId("run").replaceChildren(new Option("跟随最新运行", ""), ...runs.map(entry => {
    const status = runLabel(entry, detail.dispatch)[0];
    return new Option(`${date(entry.startedAt)} · ${status} · ${entry.runId.slice(-4)}`, entry.runId);
  }));
  byId("run").value = selection.run;
  byId("round-picker").hidden = !["tests", "desk"].includes(selection.page) || run.iterations.length < 2;
  byId("round").replaceChildren(...run.iterations.map((_, i) => new Option(`第 ${i + 1} 轮`, String(i))));
  byId("round").value = String(roundIndex());
}

function queuePanel(preview = false) {
  const waiting = queued();
  const rows = preview ? waiting.slice(0, 2) : detail.queue;
  const controls = el("div", "row");
  if (preview) controls.append(button("查看队列 →", {page: "queue"}, "link"));
  else if (waiting.length) {
    controls.append(button("执行下一项", {action: "start"}, "", !runnable()),
      button("自动处理队列", {action: "auto"}, "primary", !runnable()));
  }
  const list = el("div", "panel stack",
    el("div", "between", el("h2", "", `任务队列 · ${waiting.length} 项待处理`), controls));
  if (!rows.length) {
    list.append(el("p", "muted", "从项目的 .00bot/queue/ 读取已启用的 JSON 任务，按优先级执行。"));
  }
  for (const item of rows) {
    const running = detail.dispatch.running && detail.dispatch.itemId === item.itemId;
    const label = running ? labels.running : labels[item.status];
    const info = el("div", "row small muted", el("span", "mono", item.itemId),
      `优先级 ${fmt(item.priority)} · 尝试 ${item.attempts} 次 · 连续失败 ${item.consecutiveFailures} 次`);
    const row = el("article", "queue-item",
      el("div", "between", info, badge(...label)), el("p", "", item.goal));
    if (item.status === "blocked") row.append(el("small", "muted", "请先修订队列任务文件，内容更新后可以重试。"));
    if (item.lastRunId) row.append(button("查看上次运行 →", {run: item.lastRunId}, "link"));
    list.append(row);
  }
  return list;
}

function taskPanel(run, index) {
  const iteration = run.iterations[index];
  const tasks = iteration?.plan?.tasks || [];
  if (!tasks.length) return null;
  const batches = iteration.batches || [];
  const calls = run.calls.filter(call => call.iteration === index + 1 && call.stage === "builder");
  const active = index === run.iterations.length - 1 && run.outcome === "running" && isBusy(detail.dispatch);
  const panel = el("section", "panel stack", el("div", "between", el("h2", "", `第 ${index + 1} 轮 · 代理分工`),
    el("span", "muted small", `${tasks.length} 项任务 · 已派发 ${batches.length} 批`)));
  const groups = batches.map(batch => tasks.filter(task => batch.tasks.includes(task.id)));
  const future = tasks.filter(task => !batches.some(batch => batch.tasks.includes(task.id)));
  if (future.length) groups.push(future);
  groups.forEach((group, i) => {
    const batch = batches[i];
    const cards = el("div", "task-list");
    for (const task of group) {
      const call = calls.find(entry => entry.task === task.id);
      let status = badge("未派发");
      if (batch?.head) status = badge("已集成", "good");
      else if (call?.timedOut || call?.exitCode) status = badge("执行失败", "bad");
      else if (call) status = badge("已返回");
      else if (batch) status = active ? badge("执行中", "blue") : badge("未完成", "warn");
      const depends = task.dependsOn.length ? "依赖 " + task.dependsOn.join("、") : "独立任务";
      cards.append(el("details", "task", el("summary", "", el("span", "mono", task.id), status),
        el("p", "muted small", `${task.role} · ${depends}`), el("p", "", task.goal)));
    }
    panel.append(el("div", "batch", el("span", "eyebrow", batch ? `第 ${i + 1} 批` : "后续任务"), cards));
  });
  if (iteration.plan.architecture) {
    panel.append(el("details", "architecture", el("summary", "", "规划与接口约定"), el("p", "", iteration.plan.architecture)));
  }
  return panel;
}

function runPanel(run) {
  const last = run.iterations.at(-1);
  const checks = last?.checks || [];
  const passed = checks.filter(check => check.passed === true).length;
  const review = last?.review?.approved;
  const summary = el("div", "row small muted", el("span", "mono", run.runId),
    [`${run.iterations.length} 轮`, run.runner, date(run.startedAt)].filter(Boolean).join(" · "));
  if (run.parentRunId) summary.append(button("查看上一版 ↗", {run: run.parentRunId}, "link"));
  const panel = el("section", "panel stack run-panel",
    el("div", "between", el("h2", "", run.workflow === "autopilot" ? "Autopilot" : "开发需求"),
      badge(...runLabel(run, detail.dispatch))),
    el("p", "goal", run.goal || "目标未记录"), summary);
  if (run.reason) panel.append(el("div", "notice", run.reason));
  if (run.mainTreeDirty) panel.append(el("p", "small muted", "本次运行从已提交的版本开始，工作区当时还有本地改动。"));
  const facts = el("div", "row facts");
  if (checks.length) facts.append(badge(`末轮检查 ${passed}/${checks.length}`, passed === checks.length ? "good" : "warn"));
  if (typeof review === "boolean") facts.append(review ? badge("独立审查通过", "good") : badge("审查退回", "warn"));
  const tokenLabel = run.usage.totalTokens == null ? "用量未上报" : `${fmt(run.usage.totalTokens)} Token`;
  facts.append(button("查看验收 →", {page: "tests"}, "link"), button("返工回放 →", {page: "retry"}, "link"),
    button(`${tokenLabel} →`, {page: "usage"}, "link"));
  panel.append(facts);
  if (detail.candidate) {
    const decision = detail.decision;
    const actions = el("div", "row");
    if (decision) actions.append(badge(`已采纳 · ${date(decision.acceptedAt)}`, "good"));
    else actions.append(button("采纳版本", {action: "accept"}, "primary"));
    actions.append(button("退回修改", {action: "rework"}, "", !runnable()));
    const version = el("div", "version",
      el("strong", "", run.candidateCommit ? "候选版本" : "已验证基线"),
      el("span", "mono", [run.branch, shortHash(detail.candidate)].filter(Boolean).join(" · ")));
    panel.append(el("div", "between decision", version, actions));
  }
  return panel;
}

function desk() {
  const run = detail.run;
  const view = el("div", "stack");
  if (run) {
    view.append(runPanel(run));
    const tasks = taskPanel(run, roundIndex());
    if (tasks) view.append(tasks);
  } else {
    const busy = isBusy(detail.dispatch);
    const panel = el("section", "panel welcome stack", el("h2", "", busy ? "正在启动工厂" : "从一个需求开始"),
      el("p", "muted", busy ? "收到第一个运行记录后自动更新。" : "写下开发目标和验收标准。工厂会拆分任务、并行开发，再运行检查和独立审查。"));
    if (!busy) panel.append(button("＋ 新建需求", {action: "run"}, "primary", !runnable()));
    view.append(panel);
  }
  if (queued().length) view.append(queuePanel(true));
  else if (detail.queue.length) view.append(queuePanel());
  view.append(el("section", "panel between",
    el("div", "row", el("h2", "", "持续迭代"), button("查看迭代 →", {page: "evolution"}, "link")),
    renderEvolutionControls(button, runnable()),
  ));
  return view;
}

function renderPage() {
  const page = selection.page;
  byId("page-title").textContent = pages[page];
  for (const node of document.querySelectorAll("nav [data-page]")) {
    if (page === node.dataset.page) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  }
  if (!detail) return;
  renderHeader();
  renderHistory();
  const view = byId("view");
  if (page === "desk") view.replaceChildren(desk());
  else if (page === "queue") view.replaceChildren(queuePanel());
  else if (page === "evolution") view.replaceChildren(renderEvolution(detail, button, runnable(), date));
  else view.replaceChildren(renderEvidence(page, detail.run, roundIndex()));
}

function panelKey(panel) {
  return panel.dataset.panelKey || panel.querySelector("summary").textContent;
}

async function refresh() {
  clearTimeout(timer);
  request?.abort();
  request = new AbortController();
  const signal = request.signal;
  try {
    const {projects, config: settings} = await api("projects", null, signal);
    const current = projects.find(item => item.id === selection.project) || projects[0];
    if (!current) throw new Error("请启动工作台时指定 Git 项目。");
    selection.project = current.id;
    if (!detail) byId("projects").replaceChildren(...projects.map(projectButton));
    const params = new URLSearchParams({project: current.id});
    if (selection.run) params.set("run", selection.run);
    const data = await api("project?" + params, null, signal);
    if (signal.aborted) return;
    const next = JSON.stringify([projects, settings, data]);
    if (snapshot !== next) {
      const sameRun = detail?.run?.runId === data.run?.runId;
      const openPanels = sameRun ? [...byId("view").querySelectorAll("details[open]")].map(panelKey) : [];
      project = current;
      config = settings;
      detail = data;
      byId("projects").replaceChildren(...projects.map(projectButton));
      byId("project").hidden = false;
      renderConfig();
      renderPage();
      for (const panel of byId("view").querySelectorAll("details")) {
        if (openPanels.includes(panelKey(panel))) panel.open = true;
      }
      snapshot = next;
    }
    byId("sync").textContent = "已同步 " + new Date().toLocaleTimeString("zh-CN", {hour12: false});
    showMessage("connection-error");
  } catch (error) {
    if (signal.aborted) return;
    byId("sync").textContent = "同步失败";
    showMessage("connection-error", error.message);
    if (selection.run && !detail) selection.run = "";
  } finally {
    if (!signal.aborted) {
      const delay = isBusy(detail?.dispatch) ? 1500 : 7000;
      timer = setTimeout(refresh, delay);
    }
  }
}

function selectRun(run = "", projectId = selection.project) {
  selection.project = projectId;
  selection.run = run;
  selection.round = null;
  detail = null;
  snapshot = null;
  byId("project").hidden = true;
  refresh();
}

function openDialog(action) {
  const context = byId("action-context");
  const payload = {project: project.id, action};
  const hasGoal = action === "run" || action === "rework";
  const dispatch = hasGoal || ["start", "auto", "scan", "evolve"].includes(action);
  if (dispatch) payload.requestId = crypto.randomUUID();
  byId("action-title").textContent = actions[action][0];
  byId("submit").textContent = actions[action][1];
  byId("goal-label").hidden = !hasGoal;
  byId("goal").disabled = !hasGoal;
  byId("goal").value = "";
  byId("goal").setCustomValidity("");
  showMessage("action-error");
  context.replaceChildren(el("div", "row", el("strong", "", project.name), el("span", "muted mono", project.id)));
  if (action === "run") {
    context.append(el("p", "", "从当前 HEAD 创建隔离分支。提交前的本地改动不会进入本次开发。"));
  } else if (action === "rework" || action === "accept") {
    payload.runId = detail.run.runId;
    context.append(el("p", "mono", `${detail.run.runId} · ${shortHash(detail.candidate)}`),
      el("p", "", action === "rework" ? "以这个版本为起点，按新要求继续开发、验证和审查。"
        : "为这个版本记录本地采纳决定。合并、交付验收和发布需单独执行。"));
  } else if (action === "start" || action === "auto") {
    const items = queued().slice(0, action === "start" ? 1 : config.autoLimit);
    payload.itemId = items[0].itemId;
    payload.digest = items[0].digest;
    if (action === "auto") {
      payload.items = items.map(({itemId, digest}) => ({itemId, digest}));
      context.append(el("p", "", `本批最多运行 ${config.autoLimit} 次，连续失败 3 次的任务会阻塞。各项独立从 HEAD 开始，共享本批时间和费用限额。`));
    }
    context.append(el("ol", "", ...items.map(item => el("li", "", el("b", "mono", item.itemId), "　", item.goal))));
  } else if (action === "scan" || action === "evolve") {
    context.append(el("p", "", action === "scan"
      ? "巡检当前已提交的版本，从可复现的问题生成需求。"
      : "巡检当前已提交的版本，按需选取一项需求执行修复、复测与审查。"));
  } else {
    context.append(el("p", "", action === "pause" ? "暂停此项目的工厂和命令行调度。正在执行的任务会在下一个安全点停止。"
      : "解除工作台设置的暂停，之后可手动发起运行。"));
  }
  if (dispatch) context.append(el("div", "notice small", byId("config-heading").textContent));
  operation = payload;
  dialog.showModal();
  if (hasGoal) byId("goal").focus();
}

byId("action-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (submitting) return;
  const goal = byId("goal");
  if (!goal.disabled) {
    if (!goal.value.trim()) {
      goal.setCustomValidity("请填写开发目标");
      goal.reportValidity();
      return;
    }
    operation.goal = goal.value.trim();
  }
  submitting = true;
  byId("submit").disabled = true;
  showMessage("action-error");
  try {
    const result = await api("action", operation);
    dialog.close();
    if (operation.requestId) {
      selection.run = "";
      selection.round = null;
      if (["run", "rework", "start"].includes(operation.action)) selection.page = "desk";
      if (["scan", "evolve"].includes(operation.action)) selection.page = "evolution";
    }
    const message = result.dispatch?.duplicate ? "此操作已提交，请查看运行记录。" : {
      accept: "已记录本地采纳决定。", pause: "已请求暂停项目。", resume: "已解除工作台暂停。",
      scan: "已启动巡检。", evolve: "已启动一轮迭代。",
    }[operation.action] || "任务已派发，进度将自动刷新。";
    showMessage("message", message);
    snapshot = null;
    await refresh();
  } catch (error) {
    showMessage("action-error", error.message);
  } finally {
    submitting = false;
    byId("submit").disabled = false;
  }
});
dialog.addEventListener("cancel", event => { if (submitting) event.preventDefault(); });
byId("goal").addEventListener("input", event => event.target.setCustomValidity(""));
byId("refresh").addEventListener("click", refresh);
byId("run").addEventListener("change", event => selectRun(event.target.value));
byId("round").addEventListener("change", event => {
  selection.round = Number(event.target.value);
  renderPage();
});
document.addEventListener("click", event => {
  const target = event.target.closest("button");
  if (!target || submitting) return;
  const data = target.dataset;
  if ("dismiss" in data) dialog.close();
  if (data.action) openDialog(data.action);
  if (data.page || data.project || data.run) {
    showMessage("message");
    selection.page = data.page || "desk";
    if (data.run || data.project) selectRun(data.run, data.project);
    else renderPage();
  }
  if (data.iteration != null) {
    selection.round = Number(data.iteration);
    renderPage();
  }
});
refresh();
