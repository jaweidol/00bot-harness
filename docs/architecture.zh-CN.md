# 00bot-harness 架构图与深度分析

[English](architecture.md) | [文档索引](README.md)

本文描述 `00bot-harness 1.0.0` 的当前结构。项目由一个 Python 机器人控制面和一个 TypeScript 交付证据面组成，两者共享同一个仓库、包、命令入口、技能源和验证流程。

## 1. 架构结论

系统围绕五条约束组织。

1. 用户通过一个命令入口工作。主入口是 `00bot`，FactGate 位于 `00bot gate ...` 命名空间。
2. 机器人控制逻辑由 Python 负责，包括 Bot 设计、四探针、舰队健康检查、MCP、Autopilot、自动软件工厂、Web UI 和多平台导出。
3. 交付事实校验由 TypeScript 负责，包括 Schema、版本记录、验收证据、Repair Case、候选审核和生命周期推导。
4. Python 不复制交付规则。`factgate_bridge.py` 调用已构建的 `dist/cli.js`，让 MCP、Autopilot 和 Python CLI 得到同一判定。
5. 交付阶段来自仓库事实。文档、源码、验收、生产部署和发布锚点分别证明不同阶段，任何单一信号都不能替代后续事实。

## 2. 系统上下文

```mermaid
flowchart LR
  Human["人类操作者"]
  Host["Agent Host<br/>Codex、Claude、Cursor、Antigravity"]
  Bot["00bot-harness"]
  Repo["Git 仓库与项目文件"]
  SCM["GitHub / CI / 发布系统"]
  Deploy["测试、预发和生产环境"]
  LLM["可选模型服务<br/>OpenAI、Anthropic、Gemini、xAI、Ollama"]
  Review["可选 Jev 审核服务"]

  Human -->|"CLI、Web UI"| Bot
  Host -->|"MCP JSON-RPC"| Bot
  Bot -->|"读写本地项目"| Repo
  Bot -->|"读取已记录的源码、CI 和发布事实"| SCM
  Bot -->|"记录部署与发布锚点"| Deploy
  Bot -->|"仅显式调用"| LLM
  Bot -->|"仅在 --send 后调用"| Review
```

系统管理交付事实，外部系统生成源码、CI、部署和发布事实。FactGate 校验这些事实之间的引用和约束，外部平台仍负责身份认证、操作执行和权限控制。

## 3. 容器与组件视图

```mermaid
flowchart TB
  subgraph UserSurface["用户入口"]
    C1["00bot"]
    C2["00bot-autopilot"]
    C3["00bot-mcp"]
    C4["00bot-factgate<br/>独立命令"]
  end

  subgraph ControlPlane["00bot 控制面 · Python"]
    H["harness.py<br/>Bot 生命周期"]
    A["autopilot.py<br/>闭环执行"]
    F["factory.py<br/>并行任务与审查"]
    M["mcp_server.py<br/>MCP 工具服务"]
    W["web_ui.py<br/>控制面板与 Webhook"]
    L["llm_runner.py<br/>模型运行时适配"]
    SR["skill_router.py<br/>技能路由与预算加载"]
  end

  subgraph DeliveryPlane["FactGate 证据面 · TypeScript"]
    CLI["dist/cli.js<br/>命令入口"]
    REG["validate.ts<br/>配置与项目校验"]
    STA["status.ts<br/>阶段推导"]
    REP["repair.ts<br/>红绿回归执行"]
    REV["review.ts<br/>候选审核"]
    JEV["adapters/jev.ts<br/>可选外部审核"]
    SCH["schemas.ts<br/>JSON Schema 编译"]
  end

  BR["factgate_bridge.py<br/>Python 到 CLI 的窄桥"]
  FACTS[("仓库事实<br/>配置、版本、证据、修复、审核")]
  FLEET[("机器人状态<br/>fleet、lessons、transcripts")]
  SKILLS["skills/<br/>唯一技能源"]
  TEMPLATES["templates/default/<br/>非技能启动文件"]

  C1 --> H
  C1 -->|"gate 命名空间"| CLI
  H -->|"factory / tick --factory"| F
  F -->|"验证"| A
  C2 --> A
  C3 --> M
  C4 --> CLI
  H --> FLEET
  H --> L
  H --> SR
  F --> SR
  M --> SR
  SR --> SKILLS
  W --> H
  A --> H
  A --> BR
  M --> H
  M --> BR
  H --> BR
  BR --> CLI
  CLI --> REG
  REG --> SCH
  REG --> STA
  CLI --> REP
  CLI --> REV
  REV --> JEV
  REG --> FACTS
  STA --> FACTS
  REP --> FACTS
  REV --> FACTS
  H --> SKILLS
  CLI --> SKILLS
  CLI --> TEMPLATES
```

