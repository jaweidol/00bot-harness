#!/usr/bin/env python3
"""Read-only Chinese prose tone check for Markdown and plain-text drafts.

Computes deterministic, explainable writing signals and review candidates.
The checker never modifies the target, calls a model, or estimates authorship.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import math
import os
import re
import statistics
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

SCHEMA_VERSION = "1.1"
SUPPORTED_SCHEMA_VERSIONS = frozenset({"1.0", "1.1"})
REPORT_KIND = "00bot-copy/tone-report"
TEXT_SUFFIXES = frozenset({".md", ".markdown", ".txt"})
SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".pnpm-store",
    "dist", "build", "exports", "fleet",
})
MAX_FILES = 300
MAX_FILE_BYTES = 2 * 1024 * 1024
MIN_ANALYSIS_CJK = 160
MAX_PER_CATEGORY = 30
PREM_MODIFIER_MIN = 14
PREM_MODIFIER_MAX = 40

COUNTER_KEYS = ("heading", "list", "table", "quote", "code", "link", "media", "rule", "html")
LINE_MIX_KEYS = ("prose", "frontmatter") + COUNTER_KEYS
STRUCTURE_KEYS = COUNTER_KEYS
STRUCTURE_LABELS = {
    "heading": "标题",
    "list": "列表",
    "table": "表格",
    "quote": "引用",
    "code": "代码",
    "link": "链接定义",
    "media": "图片行",
    "rule": "分隔线",
    "html": "HTML 注释",
}

DEFAULT_LIMITS = {
    "minAnalysisCjk": MIN_ANALYSIS_CJK,
    "sentenceCvUniform": 0.30,
    "emDashPer1k": 2.5,
    "semicolonPer1k": 2.2,
    "exclamationPer1k": 1.2,
    "enumCommaPer1k": 12.0,
    "longSentenceCjk": 52,
    "longSentenceShare": 0.45,
    "shortSentenceCjk": 10,
    "rhythmRun": 4,
    "openerRun": 3,
    "connectorChain": 3,
    "longParagraphCjk": 260,
    "minCountForDensity": {
        "emDash": 4,
        "semicolon": 4,
        "exclamation": 3,
        "enumComma": 8,
    },
}

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+")
LIST_RE = re.compile(r"^\s{0,3}(?:[-*+]|\d+[.)、])\s+")
QUOTE_RE = re.compile(r"^\s{0,3}>")
TABLE_RE = re.compile(r"^\s*\|")
RULE_LINE_RE = re.compile(r"^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$")
LINK_DEF_RE = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*\S+")
IMAGE_ONLY_RE = re.compile(r"^\s*!\[[^\]]*\]\([^)]*\)\s*$")
INLINE_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
INLINE_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
INLINE_CODE_RE = re.compile(r"`+[^`\n]*`+")
AUTOLINK_RE = re.compile(r"<[a-z][a-z0-9+.-]*:[^<>\s]+>", re.I)
HTML_TAG_RE = re.compile(r"</?[A-Za-z][^<>\n]*>")
EMPHASIS_RE = re.compile(r"\*\*|__|~~")
SENTENCE_RE = re.compile(r"[^。！？!?]+[。！？!?]?")
COMMENT_START_RE = re.compile(r"^\s*<!--")
CONNECTOR_RE = re.compile(
    r"^(?:然而|因此|此外|与此同时|换言之|总而言之|综上所述|由此可见|"
    r"值得注意的是|不难发现|从这个角度看)[，,：:]?"
)
LEADING_PUNCT = "，。！？、；：“”‘’（）()[]【】《》<>\"' \t"

LEVEL_ORDER = {"focus": 0, "review": 1, "info": 2}
LEVEL_LABELS = {"focus": "优先复核", "review": "按语境复核", "info": "仅记录"}


@dataclasses.dataclass(frozen=True)
class Rule:
    category: str
    label: str
    level: str
    pattern: re.Pattern[str]
    detail: str
    suggestion: str


@dataclasses.dataclass
class Sentence:
    text: str
    start: int
    end: int
    line: int
    length: int
    opening: str


@dataclasses.dataclass
class Paragraph:
    lines: list[tuple[int, str]]
    text: str
    line_map: list[tuple[int, int]]
    sentences: list[Sentence]


@dataclasses.dataclass
class ParsedDocument:
    paragraphs: list[list[tuple[int, str]]]
    counters: dict[str, int]
    line_mix: dict[str, int]


RULES = (
    Rule(
        "opening_filler",
        "开场垫词",
        "focus",
        re.compile(
            r"^(?:说实话|坦白说|不得不说|说真的|说白了|说到底|先说结论|"
            r"不可否认|毋庸置疑|众所周知|显而易见)(?:[，,：:]|$|\s)"
        ),
        "段落以铺垫式套语开场，信息密度偏低。",
        "如果能直接进入事实或判断，就删去垫词；确需口语语气时可保留。",
    ),
    Rule(
        "announcement_colon",
        "宣告式冒号",
        "review",
        re.compile(
            r"(?:一句话总结|先说结论|简单说|说白了|结论|核心|关键|答案|本质|原因|重点)"
            r"(?:是|在于|如下|就是)?[：:]"
        ),
        "先用标签宣告重点，再在冒号后展开，可能增加不必要的阅读层级。",
        "检查冒号前的提示语是否提供信息；纯提示可删除，前句有承接作用时改为句号。",
    ),
    Rule(
        "contrast_frame",
        "对举转折套式",
        "review",
        re.compile(
            r"(?:不是|并非|不在于)[^，。！？\n]{1,24}[，,]?\s*(?:而是|而在于|反倒是)|"
            r"与其说[^，。！？\n]{1,24}[，,]?\s*不如说|"
            r"表面(?:上)?[^，。！？\n]{1,24}[，,]?\s*(?:实际(?:上)?|实则|其实)"
        ),
        "先摆出被否定的判断再转折，连续使用会让论证显得模板化。",
        "保留真实对比信息；无需对照时直接陈述判断，不删掉有价值的反面信息。",
    ),
    Rule(
        "long_premodifier",
        "长定语",
        "review",
        re.compile(
            r"(?:一个|一种|一套|一项|一类|这个|那个|这种|那种)"
            rf"[^，。；：！？\n]{{{PREM_MODIFIER_MIN},{PREM_MODIFIER_MAX}}}的(?=[\u4e00-\u9fff]{{2,6}})"
        ),
        "中心词前修饰语较长，读者需要跨过多个限定成分才能落到核心名词。",
        "可拆成两个短分句，或把修饰信息移到后一句；不要丢失限定词。",
    ),
    Rule(
        "stacked_enumeration",
        "三项以上顿号并列",
        "review",
        re.compile(
            r"(?<![、\u3400-\u4dbf\u4e00-\u9fffA-Za-z0-9])"
            r"[^，。；：！？\n]{1,60}、[^，。；：！？\n]{1,40}、[^，。；：！？\n]{1,40}"
        ),
        "同一分句内连续列出三项以上内容，可能形成清单式堆叠。",
        "若用于穷举清单可保留；正文中可概括、拆分或改变其中一项的句式。",
    ),
    Rule(
        "vague_intensifier",
        "空泛强修饰",
        "review",
        re.compile(r"极致|颠覆性|颠覆式|革命性|全方位|无缝|全面升级|全新升级|深度赋能|里程碑式|跨越式"),
        "修饰词强度高，但可能缺少具体所指或可验证细节。",
        "替换为具体动作、范围或结果；没有信息增量时删去。",
    ),
)

CATEGORY_LABELS = {
    **{rule.category: rule.label for rule in RULES},
    "long_paragraph": "长段落",
    "rhythm_run": "相邻等长句",
    "opener_run": "重复句首",
    "connector_chain": "段首连接词连段",
    "em_dash_density": "破折号密度偏高",
    "semicolon_density": "分号密度偏高",
    "exclamation_density": "感叹号密度偏高",
    "enumeration_density": "顿号密度偏高",
    "rhythm_uniform": "句长波动偏小",
    "long_sentence_share": "长句占比偏高",
}


def count_cjk(text: str) -> int:
    return len(CJK_RE.findall(text))


def _empty_line_mix() -> dict[str, int]:
    return {key: 0 for key in LINE_MIX_KEYS}


def _finalize_line_mix(counts: dict[str, int]) -> dict[str, Any]:
    normalized = {key: int(counts.get(key, 0)) for key in LINE_MIX_KEYS}
    total = sum(normalized.values())
    return {
        **normalized,
        "total": total,
        "proseShare": round(normalized["prose"] / total, 4) if total else 0.0,
    }


def _sum_line_mixes(mixes: Sequence[dict[str, Any]]) -> dict[str, Any]:
    totals = _empty_line_mix()
    for mix in mixes:
        for key in LINE_MIX_KEYS:
            totals[key] += int(mix.get(key, 0))
    return _finalize_line_mix(totals)


def _is_cjk(char: str) -> bool:
    return bool(char) and CJK_RE.fullmatch(char) is not None


def _clip(text: str, limit: int) -> str:
    collapsed = re.sub(r"\s+", " ", text).strip()
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: max(0, limit - 1)] + "…"


def _round(value: Optional[float], digits: int = 2) -> Optional[float]:
    if value is None:
        return None
    return round(float(value), digits)


def _mean(values: Sequence[float]) -> Optional[float]:
    return sum(values) / len(values) if values else None


def _median(values: Sequence[float]) -> Optional[float]:
    return float(statistics.median(values)) if values else None


def _percentile(values: Sequence[int], percentile: int) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    index = math.ceil(percentile / 100 * len(ordered)) - 1
    return float(ordered[max(0, min(len(ordered) - 1, index))])


def _cv(values: Sequence[int]) -> Optional[float]:
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    if mean == 0:
        return None
    return statistics.pstdev(values) / mean


def clean_inline(raw: str) -> str:
    text = INLINE_IMAGE_RE.sub(" ", raw)
    text = INLINE_LINK_RE.sub(r"\1", text)
    text = INLINE_CODE_RE.sub(" ", text)
    text = AUTOLINK_RE.sub(" ", text)
    text = HTML_TAG_RE.sub(" ", text)
    text = EMPHASIS_RE.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_document(text: str, markdown_mode: bool) -> ParsedDocument:
    counters = {key: 0 for key in COUNTER_KEYS}
    line_mix = _empty_line_mix()
    paragraphs: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    in_frontmatter = False
    in_fence = False
    fence_char = ""
    fence_len = 0
    in_comment = False
    in_list_continuation = False

    def flush() -> None:
        nonlocal current
        if current:
            paragraphs.append(current)
            current = []

    for line_no, raw in enumerate(text.splitlines(), 1):
        occupied = bool(raw.strip())
        if markdown_mode and line_no == 1 and raw.strip() == "---":
            in_frontmatter = True
            if occupied:
                line_mix["frontmatter"] += 1
            continue
        if in_frontmatter:
            if occupied:
                line_mix["frontmatter"] += 1
            if raw.strip() in {"---", "..."}:
                in_frontmatter = False
            continue
        if markdown_mode:
            fence_match = FENCE_RE.match(raw)
            if in_fence:
                counters["code"] += 1
                if occupied:
                    line_mix["code"] += 1
                if (
                    fence_match
                    and fence_match.group(1)[0] == fence_char
                    and len(fence_match.group(1)) >= fence_len
                    and not fence_match.group(2).strip()
                ):
                    in_fence = False
                continue
            if fence_match:
                flush()
                in_fence = True
                fence_char = fence_match.group(1)[0]
                fence_len = len(fence_match.group(1))
                counters["code"] += 1
                if occupied:
                    line_mix["code"] += 1
                in_list_continuation = False
                continue
            if in_comment:
                counters["html"] += 1
                if occupied:
                    line_mix["html"] += 1
                if "-->" in raw:
                    in_comment = False
                continue
            if COMMENT_START_RE.match(raw):
                counters["html"] += 1
                if occupied:
                    line_mix["html"] += 1
                if "-->" not in raw:
                    in_comment = True
                continue
        if not occupied:
            flush()
            in_list_continuation = False
            continue
        if markdown_mode:
            if HEADING_RE.match(raw):
                flush()
                counters["heading"] += 1
                line_mix["heading"] += 1
                in_list_continuation = False
                continue
            if RULE_LINE_RE.match(raw):
                flush()
                counters["rule"] += 1
                line_mix["rule"] += 1
                in_list_continuation = False
                continue
            if QUOTE_RE.match(raw):
                flush()
                counters["quote"] += 1
                line_mix["quote"] += 1
                in_list_continuation = False
                continue
            if TABLE_RE.match(raw):
                flush()
                counters["table"] += 1
                line_mix["table"] += 1
                in_list_continuation = False
                continue
            if LIST_RE.match(raw):
                flush()
                counters["list"] += 1
                line_mix["list"] += 1
                in_list_continuation = True
                continue
            if in_list_continuation and (raw.startswith("  ") or raw.startswith("\t")):
                flush()
                counters["list"] += 1
                line_mix["list"] += 1
                continue
            if LINK_DEF_RE.match(raw):
                flush()
                counters["link"] += 1
                line_mix["link"] += 1
                in_list_continuation = False
                continue
            if IMAGE_ONLY_RE.match(raw):
                flush()
                counters["media"] += 1
                line_mix["media"] += 1
                in_list_continuation = False
                continue
            clean = clean_inline(raw)
        else:
            clean = re.sub(r"\s+", " ", raw).strip()
        in_list_continuation = False
        if clean:
            line_mix["prose"] += 1
            current.append((line_no, clean))
        else:
            line_mix["html"] += 1
    flush()
    return ParsedDocument(paragraphs=paragraphs, counters=counters, line_mix=line_mix)


def opening_key(text: str) -> str:
    cleaned = text.lstrip(LEADING_PUNCT)
    cjk_chars = CJK_RE.findall(cleaned)
    if len(cjk_chars) >= 2:
        return "".join(cjk_chars[:2])
    nonspace = re.sub(r"\s+", "", cleaned)
    return nonspace[:2]


def line_for_offset(line_map: Sequence[tuple[int, int]], offset: int) -> int:
    line_no = line_map[0][1] if line_map else 1
    for start, number in line_map:
        if start <= offset:
            line_no = number
        else:
            break
    return line_no


def build_paragraph(lines: list[tuple[int, str]]) -> Paragraph:
    pieces: list[str] = []
    line_map: list[tuple[int, int]] = []
    cursor = 0
    previous = ""
    for line_no, clean in lines:
        if pieces:
            separator = "" if (_is_cjk(previous) and _is_cjk(clean[0])) else " "
            if separator:
                pieces.append(separator)
                cursor += len(separator)
        line_map.append((cursor, line_no))
        pieces.append(clean)
        cursor += len(clean)
        previous = clean[-1]
    text = "".join(pieces).strip()
    sentences: list[Sentence] = []
    for match in SENTENCE_RE.finditer(text):
        chunk = match.group(0)
        body = chunk.strip()
        if not body:
            continue
        leading = len(chunk) - len(chunk.lstrip())
        body_cjk = count_cjk(body)
        if body_cjk < 2 and len(re.sub(r"\s+", "", body)) < 4:
            continue
        length = body_cjk if body_cjk else len(re.sub(r"\s+", "", body))
        start = match.start() + leading
        sentences.append(
            Sentence(
                text=body,
                start=start,
                end=start + len(body),
                line=line_for_offset(line_map, start),
                length=length,
                opening=opening_key(body),
            )
        )
    return Paragraph(lines=lines, text=text, line_map=line_map, sentences=sentences)


def sentence_for_offset(sentences: Sequence[Sentence], offset: int) -> Optional[Sentence]:
    for sentence in sentences:
        if sentence.start <= offset < sentence.end:
            return sentence
    return None


def count_punctuation(text: str) -> dict[str, int]:
    return {
        "emDash": len(re.findall(r"——", text)) + len(re.findall(r"(?<!—)—(?!—)", text)),
        "semicolon": text.count("；") + text.count(";"),
        "enumComma": text.count("、"),
        "colon": text.count("：") + text.count(":"),
        "question": text.count("？") + text.count("?"),
        "exclamation": text.count("！") + text.count("!"),
        "parentheses": text.count("（") + text.count("("),
    }


def _similar_length_runs(sentences: Sequence[Sentence]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    index = 0
    while index < len(sentences):
        end = index
        while end + 1 < len(sentences):
            left = sentences[end].length
            right = sentences[end + 1].length
            tolerance = max(3, 0.2 * min(left, right))
            if left >= 6 and right >= 6 and abs(left - right) <= tolerance:
                end += 1
            else:
                break
        run_length = end - index + 1
        if run_length >= DEFAULT_LIMITS["rhythmRun"]:
            runs.append((run_length, index))
        index = end + 1 if end > index else index + 1
    return runs


def _same_opener_runs(sentences: Sequence[Sentence]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    index = 0
    while index < len(sentences):
        end = index
        while (
            end + 1 < len(sentences)
            and sentences[end].opening
            and sentences[end].opening == sentences[end + 1].opening
            and sentences[end].length >= 8
            and sentences[end + 1].length >= 8
        ):
            end += 1
        run_length = end - index + 1
        if run_length >= DEFAULT_LIMITS["openerRun"]:
            runs.append((run_length, index))
        index = end + 1 if end > index else index + 1
    return runs


def _connector_chains(paragraphs: Sequence[Paragraph]) -> list[list[Paragraph]]:
    chains: list[list[Paragraph]] = []
    current: list[Paragraph] = []
    for paragraph in paragraphs:
        first_text = paragraph.sentences[0].text if paragraph.sentences else paragraph.text
        if CONNECTOR_RE.match(first_text):
            current.append(paragraph)
        else:
            if len(current) >= DEFAULT_LIMITS["connectorChain"]:
                chains.append(current)
            current = []
    if len(current) >= DEFAULT_LIMITS["connectorChain"]:
        chains.append(current)
    return chains


def _compute_metrics(
    paragraphs: Sequence[Paragraph],
    counters: dict[str, int],
) -> dict[str, Any]:
    sentences = [sentence for paragraph in paragraphs for sentence in paragraph.sentences]
    lengths = [sentence.length for sentence in sentences]
    paragraph_lengths = [count_cjk(paragraph.text) for paragraph in paragraphs]
    cjk_chars = sum(paragraph_lengths)
    kchars = cjk_chars / 1000.0 if cjk_chars else 0.0
    punctuation = count_punctuation("\n".join(paragraph.text for paragraph in paragraphs))

    def per_thousand(value: int) -> float:
        return round(value / kchars, 2) if kchars else 0.0

    short_limit = DEFAULT_LIMITS["shortSentenceCjk"]
    long_limit = DEFAULT_LIMITS["longSentenceCjk"]
    chains = _connector_chains(paragraphs)
    connector_opens = sum(
        1
        for paragraph in paragraphs
        if (paragraph.sentences[0].text if paragraph.sentences else paragraph.text)
        and CONNECTOR_RE.match(paragraph.sentences[0].text if paragraph.sentences else paragraph.text)
    )
    return {
        "sentence": {
            "meanLength": _round(_mean(lengths)),
            "medianLength": _round(_median(lengths)),
            "p90Length": _round(_percentile(lengths, 90)),
            "lengthCv": _round(_cv(lengths), 3),
            "shortShare": _round(
                sum(1 for value in lengths if value <= short_limit) / len(lengths)
            ) if lengths else 0.0,
            "longShare": _round(
                sum(1 for value in lengths if value > long_limit) / len(lengths)
            ) if lengths else 0.0,
            "maxLength": max(lengths) if lengths else 0,
        },
        "paragraph": {
            "meanCjk": _round(_mean(paragraph_lengths)),
            "medianCjk": _round(_median(paragraph_lengths)),
            "maxCjk": max(paragraph_lengths) if paragraph_lengths else 0,
            "singleSentenceShare": _round(
                sum(1 for paragraph in paragraphs if len(paragraph.sentences) == 1) / len(paragraphs)
            ) if paragraphs else 0.0,
        },
        "punctuationPer1k": {
            "emDash": per_thousand(punctuation["emDash"]),
            "semicolon": per_thousand(punctuation["semicolon"]),
            "enumComma": per_thousand(punctuation["enumComma"]),
            "colon": per_thousand(punctuation["colon"]),
            "question": per_thousand(punctuation["question"]),
            "exclamation": per_thousand(punctuation["exclamation"]),
            "parentheses": per_thousand(punctuation["parentheses"]),
        },
        "structurePer1k": {
            "headings": per_thousand(counters.get("heading", 0)),
            "listItems": per_thousand(counters.get("list", 0)),
            "quoteLines": per_thousand(counters.get("quote", 0)),
            "tableLines": per_thousand(counters.get("table", 0)),
            "codeLines": per_thousand(counters.get("code", 0)),
        },
        "connectors": {
            "paragraphOpens": connector_opens,
            "longestChain": max((len(chain) for chain in chains), default=0),
            "chains": len(chains),
        },
        "_punctuationCounts": punctuation,
    }


def _make_finding(
    category: str,
    label: str,
    level: str,
    file_name: str,
    line: int,
    excerpt: str,
    sentence: str,
    detail: str,
    suggestion: str,
) -> dict[str, Any]:
    return {
        "category": category,
        "label": label,
        "level": level,
        "file": file_name,
        "line": int(line),
        "excerpt": _clip(excerpt, 90),
        "sentence": _clip(sentence, 180),
        "detail": detail,
        "suggestion": suggestion,
    }


def analyze_document(text: str, file_name: str, markdown_mode: bool) -> dict[str, Any]:
    parsed = parse_document(text, markdown_mode)
    paragraphs = [build_paragraph(lines) for lines in parsed.paragraphs]
    metrics = _compute_metrics(paragraphs, parsed.counters)
    punctuation = metrics.pop("_punctuationCounts")
    cjk_chars = sum(count_cjk(paragraph.text) for paragraph in paragraphs)
    sentence_count = sum(len(paragraph.sentences) for paragraph in paragraphs)
    first_line = paragraphs[0].line_map[0][1] if paragraphs and paragraphs[0].line_map else 1
    findings: list[dict[str, Any]] = []

    for paragraph in paragraphs:
        for rule in RULES:
            last_end = -1
            for match in rule.pattern.finditer(paragraph.text):
                if match.start() < last_end:
                    continue
                last_end = match.end()
                sentence = sentence_for_offset(paragraph.sentences, match.start())
                findings.append(
                    _make_finding(
                        rule.category,
                        rule.label,
                        rule.level,
                        file_name,
                        line_for_offset(paragraph.line_map, match.start()),
                        match.group(0),
                        sentence.text if sentence else "",
                        rule.detail,
                        rule.suggestion,
                    )
                )

        paragraph_cjk = count_cjk(paragraph.text)
        if paragraph_cjk >= DEFAULT_LIMITS["longParagraphCjk"]:
            preview = paragraph.sentences[0].text if paragraph.sentences else paragraph.text
            findings.append(
                _make_finding(
                    "long_paragraph",
                    "长段落",
                    "review",
                    file_name,
                    paragraph.line_map[0][1],
                    f"{paragraph_cjk} 个汉字",
                    preview,
                    "段落长度较大，可能增加扫读成本。",
                    "确认是否围绕单一中心；自然展开可保留，否则按语义拆成两段。",
                )
            )

        for run_length, start_index in _similar_length_runs(paragraph.sentences):
            first = paragraph.sentences[start_index]
            preview = " / ".join(
                sentence.text for sentence in paragraph.sentences[start_index:start_index + 2]
            )
            findings.append(
                _make_finding(
                    "rhythm_run",
                    "相邻等长句",
                    "review",
                    file_name,
                    first.line,
                    f"连续 {run_length} 句长度接近",
                    preview,
                    "连续多句长度接近，节奏可能显得平直。",
                    "若并非刻意排比或清单，可局部合并、拆开或调整一句的句式；不必整篇改变句长。",
                )
            )

        for run_length, start_index in _same_opener_runs(paragraph.sentences):
            first = paragraph.sentences[start_index]
            preview = " / ".join(
                sentence.text for sentence in paragraph.sentences[start_index:start_index + 2]
            )
            findings.append(
                _make_finding(
                    "opener_run",
                    "重复句首",
                    "review",
                    file_name,
                    first.line,
                    f"连续 {run_length} 句以「{first.opening}」开头",
                    preview,
                    "相邻句子使用相同开头，容易形成机械重复。",
                    "若不是刻意排比，可改变其中一句的开头或合并相邻句；保留原意和节奏需要。",
                )
            )

    for chain in _connector_chains(paragraphs):
        first = chain[0]
        excerpt = " → ".join(
            _clip(
                paragraph.sentences[0].text if paragraph.sentences else paragraph.text,
                14,
            )
            for paragraph in chain
        )
        first_sentence = first.sentences[0].text if first.sentences else first.text
        findings.append(
            _make_finding(
                "connector_chain",
                "段首连接词连段",
                "review",
                file_name,
                first.line_map[0][1],
                f"连续 {len(chain)} 段以连接词开头",
                first_sentence,
                f"连续 {len(chain)} 段用显式连接词起头，推进方式可能显得模板化。",
                "仅在论证需要显式路标时保留；可换掉其中一两处的连接词，或把连接词移到主语之后。",
            )
        )

    if cjk_chars >= MIN_ANALYSIS_CJK:
        kchars = cjk_chars / 1000.0
        density_rules = (
            ("emDash", "em_dash_density", "破折号密度偏高", "破折号", "插入、转折或强调"),
            ("semicolon", "semicolon_density", "分号密度偏高", "分号", "并列层级或对应关系"),
            ("exclamation", "exclamation_density", "感叹号密度偏高", "感叹号", "真实的语气强度"),
            ("enumComma", "enumeration_density", "顿号密度偏高", "顿号", "必须穷举的并列项"),
        )
        for key, category, label, display, purpose in density_rules:
            count = punctuation[key]
            per_k = count / kchars
            min_count = DEFAULT_LIMITS["minCountForDensity"][key]
            threshold_key = {
                "emDash": "emDashPer1k",
                "semicolon": "semicolonPer1k",
                "exclamation": "exclamationPer1k",
                "enumComma": "enumCommaPer1k",
            }[key]
            if count >= min_count and per_k > DEFAULT_LIMITS[threshold_key]:
                findings.append(
                    _make_finding(
                        category,
                        label,
                        "review",
                        file_name,
                        first_line,
                        f"正文{display} {count} 处，约 {round(per_k, 2)} 处/千字",
                        "",
                        f"正文{display}密度高于默认提醒线，可能削弱重点或让句式显得单一。",
                        f"逐处确认是否承担{purpose}；可安全替换的改成句号、逗号或直接陈述。",
                    )
                )

        sentence_metrics = metrics["sentence"]
        if (
            sentence_count >= 12
            and sentence_metrics["lengthCv"] is not None
            and sentence_metrics["lengthCv"] < DEFAULT_LIMITS["sentenceCvUniform"]
        ):
            findings.append(
                _make_finding(
                    "rhythm_uniform",
                    "句长波动偏小",
                    "info",
                    file_name,
                    first_line,
                    f"句长 CV={sentence_metrics['lengthCv']}，共 {sentence_count} 句",
                    "",
                    "相邻句子长度较接近，整体节奏可能偏平；这不一定需要修改。",
                    "通读确认是否单调；仅在有具体阅读问题时调整，不为提高 CV 拆句。",
                )
            )
        if (
            sentence_count >= 8
            and sentence_metrics["longShare"] > DEFAULT_LIMITS["longSentenceShare"]
        ):
            findings.append(
                _make_finding(
                    "long_sentence_share",
                    "长句占比偏高",
                    "review",
                    file_name,
                    first_line,
                    f"{round(sentence_metrics['longShare'] * 100, 1)}% 的句子超过 {DEFAULT_LIMITS['longSentenceCjk']} 个汉字",
                    "",
                    "较多长句会增加同时处理多个信息点的负担。",
                    "在信息层次清楚的位置拆成两句，保留限定词和逻辑关系；不必追求短句数量。",
                )
            )

    return {
        "file": file_name,
        "scope": {
            "cjkChars": cjk_chars,
            "proseParagraphs": len(paragraphs),
            "proseSentences": sentence_count,
            "shortText": cjk_chars < MIN_ANALYSIS_CJK,
            "lineMix": _finalize_line_mix(parsed.line_mix),
        },
        "metrics": metrics,
        "counters": parsed.counters,
        "findings": findings,
        "_paragraphs": paragraphs,
    }


def _walk_text_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for current, dirs, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        dirs[:] = sorted(
            name
            for name in dirs
            if name not in SKIP_DIRS and not name.startswith(".") and not (current_path / name).is_symlink()
        )
        for name in sorted(files):
            path = current_path / name
            if path.is_symlink() or not path.is_file():
                continue
            if path.suffix.lower() in TEXT_SUFFIXES:
                found.append(path)
    return sorted(found)


def _display_path(path: Path, display_root: Optional[Path], fallback_root: Path) -> str:
    resolved = path.resolve()
    bases = []
    if display_root is not None:
        bases.append(display_root)
    bases.append(Path.cwd())
    bases.append(fallback_root)
    for base in bases:
        try:
            return resolved.relative_to(base.resolve()).as_posix()
        except (ValueError, OSError):
            continue
    return path.name


def _read_text_file(path: Path) -> tuple[Optional[str], Optional[str]]:
    try:
        size = path.stat().st_size
    except OSError:
        return None, "unreadable"
    if size > MAX_FILE_BYTES:
        return None, "too_large"
    try:
        data = path.read_bytes()
    except OSError:
        return None, "unreadable"
    if b"\x00" in data:
        return None, "binary"
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding), None
        except UnicodeDecodeError:
            continue
    return None, "decode_error"


def analyze_target(target: Path | str, display_root: Optional[Path] = None) -> dict[str, Any]:
    target_path = Path(target)
    if not target_path.exists():
        raise ValueError(f"Target does not exist: {target}")
    if target_path.is_symlink():
        raise ValueError("Target must not be a symbolic link")
    if display_root is None:
        display_root = target_path if target_path.is_dir() else target_path.parent
    files: list[tuple[Path, str]] = []
    skipped: list[dict[str, str]] = []
    if target_path.is_file():
        if target_path.suffix.lower() not in TEXT_SUFFIXES:
            raise ValueError("Target file must be Markdown or plain text")
        display = _display_path(target_path, display_root, target_path.parent)
        files.append((target_path, display))
    elif target_path.is_dir():
        discovered = _walk_text_files(target_path)
        if not discovered:
            raise ValueError("No Markdown or text files found in target")
        if len(discovered) > MAX_FILES:
            skipped.append({
                "path": _display_path(target_path, display_root, target_path),
                "reason": f"file_limit:{len(discovered) - MAX_FILES}",
            })
            discovered = discovered[:MAX_FILES]
        for path in discovered:
            files.append((path, _display_path(path, display_root, target_path)))
    else:
        raise ValueError(f"Unsupported path type: {target}")

    documents: list[dict[str, Any]] = []
    for path, display in files:
        text, error = _read_text_file(path)
        if error is not None or text is None:
            skipped.append({"path": display, "reason": error or "unreadable"})
            continue
        markdown_mode = path.suffix.lower() != ".txt"
        documents.append(analyze_document(text, display, markdown_mode))

    if not documents:
        raise ValueError("No readable Markdown or text files found")

    file_breakdown: list[dict[str, Any]] = []
    for document in documents:
        profile_categories: dict[str, int] = {}
        profile_levels = {"focus": 0, "review": 0, "info": 0}
        for finding in document["findings"]:
            category = finding["category"]
            profile_categories[category] = profile_categories.get(category, 0) + 1
            profile_levels[finding["level"]] = profile_levels.get(finding["level"], 0) + 1
        file_breakdown.append({
            "file": document["file"],
            "scope": document["scope"],
            "metrics": document["metrics"],
            "signals": {
                "total": len(document["findings"]),
                "byLevel": profile_levels,
                "byCategory": dict(sorted(profile_categories.items())),
            },
        })
    file_breakdown.sort(key=lambda item: item["file"])

    pooled_paragraphs: list[Paragraph] = []
    total_counters = {key: 0 for key in COUNTER_KEYS}
    for document in documents:
        pooled_paragraphs.extend(document.pop("_paragraphs"))
        for key in total_counters:
            total_counters[key] += document["counters"].get(key, 0)
    pooled_line_mix = _sum_line_mixes(
        [document["scope"]["lineMix"] for document in documents]
    )
    pooled_metrics = _compute_metrics(pooled_paragraphs, total_counters)
    pooled_metrics.pop("_punctuationCounts")
    pooled_metrics["connectors"] = {
        "paragraphOpens": sum(doc["metrics"]["connectors"]["paragraphOpens"] for doc in documents),
        "longestChain": max((doc["metrics"]["connectors"]["longestChain"] for doc in documents), default=0),
        "chains": sum(doc["metrics"]["connectors"]["chains"] for doc in documents),
    }

    all_findings = [finding for document in documents for finding in document["findings"]]
    all_findings.sort(
        key=lambda item: (
            LEVEL_ORDER.get(item["level"], 9),
            item["file"],
            item["line"],
            item["category"],
            item["excerpt"],
        )
    )
    key_occurrences: dict[str, int] = {}
    for finding in all_findings:
        key_source = "\x1f".join(
            str(finding.get(field, ""))
            for field in ("category", "file", "line", "excerpt", "sentence")
        )
        occurrence = key_occurrences.get(key_source, 0)
        key_occurrences[key_source] = occurrence + 1
        digest = hashlib.sha256(
            f"{key_source}\x1f{occurrence}".encode("utf-8")
        ).hexdigest()[:12]
        finding["findingKey"] = f"tk-{digest}"

    by_category: dict[str, int] = {}
    by_level = {"focus": 0, "review": 0, "info": 0}
    for finding in all_findings:
        by_category[finding["category"]] = by_category.get(finding["category"], 0) + 1
        by_level[finding["level"]] = by_level.get(finding["level"], 0) + 1
    shown: list[dict[str, Any]] = []
    shown_per_category: dict[str, int] = {}
    for finding in all_findings:
        count = shown_per_category.get(finding["category"], 0)
        if count < MAX_PER_CATEGORY:
            shown.append(finding)
            shown_per_category[finding["category"]] = count + 1
    omitted = {
        category: total - shown_per_category.get(category, 0)
        for category, total in sorted(by_category.items())
        if total > shown_per_category.get(category, 0)
    }

    cjk_chars = sum(document["scope"]["cjkChars"] for document in documents)
    scope = {
        "fileCount": len(documents),
        "files": [document["file"] for document in documents],
        "cjkChars": cjk_chars,
        "proseParagraphs": sum(document["scope"]["proseParagraphs"] for document in documents),
        "proseSentences": sum(document["scope"]["proseSentences"] for document in documents),
        "excluded": total_counters,
        "shortText": cjk_chars < MIN_ANALYSIS_CJK,
        "lineMix": pooled_line_mix,
    }
    return {
        "schemaVersion": SCHEMA_VERSION,
        "kind": REPORT_KIND,
        "scope": scope,
        "fileBreakdown": file_breakdown,
        "metrics": pooled_metrics,
        "counts": {
            "total": len(all_findings),
            "shown": len(shown),
            "byLevel": by_level,
            "byCategory": dict(sorted(by_category.items())),
        },
        "findings": shown,
        "omitted": omitted,
        "skipped": skipped,
        "methodology": {
            "approach": "heuristic-style-review",
            "authorshipInference": False,
            "minAnalysisCjk": MIN_ANALYSIS_CJK,
            "maxPerCategory": MAX_PER_CATEGORY,
            "thresholds": DEFAULT_LIMITS,
            "definitions": {
                "proseScope": "正文统计排除 YAML frontmatter、标题、列表、表格、引用、代码围栏、链接定义与图片行。",
                "sentenceLength": "句子长度按汉字数计算；无汉字片段按非空白字符数计算。",
                "lengthCv": "句子长度的总体标准差除以平均值；仅在样本足够时给出提示。",
                "punctuationPer1k": "正文对应标点数除以正文汉字数再乘 1000。",
                "structurePer1k": "对应结构行数除以正文汉字数再乘 1000，分母不是总行数。",
                "lineMix": "按非空源行统计正文、frontmatter 与 Markdown 结构行；正文占比只描述扫描范围，不是文风评分。",
                "fileBreakdown": "按文件保留范围、指标和信号计数，不复制正文内容，用于定位目录级对比中的文件变化。",
                "findingKey": "按类别、文件、行号、摘录、原句和同元组出现次序计算的稳定定位键。",
            },
        },
    }


METRIC_CATALOG = (
    ("汉字数", ("scope", "cjkChars")),
    ("正文段落", ("scope", "proseParagraphs")),
    ("正文句子", ("scope", "proseSentences")),
    ("平均句长", ("metrics", "sentence", "meanLength")),
    ("句长 CV", ("metrics", "sentence", "lengthCv")),
    ("长句占比", ("metrics", "sentence", "longShare")),
    ("平均段长", ("metrics", "paragraph", "meanCjk")),
    ("破折号/千字", ("metrics", "punctuationPer1k", "emDash")),
    ("分号/千字", ("metrics", "punctuationPer1k", "semicolon")),
    ("顿号/千字", ("metrics", "punctuationPer1k", "enumComma")),
    ("感叹号/千字", ("metrics", "punctuationPer1k", "exclamation")),
)


def _get_path(data: dict[str, Any], path: Sequence[str]) -> Any:
    current: Any = data
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return None
        current = current[key]
    return current


def _delta(before: Any, after: Any) -> Optional[float]:
    if (
        isinstance(before, (int, float))
        and not isinstance(before, bool)
        and isinstance(after, (int, float))
        and not isinstance(after, bool)
    ):
        return round(float(after) - float(before), 3)
    return None


def _nonnegative_int(value: Any, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"Tone report has invalid {label}")
    return value


def _count_mapping(value: Any, label: str) -> dict[str, int]:
    if not isinstance(value, dict):
        raise ValueError(f"Tone report has invalid {label}")
    for key, count in value.items():
        if not isinstance(key, str) or not key:
            raise ValueError(f"Tone report has invalid key in {label}")
        _nonnegative_int(count, f"{label}.{key}")
    return value


def _validate_report_shape(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict) or data.get("kind") != REPORT_KIND:
        raise ValueError("Baseline file is not a tone report")
    if data.get("schemaVersion") not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError("Baseline tone report uses an unsupported schema version")
    scope = data.get("scope")
    metrics = data.get("metrics")
    counts = data.get("counts")
    if not isinstance(scope, dict) or not isinstance(metrics, dict) or not isinstance(counts, dict):
        raise ValueError("Baseline tone report is missing required sections")

    _nonnegative_int(scope.get("fileCount"), "scope.fileCount")
    _nonnegative_int(scope.get("cjkChars"), "scope.cjkChars")
    files = scope.get("files")
    if files is not None:
        if (
            not isinstance(files, list)
            or any(not isinstance(item, str) or not item for item in files)
            or len(files) != len(set(files))
        ):
            raise ValueError("Tone report has invalid scope.files")
    excluded = scope.get("excluded")
    if excluded is not None:
        _count_mapping(excluded, "scope.excluded")
    line_mix = scope.get("lineMix")
    if line_mix is not None:
        if not isinstance(line_mix, dict):
            raise ValueError("Tone report has invalid scope.lineMix")
        for key in LINE_MIX_KEYS + ("total",):
            _nonnegative_int(line_mix.get(key), f"scope.lineMix.{key}")
        share = line_mix.get("proseShare")
        if (
            not isinstance(share, (int, float))
            or isinstance(share, bool)
            or not 0.0 <= float(share) <= 1.0
        ):
            raise ValueError("Tone report has invalid scope.lineMix.proseShare")

    _nonnegative_int(counts.get("total"), "counts.total")
    if counts.get("byCategory") is not None:
        _count_mapping(counts["byCategory"], "counts.byCategory")
    if counts.get("byLevel") is not None:
        _count_mapping(counts["byLevel"], "counts.byLevel")

    breakdown = data.get("fileBreakdown")
    if breakdown is not None:
        if not isinstance(breakdown, list):
            raise ValueError("Tone report has invalid fileBreakdown")
        seen_files: set[str] = set()
        for index, item in enumerate(breakdown):
            if not isinstance(item, dict):
                raise ValueError(f"Tone report has invalid fileBreakdown[{index}]")
            file_name = item.get("file")
            if not isinstance(file_name, str) or not file_name or file_name in seen_files:
                raise ValueError(f"Tone report has invalid fileBreakdown[{index}].file")
            seen_files.add(file_name)
            item_scope = item.get("scope")
            item_signals = item.get("signals")
            if not isinstance(item_scope, dict) or not isinstance(item_signals, dict):
                raise ValueError(f"Tone report has invalid fileBreakdown[{index}]")
            _nonnegative_int(item_scope.get("cjkChars"), f"fileBreakdown[{index}].scope.cjkChars")
            _nonnegative_int(item_signals.get("total"), f"fileBreakdown[{index}].signals.total")
    return data


def load_report(path: Path | str) -> dict[str, Any]:
    source = Path(path)
    try:
        if source.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("Baseline tone report is too large")
        data = json.loads(source.read_bytes().decode("utf-8"))
    except OSError as exc:
        raise ValueError(f"Unable to read report JSON: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise ValueError("Baseline report JSON must be UTF-8") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid report JSON: {exc}") from exc
    return _validate_report_shape(data)


def _prose_share(scope: dict[str, Any]) -> Optional[float]:
    mix = scope.get("lineMix")
    if isinstance(mix, dict):
        share = mix.get("proseShare")
        if isinstance(share, (int, float)) and not isinstance(share, bool):
            return round(float(share), 4)
    return None


def _profile_map(report: dict[str, Any]) -> Optional[dict[str, dict[str, Any]]]:
    breakdown = report.get("fileBreakdown")
    if not isinstance(breakdown, list):
        return None
    profiles: dict[str, dict[str, Any]] = {}
    for item in breakdown:
        if not isinstance(item, dict) or not isinstance(item.get("file"), str):
            return None
        profiles[item["file"]] = item
    return profiles


def _shared_scope_summary(
    before: dict[str, Any],
    after: dict[str, Any],
    shared_files: list[str],
    file_set_known: bool,
) -> dict[str, Any]:
    if not file_set_known:
        return {"available": False, "reason": "file-set-unknown"}
    before_profiles = _profile_map(before)
    after_profiles = _profile_map(after)
    if before_profiles is None or after_profiles is None:
        return {"available": False, "reason": "file-breakdown-missing"}

    def summarize(profiles: dict[str, dict[str, Any]]) -> dict[str, int]:
        cjk_chars = 0
        total = 0
        for file_name in shared_files:
            profile = profiles.get(file_name, {})
            scope = profile.get("scope", {}) if isinstance(profile, dict) else {}
            signals = profile.get("signals", {}) if isinstance(profile, dict) else {}
            cjk_chars += int(scope.get("cjkChars", 0))
            total += int(signals.get("total", 0))
        return {"cjkChars": cjk_chars, "signals": total}

    before_totals = summarize(before_profiles)
    after_totals = summarize(after_profiles)
    return {
        "available": True,
        "fileCount": len(shared_files),
        "before": before_totals,
        "after": after_totals,
        "cjkCharsDelta": after_totals["cjkChars"] - before_totals["cjkChars"],
        "signalTotalDelta": after_totals["signals"] - before_totals["signals"],
    }


def compare_reports(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    _validate_report_shape(before)
    _validate_report_shape(after)
    before_scope = before["scope"]
    after_scope = after["scope"]
    before_files = before_scope.get("files")
    after_files = after_scope.get("files")

    if isinstance(before_files, list) and isinstance(after_files, list):
        before_set = set(before_files)
        after_set = set(after_files)
        same_files = before_set == after_set
        file_set_known = True
        file_set_state = "matched" if same_files else "changed"
        shared_files = sorted(before_set & after_set)
        added_files = sorted(after_set - before_set)
        removed_files = sorted(before_set - after_set)
    else:
        same_files = before_scope.get("fileCount") == after_scope.get("fileCount")
        file_set_known = False
        file_set_state = "unknown"
        shared_files = []
        added_files = []
        removed_files = []

    before_count = int(before_scope.get("fileCount", 0))
    after_count = int(after_scope.get("fileCount", 0))
    before_cjk = int(before_scope.get("cjkChars", 0))
    after_cjk = int(after_scope.get("cjkChars", 0))
    scope_comparison = {
        "sameFiles": bool(same_files),
        "fileSetKnown": file_set_known,
        "before": {
            "fileCount": before_count,
            "cjkChars": before_cjk,
            "proseShare": _prose_share(before_scope),
        },
        "after": {
            "fileCount": after_count,
            "cjkChars": after_cjk,
            "proseShare": _prose_share(after_scope),
        },
        "fileCountDelta": after_count - before_count,
        "cjkCharsDelta": after_cjk - before_cjk,
        "sharedFiles": shared_files,
        "addedFiles": added_files,
        "removedFiles": removed_files,
    }

    before_mix = before_scope.get("lineMix")
    after_mix = after_scope.get("lineMix")
    if isinstance(before_mix, dict) and isinstance(after_mix, dict):
        structure_rows = []
        for key in STRUCTURE_KEYS:
            before_value = int(before_mix.get(key, 0))
            after_value = int(after_mix.get(key, 0))
            structure_rows.append({
                "key": key,
                "label": STRUCTURE_LABELS[key],
                "before": before_value,
                "after": after_value,
                "delta": after_value - before_value,
            })
        structure_state = (
            "changed"
            if any(row["delta"] != 0 for row in structure_rows)
            else "matched"
        )
    else:
        structure_rows = []
        structure_state = "unknown"

    validity_codes: list[str] = []
    if file_set_state == "changed":
        validity_codes.append("file-set-changed")
    elif file_set_state == "unknown":
        validity_codes.append("file-set-unknown")
    if structure_state == "changed":
        validity_codes.append("line-mix-changed")
    elif structure_state == "unknown":
        validity_codes.append("line-mix-unknown")
    if file_set_state != "matched":
        validity_level = "blocked"
    elif structure_state != "matched":
        validity_level = "qualified"
    else:
        validity_level = "direct"

    metrics = []
    for label, path in METRIC_CATALOG:
        before_value = _get_path(before, path)
        after_value = _get_path(after, path)
        metrics.append({
            "label": label,
            "before": before_value,
            "after": after_value,
            "delta": _delta(before_value, after_value),
        })

    before_categories = before.get("counts", {}).get("byCategory", {}) or {}
    after_categories = after.get("counts", {}).get("byCategory", {}) or {}
    categories = []
    for category in sorted(set(before_categories) | set(after_categories)):
        before_count = int(before_categories.get(category, 0))
        after_count = int(after_categories.get(category, 0))
        categories.append({
            "category": category,
            "label": CATEGORY_LABELS.get(category, category),
            "before": before_count,
            "after": after_count,
            "delta": after_count - before_count,
        })

    before_levels = before.get("counts", {}).get("byLevel", {}) or {}
    after_levels = after.get("counts", {}).get("byLevel", {}) or {}
    levels = []
    for level in ("focus", "review", "info"):
        before_count = int(before_levels.get(level, 0))
        after_count = int(after_levels.get(level, 0))
        levels.append({
            "level": level,
            "label": LEVEL_LABELS[level],
            "before": before_count,
            "after": after_count,
            "delta": after_count - before_count,
        })

    before_total = int(before.get("counts", {}).get("total", 0))
    after_total = int(after.get("counts", {}).get("total", 0))
    return {
        "scope": scope_comparison,
        "structure": {
            "status": structure_state,
            "lineMix": structure_rows,
        },
        "validity": {
            "level": validity_level,
            "codes": validity_codes,
            "fileSet": file_set_state,
            "structure": structure_state,
        },
        "sharedScope": _shared_scope_summary(
            before, after, shared_files, file_set_known
        ),
        "metrics": metrics,
        "byCategory": categories,
        "byLevel": levels,
        "total": {
            "before": before_total,
            "after": after_total,
            "delta": after_total - before_total,
        },
    }


def _format_number(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        text = f"{value:.3f}".rstrip("0").rstrip(".")
        return text or "0"
    return str(value)


def _arrow(delta: Optional[float]) -> str:
    if delta is None:
        return "→"
    if delta > 0.0005:
        return f"↑ {_format_number(delta)}"
    if delta < -0.0005:
        return f"↓ {_format_number(abs(delta))}"
    return "→"


def _cell(value: Any, limit: int = 120) -> str:
    text = re.sub(r"\s+", " ", str(value)).replace("|", "\\|")
    if len(text) > limit:
        text = text[: max(0, limit - 1)] + "…"
    return text


def render_markdown(report: dict[str, Any], max_findings: int = 40) -> str:
    scope = report.get("scope", {})
    metrics = report.get("metrics", {})
    sentence = metrics.get("sentence", {})
    paragraph = metrics.get("paragraph", {})
    punctuation = metrics.get("punctuationPer1k", {})
    connectors = metrics.get("connectors", {})
    counts = report.get("counts", {})
    findings = report.get("findings", [])
    line_mix = scope.get("lineMix", {})
    source_lines = [
        "# 文风体检报告",
        "",
        f"**范围**：{scope.get('fileCount', 0)} 个文件 / {scope.get('cjkChars', 0)} 个正文汉字 / "
        f"{scope.get('proseParagraphs', 0)} 段 / {scope.get('proseSentences', 0)} 句",
    ]
    if isinstance(line_mix, dict) and line_mix.get("total", 0):
        structure_lines = max(
            0,
            int(line_mix.get("total", 0))
            - int(line_mix.get("prose", 0))
            - int(line_mix.get("frontmatter", 0)),
        )
        source_lines.append(
            f"**源行构成**：正文 {line_mix.get('prose', 0)} 行"
            f"（{round(float(line_mix.get('proseShare', 0.0)) * 100, 1)}%），"
            f"结构 {structure_lines} 行，frontmatter {line_mix.get('frontmatter', 0)} 行"
        )

    lines = [
        *source_lines,
        "",
        "**边界**：以下结果是可解释的写作信号，不代表作者身份或 AI 生成概率；"
        "命中项需要结合语境复核，不是改稿命令。",
        "",
    ]
    if scope.get("shortText"):
        lines.extend([
            "> 文本较短，已跳过句长波动、标点密度等统计类提示；短句式和词面信号仍会列出。",
            "",
        ])

    lines.extend([
        "## 文本画像",
        "",
        "| 指标 | 数值 |",
        "| --- | --- |",
        f"| 平均句长 | {_format_number(sentence.get('meanLength'))} 汉字 |",
        f"| 句长波动 CV | {_format_number(sentence.get('lengthCv'))} |",
        f"| 长句占比（>{DEFAULT_LIMITS['longSentenceCjk']} 汉字） | "
        f"{_format_number(round(sentence.get('longShare', 0.0) * 100, 1))}% |",
        f"| 平均段长 / 最长段 | {_format_number(paragraph.get('meanCjk'))} / "
        f"{_format_number(paragraph.get('maxCjk'))} 汉字 |",
        f"| 段首连接词 / 最长连段 | {connectors.get('paragraphOpens', 0)} 段 / "
        f"{connectors.get('longestChain', 0)} 段 |",
        f"| 破折号 / 分号 / 顿号 / 感叹号（每千字） | "
        f"{_format_number(punctuation.get('emDash'))} / {_format_number(punctuation.get('semicolon'))} / "
        f"{_format_number(punctuation.get('enumComma'))} / {_format_number(punctuation.get('exclamation'))} |",
        "",
        "## 优先复核清单",
        "",
    ])

    if not findings:
        lines.extend(["未发现需要优先复核的脚本信号。", ""])
    else:
        displayed = findings[:max_findings]
        lines.extend([
            "| 级别 | 信号 | 位置 | 摘录 / 原句 | 复核提示 |",
            "| --- | --- | --- | --- | --- |",
        ])
        for finding in displayed:
            excerpt = finding.get("excerpt", "")
            sentence_text = finding.get("sentence", "")
            preview = f"「{excerpt}」"
            if sentence_text and sentence_text != excerpt:
                preview += f" / {sentence_text}"
            lines.append(
                f"| {LEVEL_LABELS.get(finding.get('level', ''), finding.get('level', ''))} "
                f"| {_cell(finding.get('label', ''))} "
                f"| {_cell(finding.get('file', ''))}:{finding.get('line', 1)} "
                f"| {_cell(preview, 110)} "
                f"| {_cell(finding.get('suggestion', ''), 120)} |"
            )
        total = int(counts.get("total", len(findings)))
        if total > len(displayed):
            lines.extend([
                "",
                f"> 仅展示前 {len(displayed)} 条，共 {total} 条；完整内容见 JSON 输出。",
            ])
        lines.append("")

    excluded = scope.get("excluded", {})
    lines.extend([
        "## 默认保留区",
        "",
        f"- 本次未纳入正文句法统计：标题 {excluded.get('heading', 0)} 行、"
        f"列表 {excluded.get('list', 0)} 行、引用 {excluded.get('quote', 0)} 行、"
        f"表格 {excluded.get('table', 0)} 行、代码围栏 {excluded.get('code', 0)} 行。",
        "- 标题、列表、表格、引用、代码块、链接定义和图片行保持原样；"
        "比喻、设问、刻意排比、直接引语、术语、专名、命令与合规原文默认不改。",
        "",
        "## 方法边界",
        "",
        "- 信号来自可解释的启发式匹配与统计，不是作者身份或 AI 生成概率判断。",
        "- 默认阈值只用于排序和提醒；请结合文体逐条复核，不追求把指标清零。",
        "",
    ])

    comparison = report.get("comparison")
    if isinstance(comparison, dict):
        compared_scope = comparison.get("scope", {})
        lines.extend([
            "## 前后对比",
            "",
        ])
        validity = comparison.get("validity", {})
        if isinstance(validity, dict) and validity.get("level"):
            validity_labels = {
                "direct": "直接可比：文件集合与结构行数一致",
                "qualified": "限定可比：需先核对结构或基线范围",
                "blocked": "不可归因：文件集合变化或无法确认",
            }
            lines.extend([
                f"**可比性**：{validity_labels.get(validity['level'], validity['level'])}",
                *(
                    [f"**检查码**：{', '.join(validity.get('codes', []))}"]
                    if validity.get("codes")
                    else []
                ),
                "",
            ])
        if compared_scope and not compared_scope.get("sameFiles", True):
            lines.extend([
                "> 两次扫描的文件范围不同；以下数值变化可能混入文件增减，不能直接归因于改稿。",
                "",
            ])
        elif compared_scope and compared_scope.get("fileSetKnown") is False:
            lines.extend([
                "> 无法确认两次扫描的文件集合完全一致；以下数值变化不能直接归因于改稿。",
                "",
            ])
        structure = comparison.get("structure", {})
        if isinstance(structure, dict) and structure.get("status") == "changed":
            lines.extend([
                "> 文件名集合一致，但标题、列表、表格、引用、代码等结构行数发生变化；"
                "正文指标变化可能混入结构迁移，先核对范围再解释。",
                "",
            ])
        elif isinstance(structure, dict) and structure.get("status") == "unknown":
            lines.extend([
                "> 基线缺少源行结构账本，无法确认结构行数是否一致；以下数值差只作线索。",
                "",
            ])
        else:
            lines.extend([
                "> 文件集合与结构行数一致；以下只描述脚本信号变化，不代表质量方向或作者身份。",
                "",
            ])

        added_files = compared_scope.get("addedFiles") or []
        removed_files = compared_scope.get("removedFiles") or []
        if added_files:
            lines.append(f"- 新增文件：{_cell(', '.join(added_files), 180)}")
        if removed_files:
            lines.append(f"- 移除文件：{_cell(', '.join(removed_files), 180)}")
        shared_scope = comparison.get("sharedScope", {})
        if (
            compared_scope
            and not compared_scope.get("sameFiles", True)
            and isinstance(shared_scope, dict)
            and shared_scope.get("available")
        ):
            shared_before = shared_scope.get("before", {})
            shared_after = shared_scope.get("after", {})
            lines.append(
                f"- 共享文件小计（{shared_scope.get('fileCount', 0)} 个）："
                f"正文汉字 {shared_before.get('cjkChars', 0)} → {shared_after.get('cjkChars', 0)}，"
                f"信号 {shared_before.get('signals', 0)} → {shared_after.get('signals', 0)}；"
                "该小计不替代同范围复测。"
            )
        if added_files or removed_files or (
            compared_scope
            and not compared_scope.get("sameFiles", True)
            and isinstance(shared_scope, dict)
            and shared_scope.get("available")
        ):
            lines.append("")

        before_scope_values = compared_scope.get("before", {})
        after_scope_values = compared_scope.get("after", {})
        if before_scope_values or after_scope_values:
            lines.extend([
                f"扫描范围：{before_scope_values.get('fileCount', 0)} 个文件 / "
                f"{before_scope_values.get('cjkChars', 0)} 个正文汉字 → "
                f"{after_scope_values.get('fileCount', 0)} 个文件 / "
                f"{after_scope_values.get('cjkChars', 0)} 个正文汉字",
                "",
            ])
        structure_rows = (
            structure.get("lineMix", [])
            if isinstance(structure, dict)
            else []
        )
        changed_structure_rows = [
            row for row in structure_rows if row.get("delta", 0) != 0
        ]
        if changed_structure_rows:
            lines.extend([
                "结构行变化：",
                "",
                "| 结构行 | 改前 | 改后 | 变化 |",
                "| --- | --- | --- | --- |",
            ])
            for row in changed_structure_rows:
                lines.append(
                    f"| {_cell(row.get('label', row.get('key', '')))} "
                    f"| {row.get('before', 0)} | {row.get('after', 0)} "
                    f"| {row.get('delta', 0):+d} |"
                )
            lines.append("")
        lines.extend([
            "| 指标 | 改前 | 改后 | 变化 |",
            "| --- | --- | --- | --- |",
        ])
        for metric in comparison.get("metrics", []):
            delta = metric.get("delta")
            lines.append(
                f"| {_cell(metric.get('label', ''))} "
                f"| {_format_number(metric.get('before'))} "
                f"| {_format_number(metric.get('after'))} "
                f"| {_arrow(delta)} |"
            )
        total = comparison.get("total", {})
        lines.extend([
            "",
            f"信号总数：{total.get('before', 0)} → {total.get('after', 0)} "
            f"（{total.get('delta', 0):+d}）",
            "",
            "| 信号类别 | 改前 | 改后 | 变化 |",
            "| --- | --- | --- | --- |",
        ])
        for item in comparison.get("byCategory", []):
            if item.get("delta", 0) != 0:
                lines.append(
                    f"| {_cell(item.get('label', item.get('category', '')))} "
                    f"| {item.get('before', 0)} | {item.get('after', 0)} "
                    f"| {item.get('delta', 0):+d} |"
                )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only prose tone check with deterministic metrics and review candidates."
    )
    parser.add_argument("target", help="Markdown/text file or directory to inspect")
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of Markdown")
    parser.add_argument("--out", help="Write output to this file instead of stdout")
    parser.add_argument(
        "--max-findings",
        type=int,
        default=40,
        help="Maximum findings rendered in Markdown (1-500)",
    )
    parser.add_argument(
        "--compare-json",
        help="Earlier tone-report JSON for before/after metric comparison",
    )
    args = parser.parse_args(argv)
    try:
        if not 1 <= args.max_findings <= 500:
            raise ValueError("--max-findings must be between 1 and 500")
        report = analyze_target(args.target)
        if args.compare_json:
            baseline = load_report(args.compare_json)
            report["comparison"] = compare_reports(baseline, report)
        if args.out:
            output_path = Path(args.out).resolve()
            target_path = Path(args.target).resolve()
            if target_path.is_dir() and output_path.is_relative_to(target_path):
                raise ValueError("--out must stay outside the inspected target")
            if target_path.is_file() and output_path == target_path:
                raise ValueError("--out must not overwrite the inspected target")
            if args.compare_json and output_path == Path(args.compare_json).resolve():
                raise ValueError("--out must not overwrite the comparison baseline")
        output = (
            json.dumps(report, ensure_ascii=False, indent=2)
            if args.json
            else render_markdown(report, args.max_findings)
        )
        payload = output if output.endswith("\n") else output + "\n"
        if args.out:
            Path(args.out).write_text(payload, encoding="utf-8")
        else:
            sys.stdout.write(payload)
        return 0
    except (OSError, ValueError) as exc:
        print(f"tone report error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
