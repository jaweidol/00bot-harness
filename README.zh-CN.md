<p align="center">
  <img src="docs/assets/factgate-hero.webp" alt="00-Astro 零号星核与极光净白工程治理架构" width="100%" />
</p>

# `00bot-harness` 使用说明书

**语言：** [English](README.md) | **简体中文** | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md)

`00bot-harness` 是一套**跨平台 AI 研发治理与元机器人（Meta-Bot）工具箱**，兼容 Antigravity、Claude Code、Codex、Cursor 等主流 Agent 环境。它只解决四件日常最耗精力的事：

1. **只读找真问题（`00bot-audit`）**：在不动一行源码的前提下，对业务项目做安全越权、慢 SQL/分片、高并发死锁、巨石文件拆分、测试缺口与 `AGENTS.md` 规范审计。
2. **对外文案去黑话与合规把关（`00bot-copy`）**：对照真实代码审校、润色或起草给客户/用户看的页面提示语、产品手册与合规免责说明。
3. **证据驱动修 Bug 与发版门禁（`FactGate` / `00bot gate`）**：用“红-绿-回归”真实运行记录证明 Bug 真修好了，防止把“改了代码”或“单测过了”误报成“已验收/已上线”。
4. **单职责机器人设计与省流巡检（`00bot` 控制面）**：一句话生成带明确边界的单职责 Bot，通过 4 探针防越界/防废话，并自动巡检定时任务 Token 浪费，一键导出到 8 大平台。

---

## 一、快速安装与环境自检（1 分钟上手）

```bash
cd /path/to/00bot-harness

# 一键编译并注册全局命令 (00bot) 与 Antigravity / Codex / Claude 技能包
bash install.sh

# 检查本地 Python / Node / 舰队与环境就绪状态
00bot doctor
```

> 安装完成后，所有能力既可以在**聊天框里用自然语言或 `/00bot-*` 口令触发**，也可以在**终端里用 `00bot` 命令直接运行**。

---

## 二、聊天框怎么用？（6 大统一技能速查表）

全部技能已收敛为 **6 个 `00bot-*` 入口**。平时直接说大白话即可自动路由；也可以输入斜杠口令精准点名（不带参数输入 `/00bot-audit` 或 `/00bot-copy` 会先展示推荐菜单，不会擅自改文件）：

| 技能入口 | 什么时候用 | 常用口令示例 |
| :--- | :--- | :--- |
| **[00bot-audit](skills/00bot-audit/SKILL.md)** | 接手项目体检、查越权漏洞、查慢 SQL/索引、排查高并发瓶颈、拆巨型文件、生成项目 `AGENTS.md` 或 `DESIGN.json` | `/00bot-audit`（先看当前项目推荐菜单）<br>`/00bot-audit security db`（联合查安全与数据库）<br>`/00bot-audit perf`（查热路径高并发瓶颈）<br>`/00bot-audit agents`（按真实代码生成 AGENTS.md） |
| **[00bot-copy](skills/00bot-copy/SKILL.md)** | 审小程序/网页提示语、去掉研发腔与 AI 翻译腔、核对文案与代码是否一致、起草用户手册、维护 `COPY_RULES.md` | `/00bot-copy review src/pages/`（审页面文案与合规）<br>`/00bot-copy polish README.md`（润色重写）<br>`/00bot-copy draft`（读代码写面向客户的产品说明） |
| **[00bot-diagnose](skills/00bot-diagnose/SKILL.md)** | 线上/联调接口报错追查首个失败节点、从 Bug 录屏抽帧排时间线、跑 Android / iOS 真机分层验证 | `/00bot-diagnose request`（查网关/多服务链路报错）<br>`/00bot-diagnose video`（FFmpeg 抽帧分析录屏）<br>`/00bot-diagnose device`（Android / iOS 真机验证） |
| **[00bot-spec](skills/00bot-spec/SKILL.md)** | 新功能动工前先探路、写 OpenSpec 变更提案与任务清单、在 FactGate 登记新版本号 | `/00bot-spec explore`（只读评估改动方案）<br>`/00bot-spec propose`（生成 proposal.md 与 tasks.md） |
| **[00bot-gate](skills/00bot-gate/SKILL.md)** | 用红-绿-回归机制修可复现 Bug、核验版本验收证据链、发版收口、沉淀修复经验笔记 | `/00bot-gate repair`（建立并验证 Repair Case）<br>`/00bot-gate acceptance`（核对需求->用例->证据覆盖率）<br>`/00bot-gate knowledge`（脱敏归档踩坑经验） |
| **[00bot-bot](skills/00bot-bot/SKILL.md)** | 创建单职责专业 Bot、跑 4 探针行为测试、扫描定时任务 Token 浪费、启动本地安全 Webhook 面板 | `/00bot-bot design`（按四段式准则创建单职责 Bot）<br>`/00bot-bot healthcheck`（巡检定时唤醒浪费与对话摩擦） |

---

## 三、终端命令行怎么用？（`00bot` CLI 速查表）

