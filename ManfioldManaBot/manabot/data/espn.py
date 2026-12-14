"""ESPN public site API — free, no key (unofficial; use a browser-like User-Agent).

Live games: ``summary?event=`` → ``winprobability[-1].homeWinPercentage``.
Pre-game: scoreboard / pickcenter American moneylines (de-vigged).
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .models import ExternalMarket

log = logging.getLogger(__name__)

SITE = "https://site.api.espn.com/apis/site/v2/sports"

# (sport_path, league_slug, label) — keep aligned with Manifold /sports leagues we can price.
DEFAULT_LEAGUES: tuple[tuple[str, str, str], ...] = (
    ("basketball", "nba", "NBA"),
    ("basketball", "wnba", "WNBA"),
    ("football", "nfl", "NFL"),
    ("baseball", "mlb", "MLB"),
    ("hockey", "nhl", "NHL"),
    ("football", "college-football", "NCAAF"),
    ("basketball", "mens-college-basketball", "NCAAB"),
    ("basketball", "womens-college-basketball", "WNCAAB"),
    ("soccer", "eng.1", "EPL"),
    ("soccer", "eng.2", "Championship"),
    ("soccer", "esp.1", "La Liga"),
    ("soccer", "ita.1", "Serie A"),
    ("soccer", "ger.1", "Bundesliga"),
    ("soccer", "fra.1", "Ligue 1"),
    ("soccer", "ned.1", "Eredivisie"),
    ("soccer", "por.1", "Primeira Liga"),
    ("soccer", "usa.1", "MLS"),
    ("soccer", "mex.1", "Liga MX"),
    ("soccer", "uefa.champions", "UCL"),
    ("soccer", "uefa.europa", "UEL"),
    ("mma", "ufc", "UFC"),
)

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Referer": "https://www.espn.com/",
}


def _american_to_implied(odds: float | None) -> float | None:
    if odds is None:
        return None
    try:
        o = float(odds)
    except (TypeError, ValueError):
        return None
    if o > 0:
        return 100.0 / (o + 100.0)
    if o < 0:
        return (-o) / ((-o) + 100.0)
    return None


def _devig(a: float, b: float) -> tuple[float, float]:
    total = a + b
    if total <= 0:
        return a, b
    return a / total, b / total


def _parse_commence(event: dict[str, Any]) -> float | None:
    raw = event.get("date")
    if not raw:
        return None
    try:
        # ESPN uses ISO8601 with Z
        from datetime import datetime

        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class EspnClient:
    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 20.0,
        *,
        ttl: float = 60.0,
        leagues: list[tuple[str, str, str]] | None = None,
    ):
        self._client = httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            headers=BROWSER_HEADERS,
            follow_redirects=True,
        )
        self.ttl = ttl
        self.leagues = leagues or list(DEFAULT_LEAGUES)
        self._scoreboard_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._summary_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    async def close(self) -> None:
        await self._client.aclose()

    async def live_markets(
        self,
        *,
        include_upcoming: bool = False,
        now: float | None = None,
        max_summaries: int = 48,
        leagues: list[tuple[str, str, str]] | None = None,
        upcoming_days: int = 3,
    ) -> list[ExternalMarket]:
        now = now if now is not None else time.time()
        out: list[ExternalMarket] = []
        summaries_left = max_summaries
        # ESPN's default scoreboard is "today" only — walk dates so Manifold's
        # multi-day /sports board can bind tomorrow's NHL/NBA/soccer slate.
        # Include yesterday so late-night US games still match after UTC midnight.
        days = max(1, int(upcoming_days if include_upcoming else 1))
        date_keys = [
            (datetime.now(timezone.utc) + timedelta(days=offset)).strftime("%Y%m%d")
            for offset in range(-1, days)
        ]
        for sport, league, label in (leagues or self.leagues):
            try:
                events = await self._scoreboard(sport, league, dates=date_keys)
            except Exception as exc:
                log.warning("espn scoreboard %s/%s failed: %s", sport, league, exc)
                continue
            for event in events:
                state = ((event.get("status") or {}).get("type") or {}).get("state") or ""
                if state == "post":
                    continue
                if state == "pre" and not include_upcoming:
                    continue
                if state not in ("in", "pre"):
                    continue
                home, away = self._teams(event)
                if not home or not away:
                    continue
                commence = _parse_commence(event)
                event_id = str(event.get("id") or "")
                home_p: float | None = None
                source_kind = "espn_moneyline"
                details_extra: dict[str, Any] = {
                    "espn_state": state,
                    "league": label,
                    "sport_path": sport,
                    "league_slug": league,
                    "short_name": event.get("shortName") or "",
                    "scores": self._scores(event),
                }

                if state == "in" and event_id and summaries_left > 0:
                    summaries_left -= 1
                    summary = await self._summary(sport, league, event_id)
                    wp = self._latest_home_win_pct(summary)
                    if wp is not None:
                        home_p = wp
                        source_kind = "espn_win_probability"
                        details_extra["win_probability_points"] = len(summary.get("winprobability") or [])
                    else:
                        home_p = self._moneyline_home_prob(event, summary)
                else:
                    home_p = self._moneyline_home_prob(event, None)
                    if home_p is None and event_id and include_upcoming and summaries_left > 0:
                        summaries_left -= 1
                        summary = await self._summary(sport, league, event_id)
                        home_p = self._moneyline_home_prob(event, summary)

                tradeable = home_p is not None
                if home_p is None:
                    # Keep the fixture so ManifoldSports can bind/track it; winprob fills in when live.
                    home_p = 0.5
                    source_kind = "espn_fixture"
                home_p = min(0.99, max(0.01, float(home_p)))
                away_p = 1.0 - home_p
                in_play = state == "in"
                for team, opp, prob in ((home, away, home_p), (away, home, away_p)):
                    out.append(
                        ExternalMarket(
                            source="espn",
                            external_id=f"espn:{event_id}:{team}",
                            question=f"Will {team} beat {opp}?",
                            yes_prob=prob,
                            url=f"https://www.espn.com/{league}/game/_/gameId/{event_id}" if event_id else "https://www.espn.com",
                            close_time=commence,
                            sport=f"espn_{league}",
                            details={
                                "home": home,
                                "away": away,
                                "team": team,
                                "opponent": opp,
                                "event_id": event_id,
                                "sport_key": f"espn_{league}",
                                "sport_title": label,
                                "in_play": in_play,
                                "prob_source": source_kind,
                                "tradeable": tradeable,
                                **details_extra,
                            },
                        )
                    )
        return out

    async def _scoreboard(
        self,
        sport: str,
        league: str,
        *,
        dates: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        date_keys = dates or [""]
        merged: dict[str, dict[str, Any]] = {}
        for date_key in date_keys:
            cache_key = f"{sport}/{league}:{date_key or 'today'}"
            now = time.time()
            cached = self._scoreboard_cache.get(cache_key)
            if cached and now - cached[0] < self.ttl:
                events = cached[1]
            else:
                params = {"dates": date_key} if date_key else None
                try:
                    response = await self._client.get(f"{SITE}/{sport}/{league}/scoreboard", params=params)
                    response.raise_for_status()
                except httpx.HTTPStatusError:
                    # Some leagues / mocks 404 on dated scoreboards; fall back to "today".
                    if not date_key:
                        raise
                    response = await self._client.get(f"{SITE}/{sport}/{league}/scoreboard")
                    response.raise_for_status()
                events = response.json().get("events") or []
                if not isinstance(events, list):
                    events = []
                self._scoreboard_cache[cache_key] = (now, events)
            for event in events:
                if isinstance(event, dict) and event.get("id"):
                    merged[str(event["id"])] = event
        return list(merged.values())

    async def _summary(self, sport: str, league: str, event_id: str, *, force: bool = False) -> dict[str, Any]:
        cache_key = f"{sport}/{league}/{event_id}"
        now = time.time()
        cached = self._summary_cache.get(cache_key)
        if not force and cached and now - cached[0] < self.ttl:
            return cached[1]
        try:
            response = await self._client.get(f"{SITE}/{sport}/{league}/summary", params={"event": event_id})
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("espn summary %s failed: %s", cache_key, exc)
            data = {}
        if not isinstance(data, dict):
            data = {}
        self._summary_cache[cache_key] = (now, data)
        return data

    async def win_probability(
        self,
        sport: str,
        league: str,
        event_id: str,
        *,
        force: bool = True,
    ) -> tuple[float | None, dict[str, Any]]:
        """Return (home_win_pct, summary_meta) for a single game. force=True bypasses cache."""
        summary = await self._summary(sport, league, event_id, force=force)
        return self._latest_home_win_pct(summary), {
            "espn_state": ((summary.get("header") or {}).get("competitions") or [{}])[0].get("status", {}).get("type", {}).get("state")
            if isinstance(summary.get("header"), dict)
            else None,
            "win_probability_points": len(summary.get("winprobability") or []),
            "scores": [
                {
                    "name": ((c.get("team") or {}).get("displayName") or ""),
                    "score": str(c.get("score") or ""),
                    "homeAway": str(c.get("homeAway") or ""),
                }
                for c in (((summary.get("header") or {}).get("competitions") or [{}])[0].get("competitors") or [])
            ],
        }

    @staticmethod
    def _teams(event: dict[str, Any]) -> tuple[str, str]:
        comps = ((event.get("competitions") or [{}])[0].get("competitors") or [])
        home = away = ""
        for c in comps:
            name = ((c.get("team") or {}).get("displayName") or "").strip()
            if c.get("homeAway") == "home":
                home = name
            elif c.get("homeAway") == "away":
                away = name
        return home, away

    @staticmethod
    def _scores(event: dict[str, Any]) -> list[dict[str, str]]:
        comps = ((event.get("competitions") or [{}])[0].get("competitors") or [])
        out = []
        for c in comps:
            out.append(
                {
                    "name": ((c.get("team") or {}).get("displayName") or ""),
                    "score": str(c.get("score") or ""),
                    "homeAway": str(c.get("homeAway") or ""),
                }
            )
        return out

    @staticmethod
    def _latest_home_win_pct(summary: dict[str, Any]) -> float | None:
        rows = summary.get("winprobability") or []
        if not isinstance(rows, list) or not rows:
            return None
        last = rows[-1] if isinstance(rows[-1], dict) else None
        if not last:
            return None
        try:
            return float(last.get("homeWinPercentage"))
        except (TypeError, ValueError):
            return None

    def _moneyline_home_prob(self, event: dict[str, Any], summary: dict[str, Any] | None) -> float | None:
        # Prefer scoreboard odds (sometimes missing moneyLine), then pickcenter.
        competition = (event.get("competitions") or [{}])[0]
        for block in competition.get("odds") or []:
            if not isinstance(block, dict):
                continue
            prob = self._prob_from_odds_block(block)
            if prob is not None:
                return prob
        if summary:
            for block in summary.get("pickcenter") or []:
                if not isinstance(block, dict):
                    continue
                prob = self._prob_from_odds_block(block)
                if prob is not None:
                    return prob
        return None

    @staticmethod
    def _prob_from_odds_block(block: dict[str, Any]) -> float | None:
        home_odds = block.get("homeTeamOdds") if isinstance(block.get("homeTeamOdds"), dict) else {}
        away_odds = block.get("awayTeamOdds") if isinstance(block.get("awayTeamOdds"), dict) else {}
        home = home_odds.get("moneyLine")
        away = away_odds.get("moneyLine")
        hp, ap = _american_to_implied(home), _american_to_implied(away)
        if hp is None or ap is None:
            return None
        fair_h, _ = _devig(hp, ap)
        return fair_h
