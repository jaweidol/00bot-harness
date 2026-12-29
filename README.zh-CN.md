<p align="center">
  <img src="docs/assets/factgate-hero.webp" alt="00-Astro 零号星核与极光净白工程治理架构" width="100%" />
</p>

# `00bot-harness` 使用说明书

**语言：** [English](README.md) | **简体中文** | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md)

`00bot-harness` 是一套研发工具箱，兼容 Antigravity、Claude Code、Codex 和 Cursor。按你要解决的问题选择入口：

1. **代码审计与性能排查（`00bot-audit`）**：只读查找 Bug、权限问题、慢 SQL、事务死锁、性能瓶颈和测试缺口。
2. **[跨平台界面体检与交互回归](#前端页面体检)（`00bot audit ui` / `00bot capture`）**：查电脑和手机网页的布局、控件和请求；检查微信小程序、iOS 和 Android 当前画面，比较截图。网页交互可另用 `capture` 录屏和验证断言。
3. **接口、录屏与真机诊断（`00bot-diagnose`）**：定位请求在哪一步失败，从录屏还原操作顺序，在 Android 或 iOS 真机上复核。
4. **缺陷修复与发版门禁（`00bot gate`）**：核对复现、修复和回归记录，分别验证代码提交、验收与上线证据。
5. **需求分析与技术方案（`00bot-spec`）**：评估改动范围，用 OpenSpec 记录方案和任务。
6. **机器人设计与巡检（`00bot-bot`）**：设计单职责机器人，测试行为边界，检查定时任务的 Token 消耗。
7. **文案润色与合规检查（`00bot-copy`）**：对照实际功能核对页面提示与用户手册，去除黑话和机械套话。

---

## 一、快速安装与环境自检（1 分钟上手）

```bash
cd /path/to/00bot-harness

# 一键编译并注册全局命令 (00bot) 与 Antigravity / Codex / Claude 技能包
bash install.sh

# 检查本地 Python / Node / 舰队与环境就绪状态
00bot doctor
```

> `/00bot` 是主聊天口令，`/00bot-*` 是专业口令，`00bot ...` 是终端命令，三者不一一对应。若 `00bot audit --help` 没有 `ui`，先在当前仓库运行 `node bin/00bot.js audit ui`，再用 `type -a 00bot` 核对终端是否指向旧安装。

---

## 二、聊天框怎么用？（`$00bot` 主入口）

推荐只使用一个主入口：**`$00bot`** 或 **`/00bot`**。它会按“需求分析与评审 → 设计 → 开发 → Web/小程序/Android/iOS 跨平台功能与性能测试 → 验收发布”识别阶段，再选择下面六个专业模块；默认简短中文回答，找问题和审查保持只读，不会因为识别出模块就自动改文件。需要精准控制时仍可直接点名专业入口。

```text
$00bot 主动找当前项目的 bug
$00bot 检查图片里的多余手和头身比例
$00bot 开发一个登录功能
$00bot 验收修复后的证据
```

全部专业能力仍由 **6 个 `00bot-*` 模块**提供；不带参数输入 `/00bot` 会展示模块菜单，不会擅自改文件：

| 技能入口 | 什么时候用 | 常用口令示例 |
| :--- | :--- | :--- |
| **[00bot-audit](skills/00bot-audit/SKILL.md)** | 找 Bug、检查前端布局与移动端适配、查越权、慢 SQL 和并发瓶颈，审查项目规范 | `/00bot-audit`（推荐菜单）<br>`/00bot-audit bugs`（找 Bug）<br>`/00bot-audit ui`（前端审查）<br>`/00bot-audit security db`（安全与数据库）<br>`/00bot-audit perf`（性能）<br>`/00bot-audit agents`（项目规范） |
| **[00bot-diagnose](skills/00bot-diagnose/SKILL.md)** | 线上/联调接口报错追查首个失败节点、从 Bug 录屏抽帧排时间线、跑 Android / iOS 真机分层验证 | `/00bot-diagnose request`（查网关/多服务链路报错）<br>`/00bot-diagnose video`（FFmpeg 抽帧分析录屏）<br>`/00bot-diagnose device`（Android / iOS 真机验证） |
| **[00bot-gate](skills/00bot-gate/SKILL.md)** | 用红-绿-回归机制修可复现 Bug、核验版本验收证据链、发版收口、沉淀修复经验笔记 | `/00bot-gate repair`（建立并验证 Repair Case）<br>`/00bot-gate acceptance`（核对需求->用例->证据覆盖率）<br>`/00bot-gate knowledge`（脱敏归档踩坑经验） |
| **[00bot-spec](skills/00bot-spec/SKILL.md)** | 新功能动工前先探路、写 OpenSpec 变更提案与任务清单、在 FactGate 登记新版本号 | `/00bot-spec explore`（只读评估改动方案）<br>`/00bot-spec propose`（生成 proposal.md 与 tasks.md） |
| **[00bot-bot](skills/00bot-bot/SKILL.md)** | 按风险编排项目改动、创建单职责 Bot、跑四探针、巡检与本地 Webhook | `$00bot-bot auto 开发一个登录功能`<br>`/00bot-bot design`<br>`/00bot-bot healthcheck` |
| **[00bot-copy](skills/00bot-copy/SKILL.md)** | 文风体检、去 AI 味、文案合规检查、交接摘要、用户手册和 `COPY_RULES.md` | `/00bot-copy tone docs/guide.md`<br>`/00bot-copy review src/pages/`<br>`/00bot-copy collaboration`<br>`/00bot-copy polish README.md`<br>`/00bot-copy draft` |

### 自动路由与按需加载（不再整包塞入上下文）

用 `/00bot-audit focus src/orders` 只看指定模块和直接影响链，或用 `/00bot-audit diff 复核未提交改动` 检查原问题与新回归。两者是[只读审查范围](docs/codex-skills.zh-CN.md#聚焦体检与-diff-复核)，不是发版门禁。`/00bot-copy review 公开产品定价页` 会按读者和渠道加载适用预设。

聊天直接说 **“使用 00bot 开发一个登录功能”**，或用 `$00bot 开发一个登录功能` 让主入口自动选择编排能力；也可用 `$00bot-bot auto 修复分页问题` 明确指定。[自动编排](docs/codex-skills.zh-CN.md#自动编排)让普通改动留在当前会话，多模块或高风险改动先建议 Factory 分工。有明确授权、验证命令和预算才执行。只想找问题，用 `$00bot 主动找 Bug` 或 `/00bot-audit bugs`，不会转成修复。

运行时最多选择一个主流程，显式专项优先。独立路由预览中，未点名 00bot、没有强意图的普通开发请求仍加载 0 份正文。Factory、Autopilot 普通开发任务和配置相应技能的实时 Bot 可直接识别开发目标。预览只显示指引，不执行任务。

```bash
00bot auto --goal "开发前后端搜索功能并补测试" --json  # 只预览，不调用模型
00bot skills catalog --json
00bot skills context --task "使用 00bot 开发一个登录功能"
00bot skills route --task "审计 SQL 索引与迁移风险" --json
00bot skills context --task "排查 MySQL 死锁和锁等待" --json
00bot skills context --task "FactGate 验收证据不完整" --max-chars 2400
```

用 `/00bot-audit db MySQL` [审查 InnoDB 事务](docs/codex-skills.zh-CN.md#mysql-事务审计)。助手根据代码和脱敏证据区分锁等待、连接池排队与提交结果未知，不执行 SQL 或压测。单独使用 `/00bot-audit db` 仍是通用数据库审计。

机器可读路由表位于 [skills/skill-routes.json](skills/skill-routes.json)。同一进程内目录扫描会复用带文件签名校验的缓存，避免一次请求重复解析主入口和六份 Skill 正文。Factory 的规划、并行构建与独立审查共用一份最多 3,200 字符的胶囊，重试时复用同一前缀。Bot 实时对话最多加载 2,400 字符，Skill 胶囊放在当前用户消息中，系统提示本身保持稳定。运行记录会同时保存路由决策、已加载和省略的参考、原文/注入字符数、节省量、前缀 SHA-256，以及供应商实际返回的输入、缓存读写与输出 Token。

---

## 三、终端命令行怎么用？（`00bot` CLI 速查表）

加 `--json` 可查看结构化结果。`tick` 有结果时输出一行 JSON，`schedule print` 输出调度模板。

### 前端页面体检

**网页**：直接传你有权测试的 HTTP(S) 最终地址。默认同时检查电脑和手机，也可只选一端。用引号包住含 `&` 的地址。示例中的 `.invalid` 是占位域名，请换成实际域名或 IP。

```sh
00bot audit ui                                      # 只看用法，不猜端口
00bot audit ui http://localhost:3000                 # 检查桌面和手机首屏
00bot audit ui 'https://shop.invalid/' --viewport mobile
00bot audit ui 'https://shop.invalid/' --allow-host shop.invalid --viewport desktop --json
00bot audit ui http://localhost:3000 --json --fail-on-findings
00bot audit ui http://localhost:3000 --baseline RUN_ID  # 替换成上次输出的 runId
```

- **检查什么**：Chromium 分别打开 1440×900 和 390×844 视口，检查横向溢出、控件中心被遮挡、无障碍名称缺失、控制台错误、未捕获异常和失败请求。报告列出修复建议与本次加载、首次内容绘制耗时。它不是 Lighthouse 评分、完整无障碍认证或真机测试。
- **地址授权**：除 `localhost`、`127.0.0.1`、`::1`、`.localhost` 和 `.test` 外，局域网或公网 IP、域名都需要本次确认。在交互终端输入 `y`，或用 `--allow-host` 指定与网址完全一致的主机名或 IP（不带协议、端口和路径）。`--json` 和非交互环境必须用该参数。不保存授权，不接受通配符。
- **页面范围**：页面脚本会运行；只放行同源 GET/HEAD，拦截跨源资源、重定向、写请求和 WebSocket。网页如果依赖第三方资源或登录态，截图可能不完整。请直接提供跳转后的 URL，不在地址中放密码。

**微信小程序和原生 App**：先打开要检查的测试页面。选择一个来源，不自动登录、切换页面、安装组件或操作业务数据。`--project` 指定小程序根目录，原生 App 不需要小程序项目。

```sh
00bot audit ui --project ./mini                         # 微信开发者工具内置模拟器
00bot audit ui --project ./mini --source desktop        # macOS 点选电脑微信小程序窗口
00bot audit ui --project ./mini --source android --device SERIAL
00bot audit ui --project ./mini --source ios --device UDID
00bot audit ui --app android --device SERIAL            # 安卓手机或模拟器
00bot audit ui --app ios --device UDID                   # 已连接的 iPhone
00bot audit ui --app ios-simulator --device UDID         # 已启动的 Xcode 模拟器
00bot audit ui --app ios --source file --target shots/home.png
00bot audit ui --project ./mini --source file --target shots/home.png --baseline RUN_ID
```

- **微信开发者工具**：安装并授权 `wechatide` 命令行，在工具中打开含 `project.config.json` 的项目。默认 `--source devtools` 和 `--source simulator` 都截取该项目当前模拟器画面。其他小程序来源也接受含 `app.json` 的项目。
- **电脑微信窗口**：macOS 需要屏幕录制权限，可点选窗口或指定 `--window-id 窗口号`。Windows 需要十进制 `--window-id HWND` 和支持 `ImageGrab.grab(window=...)` 的 Pillow。不会自动改截整个桌面。
- **手机和模拟器**：将 `SERIAL` 换成 `adb devices` 中的序列号；安卓小程序需在前台，安卓 App 可加 `--package 包名` 核对前台应用。iPhone 需要已信任、解锁并支持 `idevicescreenshot` 的设备（`idevice_id -l` 查 UDID）。iOS 模拟器使用 `xcrun simctl list devices booted` 中的 UDID。设备截图包含整个当前屏幕，先隐藏私人通知；项目目录不能证明手机或窗口中打开的版本。设备不支持时，用 `--source file --target 项目内相对路径` 导入 PNG、JPEG 或 WebP。
- **截图检查范围**：检查画面中间 80% 高度是否纯色；加 `--baseline RUN_ID` 比较同一工作区、来源、格式和尺寸的像素。纯色或像素变化是线索，`needs-review` 表示仍要目视复核，不代表 DOM、点击、网络或业务流程通过。

**共同设置**：截图和 `report.json` 存在 `$ZEROBOT_HOME/projects/<项目键>/ui-audits/<runId>/`，默认根目录为 `~/.00bot`，不上传。可以从非仓库的 `~` 运行网页或 App 检查；用 `--workspace` 选择其他工作区。普通项目内不允许存放审计目录。所有模式均需 Playwright 和 Chromium：在 00bot 源码目录运行 `pnpm install --frozen-lockfile`、`pnpm exec playwright-core install chromium`，也可用 `ZEROBOT_PLAYWRIGHT` 指定可信安装。完成退出 `0`；加 `--fail-on-findings` 且有线索时退出 `1`；参数无效、工具不可用或采集不完整退出 `2`。只审查源码用聊天命令 `/00bot-audit ui`。

### 1. 代码审计探针（毫秒级本地执行，零大模型 Token 消耗）

```bash
# 自动识别目标项目技术特征（前端/数据库/批处理/规范文件），输出推荐审计菜单
00bot audit menu --workspace /path/to/your-project

# 确定性校验仓库内全部 SKILL.md / AGENTS.md / README.md 语法、行数预算与相对死链
00bot audit governance --workspace /path/to/your-project

# 定向检查：每个指定路径都得命中可校验的文件；排除项是字面路径，不是通配符
00bot audit governance --paths skills --exclude skills/archive --json

# 安全扫描目录体积分布、p50/p90/p99 分位数、碎小文件与脚本归档堆积（零文件内容读取）
00bot audit artifacts --workspace /path/to/your-project

# 只读中文正文文风体检；排除标题、列表、表格、引用、代码等结构，输出可解释信号
00bot audit tone --workspace /path/to/your-project --target README.md
```

`audit tone` 不调用模型、不修改稿件，也不判断作者身份。它默认从标准输出返回报告；先用 `--json` 保存改前报告，再在改稿后用 `--compare-json` 比较。报告保留文件级计数与正文/结构源行账本，并把对比标为 `direct`、`qualified` 或 `blocked`，避免把增删文件、或把正文搬进列表/表格/引用/代码块误判成文风改善。

#### 主动找 Bug，不需要先登记故障

```sh
00bot audit bugs --workspace .
00bot audit bugs --target src --json
00bot audit bugs --diff-base origin/main --fail-on-findings --json
```

`audit bugs` 只读分析当前工作区的所有文本文件，无论已提交、已修改还是新建，跳过二进制文件。所有文件都会检查残留的合并冲突标记，严格 JSON 文件还会检查重复键；Python、JavaScript 和 TypeScript 另有语法树规则。它不会运行项目代码、测试或模型。每条**候选问题**都有位置、原因和验证建议。用 `/00bot-audit bugs` 让助手继续对照行为约定找反例，补查静态规则覆盖不到的逻辑。零命中不代表项目没有 Bug。

`--diff-base` 使用本地 Git 引用，不拉取远端。它检查**有变化的整个文件**，不是只检查新增行，也包括未被忽略的新源码。完整扫描默认退出 `0`；加 `--fail-on-findings` 后，有候选时退出 `1`。覆盖不完整或范围无效退出 `2`。详见[扫描范围与限制](docs/codex-skills.zh-CN.md#主动找-bug)。需要对已提交的代码执行经授权的测试时用 `evolve --scan-only`，确认缺陷后再用 `gate repair` 做修复验证。

#### 代码质量检查：新代码不跟着旧代码的坏习惯走

```sh
00bot audit quality --workspace .
00bot audit quality --diff-base origin/main --fail-on-findings --json
```

`audit quality` 统计 Python、JavaScript 和 TypeScript 函数的长度、圈复杂度、嵌套深度和参数个数，并标出吞掉异常、裸 `except`、可变默认参数、`var`、`any`、调试语句，以及 Tab 缩进、行尾空格、CRLF 和超长行。新代码只按一套标准检查：项目声明的配置（`.editorconfig`、`pyproject.toml` 里的 `[tool.ruff]` 或 `[tool.black]`、Prettier），没有声明时使用该语言的通用规范。旧代码里“多数人怎么写”永远不会成为标准，所以项目再乱也不会拉低新代码的要求。如果项目有意采用不同写法，请把它写进配置，例如在 `.editorconfig` 里设置 `max_line_length = 120`。

加 `--diff-base` 后，每条问题分为 `new`（新增行，或新出现、新超标的函数）、`worsened`（原本就超标的函数变得更差）和 `legacy`（旧问题）。`--fail-on-findings` 只在出现 new 或 worsened 时退出 `1`，旧问题只报告、不阻断。报告里的 `inventory` 会列出改动文件中混用的旧写法，并写明新代码实际遵循的标准。Autopilot 和 factory 的开发代理也会收到同一条规则，并被要求用最朴素、能解决问题的写法，不炫技。factory 审查代理会驳回照搬旧缺陷、或比任务所需更复杂的新代码。

#### 图片质检：多余手、头身比例和修图复核

在能看图的助手里附图，输入 `/00bot-audit image` 做 12 项综合检查。只查多余手、头身比例用 `/00bot-audit anatomy`，查接触和透视用 `physics`，查表格阅读方向用 `image-text`。修图后附上原图和新图，使用 `/00bot-audit image-compare`。出图前也可以要求生成防错约束，但不能据此判定成图合格。

```sh
00bot audit anatomy --target scene.png --json
00bot audit image-compare --before original.png --target edited.png --json
```

离线 CLI 只准备和校验[复核记录](docs/codex-skills.zh-CN.md#图片质检)，不识别画面、不上传、不改图。没有视觉观察时返回 `needs-review`（退出码 `2`）。

### 2. FactGate 交付证据与红绿回归门禁（`00bot gate`）

生命周期由客观证据自动推导，不可人工强改：`planned -> specified -> implemented -> verified -> released`。

```bash
# 在业务项目里初始化 .factgate/ 目录、AGENTS.md（加 --codex 同步拷入 00bot 主入口和 6 个 00bot-* 技能）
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

### 网页修复的截图与录屏证据（`00bot capture`）

把能复现 Bug 的操作步骤写进采集计划（`.00bot/capture/` 下的 JSON 文件）。00bot 用无界面浏览器打开本地页面，每一步执行后截一张图，并录下整个过程。在有 Bug 的提交上运行一次（`baseline`，预期失败），在修复后的提交上再运行一次（`candidate`，预期通过）。

```bash
00bot capture preflight --plan .00bot/capture/login.json   # 返回 ready，或 blocked 及原因
00bot capture run --plan .00bot/capture/login.json --phase baseline
00bot capture run --plan .00bot/capture/login.json --phase candidate
00bot capture compare --baseline <baseline 记录> --candidate <candidate 记录>
00bot capture verify <记录>
```

只有同一份计划在一个干净提交上失败、在另一个干净提交上通过时，`compare` 才会给出 `reproduced-and-fixed`。截图和视频保存在 `ZEROBOT_HOME` 下。项目里的记录（`.factgate/captures/` 或 `.00bot/captures/`）只保存文件名、SHA-256 摘要和大小，`verify` 用来核对本地文件是否被改动。计划只能使用 `goto`、`fill`、`click`、`expectText` 等步骤，不能写脚本。默认只访问 `localhost`、`.localhost` 和 `.test` 主机，其他主机需要 `--allow-host`，其余请求会被拦截并计数。Playwright 为可选依赖：在项目中安装 `playwright` 或 `playwright-core`，或设置 `ZEROBOT_PLAYWRIGHT`。`capture run` 通过时退出码为 `0`，失败为 `1`，无法运行为 `2`，可直接作为 Repair Case 的复现命令。计划会随项目提交，请只使用测试数据。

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

### 让项目按量化目标自验证

聊天里用 `/00bot-spec interview` 排查需求盲区，`/00bot-spec goal` 明确成功指标与不可破坏的行为，`/00bot-gate bootstrap` 起草自验证配方。以上均不自动执行项目。在可信的项目目录中：

```sh
00bot verify bootstrap --json
00bot verify plan --recipe checks.json --json
00bot verify run --recipe checks.json --approve REVIEWED_DIGEST --json
```

先检查第一步的草稿，补齐缺项并另存为新的 `checks.json`。只有第三步会执行，需把 `REVIEWED_DIGEST` 换成审核过的配方摘要。详见[配方示例、授权与退出码](docs/verification-recipes.zh-CN.md)。用 `00bot audit bugs --challenge` 准备反证问题，`audit triage` 与 `audit flaky` 只读分析已有结果。局部验证不能替代正式验收。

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

通过 [mcp_config.json](mcp_config.json) 挂载 `runtime/mcp_server.py` 后，宿主环境可直接调用以下 15 个工具：

- **审计、文案与探针**：`00bot_audit_router`、`00bot_audit_bugs`、`00bot_audit_image`、`00bot_audit_governance`、`00bot_scan_artifacts`、`00bot_copy_tone`
- **技能路由**：`00bot_skill_route`、`00bot_skill_context`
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
│   ├── 00bot-audit/              #   ├─ 20 个专项，含主动找 Bug、故障归并、不稳定测试与图片质检
│   ├── 00bot-copy/               #   ├─ 7 份文案审校/文风体检/协作蒸馏/润色/起草/合规预设子规程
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
