# 配置参考

[English](configuration.md)

`factgate.config.json` 是项目入口，所有配置路径均相对仓库根目录。

- `project`：稳定项目 ID 与展示名称。
- `stableBranch`：项目真实稳定分支；FactGate 不假设一定是 `main` 或 `master`。
- `repositories`：参与交付的源码仓库；必需仓库会进入实现和生产门禁。
- `environments`：开发、测试、预发或生产环境。
- `documentTypes`：版本记录允许使用的项目文档类型。
- `paths`：版本、验收、修复和 OpenSpec 的存放位置。
- `policies.requireOpenSpec`：进入 `specified` 前必须有 ready 或更晚状态的 OpenSpec change。
- `policies.requireAcceptanceBeforeRelease`：没有完整验收时不能进入 `released`。
- `policies.requireDedicatedWorktree`：供 Agent 指令读取的协作策略；校验器不会创建或删除 worktree。

## 记录

每个版本使用一个 JSON 文件。源码和部署记录按仓库分别保存；部署环境必须在配置中登记，提交使用 7–40 位十六进制 SHA，发布记录必须包含非 `pending` 的具体锚点。

证据清单必须覆盖全部登记文档。每份文档映射到需求，每条需求映射到用例；通过或失败用例必须引用真实证据文件，阻塞或跳过用例必须说明原因。

版本文档的 `ref` 使用仓库相对文件路径，或绝对 `http`、`https` URL。本地引用必须指向存在的文件，真实路径必须位于仓库内。FactGate 校验期间不会读取外部 URL。

Repair Case 只允许仓库相对路径和 argv 数组。执行前 runner 会确认目标仓库当前 HEAD 与该阶段声明的提交一致。

## Python 运行数据

`ZEROBOT_DATA_DIR` 指定 `fleet/` 和 `exports/` 的共同父目录。默认使用安装根目录，已有舰队可以沿用原位置。若 CLI、MCP 和 Web UI 需要访问同一舰队，请在启动这三个进程时设置相同的绝对路径。切换目录会选用该处的数据，已有文件需另行迁移。

```sh
export ZEROBOT_DATA_DIR="$HOME/.00bot/data"
00bot init --empty
00bot list --json
```

`ZEROBOT_HOME` 管理 Autopilot 与自动软件工厂的项目锁、运行记录与 worktree，默认值是 `~/.00bot`。FactGate 使用 `00bot gate -C <项目目录>` 选定读取交付事实的仓库。

## 本地软件工厂控制台

`00bot ui` 默认选用当前 Git 项目，并监听 `127.0.0.1:8765`。重复传入 `--workspace` 可注册多个可信 Git 仓库。通过启动时打印的链接进入控制台，原机器人控制面板位于 `/bots`。在 00bot-harness 仓库中，`pnpm start` 启动新控制台，`python3 runtime/web_ui.py` 可单独启动原控制面板。

```sh
00bot ui --workspace . --workspace ../another-project --runner codex \
  --model gpt-6.3-astra --verify 'node --test'
```

控制台默认使用 `--runner codex`。使用已登录的 Claude Code CLI 时，指定 `--runner claude`。启动时用 `--model NAME` 选择执行器可用的模型，用 `--planner-model NAME` 或 `--reviewer-model NAME` 分别覆盖规划或审查模型。默认参数为 `--jobs 2`、`--max-iterations 3` 和 `--max-minutes 30`。执行器调用和验证步骤的超时分别为 `--runner-timeout 900` 和 `--verify-timeout 300`，单位为秒。用 `--port` 修改监听端口。仅 Claude 支持设置预算，例如 `--budget-usd 2`。

