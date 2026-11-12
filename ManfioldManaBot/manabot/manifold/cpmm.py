"""Execution math for Manifold binary markets (mechanism ``cpmm-1``).

The AMM keeps ``y^p * n^(1-p) = k`` where ``y``/``n`` are the YES/NO share pools and
``p`` is the market's weighting constant. The implied YES probability is
``p*n / ((1-p)*y + p*n)``. Formulas mirror Manifold's open-source
``common/src/calculate-cpmm.ts``; the tests check the invariants directly.

Resting limit orders sit alongside the AMM. A taker walks prices in its own
direction: the AMM is traded up to the next resting order's price, that order is
filled at its limit price, and so on until the budget or the taker's own limit
is exhausted.

Loss bound: buying shares costs ``amount`` and each share pays out at most 1 and at
least 0, so the most a buy can lose is the mana spent. That holds for cpmm-1 binary
markets only, which is why the system refuses every other mechanism.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

EPS = 1e-9


@dataclass(frozen=True)
class Pool:
    yes: float
    no: float
    p: float

    def __post_init__(self) -> None:
        if not (self.yes > 0 and self.no > 0 and 0 < self.p < 1):
            raise ValueError(f"invalid pool: yes={self.yes} no={self.no} p={self.p}")

    @property
    def k(self) -> float:
        return self.yes**self.p * self.no ** (1 - self.p)

    @property
    def prob(self) -> float:
        return self.p * self.no / ((1 - self.p) * self.yes + self.p * self.no)


@dataclass(frozen=True)
class BookOrder:
    """A resting limit order. ``limit_prob`` is always in YES-probability space."""

    outcome: str  # side the maker is buying
    limit_prob: float
    remaining: float  # maker mana still unfilled
    user_id: str = ""


@dataclass
class Execution:
    outcome: str
    requested: float
    spent: float = 0.0
    shares: float = 0.0
    fees: float = 0.0
    prob_before: float = 0.0
    prob_after: float = 0.0
    amm_spent: float = 0.0
    book_spent: float = 0.0
    unfilled: float = 0.0
    fills: list[tuple[str, float, float]] = field(default_factory=list)  # (venue, spent, shares)

    @property
    def avg_price(self) -> float:
        """Average mana paid per share, including fees."""
        return (self.spent + self.fees) / self.shares if self.shares > 0 else 0.0

    @property
    def slippage(self) -> float:
        """Average price paid minus the pre-trade price of the side bought."""
        if self.shares <= 0:
            return 0.0
        ref = self.prob_before if self.outcome == "YES" else 1 - self.prob_before
        return self.avg_price - ref


def pool_from_prob(prob: float, k: float, p: float) -> Pool:
    """Reconstruct the pool that prices at ``prob`` on the invariant ``k``.

    Used by the backtester to rebuild historical pools from a price path; exact as
    long as no liquidity was added or removed in between.
    """
    prob = min(1 - 1e-6, max(1e-6, prob))
    ratio = prob * (1 - p) / (p * (1 - prob))  # n / y
    yes = k * ratio ** (p - 1)
    return Pool(yes=yes, no=yes * ratio, p=p)


def amm_buy(pool: Pool, outcome: str, amount: float) -> tuple[float, Pool]:
    """Shares received for ``amount`` mana from the AMM alone, and the pool afterwards."""
    if amount <= 0:
        return 0.0, pool
    y, n, p, k = pool.yes, pool.no, pool.p, pool.k
    if outcome == "YES":
        shares = y + amount - (k * (amount + n) ** (p - 1)) ** (1 / p)
        new = Pool(yes=y + amount - shares, no=n + amount, p=p)
    elif outcome == "NO":
        shares = n + amount - (k * (amount + y) ** (-p)) ** (1 / (1 - p))
        new = Pool(yes=y + amount, no=n + amount - shares, p=p)
    else:
        raise ValueError(f"outcome must be YES or NO, got {outcome!r}")
    if not math.isfinite(shares) or shares < 0:
        raise ArithmeticError("cpmm share calculation failed")
    return shares, new


def amm_amount_to_prob(pool: Pool, outcome: str, target_prob: float) -> float:
    """Mana needed to push the AMM price to ``target_prob`` by buying ``outcome``.

    Returns 0 when the target is not in the direction that buying moves the price.
    """
    if not 0 < target_prob < 1:
        return math.inf
    current = pool.prob
    if (outcome == "YES" and target_prob <= current) or (outcome == "NO" and target_prob >= current):
        return 0.0
    p, k = pool.p, pool.k
    ratio = target_prob * (1 - p) / (p * (1 - target_prob))  # n'/y' at the target
    if outcome == "YES":
        return max(0.0, k * ratio**p - pool.no)
    return max(0.0, k * ratio ** (p - 1) - pool.yes)


def _crossable(book: Iterable[BookOrder], outcome: str, exclude_user: str | None) -> list[BookOrder]:
    """Resting orders a taker buying ``outcome`` can hit, best price first."""
    maker_side = "NO" if outcome == "YES" else "YES"
    orders = [
        o
        for o in book
        if o.outcome == maker_side and o.remaining > EPS and 0 < o.limit_prob < 1 and o.user_id != (exclude_user or "\0")
    ]
    orders.sort(key=lambda o: o.limit_prob, reverse=(outcome == "NO"))
    return orders


def simulate_buy(
    pool: Pool,
    outcome: str,
    amount: float,
    *,
    limit_prob: float | None = None,
    book: Sequence[BookOrder] = (),
    fee_rate: float = 0.0,
    exclude_user: str | None = None,
) -> tuple[Execution, Pool]:
    """Simulate a taker buy against the AMM plus resting limit orders.

    ``limit_prob`` is in YES-probability space, like Manifold's ``limitProb``: a YES
    buy never pays above it, a NO buy never trades below it. ``fee_rate`` is charged
    on mana spent; Manifold currently charges no trading fee, so it defaults to 0.
    """
    if outcome not in ("YES", "NO"):
        raise ValueError(f"outcome must be YES or NO, got {outcome!r}")
    result = Execution(outcome=outcome, requested=amount, prob_before=pool.prob, prob_after=pool.prob)
    if amount <= 0:
        return result, pool

    budget = amount / (1 + fee_rate) if fee_rate > 0 else amount
    remaining = budget
    going_up = outcome == "YES"

    def within_limit(price: float) -> bool:
        if limit_prob is None:
            return True
        return price <= limit_prob + EPS if going_up else price >= limit_prob - EPS

    def trade_amm_towards(target: float | None) -> None:
        nonlocal pool, remaining
        if remaining <= EPS:
            return
        spend = remaining
        if target is not None:
            spend = min(spend, amm_amount_to_prob(pool, outcome, target))
        if spend <= EPS:
            return
        shares, pool = amm_buy(pool, outcome, spend)
        remaining -= spend
        result.amm_spent += spend
        result.shares += shares
        result.fills.append(("amm", spend, shares))

    for order in _crossable(book, outcome, exclude_user):
        if remaining <= EPS:
            break
        price = order.limit_prob
        if not within_limit(price):
            break
        # A resting order on the wrong side of the current price cannot be hit.
        if (going_up and price < pool.prob - EPS) or (not going_up and price > pool.prob + EPS):
            continue
        trade_amm_towards(price)
        if remaining <= EPS:
            break
        taker_price = price if going_up else 1 - price
        maker_price = 1 - taker_price
        shares = min(remaining / taker_price, order.remaining / maker_price)
        spend = shares * taker_price
        remaining -= spend
        result.book_spent += spend
        result.shares += shares
        result.fills.append(("book", spend, shares))

    trade_amm_towards(limit_prob)

    result.spent = budget - remaining
    result.fees = result.spent * fee_rate
    result.unfilled = max(0.0, amount - result.spent - result.fees)
    result.prob_after = pool.prob
    return result, pool


def simulate_sell(
    pool: Pool,
    outcome: str,
    shares: float,
    *,
    book: Sequence[BookOrder] = (),
    fee_rate: float = 0.0,
    exclude_user: str | None = None,
) -> tuple[float, Execution, Pool]:
    """Proceeds from selling ``shares`` of ``outcome``.

    Manifold sells by buying the same number of opposite shares and redeeming each
    YES+NO pair for 1 mana, so proceeds = shares - cost of that opposite buy. The
    cost has no closed form once the book is involved, so it is found by bisection.
    """
    opposite = "NO" if outcome == "YES" else "YES"
    if shares <= 0:
        return 0.0, Execution(outcome=opposite, requested=0.0, prob_before=pool.prob, prob_after=pool.prob), pool

    lo, hi = 0.0, shares
    best: tuple[Execution, Pool] | None = None
    for _ in range(60):
        mid = (lo + hi) / 2
        execution, new_pool = simulate_buy(pool, opposite, mid, book=book, fee_rate=fee_rate, exclude_user=exclude_user)
        if execution.shares >= shares:
            hi = mid
            best = (execution, new_pool)
        else:
            lo = mid
        if hi - lo < 1e-7:
            break
    if best is None:
        best = simulate_buy(pool, opposite, hi, book=book, fee_rate=fee_rate, exclude_user=exclude_user)
    execution, new_pool = best
    cost = execution.spent + execution.fees
    return max(0.0, shares - cost), execution, new_pool


def max_buy_for_impact(pool: Pool, outcome: str, max_move: float, stop_prob: float | None = None) -> float:
    """Largest AMM-only buy that moves the price by at most ``max_move`` and not past ``stop_prob``.

    Ignoring the book is conservative: resting orders only absorb more size.
    """
    current = pool.prob
    if outcome == "YES":
        target = min(0.999, current + max_move)
        if stop_prob is not None:
            target = min(target, stop_prob)
        if target <= current:
            return 0.0
    else:
        target = max(0.001, current - max_move)
        if stop_prob is not None:
            target = max(target, stop_prob)
        if target >= current:
            return 0.0
    return amm_amount_to_prob(pool, outcome, target)
