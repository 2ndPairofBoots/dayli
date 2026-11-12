"""Walk-forward backtesting on real resolved markets.

Two questions are answered separately, because the first can be answered much more
reliably than the second:

1. **Forecast quality.** Does any statistical model predict outcomes better than the
   market price it is given? Scored by Brier and log loss on out-of-sample snapshots,
   with confidence intervals that resample whole markets.
2. **Trading performance.** If the model's disagreements with the market are traded
   using the live sizing code, what happens to a bankroll? Simulated with pools
   rebuilt from the price path, so slippage is paid.

No look-ahead:

* A snapshot's features use only bets made at or before its timestamp.
* A fold trains only on markets that had already *resolved* before the test window
  opened, because an outcome is not knowable earlier.
* Shrinkage toward the market is chosen inside the training data.
* Nothing derived from close or resolution time is a feature or a filter. (The one
  unavoidable use is to stop trading a market once it had actually stopped trading.)

What it cannot do, and so what it does not claim:

* The research/LLM signal is not backtested. A language model may already know how a
  past question resolved, and today's news search returns articles written after
  the fact. That signal can only be scored forward in time.
* The dataset holds only markets that resolved before it was downloaded. Long-dated
  markets still open at download time are missing, more so near the end of the
  period.
* Pools are rebuilt from each market's final liquidity. Where liquidity was added
  mid-life, early fills are simulated as cheaper than they were.
* Resting limit orders are not replayed, and our simulated orders do not move the
  later price path.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any

import numpy as np

from ..estimation.features import FEATURE_NAMES, build_features, to_vector
from ..estimation.learners import GradientBoostedTrees
from ..estimation.statmodel import fit_logistic, predict_matrix
from ..manifold.cpmm import pool_from_prob, simulate_buy, simulate_sell
from ..strategy.sizing import SizingParams, size_entry
from .data import HistoricalMarket

DAY = 86400.0
SHRINK_GRID = (0.0, 0.25, 0.5, 0.75, 1.0)
GRID_ORIGIN = datetime(2025, 1, 1, 12, tzinfo=timezone.utc).timestamp()


def _ts(text: str) -> float:
    return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()


def _logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-np.clip(x, -30, 30)))


# --------------------------------------------------------------------------
# Snapshots
# --------------------------------------------------------------------------
@dataclass
class SnapshotSet:
    markets: list[HistoricalMarket]
    market_idx: np.ndarray
    t: np.ndarray
    prob: np.ndarray
    y: np.ndarray
    X: np.ndarray
    res_time: np.ndarray
    bettors: np.ndarray
    volume: np.ndarray

    def __len__(self) -> int:
        return len(self.t)


def build_snapshots(markets: list[HistoricalMarket], *, step_days: float = 3.0, min_age_days: float = 1.0, min_horizon_hours: float = 12.0) -> SnapshotSet:
    """One row per (market, grid date) on which the market was open for trading.

    The grid is global (the same dates for every market), like a bot scanning on a
    schedule. Features are computed as of each grid date.
    """
    step = step_days * DAY
    idx, ts, probs, ys, rows, res, bettors, volume = [], [], [], [], [], [], [], []
    for i, m in enumerate(markets):
        first = m.created_time + min_age_days * DAY
        last = m.tradeable_until - min_horizon_hours * 3600
        k = math.ceil((first - GRID_ORIGIN) / step)
        while GRID_ORIGIN + k * step <= last:
            t = GRID_ORIGIN + k * step
            k += 1
            prob = m.history.prob_at(t)
            feats = build_features(
                prob=prob, now=t, created_time=m.created_time, total_liquidity=m.total_liquidity,
                question=m.question, category=m.category, history=m.history,
            )
            idx.append(i)
            ts.append(t)
            probs.append(prob)
            ys.append(m.outcome)
            rows.append(to_vector(feats))
            res.append(m.resolution_time)
            bettors.append(m.history.bettors_until(t))
            volume.append(m.history.volume_until(t))
    return SnapshotSet(
        markets=markets, market_idx=np.array(idx, dtype=np.int64), t=np.array(ts), prob=np.array(probs), y=np.array(ys, dtype=float),
        X=np.vstack(rows) if rows else np.empty((0, len(FEATURE_NAMES))), res_time=np.array(res),
        bettors=np.array(bettors), volume=np.array(volume),
    )


# --------------------------------------------------------------------------
# Walk-forward model evaluation
# --------------------------------------------------------------------------
def _market_weights(market_idx: np.ndarray) -> np.ndarray:
    """Weights that make every market count equally, normalised to mean 1."""
    _, inverse, counts = np.unique(market_idx, return_inverse=True, return_counts=True)
    w = 1.0 / counts[inverse]
    return w / w.mean()


def _log_loss(p: np.ndarray, y: np.ndarray, w: np.ndarray | None = None) -> float:
    p = np.clip(p, 1e-4, 1 - 1e-4)
    losses = -(y * np.log(p) + (1 - y) * np.log(1 - p))
    return float(np.average(losses, weights=w))


def _fit_gbm(X: np.ndarray, y: np.ndarray, w: np.ndarray) -> GradientBoostedTrees:
    return GradientBoostedTrees(n_trees=100, max_depth=3, learning_rate=0.08, l2=1.0, min_samples_leaf=40).fit(X, y, sample_weight=w)


def _best_shrink(p_model: np.ndarray, p_market: np.ndarray, y: np.ndarray, w: np.ndarray) -> float:
    """Shrink factor s in logit(p) = logit(mkt) + s*(logit(model) - logit(mkt)) with the lowest log loss.

    Ties and near-ties go to the smaller value: the burden of proof is on the model.
    """
    lm, lx = _logit(p_market), _logit(p_model)
    losses = [_log_loss(_sigmoid(lm + s * (lx - lm)), y, w) for s in SHRINK_GRID]
    best = min(losses)
    for s, loss in zip(SHRINK_GRID, losses):
        if loss <= best + 2e-4:
            return s
    return 0.0


@dataclass
class WalkForward:
    predictions: dict[str, np.ndarray]  # model name -> out-of-sample probability per snapshot (NaN outside test folds)
    folds: list[dict[str, Any]]
    test_mask: np.ndarray


MODEL_NAMES = ("market", "platt", "logistic", "logistic_shrunk", "gbm", "gbm_shrunk")


def walk_forward(snaps: SnapshotSet, *, first_test: str, last_test: str, fold_days: int = 30, min_train_markets: int = 300, C: float = 0.3) -> WalkForward:
    n = len(snaps)
    preds = {name: np.full(n, np.nan) for name in MODEL_NAMES}
    folds: list[dict[str, Any]] = []
    test_mask = np.zeros(n, dtype=bool)
    logit_col = FEATURE_NAMES.index("logit_p")
    start, end = _ts(first_test), _ts(last_test)
    t0 = start
    while t0 < end:
        t1 = min(end, t0 + fold_days * DAY)
        train = (snaps.t < t0) & (snaps.res_time < t0)
        test = (snaps.t >= t0) & (snaps.t < t1)
        n_train_markets = int(np.unique(snaps.market_idx[train]).size)
        if n_train_markets < min_train_markets or not test.any():
            t0 = t1
            continue
        Xtr, ytr = snaps.X[train], snaps.y[train]
        wtr = _market_weights(snaps.market_idx[train])

        # Choose shrinkage on the most recent part of the training data only.
        cut = np.quantile(snaps.res_time[train], 0.7)
        inner_fit = train & (snaps.res_time < cut) & (snaps.t < cut)
        inner_val = train & (snaps.t >= cut)
        shrink = {"logistic": 0.0, "gbm": 0.0}
        if inner_fit.sum() > 500 and inner_val.sum() > 200:
            wi = _market_weights(snaps.market_idx[inner_fit])
            wv = _market_weights(snaps.market_idx[inner_val])
            inner_log = fit_logistic(snaps.X[inner_fit], snaps.y[inner_fit], C=C, sample_weight=wi)
            shrink["logistic"] = _best_shrink(predict_matrix(inner_log, snaps.X[inner_val]), snaps.prob[inner_val], snaps.y[inner_val], wv)
            inner_gbm = _fit_gbm(snaps.X[inner_fit], snaps.y[inner_fit], wi)
            shrink["gbm"] = _best_shrink(inner_gbm.predict_proba(snaps.X[inner_val]), snaps.prob[inner_val], snaps.y[inner_val], wv)

        Xte = snaps.X[test]
        lm = _logit(snaps.prob[test])
        preds["market"][test] = snaps.prob[test]
        platt = fit_logistic(Xtr[:, [logit_col]], ytr, C=100.0, sample_weight=wtr, feature_names=("logit_p",))
        preds["platt"][test] = predict_matrix(platt, Xte[:, [logit_col]])
        logistic = fit_logistic(Xtr, ytr, C=C, sample_weight=wtr)
        p_log = predict_matrix(logistic, Xte)
        preds["logistic"][test] = p_log
        preds["logistic_shrunk"][test] = _sigmoid(lm + shrink["logistic"] * (_logit(p_log) - lm))
        gbm = _fit_gbm(Xtr, ytr, wtr)
        p_gbm = gbm.predict_proba(Xte)
        preds["gbm"][test] = p_gbm
        preds["gbm_shrunk"][test] = _sigmoid(lm + shrink["gbm"] * (_logit(p_gbm) - lm))
        test_mask |= test
        folds.append(
            {
                "test_start": datetime.fromtimestamp(t0, tz=timezone.utc).strftime("%Y-%m-%d"),
                "test_end": datetime.fromtimestamp(t1, tz=timezone.utc).strftime("%Y-%m-%d"),
                "train_markets": n_train_markets, "train_snapshots": int(train.sum()),
                "test_markets": int(np.unique(snaps.market_idx[test]).size), "test_snapshots": int(test.sum()),
                "shrink_logistic": shrink["logistic"], "shrink_gbm": shrink["gbm"],
            }
        )
        t0 = t1
    return WalkForward(predictions=preds, folds=folds, test_mask=test_mask)


def _clustered_ci(diff: np.ndarray, groups: np.ndarray, *, reps: int = 2000, seed: int = 11) -> tuple[float, float]:
    """95% bootstrap interval for the mean of ``diff``, resampling whole markets."""
    _, inverse = np.unique(groups, return_inverse=True)
    sums = np.bincount(inverse, weights=diff)
    counts = np.bincount(inverse).astype(float)
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(sums), size=(reps, len(sums)))
    means = sums[pick].sum(axis=1) / counts[pick].sum(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(lo), float(hi)


def score_models(snaps: SnapshotSet, wf: WalkForward, mask: np.ndarray | None = None) -> dict[str, dict[str, Any]]:
    """Out-of-sample scores for each model, and each model's difference from the market price."""
    mask = wf.test_mask if mask is None else (wf.test_mask & mask)
    y, groups = snaps.y[mask], snaps.market_idx[mask]
    w = _market_weights(groups)
    market = wf.predictions["market"][mask]
    out: dict[str, dict[str, Any]] = {}
    for name in MODEL_NAMES:
        p = wf.predictions[name][mask]
        brier_diff = (p - y) ** 2 - (market - y) ** 2
        lo, hi = _clustered_ci(brier_diff, groups)
        out[name] = {
            "n_snapshots": int(mask.sum()), "n_markets": int(np.unique(groups).size),
            "brier": float(np.mean((p - y) ** 2)), "log_loss": _log_loss(p, y),
            "brier_market_weighted": float(np.average((p - y) ** 2, weights=w)), "log_loss_market_weighted": _log_loss(p, y, w),
            "brier_vs_market": float(brier_diff.mean()), "brier_vs_market_ci95": [lo, hi],
            "better_than_market": bool(hi < 0),
        }
    return out