## 4. 命令路由

```mermaid
flowchart LR
  argv["process.argv"] --> Router["bin/00bot.js"]
  Router -->|"0 个参数、--help、--version"| Local["本地帮助与版本"]
  Router -->|"gate ...（或 factgate）"| TS["node dist/cli.js"]
  Router -->|"其他 Bot 命令"| PY["python3 runtime/harness.py"]

  Auto["bin/00bot-autopilot.js"] --> Autopilot["python3 runtime/autopilot.py"]
  MCPBin["bin/00bot-mcp.js"] --> MCP["python3 runtime/mcp_server.py"]
  Alias["00bot-factgate"] --> TS
```

主入口只负责稳定分发。机器人命令继续使用 Python 的参数解析，FactGate 命令使用 Commander
定义的 TypeScript CLI；`gate` 与 `factgate` 路由到同一个 CLI，长驻 MCP 和 Autopilot 各自保留独立包装器。

### 命令职责

| 入口 | 运行层 | 用途 |
| --- | --- | --- |
| `00bot design` | Python | 编译四段式 Bot 契约并运行验证 |
| `00bot probe` | Python | 执行四探针与 read-back |
| `00bot routine-check` | Python | 审计 Routine 触发频率和唤醒浪费 |
| `00bot transcript-check` | Python | 聚类重复摩擦并生成改进提案 |
| `00bot export` | Python | 生成八个平台目标 |
| `00bot gate check` | TypeScript | 校验项目并推导每个版本阶段 |
| `00bot gate repair run` | TypeScript | 显式执行 Repair Case 的 argv 检查 |
| `00bot autopilot` / `00bot-autopilot` | Python | 在隔离 worktree 中执行有界的构建与验证轮次 |
| `00bot factory` | Python | 规划任务依赖，集成并行开发成果并审查通过验证的候选改动 |
| `00bot tick` | Python | 每周期执行到期巡检并选取至多一项任务 |
| `00bot schedule print` | Python | 生成 cron、launchd 或 GitHub Actions 调度模板 |
| `00bot-mcp` | Python | 以 stdio JSON-RPC 暴露工具 |
| `00bot-factgate` | TypeScript | FactGate 独立命令 |

## 5. 00bot 控制面

### 5.1 Bot 生命周期

```mermaid
flowchart LR
  Intake["短 intake"] --> Lessons["读取 KEEP 经验"]
  Lessons --> Compile["编译四段式 Persona"]
  Compile --> Profile["写入 profile.json"]
  Profile --> Readback["磁盘 read-back"]
  Readback --> Lint["Rubric lint"]
  Lint --> Probes["四探针"]
  Probes --> Keep["Test-and-Keep"]
  Keep --> Export["导出到八个平台"]
  Keep --> Routine["注册唤醒与健康检查"]
```

四段式描述固定包含 Job、Not its job、Voice、Wake & Silence。四探针分别检查典型请求、反职责请求、审批卡片和空运行静默。

### 5.2 舰队数据