加 `--json` 可查看结构化结果。`tick` 有结果时输出一行 JSON，`schedule print` 输出调度模板。

### 1. 代码审计探针（毫秒级本地执行，零大模型 Token 消耗）

```bash
# 自动识别目标项目技术特征（前端/数据库/批处理/规范文件），输出推荐审计菜单
00bot audit menu --workspace /path/to/your-project

# 确定性校验仓库内全部 SKILL.md / AGENTS.md / README.md 语法、行数预算与相对死链
00bot audit governance --workspace /path/to/your-project

# 安全扫描目录体积分布、p50/p90/p99 分位数、碎小文件与脚本归档堆积（零文件内容读取）
00bot audit artifacts --workspace /path/to/your-project
```

### 2. FactGate 交付证据与红绿回归门禁（`00bot gate`）

生命周期由客观证据自动推导，不可人工强改：`planned -> specified -> implemented -> verified -> released`。

```bash
# 在业务项目里初始化 .factgate/ 目录、AGENTS.md（加 --codex 同步拷入 6 个 00bot-* 技能）
00bot gate -C /path/to/your-project init --codex

# 校验当前项目所有版本的文档、OpenSpec、Repair Case 与发布证据链状态
00bot gate -C /path/to/your-project check

# 为可复现 Bug 创建红-绿-回归用例（命令以安全参数数组存储，严禁拼接 shell）
00bot gate repair-create \
  --workspace /path/to/your-project \
  --case-id FIX-101 \
  --title "修复库存无索引整表锁" \
  --symptom "并发结算时触发锁等待超时" \
  --baseline-commit HEAD~1 \
  --reproduce "pytest tests/test_stock_lock.py"

# 显式运行指定阶段的复现 / 定向验证 / 回归检查
00bot gate -C /path/to/your-project repair run .factgate/repairs/FIX-101.json --phase reproduction
```

### 3. 单职责机器人设计、巡检、导出与闭环自愈

```bash
# 一句话起草单职责 Bot（加 --dry-run 先预览四段式人格与评分，不落盘）
00bot design --from "每个工作日上午 9 点扫描 GitHub 新增高优 Bug 并汇总 3 条摘要" --dry-run

# 对已创建的 Bot 运行 4 探针测试（常规执行 / 拒绝越界 / 结构化审批卡 / 空跑静默）
00bot probe 00bot

# 巡检舰队定时任务 Token 浪费 & 扫描近期对话重复摩擦
00bot routine-check
00bot transcript-check

# 将任意 Bot 一键导出为 Codex / Claude Code / Cursor / OpenAI SDK / Grok / Antigravity 原生格式
00bot export 00bot

# 在独立 Git Worktree 分支上对目标仓库执行闭环构建与自动验证（绝不污染当前工作树）
00bot autopilot --workspace /path/to/your-project --goal "补齐订单分片路由单测并通过校验"
```

### 在浏览器中运行软件工厂

登录 Codex CLI 后，从可信 Git 项目启动本地控制台，再打开启动时打印的链接。在 00bot-harness 仓库中也可用 `pnpm start` 启动。

```sh
00bot ui --workspace . --verify 'node --test'
```