def calibration_table(p: np.ndarray, y: np.ndarray, bins: int = 10) -> list[dict[str, Any]]:
    rows = []
    edges = np.linspace(0, 1, bins + 1)
    for lo, hi in zip(edges[:-1], edges[1:]):
        sel = (p >= lo) & ((p < hi) if hi < 1 else (p <= hi))
        if sel.any():
            rows.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": int(sel.sum()), "mean_pred": float(p[sel].mean()), "observed": float(y[sel].mean())})
    return rows


# --------------------------------------------------------------------------
# Trading simulation
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class SimParams:
    name: str
    model: str  # key in WalkForward.predictions, or "legacy_longshot"
    sizing: SizingParams = field(default_factory=SizingParams)
    sigma: float = 0.03
    min_liquidity: float = 250.0
    min_bettors: int = 8
    min_volume: float = 300.0
    initial_bankroll: float = 10_000.0
    min_cash_reserve: float = 1_000.0
    max_utilization: float = 0.60
    max_category_frac: float = 0.25
    max_new_capital_per_step_frac: float = 0.10
    max_orders_per_step: int = 20
    exit_rule: str = "hold"  # hold | edge
    rank_by: str = "ev"  # ev | volume (which candidates get capital first)
    categories: tuple[str, ...] | None = None