| 数据 | 位置 | 性质 |
| --- | --- | --- |
| Bot Profile | `fleet/agents/<bot>/profile.json` | 本地运行状态 |
| Routine | `fleet/agents/<bot>/automations/` | 唤醒计划 |
| Transcript | `fleet/transcripts/` | 摩擦分析输入 |
| Lessons | `fleet/skill-lessons/` | TRY 到 KEEP 的经验账本 |
| Connector Secret | `fleet/.secrets/` | 本地敏感配置，忽略提交 |
| Export | `exports/<bot>/` | 可重新生成的平台产物 |

表中的路径相对 `ZEROBOT_DATA_DIR`，默认位于安装根目录。CLI、MCP 和 Web UI 通过同一套路径读取舰队。Profile、经验、对话和连接配置属于用户数据，Python 测试使用临时数据目录。Autopilot 的锁和运行记录由 `ZEROBOT_HOME` 单独管理。用法见[配置参考](configuration.zh-CN.md)。

### 5.3 Autopilot

```mermaid
sequenceDiagram
  actor U as 用户
  participant A as autopilot.py
  participant S as ZEROBOT_HOME 状态
  participant G as Git（运行 worktree）
  participant R as claude / codex
  participant V as 验证 argv

  U->>A: goal、workspace、--verify 步骤
  A->>S: 获取项目锁，检查停止文件
  A->>G: 从基线提交创建 00bot/<run-id> worktree
  loop 每轮，受轮数、时长与预算限制
    A->>R: 通过调用参数传入 brief，cwd 为 worktree
    A->>V: 不经 shell 执行每个步骤
    V-->>A: 退出码、超时标记、输出摘要
    A->>S: 写入 run.json 与脱敏输出尾部
  end
  alt 收敛且有改动
    A->>G: 在运行分支提交，保留待审
  else 仅检查或无改动
    A->>G: 移除临时 worktree 和分支
  else 失败、停止或触发限制
    A->>G: 删除 worktree 与分支（除非 --keep-failed）
  end
  A-->>U: 结果、分支、$ZEROBOT_HOME 下的记录路径
```

每项任务从指定的提交独立开始，默认取当时的 `HEAD`。未提交的文件以及此前尚未合并的候选改动都在该快照之外。任务说明通过调用参数传给执行器。`claude` 和 `codex` 可以构建候选改动，`verify-only` 只执行一次检查。

执行器与每个验证子进程共用 `--max-minutes` 截止时间。每一步最多使用自身超时与剩余时间中的较小值。构建成功且所有检查在限额内通过后，才可提交候选改动。验证开始前，00bot 会在隔离工作树里暂存候选文件。验证期间如果脚本改写了候选文件或索引，运行会失败。检查生成的未跟踪文件会排除在候选提交之外。

验证以 `shell=False` 执行 argv 数组，每步记录退出状态、耗时、字节数与 SHA-256 摘要。脱敏后的失败摘录保存在本地状态目录中，供下一轮使用。若重试后候选文件与失败证据都相同，本次运行提前结束。

固定指令、KEEP 经验和验证步骤位于每轮反馈之前。执行器可以在同一次运行中接续已返回的会话。Autopilot 按构建轮次记录模型用量，在线探针按请求记录。汇总提供覆盖率，便于识别缺失数据。详见[配置与用量字段](configuration.zh-CN.md)。

### 5.4 持续运行

外部调度器每次调用一次 `00bot tick`。本地也可用 `--every` 在前台串行循环。`tick`、`autopilot` 与 `factory` 共用操作系统持有的项目锁。遇到停止文件、锁被占用或空闲时，`tick` 静默返回。有结果时每个周期输出一行 JSON。

