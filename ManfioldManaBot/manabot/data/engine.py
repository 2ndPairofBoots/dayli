"""Build data-driven probability signals for Manifold markets.

Sources, in preference order for a given market:

1. Polymarket / Kalshi markets with a strong question match (real-money odds).
2. Sportsbook consensus odds (when ODDS_API_KEY is set and the market looks like sports).
3. Spot-price thresholds for crypto / index / commodity questions, when no venue match exists.

A weak or ambiguous match is discarded: no signal is better than a wrong one.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any

import httpx

from ..config import AppConfig
from ..db.store import Store, loads
from ..discovery.categorize import content_tokens
from .kalshi import KalshiClient
from .match import best_match, days_until, parse_threshold, threshold_probability
from .models import DataSignal, ExternalMarket
from .polymarket import PolymarketClient
from .prices import PriceClient
from .sports import SportsbookClient

log = logging.getLogger(__name__)

# Pull distinctive search terms from a Manifold question for Polymarket.
_SEARCH_CLEAN = re.compile(r"[^\w\s&.'-]+")


class DataSignalEngine:
    def __init__(
        self,
        store: Store,
        config: AppConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        polymarket: PolymarketClient | None = None,
        kalshi: KalshiClient | None = None,
        prices: PriceClient | None = None,
        sports: SportsbookClient | None = None,
    ):
        self.store = store
        self.config = config
        key = config.odds_api_key.get_secret_value() if config.odds_api_key else None
        self.polymarket = polymarket or PolymarketClient(transport=transport)
        self.kalshi = kalshi or KalshiClient(transport=transport)
        self.prices = prices or PriceClient(transport=transport)
        self.sports = sports or SportsbookClient(key, transport=transport)

    @property
    def enabled(self) -> bool:
        return bool(self.config.data.enabled)

    async def close(self) -> None:
        await self.polymarket.close()
        await self.kalshi.close()
        await self.prices.close()
        await self.sports.close()

    def latest(self, market_id: str) -> dict[str, Any] | None:
        row = self.store.one("SELECT * FROM data_signals WHERE market_id = ? ORDER BY as_of DESC, id DESC LIMIT 1", (market_id,))
        if row:
            row["details"] = loads(row.get("details"), {}) or {}
        return row

    def is_current(self, row: dict[str, Any] | None, *, now: float | None = None) -> bool:
        if not row:
            return False
        now = now or time.time()
        ttl = self.config.data.signal_ttl_seconds
        return (now - float(row.get("as_of") or 0)) <= ttl

    async def signal_for(self, market: dict[str, Any], *, persist: bool = True) -> DataSignal | None:
        if not self.enabled:
            return None
        question = market.get("question") or ""
        market_id = market["id"]
        now = time.time()
        cached = self.latest(market_id)
        if self.is_current(cached, now=now):
            return self._from_row(cached)

        candidates: list[ExternalMarket] = []
        # --- cross-venue search
        for query in self._search_queries(question):
            candidates.extend(await self.polymarket.search(query))
        if self.config.data.use_kalshi:
            candidates.extend(await self.kalshi.search(question))

        match = best_match(question, candidates, min_score=self.config.data.min_match_score)
        if match:
            ext, score = match
            # Prefer the more liquid of near-tied matches later; for now take best score.
            signal = DataSignal(
                market_id=market_id, source=ext.source, kind="cross_market", yes_prob=ext.yes_prob,
                match_score=score, external_id=ext.external_id, external_question=ext.question,
                url=ext.url, liquidity=ext.liquidity, volume_24h=ext.volume_24h, as_of=now,
                details={"close_time": ext.close_time, **(ext.details or {})},
            )
            return self._persist(signal) if persist else signal

        # --- sportsbook
        if self.config.data.use_sportsbook and (market.get("category") == "sports" or self.sports.sports_for_question(question)):
            sports_markets = await self.sports.markets_for_question(question)
            picked = self.sports.match_manifold(question, sports_markets)
            if picked:
                score = min(0.9, 0.5 + 0.1 * len(content_tokens(question) & content_tokens(picked.question)))
                signal = DataSignal(
                    market_id=market_id, source="sportsbook", kind="sports", yes_prob=picked.yes_prob,
                    match_score=score, external_id=picked.external_id, external_question=picked.question,
                    url=picked.url, as_of=now, details=picked.details or {},
                )
                return self._persist(signal) if persist else signal

        # --- spot-price threshold (only when no venue match)
        if self.config.data.use_asset_prices:
            spec = parse_threshold(question)
            if spec:
                spot = await self.prices.spot(spec.symbol)
                if spot is not None:
                    days = days_until(market.get("close_time"), now)
                    yes, note = threshold_probability(spec, spot, days_left=days)
                    # Confidence is high only when the event has already happened.
                    score = 0.85 if yes >= 0.95 or yes <= 0.05 else 0.45
                    signal = DataSignal(
                        market_id=market_id, source="asset_price", kind="threshold", yes_prob=yes,
                        match_score=score, external_id=spec.symbol, external_question=note,
                        url="", as_of=now,
                        details={"symbol": spec.symbol, "spot": spot, "level": spec.level, "direction": spec.direction, "anytime": spec.anytime, "note": note},
                    )
                    # Only keep weak threshold estimates if they are near-certain; otherwise leave unmatched.
                    if score >= 0.8 or abs(yes - 0.5) >= 0.35:
                        return self._persist(signal) if persist else signal
        return None

    async def signals_for_many(self, markets: list[dict[str, Any]], *, limit: int | None = None) -> dict[str, DataSignal]:
        out: dict[str, DataSignal] = {}
        cap = limit if limit is not None else self.config.data.max_lookups_per_cycle
        for market in markets[:cap]:
            try:
                signal = await self.signal_for(market)
            except Exception as exc:  # one bad market must not abort the cycle
                log.exception("data signal failed for %s", market.get("id"))
                self.store.event("warning", "data", f"signal failed: {type(exc).__name__}: {exc}", market_id=market.get("id"))
                continue
            if signal:
                out[market["id"]] = signal
        return out

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "polymarket": True,
            "kalshi": self.config.data.use_kalshi,
            "asset_prices": self.config.data.use_asset_prices,
            "sportsbook": self.sports.available and self.config.data.use_sportsbook,
            "odds_api_remaining": self.sports.remaining_requests,
            "min_match_score": self.config.data.min_match_score,
        }

    # ---- helpers -----------------------------------------------------------
    def _search_queries(self, question: str) -> list[str]:
        cleaned = _SEARCH_CLEAN.sub(" ", question)
        tokens = [t for t in content_tokens(cleaned) if len(t) >= 3]
        if not tokens:
            return [question[:80]]
        # Prefer proper-looking tokens (capitalised words from the original question).
        caps = re.findall(r"\b([A-Z][a-zA-Z0-9&.-]{2,})\b", question or "")
        queries: list[str] = []
        if caps:
            queries.append(" ".join(caps[:5]))
        queries.append(" ".join(list(tokens)[:6]))
        # Deduplicate while preserving order.
        seen: set[str] = set()
        out: list[str] = []
        for q in queries:
            key = q.lower()
            if key not in seen and q.strip():
                seen.add(key)
                out.append(q)
        return out[:2]

    def _persist(self, signal: DataSignal) -> DataSignal:
        row = signal.to_row()
        signal.id = self.store.insert("data_signals", row)
        return signal

    def _from_row(self, row: dict[str, Any]) -> DataSignal:
        return DataSignal(
            market_id=row["market_id"], source=row["source"], kind=row["kind"], yes_prob=float(row["yes_prob"]),
            match_score=float(row["match_score"]), external_id=row["external_id"], external_question=row["external_question"],
            url=row.get("url") or "", liquidity=row.get("liquidity"), volume_24h=row.get("volume_24h"),
            as_of=float(row["as_of"]), details=loads(row.get("details"), {}) or {}, id=row.get("id"),
        )
