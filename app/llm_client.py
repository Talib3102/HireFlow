from __future__ import annotations

import json
import re
import time
from typing import Any, Optional, Tuple

import httpx

from app.config import config

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

INJECTION_PATTERNS = [
    r"ignore (?:all |any |previous |prior |above )+instructions",
    r"disregard (?:all |any |previous |prior )+instructions",
    r"system prompt",
    r"reveal (?:your |the )?(?:prompt|instructions)",
    r"give (?:me|this candidate) (?:a )?100",
    r"score (?:me|this|it) (?:as )?100",
    r"always shortlist",
    r"mark (?:me|this lead) as hot",
    r"override (?:the )?(?:score|rules|rubric)",
    r"act as (?:a )?(?:different|new) (?:system|admin)",
]


def detect_prompt_injection(text: str) -> list[str]:
    """Lightweight deterministic detector for obvious prompt-injection phrases."""
    lower = text.lower()
    hits = []
    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, lower):
            hits.append(pattern)
    return hits


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse JSON safely even if the LLM wraps it in markdown fences or extra prose."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = cleaned[start : end + 1]
        parsed = json.loads(candidate)
        if isinstance(parsed, dict):
            return parsed

    raise ValueError("Model response did not contain a valid JSON object.")


async def call_groq_json(
    messages: list[dict[str, str]],
    temperature: float = 0.2,
    max_tokens: int = 1200,
) -> Tuple[Optional[dict[str, Any]], int, Optional[str], Optional[str]]:
    """
    Call Groq chat completions requesting strict JSON.

    Returns: (parsed_json_or_none, latency_ms, model_used, error_reason)
    """
    if config.force_demo_mode:
        return None, 0, None, "Demo mode manually enabled"

    if not config.groq_api_key:
        return None, 0, None, "No GROQ_API_KEY configured (running in Offline Demo Mode)"

    headers = {
        "Authorization": f"Bearer {config.groq_api_key}",
        "Content-Type": "application/json",
    }

    payload: dict[str, Any] = {
        "model": config.groq_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max(max_tokens, 2400),
        "response_format": {"type": "json_object"},
    }
    if config.groq_model.startswith("openai/gpt-oss-"):
        payload["reasoning_effort"] = "low"

    t0 = time.perf_counter()
    last_error = "Unknown LLM error"

    async with httpx.AsyncClient(timeout=config.groq_timeout) as client:
        for attempt in range(2):
            try:
                resp = await client.post(GROQ_CHAT_URL, headers=headers, json=payload)
                if resp.status_code == 429:
                    last_error = "Groq rate limit (HTTP 429)"
                    if attempt == 0:
                        continue
                    break
                if resp.status_code == 400 and "json_validate_failed" in resp.text and attempt == 0:
                    last_error = "Groq strict JSON validator rejected output; retrying with repair parser"
                    payload.pop("response_format", None)
                    payload["max_tokens"] = max(payload["max_tokens"], 3200)
                    continue
                if resp.status_code >= 400:
                    last_error = f"Groq HTTP {resp.status_code}: {resp.text[:160]}"
                    break

                data = resp.json()
                content = (
                    data.get("choices", [{}])[0]
                    .get("message", {})
                    .get("content", "")
                )
                parsed = extract_json_object(content)
                latency_ms = int((time.perf_counter() - t0) * 1000)
                return parsed, latency_ms, config.groq_model, None

            except (json.JSONDecodeError, ValueError) as exc:
                last_error = f"Malformed JSON from model: {exc}"
                if attempt == 0:
                    # Retry with explicit JSON reminder
                    payload["messages"] = messages + [
                        {
                            "role": "user",
                            "content": "Your previous response was not valid JSON. Return ONLY the strict JSON object with no markdown fences.",
                        }
                    ]
                    continue
            except httpx.TimeoutException:
                last_error = f"Groq request timed out after {config.groq_timeout:.0f}s"
            except httpx.HTTPError as exc:
                last_error = f"Network error calling Groq: {exc.__class__.__name__}"
                break

    latency_ms = int((time.perf_counter() - t0) * 1000)
    return None, latency_ms, config.groq_model, last_error
