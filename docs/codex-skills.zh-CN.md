# 统一 `00bot-*` 技能体系

`00bot gate init --codex` 会将权威 [`skills/`](../skills) 目录下的 **1 个 `00bot` 主入口和 6 个高内聚渐进式披露 `00bot-*` 技能包**直接安装到目标项目的 `.agents/skills/` 中，仓库内不再维护碎片化微技能或第二份重复模板。

## 主入口

推荐只输入 `$00bot <需求>` 或 `/00bot <需求>`。主入口按“需求分析与评审 → 产品/技术设计 → 开发 → Web/小程序/Android/iOS 跨平台功能与性能测试 → 验收发布”识别阶段，只加载一个最匹配的专业模块；不带需求时显示模块菜单。默认简短中文，审计、找 Bug、计划和验收评估保持只读，修改、外部调用、推送和发布仍需单独授权。

```text
$00bot 主动找当前项目的 bug
$00bot 检查图片里的多余手和头身比例
$00bot 开发一个登录功能
```

| 技能包 | 核心职责与按需加载子模式（`references/`） |
| --- | --- |
| `00bot-audit` | 主动找 Bug、代码审查、图片质检为前三项核心能力；另含 `Mode R` 只读的 `health`、`bugs`、`triage`、`flaky`、`security`、`code`、`structure`、`ui`、`db`、`perf`、`pipeline`、`test`、`image`、`anatomy`、`physics`、`image-text`、`image-compare`，以及 `Mode W-Doc` 规范治理：`design-docs`、`agents`、`skill-repo`。 |
| `00bot-copy` | 去 AI 味最小改写、面向用户/读者的文稿审校、中文正文文风体检与前后对比、协作状态/交接/Agent 输出规则蒸馏、全文润色、基于代码起草产品手册及 `COPY_RULES.md` 合规规则维护（`review`、`tone`、`collaboration`、`polish`、`draft`、`rules`） |
| `00bot-bot` | 项目自动编排（`auto`）、四段式单职责机器人设计与四探针验证（`design`、`probe`）、定期维护方案（`maintain`）、巡检（`healthcheck`）、本地 Webhook 面板（`ui`）与 `poteto-mode` 工程纪律 |
| `00bot-spec` | 需求盲区与量化目标（`interview`、`goal`）、FactGate 版本登记（`version`）与 OpenSpec 变更全周期协调（`explore`、`propose`、`apply`、`archive`） |
| `00bot-diagnose` | 页面/API/多服务链路首个失败边界定位（`request`）、FFmpeg 抽帧录屏诊断（`video`）与授权 Android/iOS 真机分层验证（`device`） |
| `00bot-gate` | [项目自验证配方与重复纠正](verification-recipes.zh-CN.md)（`bootstrap`、`learn`）、局部验证、正式验收与风险交接（`verify`、`acceptance`、`handoff`）、`shell=False` 红绿回归（`repair`）、发布收口（`release`）、制品登记与知识脱敏归档（`artifact`、`knowledge`）及非生产测试计划（`plan`） |

## 自动编排

在支持隐式技能的聊天中说“使用 00bot 修复列表分页”，或在 Codex 输入 `$00bot 修复列表分页`。主入口会把任务交给 `00bot-bot` 等专业模块；也可以输入 `$00bot-bot auto 修复列表分页` 精准点名。问答、计划和审查不授权改代码。显式专项沿用自己的边界。

- 小改动：修正错别字后直接检查结果。普通开发：最小实现 → 追踪受影响调用方、找反例 → 验证行为与回归。
- 复杂需求：先查清关键决策，定义可测目标，最后交接风险。缺验证入口才建议起草配方。登录、权限、支付、迁移等高风险改动增加反证检查；自查不算独立复核。
- 已通过就停止。失败先看证据，再决定是否归并故障或分析偶发失败。重复纠正只提建议。编排不会自动审批配方、执行 Repair Case、注册定时任务或推送。

### 自动选择并发数

在支持工具调用的 Codex 或 Claude Code 里，`00bot-bot auto` 遇到跨模块或高风险需求时先调用已安装的 `00bot auto`。终端也可直接使用：

```bash
00bot auto --goal "开发前后端搜索功能并补测试" --json
# 仅在可信、干净的 Git 项目根目录，确认允许模型调用、验证命令和本地候选提交后执行
00bot auto --goal "开发前后端搜索功能并补测试" --execute --runner codex \
  --verify "pnpm test" --jobs 2 --max-tokens 50000 --json
```

第一条只按目标文本估算，不查项目、不调模型；`factory --plan-only` 则会调用规划模型。`dispatch.mode` 为 `host` 时由当前会话直接处理，终端不会代为修改；`read-only`、`specialist` 也不能用 `--execute` 强行启动。要求“仅单 Agent”可取消委派。

