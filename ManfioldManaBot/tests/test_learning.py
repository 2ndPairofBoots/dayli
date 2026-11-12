import json
import time

import numpy as np
import pytest

from manabot.bot import Bot
from manabot.estimation.ensemble import DEFAULT_ENSEMBLE

from .conftest import FakeManifold


async def _traded(bot: Bot) -> dict:
    await bot.run_cycle()
    position = bot.store.one("SELECT * FROM positions WHERE mode = 'paper' AND market_id = 'm-launch'")
    assert position and position["status"] == "open"
    return position


async def test_winning_resolution_settles_the_paper_position_and_scores_the_forecast(bot: Bot, manifold: FakeManifold):
    position = await _traded(bot)
    before = (await bot.portfolio.load("paper")).balance
    manifold.resolve("m-launch", "YES")
    assert await bot.learning.check_resolutions() == 1

    after = await bot.portfolio.load("paper")
    assert after.position("m-launch") is None
    assert after.balance == pytest.approx(before + position["shares"])  # each YES share pays 1
    settled = bot.store.one("SELECT * FROM positions WHERE market_id = 'm-launch'")
    assert settled["status"] == "resolved" and settled["realized_pnl"] == pytest.approx(position["shares"] - position["cost_basis"])

    row = bot.store.one("SELECT * FROM resolutions WHERE market_id = 'm-launch'")
    assert row["resolution"] == "YES" and row["outcome"] == 1.0
    review = json.loads(row["review"])
    assert review["verdict"] == "win" and review["beat_market"] is True and review["brier_ours"] < review["brier_market"]

    # recording is idempotent: nothing is paid twice
    assert await bot.learning.check_resolutions() == 0
    assert (await bot.portfolio.load("paper")).balance == pytest.approx(after.balance)


async def test_losing_resolution_is_attributed_not_hidden(bot: Bot, manifold: FakeManifold):
    position = await _traded(bot)
    before = (await bot.portfolio.load("paper")).balance
    manifold.resolve("m-launch", "NO")
    await bot.learning.check_resolutions()
    assert (await bot.portfolio.load("paper")).balance == pytest.approx(before)  # YES shares pay nothing
    settled = bot.store.one("SELECT * FROM positions WHERE market_id = 'm-launch'")
    assert settled["realized_pnl"] == pytest.approx(-position["cost_basis"])
    review = json.loads(bot.store.one("SELECT review FROM resolutions WHERE market_id = 'm-launch'")["review"])
    assert review["verdict"].startswith("loss_") and review["beat_market"] is False

    report = bot.learning.trading_report("paper")
    assert report["closed"]["n"] == 1 and report["closed"]["pnl"] < 0 and report["closed"]["roi"] == pytest.approx(-1.0)
    assert "too few" in report["verdict"]  # one trade proves nothing, and the report says so


async def test_cancelled_market_refunds_the_stake_and_is_not_scored(bot: Bot, manifold: FakeManifold):
    position = await _traded(bot)
    before = (await bot.portfolio.load("paper")).balance
    manifold.resolve("m-launch", "CANCEL")
    await bot.learning.check_resolutions()
    assert (await bot.portfolio.load("paper")).balance == pytest.approx(before + position["cost_basis"])
    row = bot.store.one("SELECT * FROM resolutions WHERE market_id = 'm-launch'")
    assert row["outcome"] is None and json.loads(row["review"])["verdict"] == "not_scored"
    assert bot.learning.forecast_report()["overall"]["n"] == 0


async def test_forecast_report_benchmarks_against_the_market_price(bot: Bot, manifold: FakeManifold):
    await _traded(bot)
    manifold.resolve("m-launch", "YES")
    manifold.resolve("m-ipo", "NO")
    await bot.learning.check_resolutions()
    report = bot.learning.forecast_report()
    overall = report["overall"]
    assert overall["n"] == 2
    assert {"brier_ours", "brier_market", "log_loss_ours", "log_loss_market", "brier_diff"} <= overall.keys()
    assert overall["verdict"] == "not enough resolved markets to tell"
    assert set(report["by_tier"]) == {"1", "2"} and sum(b["n"] for b in report["calibration"]) == 2