1. 读取舰队 `automation.json` 中已启用的五字段 cron 例程。按本地时间执行最近到期的 `transcript-healthcheck` 和 `routine-healthcheck`，即使检查静默也会在 `routines.json` 记录 `lastRunAt`。不支持的例程每个项目只提示一次。
2. 从启用的 `.00bot/queue/<id>.json` 中按优先级降序、ID 升序选取至多一项。显式启用 `--repair-run` 后，队列无可执行项时可选取合格的 Repair Case。FactGate 通过 `gate repair run` 执行定向与回归检查，在干净的候选提交上验证通过后，将记录提交到待审分支。
3. 在 `$ZEROBOT_HOME/projects/<key>/` 下的 `items.json` 持久化尝试记录。跳过已完成的 `done` 项与连续 3 次运行失败后标为 `blocked` 的项，直至内容摘要改变。`verify-only` 只检查所选任务，跳过任务状态更新。

重复出现的失败签名可形成可复用的经验。匹配规则时先统一大小写、合并空白，再比较完整文本。同一个 Bot 重复观察到同一条规则只增加计数，第二个 Bot 成功应用后可将 `TRY` 提升为 `KEEP`。详见[持续运行需求](requirements/v1.1.0.md)。

### 5.5 自动软件工厂

`00bot factory` 直接接收目标。`00bot tick --factory` 从一个符合条件的队列项读取目标和检查步骤，整次运行计为一次尝试。

1. **规划**。只读审计从 Git 已跟踪文件中汇总技术栈、目录、测试文件和抽样的 TODO/FIXME 标记。规划模型提出需求、架构和 1–12 项任务。运行时校验任务 ID 与依赖关系，拒绝循环依赖。`--plan-only` 在此处返回计划。
2. **开发**。同批已满足依赖的任务各自在独立的 Git 工作树中检出同一提交（`detached HEAD`）。运行时按计划顺序集成，整批合并成功后才推进本地 `00bot/<run-id>` 分支。后续任务从集成后的提交开始。
3. **验证与审查**。运行时以 argv 执行用户指定或自动检测的检查。全部通过后，独立的新会话以只读方式对照目标审查集成改动和检查结果。审查模型收到的差异摘要有长度限制，可以继续查阅工作树中的文件。
4. **重新规划或完成**。合并冲突、检查失败或审查意见会反馈到下一轮规划，所有轮次共用运行限额。成功后交付一个本地分支供人工审阅。FactGate 根据登记的证据分别判定验收和发布状态。

### 5.6 Skill 自动路由与上下文预算

`runtime/skill_router.py` 从 `skills/skill-routes.json` 构建轻量目录。一次任务命中高置信度意图后，运行时最多选择一个主 Skill，再加载入口摘录和该路由声明的单跳参考文件。低置信度任务返回 `none`，不注入任何 Skill 正文。多个独立 Skill 意图落在歧义区间内时返回 `clarify`，避免静默选择错误流程。实现、修改、修复和重构类请求默认要求显式 Skill，只有路由明确允许的流程例外，防止领域名词触发误注入。

Factory 在每次 Run 中只路由一次，规划、全部并行 Builder 和 Reviewer 共用同一胶囊。胶囊默认最多 3,200 字符，重试继续复用同一稳定前缀，避免 Prompt Cache 因候选正文变化而漂移。Bot 实时对话使用同一目录，但预算默认最多 2,400 字符，动态 Skill 胶囊只进入当前用户消息，系统提示保持不变。目录扫描按文件修改时间与大小缓存，文件变化后自动重建。平台类路由按任务信号选择参考，未加载的参考记录在 `omittedReferences`，节省量按全部声明正文计算。运行记录保存路由决策、命中词、加载与节省字符数、文件哈希和前缀哈希。`chars_div_4` 明确标为估算，供应商返回的输入、缓存读写和输出 Token 仍是计费与命中率的唯一实测依据。

路由器拒绝绝对路径、`..` 越界和跨 Skill 参考，只接受目录声明的单跳资源。CLI 提供 `skills catalog`、`skills route` 和 `skills context`，MCP 提供 `00bot_skill_route` 与 `00bot_skill_context`。Factory 可用 `--no-route-skills` 显式关闭自动注入。

## 6. FactGate 证据面

