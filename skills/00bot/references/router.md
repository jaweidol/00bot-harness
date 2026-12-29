# 00bot 主入口路由表

主入口只做分类和上下文选择；它不会替代专业模块，也不会因为识别出模块就获得写入或外部操作权限。

## 选择顺序

1. **明确口令优先**：`$00bot-audit bugs`、`/00bot-gate repair` 等直接进入指定模块；`$00bot <需求>` 先走本表。
2. **任务类型其次**：审计、开发、诊断、验收、规范、文案六类只选一个主模块。
3. **安全边界最后**：问答、计划、审查和找 Bug 保持只读；只有明确的修改授权才允许实现，并且仍需验证。

## 生命周期路由

| 用户目标 | 先选模块 | 后续衔接 |
| --- | --- | --- |
| 需求分析、需求评审、澄清范围 | `00bot-spec interview/goal` | 再用 `00bot-audit code` 复核约束和调用链 |
| 产品、交互、视觉或技术设计 | `00bot-spec explore/propose` | 用 `00bot-audit design-docs/ui` 检查设计规范和跨端界面 |
| Web、小程序、Android、iOS 功能测试 | `00bot-audit ui` + `00bot-diagnose request/video/device` | 用 `00bot-gate verify` 固化验证证据 |
| 跨平台网页/应用性能 | `00bot-audit ui/perf` | 用 `00bot-gate verify` 做性能回归和验收 |
| 从需求一路做到发布 | 依次调用上述阶段 | 最后进入 `00bot-gate acceptance/release` |

## 常用例子

| 用户说法 | 主模块/子模式 |
| --- | --- |
| `主动找当前项目的 bug`、`找多余的手和头身比例` | `00bot-audit bugs` / `anatomy` |
| `需求分析评审`、`澄清需求和成功指标` | `00bot-spec interview` / `goal` |
| `设计页面和技术方案`、`做跨端设计评审` | `00bot-spec propose` / `00bot-audit ui` |
| `开发登录功能`、`修复分页并补测试` | `00bot-bot auto` |
| `测试 Web、小程序、Android、iOS 功能` | `00bot-diagnose device` / `00bot-gate verify` |
| `分析跨平台网页性能`、`检查页面加载和请求瀑布` | `00bot-audit ui` / `perf` |
| `接口为什么 500`、`分析这段录屏` | `00bot-diagnose request` / `video` |
| `验证修复是否通过`、`检查验收证据` | `00bot-gate verify` / `acceptance` |
| `如何实现这个需求`、`写 OpenSpec` | `00bot-spec interview` / `propose` |
| `把提示词改短并用中文`、`去掉 AI 腔` | `00bot-copy polish` / `tone` |

## 输出格式

先给一句结论，再给：`已选模块`、`只做什么`、`证据/假设`、`下一步`。发现多个同等匹配项时停止并让用户选择，不要猜测；没有足够证据时标记“待验证”，不要把候选问题写成已确认 Bug。
