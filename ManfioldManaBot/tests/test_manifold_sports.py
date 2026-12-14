"""Manifold /sports-schedule helpers and answer-market ids."""
from __future__ import annotations

import time

import httpx
import pytest

from manabot.data.models import ExternalMarket
from manabot.manifold.sports import (
    answer_row_from_game,
    is_answer_market_id,
    make_answer_market_id,
    match_espn_to_game,
    schedule_games,
    split_answer_market_id,
)


def test_espn_leagues_for_soccer_schedule_expands_boards():
    from manabot.manifold.sports import espn_leagues_for_games

    games = [
        {"sport": "soccer", "league": "La Liga", "sportsLeagueKey": "laliga"},
        {"sport": "nba", "league": "NBA", "sportsLeagueKey": "nba"},
        {"sport": "mma", "league": "MMA", "sportsLeagueKey": "mma"},
    ]
    leagues = espn_leagues_for_games(games)
    labels = {label for _, _, label in leagues}
    paths = {f"{s}/{l}" for s, l, _ in leagues}
    assert "NBA" in labels and "UFC" in labels and "NHL" in labels
    assert "soccer/esp.1" in paths
    assert "soccer/ita.1" in paths
    assert "soccer/ger.1" in paths
    assert "mma/ufc" in paths


def test_answer_market_id_roundtrip():
    mid = make_answer_market_id("contract1", "answer9")
    assert is_answer_market_id(mid)
    assert split_answer_market_id(mid) == ("contract1", "answer9")
    assert split_answer_market_id("plain") == ("plain", None)


def test_schedule_games_filters_live_and_near_upcoming():
    now_ms = int(time.time() * 1000)
    payload = {
        "games": [
            {"id": "live1", "status": "live", "isResolved": False, "startTime": now_ms - 3600_000},
            {"id": "soon", "status": "upcoming", "isResolved": False, "startTime": now_ms + 30 * 60_000},
            {"id": "later", "status": "upcoming", "isResolved": False, "startTime": now_ms + 20 * 3600_000},
            {"id": "done", "status": "final", "isResolved": True, "startTime": now_ms - 7200_000},
        ]
    }
    games = schedule_games(payload, include_upcoming=True, upcoming_hours=8.0, now=time.time())
    ids = {g["id"] for g in games}
    assert ids == {"live1", "soon"}


def test_answer_row_accepts_iso_start_time():
    game = {
        "id": "cgNt0Cngh9",
        "slug": "spurs-celtics",
        "creatorUsername": "ManifoldSports",
        "status": "upcoming",
        "volume": 1000,
        "uniqueBettorCount": 40,
        "closeTime": "2026-12-12T04:00:00.000Z",
        "startTime": "2026-12-12T01:00:00.000Z",
        "home": {"name": "Boston Celtics", "answerId": "ansHome", "prob": 0.44},
        "away": {"name": "San Antonio Spurs", "answerId": "ansAway", "prob": 0.56},
    }
    row = answer_row_from_game(game, "home")
    assert row is not None
    assert row["created_time"] is not None and row["created_time"] > 1e9
    assert row["close_time"] is not None and row["close_time"] > 1e9


def test_answer_row_from_game_builds_binary_synthetic():
    game = {
        "id": "cgNt0Cngh9",
        "slug": "spurs-celtics",
        "creatorUsername": "ManifoldSports",
        "status": "upcoming",
        "volume": 1000,
        "uniqueBettorCount": 40,
        "closeTime": int((time.time() + 7200) * 1000),
        "startTime": int((time.time() + 3600) * 1000),
        "home": {"name": "Boston Celtics", "answerId": "ansHome", "prob": 0.44},
        "away": {"name": "San Antonio Spurs", "answerId": "ansAway", "prob": 0.56},
    }
    row = answer_row_from_game(game, "home")
    assert row is not None
    assert row["id"] == "cgNt0Cngh9#ansHome"
    assert row["outcome_type"] == "BINARY"
    assert row["mechanism"] == "cpmm-1"
    assert row["category"] == "sports"
    assert row["prob"] == pytest.approx(0.44)
    assert "Celtics" in row["question"]
    assert row["answer_id"] == "ansHome"


def test_match_espn_to_game_by_team_names():
    game = {
        "home": {"name": "Boston Celtics", "answerId": "h", "prob": 0.5},
        "away": {"name": "San Antonio Spurs", "answerId": "a", "prob": 0.5},
    }
    home = ExternalMarket(
        source="espn",
        external_id="espn:1:Boston Celtics",
        question="Will Boston Celtics beat San Antonio Spurs?",
        yes_prob=0.48,
        details={
            "home": "Boston Celtics",
            "away": "San Antonio Spurs",
            "team": "Boston Celtics",
            "opponent": "San Antonio Spurs",
            "event_id": "401909999",
            "in_play": False,
        },
    )
    away = ExternalMarket(
        source="espn",
        external_id="espn:1:San Antonio Spurs",
        question="Will San Antonio Spurs beat Boston Celtics?",
        yes_prob=0.52,
        details={
            "home": "Boston Celtics",
            "away": "San Antonio Spurs",
            "team": "San Antonio Spurs",
            "opponent": "Boston Celtics",
            "event_id": "401909999",
            "in_play": False,
        },
    )
    matched = match_espn_to_game(game, [home, away])
    assert matched is not None
    assert matched["event_id"] == "401909999"
    assert matched["home"].details["team"] == "Boston Celtics"
    assert matched["away"].details["team"] == "San Antonio Spurs"


async def test_sports_schedule_client_parses_payload():
    from manabot.manifold.client import ManifoldClient

    def handler(request: httpx.Request) -> httpx.Response:
        assert "/sports-schedule" in str(request.url)
        return httpx.Response(
            200,
            json={
                "liveCount": 1,
                "games": [
                    {
                        "id": "g1",
                        "status": "live",
                        "question": "A at B",
                        "home": {"name": "B", "answerId": "1", "prob": 0.6},
                        "away": {"name": "A", "answerId": "2", "prob": 0.4},
                    }
                ],
                "upcoming": [],
            },
        )

    client = ManifoldClient(transport=httpx.MockTransport(handler))
    data = await client.sports_schedule(sport="nba", days_ahead=1, limit=20)
    assert data["liveCount"] == 1
    assert data["games"][0]["id"] == "g1"
    await client.close()


async def test_place_bet_sends_answer_id_for_composite_market():
    from manabot.manifold.client import ManifoldClient

    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/v0/bet"):
            seen["body"] = httpx.Request("POST", str(request.url), content=request.content).read()
            import json

            seen["json"] = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={
                    "id": "bet1",
                    "contractId": "cgNt0Cngh9",
                    "answerId": "ansHome",
                    "outcome": "YES",
                    "amount": 10,
                    "shares": 20,
                    "createdTime": int(time.time() * 1000),
                },
            )
        return httpx.Response(404)

    client = ManifoldClient(api_key="test-key", allow_writes=True, transport=httpx.MockTransport(handler))
    bet = await client.place_bet("cgNt0Cngh9#ansHome", "YES", 10, limit_prob=0.55, expires_millis_after=5000)
    assert bet.id == "bet1"
    assert seen["json"]["contractId"] == "cgNt0Cngh9"
    assert seen["json"]["answerId"] == "ansHome"
    assert seen["json"]["outcome"] == "YES"
    await client.close()
