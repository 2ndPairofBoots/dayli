"""Data-driven probability signals: matching, thresholds, ensemble wiring."""
from __future__ import annotations

import json
import time

import httpx
import pytest

from manabot.bot import Bot
from manabot.data.engine import DataSignalEngine
from manabot.data.kalshi import KalshiClient
from manabot.data.match import best_match, extract_deadline, parse_threshold, threshold_probability
from manabot.data.models import DataSignal, ExternalMarket
from manabot.data.polymarket import PolymarketClient
from manabot.data.prices import PriceClient
from manabot.data.sports import SportsbookClient
from manabot.estimation.ensemble import EstimationEngine
from manabot.portfolio.state import PortfolioState, PositionView
from manabot.strategy.signals import evaluate_entry, evaluate_exit

from .conftest import FakeLLM, make_config, news_transport


def test_deadline_compatibility_rejects_different_months():
    a = extract_deadline("Jensen Huang leave by December 31, 2026?")
    b = extract_deadline("Jensen Huang announced resignation by November 12, 2026?")
    assert a and b and not a.compatible(b)
    c = extract_deadline("Jensen Huang leave by the end of 2026?")
    assert a and c and a.compatible(c)


def test_threshold_parser_and_already_crossed_probability():
    spec = parse_threshold("Bitcoin above 90k before 2027?")
    assert spec is not None
    assert spec.symbol == "BTC-USD" and spec.level == 90_000 and spec.direction == "above" and spec.anytime
    yes, note = threshold_probability(spec, spot=95_000, days_left=400)
    assert yes >= 0.95 and "already" in note.lower()
    yes2, _ = threshold_probability(spec, spot=50_000, days_left=400)
    assert 0.05 <= yes2 <= 0.55


def test_best_match_prefers_same_deadline_and_rejects_weak_overlap():
    target = "Will Jensen Huang leave or announce leaving as Nvidia CEO in 2026?"
    good = ExternalMarket("polymarket", "1", "Jensen Huang announced resignation or removal by December 31, 2026?", 0.12, liquidity=1000)
    bad = ExternalMarket("polymarket", "2", "Will Apple launch a new iPhone in 2026?", 0.40)
    wrong_date = ExternalMarket("polymarket", "3", "Jensen Huang announced resignation or removal by November 12, 2026?", 0.01)
    match = best_match(target, [bad, wrong_date, good], min_score=0.35)
    assert match is not None and match[0].external_id == "1"
    assert best_match(target, [bad], min_score=0.55) is None

    # Same person, opposite claim: must not match.
    leave = "Will Chuck Schumer stop being Senate Democratic Leader before the end of 2026?"
    become = ExternalMarket("polymarket", "x", "Will Chuck Schumer be the next Senate Majority Leader?", 0.8)
    assert best_match(leave, [become], min_score=0.40) is None

    # War market must not match a soccer "Ukraine win" Polymarket (the Nov 27 live miss).
    war = "Will Ukraine win the Russo-Ukrainian War?"
    soccer = ExternalMarket(
        "polymarket",
        "0xsoccer",
        "Will Ukraine win on 2026-12-01?",
        0.04,
        url="https://polymarket.com/event/wwcquefa-ukr-eng-2026-12-01-ukr",
    )
    assert best_match(war, [soccer], min_score=0.40) is None


def test_ensemble_moves_toward_external_data(store, config):
    # Disable research requirement path; use production-like data weighting.
    config = config.model_copy(update={"strategy": config.strategy.model_copy(update={"require_data_signal": True, "require_research": False})})
    engine = EstimationEngine(store, config)
    market = {"id": "m1", "prob": 0.40, "category": "technology", "question": "Will X happen?", "created_time": time.time(), "total_liquidity": 1000}
    signal = DataSignal(
        market_id="m1", source="polymarket", kind="cross_market", yes_prob=0.15, match_score=0.8,
        external_id="px", external_question="Will X happen by 2026?", liquidity=50_000, as_of=time.time(),
    )
    est = engine.estimate(market, None, data_signal=signal, persist=False)
    assert "data" in est.components
    assert est.prob < 0.40  # pulled toward the cheaper Polymarket price
    assert est.components["data"]["weight"] > 0.3


