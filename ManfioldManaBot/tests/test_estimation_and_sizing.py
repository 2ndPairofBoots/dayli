import json
import math
import time

import pytest

from manabot.estimation.ensemble import SIGMA_MAX, SIGMA_MIN, EstimationEngine
from manabot.estimation.features import FEATURE_NAMES, PriceHistory, build_features
from manabot.estimation.registry import ModelRegistry
from manabot.manifold.cpmm import Pool, amm_buy
from manabot.strategy.sizing import SizingParams, kelly_fraction, size_entry

MARKET = {"id": "m1", "prob": 0.40, "category": "ai", "question": "Will X happen?", "created_time": time.time() - 86400 * 10, "total_liquidity": 1000}


def _research(prob=0.70, quality=0.8, tier=2, samples=(0.68, 0.70, 0.72), injection=0, **extra):
    return {
        "id": 7, "status": "ok", "tier": tier, "prob": prob, "prob_low": prob - 0.1, "prob_high": prob + 0.1, "evidence_quality": quality,
        "sample_probs": json.dumps(list(samples)), "injection_suspected": injection, "analysis": json.dumps({"key_variables": ["timing"]}), **extra,
    }


# ---- ensemble -------------------------------------------------------------
def test_without_research_the_estimate_is_the_market_price(store, config):
    est = EstimationEngine(store, config).estimate(MARKET, None)
    assert est.prob == pytest.approx(0.40) and est.research_tier == 0
    assert est.sigma >= 0.10  # and it is explicitly uncertain
    assert store.scalar("SELECT COUNT(*) FROM estimates") == 1 and est.id


def test_research_moves_the_estimate_only_part_of_the_way(store, config):
    est = EstimationEngine(store, config).estimate(MARKET, _research())
    assert 0.40 < est.prob < 0.70
    assert est.prob < 0.55  # well under half-way: the market keeps most of the weight
    assert est.components["llm"]["weight"] < 0.5
    assert est.prob_low < est.prob < est.prob_high


def test_weight_scales_with_evidence_quality_tier_and_agreement(store, config):
    engine = EstimationEngine(store, config)
    strong = engine.estimate(MARKET, _research(quality=0.9), persist=False)
    weak = engine.estimate(MARKET, _research(quality=0.1), persist=False)
    screen = engine.estimate(MARKET, _research(quality=0.9, tier=1), persist=False)
    split = engine.estimate(MARKET, _research(quality=0.9, samples=(0.45, 0.70, 0.95)), persist=False)
    assert strong.prob > weak.prob > 0.40
    assert strong.prob > screen.prob > 0.40
    assert strong.prob > split.prob and split.components["llm"]["weight"] < 0.1  # samples that disagree barely count
    # conservative edge (what sizing sees) ranks the same way
    edge = lambda e: e.prob - e.sigma - 0.40  # noqa: E731
    assert edge(strong) > edge(screen) and edge(strong) > edge(weak) and edge(strong) > edge(split)
    assert edge(strong) > 0 > edge(weak)


def test_injection_flag_and_failed_research_are_ignored(store, config):
    engine = EstimationEngine(store, config)
    assert engine.estimate(MARKET, _research(injection=1), persist=False).prob == pytest.approx(0.40)
    assert engine.estimate(MARKET, {**_research(), "status": "failed"}, persist=False).prob == pytest.approx(0.40)


def test_extreme_model_output_cannot_drag_the_estimate_to_certainty(store, config):
    est = EstimationEngine(store, config).estimate({**MARKET, "prob": 0.5}, _research(prob=0.999, quality=1.0, samples=(0.999, 0.999, 0.999)), persist=False)
    assert est.prob <= 0.98
    assert SIGMA_MIN <= est.sigma <= SIGMA_MAX
    # shift is bounded in log-odds no matter what the weights are
    shift = math.log(est.prob / (1 - est.prob))
    assert abs(shift) <= 1.5 + 1e-3  # (stored probability is rounded to 4 places)


def test_registry_versions_activate_and_roll_back(store, config):
    registry = ModelRegistry(store)
    engine = EstimationEngine(store, config)
    base = engine.estimate(MARKET, _research(), persist=False).prob

    v1 = registry.register("ensemble", {"w_llm": {"1": 0.0, "2": 0.0}}, {"note": "llm off"})
    assert engine.estimate(MARKET, _research(), persist=False).prob == pytest.approx(base)  # candidates have no effect
    registry.activate(v1, "tester")
    assert engine.estimate(MARKET, _research(), persist=False).prob == pytest.approx(0.40)

    v2 = registry.register("ensemble", {"w_llm": {"1": 0.1, "2": 0.6}}, {})
    registry.activate(v2, "tester")
    assert registry.active("ensemble")["version"] == v2 and registry.get(v1)["status"] == "retired"
    assert registry.rollback("ensemble", "tester") == v1
    assert registry.active("ensemble")["version"] == v1
    actions = [r["action"] for r in store.query("SELECT action FROM audit_log ORDER BY id")]
    assert actions.count("model.activate") == 3 and "model.rollback" in actions and actions.count("model.register") == 2


