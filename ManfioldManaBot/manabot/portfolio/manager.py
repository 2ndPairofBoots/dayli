"""Portfolio tracking for both ledgers.

* **Paper**: an isolated simulated account kept entirely in the database. It starts
  with the real account's mana balance (read once, read-only) so position sizes are
  realistic, but it never touches or mirrors real positions afterwards.
* **Live**: Manifold is the source of truth. Balance, loans and positions are read
  from the API on every load; the local ``positions`` table is only a cache used to
  spot changes this system did not make.

Positions opened outside this system (manual trades) are loaded as ``external``:
they count toward every exposure limit but are never sold by the bot.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

from ..config import AppConfig
from ..db.store import Store
from ..discovery.categorize import categorize
from ..manifold.client import ManifoldClient
from .state import PortfolioState, PositionView

log = logging.getLogger(__name__)

DEFAULT_PAPER_BALANCE = 10_000.0


def trading_mode(store: Store) -> str:
    return store.kv_get("trading.mode", "paper")


class PortfolioManager:
    def __init__(self, store: Store, config: AppConfig, client: ManifoldClient):
        self.store = store
        self.config = config
        self.client = client
        self.user_id: str | None = None
        self.username: str | None = None

    # ---- identity ----------------------------------------------------------
    async def ensure_user(self) -> str | None:
        if self.user_id is None and self.client.has_key:
            me = await self.client.get_me()
            self.user_id, self.username = me.id, me.username
        return self.user_id

    # ---- loading -----------------------------------------------------------
    async def load(self, mode: str | None = None, *, observe: bool = False) -> PortfolioState:
        """Current portfolio for ``mode``.

        The trading loop calls this with ``observe=False``: it syncs the live position
        cache, advances the account-activity checkpoint and maintains the drawdown marks.
        Displays (dashboard, ``manabot status``) pass ``observe=True`` and get the same
        numbers with none of those writes. That matters in live mode: a display refresh
        can land while an order is in flight, when the balance has already moved but the
        order row has not been updated, and it must not judge that as unexplained activity
        or move the checkpoint the trading loop relies on.
        """
        mode = mode or trading_mode(self.store)
        state = await (self._load_live(observe) if mode == "live" else self._load_paper())
        self._track_marks(state, write=not observe)
        return state

    async def _ensure_paper_account(self) -> None:
        if self.store.kv_get("paper.balance") is not None:
            return
        initial = self.config.execution.paper_initial_balance
        source = "configured"
        if initial is None:
            initial, source = DEFAULT_PAPER_BALANCE, "default"
            if self.client.has_key:
                try:
                    initial, source = float((await self.client.get_me()).balance), "real balance at first start"
                except Exception as exc:  # paper trading must still start if the API is down
                    log.warning("could not read real balance for the paper account: %s", exc)
        self.store.kv_set("paper.initial_balance", initial)
        self.store.kv_set("paper.balance", initial)
        self.store.kv_set("paper.realized_pnl", 0.0)
        self.store.kv_set("paper.started_ts", time.time())
        self.store.audit("system", "paper.account_created", initial_balance=initial, source=source)

    async def _load_paper(self) -> PortfolioState:
        await self._ensure_paper_account()
        now = time.time()
        rows = self.store.query(
            """
            SELECT p.*, m.question, m.prob, m.category, m.cluster_id, m.close_time, m.price_ts
            FROM positions p LEFT JOIN markets m ON m.id = p.market_id
            WHERE p.mode = 'paper' AND p.status = 'open'
            """
        )
        positions = []
        for r in rows:
            prob = r["prob"] if r["prob"] is not None else (r["entry_prob"] or 0.5)
            price = prob if r["side"] == "YES" else 1 - prob
            positions.append(
                PositionView(
                    market_id=r["market_id"], question=r["question"] or r["market_id"], side=r["side"], shares=r["shares"],
                    cost_basis=r["cost_basis"], value=r["shares"] * price, price=price, source=r["source"],
                    category=r["category"] or "other", cluster_id=r["cluster_id"] or r["market_id"], strategy=r["strategy"],
                    entry_prob=r["entry_prob"], entry_est_prob=r["entry_est_prob"], opened_ts=r["opened_ts"], close_time=r["close_time"],
                )
            )
        return PortfolioState(
            mode="paper", ts=now, balance=float(self.store.kv_get("paper.balance", 0.0)), positions=positions,
            realized_pnl=float(self.store.kv_get("paper.realized_pnl", 0.0)),
        )

    async def _load_live(self, observe: bool = False) -> PortfolioState:
        now = time.time()
        user_id = await self.ensure_user()
        if not user_id:
            return PortfolioState(mode="live", ts=now, balance=0.0, data_ok=False, notes=["no Manifold API key configured"])
        me = await self.client.get_me()
        portfolio = await self.client.get_portfolio(user_id)
        pairs = await self.client.get_positions(user_id)

        bot_markets = {
            r["market_id"]
            for r in self.store.query("SELECT DISTINCT market_id FROM orders WHERE mode = 'live' AND kind = 'buy' AND filled_amount > 0")
        }
        known = {r["id"]: r for r in self.store.query("SELECT id, category, cluster_id, prob FROM markets")}
        previous = {r["market_id"]: r for r in self.store.query("SELECT * FROM positions WHERE mode = 'live' AND status = 'open'")}

        from ..manifold.sports import make_answer_market_id

        positions: list[PositionView] = []
        resolved_payout = 0.0
        seen: set[str] = set()
        for metric, market in pairs:
            position_key = make_answer_market_id(market.id, metric.answer_id) if metric.answer_id else market.id
            prev = previous.get(position_key) or previous.get(market.id)
            if market.is_resolved:
                if prev:  # a position we were tracking has paid out since the last sync
                    won = market.resolution == prev["side"]
                    payout = prev["shares"] if won else (prev["cost_basis"] if market.resolution == "CANCEL" else 0.0)
                    resolved_payout += payout - (prev["loan"] or 0.0)
                continue
            if not metric.has_shares:
                continue
            side = metric.max_shares_outcome or max(metric.total_shares, key=metric.total_shares.get, default="YES")
            shares = float(metric.total_shares.get(side, 0.0))
            if shares <= 0:
                continue
            seen.add(position_key)
            info = known.get(position_key) or known.get(market.id, {})
            binary = market.is_binary_cpmm or bool(metric.answer_id)
            price = metric.payout / shares if shares > 0 else 0.0
            question = market.question
            if metric.answer_id and info.get("question"):
                question = info["question"]
            positions.append(
                PositionView(
                    market_id=position_key, question=question, side=side if binary else str(side), shares=shares,
                    cost_basis=metric.invested, value=metric.payout, price=price,
                    source="bot" if position_key in bot_markets or market.id in bot_markets else "external",
                    category=info.get("category") or categorize(market.question), cluster_id=info.get("cluster_id") or market.id,
                    loan=metric.total_loan, strategy=(prev or {}).get("strategy", ""), entry_prob=(prev or {}).get("entry_prob"),
                    entry_est_prob=(prev or {}).get("entry_est_prob"), opened_ts=(prev or {}).get("opened_ts"),
                    close_time=market.close_time, binary=binary,
                )
            )

        commitment = float(
            self.store.scalar("SELECT COALESCE(SUM(amount - filled_amount), 0) FROM orders WHERE mode = 'live' AND status = 'resting'", default=0.0)
        )
        # Manifold's investmentValue is already net of loans; do not subtract loan_total again.
        investment_value = float(portfolio.investment_value)
        reported_nw = float(portfolio.balance) + investment_value
        state = PortfolioState(
            mode="live", ts=now, balance=float(me.balance), positions=positions, loans=float(portfolio.loan_total),
            open_order_commitment=commitment, reported_net_worth=reported_nw, investment_value=investment_value,
        )
        state.realized_pnl = (state.net_worth - float(me.total_deposits)) - state.unrealized_pnl
        if not observe:
            self._sync_live_cache(state, previous, seen, now)
            self._detect_unexpected_activity(state, resolved_payout, now)
        return state

    def _sync_live_cache(self, state: PortfolioState, previous: dict[str, dict[str, Any]], seen: set[str], now: float) -> None:
        with self.store.tx():
            for p in state.positions:
                prev = previous.get(p.market_id)
                if prev and abs(prev["shares"] - p.shares) > 0.01 and p.source == "external":
                    self.store.event("info", "portfolio", "external position changed", market_id=p.market_id, was=prev["shares"], now=p.shares)
                self.store.execute(
                    """
                    INSERT INTO positions (mode, market_id, side, shares, cost_basis, loan, source, strategy, entry_prob, entry_est_prob, status, opened_ts, updated_ts)
                    VALUES ('live', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
                    ON CONFLICT(mode, market_id) DO UPDATE SET side = excluded.side, shares = excluded.shares,
                        cost_basis = excluded.cost_basis, loan = excluded.loan, source = excluded.source, status = 'open',
                        closed_ts = NULL, updated_ts = excluded.updated_ts
                    """,
                    (p.market_id, p.side, p.shares, p.cost_basis, p.loan, p.source, p.strategy, p.entry_prob, p.entry_est_prob, p.opened_ts or now, now),
                )
            for market_id in previous.keys() - seen:
                self.store.execute(
                    "UPDATE positions SET status = 'closed', closed_ts = ?, updated_ts = ? WHERE mode = 'live' AND market_id = ?",
                    (now, now, market_id),
                )

    def _detect_unexpected_activity(self, state: PortfolioState, resolved_payout: float, now: float) -> None:
        """Pause new entries only on a large unexplained *loss* (gains / noise never pause)."""
        last = self.store.kv_get("live.last_sync")
        self.store.kv_set("live.last_sync", {"ts": now, "balance": state.balance})
        if not last:
            return
        flows = self.store.one(
            """
            SELECT COALESCE(SUM(CASE WHEN kind = 'buy' THEN -filled_amount ELSE filled_amount END), 0) AS net
            FROM orders WHERE mode = 'live' AND filled_amount > 0 AND updated_ts > ?
            """,
            (last["ts"],),
        )
        expected = last["balance"] + float((flows or {}).get("net") or 0.0) + resolved_payout
        delta = state.balance - expected
        threshold = self.config.risk.unexpected_balance_change_frac * max(1.0, state.net_worth)
        # Gains and small mismatches are common (fills timing, external deposits, mark noise).
        # Only halt when a large unexplained loss shows up.
        if delta >= 0 or -delta <= threshold:
            return
        reason = f"unexplained loss of {-delta:.0f} mana beyond what bot orders and resolutions explain"
        self.store.kv_set("trading.pause", {"active": True, "reason": reason, "ts": now, "delta": delta})
        self.store.event("error", "portfolio", "large unexplained loss; new entries paused", delta=round(delta, 2), threshold=round(threshold, 2))
        self.store.audit("system", "trading.paused", reason=reason)

    # ---- marks -------------------------------------------------------------
    def _track_marks(self, state: PortfolioState, *, write: bool = True) -> None:
        """Maintain the high-water mark and the day's opening net worth for drawdown/daily-loss limits.

        With ``write=False`` the state gets the same values but nothing is stored.
        """
        if not state.data_ok:
            return
        nw = state.net_worth
        peak_key, day_key = f"{state.mode}.peak_net_worth", f"{state.mode}.day_start"
        peak = float(self.store.kv_get(peak_key, 0.0))
        if nw > peak:
            peak = nw
            if write:
                self.store.kv_set(peak_key, peak)
        today = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
        day = self.store.kv_get(day_key)
        if not day or day.get("date") != today:
            day = {"date": today, "net_worth": nw}
            if write:
                self.store.kv_set(day_key, day)
        state.peak_net_worth = peak
        state.day_start_net_worth = float(day["net_worth"])

    def reset_peak(self, mode: str, actor: str) -> None:
        """Manual reset of the drawdown high-water mark (after reviewing a breach)."""
        self.store.kv_set(f"{mode}.peak_net_worth", 0.0)
        self.store.audit(actor, "risk.peak_reset", mode=mode)

    def snapshot(self, state: PortfolioState) -> None:
        if not state.data_ok:
            return
        self.store.insert(
            "portfolio_snapshots",
            {
                "ts": state.ts, "mode": state.mode, "balance": state.balance, "position_value": state.position_value,
                "invested": state.invested, "loans": state.loans, "net_worth": state.net_worth,
                "realized_pnl": state.realized_pnl, "unrealized_pnl": state.unrealized_pnl, "n_positions": len(state.positions),
            },
        )

    # ---- paper ledger mutations (called by the paper broker inside a transaction) ----
    def paper_apply_buy(self, market_id: str, side: str, spent: float, shares: float, *, strategy: str, entry_prob: float, est_prob: float | None, now: float) -> None:
        balance = float(self.store.kv_get("paper.balance", 0.0))
        if spent > balance + 1e-6:
            raise ValueError("paper balance is insufficient for this fill")
        existing = self.store.one("SELECT * FROM positions WHERE mode = 'paper' AND market_id = ?", (market_id,))
        if existing and existing["status"] == "open":
            if existing["side"] != side:
                raise ValueError("refusing to buy the opposite side of an open position; sell it first")
            self.store.execute(
                "UPDATE positions SET shares = shares + ?, cost_basis = cost_basis + ?, updated_ts = ? WHERE mode = 'paper' AND market_id = ?",
                (shares, spent, now, market_id),
            )
        else:
            self.store.execute(
                """
                INSERT INTO positions (mode, market_id, side, shares, cost_basis, source, strategy, entry_prob, entry_est_prob, status, opened_ts, updated_ts)
                VALUES ('paper', ?, ?, ?, ?, 'bot', ?, ?, ?, 'open', ?, ?)
                ON CONFLICT(mode, market_id) DO UPDATE SET side = excluded.side, shares = excluded.shares,
                    cost_basis = excluded.cost_basis, realized_pnl = positions.realized_pnl, strategy = excluded.strategy,
                    entry_prob = excluded.entry_prob, entry_est_prob = excluded.entry_est_prob, status = 'open',
                    payout = NULL, closed_ts = NULL, opened_ts = excluded.opened_ts, updated_ts = excluded.updated_ts
                """,
                (market_id, side, shares, spent, strategy, entry_prob, est_prob, now, now),
            )
        self.store.kv_set("paper.balance", balance - spent)

    def paper_apply_sell(self, market_id: str, shares: float, proceeds: float, now: float) -> float:
        """Reduce a paper position. Returns realised P&L of the sold part."""
        pos = self.store.one("SELECT * FROM positions WHERE mode = 'paper' AND market_id = ? AND status = 'open'", (market_id,))
        if not pos:
            raise ValueError("no open paper position to sell")
        shares = min(shares, pos["shares"])
        cost = pos["cost_basis"] * (shares / pos["shares"]) if pos["shares"] > 0 else 0.0
        pnl = proceeds - cost
        remaining = pos["shares"] - shares
        if remaining <= 1e-6:
            self.store.execute(
                "UPDATE positions SET shares = 0, cost_basis = 0, realized_pnl = realized_pnl + ?, status = 'closed', closed_ts = ?, updated_ts = ? WHERE mode = 'paper' AND market_id = ?",
                (pnl, now, now, market_id),
            )
        else:
            self.store.execute(
                "UPDATE positions SET shares = ?, cost_basis = cost_basis - ?, realized_pnl = realized_pnl + ?, updated_ts = ? WHERE mode = 'paper' AND market_id = ?",
                (remaining, cost, pnl, now, market_id),
            )
        self.store.kv_set("paper.balance", float(self.store.kv_get("paper.balance", 0.0)) + proceeds)
        self.store.kv_set("paper.realized_pnl", float(self.store.kv_get("paper.realized_pnl", 0.0)) + pnl)
        return pnl

    def paper_settle(self, market_id: str, resolution: str, resolution_prob: float | None, now: float) -> float | None:
        """Pay out a paper position when its market resolves. Returns realised P&L, or None if no position."""
        pos = self.store.one("SELECT * FROM positions WHERE mode = 'paper' AND market_id = ? AND status = 'open'", (market_id,))
        if not pos:
            return None
        if resolution == "CANCEL":
            payout = pos["cost_basis"]  # N/A refunds what was paid
        elif resolution == "MKT":
            p_yes = resolution_prob if resolution_prob is not None else 0.5
            payout = pos["shares"] * (p_yes if pos["side"] == "YES" else 1 - p_yes)
        else:
            payout = pos["shares"] if resolution == pos["side"] else 0.0
        pnl = payout - pos["cost_basis"]
        with self.store.tx():
            self.store.execute(
                "UPDATE positions SET status = 'resolved', payout = ?, realized_pnl = realized_pnl + ?, closed_ts = ?, updated_ts = ? WHERE mode = 'paper' AND market_id = ?",
                (payout, pnl, now, now, market_id),
            )
            self.store.kv_set("paper.balance", float(self.store.kv_get("paper.balance", 0.0)) + payout)
            self.store.kv_set("paper.realized_pnl", float(self.store.kv_get("paper.realized_pnl", 0.0)) + pnl)
            self.store.audit("system", "paper.settled", market_id=market_id, resolution=resolution, payout=round(payout, 2), pnl=round(pnl, 2))
        return pnl
