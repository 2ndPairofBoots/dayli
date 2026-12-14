"""Sportsbook odds via The Odds API (https://the-odds-api.com). Requires ODDS_API_KEY.

Supports pre-match and in-play (live) games. An event is in-play when its
``commence_time`` is earlier than now; The Odds API removes completed events from
``/odds`` and refreshes live lines about every 30 seconds.
"""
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
    ("americanfootball_ncaaf", ("ncaaf", "college football", "cfb")),
    ("basketball_nba", ("nba", "basketball", "lakers", "celtics", "knicks")),
    ("basketball_ncaab", ("ncaab", "march madness", "college basketball")),
    ("baseball_mlb", ("mlb", "world series", "baseball")),
    ("icehockey_nhl", ("nhl", "stanley cup", "hockey")),
    ("soccer_epl", ("premier league", "epl", "manchester", "liverpool", "arsenal", "chelsea")),
    ("soccer_spain_la_liga", ("la liga", "laliga", "real madrid", "barcelona", "atletico")),
    ("soccer_italy_serie_a", ("serie a", "juventus", "inter", "napoli", "ac milan", "roma")),
    ("soccer_germany_bundesliga", ("bundesliga", "bayern", "dortmund", "leverkusen")),
    ("soccer_france_ligue_one", ("ligue 1", "ligue1", "psg", "marseille", "lyon", "monaco")),
    ("soccer_uefa_champs_league", ("champions league", "uefa")),
    ("soccer_uefa_europa_league", ("europa league",)),
    ("soccer_usa_mls", ("mls", "major league soccer")),
    ("mma_mixed_martial_arts", ("ufc", "mma")),
)

# Efficient live sweep: one credit returns live games + next ~8 upcoming across sports.
LIVE_SWEEP_SPORT = "upcoming"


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


def _is_in_play(commence: float | None, now: float | None = None) -> bool:
    if commence is None:
        return False
    now = now if now is not None else time.time()
    return float(commence) <= now