async def test_data_edge_can_propose_a_trade_without_llm(tmp_path, monkeypatch, manifold):
    from manabot.manifold.models import Market

    config = make_config(tmp_path, monkeypatch, with_llm=False)
    bot = Bot(config, manifold_transport=manifold.transport, source_transport=news_transport(), llm_provider=FakeLLM())
    bot.discovery.upsert_market(Market.model_validate(manifold.markets["m-launch"]), time.time(), detailed=True)
    row = bot.store.one("SELECT * FROM markets WHERE id = ?", ("m-launch",))
    assert row is not None
    signal = DataSignal(
        market_id="m-launch", source="polymarket", kind="cross_market", yes_prob=0.75, match_score=0.85,
        external_id="poly-1", external_question=row["question"], liquidity=20_000, as_of=time.time(),
    )
    bot.data_signals._persist(signal)
    estimate = bot.estimation.estimate(row, None, data_signal=signal)
    state = await bot.portfolio.load("paper")
    proposal, reason = evaluate_entry(row, estimate, state, bot.config)
    assert reason == "" and proposal is not None
    assert proposal.strategy == "data_edge" and proposal.side == "YES"
    await bot.close()


def _poly_handler(request: httpx.Request) -> httpx.Response:
    if "public-search" in str(request.url):
        return httpx.Response(
            200,
            json={
                "events": [
                    {
                        "title": "Jensen Huang",
                        "markets": [
                            {
                                "id": "p1",
                                "conditionId": "c1",
                                "question": "Jensen Huang announced resignation or removal by December 31, 2026?",
                                "outcomePrices": '["0.18", "0.82"]',
                                "outcomes": '["Yes", "No"]',
                                "slug": "jensen-huang-2026",
                                "liquidityNum": 50000,
                                "volume24hr": 12000,
                                "closed": False,
                                "active": True,
                                "endDate": "2027-01-01T00:00:00Z",
                            }
                        ],
                    }
                ]
            },
        )
    if "coinbase.com" in request.url.host:
        return httpx.Response(200, json={"data": {"amount": "72000", "base": "BTC", "currency": "USD"}})
    if "yahoo.com" in request.url.host:
        return httpx.Response(200, json={"chart": {"result": [{"meta": {"regularMarketPrice": 7600}}]}})
    if "kalshi.com" in request.url.host:
        return httpx.Response(200, json={"cursor": "", "events": []})
    return httpx.Response(404, json={"error": "missing"})


async def test_data_engine_matches_polymarket_over_http(tmp_path, monkeypatch):
    from manabot.db.store import Store

    config = make_config(tmp_path, monkeypatch, with_llm=False)
    transport = httpx.MockTransport(_poly_handler)
    store = Store(tmp_path / "data.sqlite3")
    engine = DataSignalEngine(store, config, transport=transport)
    market = {
        "id": "m-jensen",
        "question": "Jensen Huang leave or announce leaving as Nvidia CEO in 2026?",
        "prob": 0.79,
        "close_time": time.time() + 50 * 86400,
        "category": "technology",
    }
    signal = await engine.signal_for(market)
    assert signal is not None
    assert signal.source == "polymarket"
    assert signal.yes_prob == pytest.approx(0.18)
    assert signal.match_score >= 0.35
    assert engine.latest("m-jensen")["external_id"] == signal.external_id
    await engine.close()
    store.close()


