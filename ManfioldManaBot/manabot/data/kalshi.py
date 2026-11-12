"""Kalshi public trade API (no key required for market data)."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from .models import ExternalMarket

log = logging.getLogger(__name__)

BASE = "https://api.elections.kalshi.com/trade-api/v2"


def _parse_ts(raw: str | None) -> float | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _yes_prob(market: dict[str, Any]) -> float | None:
    for key in ("yes_bid_dollars", "last_price_dollars", "yes_ask_dollars", "previous_yes_bid_dollars"):
        raw = market.get(key)
        if raw in (None, "", "0.0000") and key != "last_price_dollars":
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if 0.0 <= value <= 1.0:
            return value
    # Fall back to mid of bid/ask when present.
    try:
        bid, ask = float(market.get("yes_bid_dollars") or 0), float(market.get("yes_ask_dollars") or 0)
        if bid or ask:
            return (bid + ask) / 2 if bid and ask else bid or ask
    except (TypeError, ValueError):
        pass
    return None


def _to_external(market: dict[str, Any], event_title: str = "") -> ExternalMarket | None:
    if (market.get("status") or "").lower() not in ("active", "open", ""):
        # Kalshi uses "active" for open markets.
        if market.get("result"):
            return None
    title = (market.get("title") or market.get("subtitle") or event_title or "").strip()
    yes = _yes_prob(market)
    ticker = str(market.get("ticker") or "")
    if not title or yes is None or not ticker:
        return None
    oi = market.get("open_interest_fp") or market.get("open_interest")
    try:
        liquidity = float(oi) if oi is not None else None
    except (TypeError, ValueError):
        liquidity = None
    return ExternalMarket(
        source="kalshi",
        external_id=ticker,
        question=title,
        yes_prob=yes,
        url=f"https://kalshi.com/markets/{ticker.lower()}",
        liquidity=liquidity,
        volume_24h=None,
        close_time=_parse_ts(market.get("close_time") or market.get("expiration_time")),
        details={"event_ticker": market.get("event_ticker"), "rules": (market.get("rules_primary") or "")[:300]},
    )


class KalshiClient:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 20.0):
        self._client = httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "ManaBot/2.0 (research; read-only)", "Accept": "application/json"},
            follow_redirects=True,
        )
        self._catalog: list[ExternalMarket] = []
        self._catalog_ts = 0.0
        self.ttl = 600.0

    async def close(self) -> None:
        await self._client.aclose()

    async def catalog(self, *, pages: int = 8, page_size: int = 100) -> list[ExternalMarket]:
        now = time.time()
        if self._catalog and now - self._catalog_ts < self.ttl:
            return self._catalog
        found: list[ExternalMarket] = []
        seen: set[str] = set()
        cursor: str | None = None
        for _ in range(pages):
            params: dict[str, Any] = {"limit": page_size, "status": "open", "with_nested_markets": "true"}
            if cursor:
                params["cursor"] = cursor
            try:
                response = await self._client.get(f"{BASE}/events", params=params)
                response.raise_for_status()
                payload = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                log.warning("kalshi events fetch failed: %s", exc)
                break
            for event in payload.get("events") or []:
                event_title = event.get("title") or event.get("event_ticker") or ""
                for market in event.get("markets") or []:
                    ext = _to_external(market, event_title=str(event_title))
                    if ext and ext.external_id not in seen:
                        seen.add(ext.external_id)
                        found.append(ext)
            cursor = payload.get("cursor") or None
            if not cursor:
                break
        self._catalog, self._catalog_ts = found, now
        return found

    async def search(self, query: str, *, limit: int = 40) -> list[ExternalMarket]:
        """Kalshi has no text search; filter the open-events catalog by token overlap."""
        from ..discovery.categorize import content_tokens

        tokens = content_tokens(query)
        if not tokens:
            return []
        catalog = await self.catalog()
        scored: list[tuple[int, ExternalMarket]] = []
        for market in catalog:
            shared = len(tokens & content_tokens(market.question))
            if shared:
                scored.append((shared, market))
        scored.sort(key=lambda x: -x[0])
        return [m for _, m in scored[:limit]]
