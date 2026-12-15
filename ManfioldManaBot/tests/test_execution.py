import time

import pytest

from manabot.bot import Bot
from manabot.execution.engine import LIVE_CONFIRM_KEY, limit_for_buy
from manabot.strategy.signals import Signal

from .conftest import FakeLLM, FakeManifold, make_config, news_transport


def _signal(kind="buy", market_id="m-launch", amount=100.0, shares=0.0, market_prob=0.40, max_side_price=0.50, side="YES") -> Signal:
    return Signal(
        market_id=market_id, strategy="ensemble_edge", kind=kind, side=side, market_prob=market_prob, est_prob=0.55, sigma=0.05, edge=0.15,
        ev_per_mana=0.3, ev_conservative=0.2, kelly_fraction=0.01, amount=amount, shares=shares, avg_price=0.41, score=1.0,
        category="science", cluster_id=market_id, max_side_price=max_side_price,
    )


async def _bot(tmp_path, monkeypatch, manifold, *, armed=False, **sections) -> Bot:
    config = make_config(tmp_path, monkeypatch, armed=armed, **sections)
    return Bot(config, manifold_transport=manifold.transport, source_transport=news_transport(), llm_provider=FakeLLM())


def _confirm_live(bot: Bot) -> None:
    bot.store.kv_set(LIVE_CONFIRM_KEY, {"confirmed": True, "ts": time.time(), "actor": "test"})


# ---- limit price ----------------------------------------------------------
@pytest.mark.parametrize(
    "side,prob,after,max_price,expected",
    [
        ("YES", 0.40, 0.43, 0.60, 0.45),  # simulated end price plus slippage
        ("YES", 0.40, 0.41, 0.415, 0.41),  # conservative estimate binds, rounded down
        ("YES", 0.40, 0.40, 0.405, None),  # no whole-percent price between the market and the estimate
        ("YES", 0.40, 0.40, 0.35, None),  # estimate below market: nothing to buy
        ("NO", 0.60, 0.57, 0.60, 0.55),  # NO: limits are floors on the YES probability
        ("NO", 0.60, 0.59, 0.415, 0.59),  # estimate floor 0.585 rounds up to 0.59
        ("NO", 0.60, 0.60, 0.30, None),
    ],
)
def test_limit_price_never_exceeds_what_the_side_is_worth(side, prob, after, max_price, expected):
    assert limit_for_buy(side, prob, after, max_price, 0.02) == expected


# ---- paper ---------------------------------------------------------------
async def test_paper_buy_fills_against_the_real_pool_and_touches_nothing_live(bot: Bot, manifold: FakeManifold):
    state = await bot.portfolio.load("paper")
    assert state.balance == 10_000  # paper account starts from the real balance, read once
    result = await bot.execution.execute(_signal(), state, cycle_id="c1")
    assert result.status == "filled" and result.filled_amount == pytest.approx(100)
    assert 0.40 < result.avg_price < 0.44

    after = await bot.portfolio.load("paper")
    position = after.position("m-launch")
    assert after.balance == pytest.approx(9_900) and position.side == "YES" and position.source == "bot"
    assert position.shares == pytest.approx(result.filled_shares) and position.cost_basis == pytest.approx(100)
    order = bot.store.one("SELECT * FROM orders")
    assert order["mode"] == "paper" and order["status"] == "filled" and order["prob_after"] < order["limit_prob"] <= 0.50
    audit = bot.store.one("SELECT * FROM audit_log WHERE action = 'order.executed'")
    assert audit and '"mode": "paper"' in audit["details"]
    assert manifold.posts == []  # nothing was ever sent to Manifold
    assert manifold.markets["m-launch"]["probability"] == pytest.approx(0.40)  # and the real market is untouched


async def test_same_order_cannot_be_recorded_twice(tmp_path, monkeypatch, manifold):
    bot = await _bot(tmp_path, monkeypatch, manifold, risk={"market_cooldown_hours": 0})
    state = await bot.portfolio.load("paper")
    first = await bot.execution.execute(_signal(), state, cycle_id="c1")
    second = await bot.execution.execute(_signal(), await bot.portfolio.load("paper"), cycle_id="c1")
    assert first.executed and second.status == "duplicate"
    assert bot.store.scalar("SELECT COUNT(*) FROM orders") == 1
    assert (await bot.portfolio.load("paper")).balance == pytest.approx(9_900)
    await bot.close()


async def test_cooldown_blocks_a_repeat_entry_by_default(bot: Bot):
    await bot.execution.execute(_signal(), await bot.portfolio.load("paper"), cycle_id="c1")
    again = await bot.execution.execute(_signal(), await bot.portfolio.load("paper"), cycle_id="c2")
    assert again.status == "blocked" and "cooldown" in again.reason


