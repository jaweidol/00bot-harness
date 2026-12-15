import { badge, el, fmt, money, shortHash } from './elements.js';

const roles = new Map([
  ['planner', '规划'],
  ['builder', '构建'],
  ['reviewer', '审查'],
  ['unknown', '角色未记录'],
]);

const routes = new Map([
  ['core', ['核心模型', 'blue']], ['fast', ['快速模型', 'good']],
  ['explicit', ['指定模型']], ['default', ['执行器默认']],
]);
const routeReasons = new Map([
  ['planner', '规划'], ['reviewer', '独立审查'], ['stage-override', '阶段单独配置'],
  ['retry', '重试'], ['risk', '风险较高'], ['dependencies', '任务依赖'], ['complexity', '复杂任务'],
  ['routine', '常规任务'], ['configured', '通用模型设置'], ['runner-default', '执行器默认设置'],
]);
const contextModes = new Map([
  ['off', '已关闭'], ['standard', '标准压缩'], ['low-cache', '低缓存命中压缩'],
]);

const iterationStates = new Map([
  ['approved', ['审查通过', 'good']],
  ['changes-requested', ['要求返工', 'warn']],
  ['verification-failed', ['验证失败', 'bad']],
  ['verification-passed', ['验证通过', 'good']],
  ['conflict', ['集成冲突', 'bad']],
  ['starting', ['准备中', 'blue']],
  ['planning', ['规划中', 'blue']],
  ['building', ['构建中', 'blue']],
  ['verifying', ['验证中', 'blue']],
  ['reviewing', ['审查中', 'blue']],
  ['planned', ['已规划', 'blue']],
  ['converged', ['已收敛', 'good']],
  ['failed', ['运行失败', 'bad']],
  ['refused', ['运行被拒绝', 'warn']],
  ['limit', ['达到运行限制', 'warn']],
  ['stopped', ['已停止', 'warn']],
]);

const counters = [
  ['inputTokens', '输入'],
  ['outputTokens', '输出'],
  ['totalTokens', '合计'],
  ['cacheReadTokens', '缓存读取'],
  ['cacheWriteTokens', '缓存写入'],
];

const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 });
const list = value => Array.isArray(value) ? value : [];
const empty = message => el('p', 'muted', message);

function table(headers, rows, numeric = []) {
  const heading = headers.map((label, index) => {
    const cell = el('th', numeric.includes(index) ? 'num' : '', label);
    cell.scope = 'col';
    return cell;
  });
  return el('div', 'table-wrap', el('table', '',
    el('thead', '', el('tr', '', ...heading)),
    el('tbody', '', ...rows.map(row => el('tr', '', ...row.map(
      (value, index) => el('td', numeric.includes(index) ? 'num' : '', value),
    )))),
  ));
}

function reviewPanel(review) {
  const findings = list(review?.findings);
  const result = review?.approved === true ? badge('通过', 'good')
    : review?.approved === false ? badge('要求返工', 'warn') : null;
  let detail = empty('该轮暂无审查记录。');
  if (findings.length) {
    detail = el('ul', '', ...findings.map(text => el('li', '', text)));
  } else if (review?.approved === false) {
    detail = empty('该轮未记录具体意见。');
  } else if (review?.approved === true) {
    detail = empty('审查未提出问题。');
  }
  return el('section', 'panel stack',
    el('header', 'between', el('h2', '', '独立审查'), result), detail,
  );
}

function checksPanel(iteration, index) {
  const checks = list(iteration?.checks);
  const passed = checks.filter(check => check.passed === true).length;
  const failed = checks.filter(check => check.passed === false).length;
  const rows = checks.map(check => [
    el('span', 'mono', check.id || '—'),
    check.timedOut ? badge('超时', 'bad')
      : check.passed === true ? badge('通过', 'good')
      : check.passed === false ? badge('失败', 'bad') : badge('结果未记录'),
    fmt(check.exitCode),
    Number.isFinite(check.durationMs) ? `${fmt(check.durationMs)} ms` : '—',
    outputSummary(check),
  ]);
  const checkTotals = checks.length ? el('div', 'row',
    badge(`${fmt(checks.length)} 个步骤`),
    passed ? badge(`${fmt(passed)} 个通过`, 'good') : null,
    failed ? badge(`${fmt(failed)} 个失败`, 'bad') : null,
  ) : null;
  return el('section', 'panel stack',
    el('header', 'between', el('h2', '', iteration ? `第 ${index + 1} 轮验证步骤` : '验证步骤'), checkTotals),
    rows.length ? table(['步骤', '结果', '退出码', '耗时', '输出摘要'], rows, [2, 3])
      : empty('该轮暂无验证步骤记录。'),
  );
}