class SportsbookClient:
    def __init__(
        self,
        api_key: str | None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 20.0,
        *,
        ttl: float = 180.0,
        live_ttl: float = 60.0,
    ):
        self.api_key = (api_key or "").strip() or None
        self._client = httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "ManaBot/2.0 (research; read-only)"},
            follow_redirects=True,
        )
        self._cache: dict[str, tuple[float, list[ExternalMarket]]] = {}
        self._scores_cache: dict[str, tuple[float, dict[str, dict[str, Any]]]] = {}
        self.ttl = ttl
        self.live_ttl = live_ttl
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

    async def live_markets(
        self,
        *,
        sport_keys: list[str] | None = None,
        include_upcoming: bool = False,
        fetch_scores: bool = False,
        now: float | None = None,
    ) -> list[ExternalMarket]:
        """Return H2H lines for in-play games (and optionally still-upcoming tip-offs).

        Default sport key ``upcoming`` is one Odds API credit and covers live + near-term
        games across leagues. Set ``sport_keys`` to pin specific leagues instead.
        """
        if not self.available:
            return []
        now = now if now is not None else time.time()
        keys = sport_keys or [LIVE_SWEEP_SPORT]
        found: list[ExternalMarket] = []
        for key in keys:
            found.extend(await self._odds(key, cache_ttl=self.live_ttl, cache_tag="live"))
        if fetch_scores:
            score_sports = {m.sport for m in found if m.sport and m.sport != LIVE_SWEEP_SPORT}
            # upcoming payload includes sport_key per event in details.
            for m in found:
                sk = (m.details or {}).get("sport_key") or m.sport
                if sk and sk != LIVE_SWEEP_SPORT:
                    score_sports.add(str(sk))
            scores_by_event: dict[str, dict[str, Any]] = {}
            for sk in sorted(score_sports)[:8]:
                scores_by_event.update(await self._scores(sk))
            for market in found:
                event_id = str((market.details or {}).get("event_id") or "")
                if event_id and event_id in scores_by_event:
                    market.details = {**(market.details or {}), "scores": scores_by_event[event_id]}

        out: list[ExternalMarket] = []
        for market in found:
            commence = market.close_time
            in_play = _is_in_play(commence, now)
            market.details = {**(market.details or {}), "in_play": in_play}
            if in_play or include_upcoming:
                out.append(market)
        return out

    async def _odds(self, sport_key: str, *, cache_ttl: float | None = None, cache_tag: str = "pre") -> list[ExternalMarket]:
        now = time.time()
        ttl = self.ttl if cache_ttl is None else cache_ttl
        cache_key = f"{cache_tag}:{sport_key}"
        cached = self._cache.get(cache_key)
        if cached and now - cached[0] < ttl:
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
        self._cache[cache_key] = (now, found)
        return found

    async def _scores(self, sport_key: str) -> dict[str, dict[str, Any]]:
        """Map event_id -> score payload. Live scores update ~every 30s on the API side."""
        now = time.time()
        cached = self._scores_cache.get(sport_key)
        if cached and now - cached[0] < self.live_ttl:
            return cached[1]
        assert self.api_key
        try:
            response = await self._client.get(
                f"{BASE}/sports/{sport_key}/scores",
                params={"apiKey": self.api_key, "daysFrom": 1, "dateFormat": "unix"},
            )
            if response.status_code == 401:
                return {}
            response.raise_for_status()
            remaining = response.headers.get("x-requests-remaining")
            if remaining is not None:
                try:
                    self.remaining_requests = int(remaining)
                except ValueError:
                    pass
            rows = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("odds api scores %s failed: %s", sport_key, exc)
            return {}
        out: dict[str, dict[str, Any]] = {}
        for event in rows if isinstance(rows, list) else []:
            eid = str(event.get("id") or "")
            if not eid:
                continue
            out[eid] = {
                "completed": bool(event.get("completed")),
                "scores": event.get("scores") or [],
                "last_update": event.get("last_update"),
            }
        self._scores_cache[sport_key] = (now, out)
        return out

    def _event_to_markets(self, event: dict[str, Any], sport_key: str) -> list[ExternalMarket]:
        home = event.get("home_team") or ""
        away = event.get("away_team") or ""
        if not home or not away:
            return []
        bookmakers = event.get("bookmakers") or []
        if not bookmakers:
            return []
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
        event_sport = str(event.get("sport_key") or sport_key)
        in_play = _is_in_play(close_time)
        out = []
        for team, prob in ((home, fair_home), (away, fair_away)):
            opponent = away if team == home else home
            question = f"Will {team} beat {opponent}?"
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
                    sport=event_sport,
                    details={
                        "home": home,
                        "away": away,
                        "team": team,
                        "opponent": opponent,
                        "books": len(home_imps),
                        "raw_home": round(avg_home, 4),
                        "raw_away": round(avg_away, 4),
                        "event_id": event_id,
                        "sport_key": event_sport,
                        "in_play": in_play,
                        "sport_title": event.get("sport_title") or event_sport,
                    },
                )
            )
        return out

    def match_manifold(self, question: str, candidates: list[ExternalMarket], *, min_shared: int = 2) -> ExternalMarket | None:
        from .sports_match import expand_team_tokens

        tokens = content_tokens(question)
        q_lower = (question or "").lower()
        best: tuple[int, ExternalMarket] | None = None
        for market in candidates:
            team = str((market.details or {}).get("team") or "")
            opponent = str((market.details or {}).get("opponent") or "")
            team_tokens = expand_team_tokens(team)
            opp_tokens = expand_team_tokens(opponent)
            shared = len(tokens & (content_tokens(market.question) | team_tokens | opp_tokens))
            # Require the team (or a known alias / last-name) to appear in the Manifold question.
            if team:
                last = team.split()[-1].lower() if team.split() else ""
                if not (team_tokens & tokens) and not (last and last in q_lower):
                    continue
            needed = min_shared
            # Both sides named (or aliased) → allow a slightly weaker token overlap.
            if (team_tokens & tokens or (team and team.split() and team.split()[-1].lower() in q_lower)) and (
                opp_tokens & tokens
            ):
                needed = max(1, min_shared - 1)
            if shared < needed:
                continue
            # Prefer matches that also mention the opponent when the question names both sides.
            if opp_tokens and (opp_tokens & tokens):
                shared += 2
            if best is None or shared > best[0]:
                best = (shared, market)
        return best[1] if best else None
