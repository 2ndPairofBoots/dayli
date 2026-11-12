"""Concentration, correlation and stress testing for the current portfolio.

This is measurement for the operator and the dashboard. The hard limits live in
``risk.manager``; nothing here can loosen them.

What can be lost
----------------
Every position the bot opens is a long holding of YES or NO shares in a binary
CPMM market. A share pays between 0 and 1 mana, so the worst case for a position
is that its current value goes to zero. That is *more* than the amount originally
staked when the position has gained since entry, which is why the scenarios below
are measured from current value and not from cost. Loans taken against a position
stay owed whatever happens and are already netted out of net worth.

Correlation
-----------
There is no history of joint resolutions to estimate correlations from, so they are
assumed, deliberately on the high side:

- same event cluster (near-identical questions): 0.80
- same category: 0.25
- anything else: 0.05

Text similarity cannot tell whether two related positions win together or hedge
each other ("Will A win?" and "Will B win?" are similar questions with opposite
outcomes), so every correlation is treated as positive between *losses*. That
overstates risk for a portfolio that really is hedged and never understates it.

Win probabilities in the simulation are the current market prices, not the bot's
own estimates. Using the bot's estimates would bake the assumption that the bot is
right into the measure of what happens when it is wrong.
"""
from __future__ import annotations

from collections import defaultdict
from statistics import NormalDist
from typing import Any

import numpy as np

from .state import PortfolioState, PositionView

RHO_CLUSTER = 0.80
RHO_CATEGORY = 0.25
RHO_BASE = 0.05
PRICE_SHOCKS = (0.10, 0.20)


def pair_correlation(a: PositionView, b: PositionView) -> float:
    """Assumed correlation between the losses of two positions."""
    if a.market_id == b.market_id:
        return 1.0
    if (a.cluster_id or a.market_id) == (b.cluster_id or b.market_id):
        return RHO_CLUSTER
    if a.category == b.category:
        return RHO_CATEGORY
    return RHO_BASE


def concentration(state: PortfolioState) -> dict[str, Any]:
    """How unevenly the capital at risk is spread."""
    positions = [p for p in state.positions if p.at_risk > 0]
    total = sum(p.at_risk for p in positions)
    if total <= 0:
        return {"positions": 0, "at_risk": 0.0, "effective_positions": 0.0, "effective_independent_bets": 0.0, "top_market": None, "top_cluster": None, "top_category": None}
    weights = np.array([p.at_risk / total for p in positions])

    def top(attr: str) -> dict[str, Any]:
        groups: dict[str, float] = defaultdict(float)
        for p in positions:
            groups[getattr(p, attr) or p.market_id] += p.at_risk
        name, amount = max(groups.items(), key=lambda kv: kv[1])
        return {"name": name, "at_risk": round(amount, 2), "share_of_at_risk": amount / total, "share_of_net_worth": amount / state.net_worth if state.net_worth > 0 else None}

    corr = np.array([[pair_correlation(a, b) for b in positions] for a in positions])
    return {
        "positions": len(positions),
        "at_risk": round(total, 2),
        # 1 / Herfindahl index: the number of equal-sized positions with the same concentration.
        "effective_positions": float(1.0 / np.sum(weights**2)),
        # The same, after counting correlated positions as partly the same bet.
        "effective_independent_bets": float(1.0 / (weights @ corr @ weights)),
        "top_market": top("market_id"),
        "top_cluster": top("cluster_id"),
        "top_category": top("category"),
    }


def scenarios(state: PortfolioState) -> list[dict[str, Any]]:
    """Deterministic what-ifs. Losses are in mana and as a fraction of net worth."""
    positions = [p for p in state.positions if p.at_risk > 0]
    nw = state.net_worth
    out: list[dict[str, Any]] = []

    def add(name: str, loss: float, detail: str = "") -> None:
        out.append({"scenario": name, "loss": round(loss, 2), "loss_frac": loss / nw if nw > 0 else None, "detail": detail})

    if not positions:
        return out
    add("Every open position resolves against us", sum(p.at_risk for p in positions), f"{len(positions)} positions")
    for attr, label in (("cluster_id", "event cluster"), ("category", "category")):
        groups: dict[str, list[PositionView]] = defaultdict(list)
        for p in positions:
            groups[getattr(p, attr) or p.market_id].append(p)
        name, members = max(groups.items(), key=lambda kv: sum(p.at_risk for p in kv[1]))
        add(f"Largest {label} resolves against us", sum(p.at_risk for p in members), f"{name} ({len(members)} positions)")
    largest = sorted(positions, key=lambda p: -p.at_risk)[:3]
    add(f"The {len(largest)} largest positions resolve against us", sum(p.at_risk for p in largest), "; ".join(p.question[:50] for p in largest))
    for shock in PRICE_SHOCKS:
        # Mark-to-market only: every held side reprices lower by `shock`, floored at zero.
        loss = sum(p.shares * min(p.price, shock) for p in positions)
        add(f"Every held side reprices {shock * 100:.0f} points lower", loss, "mark-to-market, nothing resolves")
    return out


