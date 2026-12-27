# 从量化目标到风险交接

[English](verification-recipes.md) · [配方 Schema](../schemas/verification-recipe.schema.json)

聊天用 `/00bot-spec interview` 先查代码，只问会影响结果的决定，一次一问。`/00bot-spec goal` 把决定变成工作负载、阈值、禁改范围、回归与停止条件。`/00bot-gate bootstrap` 起草项目配方。斜杠表示 Skill 用法，不是终端命令；支持的宿主也可用 `$00bot-spec goal`。`00bot skills context --task '/00bot-gate verify' --json` 可预览路由和实际载入的规程。

## 先预览，再执行

1. `00bot verify bootstrap --json` 只输出草稿，不安装依赖、不执行项目、不写文件。从项目清单识别测试、常见启动脚本和 `.env.example` 中的变量名。核对可选变量、夹具和启动参数。无测试时补齐 `checks`，服务端口为 `null` 时改为实际端口并补上行为检查，不需要服务就移除 `service`。
2. 在可信项目中将核对过的草稿另存为 `checks.json`，不要覆盖已有文件。`00bot verify plan --recipe checks.json --json` 校验并展示配方与文件摘要。复查所有脚本、依赖、采集计划和可能的副作用。不要把凭据放进参数或配方。
3. 明确批准后运行 `00bot verify run --recipe checks.json --approve REVIEWED_DIGEST --json`，替换最后的摘要。不要自动把预览结果管道给执行器。摘要仅绑定配方字节，不认证批准人，不固定源码、依赖或环境；更换代码后仍须核对信任范围。程序直接在指定 `--workspace` 以当前权限运行，**不是沙箱**。只使用可信、隔离、无生产凭据的测试项目。

以下是可直接在空的 Node 测试目录中试用的合成示例，标准输出为三个字节 `abc`：

```json
{
  "schemaVersion": 1,
  "checks": [{
    "id": "export",
    "argv": ["node", "-e", "process.stdout.write('abc')"],
    "repeat": 3,
    "timeoutSec": 5,
    "maxDurationMs": 2000,
    "stdoutSha256": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
  }]
}
```

实际项目先用相同输入测量基线，经核对后固定预期摘要，不能用候选重写预期。`maxDurationMs` 是整条命令的实测耗时（含启动），不是内部函数耗时。内部指标应由专用基准脚本断言。`repeat` 每项 1–20 次，最多 32 项、合计 100 次；同一服务与工作区会复用，测试自己重置夹具。任一失败都保留，阻塞终止该项余下尝试。`timeoutSec` 大于 0 且不超过 1800，检查默认 300 秒，启动默认 30 秒。`.00bot/STOP` 阻止后续尝试。

## 应用检查

可选的 `service` 例子：`{"argv":["pnpm","run","start"],"port":3000,"timeoutSec":30}`。要求 POSIX 前台进程，配置应用仅监听回环地址。先拒绝已监听的端口，再等待 `127.0.0.1` 上该端口就绪，结束时清理本次启动的进程组。只探测 TCP 并不证明服务身份；依赖项须标记 `requiresService: true`，断言产品特有的成功和拒绝行为。服务失败不妨碍独立检查。全局 `requiredEnv` 是所有检查的前提，只填写变量名。

浏览器检查可用 `argv: ["00bot","capture","run","--plan",".00bot/capture/login.json","--phase","check"]`。需先批准带断言的采集计划、合成数据及本地取证写入。普通验证回执只保留状态、耗时和输出摘要，不保存命令输出。退出码 0 表示所有尝试达标，1 表示存在失败，2 表示拒绝或阻塞；失败和阻塞可能同时存在。报告不是正式验收、修复或发布事实。`00bot gate check` 不执行配方，Repair Case 仍只由 `00bot gate repair run` 显式执行。

## 分析证据

- `/00bot-audit bugs --challenge` 或 `00bot audit bugs --challenge --json` 为每个静态候选准备反证问题，不运行项目、不自动调用模型。独立审查者需另行安排。用同一范围加 `--review-stdin` 提交 `{"decisions":[{"id":"候选摘要","verdict":"refuted","evidenceId":"guard-1"}]}`。裁决可为 `refuted`、`survives`、`unresolved`。保留编号对应的证据；工具不认证审查者或证据，不能把候选变成已复现缺陷。源文件改变后旧编号失效，未展示或未答项仍待核。`--fail-on-findings` 仍检查全部原始候选；不能与 `--enqueue` 合用反证模式。
- 将已保存的执行回执送给 `00bot audit triage --observations-stdin --json < result.json` 或 `00bot audit flaky --observations-stdin --json < result.json`。外部脱敏输入示例：`{"observations":[{"cohort":"rev1-ci","id":"login","attempt":1,"status":"failed","signature":"parse-body"}]}`。`cohort` 只合并版本、环境和夹具可比的样本；默认每次运行独立。按签名归并并不证明共同根因。同一用例同时出现 `passed` 和 `failed` 才是偶发候选，`blocked` 不计入。聊天用 `/00bot-audit triage` 或 `/00bot-audit flaky`。
- `/00bot-gate learn` 提炼重复纠正，`00bot lessons --suggest-stdin --json` 接受 `{"corrections":[{"ruleId":"verify-first","evidenceId":"run-1","cause":"objective"}]}`。相同规则至少两个独立证据编号才提议。原因可为 `context`、`routing`、`preference`、`objective`、`obsolete`。只提议，不写经验账本。
- `/00bot-bot maintain` 规划有限轮次的 `evolve --scan-only` 巡检，不注册定时器。`/00bot-gate handoff` 报告最难回滚处、已测与未测层、代做决策、与计划的偏差及最短复验方法。云端执行、推送、PR 和合并均不自动触发。
