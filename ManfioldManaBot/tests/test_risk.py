import time

import pytest

from manabot.portfolio.state import PortfolioState, PositionView
from manabot.risk.manager import CycleBudget, OrderIntent, RiskManager

from .conftest import make_config


def _market(market_id="m1", **overrides):
    now = time.time()
    row = {
        "id": market_id, "outcome_type": "BINARY", "mechanism": "cpmm-1", "token": "MANA", "is_resolved": 0,
        "close_time": now + 30 * 86400, "price_ts": now, "prob": 0.4,
    }
    row.update(overrides)
    return row


def _state(balance=10_000.0, positions=(), **overrides):
    state = PortfolioState(mode="paper", ts=time.time(), balance=balance, positions=list(positions))
    state.peak_net_worth = overrides.pop("peak", state.net_worth)
    state.day_start_net_worth = overrides.pop("day_start", state.net_worth)
    for key, value in overrides.items():
        setattr(state, key, value)
    return state


def _pos(market_id="m1", side="YES", value=100.0, cost=100.0, source="bot", category="ai", cluster=""):
    return PositionView(market_id=market_id, question="q", side=side, shares=value / 0.5, cost_basis=cost, value=value, price=0.5, source=source, category=category, cluster_id=cluster or market_id)


def _buy(amount=100.0, market_id="m1", **kw):
    return OrderIntent(market_id=market_id, side="YES", kind="buy", amount=amount, category=kw.pop("category", "ai"), cluster_id=kw.pop("cluster_id", market_id), **kw)


@pytest.fixture
def risk(store, config):
    return RiskManager(store, config)


def test_a_normal_order_passes_unchanged(risk):
    decision = risk.check(_buy(100), _state(), _market())
    assert decision.allowed and decision.amount == 100 and decision.reasons == []


def test_kill_switch_blocks_buys_and_sells_until_released(risk, store):
    risk.engage_kill_switch("manual stop", "tester")
    state = _state(positions=[_pos()])
    assert not risk.check(_buy(), state, _market()).allowed
    sell = OrderIntent(market_id="m1", side="YES", kind="sell", shares=10)
    assert not risk.check(sell, state, _market()).allowed
    risk.release_kill_switch("tester")
    assert risk.check(sell, state, _market()).allowed
    actions = [r["action"] for r in store.query("SELECT action FROM audit_log ORDER BY id")]
    assert actions == ["kill_switch.engaged", "kill_switch.released"]


@pytest.mark.parametrize(
    "overrides,fragment",
    [
        ({"outcome_type": "MULTIPLE_CHOICE"}, "unsupported market mechanism"),
        ({"mechanism": "perp-1"}, "unsupported market mechanism"),
        ({"token": "CASH"}, "not a mana market"),
        ({"is_resolved": 1}, "resolved"),
        ({"close_time": time.time() - 5}, "closed"),
        ({"price_ts": time.time() - 3600}, "old"),
        ({"id": "other"}, "does not match"),
    ],
)
def test_unsupported_or_stale_markets_are_refused(risk, overrides, fragment):
    decision = risk.check(_buy(), _state(), _market(**overrides))
    assert not decision.allowed and fragment in decision.reason


def test_position_cap_counts_existing_exposure(risk):
    # 5% of 10,000 net worth = 500 per market; 420 already there (at cost, even though it is now worth less).
    state = _state(balance=9_700, positions=[_pos(value=300, cost=420)])
    decision = risk.check(_buy(200), state, _market())
    assert decision.allowed and decision.amount == pytest.approx(80, abs=1)
    assert "reduced by max_position_frac" in decision.reason
    full = _state(balance=9_500, positions=[_pos(value=500, cost=500)])
    blocked = risk.check(_buy(200), full, _market())
    assert not blocked.allowed and "max_position_frac" in blocked.reason


def test_event_cluster_and_category_caps(risk):
    # cluster cap 8% = 800: two other markets on the same event already hold 700.
    positions = [_pos("a", value=350, cost=350, cluster="evt"), _pos("b", value=350, cost=350, cluster="evt")]
    decision = risk.check(_buy(200, market_id="c", cluster_id="evt"), _state(balance=9_300, positions=positions), _market("c"))
    assert decision.allowed and decision.amount == pytest.approx(100, abs=1) and "max_event_frac" in decision.reason
    # category cap 25% = 2,500
    many = [_pos(f"p{i}", value=245, cost=245, category="politics") for i in range(10)]
    decision = risk.check(_buy(200, market_id="new", category="politics"), _state(balance=7_550, positions=many), _market("new"))
    assert decision.allowed and decision.amount == pytest.approx(50, abs=1) and "max_category_frac" in decision.reason


def test_cash_reserve_is_never_spent(tmp_path, monkeypatch, store):
    config = make_config(tmp_path, monkeypatch, risk={"max_utilization_frac": 0.90, "max_new_capital_per_cycle_frac": 0.20})
    risk = RiskManager(store, config)
    state = _state(balance=1_080, positions=[_pos("z", value=4000, cost=4000, category="x")])
    decision = risk.check(_buy(200), state, _market())
    assert decision.allowed and decision.amount == 80 and "min_cash_reserve" in decision.reason
    blocked = risk.check(_buy(200), _state(balance=1_002), _market())
    assert not blocked.allowed and "min_cash_reserve" in blocked.reason