function outputSummary(check) {
  const streams = ['stdout', 'stderr'].filter(stream => check[stream]?.sha256);
  if (!streams.length) return '—';
  return el('details', 'small', el('summary', '', '查看'), ...streams.map(stream => {
    const digest = check[stream];
    const bytes = Number.isFinite(digest.bytes) ? `${fmt(digest.bytes)} 字节` : null;
    return el('div', 'row', el('span', '', stream), bytes, hashLabel(digest.sha256));
  }));
}

function requirementsPanel(run, firstIteration) {
  const requirements = list(firstIteration?.plan?.requirements);
  return el('section', 'panel stack', el('h2', '', '原始需求'),
    run.goal ? el('pre', '', run.goal) : empty('没有记录原始目标。'),
    requirements.length ? el('div', '',
      el('h3', '', '首轮规划的需求条目'),
      el('ul', '', ...requirements.map(text => el('li', '', text))),
    ) : null,
  );
}

function iterationStatus(run, iteration, isLatest) {
  const direct = iterationStates.get(iteration.status);
  if (direct) return direct;
  if (typeof iteration.passed === 'boolean') {
    return iterationStates.get(iteration.passed ? 'verification-passed' : 'verification-failed');
  }
  if (isLatest) {
    const runStatus = iterationStates.get(run.outcome) || iterationStates.get(run.phase);
    if (runStatus) return runStatus;
  }
  return ['状态未记录', 'neutral'];
}

function hashLabel(hash) {
  const label = el('span', 'mono', hash ? shortHash(hash) : '—');
  if (hash) label.title = hash;
  return label;
}

function batchPanel(iteration) {
  const batches = list(iteration?.batches);
  const rows = batches.map((batch, index) => [
    `第 ${index + 1} 批`,
    el('span', 'mono', list(batch.tasks).join('、') || '—'),
    hashLabel(batch.base),
    batch.head ? hashLabel(batch.head) : badge('未记录'),
  ]);
  return el('section', 'panel stack',
    el('header', 'between', el('h2', '', '批次集成'), iteration?.base ? el('div', 'row muted small',
      '轮次基线', hashLabel(iteration.base),
    ) : null),
    rows.length ? table(['批次', '任务', '批次基线', '集成后提交'], rows) : empty('该轮暂无批次集成记录。'),
  );
}

function retryPage(run, iterations, index) {
  const iteration = iterations[index];
  const timeline = iterations.map((item, position) => {
    const step = el('button', 'step', el('strong', '', `第 ${position + 1} 轮`),
      badge(...iterationStatus(run, item, position === iterations.length - 1)),
    );
    step.type = 'button';
    step.dataset.iteration = String(position);
    step.setAttribute('aria-pressed', String(position === index));
    return step;
  });
  const previousFeedback = iterations[index - 1]?.feedback;
  const feedback = iteration?.feedback || (index === iterations.length - 1 ? run.reason : null);
  return el('div', 'stack',
    el('section', 'panel stack',
      el('header', 'between', el('h2', '', '迭代时间线'), run.parentRunId ? el('span', 'row small muted',
        '来源运行', el('span', 'mono', run.parentRunId),
      ) : null),
      timeline.length ? el('div', 'timeline', ...timeline) : empty('暂无迭代记录。'),
    ),
    el('section', 'panel stack', el('h2', '', iteration ? `第 ${index + 1} 轮问题反馈` : '问题反馈'),
      previousFeedback ? el('div', 'stack', el('h3', '', '上轮反馈'), el('pre', '', previousFeedback)) : null,
      feedback ? el('div', 'stack',
        previousFeedback ? el('h3', '', '本轮反馈') : null, el('pre', '', feedback),
      ) : empty('该轮暂无问题反馈。'),
    ),
    batchPanel(iteration),
  );
}

function metric(label, value, detail) {
  return el('div', 'metric', el('small', '', label), el('strong', '', value),
    detail ? el('span', 'small muted', detail) : null,
  );
}

function rate(value) {
  return Number.isFinite(value) ? percent.format(value) : '—';
}

