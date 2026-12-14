"""Manifold /sports schedule helpers.

Official ManifoldSports game markets are MULTIPLE_CHOICE (home / away [/ draw]).
We trade each moneyline answer as a synthetic binary market whose id is
``{contractId}#{answerId}`` — the answer's own YES/NO pool is a normal CPMM.
"""
from __future__ import annotations

import time
from typing import Any

from ..data.sports_match import expand_team_tokens
from ..discovery.categorize import content_tokens

ANSWER_SEP = "#"


def is_answer_market_id(market_id: str) -> bool:
    return ANSWER_SEP in (market_id or "")


def split_answer_market_id(market_id: str) -> tuple[str, str | None]:
    mid = market_id or ""
    if ANSWER_SEP not in mid:
        return mid, None
    contract_id, answer_id = mid.split(ANSWER_SEP, 1)
    return contract_id, answer_id or None


def make_answer_market_id(contract_id: str, answer_id: str) -> str:
    return f"{contract_id}{ANSWER_SEP}{answer_id}"


def _side_prob(side: dict[str, Any] | None) -> float | None:
    if not isinstance(side, dict):
        return None
    try:
        p = float(side.get("prob"))
    except (TypeError, ValueError):
        return None
    if not (0.0 <= p <= 1.0):
        return None
    return p


def _side_name(side: dict[str, Any] | None) -> str:
    if not isinstance(side, dict):
        return ""
    return str(side.get("name") or side.get("shortName") or "").strip()


def _side_answer_id(side: dict[str, Any] | None) -> str:
    if not isinstance(side, dict):
        return ""
    return str(side.get("answerId") or "").strip()


def _to_unix_seconds(value: Any) -> float | None:
    """Accept ms epoch, s epoch, or ISO-8601 strings from market/schedule payloads."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if not ts:
            return None
        return ts / 1000.0 if ts > 1e11 else ts
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return _to_unix_seconds(float(text))
        except ValueError:
            pass
        try:
            from datetime import datetime

            return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def game_teams(game: dict[str, Any]) -> tuple[str, str]:
    return _side_name(game.get("home")), _side_name(game.get("away"))


def schedule_games(
    payload: dict[str, Any],
    *,
    include_upcoming: bool = True,
    upcoming_hours: float = 8.0,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Live (+ near tip-off) games from a ``sports-schedule`` response."""
    now = now if now is not None else time.time()
    horizon = now + max(0.0, upcoming_hours) * 3600.0
    out: list[dict[str, Any]] = []
    for game in payload.get("games") or []:
        if not isinstance(game, dict):
            continue
        if game.get("isResolved"):
            continue
        status = str(game.get("status") or "").lower()
        start_s = _to_unix_seconds(game.get("startTime")) or 0.0
        if status in ("live", "in"):
            out.append(game)
            continue
        if status in ("upcoming", "pre", "scheduled") and include_upcoming:
            if not start_s or start_s <= horizon:
                out.append(game)
    return out


