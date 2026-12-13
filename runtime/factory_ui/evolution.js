import { badge, el, fmt, money, shortHash } from "./elements.js";

const phaseLabels = {
  starting: ["准备中", "blue"], scanning: ["巡检中", "blue"], assessing: ["自评中", "blue"],
  building: ["开发中", "blue"], running: ["运行中", "blue"], evaluating: ["复测中", "blue"],
  delivering: ["交付中", "blue"], promoting: ["发布流程进行中", "blue"], finished: ["本轮结束"],
};
const outcomeLabels = {
  clean: ["检查通过", "good"], discovered: ["发现可复现问题", "warn"],
  inconclusive: ["巡检结果未确认", "warn"], refused: ["未能启动", "warn"],
  stopped: ["已停止", "warn"], failed: ["失败", "bad"], error: ["出错", "bad"],
  converged: ["修复已收敛", "good"], delivered: ["本地交付完成", "good"],
  published: ["命令行发布完成", "good"], skipped: ["本轮跳过"], blocked: ["已阻塞", "warn"],
  limit: ["达到运行限制", "warn"], busy: ["项目忙碌", "warn"], unchanged: ["无变更"],
  improved: ["确认改进", "good"], regressed: ["出现回归", "bad"], running: ["运行中", "blue"],
};
const promotionLabels = {
  ready: ["已准备"], deployed: ["部署已记录", "blue"], healthy: ["健康检查通过", "good"],
  published: ["命令行发布完成", "good"], health_failed: ["健康检查失败", "bad"], rolled_back: ["已回滚", "warn"],
};
const sources = { discovery: "巡检发现", queue: "任务队列", self: "工厂自评" };
const percent = new Intl.NumberFormat("zh-CN", {style: "percent", maximumFractionDigits: 1});
const discoveryReasons = new Map([
  ["All verification steps passed.", "所有验证步骤均已通过。"],
  ["Verification reproduced the same failure on two clean checkouts.", "两次独立检出均复现了同一故障。"],
  ["The failure did not reproduce on a fresh checkout.", "重新检出后未能复现该故障。"],
  ["Check the verification environment, dependencies and command configuration.", "请检查验证环境、依赖和命令配置。"],
  ["No verification steps detected. Supply --verify.", "未检测到验证步骤。请使用 --verify 指定验证命令。"],
  ["Verification timed out.", "验证超时。"],
  ["Verification found zero tests.", "未发现可运行的测试。"],
  ["Discovery reached --max-minutes.", "巡检已达到 --max-minutes 时间上限。"],
  ["Discovery is stopped.", "巡检已停止。"],
  ["Invalid benchmark. Supply one complete 00BOT_METRICS record.", "基准测试输出无效。请提供一条完整的 00BOT_METRICS 记录。"],
  ["Invalid verification manifest. Check the project configuration.", "验证清单无效。请检查项目配置。"],
  ["Invalid --verify command or --verify-timeout.", "--verify 命令或 --verify-timeout 设置无效。"],
  ["Another run holds this project’s lock.", "此项目已有运行正在占用锁。"],
  ["Could not complete isolated verification or save its evidence.", "无法完成隔离验证或保存验证证据。"],
]);
const discoveryCriteria = new Map([
  ["Reproduce the failing behavior at the recorded base and retain regression coverage for it.",
    "在记录的基线提交上复现故障，并为该故障保留回归测试。"],
  ["All configured verification steps must pass on a clean candidate without weakening or skipping checks.",
    "在候选版本的干净检出中执行全部已配置的检查，保持检查强度并全部通过。"],
]);
const symptoms = new Map([
  ["Assertion failure", "断言失败"], ["Syntax error", "语法错误"],
  ["Test failure", "测试失败"], ["Failure", "验证失败"],
]);

function discoveryGoal(goal) {
  const match = goal?.match(/^Diagnose and fix the behavior that failed twice on isolated checkouts of ([0-9a-f]{12})\. (.+)$/);
  if (!match) return goal;
  const [, base, detail] = match;
  const criteria = " " + [...discoveryCriteria.keys()].join(" ");
  const observations = detail.endsWith(criteria) ? detail.slice(0, -criteria.length) : detail;
  const failures = observations.replace(/\.$/, "").split(". ").map(text =>
    text.match(/^(Assertion failure|Syntax error|Test failure|Failure)(?: in (\S+))? during (detected|step-[1-9][0-9]*) \(exit ([0-9]+)\)$/));
  if (failures.some(failure => !failure)) return goal;
  const messages = failures.map(([, symptom, file, step, code]) => {
    const name = step === "detected" ? "自动检测的验证步骤" : step;
    const location = file ? ` · ${file}` : "";
    return `${name} · ${symptoms.get(symptom)}${location}（退出码 ${code}）`;
  });
  return `修复基线 ${base} 上两次复现的故障。\n${messages.join("\n")}`;
}

function reasonText(reason) {
  return discoveryReasons.get(reason) || reason;
}

function stateLabel(value, labels) {
  return value ? badge(...(Object.hasOwn(labels, value) ? labels[value] : [value])) : null;
}

function fact(label, value) {
  return value == null ? null : el("div", "", el("dt", "small muted", label), el("dd", "", value));
}

function commit(hash) {
  if (!hash) return null;
  const label = el("code", "", shortHash(hash));
  label.title = hash;
  return label;
}