可以立即运行新需求、处理队列下一项，或确认后批量处理。记录本地采纳决定前，可查看验证检查和独立审查。原机器人控制面板位于 `/bots`。详见[控制台设置和队列操作](docs/configuration.zh-CN.md#本地软件工厂控制台)。

### 4. 用 Autopilot 处理任务队列

在已有提交的 Git 仓库中，将示例保存为 `.00bot/queue/fix-login.json`。按项目实际情况修改目标和测试命令，确保测试能在新检出的代码中运行。

```json
{
  "schemaVersion": 1,
  "id": "fix-login",
  "goal": "允许使用含加号的邮箱登录，并补充回归测试。",
  "verify": [{ "id": "login", "argv": ["node", "--test", "test/login.test.js"] }],
  "priority": 10,
  "enabled": true
}
```

安装并登录 Codex CLI 后，在仓库根目录执行一次。将示例中的 `gpt-6.3-astra` 换成执行器已配置的模型 ID。加 `--every 15m` 可在前台循环运行。

```sh
00bot tick --workspace . --runner codex --model gpt-6.3-astra
```

每个周期先执行到期的巡检，再按优先级从高到低选取至多一项任务。每项默认从当时的 `HEAD` 独立开始。通过验证后，先审阅 `00bot/<run-id>` 分支再决定是否合并。创建 `.00bot/STOP` 可在下一轮或下个周期开始前暂停项目。

默认执行器是 `claude`，仅 Claude 支持 `--budget-usd`。用 `--runner verify-only` 可只执行检查，任务保留在待办队列。调度模板、Repair Case 和 `--json` 用量统计见[配置参考](docs/configuration.zh-CN.md)。

### 5. 用自动软件工厂 `00bot factory` 开发跨模块功能

登录 Codex CLI 后，在已提交登录测试的 Git 项目中用 `--plan-only` 让规划模型只读分析项目，预览需求、架构和任务依赖。

```sh
00bot factory --workspace . --runner codex --plan-only --json \
  --goal '让登录表单和 API 都接受含加号的邮箱地址' \
  --verify 'node --test test/login.test.js'
```

去掉 `--plan-only` 后重新运行。相互独立的任务在各自的 Git 工作树中并行开发。集成测试通过后，工厂会在新会话中以只读方式独立审查改动。审查通过后可在本地 `00bot/<run-id>` 分支上查看结果。`00bot tick --factory` 可按此流程处理队列任务。

### 6. 用 `00bot evolve` 发现并修复回归

```sh
00bot evolve --workspace . --scan-only --verify 'node --test'
00bot evolve --workspace . --every 15m --cycles 3 --verify 'node --test'
```

第一条命令检查已提交代码。第二条在前台执行最多三轮，优先处理可复现的失败，检查通过时处理队列任务。控制台的**持续迭代**页面可以启动一次巡检或一轮迭代。自升级、本地交付和外部适配器设置详见[持续迭代与交付](docs/configuration.zh-CN.md#持续迭代)。

---

## 四、三个最常用的实战连招

1. **接手老项目 / 大改前排雷**：
   先发 `/00bot-audit security db perf`（只读出 `#1`～`#5` 处置卡，不乱改代码）→ 你批示 `#1 #2 直接修` → 用 `/00bot-gate repair` 跑红绿回归留证 → 用 `/00bot-gate knowledge` 把踩坑规则记入知识库。
2. **让 AI 以后在业务仓里不再瞎写代码**：
   在业务项目下发 `/00bot-audit agents`，它会自动核对真实目录、`package.json` / `pom.xml` 和测试命令，生成贴合项目现状的 `AGENTS.md`，并自动跑 `00bot audit governance` 确认零死链。
3. **发版前检查对外页面与说明**：
   发 `/00bot-copy review <前端目录或 README.md>`，自动对照后端源码抓出写错的规则数字、研发黑话和违规承诺词，直接给出可复制替换的人话改稿。

---

## 五、MCP 原生工具列表（供各 IDE 自动调用）

通过 [mcp_config.json](mcp_config.json) 挂载 `runtime/mcp_server.py` 后，宿主环境可直接调用以下 10 个工具：

- **审计与探针**：`00bot_audit_router`、`00bot_audit_governance`、`00bot_scan_artifacts`
- **交付门禁**：`00bot_factgate_check`
- **机器人治理**：`00bot_design_bot`、`00bot_probe_bot`、`00bot_routine_healthcheck`、`00bot_transcript_healthcheck`、`00bot_export_bot`、`00bot_record_lesson`

---

## 六、项目目录与文档地图（为什么仓库里有几十个 `.md`？）

你平时**只需要看当前这份 `README.zh-CN.md`**。仓库里其余 Markdown 按用途严格分层，互不干扰：

```text
00bot-harness/
├── README.zh-CN.md / README.md   # 【人看的唯一主说明书】（另有繁中/日文版）
├── AGENTS.md                     # 【给 AI 看的本仓开发红线】
├── bin/                          # 统一命令行入口 (00bot, 00bot-autopilot, 00bot-mcp)
├── runtime/                      # Python 控制面源码 (harness, autopilot, factory, mcp_server, web_ui, bridges)
├── src/ + schemas/               # TypeScript 证据面源码与 JSON Schema (FactGate 核心)
├── skills/                       # 【给 AI 按需加载的 6 大技能包】（内含 30+ 份细分 references/*.md，人无需逐篇翻阅）
│   ├── 00bot-audit/              #   ├─ 12 份代码/SQL/高并发/文档审计子规程 + 2 个探针脚本
│   ├── 00bot-copy/               #   ├─ 5 份文案审校/润色/起草/合规预设子规程
│   ├── 00bot-bot/                #   ├─ 4 份机器人设计/巡检/UI/poteto 纪律子规程
│   ├── 00bot-diagnose/           #   ├─ 5 份请求链路/录屏抽帧/Android & iOS 真机规程
│   ├── 00bot-gate/               #   ├─ 7 份验收/红绿回归/发布/测试夹具规程与报告模板
│   └── 00bot-spec/               #   └─ 1 份版本立项与 OpenSpec 四阶段规程
├── docs/                         # 进阶架构图与历史发版证据归档
│   ├── README.md                 #   ├─ 文档导航索引
│   ├── architecture.zh-CN.md     #   ├─ 双平面深度架构图（维护底层代码时再看）
│   └── requirements/ & evidence/ #   └─ 历次版本的历史需求与验收存档（供 00bot gate check 机器核验）
├── examples/synthetic-shop/      # 纯虚构端到端自动化测试样例（CI 回归夹具）
└── tests/                        # 全部自动化测试：TypeScript (*.test.ts) + Python (tests/python/)
```

### 开发自检命令（修改本仓库自身源码后运行）

```bash
pnpm check
```
该命令执行 TypeScript 类型检查、Vitest 单测、CLI 冒烟、文档链接与资源检查、敏感信息扫描及 Python 回归测试。