def test_stat_model_is_used_only_when_active_and_given_history(store, config):
    # Disable ε-contamination so the logit shift equals the model contribution exactly.
    config = config.model_copy(update={"strategy": config.strategy.model_copy(update={"contamination_epsilon": 0.0})})
    registry = ModelRegistry(store)
    names = list(FEATURE_NAMES)
    coef = [0.0] * len(names)
    coef[names.index("logit_p")] = 1.0
    params = {"kind": "logistic", "feature_names": names, "mean": [0.0] * len(names), "scale": [1.0] * len(names), "coef": coef, "intercept": 0.5, "shrink": 0.5, "sigma": 0.05}
    registry.activate(registry.register("stat", params, {}), "tester")
    engine = EstimationEngine(store, config)
    history = PriceHistory.from_rows([[time.time() - 5000, 0.5, 0.4, 20, 0]])
    with_history = engine.estimate(MARKET, None, history, persist=False)
    without = engine.estimate(MARKET, None, None, persist=False)
    assert with_history.prob > 0.40 and "stat" in with_history.components
    assert without.prob == pytest.approx(0.40) and "stat" not in without.components
    # intercept +0.5 at shrink 0.5 -> +0.25 log-odds
    assert math.log(with_history.prob / (1 - with_history.prob)) - math.log(0.4 / 0.6) == pytest.approx(0.25, abs=1e-3)


def test_features_only_see_the_past():
    now = 1_000_000.0
    past = [[now - 86400 * 3, 0.5, 0.45, 50, 0], [now - 3600, 0.45, 0.40, 30, 1]]
    future = [[now + 60, 0.40, 0.90, 500, 2], [now + 7200, 0.90, 0.95, 100, 3]]
    kwargs = dict(prob=0.40, now=now, created_time=now - 86400 * 10, total_liquidity=1000, question="Will X happen by June?", category="ai")
    a = build_features(history=PriceHistory.from_rows(past), **kwargs)
    b = build_features(history=PriceHistory.from_rows(past + future), **kwargs)
    assert a == b
    assert set(a) == set(FEATURE_NAMES)
    assert not any("close" in name or "resol" in name for name in FEATURE_NAMES)


# ---- sizing ---------------------------------------------------------------
POOL = Pool(yes=3000.0, no=2000.0, p=0.5)  # price 0.40, deep pool
PARAMS = SizingParams()


def test_kelly_formula():
    assert kelly_fraction(0.6, 0.5) == pytest.approx(0.2)
    assert kelly_fraction(0.5, 0.5) == 0 and kelly_fraction(0.3, 0.5) == 0
    assert kelly_fraction(0.6, 1.0) == 0 and kelly_fraction(0.6, 0.0) == 0


def test_picks_the_underpriced_side():
    yes = size_entry(p_yes=0.55, sigma=0.03, pool=POOL, bankroll=10_000, params=PARAMS)
    no = size_entry(p_yes=0.25, sigma=0.03, pool=POOL, bankroll=10_000, params=PARAMS)
    assert yes.ok and yes.side == "YES" and yes.price == pytest.approx(0.40)
    assert no.ok and no.side == "NO" and no.price == pytest.approx(0.60) and no.p_side == pytest.approx(0.75)


@pytest.mark.parametrize(
    "p_yes,sigma,reason",
    [
        (0.44, 0.01, "edge_below_minimum"),
        (0.47, 0.08, "edge_within_uncertainty"),  # 7 points of edge, but the estimate is +-8
        (0.40, 0.03, "edge_below_minimum"),
    ],
)
def test_no_trade_without_an_edge_that_clears_uncertainty(p_yes, sigma, reason):
    out = size_entry(p_yes=p_yes, sigma=sigma, pool=POOL, bankroll=10_000, params=PARAMS)
    assert not out.ok and out.reason == reason and out.amount == 0


def test_extreme_prices_are_never_bought():
    cheap = Pool(yes=9900.0, no=100.0, p=0.5)  # price ~0.01
    out = size_entry(p_yes=0.30, sigma=0.02, pool=cheap, bankroll=10_000, params=PARAMS)
    assert not out.ok and out.reason == "price_out_of_range"