- 可以立即运行新需求、执行当前队列的下一项，或确认后自动处理最多 10 次尝试。队列每次尝试都从当时的 `HEAD` 独立开始。同一批次共用 `--max-minutes` 时限及已设置的 `--budget-usd` 预算。任务连续失败三次后会被阻塞。队列变更或尝试结果为 `stopped`、`refused` 或 `limit` 时结束批次。
- 在控制台暂停项目，运行会在下一个安全点停止。解除暂停后，手动发起下一次运行。若存在项目或全局 `STOP` 文件，须单独移除才能启动运行。
- 在运行历史中查看验证检查、独立审查、迭代轮次，以及每次执行器调用的用量和缓存数据。可以基于已通过工厂验证的候选提交追加返工。采纳操作仅记录本地决定。交付请使用命令行。
- 在**持续迭代**页面可启动一次巡检或一轮迭代，并查看结果。多轮迭代、自升级和交付通过命令行运行 `00bot evolve`。

## Autopilot 任务队列

在至少有一次提交的 Git 仓库中建立 `.00bot/queue/` 目录，按 `<id>.json` 每项任务存一个文件。以下 `.00bot/queue/fix-login.json` 示例适用于已有登录测试的 Node 项目。

```json
{
  "schemaVersion": 1,
  "id": "fix-login",
  "goal": "允许使用含加号的邮箱登录，并补充回归测试。",
  "verify": [
    { "id": "login", "argv": ["node", "--test", "test/login.test.js"], "cwd": ".", "timeoutSec": 300 }
  ],
  "priority": 10,
  "enabled": true
}
```

队列中的任务 `id` 必须唯一，同一任务内的验证步骤 ID 也必须唯一。可选字段 `dependsOn`（前置队列任务 ID 数组）、`ownedPaths`（仓库相对路径所有权范围）与 `origin`（`manual`、`audit-bugs`、`self-upgrade`、`postmortem`）用于编排无环依赖关系；也可使用 `00bot audit bugs --enqueue` 将静态缺陷候选自动转为队列任务。每条命令写成独立的 `argv` 数组。`cwd` 使用相对于本次 worktree 的路径，且必须位于其中。每步默认超时 300 秒，上限 1800 秒。字段定义见[队列 Schema](../schemas/autopilot-queue-item.schema.json)。

按需选择一条命令，依次为单次检查、处理一项任务、本地轮询直至按 Ctrl+C 或发现停止文件。请把示例中的 `gpt-6.3-astra` 换成 Codex CLI 已配置的模型 ID。

```sh
00bot tick --workspace . --runner verify-only
00bot tick --workspace . --runner claude --budget-usd 2
00bot tick --workspace . --runner codex --model gpt-6.3-astra --every 15m
```

- `--runner verify-only` 只运行一次所选队列项的检查，跳过构建、提交和任务状态更新。该模式与 `--every`、`--repair-run` 互斥。
- 默认执行器是 `--runner claude`。仅 Claude 支持 `--budget-usd`，按上报费用控制单次运行预算。正在执行的请求可能超出剩余额度。`--max-rounds`、`--max-minutes` 和 `--runner-timeout` 分别限制轮次、总时长和单轮构建时间。
- 每个周期先执行到期的巡检，再从启用的任务中按 `priority` 从大到小选取至多一项，同优先级按 `id` 升序。默认值为 `priority: 0`、`enabled: true`。每项任务默认从当时的 `HEAD` 独立开始。若任务有先后依赖，请先审阅并合并前一项的 `00bot/<run-id>` 分支。
- 成功后任务标记为 `done`，连续 3 次运行失败后标记为 `blocked`。修改任务文件内容使摘要发生变化，可重置该项的尝试记录。`$ZEROBOT_HOME/projects/<key>/items.json` 持久化状态，重启后仍然生效。
- 在项目中创建 `.00bot/STOP` 或在 `ZEROBOT_HOME` 中创建 `STOP`，可在下一轮或下个周期开始前停止。移除文件后可恢复调度。空闲、遇到停止文件或项目锁被占用时，单次 `tick` 静默退出并返回 0。有结果时输出一行 JSON。任务失败返回 1，配置错误或拒绝执行返回 2。

