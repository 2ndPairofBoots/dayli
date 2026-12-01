import time

import numpy as np
import pytest

from manabot.portfolio.state import PortfolioState, PositionView
from manabot.portfolio.stress import RHO_BASE, RHO_CATEGORY, RHO_CLUSTER, concentration, monte_carlo, pair_correlation, scenarios, stress_report


def _pos(market_id, value, *, price=0.5, category="tech", cluster="", cost=None) -> PositionView:
    return PositionView(
        market_id=market_id, question=f"Question {market_id}?", side="YES", shares=value / price, cost_basis=value if cost is None else cost,
        value=value, price=price, category=category, cluster_id=cluster or market_id,
    )


def _state(positions, balance=9_000.0) -> PortfolioState:
    return PortfolioState(mode="paper", ts=time.time(), balance=balance, positions=positions)


def test_pair_correlation_follows_cluster_then_category():
    a = _pos("a", 100, cluster="event-1")
    assert pair_correlation(a, _pos("b", 100, cluster="event-1")) == RHO_CLUSTER
    assert pair_correlation(a, _pos("c", 100)) == RHO_CATEGORY
    assert pair_correlation(a, _pos("d", 100, category="politics")) == RHO_BASE
    assert pair_correlation(a, a) == 1.0


def test_empty_portfolio_reports_nothing_at_risk():
    report = stress_report(_state([]))
    assert report["concentration"]["positions"] == 0 and report["scenarios"] == [] and report["monte_carlo"]["sims"] == 0


def test_live_portfolio_uses_manifold_reported_net_worth_and_investment():
    """Dashboard NW / at-risk should match Manifold balance + investmentValue (loans already netted)."""
    positions = [_pos("m1", 900, cost=800), _pos("m2", 200, cost=150)]  # gross marks != Manifold investment
    state = PortfolioState(
        mode="live", ts=time.time(), balance=12_400.0, positions=positions, loans=400.0,
        open_order_commitment=10.0, reported_net_worth=13_045.0, investment_value=644.0,
    )
    assert state.net_worth == pytest.approx(13_045.0)
    assert state.at_risk == pytest.approx(654.0)  # investmentValue + resting orders
    assert state.invested == pytest.approx(644.0)
    # Without Manifold fields, fall back to local marks − loans
    paper = PortfolioState(mode="paper", ts=time.time(), balance=12_400.0, positions=positions, loans=400.0)
    assert paper.net_worth == pytest.approx(12_400.0 + 1_100.0 - 400.0)


def test_concentration_counts_correlated_positions_as_fewer_bets():
    spread = _state([_pos(f"m{i}", 100, category=f"c{i}") for i in range(10)])
    clustered = _state([_pos(f"m{i}", 100, cluster="one-event") for i in range(10)])
    assert concentration(spread)["effective_positions"] == pytest.approx(10)
    assert concentration(clustered)["effective_positions"] == pytest.approx(10)
    assert concentration(spread)["effective_independent_bets"] > 6
    assert concentration(clustered)["effective_independent_bets"] < 1.5
    top = concentration(clustered)["top_cluster"]
    assert top["name"] == "one-event" and top["share_of_at_risk"] == pytest.approx(1.0)


def test_worst_case_is_current_value_not_original_stake():
    # Bought for 100, now worth 300: 300 is what can still be lost.
    winner = _pos("w", 300, price=0.9, cost=100)
    rows = {s["scenario"]: s for s in scenarios(_state([winner, _pos("x", 50, category="politics")]))}
    assert rows["Every open position resolves against us"]["loss"] == pytest.approx(350)
    assert rows["Largest category resolves against us"]["loss"] == pytest.approx(300)
    # a 10-point repricing costs shares * 0.10
    assert rows["Every held side reprices 10 points lower"]["loss"] == pytest.approx(winner.shares * 0.10 + 100 * 0.10, abs=0.01)


def test_price_shock_cannot_take_a_position_below_zero():
    cheap = _pos("c", 20, price=0.05)  # 400 shares at 5%
    rows = {s["scenario"]: s for s in scenarios(_state([cheap]))}
    assert rows["Every held side reprices 20 points lower"]["loss"] == pytest.approx(20)


def test_monte_carlo_is_fair_at_market_prices_and_bounded_by_total_value():
    positions = [_pos(f"m{i}", 100, price=0.3 + 0.05 * i, category=f"c{i % 3}") for i in range(8)]
    result = monte_carlo(_state(positions), sims=40_000)
    assert abs(result["mean_pnl"]) < 0.03 * 800  # prices are treated as fair, so no expected gain or loss
    assert result["worst_simulated"] <= 800 + 1e-6
    assert 0 < result["var_95"] <= result["cvar_95"] <= result["var_99"] + 800
    assert result["var_95"] <= result["var_99"] <= result["cvar_99"] <= 800 + 1e-6


def test_correlated_portfolio_has_a_fatter_tail_than_a_diversified_one():
    diversified = _state([_pos(f"m{i}", 100, category=f"c{i}") for i in range(12)])
    clustered = _state([_pos(f"m{i}", 100, cluster="one-event") for i in range(12)])
    a, b = monte_carlo(diversified), monte_carlo(clustered)
    assert b["cvar_95"] > a["cvar_95"] * 1.3
    assert b["std_pnl"] > a["std_pnl"] * 1.5


def test_simulated_correlation_matches_the_assumption():
    # Two same-cluster positions of 200 shares each at 50%. Outcomes are +200 (both win), 0, or -200 (both lose).
    # Under a Gaussian copula with correlation rho, P(both lose) = 1/4 + asin(rho) / (2 pi), and the same for both winning.
    state = _state([_pos("a", 100, cluster="e"), _pos("b", 100, cluster="e")])
    result = monte_carlo(state, sims=200_000, seed=1)
    p_both = 0.25 + np.arcsin(RHO_CLUSTER) / (2 * np.pi)
    assert result["std_pnl"] == pytest.approx(200 * np.sqrt(2 * p_both), rel=0.01)
    # Independent positions would give 200 * sqrt(0.5); the assumed correlation must widen that.
    assert result["std_pnl"] > 200 * np.sqrt(0.5) * 1.2