def legacy_longshot_probs(prob: np.ndarray) -> np.ndarray:
    """The April bot's rule: any side priced under 40% is assumed to be worth 58%."""
    return np.where(prob < 0.40, 0.58, np.where(prob > 0.60, 0.42, prob))


@dataclass
class _Position:
    side: str
    shares: float
    cost: float
    category: str
    trade: dict[str, Any]


def simulate(snaps: SnapshotSet, predictions: np.ndarray, params: SimParams, *, start: str, end: str) -> dict[str, Any]:
    """Trade ``predictions`` over [start, end) with the live sizing code, then let every position resolve."""
    t_start, t_end = _ts(start), _ts(end)
    in_window = (snaps.t >= t_start) & (snaps.t < t_end) & ~np.isnan(predictions)
    order = np.argsort(snaps.t[in_window], kind="stable")
    rows = np.flatnonzero(in_window)[order]
    dates = np.unique(snaps.t[rows])
    by_date: dict[float, list[int]] = {}
    for r in rows:
        by_date.setdefault(float(snaps.t[r]), []).append(int(r))

    cash = params.initial_bankroll
    positions: dict[int, _Position] = {}
    trades: list[dict[str, Any]] = []
    curve: list[tuple[float, float, float]] = []  # (t, equity, utilization)

    def price_of(mi: int, side: str, t: float) -> float:
        p = snaps.markets[mi].history.prob_at(t)
        return p if side == "YES" else 1 - p

    def settle(until: float) -> None:
        nonlocal cash
        for mi in [mi for mi, pos in positions.items() if snaps.markets[mi].resolution_time <= until]:
            pos = positions.pop(mi)
            payout = pos.shares if (snaps.markets[mi].outcome == 1) == (pos.side == "YES") else 0.0
            cash += payout
            pos.trade.update(exit="resolution", exit_t=snaps.markets[mi].resolution_time, proceeds=payout, pnl=payout - pos.cost)

    def equity_at(t: float) -> float:
        return cash + sum(pos.shares * price_of(mi, pos.side, t) for mi, pos in positions.items())

    for t in dates:
        t = float(t)
        settle(t)
        equity = equity_at(t)
        invested = sum(pos.cost for pos in positions.values())
        curve.append((t, equity, invested / equity if equity > 0 else 0.0))

        # exits
        if params.exit_rule == "edge":
            for r in by_date[t]:
                mi = int(snaps.market_idx[r])
                pos = positions.get(mi)
                if pos is None:
                    continue
                m = snaps.markets[mi]
                pool = pool_from_prob(float(snaps.prob[r]), m.k, m.p)
                proceeds, _, _ = simulate_sell(pool, pos.side, pos.shares, fee_rate=params.sizing.fee_rate)
                p_side = predictions[r] if pos.side == "YES" else 1 - predictions[r]
                if proceeds > 0 and p_side - proceeds / pos.shares <= 0:
                    cash += proceeds
                    pos.trade.update(exit="edge_gone", exit_t=t, proceeds=proceeds, pnl=proceeds - pos.cost)
                    del positions[mi]

        # entries
        candidates = []
        for r in by_date[t]:
            mi = int(snaps.market_idx[r])
            m = snaps.markets[mi]
            if mi in positions or m.total_liquidity < params.min_liquidity or snaps.bettors[r] < params.min_bettors or snaps.volume[r] < params.min_volume:
                continue
            if params.categories is not None and m.category not in params.categories:
                continue
            pool = pool_from_prob(float(snaps.prob[r]), m.k, m.p)
            sizing = size_entry(p_yes=float(predictions[r]), sigma=params.sigma, pool=pool, bankroll=equity, params=params.sizing)
            if sizing.ok:
                rank = sizing.ev_conservative if params.rank_by == "ev" else float(snaps.volume[r])
                candidates.append((rank, r, mi, pool, sizing))
        candidates.sort(key=lambda c: -c[0])

        step_spent, step_orders = 0.0, 0
        category_cost: dict[str, float] = {}
        for pos in positions.values():
            category_cost[pos.category] = category_cost.get(pos.category, 0.0) + pos.cost
        for _, r, mi, pool, sizing in candidates:
            if step_orders >= params.max_orders_per_step:
                break
            m = snaps.markets[mi]
            room = min(
                cash - params.min_cash_reserve,
                params.max_utilization * equity - invested,
                params.max_new_capital_per_step_frac * equity - step_spent,
                params.max_category_frac * equity - category_cost.get(m.category, 0.0),
            )
            if room < params.sizing.min_order_mana:
                continue
            if room < sizing.amount:
                sizing = size_entry(p_yes=float(predictions[r]), sigma=params.sigma, pool=pool, bankroll=equity, params=params.sizing, max_amount=room)
                if not sizing.ok:
                    continue
            execution, _ = simulate_buy(pool, sizing.side, sizing.amount, fee_rate=params.sizing.fee_rate)
            spent = execution.spent + execution.fees
            cash -= spent
            invested += spent
            step_spent += spent
            step_orders += 1
            category_cost[m.category] = category_cost.get(m.category, 0.0) + spent
            trade = {
                "market_id": m.id, "t": t, "side": sizing.side, "amount": spent, "shares": execution.shares, "avg_price": execution.avg_price,
                "price": sizing.price, "p_side": sizing.p_side, "category": m.category, "won": (m.outcome == 1) == (sizing.side == "YES"),
            }
            trades.append(trade)
            positions[mi] = _Position(side=sizing.side, shares=execution.shares, cost=spent, category=m.category, trade=trade)

    # Run-off: no new entries after the window; every open position is held to its resolution.
    for t in sorted({snaps.markets[mi].resolution_time for mi in positions}):
        settle(t)
        equity = equity_at(t)
        curve.append((t, equity, sum(pos.cost for pos in positions.values()) / equity if equity > 0 else 0.0))

    return _summarise(params, trades, curve, snaps_step_days=_step_days(dates))


