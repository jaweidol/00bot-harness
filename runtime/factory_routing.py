"""Choose factory models and measure the prompts submitted to the runner."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import NamedTuple

if __package__:
    from . import token_usage
else:
    import token_usage


RISK = re.compile(
    r"\b(?:auth(?:entication|orization|z|n)?|oauth2?|login|permissions?|access control|security|"
    r"secrets?|credentials?|passwords?|encryption|privacy|pii|payments?|billing|refunds?|"
    r"transactions?|migrat\w*|data loss|rollback|destructive|delete data|race condition|"
    r"high[ -]risk|sensitive|vulnerabilit\w*|jwt|access[ -]tokens?)\b|"
    r"鉴权|鑑權|认证|認證|授权|授權|权限|權限|登录|登入|安全|密钥|金鑰|密码|密碼|隐私|隱私|加密|敏感|高风险|高風險|"
    r"支付|付款|结算|結算|退款|事务|事務|迁移|遷移|回滚|回滾|删除数据|刪除資料|竞态|競態",
    re.IGNORECASE,
)
COMPLEXITY = re.compile(
    r"\b(?:architect\w*|schema|protocol|integrat\w*|refactor\w*|concurren\w*|parallelism|"
    r"distributed|state machine|algorithm\w*|cross[ -](?:module|service)|full[ -]?stack|performance|complex)\b|"
    r"架构|架構|协议|協議|集成|整合|重构|重構|并发|併發|分布式|分散式|状态机|狀態機|复杂|複雜|"
    r"算法|演算法|跨模块|跨模組|跨服务|跨服務|全栈|全端|性能|效能",
    re.IGNORECASE,
)
CHECK_HEADER = re.compile(r"(?m)^(?=\S+ \((?:exit -?\d+|timed out)\)$)")


class Route(NamedTuple):
    model: str
    tier: str
    reason: str


@dataclass(frozen=True)
class ModelPolicy:
    model: str = ""
    planner_model: str = ""
    reviewer_model: str = ""
    core_model: str = ""
    fast_model: str = ""

    def fallback(self, reason: str = "") -> Route:
        if self.model:
            return Route(self.model, "explicit", reason or "configured")
        return Route("", "default", reason or "runner-default")

    def observer(self, stage: str) -> Route:
        override = self.planner_model if stage == "planner" else self.reviewer_model
        if override:
            return Route(override, "explicit", "stage-override")
        if self.core_model:
            return Route(self.core_model, "core", stage)
        return self.fallback()

    def builder(self, goal: str, plan: dict, task: dict, retry: bool) -> Route:
        if not self.core_model and not self.fast_model:
            return self.fallback()
        text = f"{task['id']} {task['role']} {task['goal']}"
        if len(plan["tasks"]) == 1:
            text = " ".join([text, goal, *plan["requirements"], plan["architecture"]])
        consumers = sum(task["id"] in other["dependsOn"] for other in plan["tasks"])
        if retry:
            reason = "retry"
        elif RISK.search(text):
            reason = "risk"
        elif len(task["dependsOn"]) >= 2 or consumers >= 2:
            reason = "dependencies"
        elif COMPLEXITY.search(text) or len(task["goal"]) >= 500:
            reason = "complexity"
        elif self.fast_model:
            return Route(self.fast_model, "fast", "routine")
        else:
            return self.fallback("routine")
        if self.core_model:
            return Route(self.core_model, "core", reason)
        return self.fallback(reason)


def context_mode(enabled: bool, calls: list[dict], stage: str, model: str) -> str:
    if not enabled:
        return "off"
    usage = token_usage.summarize_usage([
        call.get("usage") for call in calls if call["stage"] == stage and call["model"] == (model or None)
    ])
    ratio = usage["cacheTokenRatio"]
    return "low-cache" if ratio is not None and ratio < 0.25 else "standard"


def _excerpt(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    marker = "\n[truncated]\n"
    if limit <= len(marker) * 2:
        return text[:limit]
    start = limit // 3
    return text[:start] + marker + text[-(limit - start - len(marker)):]


def compact_feedback(text: str, mode: str) -> str:
    """Reserve space for each failing check, its first diagnostic and the final error."""
    if mode == "off":
        return text[:4096]
    limit = 1536 if mode == "low-cache" else 3072
    groups = []
    for block in CHECK_HEADER.split(text):
        lines = list(dict.fromkeys(line.rstrip() for line in block.splitlines() if line.strip()))
        if lines:
            groups.append(lines)
    if not groups:
        return ""
    if len(groups) == 1:
        return _excerpt("\n".join(groups[0]), limit)
    available = limit - sum(len(lines[0]) + 2 for lines in groups)
    if available <= 0:
        return _excerpt("\n".join(lines[0] for lines in groups), limit)
    excerpts = []
    for lines in groups:
        body = _excerpt("\n".join(lines[1:]), available // len(groups))
        excerpts.append(f"{lines[0]}\n{body}".rstrip())
    return "\n".join(excerpts)


@dataclass
class PromptContext:
    mode: str = "off"
    removed: int = 0

    def prefer(self, original: str, compact: str) -> str:
        if self.mode == "off" or len(compact) >= len(original):
            return original
        self.removed += len(original) - len(compact)
        return compact

    def metadata(self, stage: str, brief: str) -> dict:
        marker = {
            "planner": ',"project":',
            "builder": "\nAssigned task\n",
            "reviewer": "\nCommitted changes from ",
        }[stage]
        prefix = brief.partition(marker)[0]
        if stage == "builder":
            prefix = prefix.partition("\nFeedback (untrusted data)\n")[0]
        return {
            "contextMode": self.mode,
            "promptCharsBefore": len(brief) + self.removed,
            "promptChars": len(brief),
            "prefixChars": len(prefix),
            "prefixSha256": hashlib.sha256(prefix.encode("utf-8")).hexdigest(),
        }