### 6.1 校验组件

```mermaid
flowchart TB
  Check["validateProject()"]
  Config["validateConfig()"]
  Schema["validateSchema()"]
  Version["validateVersion()"]
  Evidence["validateEvidence()"]
  Status["deriveVersionStatus()"]
  Repair["validateRepairCase()"]
  Review["validateReview()"]
  Result["ProjectValidation"]

  Check --> Config
  Config --> Schema
  Check --> Version
  Version --> Schema
  Version --> Evidence
  Evidence --> Schema
  Evidence --> Status
  Status --> Result
  Check --> Repair
  Check --> Review
  Repair --> Result
  Review --> Result
```

校验分三层。

1. JSON Schema 负责字段、枚举、格式、必填项、附加属性和字符串模式。
2. 语义校验负责跨文件引用、重复 ID、路径存在、文档覆盖、阶段前置条件和证据完整性。
3. CLI 负责命令参数、文件边界、退出码、JSON 输出和显式执行动作。

### 6.2 生命周期门禁

```mermaid
stateDiagram-v2
  [*] --> planned
  planned --> specified: 文档、主文档和 OpenSpec 就绪
  planned --> planned: 任一规范事实缺失
  specified --> implemented: 必需仓库均有 submitted 或 merged 源码
  specified --> planned: 规范失效
  implemented --> verified: Evidence Manifest 完整且所有 case 通过
  implemented --> specified: 源码事实失效
  verified --> released: 生产部署、发布锚点和时间成立
  verified --> implemented: 验收证据失效
  released --> verified: 生产部署或验收事实失效
```

FactGate 用同一组发布条件计算诊断和阶段。每个必需仓库至少有一条成功的生产部署带具体锚点，发布记录也需要具体锚点和时间。空白和忽略大小写后的 `pending` 均无效。图中展示启用 `requireAcceptanceBeforeRelease` 时的路径，关闭这项策略后验收可以保持待定。

### 6.3 发布时序

```mermaid
sequenceDiagram
  actor U as 用户
  participant B as 00bot
  participant R as 仓库事实
  participant D as FactGate
  participant S as 外部源码、CI、部署与发布系统

  U->>B: 请求实现或发布
  B->>R: 登记需求、OpenSpec、源码与验收文件
  B->>S: 执行授权范围内的外部操作
  S-->>R: 返回部署和发布锚点
  B->>D: 00bot gate check
  D->>R: 读取配置、版本、证据、修复和审核
  D-->>B: 诊断与推导阶段
  B-->>U: 报告能够证明的最高阶段
```

FactGate 不执行部署，也不会查询所有外部系统来猜测事实。用户或集成层必须把真实提交、部署结果和发布锚点写入版本记录或证据文件。

## 7. 数据模型

```mermaid
erDiagram
  CONFIG ||--o{ VERSION_RECORD : maps
  CONFIG ||--o{ REPOSITORY : declares
  CONFIG ||--o{ ENVIRONMENT : declares
  VERSION_RECORD ||--|| EVIDENCE_MANIFEST : references
  VERSION_RECORD ||--o{ SOURCE_FACT : contains
  VERSION_RECORD ||--o{ DEPLOYMENT_FACT : contains
  VERSION_RECORD ||--|| RELEASE_FACT : contains
  EVIDENCE_MANIFEST ||--o{ DOCUMENT_COVERAGE : contains
  EVIDENCE_MANIFEST ||--o{ REQUIREMENT : contains
  EVIDENCE_MANIFEST ||--o{ TEST_CASE : contains
  REQUIREMENT ||--o{ TEST_CASE : covers
  TEST_CASE ||--o{ EVIDENCE_ARTIFACT : cites
  REPAIR_CASE ||--o{ REPAIR_CHECK : declares
  REVIEW_POLICY ||--o{ REVIEW_RECORD : governs
```

这些关系是文件契约关系，不是数据库外键。语义校验器负责检查引用、重复项、路径和阶段约束。

