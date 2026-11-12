import math

import pytest

from manabot.manifold.cpmm import (
    BookOrder,
    Pool,
    amm_amount_to_prob,
    amm_buy,
    max_buy_for_impact,
    pool_from_prob,
    simulate_buy,
    simulate_sell,
)


@pytest.mark.parametrize("p", [0.5, 0.3, 0.8])
@pytest.mark.parametrize("outcome", ["YES", "NO"])
def test_buy_preserves_invariant_and_moves_price_the_right_way(p, outcome):
    pool = Pool(yes=800.0, no=1200.0, p=p)
    shares, after = amm_buy(pool, outcome, 100.0)
    assert math.isclose(after.k, pool.k, rel_tol=1e-9)
    assert shares > 100.0  # a share costs less than 1 mana
    assert (after.prob > pool.prob) if outcome == "YES" else (after.prob < pool.prob)


def test_known_values_for_a_balanced_pool():
    # p = 0.5, 1000/1000: constant-product. Buying 100 YES leaves y*n = 1e6 with n = 1100.
    pool = Pool(yes=1000.0, no=1000.0, p=0.5)
    shares, after = amm_buy(pool, "YES", 100.0)
    assert math.isclose(after.no, 1100.0)
    assert math.isclose(after.yes, 1_000_000 / 1100.0, rel_tol=1e-9)
    assert math.isclose(shares, 1100.0 - 1_000_000 / 1100.0, rel_tol=1e-9)
    assert math.isclose(after.prob, 1100.0 / (1100.0 + 1_000_000 / 1100.0), rel_tol=1e-9)


@pytest.mark.parametrize("outcome,target", [("YES", 0.6), ("YES", 0.9), ("NO", 0.3), ("NO", 0.05)])
def test_amount_to_prob_round_trips(outcome, target):
    pool = Pool(yes=700.0, no=900.0, p=0.45)
    amount = amm_amount_to_prob(pool, outcome, target)
    _, after = amm_buy(pool, outcome, amount)
    assert math.isclose(after.prob, target, abs_tol=1e-9)


def test_amount_to_prob_is_zero_in_the_wrong_direction():
    pool = Pool(yes=1000.0, no=1000.0, p=0.5)
    assert amm_amount_to_prob(pool, "YES", 0.4) == 0.0
    assert amm_amount_to_prob(pool, "NO", 0.6) == 0.0


def test_limit_price_caps_the_fill():
    pool = Pool(yes=1000.0, no=1000.0, p=0.5)
    execution, after = simulate_buy(pool, "YES", 10_000.0, limit_prob=0.55)
    assert math.isclose(after.prob, 0.55, abs_tol=1e-9)
    assert execution.unfilled > 9_000
    assert execution.avg_price < 0.55

    execution, after = simulate_buy(pool, "NO", 10_000.0, limit_prob=0.45)
    assert math.isclose(after.prob, 0.45, abs_tol=1e-9)
    assert execution.avg_price < 0.55  # NO price never worse than 1 - 0.45


def test_average_price_lies_between_start_and_end_price():
    pool = Pool(yes=1000.0, no=1000.0, p=0.5)
    execution, _ = simulate_buy(pool, "YES", 200.0)
    assert execution.prob_before < execution.avg_price < execution.prob_after
    assert execution.slippage > 0


def test_resting_orders_fill_at_their_limit_before_the_amm_moves_past_it():
    pool = Pool(yes=1000.0, no=1000.0, p=0.5)
    book = [BookOrder(outcome="NO", limit_prob=0.52, remaining=480.0)]  # maker buys NO at 0.48, sells YES at 0.52
    with_book, after_book = simulate_buy(pool, "YES", 600.0, book=book)
    without, after_plain = simulate_buy(pool, "YES", 600.0)
    assert with_book.book_spent > 0
    assert with_book.shares > without.shares  # the book absorbs size at a better price
    assert after_book.prob < after_plain.prob


def test_own_resting_orders_are_never_matched():
    pool = Pool(yes=1000.0, no=1000.0, p=0.5)
    book = [BookOrder(outcome="NO", limit_prob=0.52, remaining=480.0, user_id="me")]
    execution, _ = simulate_buy(pool, "YES", 600.0, book=book, exclude_user="me")
    assert execution.book_spent == 0


def test_fees_reduce_shares():
    pool = Pool(yes=1000.0, no=1000.0, p=0.5)
    free, _ = simulate_buy(pool, "YES", 100.0)
    charged, _ = simulate_buy(pool, "YES", 100.0, fee_rate=0.05)
    assert charged.shares < free.shares
    assert math.isclose(charged.spent + charged.fees, 100.0, rel_tol=1e-9)


@pytest.mark.parametrize("outcome", ["YES", "NO"])
def test_buy_then_sell_loses_only_slippage_and_restores_the_pool(outcome):
    pool = Pool(yes=1000.0, no=1000.0, p=0.5)
    execution, after = simulate_buy(pool, outcome, 100.0)
    proceeds, _, restored = simulate_sell(after, outcome, execution.shares)
    assert math.isclose(proceeds, 100.0, abs_tol=1e-3)  # no fees: a round trip returns the stake
    assert math.isclose(restored.prob, pool.prob, abs_tol=1e-6)


def test_selling_moves_price_against_the_seller():
    pool = Pool(yes=1000.0, no=1000.0, p=0.5)
    proceeds, _, after = simulate_sell(pool, "YES", 200.0)
    assert after.prob < pool.prob
    assert proceeds < 200.0 * pool.prob


def test_pool_from_prob_reconstructs_the_pool_on_the_same_invariant():
    pool = Pool(yes=640.0, no=1330.0, p=0.42)
    rebuilt = pool_from_prob(pool.prob, pool.k, pool.p)
    assert math.isclose(rebuilt.yes, pool.yes, rel_tol=1e-9)
    assert math.isclose(rebuilt.no, pool.no, rel_tol=1e-9)


def test_max_buy_for_impact_respects_both_limits():
    pool = Pool(yes=1000.0, no=1000.0, p=0.5)
    amount = max_buy_for_impact(pool, "YES", 0.04)
    _, after = amm_buy(pool, "YES", amount)
    assert math.isclose(after.prob, 0.54, abs_tol=1e-9)
    capped = max_buy_for_impact(pool, "YES", 0.04, stop_prob=0.52)
    _, after = amm_buy(pool, "YES", capped)
    assert math.isclose(after.prob, 0.52, abs_tol=1e-9)
    assert max_buy_for_impact(pool, "YES", 0.04, stop_prob=0.49) == 0.0
    no_amount = max_buy_for_impact(pool, "NO", 0.04, stop_prob=0.47)
    _, after = amm_buy(pool, "NO", no_amount)
    assert math.isclose(after.prob, 0.47, abs_tol=1e-9)


def test_invalid_pools_are_rejected():
    with pytest.raises(ValueError):
        Pool(yes=0.0, no=100.0, p=0.5)
    with pytest.raises(ValueError):
        Pool(yes=100.0, no=100.0, p=1.0)