显式运行 `00bot tick --workspace . --repair-run` 后，队列无可执行任务时才会选取 FactGate Repair Case。处于 `reported`、`reproduced` 或 `diagnosed` 阶段的有效代码缺陷需同时声明 `targeted` 和 `regression` 检查。两个阶段都通过 `00bot gate repair run` 执行。提交源码后，在干净的候选提交上重跑两项检查，全部通过才会将记录单独提交到待审分支。原始案件及其阶段由用户维护。

## 自动软件工厂

在已有提交的 Git 项目中运行 `00bot factory`。先确认 `PATH` 中有已登录的 Claude Code 或 Codex CLI。示例假设项目已提交 `test.js`，用于检查结账页显示的总金额。

```sh
00bot factory --workspace . --runner codex --goal '计算并显示结账总金额' \
  --verify 'node --test test.js' --jobs 2 --max-iterations 3 --json
```

加上 `--plan-only` 可在只读审计项目、调用规划模型后停止，查看需求、架构和最多 12 项任务组成的有向无环依赖图。完整运行时，相互独立的任务在各自的工作树中并行开发，结果集成到同一个新建的本地 `00bot/<run-id>` 分支。

| 参数 | 用法 |
| --- | --- |
| `--base HEAD` | 默认从 `HEAD` 对应的提交开始，也可指定其他提交或 Git 引用。 |
| `--runner claude` 或 `--runner codex` | 默认使用 Claude。`--model NAME` 设置所有角色的模型，`--planner-model NAME` 和 `--reviewer-model NAME` 分别覆盖规划和审查模型。 |
| `--verify 'node --test test.js'` | 每次传入一条命令，解析成 argv 后直接执行。项目已有 UI 测试脚本时，可再加 `--verify 'pnpm test:ui'`。省略 `--verify` 时沿用 Autopilot 的自动检测。完整运行需要至少一项检查。 |
| `--jobs 2`、`--max-iterations 3` | 默认同时执行 2 项开发任务（范围 1–8），总共最多迭代 3 轮（范围 1–10），包含首次规划。子任务可声明 `ownedPaths` 以自动错开重叠路径并拦截越界修改。 |
| `--max-minutes 30`、`--runner-timeout 900` | 默认整次运行限时 30 分钟，每次调用执行器限时 900 秒。 |
| `--planner-timeout 600`、`--reviewer-timeout 600` | 可选，分别限制每次规划和评审调用的秒数。两者默认等于 `--runner-timeout`，因此开发任务可以保留比规划和评审更长的时限。`tick --factory`、`ui` 和 `evolve` 同样支持。 |
| `--no-direct-fix` | 默认情况下，检查失败后会把失败信息直接交给一个修复开发任务，不重新规划；只有该修复仍失败、评审驳回或合并冲突时才再次调用规划。此选项恢复为每次检查失败后都重新规划。 |
| `--speculative-review` | 可选。在各自的检出目录中运行检查的同时开始只读评审。只有全部检查通过时才采用该评审，否则丢弃（仍会记录并计费）。与 `--budget-usd` 同时使用时不生效。对检查较慢的项目，可省去通过轮次中等待评审的时间。 |
| `--parallel-checks` | 可选。在同一检出目录中同时运行各 `--verify` 步骤，最多 4 个。仅在各步骤不写入相同文件时使用。 |
| `--verify-timeout 300` | 每个验证步骤默认限时 300 秒，最多 1800 秒。 |
| `--budget-usd 2` | 可选的美元预算，仅 Claude 支持。规划、开发和审查共用整次运行的预算，并行任务分摊剩余额度。正在执行的请求可能超出按上报费用计算的余额。 |
| `--max-tokens 50000` | 可选的宿主侧总 Token 硬上限，适用于所有执行器（含 Claude 与 Codex）。 |
| `--keep-failed` | 运行失败时保留集成工作树和分支，供排查。 |
| `--resume RUN_ID` | 复用同一目标的早先运行（例如 `--plan-only` 运行，或规划后超时的运行）已保存的计划，跳过规划调用。 |
| `--json` | 查看运行结果和跨角色、跨轮次汇总的 `usage`。成功后根据 `branch` 和 `candidateCommit` 在本地审阅改动。 |