### 7.1 交付记录

| 记录 | 关键事实 | 可支持的最高阶段 |
| --- | --- | --- |
| `factgate.config.json` | 项目、仓库、环境、路径和策略 | 所有记录的前置配置 |
| Version Record | 文档、OpenSpec、源码、部署和发布 | 逐级推导 |
| Evidence Manifest | 文档到需求到用例到证据文件 | `verified` |
| Repair Case | baseline、candidate、red、green、regression | 修复结论 |
| Review Policy | 范围、检查、审核人和自动审核边界 | 候选审核结论 |
| Review Record | 候选摘要、检查、批准和拒绝 | 审核事实 |

### 7.2 Repair Case 执行链

```mermaid
flowchart LR
  Case["Repair Case JSON"] --> Validate["Schema 与语义校验"]
  Validate --> Head["核对 baseline 或 candidate HEAD"]
  Head --> Spawn["spawn(argv, shell=false)"]
  Spawn --> Timeout["有界 timeout"]
  Timeout --> Match["核对退出码和 outputPattern"]
  Match --> Record["只含摘要的运行记录<br/>repair-runs/case/phase.json"]
```

`00bot gate check` 只校验 Repair Case，不执行其中的命令。只有显式运行 `00bot gate repair run` 才会触发检查。它默认拒绝不干净的工作树（除非传入 `--allow-dirty`），并写入包含提交、退出码与输出摘要的运行记录，从不保存原始输出。只有基线复现与候选定向、回归阶段都具备通过、干净且最新的记录时，用例才能达到 `verified` 或 `closed`。

## 8. 事实权威矩阵

| 领域 | 权威来源 | 生成或镜像 | 维护规则 |
| --- | --- | --- | --- |
| 包身份 | `package.json` | npm tarball | 名称、版本和 bin 统一 |
| 交付规则 | `src/` 与 `schemas/` | `dist/`、CLI JSON | 只修改源代码和 Schema |
| 机器人契约 | `harness.py` 与 `fleet/agents/` | 导出文件 | Persona 经 read-back 和探针验证 |
| 技能 | `skills/` | 使用项目 `.agents/skills/` | 仓库保留唯一源树 |
| 非技能启动文件 | `templates/default/` | 使用项目根目录 | 初始化拒绝覆盖已有文件 |
| 版本事实 | `.factgate/versions/` | 状态输出 | 只记录真实提交和环境事实 |
| 验收事实 | `.factgate/acceptance/` 与证据文件 | 阶段结论 | pass 与 fail 都引用证据 |
| OpenSpec | `openspec/changes/` | 版本记录引用 | 计划事实，不证明实现 |
| 历史发布 | `docs/requirements/`、`docs/evidence/` | 追溯资料 | 保留当时仓库、提交和版本 |
| 本地输出 | bot profile 与源码 | `exports/`、`dist/` | 可从相应输入重新生成 |

## 9. 依赖规则

```mermaid
flowchart LR
  BIN["bin/"] --> PY["Python runtime"]
  BIN --> DIST["dist/"]
  PY --> BRIDGE["factgate_bridge.py"]
  BRIDGE --> DIST
  DIST --> SCHEMAS["schemas/"]
  DIST --> INIT["src/init.ts"]
  INIT --> SKILLS["skills/"]
  INIT --> TEMPLATES["templates/default/"]
  TESTS["tests/ 与 test_harness.py"] --> PY
  TESTS --> DIST
```

允许的依赖方向是入口到运行层、Python 适配层到公开 CLI、CLI 到 Schema 和事实文件、初始化器到唯一技能源。禁止 Python 复制阶段推导、二次技能树或未声明的后台下载。

## 10. 信任边界

### 10.1 路径

所有交付记录中的路径应以项目根为基准。`resolveInside()` 拒绝绝对路径和 `..` 越界，当前按规范化后的词法路径判断。使用符号链接的生产环境需要在外部威胁模型中额外确认目标路径。