function samples(measured, total) {
  return Number.isFinite(measured) && total > 0 ? `${fmt(measured)} / ${fmt(total)} 次调用` : null;
}

function usageSummary(run) {
  const usage = run.usage ?? {};
  const budget = run.limits?.budgetUsd;
  const budgetUsed = budget > 0 && Number.isFinite(run.costUsd) ? `已使用 ${rate(run.costUsd / budget)}` : null;
  return el('section', 'panel stack',
    el('header', 'between', el('h2', '', '整次运行汇总'), run.runner ? badge(run.runner, 'blue') : null),
    el('div', 'stats',
      ...counters.map(([field, label]) => metric(`${label} Token`, fmt(usage[field]))),
      metric('已记录成本', money(run.costUsd)),
      metric('预算上限', budget === null ? '未设置' : money(budget), budgetUsed),
    ),
    el('div', 'stats',
      metric('Token 覆盖率', rate(usage.coverage), samples(usage.measuredSamples, usage.samples)),
      metric('缓存覆盖率', rate(usage.cacheCoverage), samples(usage.cacheSamples, usage.samples)),
      metric('缓存命中样本率', rate(usage.cacheHitRate), samples(usage.cacheHitSamples, usage.cacheSamples)),
      metric('缓存读取占比', rate(usage.cacheTokenRatio), '按同时上报输入与缓存读取的调用计算'),
    ),
    el('p', 'small muted', '一次执行器调用可能包含多次模型请求。Token 覆盖率按同时上报输入和输出的调用计算。— 表示缺少可显示的数据。'),
  );
}

function roleUsage(usageByStage, calls) {
  const stages = new Set([...roles.keys(), ...Object.keys(usageByStage)]);
  const rows = [];
  for (const stage of stages) {
    const usage = usageByStage[stage];
    const stageCalls = calls.filter(call => (call.stage || 'unknown') === stage);
    const count = usage?.samples ?? stageCalls.length;
    if (!count) continue;
    const cost = stageCalls.length === count && stageCalls.every(call => Number.isFinite(call.costUsd))
      ? stageCalls.reduce((total, call) => total + call.costUsd, 0) : null;
    rows.push([
      roles.get(stage) || stage,
      fmt(count),
      ...counters.map(([field]) => fmt(usage?.[field])),
      rate(usage?.coverage),
      rate(usage?.cacheCoverage),
      rate(usage?.cacheHitRate),
      rate(usage?.cacheTokenRatio),
      money(cost),
    ]);
  }
  const headers = ['角色', '调用次数', ...counters.map(([, label]) => label),
    'Token 覆盖率', '缓存覆盖率', '命中样本率', '缓存读取占比', '成本'];
  return el('section', 'panel stack', el('h2', '', '按角色统计'),
    rows.length ? table(headers, rows, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]) : empty('暂无角色用量记录。'),
  );
}

function routingSummary(routing) {
  if (!routing) return null;
  const toggle = value => value === true ? '已开启' : value === false ? '已关闭' : '—';
  const decisions = {
    selected: '已选择', none: '未命中', clarify: '需要澄清', menu: '仅显示菜单',
    error: '路由错误', disabled: '已关闭', pending: '等待中',
  };
  const skills = routing.skills || {};
  const selected = skills.skillId && skills.routeId ? `${skills.skillId}/${skills.routeId}` : '—';
  const loadedReferences = Array.isArray(skills.references) ? skills.references : [];
  const omittedReferences = Array.isArray(skills.omittedReferences) ? skills.omittedReferences : [];
  return el('section', 'panel stack', el('h2', '', '模型路由与上下文'),
    el('div', 'stats',
      metric('核心模型', routing.coreModel || '未设置'),
      metric('快速模型', routing.fastModel || '未设置'),
      metric('上下文优化', toggle(routing.optimizeContext)),
      metric('经验复用', toggle(routing.reuseLessons)),
      metric('Skill 路由', toggle(skills.enabled)),
      metric('路由决策', decisions[skills.decision] || skills.decision || '—'),
      metric('已选 Skill', selected),
      metric('正文加载', toggle(skills.contentLoaded)),
      metric('预算截断', toggle(skills.truncated)),
      metric('Skill 字符', fmt(skills.contextChars)),
      metric('节省字符', fmt(skills.savedChars)),
      metric('Skill 预算', fmt(skills.budgetChars)),
      metric('已引用经验', fmt(routing.lessonsRecalled)),
      metric('已提炼经验', fmt(routing.lessonsLearned)),
    ),
    loadedReferences.length
      ? el('p', 'small muted', `已加载参考 · ${loadedReferences.join(' · ')}`) : null,
    omittedReferences.length
      ? el('p', 'small muted', `未加载参考 · ${omittedReferences.join(' · ')}`) : null,
    skills.error ? el('p', 'small', `Skill 路由错误 · ${skills.error}`) : null,
  );
}