def _seed_resolved(bot: Bot, n: int, *, llm_skill: float, seed: int = 0) -> None:
    """Resolved researched markets where the LLM's number carries `llm_skill` of the truth."""
    rng = np.random.default_rng(seed)
    now = time.time()
    for i in range(n):
        truth = float(rng.uniform(0.1, 0.9))
        market_prob = float(np.clip(truth + rng.normal(0, 0.15), 0.05, 0.95))
        llm_prob = float(np.clip(llm_skill * truth + (1 - llm_skill) * market_prob + rng.normal(0, 0.03), 0.03, 0.97))
        outcome = float(rng.random() < truth)
        mid = f"seed-{seed}-{i}"
        rid = bot.store.insert("research", {"market_id": mid, "ts": now - 86400, "tier": 2, "input_hash": mid, "expires_ts": now, "prob": llm_prob, "evidence_quality": 0.8})
        bot.store.insert(
            "estimates",
            {"market_id": mid, "ts": now - 86400, "market_prob": market_prob, "prob": market_prob, "prob_low": 0.0, "prob_high": 1.0, "sigma": 0.1, "research_id": rid, "research_tier": 2},
        )
        bot.store.insert("resolutions", {"market_id": mid, "resolution": "YES" if outcome else "NO", "outcome": outcome, "recorded_ts": now})


async def test_weight_proposal_needs_enough_resolved_markets(bot: Bot):
    _seed_resolved(bot, 12, llm_skill=0.9)
    result = bot.learning.propose_ensemble_weights("alex")
    assert result["proposed"] is False and "40 needed" in result["reason"]
    assert bot.estimation.registry.list("ensemble") == []


async def test_weight_proposal_is_a_candidate_until_a_human_activates_it_and_can_be_rolled_back(bot: Bot):
    _seed_resolved(bot, 300, llm_skill=0.9)
    before = bot.estimation.ensemble_params()
    result = bot.learning.propose_ensemble_weights("alex")
    assert result["proposed"] is True
    version = result["version"]
    candidate = bot.estimation.registry.get(version)
    assert candidate["status"] == "candidate" and candidate["metrics"]["in_sample"] is True

    # Nothing changes until someone activates it.
    assert bot.estimation.registry.active("ensemble") is None
    assert bot.estimation.ensemble_params() == before

    tier2 = result["metrics"]["tiers"]["2"]
    old = DEFAULT_ENSEMBLE["w_llm"]["2"]
    # A skilful model earns more weight, but the move is damped toward the old value.
    assert tier2["best_fit_weight"] > old
    assert old < tier2["proposed_weight"] < tier2["best_fit_weight"] <= tier2["lowest_loss_weight"]
    assert tier2["log_loss_lowest"] <= tier2["log_loss_at_best_fit"] < tier2["log_loss_market_only"]

    bot.estimation.registry.activate(version, "alex")
    active_version, params = bot.estimation.ensemble_params()
    assert active_version == version and params["w_llm"]["2"] == tier2["proposed_weight"]
    bot.estimation.registry.rollback("ensemble", "alex")
    assert bot.estimation.ensemble_params() == before
    actions = [r["action"] for r in bot.store.query("SELECT action FROM audit_log ORDER BY id")]
    assert any(a.startswith("model.") for a in actions)


async def test_an_unhelpful_model_does_not_earn_more_weight(bot: Bot):
    _seed_resolved(bot, 300, llm_skill=0.0, seed=4)  # the LLM just echoes the market with noise
    result = bot.learning.propose_ensemble_weights("alex")
    assert result["proposed"] is True
    tier2 = result["metrics"]["tiers"]["2"]
    # Research that has shown nothing loses weight; it does not drift to wherever the noise points.
    assert tier2["proposed_weight"] < DEFAULT_ENSEMBLE["w_llm"]["2"]