async def test_order_is_refused_if_the_price_moved_or_the_edge_is_gone(bot: Bot, manifold: FakeManifold):
    state = await bot.portfolio.load("paper")
    manifold.set_prob("m-launch", 0.47)
    moved = await bot.execution.execute(_signal(market_prob=0.40), state, cycle_id="c1")
    assert moved.status == "blocked" and "price moved" in moved.reason
    manifold.set_prob("m-launch", 0.42)
    no_edge = await bot.execution.execute(_signal(market_prob=0.40, max_side_price=0.42), state, cycle_id="c2")
    assert no_edge.status == "blocked" and "no edge" in no_edge.reason
    assert bot.store.scalar("SELECT COUNT(*) FROM orders") == 0


async def test_risk_manager_has_the_last_word_inside_the_engine(bot: Bot):
    state = await bot.portfolio.load("paper")
    huge = await bot.execution.execute(_signal(amount=5_000), state, cycle_id="c1")
    assert huge.executed and huge.filled_amount <= 250  # max_order_mana, whatever the signal asked for
    bot.risk.engage_kill_switch("test", "tester")
    blocked = await bot.execution.execute(_signal(market_id="m-ipo", market_prob=0.55, max_side_price=0.65), await bot.portfolio.load("paper"), cycle_id="c2")
    assert blocked.status == "blocked" and "kill switch" in blocked.reason


async def test_paper_sell_closes_the_position_and_realises_pnl(bot: Bot):
    bought = await bot.execution.execute(_signal(), await bot.portfolio.load("paper"), cycle_id="c1")
    state = await bot.portfolio.load("paper")
    sold = await bot.execution.execute(_signal(kind="sell", shares=bought.filled_shares), state, cycle_id="c2")
    assert sold.status == "filled" and sold.pnl < 0  # bought above 0.40, sold below it: a round trip costs slippage
    after = await bot.portfolio.load("paper")
    assert after.position("m-launch") is None
    assert after.balance == pytest.approx(10_000 + sold.pnl)
    assert after.realized_pnl == pytest.approx(sold.pnl)


async def test_paper_state_survives_a_restart(tmp_path, monkeypatch, manifold):
    bot = await _bot(tmp_path, monkeypatch, manifold)
    await bot.execution.execute(_signal(), await bot.portfolio.load("paper"), cycle_id="c1")
    await bot.close()
    bot.store.close()

    manifold.user["balance"] = 55_555.0  # the real balance changing must not reset the paper account
    reborn = await _bot(tmp_path, monkeypatch, manifold)
    state = await reborn.portfolio.load("paper")
    assert state.balance == pytest.approx(9_900) and state.position("m-launch") is not None
    again = await reborn.execution.execute(_signal(), state, cycle_id="c1")
    assert not again.executed  # same order key and still inside the cooldown
    assert reborn.store.scalar("SELECT COUNT(*) FROM orders") == 1
    await reborn.close()
    reborn.store.close()


# ---- live gating ----------------------------------------------------------
async def test_live_orders_are_refused_unless_armed_and_confirmed(tmp_path, monkeypatch, manifold):
    bot = await _bot(tmp_path, monkeypatch, manifold, armed=False)
    state = await bot.portfolio.load("live")
    _confirm_live(bot)  # confirmation alone is not enough
    result = await bot.execution.execute(_signal(), state, cycle_id="c1")
    assert result.status == "blocked" and "not armed" in result.reason
    await bot.close()

    armed = await _bot(tmp_path / "b", monkeypatch, manifold, armed=True)
    state = await armed.portfolio.load("live")
    result = await armed.execution.execute(_signal(), state, cycle_id="c1")  # armed alone is not enough either
    assert result.status == "blocked" and "not been confirmed" in result.reason
    assert manifold.posts == []
    assert not bot.client.writes_enabled and not armed.client.writes_enabled
    await armed.close()


async def test_live_buy_sends_exactly_one_limit_order_and_audits_it(tmp_path, monkeypatch, manifold):
    bot = await _bot(tmp_path, monkeypatch, manifold, armed=True)
    _confirm_live(bot)
    state = await bot.portfolio.load("live")
    result = await bot.execution.execute(_signal(), state, cycle_id="c1")
    assert result.status == "filled" and result.filled_amount == pytest.approx(100)
    assert manifold.posts == ["/v0/bet"]
    bet = manifold.bets[0]
    assert 0.42 < bet["limitProb"] <= 0.50 and bet["orderAmount"] == 100 and bet["outcome"] == "YES"
    order = bot.store.one("SELECT * FROM orders")
    assert order["mode"] == "live" and order["bet_id"] == bet["id"] and order["status"] == "filled"
    actions = [r["action"] for r in bot.store.query("SELECT action FROM audit_log ORDER BY id")]
    assert actions.index("order.submitted") < actions.index("order.executed")  # written before the request, then confirmed
    await bot.close()