def _step_days(dates: np.ndarray) -> float:
    return float(np.median(np.diff(dates)) / DAY) if len(dates) > 1 else 1.0


def _summarise(params: SimParams, trades: list[dict[str, Any]], curve: list[tuple[float, float, float]], *, snaps_step_days: float) -> dict[str, Any]:
    out: dict[str, Any] = {"name": params.name, "model": params.model, "n_trades": len(trades), "initial_bankroll": params.initial_bankroll}
    if not trades or not curve:
        out.update(staked=0.0, profit=0.0, roi=None, total_return=0.0, final_equity=params.initial_bankroll, note="no trades")
        return out
    pnl = np.array([tr["pnl"] for tr in trades])
    staked = np.array([tr["amount"] for tr in trades])
    equity = np.array([c[1] for c in curve])
    peak = np.maximum.accumulate(equity)
    drawdown = float(np.max((peak - equity) / peak))

    # Sharpe from equity resampled onto a regular grid that includes the run-off, so that
    # profits realised at resolution count as much as the mark-to-market dips before them.
    times = np.array([c[0] for c in curve])
    grid = np.arange(times[0], times[-1] + 1, snaps_step_days * DAY)
    regular = equity[np.clip(np.searchsorted(times, grid, side="right") - 1, 0, len(equity) - 1)]
    returns = np.diff(regular) / regular[:-1]
    sharpe = float(returns.mean() / returns.std() * math.sqrt(365.0 / snaps_step_days)) if len(returns) > 2 and returns.std() > 0 else None

    rng = np.random.default_rng(5)
    pick = rng.integers(0, len(pnl), size=(2000, len(pnl)))
    roi_samples = pnl[pick].sum(axis=1) / staked[pick].sum(axis=1)
    by_category: dict[str, dict[str, float]] = {}
    for tr in trades:
        c = by_category.setdefault(tr["category"], {"n": 0, "staked": 0.0, "profit": 0.0})
        c["n"] += 1
        c["staked"] += tr["amount"]
        c["profit"] += tr["pnl"]
    for c in by_category.values():
        c["roi"] = c["profit"] / c["staked"] if c["staked"] else 0.0

    days_held = np.array([(tr["exit_t"] - tr["t"]) / DAY for tr in trades])
    out.update(
        staked=float(staked.sum()), profit=float(pnl.sum()), roi=float(pnl.sum() / staked.sum()),
        roi_ci95=[float(np.percentile(roi_samples, 2.5)), float(np.percentile(roi_samples, 97.5))],
        total_return=float(equity[-1] / params.initial_bankroll - 1), final_equity=float(equity[-1]),
        max_drawdown=drawdown, sharpe=sharpe, win_rate=float(np.mean(pnl > 0)), avg_return_per_trade=float(np.mean(pnl / staked)),
        avg_stake=float(staked.mean()), median_stake=float(np.median(staked)), max_stake=float(staked.max()), avg_days_held=float(days_held.mean()),
        avg_utilization=float(np.mean([c[2] for c in curve])), max_utilization=float(np.max([c[2] for c in curve])),
        avg_entry_price=float(np.mean([tr["avg_price"] for tr in trades])),
        by_category=dict(sorted(by_category.items(), key=lambda kv: -kv[1]["staked"])),
        equity_curve=[[round(c[0]), round(c[1], 2)] for c in curve],
    )
    return out


