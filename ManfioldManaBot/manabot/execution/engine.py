"""Order execution for both ledgers.

Every order, paper or live, takes the same path:

1. Refuse if an earlier order on the market is still unresolved.
2. Re-fetch the market (fresh price and pool) and the resting order book.
3. Refuse if the price has drifted too far from what the signal was computed on.
4. Ask the risk manager; use the amount it allows.
5. Derive a limit price that never pays more than the signal says the side is worth.
6. Record the order with a unique key (the database rejects a duplicate).
7. Fill: simulated against the live pool and book (paper), or sent to Manifold (live).
8. Record the result and write an audit entry.

Live orders are "market-style" limit orders: a limit slightly beyond where the
simulated fill should leave the price, with a short expiry, and any unfilled
remainder cancelled. That caps slippage at a known price instead of trusting the
pool to still look the way it did when it was read.

A write to Manifold is never retried. If a request times out or returns a 5xx, the
order is marked ``unknown`` and blocks the market until reconciliation finds the
bet in the account's history or establishes that it was never placed.

Live trading needs two independent keys: the arm phrase in the process environment
and an explicit confirmation stored in the database. The write-enabled API client
is constructed only when both are present.
"""
from __future__ import annotations

import logging
import math
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Callable

from ..config import AppConfig
from ..db.store import Store
from ..discovery.engine import DiscoveryEngine
from ..manifold.client import AmbiguousWriteError, ManifoldAPIError, ManifoldClient, WritesDisabledError
from ..manifold.cpmm import BookOrder, simulate_buy, simulate_sell
from ..manifold.models import Bet
from ..portfolio.manager import PortfolioManager
from ..portfolio.state import PortfolioState
from ..risk.manager import CycleBudget, OrderIntent, RiskManager
from ..strategy.signals import Signal, market_pool

log = logging.getLogger(__name__)

LIVE_CONFIRM_KEY = "live.confirmation"
UNRESOLVED = ("pending", "submitted", "unknown")
RECONCILE_GIVE_UP_SECONDS = 180


@dataclass
class OrderResult:
    status: str  # filled | partial | unfilled | rejected | blocked | unknown | duplicate
    reason: str = ""
    order_id: int | None = None
    filled_amount: float = 0.0
    filled_shares: float = 0.0
    avg_price: float | None = None
    pnl: float | None = None

    @property
    def executed(self) -> bool:
        return self.status in ("filled", "partial")


def limit_for_buy(side: str, market_prob: float, expected_prob_after: float, max_side_price: float, slippage: float) -> float | None:
    """Limit price (YES-probability space, whole percent) for a market-style buy.

    ``expected_prob_after`` is where the simulated fill leaves the price. The limit
    allows ``slippage`` beyond that, in case the pool moved since it was read, but
    never past ``max_side_price``, the most the signal says the side is worth
    paying. None if no whole-percent price on the
    right side of the current market satisfies both.
    """
    if side == "YES":
        limit = math.floor(min(expected_prob_after + slippage, max_side_price) * 100 + 1e-9) / 100
        limit = min(0.99, limit)
        return limit if limit > market_prob and limit >= 0.01 else None
    limit = math.ceil(max(expected_prob_after - slippage, 1 - max_side_price) * 100 - 1e-9) / 100
    limit = max(0.01, limit)
    return limit if limit < market_prob and limit <= 0.99 else None