def monte_carlo(state: PortfolioState, *, sims: int = 20_000, seed: int = 7) -> dict[str, Any]:
    """Distribution of profit and loss if every open position ran to resolution.

    A Gaussian copula with one shared factor, one factor per category and one per
    event cluster reproduces the correlations in the module docstring. Returns the
    change in net worth relative to today's mark-to-market value.
    """
    positions = [p for p in state.positions if p.at_risk > 0 and p.binary]
    nw = state.net_worth
    if not positions or nw <= 0:
        return {"sims": 0, "positions": len(positions)}
    rng = np.random.default_rng(seed)
    n = len(positions)
    inv = NormalDist().inv_cdf
    win_p = np.clip(np.array([p.price for p in positions]), 0.005, 0.995)
    threshold = np.array([inv(float(q)) for q in win_p])
    shares = np.array([p.shares for p in positions])
    value = np.array([p.value for p in positions])

    cats = {c: i for i, c in enumerate(sorted({p.category for p in positions}))}
    clusters = {c: i for i, c in enumerate(sorted({p.cluster_id or p.market_id for p in positions}))}
    cat_idx = np.array([cats[p.category] for p in positions])
    clu_idx = np.array([clusters[p.cluster_id or p.market_id] for p in positions])

    shared = rng.standard_normal((sims, 1))
    by_cat = rng.standard_normal((sims, len(cats)))[:, cat_idx]
    by_cluster = rng.standard_normal((sims, len(clusters)))[:, clu_idx]
    own = rng.standard_normal((sims, n))
    latent = (
        np.sqrt(RHO_BASE) * shared
        + np.sqrt(RHO_CATEGORY - RHO_BASE) * by_cat
        + np.sqrt(RHO_CLUSTER - RHO_CATEGORY) * by_cluster
        + np.sqrt(1.0 - RHO_CLUSTER) * own
    )
    wins = latent < threshold  # each position wins with exactly its market-implied probability
    pnl = (wins * shares).sum(axis=1) - value.sum()

    def tail(level: float) -> tuple[float, float]:
        cutoff = float(np.percentile(pnl, (1 - level) * 100))
        worse = pnl[pnl <= cutoff]
        return -cutoff, -float(worse.mean()) if len(worse) else -cutoff

    var95, cvar95 = tail(0.95)
    var99, cvar99 = tail(0.99)
    return {
        "sims": sims,
        "positions": n,
        "mean_pnl": float(pnl.mean()),  # close to zero by construction: prices are taken as fair
        "std_pnl": float(pnl.std()),
        "var_95": var95, "cvar_95": cvar95, "var_99": var99, "cvar_99": cvar99,
        "var_95_frac": var95 / nw, "cvar_95_frac": cvar95 / nw, "var_99_frac": var99 / nw, "cvar_99_frac": cvar99 / nw,
        "prob_loss_over_5pct": float(np.mean(pnl < -0.05 * nw)),
        "prob_loss_over_10pct": float(np.mean(pnl < -0.10 * nw)),
        "worst_simulated": float(-pnl.min()),
        "percentiles": {str(q): float(np.percentile(pnl, q)) for q in (1, 5, 25, 50, 75, 95, 99)},
    }


def stress_report(state: PortfolioState, *, sims: int = 20_000, seed: int = 7) -> dict[str, Any]:
    return {
        "mode": state.mode,
        "net_worth": round(state.net_worth, 2),
        "balance": round(state.balance, 2),
        "loans": round(state.loans, 2),
        "concentration": concentration(state),
        "scenarios": scenarios(state),
        "monte_carlo": monte_carlo(state, sims=sims, seed=seed),
        "assumptions": {
            "correlation_same_cluster": RHO_CLUSTER, "correlation_same_category": RHO_CATEGORY, "correlation_other": RHO_BASE,
            "win_probabilities": "current market prices",
            "horizon": "every open position runs to resolution",
            "note": "Correlations are assumed, not estimated, and are treated as positive between losses.",
        },
    }