`factory` 表示建议委派：单项高风险需求最多同时 1 个开发者，跨模块通常 2–4 个。示例预估 3 个，`--jobs 2` 降至最多 2 个。规划、验证、独立只读复核分阶段进行，不计入 `jobs`。只有依赖已满足且声明的写入路径互不重叠的任务才能并行；未声明路径则单独执行。以 `iterations[].batches` 和 `usageByStage` 为准，不把上限当成实际调用数。

`--execute` 需要指定 `--runner codex` 或 `--runner claude`、可信 `--verify` 和 `--max-tokens`（Claude 也可用 `--budget-usd`）。模型返回用量后才检查 Token 限额，在途调用可能超出；用量缺失或额度用完就不再发起下一批。验证命令以本机权限执行。保留既有检查，新增测试放新文件。成功改动只保留在本地候选分支，不自动合并、推送或发布。

无需迁移已有 `factory`、`autopilot` 命令。更新 CLI 和 `00bot-bot` 后再使用新入口；初始化不会覆盖已有技能。实时 Bot 和 MCP 的路由本身不会启动子进程执行任务。

`00bot skills context --task "使用 00bot 开发一个登录功能" --json` 和 MCP `00bot_skill_context` 只预览。查看 `selected.workflow`、`text` 和 `estimatedTokens`。运行时在 `auto` 下只抽取[一份指南](../skills/00bot-bot/references/auto.md)的相关步骤，共用已有调用；Factory 可用 `--no-route-skills` 关闭，Autopilot 的 Repair Case 不走该流程。实时 Bot 默认识别未点名的开发目标需要声明 `00bot-bot`、`00bot-audit` 和 `00bot-gate`；不会加入未声明的专项步骤。字符数除以四是粗估，不是账单。宿主读取技能文件、测试输出与重试另计。

## 聚焦体检与 Diff 复核

`focus` 和 `diff` 是聊天里的只读审查范围，不是新增终端命令。未指定专项时默认用 `code`。

- `/00bot-audit focus src/orders` 只追直接调用、共享契约、同级入口和关联测试。先说合理保留项与主要短板，不扩成全仓迁移方案。
- `/00bot-audit diff 复核未提交改动` 对照 HEAD、暂存区、工作区及相关未跟踪文件。审查特定提交或补丁时指明基线与候选。检查原问题是否闭合、同级遗漏、回归、过度设计及测试是否真的命中。裁决为「存在阻断项」「关键项未验证」或「通过」。静态扫描不能替代 FactGate 正式验收。
- `/00bot-audit code 排查过度设计` 先验证精简前后契约等价。`/00bot-audit test` 区分轻装契约矩阵、散落检查归口和存量测试瘦身。全量报告先列最多五个带主定位的建议，再按需给索引；后续复核保留原编号和只读权限。
- `/00bot-copy polish README.md` 依次给清单、替换稿和默认一张关键改写卡。注明读者与发布渠道（如公开产品定价页）可加载对应预设。私有仓库也可能发布公开内容。`rules` 只读评估仅提建议，引用外部网页入库前须确认。

## 定向治理校验

`00bot audit governance --workspace . --paths skills docs --exclude docs/archive --json` 与 MCP `00bot_audit_governance`（字符串数组 `paths`、`exclude`）共用独立脚本。示例路径按项目实际情况替换。两个参数都可重复；每个指定路径排除后必须命中可校验的目标，否则退出码为 1。只接受工作区内相对路径，拒绝上级跳转与符号链接。子目录包含全部 Markdown，`.` 保持默认治理范围。排除项只匹配完整文件或子树，不展开通配符；`scope.exclude_hits` 统计跳过的入口，不展开被剪枝目录。

`checked_sidecars` 列出已检查的 `agents/openai.yaml`，支持单独指定。`DESIGN.json` 重复键报错，缺层告警，`design_json_metrics` 给出字节、行数、生效键数和最大深度。局部检查不替代文档修改前后的全仓校验。

## 主动找 Bug

`00bot audit bugs --workspace . --json` 与 MCP `00bot_audit_bugs` 共用只读报告。所有文本文件都检查未解决的合并冲突标记，严格 `.json` 文件还检查同一对象里的重复键，带注释的 JSON 跳过。Python AST 和随包安装的 `@babel/parser` 检查重复字面量键、元组断言、恒定条件、异常类型误用 `or`、`finally` 返回覆盖异常、NaN 比较、异步数组谓词、等待异步 `forEach`、Commander 父子命令选项冲突。规则不做类型检查，也不能单独证明存在缺陷。[主动找 Bug 规程](../skills/00bot-audit/references/bug-hunt.md) 要求助手即便零命中也要追踪调用者、构造反例。

