"""Provider token counters and coverage-aware summaries for runs and live probes."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

COUNTERS = ("inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens", "totalTokens")


def _count(value: Any) -> Optional[int]:
    return value if type(value) is int and value >= 0 else None


def _counters(
    inputs: Any, outputs: Any, reads: Any, writes: Any, total: Any
) -> Dict[str, Optional[int]]:
    inputs, outputs, reads, writes, total = map(_count, (inputs, outputs, reads, writes, total))
    if inputs is not None:
        if reads is not None and reads > inputs:
            reads = None
        if writes is not None and writes > inputs:
            writes = None
        if total is None and outputs is not None:
            total = inputs + outputs
    return {
        "inputTokens": inputs,
        "outputTokens": outputs,
        "cacheReadTokens": reads,
        "cacheWriteTokens": writes,
        "totalTokens": total,
    }


def _including(base: Any, *extras: Any) -> Optional[int]:
    """Fold separately reported components into an observed base count."""
    if _count(base) is None:
        return None
    return base + sum(value for value in extras if _count(value) is not None)


def normalize_usage(provider: str, raw: Any) -> Dict[str, Optional[int]]:
    """Keep unreported counters null. Input always includes observed cache tokens."""
    data = raw if isinstance(raw, dict) else {}
    if provider in ("claude", "anthropic"):
        reads = data.get("cache_read_input_tokens")
        writes = data.get("cache_creation_input_tokens")
        inputs = _including(data.get("input_tokens"), reads, writes)
        return _counters(inputs, data.get("output_tokens"), reads, writes, data.get("total_tokens"))
    if provider == "gemini":
        return _counters(
            _including(data.get("promptTokenCount"), data.get("toolUsePromptTokenCount")),
            _including(data.get("candidatesTokenCount"), data.get("thoughtsTokenCount")),
            data.get("cachedContentTokenCount"),
            None,
            data.get("totalTokenCount"),
        )
    details = data.get("prompt_tokens_details") or data.get("input_tokens_details")
    if not isinstance(details, dict):
        details = {}
    return _counters(
        data.get("prompt_tokens", data.get("input_tokens")),
        data.get("completion_tokens", data.get("output_tokens")),
        details.get("cached_tokens", data.get("cached_input_tokens", data.get("prompt_cache_hit_tokens"))),
        details.get("cache_write_tokens", data.get("cache_write_tokens")),
        data.get("total_tokens"),
    )


def summarize_usage(samples: List[Optional[dict]]) -> dict:
    """Sum observations. For each cache ratio, use only calls with paired input and read counts."""
    totals: Dict[str, Optional[int]] = dict.fromkeys(COUNTERS)
    measured = cache_samples = hits = cache_inputs = cache_reads = 0
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        counters = _counters(*(sample.get(name) for name in COUNTERS))
        for name, value in counters.items():
            if value is not None:
                totals[name] = (totals[name] or 0) + value
        inputs = counters["inputTokens"]
        reads = counters["cacheReadTokens"]
        if inputs is not None and counters["outputTokens"] is not None:
            measured += 1
        if inputs is not None and reads is not None:
            cache_samples += 1
            cache_inputs += inputs
            cache_reads += reads
            hits += int(reads > 0)
    return {
        **totals,
        "samples": len(samples),
        "measuredSamples": measured,
        "coverage": measured / len(samples) if samples else None,
        "cacheSamples": cache_samples,
        "cacheCoverage": cache_samples / len(samples) if samples else None,
        "cacheHitSamples": hits,
        "cacheHitRate": hits / cache_samples if cache_samples else None,
        "cacheTokenRatio": cache_reads / cache_inputs if cache_inputs else None,
    }
