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
from .espn import EspnClient
from .kalshi import KalshiClient
from .match import best_match, days_until, parse_threshold, threshold_probability
from .models import DataSignal, ExternalMarket
from .polymarket import PolymarketClient
from .prices import PriceClient
from .sports import SportsbookClient
from .sports_match import is_moneyline_compatible

LIVE_TRACK_KEY = "bot.live_espn_track"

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
        espn: EspnClient | None = None,
    ):
        self.store = store
        self.config = config
        key = config.odds_api_key.get_secret_value() if config.odds_api_key else None
        self.polymarket = polymarket or PolymarketClient(transport=transport)
        self.kalshi = kalshi or KalshiClient(transport=transport)
        self.prices = prices or PriceClient(transport=transport)
        self.sports = sports or SportsbookClient(
            key,
            transport=transport,
            ttl=float(config.data.signal_ttl_seconds),
            live_ttl=float(config.data.live_games_ttl_seconds),
        )
        self.espn = espn or EspnClient(transport=transport, ttl=float(config.data.live_games_ttl_seconds))

    @property
    def enabled(self) -> bool:
        return bool(self.config.data.enabled)

    async def close(self) -> None:
        await self.polymarket.close()
        await self.kalshi.close()
        await self.prices.close()
        await self.sports.close()
        await self.espn.close()

    def latest(self, market_id: str) -> dict[str, Any] | None:
        row = self.store.one("SELECT * FROM data_signals WHERE market_id = ? ORDER BY as_of DESC, id DESC LIMIT 1", (market_id,))
        if row:
            row["details"] = loads(row.get("details"), {}) or {}
        return row

    def is_current(self, row: dict[str, Any] | None, *, now: float | None = None) -> bool:
        if not row:
            return False
        now = now or time.time()
        kind = row.get("kind") or ""
        details = row.get("details") if isinstance(row.get("details"), dict) else loads(row.get("details"), {}) or {}
        live = kind == "live_sports" or bool(details.get("in_play"))
        ttl = self.config.data.live_games_ttl_seconds if live else self.config.data.signal_ttl_seconds
        return (now - float(row.get("as_of") or 0)) <= ttl

    @property
    def live_games_active(self) -> bool:
        cfg = self.config.data
        if not (cfg.enabled and cfg.live_games_enabled):
            return False
        if cfg.use_espn_live:
            return True
        return bool(cfg.use_sportsbook and self.sports.available)

    async def fetch_live_book_markets(
        self,
        *,
        schedule_games: list[dict[str, Any]] | None = None,
    ) -> list[ExternalMarket]:
        """Pull in-play lines: ESPN winprob/ML (free) and optional Odds API.

        When ``schedule_games`` is provided, ESPN scoreboards are chosen from the
        ManifoldSports leagues actually on the board (plus US majors / UFC).
        """
        if not self.live_games_active:
            return []
        cfg = self.config.data
        out: list[ExternalMarket] = []
        if cfg.use_espn_live:
            try:
                from ..manifold.sports import espn_leagues_for_games

                leagues = espn_leagues_for_games(schedule_games or []) if schedule_games is not None else None
                upcoming_days = max(1, int(round(float(cfg.sports_schedule_upcoming_hours) / 24.0)) + 1)
                out.extend(
                    await self.espn.live_markets(
                        include_upcoming=cfg.live_games_include_upcoming,
                        leagues=leagues,
                        max_summaries=96,
                        upcoming_days=upcoming_days,
                    )
                )
            except Exception as exc:
                log.warning("espn live markets failed: %s", exc)
        if cfg.use_sportsbook and self.sports.available:
            try:
                # Prefer an upcoming sweep plus any league keys configured for Manifold sports.
                keys = list(cfg.live_games_sports) or ["upcoming"]
                out.extend(
                    await self.sports.live_markets(
                        sport_keys=keys,
                        include_upcoming=cfg.live_games_include_upcoming,
                        fetch_scores=cfg.live_games_fetch_scores,
                    )
                )
            except Exception as exc:
                log.warning("odds-api live markets failed: %s", exc)
        return out

    def live_signal_for_match(
        self,
        market: dict[str, Any],
        picked: ExternalMarket,
        *,
        match_score: float,
        persist: bool = True,
        now: float | None = None,
    ) -> DataSignal:
        now = now if now is not None else time.time()
        signal = DataSignal(
            market_id=market["id"],
            source=picked.source or "espn",
            kind="live_sports",
            yes_prob=picked.yes_prob,
            match_score=match_score,
            external_id=picked.external_id,
            external_question=picked.question,
            url=picked.url,
            as_of=now,
            details={**(picked.details or {}), "live_sync": True},
        )
        return self._persist(signal) if persist else signal

    def set_live_track(self, tracks: list[dict[str, Any]]) -> None:
        self.store.kv_set(LIVE_TRACK_KEY, {"ts": time.time(), "events": tracks})

    def get_live_track(self) -> list[dict[str, Any]]:
        row = self.store.kv_get(LIVE_TRACK_KEY) or {}
        events = row.get("events") if isinstance(row, dict) else None
        return list(events) if isinstance(events, list) else []

    async def refresh_tracked_winprobs(self) -> dict[str, Any]:
        """~1 Hz path: re-fetch ESPN win probability for tracked in-play events and rewrite signals."""
        started = time.time()
        tracks = self.get_live_track()
        updated = 0
        events = 0
        trade_ids: list[str] = []
        move = float(self.config.data.live_games_trade_move)
        finished: list[str] = []
        for track in tracks:
            if not track.get("in_play"):
                continue
            sport = track.get("sport_path")
            league = track.get("league_slug")
            event_id = track.get("event_id")
            if not (sport and league and event_id):
                continue
            events += 1
            home_p, meta = await self.espn.win_probability(str(sport), str(league), str(event_id), force=True)
            state = meta.get("espn_state")
            if home_p is None or state == "post":
                if state == "post":
                    track["in_play"] = False
                    finished.append(str(event_id))
                continue
            home_p = min(0.99, max(0.01, float(home_p)))
            away_p = 1.0 - home_p
            home = str(track.get("home") or "")
            away = str(track.get("away") or "")
            bindings = track.get("bindings") or []
            now = time.time()
            for binding in bindings:
                market_id = binding.get("market_id")
                team = str(binding.get("team") or "")
                if not market_id or not team:
                    continue
                yes = home_p if team == home else away_p if team == away else None
                if yes is None:
                    continue
                prev = self.latest(str(market_id))
                prev_p = float(prev["yes_prob"]) if prev else None
                details = {
                    **(prev.get("details") if prev else {}),
                    **meta,
                    "home": home,
                    "away": away,
                    "team": team,
                    "opponent": away if team == home else home,
                    "event_id": event_id,
                    "in_play": True,
                    "prob_source": "espn_win_probability",
                    "live_sync": True,
                    "prev_yes_prob": prev_p,
                    "delta": None if prev_p is None else round(yes - prev_p, 4),
                }
                signal = DataSignal(
                    market_id=str(market_id),
                    source="espn",
                    kind="live_sports",
                    yes_prob=yes,
                    match_score=float(binding.get("match_score") or (prev or {}).get("match_score") or 0.8),
                    external_id=f"espn:{event_id}:{team}",
                    external_question=f"Will {team} beat {away if team == home else home}?",
                    url=str((prev or {}).get("url") or ""),
                    as_of=now,
                    details=details,
                )
                self._persist(signal)
                updated += 1
                last_trade_p = binding.get("last_trade_prob")
                if last_trade_p is None or abs(yes - float(last_trade_p)) >= move:
                    trade_ids.append(str(market_id))
                track["last_home_win_pct"] = home_p
                track["last_wp_ts"] = now
        # Drop finished games from the track list.
        if finished:
            tracks = [t for t in tracks if str(t.get("event_id")) not in set(finished)]
        if tracks or finished:
            self.set_live_track(tracks)
        return {
            "events": events,
            "signals_updated": updated,
            "trade_market_ids": list(dict.fromkeys(trade_ids)),
            "finished": finished,
            "seconds": round(time.time() - started, 3),
        }

    def mark_live_traded(self, market_id: str, yes_prob: float) -> None:
        """Record the winprob we last acted on so we do not spam re-trades every tick."""
        tracks = self.get_live_track()
        changed = False
        for track in tracks:
            for binding in track.get("bindings") or []:
                if str(binding.get("market_id")) == str(market_id):
                    binding["last_trade_prob"] = float(yes_prob)
                    binding["last_trade_ts"] = time.time()
                    changed = True
        if changed:
            self.set_live_track(tracks)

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

        # --- sportsbook (pre-match / league-specific; live in-play uses sync_live_games)
        if self.config.data.use_sportsbook and (market.get("category") == "sports" or self.sports.sports_for_question(question)):
            if not is_moneyline_compatible(question):
                sports_markets = []
                picked = None
            else:
                sports_markets = await self.sports.markets_for_question(question)
                picked = self.sports.match_manifold(question, sports_markets)
            if picked:
                score = min(0.9, 0.5 + 0.1 * len(content_tokens(question) & content_tokens(picked.question)))
                kind = "live_sports" if (picked.details or {}).get("in_play") else "sports"
                signal = DataSignal(
                    market_id=market_id, source="sportsbook", kind=kind, yes_prob=picked.yes_prob,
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
            "espn_live": bool(self.config.data.use_espn_live),
            "manifold_sports_schedule": bool(self.config.data.use_manifold_sports_schedule),
            "live_games": self.live_games_active,
            "live_games_trade": bool(self.config.data.live_games_trade),
            "live_track_events": len(self.get_live_track()),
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