检查通过后，工厂会在新会话中以只读方式独立审查改动。遇到合并冲突、检查失败或审查未通过时，规划模型会根据反馈在限额内重新规划。审查驳回的候选代码必须修改后才能再次送审。连续两轮的文件内容和失败反馈完全相同时，运行会提前停止。流程止于本地待审分支，合并、推送和发布由你决定。

JSON 摘要中的 `record` 指向 `$ZEROBOT_HOME/projects/<key>/runs/<run-id>/run.json`。其中 `calls[]` 每项对应一次执行器调用，可能包含多次底层模型请求。每项记录 `stage`、`iteration`、`usage` 和 `costUsd`，开发任务还会记录 `task`。`usageByStage` 按 `planner`、`builder` 和 `reviewer` 分别汇总用量。

每次调用还记录 `durationMs`；失败的调用会记录 `failureClass`（`timeout`、`usage-limit`、`auth`、`budget` 或 `crash`）和脱敏后的 `errorTail`。运行记录包含 `durationMsByStage` 和运行级 `failureClass`。规划前，工厂会检查执行器是否已安装，并检查 Codex 是否已登录，未登录时几秒内即拒绝运行。遇到服务商用量上限后，项目会暂停该执行器，直到服务商给出的时间，默认 15 分钟；在此期间新的运行和 `tick --factory` 周期会直接拒绝，不再调用执行器。如需提前重试，删除 `ZEROBOT_HOME` 下的 `projects/<key>/cooldown.json`。

```sh
00bot stats --workspace .          # 当前项目
00bot stats --all-projects --json  # ZEROBOT_HOME 下的所有项目
```

`00bot stats` 汇总运行记录：收敛的构建运行数、收敛耗时中位数、未产出结果的运行所耗分钟数、失败类别以及各阶段耗时。可将其作为工厂改动前后的基准。

### 验收草稿

```sh
00bot acceptance draft --version v1.1.0 --run
```

读取该版本产品需求文档中的 `## requirement-id` 小节，将每条需求关联到 Python（`unittest`）与 JavaScript/TypeScript（`vitest` / `node --test`）测试；加上 `--run` 时运行这些测试，并写出 `.factgate/acceptance/<version>/evidence.draft.json` 和 `draft-report.md`。关联来源依次为 `.factgate/acceptance/<version>/map.json`、测试文档字符串或注释中的 `Covers: requirement-id` 行，以及需求 id 中的词出现在测试名中时给出的未确认建议。没有关联测试的需求标记为 `blocked`。当所有用例均通过后，可执行 `00bot acceptance promote --version v1.1.0` 将草稿晋升为正式 `evidence.json` 并更新版本记录。

```sh
00bot tick --factory --workspace . --runner codex --every 15m
```

每个周期最多处理一个普通队列项，沿用该项的检查、重试规则和持久化状态。`--max-rounds` 限制单次尝试的工厂迭代总轮数。`--factory` 与 `--repair-run`、`--runner verify-only` 互斥。

### 模型路由与经验复用

`factory`、`tick --factory`、`ui` 和 `evolve` 支持 `--core-model NAME` 和 `--fast-model NAME`。核心模型负责规划、独立审查，以及高风险、复杂、依赖较多或重试中的开发任务。常规任务可用快速模型。显式指定的规划和审查模型优先，未分配的角色沿用 `--model` 或执行器默认模型。

用 `--no-optimize-context` 关闭自适应提示词压缩，用 `--no-reuse-lessons` 关闭对成功运行经验的学习和调用。共享经验使用以历史运行证据为依据的固定做法，存储项目哈希、运行哈希和规则标记。

## 持续迭代