def answer_row_from_game(
    game: dict[str, Any],
    side: str,
    *,
    answer_detail: dict[str, Any] | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Build a synthetic BINARY market row for home or away on a schedule game."""
    now = now if now is not None else time.time()
    side = side.lower()
    if side not in ("home", "away"):
        return None
    block = game.get(side)
    team = _side_name(block)
    answer_id = _side_answer_id(block)
    contract_id = str(game.get("id") or "")
    if not (contract_id and team and answer_id):
        return None
    opponent = _side_name(game.get("away" if side == "home" else "home"))
    prob = _side_prob(block)
    if answer_detail:
        try:
            prob = float(answer_detail.get("probability", prob))
        except (TypeError, ValueError):
            pass
    if prob is None:
        return None
    pool = (answer_detail or {}).get("pool") if isinstance(answer_detail, dict) else None
    if not isinstance(pool, dict):
        pool = {}
    pool_yes = float(pool["YES"]) if isinstance(pool.get("YES"), (int, float)) else None
    pool_no = float(pool["NO"]) if isinstance(pool.get("NO"), (int, float)) else None
    p_param = answer_detail.get("p") if isinstance(answer_detail, dict) else None
    try:
        p_param = float(p_param) if p_param is not None else None
    except (TypeError, ValueError):
        p_param = None
    close_s = _to_unix_seconds(game.get("closeTime"))
    start_s = _to_unix_seconds(game.get("startTime"))
    status = str(game.get("status") or "").lower()
    in_play = status in ("live", "in")
    question = f"Will {team} beat {opponent}?" if opponent else f"Will {team} win?"
    slug = str(game.get("slug") or contract_id)
    return {
        "id": make_answer_market_id(contract_id, answer_id),
        "question": question[:500],
        "url": f"https://manifold.markets/{game.get('creatorUsername') or 'ManifoldSports'}/{slug}",
        "slug": slug,
        "creator_id": "",
        "creator_username": str(game.get("creatorUsername") or "ManifoldSports"),
        "outcome_type": "BINARY",
        "mechanism": "cpmm-1",
        "token": "MANA",
        "created_time": start_s,
        "close_time": close_s,
        "is_resolved": int(bool(game.get("isResolved"))),
        "resolution": None,
        "resolution_prob": None,
        "resolution_time": None,
        "prob": float(prob),
        "pool_yes": pool_yes,
        "pool_no": pool_no,
        "p": p_param if p_param is not None else 0.5,
        "total_liquidity": (answer_detail or {}).get("totalLiquidity") if isinstance(answer_detail, dict) else game.get("volume"),
        "volume": float(game.get("volume") or 0),
        "volume_24h": 0.0,
        "unique_bettors": int(game.get("uniqueBettorCount") or 0),
        "last_bet_time": None,
        "last_updated_time": None,
        "group_slugs": "[]",
        "description": "",
        "has_details": 1,
        "category": "sports",
        "cluster_id": contract_id,
        "eligible": 1,
        "ineligible_reason": None,
        "discovery_score": 0.0,
        "flags": '["manifold_sports","sports_answer"]',
        "first_seen_ts": now,
        "last_seen_ts": now,
        "price_ts": now,
        # runtime-only fields (not all columns; callers may stash on the dict)
        "parent_contract_id": contract_id,
        "answer_id": answer_id,
        "sports_team": team,
        "sports_opponent": opponent,
        "sports_side": side,
        "sports_event_id": str(game.get("sportsEventId") or ""),
        "sports_status": status,
        "sports_in_play": in_play,
        "sports_league": str(game.get("league") or game.get("sport") or ""),
    }


# Manifold sport / league keys → ESPN (sport_path, league_slug, label).
_ESPN_BY_KEY: dict[str, tuple[str, str, str]] = {
    "nba": ("basketball", "nba", "NBA"),
    "wnba": ("basketball", "wnba", "WNBA"),
    "nfl": ("football", "nfl", "NFL"),
    "mlb": ("baseball", "mlb", "MLB"),
    "nhl": ("hockey", "nhl", "NHL"),
    "ncaaf": ("football", "college-football", "NCAAF"),
    "ncaab": ("basketball", "mens-college-basketball", "NCAAB"),
    "wncaab": ("basketball", "womens-college-basketball", "WNCAAB"),
    "epl": ("soccer", "eng.1", "EPL"),
    "premier league": ("soccer", "eng.1", "EPL"),
    "championship": ("soccer", "eng.2", "Championship"),
    "laliga": ("soccer", "esp.1", "La Liga"),
    "la liga": ("soccer", "esp.1", "La Liga"),
    "seriea": ("soccer", "ita.1", "Serie A"),
    "serie a": ("soccer", "ita.1", "Serie A"),
    "bundesliga": ("soccer", "ger.1", "Bundesliga"),
    "ligue1": ("soccer", "fra.1", "Ligue 1"),
    "ligue 1": ("soccer", "fra.1", "Ligue 1"),
    "eredivisie": ("soccer", "ned.1", "Eredivisie"),
    "mls": ("soccer", "usa.1", "MLS"),
    "liga mx": ("soccer", "mex.1", "Liga MX"),
    "ucl": ("soccer", "uefa.champions", "UCL"),
    "champions league": ("soccer", "uefa.champions", "UCL"),
    "uel": ("soccer", "uefa.europa", "UEL"),
    "europa league": ("soccer", "uefa.europa", "UEL"),
    "mma": ("mma", "ufc", "UFC"),
    "ufc": ("mma", "ufc", "UFC"),
}

# When Manifold only tags sport=soccer, pull every major soccer board we support.
_SOCCER_ESPN: tuple[tuple[str, str, str], ...] = (
    ("soccer", "eng.1", "EPL"),
    ("soccer", "eng.2", "Championship"),
    ("soccer", "esp.1", "La Liga"),
    ("soccer", "ita.1", "Serie A"),
    ("soccer", "ger.1", "Bundesliga"),
    ("soccer", "fra.1", "Ligue 1"),
    ("soccer", "ned.1", "Eredivisie"),
    ("soccer", "usa.1", "MLS"),
    ("soccer", "mex.1", "Liga MX"),
    ("soccer", "uefa.champions", "UCL"),
    ("soccer", "uefa.europa", "UEL"),
)

# Always fetch these so US majors are never dropped when the schedule is soccer-heavy.
_CORE_ESPN: tuple[tuple[str, str, str], ...] = (
    ("basketball", "nba", "NBA"),
    ("football", "nfl", "NFL"),
    ("hockey", "nhl", "NHL"),
    ("baseball", "mlb", "MLB"),
    ("mma", "ufc", "UFC"),
)


def espn_leagues_for_games(games: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """ESPN scoreboards needed to cover the ManifoldSports games on the board."""
    needed: dict[tuple[str, str, str], None] = {}
    for league in _CORE_ESPN:
        needed[league] = None
    for game in games:
        keys = [
            str(game.get("sportsLeagueKey") or ""),
            str(game.get("navigationLeagueKey") or ""),
            str(game.get("league") or ""),
            str(game.get("sport") or ""),
        ]
        sport = str(game.get("sport") or "").lower()
        if sport == "soccer" or any("soccer" in k.lower() for k in keys):
            for league in _SOCCER_ESPN:
                needed[league] = None
        for raw in keys:
            key = raw.strip().lower()
            if not key:
                continue
            mapped = _ESPN_BY_KEY.get(key)
            if mapped:
                needed[mapped] = None
    return list(needed.keys())


def match_external_to_game(
    game: dict[str, Any],
    external_markets: list[Any],
) -> dict[str, Any] | None:
    """Pick an ESPN/Odds event that matches a Manifold sports-schedule game."""
    return match_espn_to_game(game, external_markets)


def match_espn_to_game(
    game: dict[str, Any],
    espn_markets: list[Any],
) -> dict[str, Any] | None:
    """Pick the ESPN/Odds event that matches a Manifold sports-schedule game.

    Returns ``{"home": ExternalMarket, "away": ExternalMarket, "event_id": ...}`` or None.
    """
    home, away = game_teams(game)
    if not home or not away:
        return None
    home_tok = expand_team_tokens(home) | content_tokens(home)
    away_tok = expand_team_tokens(away) | content_tokens(away)
    by_event: dict[str, list[Any]] = {}
    for market in espn_markets:
        details = getattr(market, "details", None) or {}
        eid = str(details.get("event_id") or "")
        if not eid:
            continue
        by_event.setdefault(eid, []).append(market)

    best: tuple[int, str, list[Any]] | None = None
    for eid, markets in by_event.items():
        details0 = getattr(markets[0], "details", None) or {}
        e_home = str(details0.get("home") or "")
        e_away = str(details0.get("away") or "")
        e_home_tok = expand_team_tokens(e_home) | content_tokens(e_home)
        e_away_tok = expand_team_tokens(e_away) | content_tokens(e_away)
        # Require both sides to overlap.
        home_hit = bool(home_tok & e_home_tok) or bool(home_tok & e_away_tok)
        away_hit = bool(away_tok & e_away_tok) or bool(away_tok & e_home_tok)
        if not (home_hit and away_hit):
            continue
        score = len(home_tok & e_home_tok) + len(away_tok & e_away_tok)
        # Prefer same home/away orientation.
        if home_tok & e_home_tok and away_tok & e_away_tok:
            score += 5
        if best is None or score > best[0]:
            best = (score, eid, markets)
    if best is None or best[0] < 2:
        return None
    _, eid, markets = best
    home_m = away_m = None
    details0 = getattr(markets[0], "details", None) or {}
    e_home = str(details0.get("home") or "")
    e_away = str(details0.get("away") or "")
    # Map Manifold home team to the ESPN market whose team matches home (or swapped).
    for market in markets:
        team = str((getattr(market, "details", None) or {}).get("team") or "")
        team_tok = expand_team_tokens(team) | content_tokens(team)
        if team_tok & home_tok:
            home_m = market
        elif team_tok & away_tok:
            away_m = market
    if home_m is None or away_m is None:
        # Fall back: if orientation matches ESPN home/away labels.
        for market in markets:
            team = str((getattr(market, "details", None) or {}).get("team") or "")
            if team == e_home:
                home_m = home_m or market
            elif team == e_away:
                away_m = away_m or market
    if home_m is None or away_m is None:
        return None
    return {"home": home_m, "away": away_m, "event_id": eid, "espn_home": e_home, "espn_away": e_away}