def test_utilisation_cap(tmp_path, monkeypatch, store):
    config = make_config(tmp_path, monkeypatch, risk={"max_utilization_frac": 0.30, "max_category_frac": 0.50})
    risk = RiskManager(store, config)
    positions = [_pos(f"p{i}", value=290, cost=290, category=f"c{i % 4}") for i in range(10)]  # 2,900 of 10,000 at risk
    decision = risk.check(_buy(200, market_id="new", category="fresh"), _state(balance=7_100, positions=positions), _market("new"))
    assert decision.allowed and decision.amount == pytest.approx(100, abs=1) and "max_utilization_frac" in decision.reason


def test_per_cycle_capital_and_order_limits(risk):
    budget = CycleBudget()
    state = _state()
    spent = 0.0
    for i in range(5):
        decision = risk.check(_buy(100, market_id=f"m{i}"), state, _market(f"m{i}"), budget=budget)
        if decision.allowed:
            budget.commit(_buy(100, market_id=f"m{i}"), decision.amount, True)
            spent += decision.amount
    assert spent == pytest.approx(300)  # 3% of net worth per cycle
    budget = CycleBudget(orders=5)
    assert "max orders per cycle" in risk.check(_buy(10), state, _market(), budget=budget).reason


def test_max_open_positions_counts_bot_positions_only(tmp_path, monkeypatch, store):
    config = make_config(tmp_path, monkeypatch, risk={"max_open_positions": 2, "max_category_frac": 0.5})
    risk = RiskManager(store, config)
    external = [_pos(f"e{i}", value=50, cost=50, source="external", category=f"c{i}") for i in range(5)]
    one_bot = external + [_pos("b1", value=50, cost=50)]
    assert risk.check(_buy(market_id="new"), _state(balance=9_000, positions=one_bot), _market("new")).allowed
    two_bot = one_bot + [_pos("b2", value=50, cost=50, category="z")]
    blocked = risk.check(_buy(market_id="new"), _state(balance=9_000, positions=two_bot), _market("new"))
    assert not blocked.allowed and "max open positions" in blocked.reason
    # adding to an existing position is not a new position
    assert risk.check(_buy(market_id="b1"), _state(balance=9_000, positions=two_bot), _market("b1")).allowed


def test_daily_loss_halts_entries_but_not_exits(risk):
    state = _state(balance=9_600, positions=[_pos(value=50, cost=100)], day_start=10_000, peak=10_000)
    assert state.daily_loss == pytest.approx(0.035)
    decision = risk.check(_buy(market_id="m2"), state, _market("m2"))
    assert not decision.allowed and "daily loss" in decision.reason
    sell = OrderIntent(market_id="m1", side="YES", kind="sell", shares=50)
    assert risk.check(sell, state, _market()).allowed
    assert not risk.kill_switch().get("active")


def test_drawdown_breach_trips_the_kill_switch(risk, store):
    state = _state(balance=8_400, peak=10_000, day_start=8_450)
    decision = risk.check(_buy(), state, _market())
    assert not decision.allowed and risk.kill_switch()["active"]
    assert "drawdown" in risk.kill_switch()["reason"]
    assert store.scalar("SELECT COUNT(*) FROM audit_log WHERE action = 'kill_switch.engaged'") == 1


def test_api_failures_stale_portfolio_and_pause_halt_entries(risk):
    assert "consecutive API failures" in risk.check(_buy(), _state(), _market(), api_failures=5).reason
    stale = _state()
    stale.ts = time.time() - 600
    assert "old" in risk.check(_buy(), stale, _market()).reason
    assert "unavailable" in risk.check(_buy(), _state(data_ok=False), _market()).reason
    risk.set_pause(True, "unexpected account activity", "system")
    assert "paused" in risk.check(_buy(), _state(), _market()).reason
    risk.set_pause(False, "reviewed", "tester")
    assert risk.check(_buy(), _state(), _market()).allowed


def test_never_buys_against_or_sells_what_it_does_not_manage(risk):
    held_no = _state(positions=[_pos(side="NO")])
    assert "opposite side" in risk.check(_buy(), held_no, _market()).reason
    external = _state(positions=[_pos(source="external")])
    sell = OrderIntent(market_id="m1", side="YES", kind="sell", shares=10)
    assert "outside this system" in risk.check(sell, external, _market()).reason
    assert "no position" in risk.check(sell, _state(), _market()).reason
    assert risk.check(OrderIntent(market_id="m1", side="YES", kind="sell", shares=1e9), _state(positions=[_pos()]), _market()).amount == 200


def test_cooldown_after_a_recent_entry(risk, store):
    now = time.time()
    store.insert("orders", {"client_key": "k1", "mode": "paper", "market_id": "m1", "side": "YES", "kind": "buy", "amount": 50, "status": "filled", "created_ts": now - 3600, "updated_ts": now})
    assert "cooldown" in risk.check(_buy(), _state(), _market()).reason
    assert risk.check(_buy(market_id="m2"), _state(), _market("m2")).allowed
    live_state = _state()
    live_state.mode = "live"
    assert risk.check(_buy(), live_state, _market()).allowed  # ledgers are separate


def test_malformed_orders_are_refused(risk):
    assert not risk.check(OrderIntent(market_id="m1", side="MAYBE", kind="buy", amount=10), _state(), _market()).allowed
    assert not risk.check(OrderIntent(market_id="m1", side="YES", kind="short", amount=10), _state(), _market()).allowed
    assert not risk.check(_buy(-5), _state(), _market()).allowed
    assert not risk.check(_buy(float("nan")), _state(), _market()).allowed
