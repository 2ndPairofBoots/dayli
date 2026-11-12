"""Backtester integrity: no look-ahead, training only on resolved markets, honest accounting."""
from dataclasses import replace
from datetime import datetime, timezone

import numpy as np
import pytest

from manabot.backtest.data import HistoricalMarket
from manabot.backtest.engine import (
    DAY, SimParams, build_snapshots, calibration_table, legacy_longshot_probs, score_models, simulate, walk_forward,
)
from manabot.estimation.features import PriceHistory
from manabot.strategy.sizing import SizingParams

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
CATEGORIES = ("technology", "politics", "sports")


def _market(i: int, rng: np.random.Generator, *, liquidity: float = 1000.0) -> HistoricalMarket:
    created = T0 + float(rng.uniform(0, 75)) * DAY
    life = float(rng.uniform(15, 40)) * DAY
    truth = float(rng.uniform(0.08, 0.92))
    outcome = rng.random() < truth
    n_bets = int(life / DAY * 3)
    times = np.sort(created + rng.uniform(0.01, 0.99, n_bets) * life)
    path = np.clip(truth + np.cumsum(rng.normal(0, 0.02, n_bets)) + rng.normal(0, 0.05), 0.03, 0.97)
    rows = [[float(t), float(path[j - 1] if j else 0.5), float(path[j]), float(rng.uniform(10, 200)), int(rng.integers(0, 25))] for j, t in enumerate(times)]
    return HistoricalMarket(
        id=f"h{i}", question=f"Will synthetic event {i} happen?", created_time=created, close_time=created + life, resolution_time=created + life + 3600,
        resolution="YES" if outcome else "NO", total_liquidity=liquidity, p=0.5, k=liquidity, final_volume=float(sum(r[3] for r in rows)),
        final_bettors=25, creator_id="c", category=CATEGORIES[i % 3], history=PriceHistory.from_rows(rows, initial_prob=0.5),
    )


@pytest.fixture(scope="module")
def markets() -> list[HistoricalMarket]:
    rng = np.random.default_rng(42)
    return [_market(i, rng) for i in range(220)]


@pytest.fixture(scope="module")
def snaps(markets):
    return build_snapshots(markets, step_days=3.0)