def test_size_respects_every_cap_and_never_exceeds_fractional_kelly():
    huge_edge = size_entry(p_yes=0.90, sigma=0.03, pool=POOL, bankroll=10_000, params=PARAMS)
    assert huge_edge.ok
    assert huge_edge.amount <= PARAMS.max_order_mana
    assert huge_edge.amount <= PARAMS.max_position_frac * 10_000
    full_kelly = kelly_fraction(huge_edge.p_cons, huge_edge.price) * 10_000
    assert huge_edge.amount <= PARAMS.kelly_multiplier * full_kelly + 1
    _, after = amm_buy(POOL, "YES", huge_edge.amount)
    assert after.prob - POOL.prob <= PARAMS.max_price_impact + 1e-9

    small = size_entry(p_yes=0.50, sigma=0.03, pool=POOL, bankroll=2_000, params=PARAMS)
    assert small.ok and small.limits[-1] == "kelly"
    assert small.amount == pytest.approx(math.floor(0.25 * (0.47 - 0.40) / 0.60 * 2_000))


def test_order_never_pushes_the_price_past_the_conservative_estimate():
    thin = Pool(yes=150.0, no=100.0, p=0.5)  # price 0.40, tiny pool
    out = size_entry(p_yes=0.50, sigma=0.03, pool=thin, bankroll=100_000, params=PARAMS)
    if out.ok:
        assert out.prob_after <= 0.47 + 1e-9
        assert out.limits[-1] == "price_impact"
    else:
        assert out.reason == "ev_below_minimum" or out.reason.startswith("size_below_minimum")


def test_ev_accounts_for_slippage_and_hurdle_rate():
    out = size_entry(p_yes=0.55, sigma=0.03, pool=POOL, bankroll=10_000, params=PARAMS)
    assert out.avg_price > out.price  # paid more than the quoted price
    assert out.ev_per_mana == pytest.approx(out.p_side / out.avg_price - 1)
    assert out.ev_conservative < out.ev_per_mana
    far = size_entry(p_yes=0.50, sigma=0.03, pool=POOL, bankroll=10_000, params=PARAMS, horizon_days=380)
    near = size_entry(p_yes=0.50, sigma=0.03, pool=POOL, bankroll=10_000, params=PARAMS, horizon_days=20)
    assert near.ok and not far.ok and far.reason == "below_opportunity_cost"


def test_caller_limit_and_minimum_size():
    out = size_entry(p_yes=0.60, sigma=0.03, pool=POOL, bankroll=10_000, params=PARAMS, max_amount=40)
    assert out.ok and out.amount == 40 and out.limits[-1] == "caller_limit"
    tiny = size_entry(p_yes=0.60, sigma=0.03, pool=POOL, bankroll=10_000, params=PARAMS, max_amount=3)
    assert not tiny.ok and tiny.reason.startswith("size_below_minimum")
    broke = size_entry(p_yes=0.60, sigma=0.03, pool=POOL, bankroll=0, params=PARAMS)
    assert not broke.ok


def test_no_trade_band_and_kelly_scale_reduce_aggression():
    loose = SizingParams(
        min_edge=0.06, uncertainty_z=1.0, min_ev_per_mana=0.02, max_price_impact=0.25,
        kelly_multiplier=0.25, max_order_mana=10_000, max_position_frac=1.0,
    )
    full = size_entry(p_yes=0.60, sigma=0.03, pool=POOL, bankroll=10_000, params=loose)
    banded = size_entry(
        p_yes=0.55, sigma=0.02, pool=POOL, bankroll=10_000,
        params=SizingParams(**{**loose.__dict__, "min_edge": 0.06, "no_trade_band": 0.20}),
    )
    assert not banded.ok and banded.reason == "inside_no_trade_band"
    scaled = size_entry(
        p_yes=0.60, sigma=0.03, pool=POOL, bankroll=10_000,
        params=SizingParams(**{**loose.__dict__, "kelly_scale": 0.25}),
    )
    assert full.ok and scaled.ok and scaled.amount < full.amount
    assert "kelly_scaled" in scaled.limits


def test_contamination_shrinks_external_estimate_toward_market(store, config):
    from manabot.data.models import DataSignal

    config = config.model_copy(update={"strategy": config.strategy.model_copy(update={"contamination_epsilon": 0.4, "require_research": False})})
    engine = EstimationEngine(store, config)
    signal = DataSignal(
        market_id="m1", source="polymarket", kind="cross_market", yes_prob=0.10, match_score=0.9,
        external_id="x", external_question="Will X happen?", liquidity=50_000, as_of=time.time(),
    )
    raw_cfg = config.model_copy(update={"strategy": config.strategy.model_copy(update={"contamination_epsilon": 0.0})})
    raw = EstimationEngine(store, raw_cfg).estimate(MARKET, None, data_signal=signal, persist=False)
    shrunk = engine.estimate(MARKET, None, data_signal=signal, persist=False)
    assert "contamination" in shrunk.components
    assert abs(shrunk.prob - 0.40) < abs(raw.prob - 0.40)
