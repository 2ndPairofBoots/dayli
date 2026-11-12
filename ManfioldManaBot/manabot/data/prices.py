"""Spot prices from public feeds (Yahoo Finance chart API, Coinbase for crypto)."""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx

log = logging.getLogger(__name__)

YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
COINBASE = "https://api.coinbase.com/v2/prices/{pair}/spot"
CRYPTO = {"BTC-USD": "BTC-USD", "ETH-USD": "ETH-USD"}


class PriceClient:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 15.0):
        self._client = httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "ManaBot/2.0 (research; read-only)"},
            follow_redirects=True,
        )
        self._cache: dict[str, tuple[float, float]] = {}  # symbol -> (ts, price)
        self.ttl = 60.0

    async def close(self) -> None:
        await self._client.aclose()

    async def spot(self, symbol: str) -> float | None:
        now = time.time()
        cached = self._cache.get(symbol)
        if cached and now - cached[0] < self.ttl:
            return cached[1]
        price = await self._fetch(symbol)
        if price is not None:
            self._cache[symbol] = (now, price)
        return price

    async def _fetch(self, symbol: str) -> float | None:
        if symbol in CRYPTO:
            try:
                response = await self._client.get(COINBASE.format(pair=symbol))
                response.raise_for_status()
                amount = float(response.json()["data"]["amount"])
                return amount if amount > 0 else None
            except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
                log.warning("coinbase price for %s failed: %s", symbol, exc)
        try:
            response = await self._client.get(YAHOO.format(symbol=symbol), params={"interval": "1d", "range": "5d"})
            response.raise_for_status()
            meta = response.json()["chart"]["result"][0]["meta"]
            price = meta.get("regularMarketPrice") or meta.get("chartPreviousClose")
            return float(price) if price is not None else None
        except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError) as exc:
            log.warning("yahoo price for %s failed: %s", symbol, exc)
            return None

    def health(self) -> dict[str, Any]:
        return {"cached": len(self._cache), "symbols": sorted(self._cache)}