```sh
00bot evolve --workspace . --scan-only --verify 'node --test'
00bot evolve --workspace . --every 15m --cycles 3 --verify 'node --test'
```

`evolve` 默认使用 Codex，支持工厂的执行器、模型、验证、并行数、迭代轮次、超时和 Claude 预算参数。默认执行一轮。指定 `--every 15m` 后在前台重复运行，省略 `--cycles N` 时持续运行。时限和预算按轮计算。可以按 Ctrl+C 或用项目暂停控制停止。

- 每轮在干净的工作树中验证已提交版本。失败须在第二个全新工作树中复现，才会生成修复需求。需求按提交、验证命令和失败签名去重。遇到环境问题或复现结果不一致时返回 `inconclusive`。
- 检查通过时，普通迭代可处理下一项人工加入的队列任务（队列为空时加 `--feed-bugs` 可主动扫描已提交代码中的静态缺陷候选）。`--scan-only` 在验证后结束。`--self-upgrade` 需要已有提交的 `00bot-harness` 仓库，检查通过时会依据近期本地工厂运行历史与项目级复盘经验（Post-Mortem）提出改进。
- 队列候选要同时通过巡检和任务检查。基线全绿时，自升级会先确认有可改善的基准指标和独立回归检查，缺少这些证据会在调用模型前返回 `blocked`。从被升级的源码目录运行 `--self-upgrade --merge-branch main --every 15m` 时，每轮重新加载该目录的运行时代码。
- 自升级须通过工厂验证和独立审查，并在两个基线试验和两个候选试验中验证可复现的改进，每次使用干净工作树。现有检查和评测输入须保留。经 `--verify` 显式传入的基准测试（例如 `python3 scripts/factory_benchmark.py`）须在标准输出写一整行，例如 `00BOT_METRICS {"workloadId":"login","tasks":10,"passed":10,"totalTokens":1200,"costUsd":0.04,"durationMs":3000}`。可选 `"toleranceRatio"`（`0.0`–`0.5`）或 `--tolerance-ratio` 用于限定 Token/费用波动容差带并要求超出噪声带的显著改进。各次试验须使用相同工作负载和字段，并另设独立回归检查。`totalTokens`、`costUsd` 和 `durationMs` 可省略。审批要求可复现地修复检查失败、通过更多任务、减少 Token 用量或降低成本，同时其他测量项无回归。耗时仅供参考。

### 交付已审查的候选版本

```sh
00bot deliver --workspace . --run-id "$run_id" --merge-branch main \
  --deploy-local --health 'node --test' --release-local
```

`evolve` 支持相同的交付参数，可在当轮候选版本通过后交付。先检出指定的本地分支，使其处于记录的基线提交并保持工作树干净，同时保留指向已审查提交的 `00bot/<run-id>` 分支。默认交付只允许快进；加上 `--rebase` 后可在隔离工作树中自动变基到前进后的目标分支、重跑验证检查，并允许工作区存在未跟踪的 `.00bot/queue/` 文件。`--deploy-local` 保存按提交编号的快照，`--health` 指定的检查在快照副本上执行，通过后再启用。`--release-local` 保存按提交编号的归档。用同一运行和分支重新执行 `deliver`，即可按回执恢复。本地交付记录保存在 `ZEROBOT_HOME` 下。

外部交付需要 `--deploy-local --release-local --delivery-adapter NAME --target NAME` 和已验证的本地快照。将适配器可执行文件安装在项目及其状态目录之外，并使用绝对路径加入 `PATH`。适配器接收 `<stage> --target NAME --artifact PATH --sha256 DIGEST --run RUN_ID`，成功时在标准输出写一个 JSON 对象，包含 `ok: true`、`stage`、`target`、`runId`、`sha256` 和简短的 `anchor` 标识。正常阶段依次为 `deploy`、`health` 和 `publish`。健康检查失败或中断会触发 `rollback`。