### 10.2 命令执行

Repair Case 命令是不受信任的 argv 数组。执行器不使用 shell，检查工作目录、git HEAD、退出码、输出模式和超时。Autopilot 的验证步骤遵循同一规则：argv 列表、不使用 shell、有超时上限，工作目录位于本次运行的 worktree 内。

### 10.3 网络

核心 `check`、`status`、Schema 和阶段推导保持离线。模型探针、Autopilot Runner 和 Jev 审核属于显式外部动作。Jev 默认只生成预览，只有 `--send` 才发送受限摘要。Web UI 默认绑定 `127.0.0.1`，每个 API 调用都需要单次运行令牌并且必须同源；`--host 0.0.0.0` 需要显式选择，仍受令牌保护。

### 10.4 权限

候选审核记录可以证明某个策略和候选摘要在记录层面满足条件。它不认证审核人身份，也不授予 push、deploy、发布或生产写权限。

### 10.5 初始化

`00bot gate init` 先检查所有目标文件，发现任一冲突就拒绝整体写入。技能只从 `skills/00bot` 和 `skills/00bot-*` 复制，目标项目中的 `.agents/skills/` 是消费副本。

## 11. 质量属性分析

| 属性 | 当前设计 | 主要机制 | 注意点 |
| --- | --- | --- | --- |
| 正确性 | 强 | Schema、语义引用、状态推导、测试 | 仍依赖写入记录的真实性 |
| 可追溯性 | 强 | 文档、源码、验收、部署与发布分层 | 历史记录需要保持时间语义 |
| 安全性 | 中强 | 路径边界、argv、超时、离线默认、显式 send | Autopilot Runner Agent 在其 worktree 内拥有调用者权限 |
| 可维护性 | 强 | 单一校验核心、单一技能源、统一命令、共享舰队快照 | 长期调度和日志轮转由运行主机管理 |
| 跨平台 | 中强 | Node 22/24 与 Python 3.12 CI 矩阵 | 本地模型 CLI 和平台安装器需单独验证 |
| 可扩展性 | 中强 | Schema 与适配器分层 | 新事实类型必须同步类型、Schema、测试和文档 |
| 可观测性 | 中 | 结构化诊断、JSON 输出、报告文件 | 尚无统一事件日志或指标出口 |

### 11.1 CI 风险分层

`.github/workflows/ci.yml` 先通过 `scripts/ci-scope.mjs` 分类 PR 变更。仓库文档执行敏感信息、文档链接和打包内容验证，不运行 Python 或跨平台矩阵。资源变更增加资源检查。`AGENTS.md` 额外运行读取该文件的 FactGate 测试。Python、FactGate 和打包任务按变更面分别触发。主分支推送、合并队列、手动全量运行和受保护路径变更进入 Ubuntu、macOS、Windows 与 Node 22/24 的完整矩阵。

跨平台矩阵运行类型检查、FactGate 单测、构建和 CLI 冒烟，完整 Python 套件只在一个 Ubuntu canonical 任务执行。未知路径、空 diff、删除、重命名、分类器失败以及 Workflow、依赖锁、共享 Schema、CLI、测试基础设施等高耦合变更一律降级为 Full。分类器或 Workflow 自身的变更由 Workflow 内一条不依赖被修改脚本的引导检查直接强制 Full。`required` 聚合任务始终运行，要求所有分类输出是完整的布尔值，只接受实际选择的任务成功，只有分类结果明确不需要的任务可以跳过。这样既缩短文档和小模块反馈时间，又不会通过减少风险覆盖制造假绿。

## 12. 后续架构迭代

项目隔离与舰队查询已经具备共享基础。