async def test_sportsbook_client_averages_and_devigs_odds():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"x-requests-remaining": "42"},
            json=[
                {
                    "id": "evt1",
                    "home_team": "Los Angeles Lakers",
                    "away_team": "Boston Celtics",
                    "commence_time": time.time() + 86400,
                    "bookmakers": [
                        {"markets": [{"key": "h2h", "outcomes": [{"name": "Los Angeles Lakers", "price": 1.9}, {"name": "Boston Celtics", "price": 1.9}]}]},
                        {"markets": [{"key": "h2h", "outcomes": [{"name": "Los Angeles Lakers", "price": 2.0}, {"name": "Boston Celtics", "price": 1.8}]}]},
                    ],
                }
            ],
        )

    client = SportsbookClient("test-key", transport=httpx.MockTransport(handler))
    markets = await client.markets_for_question("Will the Lakers beat the Celtics tonight in the NBA?")
    assert len(markets) == 2
    assert abs(sum(m.yes_prob for m in markets) - 1.0) < 1e-6
    assert client.remaining_requests == 42
    picked = client.match_manifold("Will the Los Angeles Lakers beat the Boston Celtics?", markets)
    assert picked is not None and "Lakers" in picked.details["team"]
    await client.close()


async def test_live_markets_keeps_in_play_and_marks_details():
    now = time.time()

    def handler(request: httpx.Request) -> httpx.Response:
        assert "/upcoming/odds" in str(request.url) or "/sports/upcoming/odds" in str(request.url)
        return httpx.Response(
            200,
            json=[
                {
                    "id": "live1",
                    "sport_key": "basketball_nba",
                    "sport_title": "NBA",
                    "home_team": "Los Angeles Lakers",
                    "away_team": "Boston Celtics",
                    "commence_time": now - 3600,
                    "bookmakers": [
                        {"markets": [{"key": "h2h", "outcomes": [{"name": "Los Angeles Lakers", "price": 1.7}, {"name": "Boston Celtics", "price": 2.2}]}]},
                    ],
                },
                {
                    "id": "pre1",
                    "sport_key": "basketball_nba",
                    "home_team": "Chicago Bulls",
                    "away_team": "Miami Heat",
                    "commence_time": now + 7200,
                    "bookmakers": [
                        {"markets": [{"key": "h2h", "outcomes": [{"name": "Chicago Bulls", "price": 1.9}, {"name": "Miami Heat", "price": 1.9}]}]},
                    ],
                },
            ],
        )

    client = SportsbookClient("test-key", transport=httpx.MockTransport(handler), live_ttl=1)
    live = await client.live_markets(now=now)
    assert len(live) == 2  # both sides of the in-play game
    assert all((m.details or {}).get("in_play") for m in live)
    assert all("Lakers" in m.question or "Celtics" in m.question for m in live)
    with_upcoming = await client.live_markets(include_upcoming=True, now=now)
    assert len(with_upcoming) == 4
    await client.close()


def test_moneyline_compatible_rejects_spreads():
    from manabot.data.sports_match import is_moneyline_compatible

    assert is_moneyline_compatible("Will the Los Angeles Lakers beat the Boston Celtics?")
    assert is_moneyline_compatible("Will Detroit Lions win vs New England Patriots?")
    assert not is_moneyline_compatible("NFL Week 10: Will Buffalo Bills beat New York Jets by 8 or more points?")
    assert not is_moneyline_compatible("Will the over/under go over 49.5?")
    assert not is_moneyline_compatible("Will Patrick Mahomes throw for 300+ yards?")


