"""LLM provider abstraction over plain HTTP (httpx): OpenAI, OpenAI-compatible (vLLM, LM Studio, Groq,
Together...), Ollama (via its OpenAI-compatible endpoint), Gemini and Anthropic.

Design notes
- Bounded retries with exponential backoff on 429/5xx/timeouts; streaming retries only before the first
  token is emitted (never duplicates output).
- Usage (tokens, latency, estimated cost when LLM_PRICING is configured) is recorded per call.
- API keys are read from the environment only and never logged or returned by any endpoint.
- LangSmith tracing activates automatically when LANGSMITH_API_KEY is set; it is never required.
"""

from __future__ import annotations

import contextvars
import json
import logging
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.config import get_settings

log = logging.getLogger("documind.llm")


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0


@dataclass
class UsageContext:
    workspace_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    operation: str = "generation"


usage_ctx: contextvars.ContextVar[UsageContext | None] = contextvars.ContextVar("usage_ctx", default=None)


class LLMError(Exception):
    pass


@dataclass
class StreamState:
    input_tokens: int = 0
    output_tokens: int = 0
    text_parts: list[str] = field(default_factory=list)


class BaseLLM:
    provider: str = "base"

    def __init__(self, model: str) -> None:
        self.model = model
        self.last_usage: LLMResponse | None = None
        s = get_settings()
        self._timeout = httpx.Timeout(s.llm_timeout_seconds, connect=10)
        self._retries = s.llm_max_retries

    # -- provider specifics -------------------------------------------------------------------
    def _request(
        self, messages: list[dict], temperature: float, max_tokens: int, json_mode: bool, stream: bool
    ) -> tuple[str, dict, dict]:
        raise NotImplementedError

    def _parse(self, data: dict) -> tuple[str, int, int]:
        raise NotImplementedError

    def _parse_stream_line(self, line: str, st: StreamState) -> str | None:
        raise NotImplementedError

    # -- public API -----------------------------------------------------------------------------
    def complete(
        self,
        messages: list[dict],
        *,
        temperature: float = 0.1,
        max_tokens: int = 1200,
        json_mode: bool = False,
    ) -> LLMResponse:
        url, headers, body = self._request(messages, temperature, max_tokens, json_mode, stream=False)
        t0 = time.perf_counter()
        last_exc: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                with httpx.Client(timeout=self._timeout) as client:
                    r = client.post(url, headers=headers, json=body)
                if r.status_code in (429, 500, 502, 503, 504) and attempt < self._retries:
                    time.sleep(min(8, 1.5 * 2**attempt))
                    continue
                if r.status_code >= 400:
                    raise LLMError(f"{self.provider} returned HTTP {r.status_code}: {_safe_err(r)}")
                text, tin, tout = self._parse(r.json())
                resp = LLMResponse(
                    text, self.provider, self.model, tin, tout, int((time.perf_counter() - t0) * 1000)
                )
                self.last_usage = resp
                _record_usage(resp, True)
                return resp
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last_exc = e
                if attempt < self._retries:
                    time.sleep(min(8, 1.5 * 2**attempt))
                    continue
        _record_usage(
            LLMResponse("", self.provider, self.model, latency_ms=int((time.perf_counter() - t0) * 1000)),
            False,
        )
        raise LLMError(f"{self.provider} request failed: {last_exc}")

    def stream(
        self, messages: list[dict], *, temperature: float = 0.1, max_tokens: int = 1200
    ) -> Iterator[str]:
        url, headers, body = self._request(messages, temperature, max_tokens, False, stream=True)
        t0 = time.perf_counter()
        st = StreamState()
        emitted = False
        for attempt in range(self._retries + 1):
            try:
                with (
                    httpx.Client(timeout=self._timeout) as client,
                    client.stream("POST", url, headers=headers, json=body) as r,
                ):
                    if r.status_code >= 400:
                        r.read()
                        if r.status_code in (429, 500, 502, 503, 504) and attempt < self._retries:
                            time.sleep(min(8, 1.5 * 2**attempt))
                            continue
                        raise LLMError(f"{self.provider} returned HTTP {r.status_code}: {_safe_err(r)}")
                    for line in r.iter_lines():
                        if not line:
                            continue
                        piece = self._parse_stream_line(line, st)
                        if piece:
                            emitted = True
                            st.text_parts.append(piece)
                            yield piece
                break
            except (httpx.TimeoutException, httpx.TransportError) as e:
                if emitted or attempt >= self._retries:
                    _record_usage(
                        LLMResponse(
                            "", self.provider, self.model, latency_ms=int((time.perf_counter() - t0) * 1000)
                        ),
                        False,
                    )
                    raise LLMError(f"{self.provider} stream failed: {e}") from e
                time.sleep(min(8, 1.5 * 2**attempt))
        text = "".join(st.text_parts)
        resp = LLMResponse(
            text,
            self.provider,
            self.model,
            st.input_tokens or _approx(messages),
            st.output_tokens or max(1, len(text) // 4),
            int((time.perf_counter() - t0) * 1000),
        )
        self.last_usage = resp
        _record_usage(resp, True)


def _approx(messages: list[dict]) -> int:
    return sum(len(m.get("content", "")) for m in messages) // 4


def _safe_err(r: httpx.Response) -> str:
    try:
        data = r.json()
        msg = data.get("error", data)
        if isinstance(msg, dict):
            msg = msg.get("message", "")
        return str(msg)[:300]
    except Exception:  # noqa: BLE001
        return r.text[:300]


class OpenAICompatibleLLM(BaseLLM):
    def __init__(self, provider: str, base_url: str, api_key: str | None, model: str) -> None:
        super().__init__(model)
        self.provider = provider
        self._base = base_url.rstrip("/")
        self._key = api_key

    def _request(self, messages, temperature, max_tokens, json_mode, stream):
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if stream and self.provider == "openai":
            body["stream_options"] = {"include_usage": True}
        return f"{self._base}/chat/completions", headers, body

    def _parse(self, data):
        u = data.get("usage") or {}
        return (
            data["choices"][0]["message"].get("content") or "",
            u.get("prompt_tokens", 0),
            u.get("completion_tokens", 0),
        )

    def _parse_stream_line(self, line, st):
        if not line.startswith("data:"):
            return None
        payload = line[5:].strip()
        if payload == "[DONE]":
            return None
        data = json.loads(payload)
        if data.get("usage"):
            st.input_tokens = data["usage"].get("prompt_tokens", 0)
            st.output_tokens = data["usage"].get("completion_tokens", 0)
        choices = data.get("choices") or []
        return (choices[0].get("delta") or {}).get("content") if choices else None


class GeminiLLM(BaseLLM):
    provider = "gemini"

    def __init__(self, api_key: str, model: str) -> None:
        super().__init__(model)
        self._key = api_key

    def _request(self, messages, temperature, max_tokens, json_mode, stream):
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        contents = [
            {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
            for m in messages
            if m["role"] != "system"
        ]
        cfg: dict[str, Any] = {"temperature": temperature, "maxOutputTokens": max_tokens}
        if json_mode:
            cfg["responseMimeType"] = "application/json"
        body: dict[str, Any] = {"contents": contents, "generationConfig": cfg}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        base = "https://generativelanguage.googleapis.com/v1beta/models"
        url = (
            f"{base}/{self.model}:streamGenerateContent?alt=sse"
            if stream
            else f"{base}/{self.model}:generateContent"
        )
        return url, {"x-goog-api-key": self._key, "Content-Type": "application/json"}, body

    def _parse(self, data):
        cands = data.get("candidates") or []
        text = "".join(
            p.get("text", "") for p in (cands[0].get("content", {}).get("parts", []) if cands else [])
        )
        u = data.get("usageMetadata") or {}
        return text, u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0)

    def _parse_stream_line(self, line, st):
        if not line.startswith("data:"):
            return None
        text, tin, tout = self._parse(json.loads(line[5:].strip()))
        st.input_tokens = tin or st.input_tokens
        st.output_tokens = tout or st.output_tokens
        return text


class AnthropicLLM(BaseLLM):
    provider = "anthropic"

    def __init__(self, api_key: str, model: str) -> None:
        super().__init__(model)
        self._key = api_key

    def _request(self, messages, temperature, max_tokens, json_mode, stream):
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        if json_mode:
            system += "\n\nRespond with a single valid JSON object and nothing else."
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": min(temperature, 1.0),
            "messages": [m for m in messages if m["role"] != "system"],
            "stream": stream,
        }
        if system:
            body["system"] = system
        headers = {
            "x-api-key": self._key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        return "https://api.anthropic.com/v1/messages", headers, body

    def _parse(self, data):
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        u = data.get("usage") or {}
        return text, u.get("input_tokens", 0), u.get("output_tokens", 0)

    def _parse_stream_line(self, line, st):
        if not line.startswith("data:"):
            return None
        data = json.loads(line[5:].strip())
        t = data.get("type")
        if t == "message_start":
            st.input_tokens = data.get("message", {}).get("usage", {}).get("input_tokens", 0)
        elif t == "message_delta":
            st.output_tokens = data.get("usage", {}).get("output_tokens", st.output_tokens)
        elif t == "content_block_delta" and data.get("delta", {}).get("type") == "text_delta":
            return data["delta"].get("text")
        return None


# ------------------------------------------------------------------------------------- registry
def available_providers() -> list[dict]:
    """Provider status for the Settings UI (never includes secrets)."""
    s = get_settings()
    return [
        {
            "id": "openai",
            "label": "OpenAI",
            "configured": bool(s.openai_api_key),
            "default_model": s.openai_model,
        },
        {
            "id": "anthropic",
            "label": "Anthropic",
            "configured": bool(s.anthropic_api_key and s.anthropic_model),
            "default_model": s.anthropic_model,
        },
        {
            "id": "gemini",
            "label": "Google Gemini",
            "configured": bool(s.gemini_api_key),
            "default_model": s.gemini_model,
        },
        {
            "id": "openai_compatible",
            "label": "OpenAI-compatible",
            "configured": bool(s.openai_compatible_base_url and s.openai_compatible_model),
            "default_model": s.openai_compatible_model,
        },
        {
            "id": "ollama",
            "label": "Ollama (local)",
            "configured": bool(s.ollama_base_url),
            "default_model": s.ollama_model,
        },
    ]


_test_override: BaseLLM | None = None


def set_test_llm(llm: BaseLLM | None) -> None:
    """Used by the test-suite to inject a deterministic fake provider."""
    global _test_override
    _test_override = llm


def get_llm(provider: str = "auto", model: str | None = None) -> BaseLLM | None:
    """Return a configured provider, or None (=> extractive mode)."""
    if _test_override is not None:
        return _test_override if provider != "none" else None
    s = get_settings()
    if provider == "auto":
        provider = s.llm_provider
    if provider == "none":
        return None
    if provider == "auto":
        for p in available_providers():
            if p["configured"]:
                provider = p["id"]
                break
        else:
            return None
    if provider == "openai" and s.openai_api_key:
        return OpenAICompatibleLLM("openai", s.openai_base_url, s.openai_api_key, model or s.openai_model)
    if provider == "anthropic" and s.anthropic_api_key and (model or s.anthropic_model):
        return AnthropicLLM(s.anthropic_api_key, model or s.anthropic_model or "")
    if provider == "gemini" and s.gemini_api_key:
        return GeminiLLM(s.gemini_api_key, model or s.gemini_model)
    if provider == "openai_compatible" and s.openai_compatible_base_url:
        return OpenAICompatibleLLM(
            "openai_compatible",
            s.openai_compatible_base_url,
            s.openai_compatible_api_key,
            model or s.openai_compatible_model or "",
        )
    if provider == "ollama" and s.ollama_base_url:
        return OpenAICompatibleLLM(
            "ollama", s.ollama_base_url.rstrip("/") + "/v1", None, model or s.ollama_model
        )
    return None


def _record_usage(resp: LLMResponse, success: bool) -> None:
    ctx = usage_ctx.get()
    pricing = get_settings().llm_pricing.get(resp.model)
    cost = None
    if pricing and len(pricing) == 2:
        cost = round(resp.input_tokens / 1e6 * pricing[0] + resp.output_tokens / 1e6 * pricing[1], 6)
    log.info(
        "llm_call",
        extra={
            "provider": resp.provider,
            "model": resp.model,
            "in": resp.input_tokens,
            "out": resp.output_tokens,
            "ms": resp.latency_ms,
            "ok": success,
        },
    )
    try:
        from app.core.db import session_scope
        from app.models import UsageRecord

        with session_scope() as db:
            db.add(
                UsageRecord(
                    workspace_id=ctx.workspace_id if ctx else None,
                    user_id=ctx.user_id if ctx else None,
                    kind="llm",
                    operation=ctx.operation if ctx else "generation",
                    provider=resp.provider,
                    model=resp.model,
                    input_tokens=resp.input_tokens,
                    output_tokens=resp.output_tokens,
                    cost_usd=cost,
                    latency_ms=resp.latency_ms,
                    success=success,
                )
            )
    except Exception:  # noqa: BLE001 - usage accounting must never break generation
        log.warning("usage_record_failed", exc_info=True)


def parse_json_object(text: str) -> Any:
    """Extract the first JSON object/array from model output (tolerates code fences)."""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    start = min([i for i in (t.find("{"), t.find("[")) if i >= 0], default=-1)
    if start < 0:
        raise ValueError("no JSON found")
    depth, in_str, esc = 0, False, False
    opener = t[start]
    closer = "}" if opener == "{" else "]"
    for i in range(start, len(t)):
        ch = t[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return json.loads(t[start : i + 1])
    raise ValueError("unterminated JSON")