function callModel(call) {
  const route = routes.get(call.route);
  const reason = routeReasons.get(call.routeReason);
  return el('div', 'call-meta', el('span', 'mono', call.model || '—'),
    route ? badge(...route) : null, reason ? el('small', '', reason) : null,
    call.skillRoute ? el('small', 'mono', call.skillRoute) : null,
    call.skillDecision && call.skillDecision !== 'selected'
      ? el('small', '', `Skill · ${call.skillDecision}`) : null);
}

function callPrompt(call, index) {
  const after = fmt(call.promptChars);
  const chars = Number.isFinite(call.promptCharsBefore) ? `${fmt(call.promptCharsBefore)} → ${after}` : after;
  const mode = contextModes.get(call.contextMode);
  if (!mode && call.prefixChars == null && !call.prefixSha256) return chars;
  const detail = el('details', 'call-prompt', el('summary', '', chars),
    mode ? el('p', 'small muted', `上下文模式 · ${mode}`) : null,
    call.prefixChars != null ? el('p', 'small muted', `固定前缀 · ${fmt(call.prefixChars)} 字符`) : null,
    call.prefixSha256 ? el('div', 'call-meta', el('small', '', '前缀 SHA-256'), el('code', '', call.prefixSha256)) : null,
    call.skillContextChars != null
      ? el('p', 'small muted', `Skill 胶囊 · ${fmt(call.skillContextChars)} 字符`) : null,
    call.skillContextSha256
      ? el('div', 'call-meta', el('small', '', 'Skill SHA-256'), el('code', '', call.skillContextSha256)) : null,
  );
  detail.dataset.panelKey = `call-prompt-${index}`;
  return detail;
}

function callUsage(calls) {
  const rows = calls.map((call, index) => {
    const role = roles.get(call.stage) || call.stage || '角色未记录';
    const result = call.timedOut ? badge('超时', 'bad')
      : Number.isInteger(call.exitCode) && call.exitCode !== 0 ? badge(`退出 ${call.exitCode}`, 'bad') : null;
    return [
      el('div', 'row', el('span', '', `#${index + 1} ${role}`),
        Number.isInteger(call.iteration) ? el('span', 'small muted', `第 ${call.iteration} 轮`) : null,
        call.task ? el('span', 'small mono', call.task) : null, result,
      ),
      callModel(call),
      ...counters.map(([field]) => fmt(call.usage?.[field])),
      money(call.costUsd),
      money(call.budgetUsd),
      callPrompt(call, index),
    ];
  });
  const headers = ['调用', '模型与路由', ...counters.map(([, label]) => `${label} Token`), '成本', '预算额度', '提示字符数'];
  return el('section', 'panel stack', el('h2', '', '调用明细'),
    rows.length ? table(headers, rows, [2, 3, 4, 5, 6, 7, 8]) : empty('暂无执行器调用记录。'),
    calls.some(call => Number.isFinite(call.promptCharsBefore))
      ? el('p', 'small muted', '提示字符数依次显示优化前和发送时的长度。Token 用量由执行器上报。') : null,
  );
}

export function renderEvidence(page, run, index) {
  if (!run) return el('section', 'panel', empty('暂无运行记录。'));
  const iterations = list(run.iterations);
  const position = Number.isInteger(index) && iterations[index] ? index : iterations.length - 1;
  const iteration = iterations[position];
  if (page === 'tests') {
    return el('div', 'stack', checksPanel(iteration, position), reviewPanel(iteration?.review),
      requirementsPanel(run, iterations[0]),
    );
  }
  if (page === 'retry') return retryPage(run, iterations, position);
  const calls = list(run.calls);
  return el('div', 'stack', usageSummary(run), routingSummary(run.routing), roleUsage(run.usageByStage ?? {}, calls), callUsage(calls));
}
