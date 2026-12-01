"""Trading signals: turn an estimate into a proposed entry or exit.

A signal is only a proposal. It still has to pass the risk manager, and (in manual
approval mode) a human, before the execution engine will act on it.
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, Sequence

from ..config import AppConfig
from ..estimation.ensemble import Estimate
from ..manifold.cpmm import BookOrder, Pool, simulate_sell
from ..portfolio.state import PortfolioState, PositionView
from .sizing import SizingParams, opportunity_score, size_entry

DAY = 86400.0
STRATEGIES = ("data_edge", "ensemble_edge", "stat_edge")


@dataclass
class Signal:
    market_id: str
    strategy: str
    kind: str  # buy | sell
    side: str
    market_prob: float
    est_prob: float
    sigma: float
    edge: float
    ev_per_mana: float
    ev_conservative: float
    kelly_fraction: float
    amount: float  # mana to spend (buy) or expected proceeds (sell)
    shares: float  # expected shares bought, or shares to sell
    avg_price: float
    score: float
    reason: str = ""
    horizon_days: float | None = None
    question: str = ""
    category: str = "other"
    cluster_id: str = ""
    estimate_id: int | None = None
    max_side_price: float = 0.0  # buys: highest price of the side worth paying; the limit never exceeds it
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def sizing_params(
    config: AppConfig,
    *,
    live_sports: bool = False,
    has_data: bool = False,
    match_score: float | None = None,
    category: str = "other",
) -> SizingParams:
    s, r = config.strategy, config.risk
    # Live ESPN edges are short-lived; use a lighter EV / uncertainty hurdle so size clears.
    if live_sports:
        min_edge = min(s.min_edge, 0.025)
        uncertainty_z = min(s.uncertainty_z, 0.5)
        min_ev = min(s.min_ev_per_mana, 0.02)
        impact = min(0.06, s.max_price_impact + 0.01)
        hurdle = 0.0
        band = 0.0
    elif has_data:
        min_edge = min(s.min_edge, 0.05)
        uncertainty_z = min(s.uncertainty_z, 0.75)
        min_ev = min(s.min_ev_per_mana, 0.025)
        impact = min(0.06, s.max_price_impact + 0.01)
        hurdle = s.hurdle_annual_return
        band = s.no_trade_band
    else:
        min_edge, uncertainty_z, min_ev, impact, hurdle = s.min_edge, s.uncertainty_z, s.min_ev_per_mana, s.max_price_impact, s.hurdle_annual_return
        band = s.no_trade_band
    # Match-quality Kelly (weak cross-venue matches must not size like sure things).
    kelly_scale = 1.0
    if has_data and not live_sports and match_score is not None:
        kelly_scale *= max(0.0, min(1.0, float(match_score))) ** s.match_size_power
    if category in s.high_risk_categories and not live_sports:
        kelly_scale *= s.high_risk_kelly_scale
        min_edge = max(min_edge, s.min_edge + 0.01)
        band = max(band, s.no_trade_band)
    return SizingParams(
        min_edge=min_edge, uncertainty_z=uncertainty_z, min_ev_per_mana=min_ev,
        hurdle_annual_return=hurdle,
        min_price=s.min_price, max_price=s.max_price,
        max_price_impact=impact, kelly_multiplier=r.kelly_multiplier, max_order_mana=r.max_order_mana,
        min_order_mana=r.min_order_mana, max_position_frac=r.max_position_frac, fee_rate=config.execution.paper_fee_rate,
        no_trade_band=band, kelly_scale=kelly_scale,
    )


def market_pool(market: dict[str, Any]) -> Pool | None:
    try:
        return Pool(yes=float(market["pool_yes"]), no=float(market["pool_no"]), p=float(market["p"]))
    except (KeyError, TypeError, ValueError):
        return None


def horizon_days(market: dict[str, Any], now: float) -> float | None:
    close = market.get("close_time")
    return max(0.0, (close - now) / DAY) if close else None


def evaluate_entry(
    market: dict[str, Any],
    estimate: Estimate,
    state: PortfolioState,
    config: AppConfig,
    *,
    book: Sequence[BookOrder] = (),
    own_user_id: str | None = None,
    now: float | None = None,
) -> tuple[Signal | None, str]:
    """Return ``(signal, "")`` or ``(None, reason)`` for one market."""
    now = now or time.time()
    strat = config.strategy
    has_data = "data" in estimate.components
    has_research = estimate.research_tier >= max(1, strat.min_research_tier or 1)
    has_stat = "stat" in estimate.components

    if strat.require_data_signal and not has_data:
        return None, "needs_data_signal"
    if strat.require_research and not has_research:
        return None, "screened_not_escalated" if estimate.research_tier >= 1 else "needs_research"

    if "data_edge" in strat.enabled and has_data:
        name = "data_edge"
    elif "ensemble_edge" in strat.enabled and (has_data or has_research or not strat.require_research):
        name = "ensemble_edge"
    elif "stat_edge" in strat.enabled and has_stat:
        name = "stat_edge"
    else:
        return None, "no_strategy_enabled"

    pool = market_pool(market)
    if pool is None:
        return None, "no_pool_data"
    horizon = horizon_days(market, now)
    data_meta = estimate.components.get("data") or {}
    live_sports = data_meta.get("kind") == "live_sports"
    category = market.get("category") or "other"
    match_score = data_meta.get("match_score")
    # Cross-venue matches need high similarity; sports fixtures matched to geopolitics already score 0.
    if has_data and not live_sports and match_score is not None and float(match_score) < strat.min_match_for_entry:
        return None, "weak_data_match"
    # Specialize horizons: live sports can be minutes out; everything else stays short-dated.
    if live_sports and config.data.live_games_enabled:
        min_horizon_hours = config.data.live_games_min_horizon_hours
        max_horizon_days = strat.sports_max_horizon_days
    elif category == "sports":
        min_horizon_hours = strat.sports_min_horizon_hours
        max_horizon_days = strat.sports_max_horizon_days
    elif has_data:
        min_horizon_hours = strat.min_horizon_hours
        max_horizon_days = max(strat.max_horizon_days, strat.data_max_horizon_days)
    else:
        min_horizon_hours = strat.min_horizon_hours
        max_horizon_days = strat.max_horizon_days
    if horizon is not None:
        if horizon * 24 < min_horizon_hours:
            return None, "closing_too_soon"
        if horizon > max_horizon_days:
            return None, "too_far_out"

    sizing = size_entry(
        p_yes=estimate.prob, sigma=estimate.sigma, pool=pool, bankroll=state.net_worth,
        params=sizing_params(
            config, live_sports=live_sports, has_data=has_data,
            match_score=None if match_score is None else float(match_score), category=category,
        ),
        horizon_days=horizon, book=book, exclude_user=own_user_id,
    )
    held = state.position(market["id"])
    if held and held.side != sizing.side:
        return None, "holding_opposite_side"
    if not sizing.ok:
        return None, sizing.reason

    return (
        Signal(
            market_id=market["id"], strategy=name, kind="buy", side=sizing.side, market_prob=pool.prob, est_prob=estimate.prob,
            sigma=estimate.sigma, edge=sizing.edge, ev_per_mana=sizing.ev_per_mana, ev_conservative=sizing.ev_conservative,
            kelly_fraction=sizing.kelly_fraction, amount=sizing.amount, shares=sizing.shares, avg_price=sizing.avg_price,
            score=opportunity_score(sizing, horizon), horizon_days=horizon, question=market.get("question", ""),
            category=market.get("category") or "other", cluster_id=market.get("cluster_id") or market["id"],
            estimate_id=estimate.id, max_side_price=sizing.max_side_price,
            details={
                "price": round(sizing.price, 4), "p_conservative": round(sizing.p_cons, 4), "edge_conservative": round(sizing.edge_cons, 4), "prob_after": round(sizing.prob_after, 4),
                "annualized_ev": None if sizing.annualized_ev is None else round(sizing.annualized_ev, 3),
                "size_limited_by": sizing.limits[-1], "expected_profit": round(sizing.expected_profit, 2),
                "research_tier": estimate.research_tier, "model_version": estimate.model_version,
                "data_source": (estimate.components.get("data") or {}).get("source"),
                "data_match": (estimate.components.get("data") or {}).get("match_score"),
            },
        ),
        "",
    )


def evaluate_exit(
    position: PositionView,
    market: dict[str, Any],
    estimate: Estimate,
    config: AppConfig,
    *,
    book: Sequence[BookOrder] = (),
    own_user_id: str | None = None,
    now: float | None = None,
) -> Signal | None:
    """Propose selling a bot-managed position when our own estimate no longer supports holding it.

    There is deliberately no price-based stop-loss. A falling price with an unchanged
    estimate means the position got *more* attractive; what should trigger a sale is
    the estimate changing (new evidence) or the price rising to meet it. Adverse moves
    instead force fresh research, which then feeds this function.

    Separately, inventory/risk-policy exits flatten positions that violate the *current*
    horizon or size rules (e.g. legacy oversized bets after caps were restored).
    """
    if position.source != "bot" or not position.binary or position.shares <= 0:
        return None
    now = now or time.time()
    strat = config.strategy
    pool = market_pool(market)
    if pool is None:
        return None
    proceeds, execution, _ = simulate_sell(pool, position.side, position.shares, book=book, fee_rate=config.execution.paper_fee_rate, exclude_user=own_user_id)
    if proceeds <= 0:
        return None
    sale_price = proceeds / position.shares
    entry_price = position.cost_basis / position.shares if position.shares > 0 else position.price
    category = position.category or market.get("category") or "other"

    def _sell(reason: str, edge: float) -> Signal:
        return Signal(
            market_id=position.market_id, strategy=position.strategy or "exit", kind="sell", side=position.side,
            market_prob=pool.prob, est_prob=estimate.prob, sigma=estimate.sigma, edge=edge,
            ev_per_mana=0.0, ev_conservative=0.0, kelly_fraction=0.0, amount=proceeds, shares=position.shares,
            avg_price=sale_price, score=1.0, reason=reason, question=position.question,
            category=category, cluster_id=position.cluster_id, estimate_id=estimate.id,
            details={
                "entry_price": round(entry_price, 4), "sale_price": round(sale_price, 4),
                "our_prob_for_side": round(estimate.side_prob(position.side), 4),
                "pnl": round(proceeds - position.cost_basis, 2), "prob_after": round(execution.prob_after, 4),
            },
        )

    # Inventory / policy exits (Avellaneda-style: don't warehouse risk outside the mandate).
    if strat.force_exit_policy_violations:
        horizon = horizon_days(market, now)
        max_h = strat.sports_max_horizon_days if category == "sports" else strat.max_horizon_days
        if horizon is not None and horizon > max_h:
            return _sell("policy_horizon", estimate.side_prob(position.side) - sale_price)
        limit = config.risk.max_order_mana * strat.oversized_exit_multiple
        if position.cost_basis > limit:
            return _sell("policy_oversized", estimate.side_prob(position.side) - sale_price)
        if category in strat.high_risk_categories and position.cost_basis > config.risk.max_order_mana:
            return _sell("policy_high_risk_size", estimate.side_prob(position.side) - sale_price)

    # Do not exit on an estimate that is just the market price echoed back.
    if strat.require_data_signal and "data" not in estimate.components:
        return None
    if strat.require_research and estimate.research_tier < 1 and "data" not in estimate.components:
        return None
    if estimate.components.keys() <= {"market", "contamination"}:
        return None
    p_side = estimate.side_prob(position.side)
    winning = sale_price > entry_price
    threshold = strat.take_profit_edge if winning else strat.exit_edge
    remaining_edge = p_side - sale_price
    if remaining_edge > threshold:
        return None
    return _sell("take_profit" if winning else "edge_gone", remaining_edge)


def rank_signals(signals: list[Signal], state: PortfolioState, config: AppConfig) -> list[Signal]:
    """Order entries for allocation, penalising concentration.

    A signal's score is discounted by how full its event cluster and category already
    are, and only the best signal per cluster is kept per cycle: several markets on
    one event are one bet, not several.
    """
    nw = max(state.net_worth, 1.0)
    risk = config.risk

    def adjusted(sig: Signal) -> float:
        cluster_fill = min(1.0, state.cluster_exposure(sig.cluster_id) / (risk.max_event_frac * nw))
        category_fill = min(1.0, state.category_exposure(sig.category) / (risk.max_category_frac * nw))
        return sig.score * (1 - 0.5 * cluster_fill) * (1 - 0.3 * category_fill)

    ranked = sorted(signals, key=adjusted, reverse=True)
    seen: set[str] = set()
    out: list[Signal] = []
    for sig in ranked:
        if sig.cluster_id in seen:
            continue
        seen.add(sig.cluster_id)
        out.append(sig)
    return out