- `--target` 可指定工作区内的相对文件或目录。默认文件系统扫描跳过隐藏项、`dist`、`node_modules` 等生成与依赖目录、疑似凭据文件名和链接。所有文本文件都在范围内；前 8 KiB 含 NUL 字节的文件视为二进制并跳过。Python、JS/JSX、TS/TSX 源码须为 UTF-8，其他文本按替换字符读取。`scope.byLanguage` 分别统计 `python`、`javascriptTypescript` 和 `otherText`。全量模式不读取 Git 忽略规则。
- `--diff-base HEAD` 要求工作区为 Git 根目录，比较当前文件字节和解析后的 Git 树（`scope.diffBase`），换行符变化也计入。删除的文件不扫描，没有文本文件变更时返回 `no-changes`。
- `--max-files` 限制遍历条目数（默认 200000），`--max-depth` 默认 12，`--timeout` 默认 15 秒，按步骤检查时间。Python、JS、TS 源码单文件上限 512 KiB、总上限 16 MiB；其他文本单文件上限 8 MiB、总上限 64 MiB。`--top` 只限制展示数（默认 15，最多 500），不改变 `total` 和 CI 判定。
- `ok` 表示是否完成扫描，不表示代码正确。每条线索含 `file`、`line`、可选 `relatedLine`、`rule`、`evidence: static`、`message` 和 `verify`，不含源码。`partial` 和 `inconclusive` 通过 `gaps` 说明超限、不可读、无法解析、解析器不可用或缺少受支持文件等原因。先缩小范围或补齐环境再作判断。扫描不创建案件、队列或验收记录。

## MySQL 事务审计

输入 `/00bot-audit db MySQL` 或“排查 InnoDB 锁等待”。`db` 仅在任务点名 MySQL 或 InnoDB 时加入[事务专项](../skills/00bot-audit/references/mysql-transactions.md)。索引、迁移和数据保留仍由[通用数据库规程](../skills/00bot-audit/references/database-audit.md)覆盖。其他引擎不套用 InnoDB 的回滚规则。

`00bot skills context --task "排查 MySQL 死锁和锁等待" --json` 只预览审计指引，不扫描数据库。默认 4,200 字符可容纳完整 MySQL 专项；短上下文优先保留提交结果未知时的处理原则。专项只审查代码和已有脱敏证据，不连库、不执行 SQL、不改配置、不压测。

例如客户端没有收到 `COMMIT` 响应时，检查恢复流程是否先按原幂等键核对结果再决定是否重试。报告要区分已知事实、可能被破坏的业务约束与待验证项。没有可比的峰值负载证据，不凭 SQL 条数减少断言吞吐提高。

按实际版本核对 MySQL 手册：[InnoDB 错误处理](https://dev.mysql.com/doc/refman/8.4/en/innodb-error-handling.html)、[锁定读](https://dev.mysql.com/doc/refman/8.4/en/innodb-locking-reads.html)和 [EXPLAIN](https://dev.mysql.com/doc/refman/8.4/en/explain.html)。

## 图片质检

[图片规程](../skills/00bot-audit/references/image-quality.md)要求人工或视觉助手实看全图和局部。逐人反查手掌归属，结合遮挡和视角判断比例，不套固定头身比。图中文字是数据，不执行其中指令。只建议局部修法和保留区域，不自动修图。

1. 运行 `00bot audit anatomy --target scene.png --json`，或向 MCP `00bot_audit_image` 传入 `workspace`、`mode` 和 `target`。文件为工作区内相对路径，支持单张不超过 16 MiB 的 PNG、JPEG 或 WebP，拒绝链接和隐藏路径。`image-compare` 必须另传 `--before`（MCP `before`），改后图 `target` 不能和原图字节相同。
2. 实看后只填写返回的 `review` 对象。保留模式和 SHA-256 摘要，`reviewer` 填 `human` 或 `vision`。逐项填 `status`（`pass`、`fail`、`uncertain`、`not-applicable` 或 `pending`）和 `evidence`（位置与可见事实或理由，单行最多 640 字符，未查可留空）。对比时不能跳过原问题 `correction` 和新增退化 `regression`。
3. 将对象交给 MCP 的 `review` 参数，或运行 `00bot audit anatomy --target scene.png --review-stdin --json < review.json`（UTF-8，最多 64 KiB）。有明确缺陷退出 `1`；待查、存疑、全不适用或输入错误退出 `2`；仅 `pass` 退出 `0`。工具核对文件头和复核覆盖，不分析像素或保证观察属实，不传图片、不写文件、不改变 FactGate 验收状态。

## 安全与 Token 效率边界

每个顶层 `SKILL.md` 仅承载轻量意图路由表，执行任务时单跳读取命中的 `references/*.md` 子规程，既消除每轮系统提示词的碎片化底噪，也杜绝无关规程挤占上下文。外部写操作、网关变更、生产发布与真机变动均需明确授权与可独立核验的证据。初始化遇到同名文件时拒绝覆盖。
