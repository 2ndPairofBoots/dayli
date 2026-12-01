import time

import pytest

from manabot.discovery.categorize import categorize
from manabot.discovery.engine import DiscoveryEngine, cluster_markets, eligibility
from manabot.manifold.client import ManifoldClient

from .conftest import FakeManifold


def _row(**overrides):
    now = time.time()
    row = {
        "id": "m1", "question": "Will OpenAI release GPT-6 before July 2027?", "outcome_type": "BINARY", "mechanism": "cpmm-1", "token": "MANA",
        "is_resolved": 0, "close_time": now + 30 * 86400, "prob": 0.4, "pool_yes": 1200.0, "pool_no": 800.0, "p": 0.5,
        "total_liquidity": 1000.0, "unique_bettors": 30, "volume": 4000.0, "creator_id": "c1", "creator_username": "someone",
        "category": "ai", "group_slugs": "[]", "description": "Resolves per the official announcement.",
    }
    row.update(overrides)
    return row


def test_a_normal_market_is_eligible(config):
    assert eligibility(_row(), config, time.time()) is None


@pytest.mark.parametrize(
    "overrides,reason",
    [
        ({"outcome_type": "MULTIPLE_CHOICE", "mechanism": "cpmm-multi-1"}, "unsupported_mechanism"),
        ({"mechanism": "perp-1"}, "unsupported_mechanism"),
        ({"token": "CASH"}, "not_mana"),
        ({"is_resolved": 1}, "resolved"),
        ({"close_time": time.time() - 10}, "closed"),
        ({"close_time": time.time() + 3600}, "closing_too_soon"),
        ({"close_time": time.time() + 5 * 365 * 86400}, "too_far_out"),
        ({"pool_yes": None}, "no_pool_data"),
        ({"prob": 0.01}, "extreme_price"),
        ({"prob": 0.99}, "extreme_price"),
        ({"total_liquidity": 50.0}, "low_liquidity"),
        ({"unique_bettors": 2}, "few_traders"),
        ({"volume": 10.0}, "low_volume"),
        ({"creator_id": "me"}, "own_market"),
        ({"category": "personal"}, "personal_market"),
        ({"question": "Will this market get 100 traders?"}, "self_referential"),
        ({"question": "Daily coinflip #812"}, "self_referential"),
        ({"group_slugs": '["gambling"]'}, "excluded_topic"),
        ({"group_slugs": '["dailycoinflip-2026"]'}, "excluded_topic"),
        ({"description": "I will resolve this at my sole discretion."}, "subjective_resolution"),
    ],
)
def test_ineligible_markets_are_rejected_with_a_reason(config, overrides, reason):
    assert eligibility(_row(**overrides), config, time.time(), own_user_id="me") == reason


def test_similar_slug_is_not_excluded_by_accident(config):
    assert eligibility(_row(group_slugs='["gamblingpolicy", "ai"]'), config, time.time()) is None


def test_clustering_groups_markets_about_the_same_event():
    questions = {
        "a": "Will Nectome preserve a human brain by 2030?",
        "b": "Will Nectome preserve a human brain by 2028?",
        "c": "Will the Lakers win the 2027 NBA championship?",
        "d": "Will the Celtics win the 2027 NBA championship?",
        "e": "Will Bitcoin close above $150k in 2027?",
    }
    clusters = cluster_markets(questions)
    assert clusters["a"] == clusters["b"]
    assert clusters["a"] != clusters["e"]
    assert clusters["c"] != clusters["e"]


@pytest.mark.parametrize(
    "question,expected",
    [
        ("Will OpenAI release GPT-6 before July 2027?", "ai"),
        ("Will Bitcoin close above $150k in 2027?", "crypto"),
        ("Will the Lakers win the NBA championship?", "sports"),
        ("Will the Democrats win the 2028 presidential election?", "politics"),
    ],
)
def test_categorize(question, expected):
    assert categorize(question) == expected


async def test_scan_stores_markets_and_marks_eligibility(config, store, manifold: FakeManifold):
    client = ManifoldClient("test-key", transport=manifold.transport)
    engine = DiscoveryEngine(store, client, config)
    result = await engine.scan()
    assert result.fetched == 3
    rows = {r["id"]: r for r in store.query("SELECT * FROM markets")}
    assert rows["m-launch"]["eligible"] == 1 and rows["m-ipo"]["eligible"] == 1
    assert rows["m-thin"]["eligible"] == 0 and rows["m-thin"]["ineligible_reason"] == "low_liquidity"
    assert rows["m-launch"]["has_details"] == 1  # top candidates are hydrated with description and topics
    assert [m["id"] for m in engine.research_queue()] and "m-thin" not in [m["id"] for m in engine.research_queue()]
    assert manifold.posts == []
    await client.close()