class ExecutionEngine:
    def __init__(
        self,
        store: Store,
        config: AppConfig,
        client: ManifoldClient,
        discovery: DiscoveryEngine,
        portfolio: PortfolioManager,
        risk: RiskManager,
        *,
        live_client_factory: Callable[[], ManifoldClient] | None = None,
    ):
        self.store = store
        self.config = config
        self.client = client  # read-only
        self.discovery = discovery
        self.portfolio = portfolio
        self.risk = risk
        self._live_client_factory = live_client_factory
        self._live_client: ManifoldClient | None = None

    # ---- live authorization -----------------------------------------------
    def live_authorized(self) -> tuple[bool, str]:
        if not self.config.live_is_armed:
            return False, "live trading is not armed in the environment"
        if self.config.manifold_api_key is None:
            return False, "no Manifold API key configured"
        confirmation = self.store.kv_get(LIVE_CONFIRM_KEY, {})
        if not confirmation.get("confirmed"):
            return False, "live trading has not been confirmed by the operator"
        return True, ""

    def _writer(self) -> ManifoldClient:
        ok, why = self.live_authorized()
        if not ok:
            raise WritesDisabledError(why)
        if self._live_client is None:
            if self._live_client_factory is not None:
                self._live_client = self._live_client_factory()
            else:
                self._live_client = ManifoldClient(
                    self.config.manifold_api_key.get_secret_value(),  # type: ignore[union-attr]
                    base_url=self.config.manifold.base_url,
                    allow_writes=True,
                    requests_per_minute=self.config.manifold.requests_per_minute,
                    timeout=self.config.manifold.timeout_seconds,
                )
        return self._live_client

    async def close(self) -> None:
        if self._live_client is not None:
            await self._live_client.close()
            self._live_client = None

    # ---- helpers -----------------------------------------------------------
    async def _book(self, market_id: str) -> list[BookOrder]:
        try:
            orders = await self.client.get_order_book(market_id)
        except ManifoldAPIError as exc:
            # Without the book, fills are simulated against the AMM alone (worse prices, so conservative).
            log.warning("order book unavailable for %s: %s", market_id, exc)
            return []
        return [BookOrder(outcome=o.outcome, limit_prob=o.limit_prob, remaining=o.remaining, user_id=o.user_id) for o in orders if o.outcome in ("YES", "NO")]

    def _refuse(self, signal: Signal, mode: str, status: str, reason: str) -> OrderResult:
        self.store.event("info", "execution", f"order not sent: {reason}", market_id=signal.market_id, side=signal.side, kind=signal.kind, mode=mode)
        return OrderResult(status=status, reason=reason)

    def _insert_order(self, row: dict[str, Any]) -> int | None:
        try:
            return self.store.insert("orders", row)
        except sqlite3.IntegrityError:
            return None

    # ---- main entry point --------------------------------------------------
    async def execute(
        self,
        signal: Signal,
        state: PortfolioState,
        *,
        cycle_id: str,
        budget: CycleBudget | None = None,
        opportunity_id: int | None = None,
        actor: str = "bot",
        max_amount: float | None = None,
    ) -> OrderResult:
        mode = state.mode
        if mode not in ("paper", "live"):
            return self._refuse(signal, mode, "rejected", "unknown trading mode")
        if mode == "live":
            ok, why = self.live_authorized()
            if not ok:
                return self._refuse(signal, mode, "blocked", why)

        placeholders = ",".join("?" * len(UNRESOLVED))
        if self.store.one(
            f"SELECT id FROM orders WHERE mode = ? AND market_id = ? AND status IN ({placeholders})", (mode, signal.market_id, *UNRESOLVED)
        ):
            return self._refuse(signal, mode, "blocked", "an earlier order on this market is still unresolved")

        market = await self.discovery.hydrate(signal.market_id)
        if market is None:
            return self._refuse(signal, mode, "blocked", "could not refresh the market before ordering")
        pool = market_pool(market)
        if pool is None:
            return self._refuse(signal, mode, "blocked", "market has no usable pool data")
        live = signal.strategy == "live_sports_edge" or bool((signal.details or {}).get("live_games"))
        drift_tol = (
            self.config.execution.live_approval_price_tolerance if live else self.config.execution.approval_price_tolerance
        )
        drift = abs(pool.prob - signal.market_prob)
        if drift > drift_tol:
            return self._refuse(signal, mode, "blocked", f"price moved {drift:.3f} since the signal was computed")

        book = await self._book(signal.market_id)
        own = self.portfolio.user_id
        intent = OrderIntent(
            market_id=signal.market_id, side=signal.side, kind=signal.kind, amount=signal.amount, shares=signal.shares,
            strategy=signal.strategy, category=signal.category, cluster_id=signal.cluster_id,
        )
        if signal.kind == "buy" and max_amount is not None:
            intent.amount = min(intent.amount, max_amount)
        decision = self.risk.check(intent, state, market, budget=budget, api_failures=self.client.consecutive_failures)
        if not decision.allowed:
            return self._refuse(signal, mode, "blocked", f"risk: {decision.reason}")

        client_key = f"{mode}:{cycle_id}:{signal.market_id}:{signal.kind}"
        now = time.time()
        base_row = {
            "client_key": client_key, "mode": mode, "market_id": signal.market_id, "side": signal.side, "kind": signal.kind,
            "strategy": signal.strategy, "opportunity_id": opportunity_id, "estimate_id": signal.estimate_id, "est_prob": signal.est_prob,
            "prob_before": pool.prob, "created_ts": now, "updated_ts": now,
        }
        context = {"actor": actor, "risk_notes": decision.reasons, "cycle_id": cycle_id}
        slip = self.config.execution.live_limit_slippage if live else self.config.execution.limit_slippage

        if signal.kind == "buy":
            amount = decision.amount
            fee_rate = self.config.execution.paper_fee_rate
            unconstrained, _ = simulate_buy(pool, signal.side, amount, book=book, fee_rate=fee_rate, exclude_user=own)
            limit = limit_for_buy(signal.side, pool.prob, unconstrained.prob_after, signal.max_side_price, slip)
            if limit is None:
                return self._refuse(signal, mode, "blocked", "no edge left at the current price")
            expected, _ = simulate_buy(pool, signal.side, amount, limit_prob=limit, book=book, fee_rate=self.config.execution.paper_fee_rate, exclude_user=own)
            if expected.shares <= 0:
                return self._refuse(signal, mode, "blocked", "simulated fill is empty")
            base_row.update(amount=amount, limit_prob=limit, expected_shares=expected.shares, expected_avg_price=expected.avg_price)
            if mode == "paper":
                result = self._paper_buy(signal, base_row, expected, context)
            else:
                result = await self._live_buy(signal, base_row, context)
            if result.executed and budget is not None:
                budget.commit(intent, result.filled_amount, state.position(signal.market_id) is None)
            return result

        shares = decision.amount
        proceeds, expected, _ = simulate_sell(pool, signal.side, shares, book=book, fee_rate=self.config.execution.paper_fee_rate, exclude_user=own)
        base_row.update(amount=proceeds, shares_requested=shares, expected_shares=shares, expected_avg_price=proceeds / shares if shares else None)
        if mode == "paper":
            return self._paper_sell(signal, base_row, shares, proceeds, expected.prob_after, context)
        return await self._live_sell(signal, base_row, shares, context)

    # ---- paper -------------------------------------------------------------
    def _paper_buy(self, signal: Signal, row: dict[str, Any], expected: Any, context: dict[str, Any]) -> OrderResult:
        spent = expected.spent + expected.fees
        status = "filled" if expected.unfilled < 0.5 else "partial"
        now = row["created_ts"]
        try:
            with self.store.tx():
                order_id = self._insert_order(
                    {**row, "status": status, "filled_amount": spent, "filled_shares": expected.shares, "avg_price": expected.avg_price,
                     "fees": expected.fees, "prob_after": expected.prob_after, "submitted_ts": now}
                )
                if order_id is None:
                    return OrderResult(status="duplicate", reason="this order was already recorded")
                self.portfolio.paper_apply_buy(
                    signal.market_id, signal.side, spent, expected.shares, strategy=signal.strategy,
                    entry_prob=row["prob_before"], est_prob=signal.est_prob, now=now,
                )
                self.store.audit(
                    context["actor"], "order.executed", mode="paper", order_id=order_id, market_id=signal.market_id, kind="buy", side=signal.side,
                    amount=round(spent, 2), shares=round(expected.shares, 3), avg_price=round(expected.avg_price, 4), limit_prob=row["limit_prob"],
                    prob_before=round(row["prob_before"], 4), prob_after=round(expected.prob_after, 4), est_prob=signal.est_prob,
                    strategy=signal.strategy, opportunity_id=row["opportunity_id"], **{k: context[k] for k in ("risk_notes", "cycle_id")},
                )
        except ValueError as exc:
            return self._refuse(signal, "paper", "rejected", str(exc))
        return OrderResult(status=status, order_id=order_id, filled_amount=spent, filled_shares=expected.shares, avg_price=expected.avg_price)

    def _paper_sell(self, signal: Signal, row: dict[str, Any], shares: float, proceeds: float, prob_after: float, context: dict[str, Any]) -> OrderResult:
        now = row["created_ts"]
        avg = proceeds / shares if shares else None
        try:
            with self.store.tx():
                order_id = self._insert_order(
                    {**row, "status": "filled", "filled_amount": proceeds, "filled_shares": shares, "avg_price": avg, "prob_after": prob_after, "submitted_ts": now}
                )
                if order_id is None:
                    return OrderResult(status="duplicate", reason="this order was already recorded")
                pnl = self.portfolio.paper_apply_sell(signal.market_id, shares, proceeds, now)
                self.store.audit(
                    context["actor"], "order.executed", mode="paper", order_id=order_id, market_id=signal.market_id, kind="sell", side=signal.side,
                    proceeds=round(proceeds, 2), shares=round(shares, 3), avg_price=None if avg is None else round(avg, 4), pnl=round(pnl, 2),
                    reason=signal.reason, opportunity_id=row["opportunity_id"], cycle_id=context["cycle_id"],
                )
        except ValueError as exc:
            return self._refuse(signal, "paper", "rejected", str(exc))
        return OrderResult(status="filled", order_id=order_id, filled_amount=proceeds, filled_shares=shares, avg_price=avg, pnl=pnl)

    # ---- live --------------------------------------------------------------
    def _begin_live(self, signal: Signal, row: dict[str, Any], context: dict[str, Any]) -> int | None:
        """Write-ahead: the order is on disk as ``submitted`` before any request leaves the process."""
        with self.store.tx():
            order_id = self._insert_order({**row, "status": "submitted", "submitted_ts": row["created_ts"]})
            if order_id is not None:
                self.store.audit(
                    context["actor"], "order.submitted", mode="live", order_id=order_id, market_id=signal.market_id, kind=signal.kind, side=signal.side,
                    amount=round(row["amount"], 2), limit_prob=row.get("limit_prob"), shares=row.get("shares_requested"),
                    est_prob=signal.est_prob, strategy=signal.strategy, opportunity_id=row["opportunity_id"], cycle_id=context["cycle_id"],
                    risk_notes=context["risk_notes"],
                )
        return order_id

    def _finish_live(self, order_id: int, signal: Signal, status: str, *, bet: Bet | None = None, error: str | None = None, actor: str = "bot") -> OrderResult:
        values: dict[str, Any] = {"status": status, "updated_ts": time.time(), "error": error}
        result = OrderResult(status=status, order_id=order_id, reason=error or "")
        if bet is not None:
            amount, shares = abs(bet.amount), abs(bet.shares)
            values.update(
                bet_id=bet.id, filled_amount=amount, filled_shares=shares, avg_price=amount / shares if shares > 0 else None,
                fees=bet.total_fees, prob_after=bet.prob_after, raw=bet.model_dump(mode="json"),
            )
            result.filled_amount, result.filled_shares, result.avg_price = amount, shares, values["avg_price"]
        with self.store.tx():
            self.store.update("orders", {"id": order_id}, values)
            self.store.audit(
                actor, "order.executed" if result.executed else f"order.{status}", mode="live", order_id=order_id, market_id=signal.market_id,
                kind=signal.kind, side=signal.side, bet_id=bet.id if bet else None, amount=round(result.filled_amount, 2),
                shares=round(result.filled_shares, 3), avg_price=result.avg_price, error=error,
            )
        if status in ("unknown", "rejected"):
            self.store.event("error" if status == "unknown" else "warning", "execution", f"live order {status}: {error}", order_id=order_id, market_id=signal.market_id)
        return result

    async def _live_buy(self, signal: Signal, row: dict[str, Any], context: dict[str, Any]) -> OrderResult:
        writer = self._writer()
        order_id = self._begin_live(signal, row, context)
        if order_id is None:
            return OrderResult(status="duplicate", reason="this order was already recorded")
        try:
            bet = await writer.place_bet(
                signal.market_id, signal.side, row["amount"], limit_prob=row["limit_prob"],
                expires_millis_after=self.config.execution.order_expiry_seconds * 1000,
            )
        except AmbiguousWriteError as exc:
            return self._finish_live(order_id, signal, "unknown", error=str(exc), actor=context["actor"])
        except (ManifoldAPIError, ValueError) as exc:
            return self._finish_live(order_id, signal, "rejected", error=str(exc)[:300], actor=context["actor"])

        if bet.id and bet.remaining > 0.5 and not bet.is_filled and not bet.is_cancelled:
            try:
                await writer.cancel_bet(bet.id)
            except (AmbiguousWriteError, ManifoldAPIError) as exc:
                # The remainder also expires on its own after order_expiry_seconds.
                log.warning("could not cancel the remainder of bet %s: %s", bet.id, exc)
        bet = await self._verify(signal.market_id, bet)
        status = "filled" if bet.remaining <= 0.5 else ("partial" if bet.amount > 0 else "unfilled")
        return self._finish_live(order_id, signal, status, bet=bet, actor=context["actor"])

    async def _live_sell(self, signal: Signal, row: dict[str, Any], shares: float, context: dict[str, Any]) -> OrderResult:
        writer = self._writer()
        order_id = self._begin_live(signal, row, context)
        if order_id is None:
            return OrderResult(status="duplicate", reason="this order was already recorded")
        try:
            bet = await writer.sell_shares(signal.market_id, signal.side, shares)
        except AmbiguousWriteError as exc:
            return self._finish_live(order_id, signal, "unknown", error=str(exc), actor=context["actor"])
        except (ManifoldAPIError, ValueError) as exc:
            return self._finish_live(order_id, signal, "rejected", error=str(exc)[:300], actor=context["actor"])
        return self._finish_live(order_id, signal, "filled", bet=bet, actor=context["actor"])

    async def _verify(self, market_id: str, bet: Bet) -> Bet:
        """Re-read a just-placed bet from the account's history so recorded fills match Manifold's."""
        from ..manifold.sports import split_answer_market_id

        user_id = self.portfolio.user_id
        if not user_id or not bet.id:
            return bet
        contract_id, _ = split_answer_market_id(market_id)
        try:
            recent = await self.client.get_bets(user_id=user_id, contract_id=contract_id, limit=20)
        except ManifoldAPIError as exc:
            log.warning("could not verify bet %s: %s", bet.id, exc)
            return bet
        for candidate in recent:
            if candidate.id == bet.id:
                return candidate
        self.store.event("warning", "execution", "placed bet is not yet visible in bet history", bet_id=bet.id, market_id=market_id)
        return bet

    # ---- reconciliation ----------------------------------------------------
    async def reconcile_orders(self) -> dict[str, int]:
        """Settle orders left ``submitted`` or ``unknown`` by a crash, timeout or 5xx.

        Looks for the bet in the account's own history. It never re-sends anything.
        """
        counts = {"matched": 0, "not_placed": 0, "waiting": 0}
        rows = self.store.query("SELECT * FROM orders WHERE mode = 'live' AND status IN ('submitted', 'unknown')")
        if not rows:
            return counts
        user_id = await self.portfolio.ensure_user()
        if not user_id:
            return counts
        used = {r["bet_id"] for r in self.store.query("SELECT bet_id FROM orders WHERE bet_id IS NOT NULL")}
        now = time.time()
        from ..manifold.sports import split_answer_market_id

        for order in rows:
            since = (order["submitted_ts"] or order["created_ts"]) - 10
            contract_id, answer_id = split_answer_market_id(order["market_id"])
            try:
                bets = await self.client.get_bets(user_id=user_id, contract_id=contract_id, after_time_ms=int(since * 1000), limit=100)
            except ManifoldAPIError as exc:
                log.warning("reconcile: could not list bets for %s: %s", order["market_id"], exc)
                counts["waiting"] += 1
                continue
            match = next(
                (
                    b for b in bets
                    if b.id not in used and self._matches(order, b)
                    and (answer_id is None or b.answer_id == answer_id)
                ),
                None,
            )
            signal = Signal(
                market_id=order["market_id"], strategy=order["strategy"], kind=order["kind"], side=order["side"], market_prob=order["prob_before"] or 0.0,
                est_prob=order["est_prob"] or 0.0, sigma=0.0, edge=0.0, ev_per_mana=0.0, ev_conservative=0.0, kelly_fraction=0.0,
                amount=order["amount"], shares=order["shares_requested"] or 0.0, avg_price=0.0, score=0.0,
            )
            if match:
                used.add(match.id)
                if order["kind"] == "buy":
                    status = "filled" if match.remaining <= 0.5 else ("partial" if match.amount > 0 else "unfilled")
                else:
                    status = "filled"
                self._finish_live(order["id"], signal, status, bet=match, actor="reconciler")
                counts["matched"] += 1
            elif now - since > RECONCILE_GIVE_UP_SECONDS:
                self._finish_live(order["id"], signal, "not_placed", error="no matching bet found in account history", actor="reconciler")
                counts["not_placed"] += 1
            else:
                counts["waiting"] += 1
        return counts

    @staticmethod
    def _matches(order: dict[str, Any], bet: Bet) -> bool:
        if bet.outcome != order["side"] or bet.is_redemption:
            return False
        if order["kind"] == "buy":
            if bet.amount < 0 or bet.order_amount is None or abs(bet.order_amount - order["amount"]) > 0.01:
                return False
            return order["limit_prob"] is None or (bet.limit_prob is not None and abs(bet.limit_prob - order["limit_prob"]) < 0.001)
        requested = order["shares_requested"] or 0.0
        return bet.shares < 0 and abs(abs(bet.shares) - requested) <= max(0.01, 0.001 * requested)