# --------------------------------------------------------------------------
# Full study
# --------------------------------------------------------------------------
def default_sweep(base: SizingParams) -> list[SimParams]:
    """A small, pre-declared grid. Small on purpose: every extra configuration tried
    makes the best-looking one less believable."""
    sims: list[SimParams] = []
    for model in ("logistic_shrunk", "logistic", "gbm_shrunk", "gbm"):
        for min_edge in (0.03, 0.06, 0.10):
            sims.append(SimParams(name=f"{model}|edge>={min_edge:.2f}", model=model, sizing=replace(base, min_edge=min_edge)))
    for kelly in (0.10, 0.50):
        sims.append(SimParams(name=f"logistic|edge>=0.06|kelly={kelly:.2f}", model="logistic", sizing=replace(base, kelly_multiplier=kelly)))
    for liquidity in (100.0, 1000.0):
        sims.append(SimParams(name=f"logistic|edge>=0.06|liq>={liquidity:.0f}", model="logistic", sizing=base, min_liquidity=liquidity))
    sims.append(SimParams(name="logistic|edge>=0.06|exit=edge", model="logistic", sizing=base, exit_rule="edge"))
    # The April bot's rule. It had no notion of which bets were better, so candidates are taken
    # busiest-market-first (roughly its discovery order) rather than by its own invented EV.
    sims.append(SimParams(name="legacy rule (April bot)", model="legacy_longshot", sigma=0.0, rank_by="volume", sizing=replace(base, min_edge=0.05)))
    return sims


