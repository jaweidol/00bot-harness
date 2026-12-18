# 统一 `00bot-*` 技能体系

`00bot gate init --codex` 会将权威 [`skills/`](../skills) 目录下的 **6 个高内聚渐进式披露 `00bot-*` 技能包**直接安装到目标项目的 `.agents/skills/` 中，仓库内不再维护碎片化微技能或第二份重复模板。

| 技能包 | 核心职责与按需加载子模式（`references/`） |
| --- | --- |
| `00bot-audit` | 13 项专项审计（`Mode R` 只读：`health`、`bugs`、`security`、`code`、`structure`、`ui`、`db`、`perf`、`pipeline`、`test`；`Mode W-Doc` 规范治理：`design-docs`、`agents`、`skill-repo`）及缺陷、治理、产物探针 |
| `00bot-copy` | 面向用户/读者的文稿审校、中文正文文风体检与前后对比、全文润色、基于代码起草产品手册及 `COPY_RULES.md` 合规规则维护（`review`、`tone`、`polish`、`draft`、`rules`） |
| `00bot-bot` | 四段式单职责机器人设计与四探针验证（`design`、`probe`）、定时唤醒/对话摩擦巡检（`healthcheck`）、本地 Webhook 面板（`ui`）与 `poteto-mode` 工程纪律 |
| `00bot-spec` | FactGate 版本登记（`version`）与 OpenSpec 变更全周期协调（`explore`、`propose`、`apply`、`archive`） |
| `00bot-diagnose` | 页面/API/多服务链路首个失败边界定位（`request`）、FFmpeg 抽帧录屏诊断（`video`）与授权 Android/iOS 真机分层验证（`device`） |
| `00bot-gate` | 局部验证与正式验收（`verify`、`acceptance`、`handoff`）、`shell=False` 红绿回归 `Repair Case`（`repair`）、发布收口（`release`）、制品登记与知识脱敏归档（`artifact`、`knowledge`）及非生产夹具/通知/路由计划（`plan`） |

## 主动找 Bug

`00bot audit bugs --workspace . --json` 与 MCP `00bot_audit_bugs` 共用只读报告。Python AST 和随包安装的 `@babel/parser` 检查重复字面量键、元组断言、恒定条件、异常类型误用 `or`、`finally` 返回覆盖异常、NaN 比较、异步数组谓词、等待异步 `forEach`、Commander 父子命令选项冲突。规则不做类型检查，也不能单独证明存在缺陷。[主动找 Bug 规程](../skills/00bot-audit/references/bug-hunt.md) 要求助手即便零命中也要追踪调用者、构造反例。

- `--target` 可指定工作区内的相对文件或目录。默认文件系统扫描跳过隐藏项、`dist`、`node_modules` 等生成与依赖目录、疑似凭据文件名和链接。只检查 UTF-8 编码的 Python、JS/JSX、TS/TSX 源码，全量模式不读取 Git 忽略规则。
- `--diff-base HEAD` 要求工作区为 Git 根目录，比较当前源码字节和解析后的 Git 树（`scope.diffBase`）；换行符变化也计入。删除的文件不扫描，没有受支持的源码变更时返回 `no-changes`。
- `--max-files` 限制遍历条目数（默认 200000），`--max-depth` 默认 12，`--timeout` 默认 15 秒，按步骤检查时间。单文件上限 512 KiB，源码输入总上限 16 MiB。`--top` 只限制展示数（默认 15，最多 500），不改变 `total` 和 CI 判定。
- `ok` 表示是否完成扫描，不表示代码正确。每条线索含 `file`、`line`、可选 `relatedLine`、`rule`、`evidence: static`、`message` 和 `verify`，不含源码。`partial` 和 `inconclusive` 通过 `gaps` 说明超限、不可读、无法解析、解析器不可用或缺少受支持文件等原因。先缩小范围或补齐环境再作判断。扫描不创建案件、队列或验收记录。

## 安全与 Token 效率边界

每个顶层 `SKILL.md` 仅承载轻量意图路由表，执行任务时单跳读取命中的 `references/*.md` 子规程，既消除每轮系统提示词的碎片化底噪，也杜绝无关规程挤占上下文。外部写操作、网关变更、生产发布与真机变动均需明确授权与可独立核验的证据。初始化遇到同名文件时拒绝覆盖。
