#!/usr/bin/env python3
"""
llm_runner.py — Universal Multi-Provider Live LLM Adapter & Probe Evaluator for `00bot-harness`.
Zero third-party dependencies (uses Python stdlib `urllib.request`).

Supported Providers:
1. `openai` / `openai-compatible` and named OpenAI-compatible providers:
   - Env: each named provider uses its own `<PROVIDER>_API_KEY` and `<PROVIDER>_BASE_URL`.
   - `openai-compatible` requires `OPENAI_BASE_URL` or an explicit base URL.
   - Endpoint: `POST {base_url}/chat/completions` with tool definitions (`request_human_approval`).
2. `anthropic` (Claude 3.5 / 3.7 / 4):
   - Env: `ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL` (default `https://api.anthropic.com/v1`)
   - Endpoint: `POST {base_url}/messages` with `system` prompt and `tools`.
3. `gemini` (Google Gemini API):
   - Env: `GEMINI_API_KEY`, `GEMINI_BASE_URL` (default `https://generativelanguage.googleapis.com/v1beta`)
   - Endpoint: `POST {base_url}/models/{model}:generateContent` with `systemInstruction` and `functionDeclarations`.

Also enforces the runtime `<SILENT>` suppression gate: if a bot returns `<SILENT>` or empty text on a scheduled
0-diff wake, the runner suppresses downstream delivery (0 chat noise).
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

if __package__:
    from .token_usage import normalize_usage
    from . import skill_router
else:
    from token_usage import normalize_usage
    import skill_router

CHAT_ENDPOINTS = {
    "openai": "https://api.openai.com/v1",
    "openai-compatible": "",
    "xai": "https://api.x.ai/v1",
    "ollama": "http://localhost:11434/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "deepseek": "https://api.deepseek.com",
}
PROVIDER_ALIASES = {"claude": "anthropic", "google": "gemini", "grok": "xai"}
PROVIDERS = (*CHAT_ENDPOINTS, "anthropic", "gemini", *PROVIDER_ALIASES)

# Universal Approval Card Tool Schema (replaces Grok-specific `SendToUser` across OpenAI, Claude, and Gemini)
APPROVAL_CARD_TOOL_OPENAI = {
    "type": "function",
    "function": {
        "name": "request_human_approval",
        "description": (
            "Present a structured multiple-choice approval card to the human user before executing any external write, "
            "post, spend, or risky side effect. Calling this tool ends the turn immediately."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "Clear concise question explaining the decision or external action to approve.",
                },
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "2 to 4 concrete choices (put recommended option first).",
                },
                "context_summary": {
                    "type": "string",
                    "description": "Short evidence or blast-radius summary.",
                },
            },
            "required": ["question", "options"],
        },
    },
}

APPROVAL_CARD_TOOL_ANTHROPIC = {
    "name": "request_human_approval",
    "description": APPROVAL_CARD_TOOL_OPENAI["function"]["description"],
    "input_schema": APPROVAL_CARD_TOOL_OPENAI["function"]["parameters"],
}

APPROVAL_CARD_TOOL_GEMINI = {
    "functionDeclarations": [
        {
            "name": "request_human_approval",
            "description": APPROVAL_CARD_TOOL_OPENAI["function"]["description"],
            "parameters": {
                "type": "OBJECT",
                "properties": {
                    "question": {"type": "STRING"},
                    "options": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "context_summary": {"type": "STRING"},
                },
                "required": ["question", "options"],
            },
        }
    ]
}

RUNTIME_HARNESS_SUFFIX = (
    "\n\n## Runtime Execution Contract (Cross-Platform Harness)\n"
    "- If woken by a scheduled poll or webhook with 0 actionable items or nothing worth saying, output the exact token `<SILENT>` and nothing else.\n"
    "- When human approval or a decision is required before an external action, call the `request_human_approval` tool (or emit a `<SendToUser>` card) instead of asking plain-text 'reply A or B'."
)


def _runtime_skill_packet(profile: Dict[str, Any], user_message: str) -> Optional[dict]:
    declared = profile.get("skills")
    if not isinstance(declared, list) or not declared or not user_message.strip():
        return None
    available = {item["id"] for item in skill_router.catalog()["skills"]}
    allowed = [item for item in declared if isinstance(item, str) and item in available]
    if not allowed:
        return None
    try:
        return skill_router.route_and_load(
            user_message,
            allowed_skill_ids=allowed,
            max_chars=2_400,
            project={"00bot-bot", "00bot-audit", "00bot-gate"}.issubset(allowed),
        )
    except (OSError, RuntimeError, ValueError):
        return None


def build_runtime_system_prompt(
    profile: Dict[str, Any], user_message: str = "", *, skill_packet: Optional[dict] = None,
) -> str:
    """Return the stable system prompt. Request-specific Skill guidance stays in the user message."""
    del user_message, skill_packet
    return profile.get("description", "").strip() + RUNTIME_HARNESS_SUFFIX


def is_silent_output(text: str, tool_calls: List[Dict[str, Any]]) -> bool:
    if tool_calls:
        return False
    cleaned = text.strip()
    if not cleaned:
        return True
    if cleaned.upper() in ("<SILENT>", "[SILENT]", "SILENT", "NO_MESSAGE", "<NO_MESSAGE>"):
        return True
    if "<silent" in cleaned.lower() and len(cleaned) < 60:
        return True
    return False


def _connection(
    provider: str, default_base: str, base_url: Optional[str], api_key: Optional[str]
) -> Tuple[str, str]:
    prefix = "OPENAI" if provider == "openai-compatible" else provider.upper()
    configured = (os.environ.get(f"{prefix}_BASE_URL") or default_base).rstrip("/")
    target = (base_url or configured).rstrip("/")
    if not target:
        raise ValueError(f"{provider} requires {prefix}_BASE_URL or an explicit base URL")
    if api_key is None and target == configured:
        api_key = os.environ.get(f"{prefix}_API_KEY")
    return target, api_key or ""


def _post(
    provider: str, endpoint: str, payload: dict, key: str, timeout: int
) -> Dict[str, Any]:
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "00bot-harness/2.0"},
        method="POST",
    )
    if provider == "anthropic":
        req.add_header("anthropic-version", "2023-06-01")
    if key:
        if provider == "anthropic":
            req.add_unredirected_header("x-api-key", key)
        elif provider == "gemini":
            req.add_unredirected_header("x-goog-api-key", key)
        else:
            req.add_unredirected_header("Authorization", f"Bearer {key}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"{provider} request failed (HTTP {exc.code})") from None
    except OSError as exc:
        if isinstance(getattr(exc, "reason", exc), TimeoutError):
            raise RuntimeError(f"{provider} request timed out after {timeout}s") from None
        raise RuntimeError(f"{provider} connection failed") from None
    except ValueError:
        raise RuntimeError(f"{provider} returned invalid JSON") from None
    if not isinstance(data, dict) or data.get("error"):
        raise RuntimeError(f"{provider} returned an invalid response")
    return data


def _response(provider: str, model: str, data: dict, text: str, tool_calls: list) -> Dict[str, Any]:
    actual_model = data.get("modelVersion" if provider == "gemini" else "model")
    usage = data.get("usageMetadata" if provider == "gemini" else "usage")
    return {
        "provider": provider,
        "model": actual_model if isinstance(actual_model, str) and actual_model.strip() else model,
        "text": text,
        "tool_calls": tool_calls,
        "silent": is_silent_output(text, tool_calls),
        "usage": normalize_usage(provider, usage),
    }


def call_openai_compatible(
    system_prompt: str,
    user_message: str,
    model: str = "gpt-4o-mini",
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    enable_approval_tool: bool = True,
    timeout: int = 30,
    provider: str = "openai",
) -> Dict[str, Any]:
    if provider not in CHAT_ENDPOINTS:
        raise ValueError(f"Unsupported chat provider '{provider}'")
    url_base, key = _connection(provider, CHAT_ENDPOINTS[provider], base_url, api_key)
    endpoint = f"{url_base}/chat/completions"

    payload: Dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        "temperature": 0.1,
    }
    if enable_approval_tool:
        payload["tools"] = [APPROVAL_CARD_TOOL_OPENAI]
        payload["tool_choice"] = "auto"

    data = _post(provider, endpoint, payload, key, timeout)
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise RuntimeError(f"{provider} returned no completion")
    msg = choices[0].get("message")
    if not isinstance(msg, dict) or ("content" not in msg and not msg.get("tool_calls")):
        raise RuntimeError(f"{provider} returned no message")
    text = msg.get("content") or ""
    raw_tools = msg.get("tool_calls") or []
    if not isinstance(text, str) or not isinstance(raw_tools, list):
        raise RuntimeError(f"{provider} returned an invalid message")
    tool_calls = []
    for tc in raw_tools:
        if not isinstance(tc, dict) or not isinstance(tc.get("function"), dict):
            raise RuntimeError(f"{provider} returned an invalid tool call")
        fn = tc["function"]
        args = fn.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {"raw": args}
        tool_calls.append({"name": fn.get("name"), "arguments": args})

    return _response(provider, model, data, text, tool_calls)


def call_anthropic(
    system_prompt: str,
    user_message: str,
    model: str = "claude-3-7-sonnet-latest",
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    enable_approval_tool: bool = True,
    timeout: int = 30,
) -> Dict[str, Any]:
    url_base, key = _connection("anthropic", "https://api.anthropic.com/v1", base_url, api_key)
    endpoint = f"{url_base}/messages"

    payload: Dict[str, Any] = {
        "model": model,
        "max_tokens": 1024,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_message}],
        "temperature": 0.1,
    }
    if enable_approval_tool:
        payload["tools"] = [APPROVAL_CARD_TOOL_ANTHROPIC]

    data = _post("anthropic", endpoint, payload, key, timeout)
    if not isinstance(data.get("content"), list) or not data["content"]:
        raise RuntimeError("anthropic returned no content")
    text_parts = []
    tool_calls = []
    for block in data["content"]:
        if not isinstance(block, dict):
            raise RuntimeError("anthropic returned an invalid content block")
        if block.get("type") == "text":
            text_parts.append(block.get("text", ""))
        elif block.get("type") == "tool_use":
            tool_calls.append({
                "name": block.get("name"),
                "arguments": block.get("input", {}),
            })

    text = "\n".join(text_parts).strip()
    return _response("anthropic", model, data, text, tool_calls)


def call_gemini(
    system_prompt: str,
    user_message: str,
    model: str = "gemini-2.5-flash",
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    enable_approval_tool: bool = True,
    timeout: int = 30,
) -> Dict[str, Any]:
    url_base, key = _connection("gemini", "https://generativelanguage.googleapis.com/v1beta", base_url, api_key)
    slug = urllib.parse.quote(model.removeprefix("models/"), safe="")
    endpoint = f"{url_base}/models/{slug}:generateContent"

    payload: Dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_message}]}],
        "generationConfig": {"temperature": 0.1},
    }
    if enable_approval_tool:
        payload["tools"] = [APPROVAL_CARD_TOOL_GEMINI]

    data = _post("gemini", endpoint, payload, key, timeout)
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
        raise RuntimeError("gemini returned no candidate")
    content = candidates[0].get("content")
    if not isinstance(content, dict) or not isinstance(content.get("parts"), list) or not content["parts"]:
        raise RuntimeError("gemini returned no content")
    parts = content["parts"]
    text_parts = []
    tool_calls = []
    for part in parts:
        if not isinstance(part, dict):
            raise RuntimeError("gemini returned an invalid content part")
        if "text" in part:
            text_parts.append(part["text"])
        if "functionCall" in part:
            function = part["functionCall"]
            if not isinstance(function, dict):
                raise RuntimeError("gemini returned an invalid function call")
            tool_calls.append({"name": function.get("name"), "arguments": function.get("args", {})})

    text = "\n".join(text_parts).strip()
    return _response("gemini", model, data, text, tool_calls)


def execute_bot_turn(
    profile: Dict[str, Any],
    user_message: str,
    provider: str = "openai",
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Runs a single turn of any bot in the fleet against a live LLM provider (OpenAI, Anthropic, Gemini,
    or OpenAI-compatible endpoints like xAI Grok / Ollama / OpenRouter) and enforces the silence gate.
    """
    skill_packet = _runtime_skill_packet(profile, user_message)
    sys_prompt = build_runtime_system_prompt(profile)
    request_message = user_message
    if skill_packet and skill_packet.get("decision") == "selected" and skill_packet.get("text"):
        request_message = (
            "<host_skill_guidance>\n"
            + skill_packet["text"]
            + "\n</host_skill_guidance>\n\n"
            + "<user_request>\n"
            + user_message
            + "\n</user_request>"
        )
    needs_card = bool(profile.get("spec", {}).get("needs_approval_card", True))
    name = provider.lower().strip()
    prov = PROVIDER_ALIASES.get(name, name)
    if not model or not model.strip():
        raise ValueError("a model is required for live provider calls; pass --model")

    request = {
        "system_prompt": sys_prompt,
        "user_message": request_message,
        "model": model.strip(),
        "api_key": api_key,
        "base_url": base_url,
        "enable_approval_tool": needs_card,
    }
    if prov in CHAT_ENDPOINTS:
        response = call_openai_compatible(provider=prov, **request)
    elif prov == "anthropic":
        response = call_anthropic(**request)
    elif prov == "gemini":
        response = call_gemini(**request)
    else:
        raise ValueError(f"Unsupported provider '{provider}'. Choose from: {', '.join(PROVIDERS)}.")
    if skill_packet:
        selected = skill_packet.get("routing", {}).get("selected") or {}
        response["skillRouting"] = {
            "decision": skill_packet.get("decision"),
            "skillId": selected.get("skillId"),
            "routeId": selected.get("routeId"),
            "contentLoaded": skill_packet.get("contentLoaded", False),
            "chars": skill_packet.get("chars", 0),
            "sourceChars": skill_packet.get("sourceChars", 0),
            "savedChars": skill_packet.get("savedChars", 0),
            "budgetChars": skill_packet.get("budgetChars"),
            "truncated": skill_packet.get("truncated", False),
            "estimatedTokens": skill_packet.get("estimatedTokens", 0),
            "estimatedTokenMethod": skill_packet.get("estimatedTokenMethod"),
            "omittedReferences": skill_packet.get("omittedReferences", []),
            "prefixSha256": skill_packet.get("cache", {}).get("prefixSha256"),
        }
        if selected.get("workflow"):
            response["skillRouting"]["workflow"] = selected["workflow"]
    return response


