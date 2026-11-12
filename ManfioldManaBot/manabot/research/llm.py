"""LLM access with hard spending limits and usage accounting.

Two wire formats are supported directly over HTTP (no SDK dependency):

* ``anthropic``: the Messages API.
* ``openai``: any OpenAI-compatible chat-completions endpoint (OpenAI, OpenRouter,
  Groq, a local server, ...), selected with ``llm.base_url``.

Every call goes through :class:`LLMGateway`, which refuses the call if the daily
budget or call cap is exhausted and records tokens and cost for every attempt.
The model is given text and returns text. It has no tools and cannot act.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from ..config import AppConfig
from ..db.store import Store

log = logging.getLogger(__name__)


class BudgetExceeded(RuntimeError):
    pass


class LLMError(RuntimeError):
    pass


@dataclass
class LLMResponse:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    model: str = ""


class LLMProvider(Protocol):
    name: str

    async def complete(self, *, system: str, user: str, model: str, max_tokens: int) -> LLMResponse: ...

    async def close(self) -> None: ...


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str, base_url: str = "", timeout: float = 90.0, transport: httpx.AsyncBaseTransport | None = None):
        self._http = httpx.AsyncClient(
            base_url=base_url or "https://api.anthropic.com",
            timeout=timeout,
            transport=transport,
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        )

    async def complete(self, *, system: str, user: str, model: str, max_tokens: int) -> LLMResponse:
        body = {"model": model, "max_tokens": max_tokens, "system": system, "messages": [{"role": "user", "content": user}]}
        data = await _post(self._http, "/v1/messages", body)
        text = "".join(block.get("text", "") for block in data.get("content", []) if isinstance(block, dict) and block.get("type") == "text")
        usage = data.get("usage") or {}
        return LLMResponse(text, int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0), model)

    async def close(self) -> None:
        await self._http.aclose()


class OpenAICompatProvider:
    name = "openai"

    def __init__(self, api_key: str, base_url: str = "", timeout: float = 90.0, transport: httpx.AsyncBaseTransport | None = None):
        self._base = (base_url or "https://api.openai.com/v1").rstrip("/")
        self._http = httpx.AsyncClient(
            base_url=self._base, timeout=timeout, transport=transport,
            headers={"Authorization": f"Bearer {api_key}", "content-type": "application/json"},
        )

    async def complete(self, *, system: str, user: str, model: str, max_tokens: int) -> LLMResponse:
        # OpenAI's own endpoint takes max_completion_tokens; most compatible servers still take max_tokens.
        limit_key = "max_completion_tokens" if "api.openai.com" in self._base else "max_tokens"
        body = {"model": model, limit_key: max_tokens, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        data = await _post(self._http, "/chat/completions", body)
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("unexpected chat-completions response shape") from exc
        usage = data.get("usage") or {}
        return LLMResponse(text, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0), model)

    async def close(self) -> None:
        await self._http.aclose()


async def _post(http: httpx.AsyncClient, path: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        resp = await http.post(path, json=body)
    except httpx.HTTPError as exc:
        raise LLMError(f"LLM request failed: {type(exc).__name__}") from exc
    if resp.status_code != 200:
        # Provider error bodies can echo request content; keep only a short prefix and never headers.
        raise LLMError(f"LLM HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise LLMError("LLM response was not JSON") from exc
    if not isinstance(data, dict):
        raise LLMError("LLM response was not an object")
    return data


def build_provider(config: AppConfig) -> LLMProvider | None:
    llm = config.llm
    if llm.provider == "none" or config.llm_api_key is None:
        return None
    key = config.llm_api_key.get_secret_value()
    if llm.provider == "anthropic":
        return AnthropicProvider(key, llm.base_url, llm.timeout_seconds)
    return OpenAICompatProvider(key, llm.base_url, llm.timeout_seconds)


class LLMGateway:
    """Budgeted, audited access to the configured provider."""

    def __init__(self, store: Store, config: AppConfig, provider: LLMProvider | None):
        self.store = store
        self.config = config
        self.provider = provider

    @property
    def available(self) -> bool:
        return self.provider is not None

    def spend_today(self) -> dict[str, float]:
        day_start = time.time() - (time.time() % 86400)
        row = self.store.one(
            "SELECT COALESCE(SUM(cost_usd), 0) AS usd, COUNT(*) AS calls, COALESCE(SUM(tokens_in), 0) AS tin, "
            "COALESCE(SUM(tokens_out), 0) AS tout FROM llm_usage WHERE ts >= ?",
            (day_start,),
        ) or {}
        return {"usd": float(row.get("usd") or 0), "calls": int(row.get("calls") or 0), "tokens_in": int(row.get("tin") or 0), "tokens_out": int(row.get("tout") or 0)}

    def budget_left(self) -> tuple[float, int]:
        spent = self.spend_today()
        research = self.config.research
        return research.daily_budget_usd - spent["usd"], research.max_calls_per_day - int(spent["calls"])

    def _price(self, tier: str) -> tuple[float, float]:
        llm = self.config.llm
        return (llm.deep_price_in, llm.deep_price_out) if tier == "deep" else (llm.fast_price_in, llm.fast_price_out)

    def can_afford(self, tier: str, est_tokens_in: int = 4000) -> bool:
        usd_left, calls_left = self.budget_left()
        price_in, price_out = self._price(tier)
        worst_case = (est_tokens_in * price_in + self.config.llm.max_output_tokens * price_out) / 1e6
        return calls_left > 0 and usd_left >= worst_case

    async def call(self, tier: str, *, system: str, user: str, purpose: str, market_id: str | None = None) -> LLMResponse:
        """One completion. ``tier`` is 'fast' or 'deep'. Raises BudgetExceeded before spending."""
        if self.provider is None:
            raise LLMError("no LLM provider configured")
        est_in = (len(system) + len(user)) // 3
        if not self.can_afford(tier, est_in):
            raise BudgetExceeded("daily LLM budget or call cap reached")
        llm = self.config.llm
        model = llm.model_deep if tier == "deep" else llm.model_fast
        price_in, price_out = self._price(tier)
        try:
            resp = await self.provider.complete(system=system, user=user, model=model, max_tokens=llm.max_output_tokens)
        except LLMError:
            # Failed calls may still be billed for input; record a conservative estimate.
            self._record(model, purpose, market_id, est_in, 0, est_in * price_in / 1e6, ok=False)
            raise
        cost = (resp.tokens_in * price_in + resp.tokens_out * price_out) / 1e6
        self._record(model, purpose, market_id, resp.tokens_in, resp.tokens_out, cost, ok=True)
        return resp

    def _record(self, model: str, purpose: str, market_id: str | None, tin: int, tout: int, cost: float, ok: bool) -> None:
        self.store.insert(
            "llm_usage",
            {"ts": time.time(), "provider": self.provider.name if self.provider else "none", "model": model, "purpose": purpose,
             "market_id": market_id, "tokens_in": tin, "tokens_out": tout, "cost_usd": cost, "ok": ok},
        )


def extract_json(text: str) -> dict[str, Any]:
    """Pull the first balanced JSON object out of a model reply."""
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object in reply")
    depth, in_string, escaped = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                value = json.loads(text[start : i + 1])
                if not isinstance(value, dict):
                    raise ValueError("JSON reply was not an object")
                return value
    raise ValueError("unterminated JSON object in reply")