async def test_partially_filled_live_order_has_its_remainder_cancelled(tmp_path, monkeypatch, manifold):
    bot = await _bot(tmp_path, monkeypatch, manifold, armed=True, risk={"max_order_mana": 2000, "max_position_frac": 0.10, "max_new_capital_per_cycle_frac": 0.2})
    _confirm_live(bot)
    state = await bot.portfolio.load("live")
    result = await bot.execution.execute(_signal(amount=900, max_side_price=0.50), state, cycle_id="c1")
    assert result.status == "partial" and 0 < result.filled_amount < 900
    assert manifold.posts == ["/v0/bet", f"/v0/bet/cancel/{manifold.bets[0]['id']}"]
    assert manifold.markets["m-launch"]["probability"] == pytest.approx(0.50, abs=1e-6)  # stopped at the conservative estimate
    await bot.close()


@pytest.mark.parametrize("failure", ["timeout", "500"])
async def test_ambiguous_write_is_never_resent_and_is_reconciled_from_bet_history(tmp_path, monkeypatch, manifold, failure):
    bot = await _bot(tmp_path, monkeypatch, manifold, armed=True)
    _confirm_live(bot)
    manifold.post_failure, manifold.apply_failed_posts = failure, True  # the bet lands but we never hear back
    state = await bot.portfolio.load("live")
    result = await bot.execution.execute(_signal(), state, cycle_id="c1")
    assert result.status == "unknown"
    manifold.post_failure = None

    retry = await bot.execution.execute(_signal(), state, cycle_id="c2")
    assert retry.status == "blocked" and "unresolved" in retry.reason
    assert manifold.posts == ["/v0/bet"]  # one request, ever

    counts = await bot.execution.reconcile_orders()
    assert counts["matched"] == 1
    order = bot.store.one("SELECT * FROM orders")
    assert order["status"] == "filled" and order["bet_id"] == manifold.bets[0]["id"] and order["filled_amount"] == pytest.approx(100)
    assert manifold.posts == ["/v0/bet"]
    await bot.close()


async def test_ambiguous_write_that_never_landed_is_closed_out_without_resending(tmp_path, monkeypatch, manifold):
    bot = await _bot(tmp_path, monkeypatch, manifold, armed=True)
    _confirm_live(bot)
    manifold.post_failure = "500"
    state = await bot.portfolio.load("live")
    assert (await bot.execution.execute(_signal(), state, cycle_id="c1")).status == "unknown"
    manifold.post_failure = None
    assert (await bot.execution.reconcile_orders())["waiting"] == 1  # too soon to conclude anything
    bot.store.execute("UPDATE orders SET submitted_ts = submitted_ts - 600")
    assert (await bot.execution.reconcile_orders())["not_placed"] == 1
    assert bot.store.one("SELECT status FROM orders")["status"] == "not_placed"
    assert manifold.posts == ["/v0/bet"] and manifold.bets == []
    await bot.close()


async def test_rejected_live_order_is_recorded_and_not_retried(tmp_path, monkeypatch, manifold):
    bot = await _bot(tmp_path, monkeypatch, manifold, armed=True)
    _confirm_live(bot)
    manifold.post_failure = "400"
    result = await bot.execution.execute(_signal(), await bot.portfolio.load("live"), cycle_id="c1")
    assert result.status == "rejected" and manifold.posts == ["/v0/bet"]
    assert bot.store.one("SELECT status FROM orders")["status"] == "rejected"
    await bot.close()


async def test_live_portfolio_tags_manual_positions_as_external_and_will_not_sell_them(tmp_path, monkeypatch, manifold):
    manifold.add_position("m-ipo", "YES", shares=400, invested=180)
    bot = await _bot(tmp_path, monkeypatch, manifold, armed=True)
    _confirm_live(bot)
    state = await bot.portfolio.load("live")
    position = state.position("m-ipo")
    assert position.source == "external" and position.value == pytest.approx(220)
    assert state.net_worth == pytest.approx(10_220)
    sell = _signal(kind="sell", market_id="m-ipo", shares=400, market_prob=0.55)
    result = await bot.execution.execute(sell, state, cycle_id="c1")
    assert result.status == "blocked" and "outside this system" in result.reason
    assert manifold.posts == []
    await bot.close()


async def test_unexplained_balance_gain_does_not_pause(tmp_path, monkeypatch, manifold):
    bot = await _bot(tmp_path, monkeypatch, manifold, armed=True)
    _confirm_live(bot)
    await bot.portfolio.load("live")
    manifold.user["balance"] += 900  # deposit / timing noise — never pause on gains
    state = await bot.portfolio.load("live")
    assert not bot.risk.pause().get("active")
    await bot.close()