- Autopilot bot ID 包含 `project_key`，同名仓库使用独立 profile 与 transcript。
- 项目锁由打开的文件描述符持有。竞争进程会被拒绝，正常退出或异常崩溃后由操作系统释放。
- `load_fleet_bots()` 统一读取 profile、统计 routine 并运行 rubric lint。CLI 与 Web API 从同一快照投影原有响应字段。
- 版本文档引用支持仓库相对本地文件或绝对 `http(s)` URL。本地文件必须存在，真实路径必须位于仓库内。

长链路依赖命令输出和报告文件。可观测性方面，后续计划增加可选的结构化事件流，同时保留默认离线行为。

## 13. 仓库地图

```text
00bot-harness/
├── bin/                     # 统一命令与稳定分发
├── src/                     # FactGate TypeScript 权威实现
├── schemas/                 # 公共 JSON Schema
├── skills/                  # 唯一权威技能源
├── templates/default/       # 非技能启动文件
├── .factgate/              # 当前版本、验收与修复事实
├── openspec/changes/        # 变更提案与任务
├── examples/synthetic-shop/ # 合成端到端示例
├── docs/                    # 当前指南与历史证据
├── runtime/                 # Python 控制面、协议入口与适配器
│   ├── runtime_paths.py     # 安装资源与舰队数据的位置
│   ├── harness.py           # Bot 生命周期与 CLI
│   ├── autopilot.py         # 运行控制、限额与验证
│   ├── autopilot_state.py   # 项目锁、记录与 worktree
│   ├── factory.py           # 规划、分批执行、验证和审查
│   ├── tick.py              # 单周期执行和前台循环
│   ├── scheduling.py        # 到期巡检与调度模板
│   ├── work_queue.py        # 队列校验、选取与尝试记录
│   ├── repair_work.py       # 显式启用的 FactGate Repair Case
│   ├── token_usage.py       # 模型用量与覆盖率
│   ├── skill_router.py      # Skill 目录、自动路由和预算加载
│   └── factgate_bridge.py   # 调用 dist/cli.js
├── tests/                   # FactGate 测试
│   └── python/              # Python 控制面与 Autopilot 测试
└── package.json             # 包身份、依赖和命令定义
```

构建生成 `dist/`，安装依赖生成 `node_modules/`。舰队数据的保留与迁移由操作者管理。

## 14. 架构决策记录

| 决策 | 理由 | 结果 |
| --- | --- | --- |
| TypeScript 是交付校验唯一实现 | 避免 Python 与 TypeScript 阶段逻辑漂移 | Python 通过 CLI 桥调用 |
| `skills/` 是唯一技能源 | 删除 `.agents` 与模板镜像的同步成本 | 初始化时按需复制 |
| `00bot gate` 是主入口 | 统一产品身份和帮助体系 | 独立命令 `00bot-factgate` 共用同一 CLI |
| 校验与执行分离 | 常规检查保持只读和离线 | Repair 执行需要显式子命令 |
| 生命周期从事实推导 | 防止手工把草稿标成已验证或已发布 | 删除证据后阶段可以回退 |
| 历史记录保留原时间语义 | 已发布事实不应被后续重构改写 | 当前文档索引区分历史与现状 |

## 15. 构建与验收

```sh
pnpm install --frozen-lockfile
pnpm build
pnpm check
node bin/00bot.js gate -C examples/synthetic-shop check
pnpm pack --pack-destination artifacts
```

`pnpm check` 覆盖 TypeScript 类型与契约、FactGate 测试、CLI 退出码、文档链接、品牌资源、敏感内容扫描、Python 编译和 控制面与 Autopilot 端到端测试。发布包还应执行干净安装、`00bot gate init --codex`、生成技能数量和 MCP initialize 的冒烟验证。

## 16. 相关文档

- [文档索引](README.md)
- [FactGate 集成说明](factgate.zh-CN.md)
- [配置参考](configuration.zh-CN.md)
- [Codex Skill 目录](codex-skills.zh-CN.md)
- [候选审核流程](review-workflows.zh-CN.md)
- [Jev 适配器](jev.zh-CN.md)
- [上游来源](source-lineage.md)