def run_study(
    markets: list[HistoricalMarket],
    *,
    first_test: str,
    last_test: str,
    split: str,
    step_days: float = 3.0,
    fold_days: int = 30,
    base_sizing: SizingParams | None = None,
) -> dict[str, Any]:
    """Model comparison plus a strategy sweep, with a selection/confirmation split.

    Configurations are compared on [first_test, split) and the comparison is then
    repeated, untouched, on [split, last_test). Only the second period says anything
    about a configuration chosen for looking good in the first.
    """
    started = time.time()
    base = base_sizing or SizingParams()
    snaps = build_snapshots(markets, step_days=step_days)
    wf = walk_forward(snaps, first_test=first_test, last_test=last_test, fold_days=fold_days)
    predictions = dict(wf.predictions)
    predictions["legacy_longshot"] = np.where(wf.test_mask, legacy_longshot_probs(snaps.prob), np.nan)

    t_split = _ts(split)
    tradeable = (snaps.bettors >= 8) & (snaps.volume >= 300)
    liquid = np.array([m.total_liquidity >= 250 for m in markets])[snaps.market_idx] if len(snaps) else np.zeros(0, dtype=bool)
    study: dict[str, Any] = {
        "generated_at": datetime.now(tz=timezone.utc).isoformat(timespec="seconds"),
        "data": {
            "markets": len(markets), "snapshots": len(snaps), "step_days": step_days,
            "created_from": datetime.fromtimestamp(min(m.created_time for m in markets), tz=timezone.utc).strftime("%Y-%m-%d"),
            "created_to": datetime.fromtimestamp(max(m.created_time for m in markets), tz=timezone.utc).strftime("%Y-%m-%d"),
            "median_liquidity": float(np.median([m.total_liquidity for m in markets])),
            "share_liquidity_ge_250": float(np.mean([m.total_liquidity >= 250 for m in markets])),
        },
        "window": {"first_test": first_test, "split": split, "last_test": last_test, "fold_days": fold_days},
        "folds": wf.folds,
        "models": {
            "all_test_snapshots": score_models(snaps, wf),
            "tradeable_snapshots": score_models(snaps, wf, tradeable & liquid),
            "selection_period": score_models(snaps, wf, snaps.t < t_split),
            "confirmation_period": score_models(snaps, wf, snaps.t >= t_split),
        },
        "calibration": {
            name: calibration_table(wf.predictions[name][wf.test_mask], snaps.y[wf.test_mask]) for name in ("market", "logistic", "gbm")
        },
        "strategies": [],
    }
    for sim in default_sweep(base):
        row = {"name": sim.name, "model": sim.model}
        for label, a, b in (("selection", first_test, split), ("confirmation", split, last_test), ("full", first_test, last_test)):
            result = simulate(snaps, predictions[sim.model], sim, start=a, end=b)
            if label != "full":
                result.pop("equity_curve", None)
                result.pop("by_category", None)
            row[label] = result
        study["strategies"].append(row)
    study["seconds"] = round(time.time() - started, 1)
    return study


def fit_final_model(markets: list[HistoricalMarket], *, shrink: float, step_days: float = 3.0, C: float = 0.3) -> tuple[dict[str, Any], dict[str, Any]]:
    """Fit the deployable logistic model on all resolved data. Returns (params, training summary)."""
    snaps = build_snapshots(markets, step_days=step_days)
    w = _market_weights(snaps.market_idx)
    params = fit_logistic(snaps.X, snaps.y, C=C, sample_weight=w)
    p = predict_matrix(params, snaps.X)
    blended = _sigmoid(_logit(snaps.prob) + shrink * (_logit(p) - _logit(snaps.prob)))
    params["shrink"] = shrink
    # Typical gap between the blended estimate and the outcome beyond what the price explains is
    # not identifiable in-sample; use the spread of the model's own disagreement with the market.
    params["sigma"] = float(max(0.03, np.sqrt(np.average((blended - snaps.prob) ** 2, weights=w)) * 2))
    summary = {
        "train_markets": len(markets), "train_snapshots": len(snaps),
        "in_sample_brier_model": float(np.average((blended - snaps.y) ** 2, weights=w)),
        "in_sample_brier_market": float(np.average((snaps.prob - snaps.y) ** 2, weights=w)),
    }
    return params, summary