若部署、发布或回滚的结果未确认，须先核对目标端状态。在该次运行的状态目录中，将与操作对应的回执保存为 `<stage>.receipt.json`，与 `promotion.json` 放在一起，再用同一运行、分支、适配器和目标重试 `deliver`。流程读取回执后继续，跳过已确认的外部操作。

自动交付中断后，下一轮使用相同参数的 `evolve` 会优先恢复原候选。健康检查失败会保留原有部署指针，本地分支仍指向已合并的提交。可用同一运行的 `deliver` 修正 `--health` 后重试。

## 调度

`schedule print` 只向标准输出打印模板，由你审阅后交给调度器安装。默认间隔为 `15m`。

```sh
00bot schedule print --cron --workspace . --every 15m
00bot schedule print --launchd --workspace . --every 15m
00bot schedule print --github-actions --workspace . --every 15m
```

将 `ZEROBOT_WORKSPACE` 设为生成模板时所用工作区的绝对路径。cron 和 launchd 需要替换 `/path/to/workspace`，GitHub Actions 需要设置 `vars.ZEROBOT_WORKSPACE`，并使用已有该工作区的自托管 Linux runner。调度环境的 `PATH` 需要包含 `00bot` 和已登录的执行器，`ZEROBOT_HOME` 与 `ZEROBOT_DATA_DIR` 应与命令行一致。

模板使用 `tick` 的默认执行器。要让工厂处理队列任务，在生成的命令中紧跟 `tick` 加上 `--factory`。若要使用 Codex，可添加 `--runner codex --model "$MODEL_ID"`，并在任务环境中设置 `MODEL_ID`。日志写入 `ZEROBOT_HOME` 下的 `projects/<key>/tick.log`，可在调度主机上配置日志轮转。

间隔使用正整数加 `s`、`m`、`h` 或 `d`。cron 模板支持能整除一小时的整分钟数，或能整除一天的整小时数。GitHub Actions 模板的最小间隔为 5 分钟。

## 读取模型用量

准备好 Bot 和服务商配置，将 `MODEL_ID` 设为可用模型名，即可执行一次对话或一组在线探针。

```sh
00bot run 00bot --provider openai --model "$MODEL_ID" --input "概括这个机器人的职责" --json
00bot probe 00bot --provider openai --model "$MODEL_ID" --json
```

`run --json` 的 `usage` 统计单次请求。在线 `probe --json` 的 `usage` 汇总全部探针请求，每次请求的明细见 `live_probe_results[].usage`。`autopilot --json` 的 `usage` 按构建轮次汇总，每轮可能包含多次模型请求。分轮明细见 `$ZEROBOT_HOME/projects/<key>/runs/<run-id>/run.json` 的 `rounds[].usage`。

| 字段 | 含义 |
| --- | --- |
| `inputTokens`、`outputTokens`、`totalTokens` | 实际观测到的数量。输入包含缓存部分，`cacheReadTokens` 和 `cacheWriteTokens` 分别记录缓存读取量和写入量。 |
| `coverage`、`cacheCoverage` | 在全部 `samples` 中，同时有输入量与输出量的样本（`measuredSamples`）占比，以及同时有输入量和缓存读取量的样本（`cacheSamples`）占比。 |
| `cacheHitRate` | 可统计缓存的样本中，缓存读取量大于零的样本比例。 |
| `cacheTokenRatio` | 可统计缓存的样本中，缓存读取总量除以输入总量。 |

未上报的计数、分母为空或为零的比率显示为 `null`。汇总只累加已观测的数值。例如 4 个样本中，只有 2 个上报输入量和缓存读取量，分别是 100/60、200/0，此时 `cacheCoverage` 为 0.5，`cacheHitRate` 为 0.5，`cacheTokenRatio` 为 0.2。固定的指令和工具定义放在变化的输入之前，便于复用稳定前缀。缓存读取量以服务商返回值为准。Claude 上报费用时，`costUsd` 记录本轮费用。