async def test_large_unexplained_loss_pauses_live_entries(tmp_path, monkeypatch, manifold):
    bot = await _bot(tmp_path, monkeypatch, manifold, armed=True)
    _confirm_live(bot)
    await bot.portfolio.load("live")
    manifold.user["balance"] -= 1100  # >10% unexplained loss, under drawdown kill
    state = await bot.portfolio.load("live")
    assert bot.risk.pause()["active"]
    result = await bot.execution.execute(_signal(), state, cycle_id="c1")
    assert result.status == "blocked" and "paused" in result.reason and manifold.posts == []
    await bot.close()


async def test_a_display_refresh_changes_no_trading_state(tmp_path, monkeypatch, manifold):
    """The dashboard reloads the live portfolio every few seconds, possibly while an order is
    in flight (balance already moved, order row not yet updated). That view must not sync the
    position cache, move the activity checkpoint, raise the drawdown peak, or pause trading."""
    bot = await _bot(tmp_path, monkeypatch, manifold, armed=True)
    _confirm_live(bot)
    await bot.portfolio.load("live")  # the trading loop's own sync
    before = {key: bot.store.kv_get(key) for key in ("live.last_sync", "live.peak_net_worth", "live.day_start")}

    manifold.user["balance"] -= 1500
    manifold.add_position("m-ipo", "YES", shares=400, invested=180)
    seen = await bot.portfolio.load("live", observe=True)

    assert seen.balance == pytest.approx(8_500) and seen.position("m-ipo") is not None  # the view itself is current
    assert seen.peak_net_worth == pytest.approx(10_000) and seen.drawdown > 0
    assert not bot.risk.pause().get("active")
    assert {key: bot.store.kv_get(key) for key in before} == before
    assert bot.store.scalar("SELECT COUNT(*) FROM positions WHERE mode = 'live'") == 0

    manifold.user["balance"] += 5_000  # a new high: shown, but only the trading loop records it
    assert (await bot.portfolio.load("live", observe=True)).peak_net_worth > 10_000
    assert bot.store.kv_get("live.peak_net_worth") == before["live.peak_net_worth"]
    manifold.user["balance"] -= 5_000

    # The trading loop's next sync still judges the same large loss, and still catches it.
    await bot.portfolio.load("live")
    assert bot.risk.pause()["active"]
    assert bot.store.scalar("SELECT COUNT(*) FROM positions WHERE mode = 'live'") == 1
    await bot.close()


# ---- sizing and execution agree -------------------------------------------
@pytest.mark.parametrize("p_yes,prob", [(0.5043, 0.40), (0.47, 0.40), (0.30, 0.42), (0.62, 0.55), (0.10, 0.25)])
def test_an_order_sized_at_the_price_bound_fills_completely_at_its_own_limit(p_yes, prob):
    """Manifold limits are whole percents. Sizing must plan against the limit the order can
    actually carry, or every order capped by price would come back partially filled."""
    from manabot.manifold.cpmm import Pool, simulate_buy
    from manabot.strategy.sizing import SizingParams, size_entry

    liquidity = 2000.0
    pool = Pool(yes=liquidity * (1 - prob) / 0.5, no=liquidity * prob / 0.5, p=0.5)
    assert pool.prob == pytest.approx(prob)
    sizing = size_entry(p_yes=p_yes, sigma=0.03, pool=pool, bankroll=50_000, params=SizingParams(max_price_impact=0.25, max_order_mana=5000))
    assert sizing.ok, sizing.reason
    assert "price_impact" in sizing.limits  # the binding cap is the price bound, the case that used to misbehave
    assert sizing.max_side_price * 100 == pytest.approx(round(sizing.max_side_price * 100), abs=1e-6)

    limit = limit_for_buy(sizing.side, pool.prob, sizing.prob_after, sizing.max_side_price, 0.02)
    assert limit is not None
    fill, _ = simulate_buy(pool, sizing.side, sizing.amount, limit_prob=limit)
    assert fill.spent == pytest.approx(sizing.amount) and fill.unfilled == pytest.approx(0, abs=1e-6)
    # and the limit never lets the order pay more than the side is worth
    side_price_after = fill.prob_after if sizing.side == "YES" else 1 - fill.prob_after
    assert side_price_after <= sizing.max_side_price + 1e-9 < sizing.p_cons


def test_no_order_is_proposed_when_no_whole_percent_limit_fits():
    from manabot.manifold.cpmm import Pool
    from manabot.strategy.sizing import SizingParams, size_entry

    # NO costs 0.80 and is conservatively worth 0.8095 after the EV margin: no whole-percent price lies between.
    pool = Pool(yes=3200.0, no=800.0, p=0.5)
    sizing = size_entry(p_yes=0.12, sigma=0.03, pool=pool, bankroll=50_000, params=SizingParams())
    assert not sizing.ok and sizing.reason == "no_room_below_limit_price"
