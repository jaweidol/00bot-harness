# 统一 `00bot-*` 技能体系

`00bot gate init --codex` 会将权威 [`skills/`](../skills) 目录下的 **6 个高内聚渐进式披露 `00bot-*` 技能包**直接安装到目标项目的 `.agents/skills/` 中，仓库内不再维护碎片化微技能或第二份重复模板。

| 技能包 | 核心职责与按需加载子模式（`references/`） |
| --- | --- |
| `00bot-audit` | 12 专项全栈代码审计（`Mode R` 只读：`health`、`security`、`code`、`structure`、`ui`、`db`、`perf`、`pipeline`、`test`；`Mode W-Doc` 规范治理：`design-docs`、`agents`、`skill-repo`）及 `verify_governance.py` / `scan_artifacts.py` 确定性探针 |
| `00bot-copy` | 面向用户/读者的文稿审校、中文正文文风体检与前后对比、全文润色、基于代码起草产品手册及 `COPY_RULES.md` 合规规则维护（`review`、`tone`、`polish`、`draft`、`rules`） |
| `00bot-bot` | 四段式单职责机器人设计与四探针验证（`design`、`probe`）、定时唤醒/对话摩擦巡检（`healthcheck`）、本地 Webhook 面板（`ui`）与 `poteto-mode` 工程纪律 |
| `00bot-spec` | FactGate 版本登记（`version`）与 OpenSpec 变更全周期协调（`explore`、`propose`、`apply`、`archive`） |
| `00bot-diagnose` | 页面/API/多服务链路首个失败边界定位（`request`）、FFmpeg 抽帧录屏诊断（`video`）与授权 Android/iOS 真机分层验证（`device`） |
| `00bot-gate` | 局部验证与正式验收（`verify`、`acceptance`、`handoff`）、`shell=False` 红绿回归 `Repair Case`（`repair`）、发布收口（`release`）、制品登记与知识脱敏归档（`artifact`、`knowledge`）及非生产夹具/通知/路由计划（`plan`） |

## 安全与 Token 效率边界

每个顶层 `SKILL.md` 仅承载轻量意图路由表，执行任务时单跳读取命中的 `references/*.md` 子规程，既消除每轮系统提示词的碎片化底噪，也杜绝无关规程挤占上下文。外部写操作、网关变更、生产发布与真机变动均需明确授权与可独立核验的证据。初始化遇到同名文件时拒绝覆盖。
