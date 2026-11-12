"""Sportsbook odds via The Odds API (https://the-odds-api.com). Requires ODDS_API_KEY."""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from ..discovery.categorize import content_tokens
from .models import ExternalMarket

log = logging.getLogger(__name__)

BASE = "https://api.the-odds-api.com/v4"

# Manifold sports questions -> Odds API sport keys we bother fetching.
SPORT_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("americanfootball_nfl", ("nfl", "super bowl", "touchdown", "quarterback", "afc", "nfc")),
    ("basketball_nba", ("nba", "basketball", "lakers", "celtics", "knicks")),
    ("baseball_mlb", ("mlb", "world series", "baseball")),
    ("icehockey_nhl", ("nhl", "stanley cup", "hockey")),
    ("soccer_epl", ("premier league", "epl", "manchester", "liverpool", "arsenal", "chelsea")),
    ("soccer_uefa_champs_league", ("champions league", "uefa")),
    ("mma_mixed_martial_arts", ("ufc", "mma")),
)


def _implied_prob(american_or_decimal: float | None, *, is_american: bool = False) -> float | None:
    if american_or_decimal is None:
        return None
    try:
        odds = float(american_or_decimal)
    except (TypeError, ValueError):
        return None
    if is_american:
        if odds > 0:
            return 100.0 / (odds + 100.0)
        return (-odds) / ((-odds) + 100.0)
    if odds <= 1:
        return None
    return 1.0 / odds


def _devig(probs: list[float]) -> list[float]:
    total = sum(probs)
    if total <= 0:
        return probs
    return [p / total for p in probs]


class SportsbookClient:
    def __init__(self, api_key: str | None, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 20.0):
        self.api_key = (api_key or "").strip() or None
        self._client = httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "ManaBot/2.0 (research; read-only)"},
            follow_redirects=True,
        )
        self._cache: dict[str, tuple[float, list[ExternalMarket]]] = {}
        self.ttl = 180.0
        self.remaining_requests: int | None = None

    @property
    def available(self) -> bool:
        return self.api_key is not None

    async def close(self) -> None:
        await self._client.aclose()

    def sports_for_question(self, question: str) -> list[str]:
        text = (question or "").lower()
        return [key for key, hints in SPORT_HINTS if any(h in text for h in hints)]

    async def markets_for_question(self, question: str) -> list[ExternalMarket]:
        if not self.available:
            return []
        keys = self.sports_for_question(question)
        if not keys:
            return []
        out: list[ExternalMarket] = []
        for key in keys[:2]:
            out.extend(await self._odds(key))
        return out

    async def _odds(self, sport_key: str) -> list[ExternalMarket]:
        now = time.time()
        cached = self._cache.get(sport_key)
        if cached and now - cached[0] < self.ttl:
            return cached[1]
        assert self.api_key
        try:
            response = await self._client.get(
                f"{BASE}/sports/{sport_key}/odds",
                params={
                    "apiKey": self.api_key,
                    "regions": "us",
                    "markets": "h2h",
                    "oddsFormat": "decimal",
                    "dateFormat": "unix",
                },
            )
            if response.status_code == 401:
                log.warning("odds api key rejected")
                return []
            response.raise_for_status()
            remaining = response.headers.get("x-requests-remaining")
            if remaining is not None:
                try:
                    self.remaining_requests = int(remaining)
                except ValueError:
                    pass
            rows = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("odds api %s failed: %s", sport_key, exc)
            return []
        found: list[ExternalMarket] = []
        for event in rows if isinstance(rows, list) else []:
            found.extend(self._event_to_markets(event, sport_key))
        self._cache[sport_key] = (now, found)
        return found

    def _event_to_markets(self, event: dict[str, Any], sport_key: str) -> list[ExternalMarket]:
        home = event.get("home_team") or ""
        away = event.get("away_team") or ""
        if not home or not away:
            return []
        bookmakers = event.get("bookmakers") or []
        if not bookmakers:
            return []
        # Average H2H implied probabilities across books, then remove the overround.
        home_imps: list[float] = []
        away_imps: list[float] = []
        for book in bookmakers:
            for market in book.get("markets") or []:
                if market.get("key") != "h2h":
                    continue
                prices = {o.get("name"): o.get("price") for o in market.get("outcomes") or []}
                hp, ap = _implied_prob(prices.get(home)), _implied_prob(prices.get(away))
                if hp is not None and ap is not None:
                    home_imps.append(hp)
                    away_imps.append(ap)
        if not home_imps:
            return []
        avg_home = sum(home_imps) / len(home_imps)
        avg_away = sum(away_imps) / len(away_imps)
        fair_home, fair_away = _devig([avg_home, avg_away])
        event_id = str(event.get("id") or f"{sport_key}:{home}:{away}")
        commence = event.get("commence_time")
        close_time = float(commence) if isinstance(commence, (int, float)) else None
        out = []
        for team, prob in ((home, fair_home), (away, fair_away)):
            question = f"Will {team} beat {away if team == home else home}?"
            out.append(
                ExternalMarket(
                    source="sportsbook",
                    external_id=f"{event_id}:{team}",
                    question=question,
                    yes_prob=prob,
                    url="https://the-odds-api.com",
                    liquidity=None,
                    volume_24h=None,
                    close_time=close_time,
                    sport=sport_key,
                    details={
                        "home": home, "away": away, "team": team, "books": len(home_imps),
                        "raw_home": round(avg_home, 4), "raw_away": round(avg_away, 4),
                    },
                )
            )
        return out

    def match_manifold(self, question: str, candidates: list[ExternalMarket], *, min_shared: int = 2) -> ExternalMarket | None:
        tokens = content_tokens(question)
        best: tuple[int, ExternalMarket] | None = None
        for market in candidates:
            team = str((market.details or {}).get("team") or "")
            team_tokens = content_tokens(team)
            shared = len(tokens & (content_tokens(market.question) | team_tokens))
            # Require the team name itself to appear in the Manifold question.
            if team and not (team_tokens & tokens):
                # also allow last word of team (e.g. "Lakers")
                last = team.split()[-1].lower() if team.split() else ""
                if last and last not in (question or "").lower():
                    continue
            if shared < min_shared:
                continue
            if best is None or shared > best[0]:
                best = (shared, market)
        return best[1] if best else None
