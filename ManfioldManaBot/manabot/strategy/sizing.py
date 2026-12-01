"""Expected value and position sizing. Pure functions: no I/O, no database.

The live strategy and the backtester both call :func:`size_entry`, so a backtest
exercises the same arithmetic that sizes real orders.

Vocabulary, for a share of the side being bought (it pays 1 if that side wins):

* ``price``   current market price of the side (probability for YES, 1-probability for NO)
* ``p_side``  our probability that the side wins
* ``p_cons``  ``p_side - z*sigma``: the estimate marked down for its own uncertainty
* ``avg``     average price actually paid after slippage
* EV per mana staked = ``p/avg - 1``

Kelly for a binary share bought at ``price``: ``f* = (p - price) / (1 - price)``.
It is computed from ``p_cons``, then multiplied by a fraction well below 1, then
capped. Full Kelly on an estimate that is even slightly overconfident loses money
quickly, and nothing here is certain enough to justify it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Sequence

from ..manifold.cpmm import BookOrder, Pool, max_buy_for_impact, simulate_buy


@dataclass(frozen=True)
class SizingParams:
    min_edge: float = 0.06
    uncertainty_z: float = 1.0
    min_ev_per_mana: float = 0.05
    hurdle_annual_return: float = 0.15
    min_price: float = 0.03
    max_price: float = 0.97
    max_price_impact: float = 0.04
    kelly_multiplier: float = 0.25
    max_order_mana: float = 250.0
    min_order_mana: float = 5.0
    max_position_frac: float = 0.05
    fee_rate: float = 0.0
    no_trade_band: float = 0.0  # extra edge required (adverse selection / friction)
    kelly_scale: float = 1.0  # match/category haircut on top of kelly_multiplier


@dataclass
class Sizing:
    ok: bool
    reason: str = ""
    side: str = ""
    price: float = 0.0
    p_side: float = 0.0
    p_cons: float = 0.0
    edge: float = 0.0
    edge_cons: float = 0.0
    kelly_fraction: float = 0.0  # fraction of bankroll actually proposed (after the multiplier)
    amount: float = 0.0
    shares: float = 0.0
    avg_price: float = 0.0
    prob_after: float = 0.0
    ev_per_mana: float = 0.0
    ev_conservative: float = 0.0
    annualized_ev: float | None = None
    max_side_price: float = 0.0  # highest price of the side worth paying at the margin
    limits: list[str] = field(default_factory=list)  # which caps bound the size

    @property
    def expected_profit(self) -> float:
        return self.amount * self.ev_per_mana


def kelly_fraction(p: float, price: float) -> float:
    """Full-Kelly fraction of bankroll for a share costing ``price`` that wins with probability ``p``."""
    if not 0 < price < 1:
        return 0.0
    return max(0.0, (p - price) / (1 - price))


def size_entry(
    *,
    p_yes: float,
    sigma: float,
    pool: Pool,
    bankroll: float,
    params: SizingParams,
    horizon_days: float | None = None,
    book: Sequence[BookOrder] = (),
    exclude_user: str | None = None,
    max_amount: float | None = None,
) -> Sizing:
    """Decide whether to buy, which side, and how much.

    ``bankroll`` is net worth. ``horizon_days`` (time until the market is expected to
    resolve) enables the opportunity-cost hurdle; pass None to skip it.
    """
    market_prob = pool.prob
    side = "YES" if p_yes >= market_prob else "NO"
    price = market_prob if side == "YES" else 1 - market_prob
    p_side = p_yes if side == "YES" else 1 - p_yes
    p_cons = p_side - params.uncertainty_z * sigma
    out = Sizing(ok=False, side=side, price=price, p_side=p_side, p_cons=p_cons, edge=p_side - price, edge_cons=p_cons - price)

    if not params.min_price <= price <= params.max_price:
        out.reason = "price_out_of_range"
        return out
    required_edge = params.min_edge + max(0.0, params.no_trade_band)
    if out.edge < required_edge:
        out.reason = "edge_below_minimum" if out.edge < params.min_edge else "inside_no_trade_band"
        return out
    if out.edge_cons <= 0:
        out.reason = "edge_within_uncertainty"
        return out
    if bankroll <= 0:
        out.reason = "no_bankroll"
        return out
    # Highest price at which one more mana still clears the minimum conservative EV...
    worth = p_cons / (1 + params.min_ev_per_mana)
    if worth <= price:
        out.reason = "ev_below_minimum"
        return out
    # ...rounded toward the market to a whole percent, because that is the only kind of
    # limit price Manifold accepts. Sizing against the unrounded figure would plan a
    # fill that the order's own limit then cuts short.
    if side == "YES":
        out.max_side_price = math.floor(worth * 100 + 1e-9) / 100
    else:
        out.max_side_price = 1 - math.ceil((1 - worth) * 100 - 1e-9) / 100
    if out.max_side_price <= price + 1e-9:
        out.reason = "no_room_below_limit_price"
        return out

    full_kelly = kelly_fraction(p_cons, price)
    scale = max(0.0, min(1.0, params.kelly_scale))
    amount = full_kelly * params.kelly_multiplier * scale * bankroll
    out.limits.append("kelly" if scale >= 0.999 else "kelly_scaled")

    def cap(value: float, name: str) -> None:
        nonlocal amount
        if value < amount:
            amount = value
            out.limits.append(name)

    cap(params.max_position_frac * bankroll, "max_position")
    cap(params.max_order_mana, "max_order")
    # Stop buying where the marginal mana no longer clears the minimum EV, and never
    # move the price more than allowed.
    stop = out.max_side_price if side == "YES" else 1 - out.max_side_price
    cap(max_buy_for_impact(pool, side, params.max_price_impact, stop_prob=stop), "price_impact")
    if max_amount is not None:
        cap(max(0.0, max_amount), "caller_limit")

    amount = float(int(amount))  # whole mana
    if amount < params.min_order_mana:
        lim = out.limits[-1] if out.limits else "kelly"
        out.reason = f"size_below_minimum:{lim}"
        return out

    execution, _ = simulate_buy(pool, side, amount, book=book, fee_rate=params.fee_rate, exclude_user=exclude_user)
    if execution.shares <= 0:
        out.reason = "no_fill"
        return out
    avg = execution.avg_price
    out.amount = amount
    out.shares = execution.shares
    out.avg_price = avg
    out.prob_after = execution.prob_after
    out.kelly_fraction = amount / bankroll
    out.ev_per_mana = p_side / avg - 1
    out.ev_conservative = p_cons / avg - 1
    if out.ev_conservative < params.min_ev_per_mana:
        out.reason = "ev_below_minimum"
        return out
    if horizon_days is not None:
        years = max(horizon_days, 1.0) / 365.0
        out.annualized_ev = out.ev_conservative / years
        if out.annualized_ev < params.hurdle_annual_return:
            out.reason = "below_opportunity_cost"
            return out
    out.ok = True
    return out


def opportunity_score(sizing: Sizing, horizon_days: float | None) -> float:
    """Rank opportunities: conservative EV, discounted for how long capital is locked."""
    horizon = 30.0 if horizon_days is None else max(horizon_days, 1.0)
    return sizing.ev_conservative / (1 + horizon / 90.0)