async def test_espn_live_markets_use_win_probability():
    from manabot.data.espn import EspnClient

    now = time.time()
    event_id = "401909976"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/scoreboard"):
            return httpx.Response(
                200,
                json={
                    "events": [
                        {
                            "id": event_id,
                            "date": "2026-11-13T01:00:00Z",
                            "shortName": "BOS @ LAL",
                            "status": {"type": {"state": "in"}},
                            "competitions": [
                                {
                                    "competitors": [
                                        {"homeAway": "home", "score": "88", "team": {"displayName": "Los Angeles Lakers"}},
                                        {"homeAway": "away", "score": "90", "team": {"displayName": "Boston Celtics"}},
                                    ]
                                }
                            ],
                        }
                    ]
                },
            )
        if "summary" in url:
            return httpx.Response(
                200,
                json={
                    "winprobability": [
                        {"homeWinPercentage": 0.42, "playId": "1"},
                        {"homeWinPercentage": 0.61, "playId": "2"},
                    ],
                    "header": {"competitions": [{"competitors": [], "status": {"type": {"state": "in"}}}]},
                },
            )
        return httpx.Response(404)

    client = EspnClient(transport=httpx.MockTransport(handler), ttl=0.1, leagues=[("basketball", "nba", "NBA")])
    markets = await client.live_markets(now=now)
    assert len(markets) == 2
    home = next(m for m in markets if m.details["team"] == "Los Angeles Lakers")
    assert home.yes_prob == pytest.approx(0.61)
    assert home.details["prob_source"] == "espn_win_probability"
    assert home.details["in_play"] is True
    wp, meta = await client.win_probability("basketball", "nba", event_id, force=True)
    assert wp == pytest.approx(0.61)
    assert meta["win_probability_points"] == 2
    await client.close()


async def test_live_sports_signal_allows_short_horizon(store, config):
    config = config.model_copy(
        update={
            "data": config.data.model_copy(update={"live_games_enabled": True, "live_games_min_horizon_hours": 0.05}),
            "strategy": config.strategy.model_copy(update={"require_data_signal": True, "require_research": False, "min_horizon_hours": 12}),
        }
    )
    engine = EstimationEngine(store, config)
    market = {
        "id": "m-game",
        "prob": 0.55,
        "category": "sports",
        "question": "Will the Los Angeles Lakers beat the Boston Celtics?",
        "created_time": time.time(),
        "close_time": time.time() + 2 * 3600,
        "total_liquidity": 2000,
        "pool_yes": 1000,
        "pool_no": 1000,
        "p": 0.5,
    }
    signal = DataSignal(
        market_id="m-game", source="sportsbook", kind="live_sports", yes_prob=0.72, match_score=0.85,
        external_id="evt:Lakers", external_question="Will Los Angeles Lakers beat Boston Celtics?",
        as_of=time.time(), details={"in_play": True, "team": "Los Angeles Lakers", "opponent": "Boston Celtics"},
    )
    est = engine.estimate(market, None, data_signal=signal, persist=False)
    from manabot.portfolio.state import PortfolioState

    state = PortfolioState(mode="paper", ts=time.time(), balance=10_000, positions=[], peak_net_worth=10_000, day_start_net_worth=10_000)
    # Fake pools for sizing — PortfolioState may need more fields; use evaluate via bot-less path
    proposal, reason = evaluate_entry(market, est, state, config)
    assert reason == "" and proposal is not None
    assert proposal.details.get("data_source") == "sportsbook" or est.components["data"]["kind"] == "live_sports"


def test_policy_exit_sells_oversized_bot_inventory(store, config):
    """Research inventory rule: flatten legacy bets larger than current max_order_mana."""
    config = config.model_copy(
        update={
            "risk": config.risk.model_copy(update={"max_order_mana": 150.0}),
            "strategy": config.strategy.model_copy(
                update={"force_exit_policy_violations": True, "oversized_exit_multiple": 1.25, "require_data_signal": True}
            ),
        }
    )
    market = {
        "id": "ukraine",
        "prob": 0.30,
        "category": "world_events",
        "question": "Will Ukraine win the Russo-Ukrainian War?",
        "close_time": time.time() + 20 * 86400,
        "pool_yes": 5000.0,
        "pool_no": 5000.0,
        "p": 0.5,
    }
    position = PositionView(
        market_id="ukraine", question=market["question"], side="NO", shares=5000.0,
        cost_basis=3573.0, value=3500.0, price=0.70, source="bot", category="world_events",
    )
    est = EstimationEngine(store, config).estimate(market, None, persist=False)
    signal = evaluate_exit(position, market, est, config)
    assert signal is not None and signal.kind == "sell" and signal.reason == "policy_oversized"