function cyclePanel(evolution, controls, button, date) {
  const content = el("section", "panel stack",
    el("div", "between", el("h2", "", "持续迭代"), controls));
  if (evolution) {
    const source = Object.hasOwn(sources, evolution.source) ? sources[evolution.source] : null;
    const run = evolution.runId;
    content.append(el("div", "row", stateLabel(evolution.phase, phaseLabels),
      evolution.outcome !== "running" ? stateLabel(evolution.outcome, outcomeLabels) : null,
      evolution.updatedAt ? el("span", "small muted", `更新于 ${date(evolution.updatedAt)}`) : null));
    if (evolution.reason && evolution.reason !== evolution.discovery?.reason) {
      content.append(el("p", "", reasonText(evolution.reason)));
    }
    content.append(el("dl", "factory-facts",
      fact("迭代编号", evolution.cycleId ? el("code", "", evolution.cycleId) : null),
      fact("基线提交", commit(evolution.baseCommit)), fact("任务来源", source),
      fact("需求编号", evolution.itemId ? el("code", "", evolution.itemId) : null),
      fact("迭代间隔", evolution.every), fact("下次运行", evolution.nextAt ? date(evolution.nextAt) : null),
      fact("关联运行", run ? button(run, {run}, "link mono") : null),
    ));
  } else {
    content.append(el("p", "muted", "这个项目暂无迭代记录。"));
  }
  content.append(el("div", "evolution-command",
    el("span", "small muted", "在项目根目录启动定时迭代"),
    el("code", "", "00bot evolve --workspace . --every 15m")));
  return content;
}

function discoveryPanel(discovery) {
  const items = discovery?.items || [];
  return el("section", "panel stack",
    el("div", "between", el("h2", "", "最新巡检"), stateLabel(discovery?.outcome, outcomeLabels)),
    discovery?.reason ? el("p", "", reasonText(discovery.reason)) : null,
    discovery ? el("h3", "", `生成需求 · ${fmt(items.length)} 项`) : el("p", "muted", "暂无巡检结果。"),
    ...items.map(item => el("article", "queue-item",
      el("span", "small muted mono", item.itemId), el("p", "goal", discoveryGoal(item.goal)),
      item.acceptanceCriteria?.length ? el("div", "evolution-criteria",
        el("h3", "", "验收标准"),
        el("ul", "", ...item.acceptanceCriteria.map(criterion =>
          el("li", "", discoveryCriteria.get(criterion) || criterion)))) : null,
    )),
  );
}

function assessmentPanel(assessment) {
  const metrics = assessment?.metrics;
  const rows = metrics ? [
    ["运行次数", fmt(metrics.runs)], ["成功次数", fmt(metrics.succeeded)], ["失败次数", fmt(metrics.failed)],
    ["成功率", Number.isFinite(metrics.successRate) ? percent.format(metrics.successRate) : "—"],
    ["返工运行", fmt(metrics.reworkRuns)], ["额外轮次", fmt(metrics.extraIterations)],
    ["已记录成本", money(metrics.costUsd)],
    ["平均耗时", Number.isFinite(metrics.meanDurationMs) ? `${fmt(metrics.meanDurationMs / 1000)} 秒` : "—"],
  ] : [];
  const status = assessment?.eligible === true ? badge("可生成改进需求", "blue")
    : assessment?.eligible === false ? badge("未达到改进条件") : null;
  return el("section", "panel stack",
    el("div", "between", el("h2", "", "工厂自评"), status),
    assessment?.goal ? el("p", "goal", assessment.goal) : null,
    rows.length ? el("div", "stats", ...rows.map(([name, value]) =>
      el("div", "metric", el("small", "", name), el("strong", "", value)))) : el("p", "muted", "暂无自评记录。"),
  );
}

function evaluationPanel(evaluation, run, button) {
  const status = evaluation?.approved === true ? badge("通过", "good")
    : evaluation?.approved === false ? badge("未通过", "warn") : null;
  return el("section", "panel stack",
    el("div", "between", el("h2", "", "复测与审查"),
      el("div", "row", status, stateLabel(evaluation?.status, outcomeLabels))),
    evaluation?.reason ? el("p", "", evaluation.reason) : null,
    evaluation ? null : el("p", "muted", "暂无复测结论。"),
    run ? el("div", "row", button("查看测试验收 →", {page: "tests", run}, "link")) : null,
  );
}

function deliveryPanel(evolution) {
  const {delivery, promotion, candidateCommit} = evolution || {};
  const stages = [["merged", "本地合并"], ["deployed", "本地部署"], ["released", "本地发布"]];
  return el("section", "panel stack",
    el("h2", "", "本地版本交付"),
    !delivery && !candidateCommit && !promotion ? el("p", "muted", "暂无交付记录。") : null,
    el("dl", "factory-facts", fact("候选提交", commit(delivery?.candidateCommit || candidateCommit)),
      ...stages.map(([key, name]) => fact(name, typeof delivery?.[key] === "boolean"
        ? (delivery[key] ? badge("已完成", "good") : badge("未完成")) : null)),
      fact("发布流程", stateLabel(promotion?.status, promotionLabels)),
    ),
    el("p", "small muted", "在命令行配置本地合并、部署和发布。"),
  );
}

export function renderEvolutionControls(button, runnable) {
  return el("div", "row", button("仅巡检", {action: "scan"}, "", !runnable),
    button("运行一轮", {action: "evolve"}, "primary", !runnable));
}

export function renderEvolution(detail, button, runnable, date) {
  const evolution = detail.evolution;
  return el("div", "stack",
    cyclePanel(evolution, renderEvolutionControls(button, runnable), button, date),
    discoveryPanel(evolution?.discovery),
    el("div", "evolution-grid", assessmentPanel(evolution?.assessment),
      el("div", "stack", evaluationPanel(evolution?.evaluation, evolution?.runId, button), deliveryPanel(evolution))),
  );
}