def _date(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


FIRST_TEST, LAST_TEST = _date(T0 + 60 * DAY), _date(T0 + 120 * DAY)


# ---- snapshots ------------------------------------------------------------
def test_snapshots_exist_only_while_a_market_is_open(snaps):
    assert len(snaps) > 1000
    for r in range(0, len(snaps), 37):
        m = snaps.markets[snaps.market_idx[r]]
        assert m.created_time + DAY <= snaps.t[r] <= m.tradeable_until - 12 * 3600
        assert snaps.prob[r] == m.history.prob_at(snaps.t[r])


def test_features_do_not_change_when_the_future_is_rewritten(markets):
    """Chop off every bet after a cutoff: snapshots before the cutoff must be bit-identical."""
    subset = markets[:25]
    full = build_snapshots(subset, step_days=3.0)
    cutoff = T0 + 45 * DAY

    def truncated(m: HistoricalMarket) -> HistoricalMarket:
        keep = m.history.times <= cutoff
        h = m.history
        return replace(m, history=PriceHistory(h.times[keep], h.prob_after[keep], h.amounts[keep], h.users[keep], h.initial_prob))

    cut = build_snapshots([truncated(m) for m in subset], step_days=3.0)
    before = full.t <= cutoff
    assert before.sum() > 50
    assert np.array_equal(full.t[before], cut.t[cut.t <= cutoff])
    assert np.array_equal(full.X[before], cut.X[cut.t <= cutoff])
    assert np.array_equal(full.prob[before], cut.prob[cut.t <= cutoff])


# ---- walk-forward ---------------------------------------------------------
@pytest.fixture(scope="module")
def wf(snaps):
    return walk_forward(snaps, first_test=FIRST_TEST, last_test=LAST_TEST, fold_days=30, min_train_markets=30)


def test_each_fold_trains_only_on_markets_already_resolved(snaps, wf):
    assert len(wf.folds) == 2
    for fold in wf.folds:
        start = datetime.strptime(fold["test_start"], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
        resolved_before = {m.id for m in snaps.markets if m.resolution_time < start}
        assert 30 <= fold["train_markets"] <= len(resolved_before)
    assert wf.folds[1]["train_markets"] > wf.folds[0]["train_markets"]  # the training set only grows


def test_outcomes_unknown_at_the_time_cannot_influence_predictions(snaps, wf):
    """Flip the outcome of every market that resolved after the first fold began.

    If any of that information leaked into training, first-fold predictions would move.
    """
    start = datetime.strptime(wf.folds[0]["test_start"], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
    end = datetime.strptime(wf.folds[0]["test_end"], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
    tampered = replace(snaps, y=np.where(snaps.res_time >= start, 1 - snaps.y, snaps.y))
    assert (tampered.y != snaps.y).sum() > 500
    again = walk_forward(tampered, first_test=FIRST_TEST, last_test=LAST_TEST, fold_days=30, min_train_markets=30)
    first_fold = (snaps.t >= start) & (snaps.t < end)
    for name in ("platt", "logistic", "logistic_shrunk", "gbm", "gbm_shrunk"):
        assert np.array_equal(wf.predictions[name][first_fold], again.predictions[name][first_fold]), name
    # ...whereas the second fold legitimately learns from them, so it must change.
    second = wf.test_mask & ~first_fold
    assert not np.allclose(wf.predictions["logistic"][second], again.predictions["logistic"][second])


def test_predictions_exist_only_inside_test_folds(snaps, wf):
    for name, p in wf.predictions.items():
        assert np.isnan(p[~wf.test_mask]).all(), name
        assert np.isfinite(p[wf.test_mask]).all() and (p[wf.test_mask] > 0).all() and (p[wf.test_mask] < 1).all(), name
    assert np.array_equal(wf.predictions["market"][wf.test_mask], snaps.prob[wf.test_mask])


def test_scores_compare_every_model_with_the_market_on_the_same_points(snaps, wf):
    scores = score_models(snaps, wf)
    assert scores["market"]["brier_vs_market"] == 0
    for name, s in scores.items():
        assert 0 < s["brier"] < 0.5 and s["n_snapshots"] == int(wf.test_mask.sum())
        lo, hi = s["brier_vs_market_ci95"]
        assert lo <= s["brier_vs_market"] <= hi
    table = calibration_table(snaps.prob[wf.test_mask], snaps.y[wf.test_mask])
    assert sum(row["n"] for row in table) == int(wf.test_mask.sum())


# ---- simulation -----------------------------------------------------------
def _params(**kw) -> SimParams:
    return SimParams(name="t", model="x", sizing=SizingParams(), min_liquidity=250, min_bettors=5, min_volume=100, **kw)


def test_agreeing_with_the_market_never_trades(snaps):
    result = simulate(snaps, snaps.prob.copy(), _params(), start=FIRST_TEST, end=LAST_TEST)
    assert result["n_trades"] == 0 and result["final_equity"] == 10_000 and result["profit"] == 0


def test_knowing_the_answer_makes_money_and_the_books_balance(snaps):
    oracle = np.where(snaps.y == 1, 0.97, 0.03)
    result = simulate(snaps, oracle, _params(), start=FIRST_TEST, end=LAST_TEST)
    assert result["n_trades"] > 20 and result["win_rate"] == 1.0 and result["profit"] > 0
    # Every mana is accounted for: final equity is the bankroll plus the sum of trade profits.
    assert result["final_equity"] == pytest.approx(10_000 + result["profit"], abs=0.01)
    assert result["roi"] == pytest.approx(result["profit"] / result["staked"])
    assert 0 <= result["max_drawdown"] < 0.05  # only the slippage paid on entry


def test_being_confidently_wrong_loses_money_but_never_more_than_the_limits_allow(snaps):
    wrong = np.where(snaps.y == 1, 0.03, 0.97)
    params = _params()
    result = simulate(snaps, wrong, params, start=FIRST_TEST, end=LAST_TEST)
    assert result["n_trades"] > 20 and result["win_rate"] == 0.0 and result["profit"] == pytest.approx(-result["staked"])
    # Sizing caps hold even for a model that is always wrong: the cash reserve is never touched.
    assert result["final_equity"] >= params.min_cash_reserve
    assert result["max_stake"] <= params.sizing.max_order_mana + 1e-6


def test_fills_pay_slippage_against_the_pool(snaps):
    oracle = np.where(snaps.y == 1, 0.97, 0.03)
    thin = simulate(replace(snaps, markets=[replace(m, total_liquidity=300.0, k=300.0) for m in snaps.markets]), oracle, _params(), start=FIRST_TEST, end=LAST_TEST)
    deep = simulate(snaps, oracle, _params(), start=FIRST_TEST, end=LAST_TEST)
    # Thin pools admit smaller orders at worse prices; the simulator must not pretend otherwise.
    assert thin["avg_stake"] < deep["avg_stake"]
    assert thin["profit"] < deep["profit"]


def test_markets_below_the_liquidity_filter_are_not_traded(snaps):
    oracle = np.where(snaps.y == 1, 0.97, 0.03)
    result = simulate(snaps, oracle, _params(), start=FIRST_TEST, end=LAST_TEST)
    none = simulate(snaps, oracle, replace(_params(), min_liquidity=5_000), start=FIRST_TEST, end=LAST_TEST)
    assert result["n_trades"] > 0 and none["n_trades"] == 0


def test_legacy_rule_is_reproduced_as_written():
    probs = legacy_longshot_probs(np.array([0.05, 0.39, 0.40, 0.50, 0.60, 0.61, 0.95]))
    assert probs.tolist() == [0.58, 0.58, 0.40, 0.50, 0.60, 0.42, 0.42]


def test_legacy_rule_only_ever_buys_the_cheap_side(snaps):
    """The rule's whole content is "a side under 40% is worth 58%", so that is all it can buy.

    Whether it makes money is an empirical question about real prices, answered by the study
    on real data, not by a synthetic fixture.
    """
    result = simulate(snaps, legacy_longshot_probs(snaps.prob), replace(_params(), rank_by="volume"), start=FIRST_TEST, end=LAST_TEST)
    assert result["n_trades"] > 20
    assert result["avg_entry_price"] < 0.42  # under 0.40 before slippage
    assert result["final_equity"] == pytest.approx(10_000 + result["profit"], abs=0.01)