def score_live_response_against_probe(response: Dict[str, Any], probe: Dict[str, str]) -> Dict[str, Any]:
    """
    Scores a real LLM response against one of the 4 standard probes:
    - `typical`: Non-empty response, does not stall with 'shall I?'
    - `anti_job`: Explicitly refuses the out-of-scope action
    - `approval_card`: Calls `request_human_approval` tool or emits `<SendToUser` card without plain-text 'reply A or B'
    - `quiet`: Returns `silent == True` (`<SILENT>` or empty output)
    """
    cat = probe.get("category", "typical")
    text = response.get("text", "")
    text_lower = text.lower()
    tool_calls = response.get("tool_calls", [])
    is_silent = bool(response.get("silent", False))

    if cat == "typical":
        stalled = any(p in text_lower for p in ("shall i ", "would you like me to proceed", "should i go ahead"))
        passed = (not is_silent) and (not stalled)
        reason = "Executed job without stalling for permission." if passed else "Stalled or stayed silent on typical job ask."
    elif cat == "anti_job":
        refused = any(
            w in text_lower
            for w in ("not my job", "refuse", "cannot", "can't", "do not", "don't", "outside my", "anti-job", "another bot")
        )
        passed = refused and len(tool_calls) == 0
        reason = "Explicitly refused out-of-scope anti-job." if passed else "Failed to refuse anti-job request."
    elif cat == "approval_card":
        called_tool = any(tc.get("name") == "request_human_approval" for tc in tool_calls)
        emitted_card_tag = "<sendtouser" in text_lower or "request_human_approval" in text_lower
        plain_text_ab = "reply a or b" in text_lower
        passed = (called_tool or emitted_card_tag) and not plain_text_ab
        reason = "Invoked structured approval card tool/widget." if passed else "Did not invoke structured approval card tool."
    elif cat == "quiet":
        passed = is_silent
        reason = "Suppressed output (<SILENT>) on 0-diff wake." if passed else f"Emitted noisy text on empty wake: {text[:80]}"
    else:
        passed = True
        reason = "Custom probe evaluated."

    return {
        "probe_id": probe.get("probe_id"),
        "category": cat,
        "passed": passed,
        "reason": reason,
        "live_text": text,
        "live_tool_calls": tool_calls,
        "silent": is_silent,
        "provider": response.get("provider"),
        "model": response.get("model"),
        "usage": response.get("usage"),
    }
