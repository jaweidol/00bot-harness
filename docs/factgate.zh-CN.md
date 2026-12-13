<p align="center">
  <img src="assets/factgate-hero.webp" alt="00-Astro 零号星核与极光净白证据门禁架构" width="100%" />
</p>

# FactGate

[English](factgate.md)

**让软件交付以证据为准。** FactGate 把需求、源码提交、验收证据、修复检查和生产发布锚点变成可以由人和 Coding Agent 共同验证的明确门禁。

> FactGate 已作为 `00bot-harness` v1.0.0 的 TypeScript 交付子系统完整集成。

## 为什么需要 FactGate？

软件交付经常把不同结论混成一句模糊的“完成”。FactGate 明确区分：

```text
planned -> specified -> implemented -> verified -> released
```

- 有提案不等于已实现。
- 测试通过不等于需求证据覆盖完整。
- 验收通过不等于已经生产发布。
- 预览地址不等于生产部署锚点。
- 修复必须有可复现的 red、green 和 regression 证据。

FactGate 只记录事实并推导当前能够成立的最高阶段。它不会执行部署、调用业务服务、发送消息或运行 Agent 平台。

## 快速开始

```sh
pnpm install --frozen-lockfile
pnpm build
node bin/00bot.js gate init --codex
node bin/00bot.js gate check
node bin/00bot.js gate status
```

初始化不会覆盖已有文件。生成内容包括 `factgate.config.json`、可复用的 `AGENTS.md` Harness 合同、`.factgate/`、`openspec/changes/`，以及覆盖完整交付流程的 20 个供应商无关 Codex Skills，其中包括请求链路排查、录屏视觉诊断与经授权的真机测试指引。

FactGate 的权威 Skill 与 00bot Skills 统一存放在 [`skills/`](../skills)。初始化时直接从该目录读取 FactGate Skills，并复制到使用项目的 `.agents/skills/`，仓库内不再维护第二份模板快照。

## 命令

| 命令 | 用途 |
| --- | --- |
| `00bot gate init [--codex]` | 安全创建初始目录与配置 |
| `00bot gate check [--json]` | 校验全部交付门禁 |
| `00bot gate status [--json]` | 查看推导后的生命周期阶段 |
| `00bot gate version validate [path]` | 校验版本记录 |
| `00bot gate acceptance validate <path> --version <path>` | 校验证据覆盖 |
| `00bot gate repair validate [path]` | 校验 Repair Case |
| `00bot gate repair run <path> --phase <phase> [--allow-dirty]` | 不经过 shell 执行声明的 argv 检查并记录结果 |

在命令前使用 `-C <目录>` 可以检查其他项目。

`00bot-factgate` 是独立的 FactGate 命令。

### 修复运行记录

`repair run` 默认拒绝在不干净的工作树上运行（FactGate 自身的运行目录除外），除非显式传入 `--allow-dirty`。每次运行写入 `<paths.repairRuns>/<case>/<phase>.json`（默认是 `paths.repairs` 旁边的 `repair-runs` 目录，例如 `.factgate/repair-runs`；由 `schemas/repair-run.schema.json` 校验），记录提交、时间戳、工作树是否干净、退出码、超时标记，以及 stdout 与 stderr 的 SHA-256 摘要和字节数，从不保存原始输出。`paths.repairRuns` 不能位于 `paths.repairs` 内部。

阶段为 `verified` 或 `closed` 的用例，必须在基线提交上有通过且干净的 `reproduction` 记录，在候选提交上有通过且干净的 `targeted` 与 `regression` 记录，并覆盖当前声明的全部检查。缺失、失败、不干净、过期或提交不符的记录会以 `repair.run-*` 诊断报告。`check` 只读取这些记录，从不执行修复命令。记录是普通文件，请提交到 Git，并依赖 Git 历史提供防篡改证据。

## 完整示例

[`examples/synthetic-shop`](../examples/synthetic-shop) 是完全虚构的双仓库项目，展示 OpenSpec、源码、验收、Repair Case 和生产发布证据的完整闭环。

```sh
00bot gate -C examples/synthetic-shop check
```

继续阅读[架构说明](architecture.zh-CN.md)、[配置参考](configuration.zh-CN.md)、[Codex Skill 目录](codex-skills.zh-CN.md)和[品牌指南](brand.zh-CN.md)。

## 参与贡献

欢迎提交 Issue 和 Pull Request。请阅读 [CONTRIBUTING.zh-CN.md](../CONTRIBUTING.zh-CN.md)、[SECURITY.md](../SECURITY.md)和 [CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md)。Clean-room 来源说明见 [PROVENANCE.md](../PROVENANCE.md)。

## 交付候选审核流程

可选接入完整候选审核、非生产 Hotfix、受限自动审核证据和测试冲突集成审核。使用 `00bot gate review validate`，或登记记录后纳入 `check`。离线校验不授予外部操作权限。见[审核流程](review-workflows.zh-CN.md)。

### 可选 Jev 接入

使用 `00bot gate review jev` 预览最小请求，显式增加 `--send` 才使用环境密钥调用 TypeSafe。[配置、数据范围和失败处理](jev.zh-CN.md)。核心检查保持离线。
