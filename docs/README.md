# `00bot-harness` 文档导航 / Documentation Map

平时日常使用请直接阅读根目录主说明书：**[简体中文使用说明书](../README.zh-CN.md)** | **[English User Guide](../README.md)**。

本仓库的 Markdown 文件分为三类，只有第一类需要人工阅读：

## 1. 人工阅读指南（需要了解底层设计时再看）

| 文档 / Document | 用途 / Purpose |
| --- | --- |
| [根目录中文说明书](../README.zh-CN.md) / [English Guide](../README.md) | 安装、`$00bot` 主入口、6 大 `/00bot-*` 专业技能速查、`00bot` CLI 命令与实战工作流（首选入口） |
| [架构图与深度分析](architecture.zh-CN.md) / [Architecture](architecture.md) | Python 控制面 + TypeScript 证据面双平面架构、信任边界与数据流 |
| [统一技能目录说明](codex-skills.zh-CN.md) / [Unified Skills](codex-skills.md) | 6 个 `00bot-*` 技能包职责边界与安全约束 |
| [FactGate 集成说明](factgate.zh-CN.md) / [FactGate](factgate.md) | 5 级不可覆盖交付生命周期与证据契约 |
| [配置契约](configuration.zh-CN.md) / [Configuration](configuration.md) | `factgate.config.json`、版本记录与 `Repair Case` 字段说明 |
| [候选审核与 Jev 边界](review-workflows.zh-CN.md) / [Candidate Reviews](review-workflows.md) | 发布前候选审核策略与可选 Jev 摘要适配器（[jev.zh-CN.md](jev.zh-CN.md) / [jev.md](jev.md)） |
| [来源与品牌说明](source-lineage.md) / [Brand](brand.zh-CN.md) | Clean-room 实现来源说明与视觉资产规范 |

## 2. 给 AI 按需单跳读取的规程字典（位于 [`../skills/`](../skills)，人工无需通读）

- `00bot` 主入口和 6 个 `00bot-*` 技能包下的 30 余份 `references/*.md` 是模型执行具体子命令时的专项操作手册（例如只有跑 `/00bot-audit db` 时才会读取 `database-audit.md`），平时不会占用对话上下文。

## 3. 机器校验的历史发版档案（供 `00bot gate check` 自动核验）

- `requirements/`、`evidence/`、`../.factgate/` 与 `../openspec/changes/` 保存了本仓库历次版本的真实需求、验收与发布锚点，供自动化测试校验生命周期推导逻辑，平时无需翻阅。

## 事实权威基准

仓库开发红线以 [AGENTS.md](../AGENTS.md) 为准，包定义以 [package.json](../package.json) 为准，FactGate 核心实现以 [src/](../src) 与 [schemas/](../schemas) 为准，唯一权威技能源为 [skills/](../skills)。
