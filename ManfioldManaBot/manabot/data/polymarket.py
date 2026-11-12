"""Polymarket public Gamma API (no key required)."""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from .models import ExternalMarket

log = logging.getLogger(__name__)

SEARCH = "https://gamma-api.polymarket.com/public-search"
MARKETS = "https://gamma-api.polymarket.com/markets"


def _parse_yes_prob(market: dict[str, Any]) -> float | None:
    prices = market.get("outcomePrices")
    outcomes = market.get("outcomes")
    if isinstance(prices, str):
        try:
            prices = json.loads(prices)
        except json.JSONDecodeError:
            return None
    if isinstance(outcomes, str):
        try:
            outcomes = json.loads(outcomes)
        except json.JSONDecodeError:
            outcomes = ["Yes", "No"]
    if not isinstance(prices, list) or not prices:
        return None
    try:
        nums = [float(p) for p in prices]
    except (TypeError, ValueError):
        return None
    if isinstance(outcomes, list) and outcomes:
        for i, name in enumerate(outcomes):
            if str(name).strip().lower() in ("yes", "y") and i < len(nums):
                return nums[i]
    return nums[0]


def _close_ts(market: dict[str, Any]) -> float | None:
    raw = market.get("endDate") or market.get("endDateIso")
    if not raw:
        return None
    try:
        text = str(raw).replace("Z", "+00:00")
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _to_external(market: dict[str, Any]) -> ExternalMarket | None:
    if market.get("closed") or market.get("archived"):
        return None
    question = (market.get("question") or "").strip()
    yes = _parse_yes_prob(market)
    if not question or yes is None or not (0.0 <= yes <= 1.0):
        return None
    slug = market.get("slug") or market.get("conditionId") or market.get("id") or ""
    return ExternalMarket(
        source="polymarket",
        external_id=str(market.get("conditionId") or market.get("id") or slug),
        question=question,
        yes_prob=yes,
        url=f"https://polymarket.com/event/{slug}" if slug else "https://polymarket.com",
        liquidity=_float(market.get("liquidityNum") or market.get("liquidity")),
        volume_24h=_float(market.get("volume24hr") or market.get("volume24hrClob")),
        close_time=_close_ts(market),
        details={"slug": slug, "active": bool(market.get("active"))},
    )


def _float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


class PolymarketClient:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 20.0):
        self._client = httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "ManaBot/2.0 (research; read-only)"},
            follow_redirects=True,
        )
        self._search_cache: dict[str, tuple[float, list[ExternalMarket]]] = {}
        self.ttl = 300.0

    async def close(self) -> None:
        await self._client.aclose()

    async def search(self, query: str, *, limit: int = 12) -> list[ExternalMarket]:
        key = query.strip().lower()
        if not key:
            return []
        now = time.time()
        cached = self._search_cache.get(key)
        if cached and now - cached[0] < self.ttl:
            return cached[1]
        try:
            response = await self._client.get(SEARCH, params={"q": query, "limit_per_type": limit})
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("polymarket search failed for %r: %s", query, exc)
            return []
        found: list[ExternalMarket] = []
        seen: set[str] = set()
        for event in payload.get("events") or []:
            for market in event.get("markets") or []:
                ext = _to_external(market)
                if ext and ext.external_id not in seen:
                    seen.add(ext.external_id)
                    found.append(ext)
        # Some responses also list markets at the top level.
        for market in payload.get("markets") or []:
            ext = _to_external(market)
            if ext and ext.external_id not in seen:
                seen.add(ext.external_id)
                found.append(ext)
        self._search_cache[key] = (now, found)
        return found

    async def top_markets(self, *, limit: int = 50) -> list[ExternalMarket]:
        try:
            response = await self._client.get(
                MARKETS,
                params={"closed": "false", "active": "true", "limit": limit, "order": "volume24hr", "ascending": "false"},
            )
            response.raise_for_status()
            rows = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("polymarket top markets failed: %s", exc)
            return []
        out: list[ExternalMarket] = []
        for market in rows if isinstance(rows, list) else []:
            ext = _to_external(market)
            if ext:
                out.append(ext)
        return out
