"""Risk manager: the last word on every order.

It receives an order *intent* (market, side, amount) plus the current portfolio and
answers with an allowed amount, possibly reduced, possibly zero. It never sees model
confidence, research text or a rationale, so no estimate, however sure of itself,
can argue its way past a limit. The execution engine calls it immediately before
every order, including manually approved ones.

Two kinds of stop exist:

* **Kill switch** (manual, or tripped by the drawdown limit): blocks everything,
  entries and exits alike, until a human clears it.
* **Halts** (daily loss, stale data, API failures, unexpected account activity):
  block new entries only. Exits stay possible so risk can still be reduced.

Loss model. Only binary cpmm-1 mana markets are tradeable here: a bought share pays
between 0 and 1, so the most a position can lose is what it is currently worth.
Any other mechanism (multiple choice, numeric, leveraged perpetuals, sweepstakes
cash) is refused outright rather than assumed to behave the same way.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from ..config import AppConfig
from ..db.store import Store
from ..portfolio.state import PortfolioState

KILL_KEY = "trading.kill"
PAUSE_KEY = "trading.pause"


@dataclass
class OrderIntent:
    market_id: str
    side: str
    kind: str  # buy | sell
    amount: float = 0.0  # mana (buy)
    shares: float = 0.0  # shares (sell)
    strategy: str = ""
    category: str = "other"
    cluster_id: str = ""


@dataclass
class CycleBudget:
    """Capital and order count already committed in the current cycle."""

    spent: float = 0.0
    orders: int = 0
    by_market: dict[str, float] = field(default_factory=dict)
    by_cluster: dict[str, float] = field(default_factory=dict)
    by_category: dict[str, float] = field(default_factory=dict)
    new_markets: set[str] = field(default_factory=set)

    def commit(self, intent: OrderIntent, amount: float, is_new_position: bool) -> None:
        self.spent += amount
        self.orders += 1
        self.by_market[intent.market_id] = self.by_market.get(intent.market_id, 0.0) + amount
        cluster = intent.cluster_id or intent.market_id
        self.by_cluster[cluster] = self.by_cluster.get(cluster, 0.0) + amount
        self.by_category[intent.category] = self.by_category.get(intent.category, 0.0) + amount
        if is_new_position:
            self.new_markets.add(intent.market_id)


@dataclass
class RiskDecision:
    allowed: bool
    amount: float = 0.0
    reasons: list[str] = field(default_factory=list)  # why it was blocked or reduced
    checks: list[dict[str, Any]] = field(default_factory=list)

    @property
    def reason(self) -> str:
        return "; ".join(self.reasons)


class RiskManager:
    def __init__(self, store: Store, config: AppConfig):
        self.store = store
        self.config = config

    # ---- switches ----------------------------------------------------------
    def kill_switch(self) -> dict[str, Any]:
        return self.store.kv_get(KILL_KEY, {"active": False})

    def engage_kill_switch(self, reason: str, actor: str) -> None:
        if self.kill_switch().get("active"):
            return
        self.store.kv_set(KILL_KEY, {"active": True, "reason": reason, "ts": time.time(), "actor": actor})
        self.store.audit(actor, "kill_switch.engaged", reason=reason)
        self.store.event("error", "risk", f"KILL SWITCH ENGAGED: {reason}")

    def release_kill_switch(self, actor: str) -> None:
        self.store.kv_set(KILL_KEY, {"active": False, "released_ts": time.time(), "actor": actor})
        self.store.audit(actor, "kill_switch.released")
        self.store.event("warning", "risk", "kill switch released")

    def pause(self) -> dict[str, Any]:
        return self.store.kv_get(PAUSE_KEY, {"active": False})

    def set_pause(self, active: bool, reason: str, actor: str) -> None:
        self.store.kv_set(PAUSE_KEY, {"active": active, "reason": reason, "ts": time.time(), "actor": actor})
        self.store.audit(actor, "trading.paused" if active else "trading.resumed", reason=reason)

    # ---- global state ------------------------------------------------------
    def halts(self, state: PortfolioState, *, api_failures: int = 0, now: float | None = None, enforce: bool = True) -> list[str]:
        """Conditions that block new entries right now. Trips the kill switch on a drawdown breach.

        ``enforce=False`` only reports (for display); it never changes any state.
        """
        now = now or time.time()
        risk = self.config.risk
        reasons: list[str] = []
        if not state.data_ok:
            reasons.append("portfolio data unavailable")
        elif now - state.ts > risk.max_data_age_seconds:
            reasons.append(f"portfolio data is {now - state.ts:.0f}s old")
        if api_failures >= risk.max_consecutive_api_failures:
            reasons.append(f"{api_failures} consecutive API failures")
        pause = self.pause()
        if pause.get("active"):
            reasons.append(f"paused: {pause.get('reason', '')}")
        if state.data_ok:
            if state.drawdown >= risk.max_drawdown_frac:
                breach = f"drawdown {state.drawdown:.1%} reached the {risk.max_drawdown_frac:.0%} limit ({state.mode})"
                if enforce:
                    self.engage_kill_switch(breach, "risk_manager")
                else:
                    reasons.append(breach)
            if state.daily_loss >= risk.max_daily_loss_frac:
                reasons.append(f"daily loss {state.daily_loss:.1%} reached the {risk.max_daily_loss_frac:.0%} limit")
        return reasons

    # ---- per-order check ---------------------------------------------------
    def check(
        self,
        intent: OrderIntent,
        state: PortfolioState,
        market: dict[str, Any],
        *,
        budget: CycleBudget | None = None,
        api_failures: int = 0,
        now: float | None = None,
    ) -> RiskDecision:
        now = now or time.time()
        risk = self.config.risk
        budget = budget or CycleBudget()
        decision = RiskDecision(allowed=False)

        def block(reason: str) -> RiskDecision:
            decision.reasons.append(reason)
            decision.allowed = False
            decision.amount = 0.0
            return decision

        kill = self.kill_switch()
        if kill.get("active"):
            return block(f"kill switch engaged: {kill.get('reason', '')}")
        if intent.side not in ("YES", "NO") or intent.kind not in ("buy", "sell"):
            return block("malformed order")
        if market.get("id") != intent.market_id:
            return block("market data does not match the order")
        if market.get("outcome_type") != "BINARY" or market.get("mechanism") != "cpmm-1":
            return block("unsupported market mechanism (loss profile not modelled)")
        if (market.get("token") or "MANA") != "MANA":
            return block("not a mana market")
        if market.get("is_resolved"):
            return block("market is resolved")
        if market.get("close_time") and market["close_time"] <= now:
            return block("market is closed")
        price_age = now - (market.get("price_ts") or 0)
        if price_age > risk.max_data_age_seconds:
            return block(f"market price is {price_age:.0f}s old")

        held = state.position(intent.market_id)

        if intent.kind == "sell":
            if not held or held.shares <= 0:
                return block("no position to sell")
            if held.source != "bot":
                return block("position was opened outside this system; the bot does not sell it")
            if held.side != intent.side:
                return block("sell side does not match the held side")
            decision.allowed = True
            decision.amount = min(intent.shares, held.shares)
            return decision

        # ---- entries ----
        halts = self.halts(state, api_failures=api_failures, now=now)
        if self.kill_switch().get("active"):
            return block("kill switch engaged: drawdown limit")
        if halts:
            return block("entries halted: " + "; ".join(halts))
        if held and held.side != intent.side:
            return block("already holding the opposite side")
        if not (intent.amount > 0):
            return block("order amount must be positive")

        cooldown_h = risk.market_cooldown_hours
        if intent.strategy == "live_sports_edge":
            cooldown_h = risk.market_cooldown_hours_live_sports
        cooldown = cooldown_h * 3600
        if cooldown > 0:
            last = self.store.scalar(
                "SELECT MAX(created_ts) FROM orders WHERE mode = ? AND market_id = ? AND kind = 'buy' AND status NOT IN ('rejected', 'abandoned', 'not_placed')",
                (state.mode, intent.market_id),
            )
            if last and now - last < cooldown:
                return block(f"market cooldown ({(cooldown - (now - last)) / 3600:.1f}h left)")

        if budget.orders >= risk.max_orders_per_cycle:
            return block("max orders per cycle reached")
        is_new = held is None and intent.market_id not in budget.new_markets
        if is_new and len(state.bot_positions) + len(budget.new_markets) >= risk.max_open_positions:
            return block("max open positions reached")

        nw = state.net_worth
        if nw <= 0:
            return block("net worth is not positive")
        cluster = intent.cluster_id or intent.market_id
        caps = {
            "max_order_mana": risk.max_order_mana,
            "max_position_frac": risk.max_position_frac * nw - state.market_exposure(intent.market_id) - budget.by_market.get(intent.market_id, 0.0),
            "max_event_frac": risk.max_event_frac * nw - state.cluster_exposure(cluster) - budget.by_cluster.get(cluster, 0.0),
            "max_category_frac": risk.max_category_frac * nw - state.category_exposure(intent.category) - budget.by_category.get(intent.category, 0.0),
            "min_cash_reserve": state.available_cash - budget.spent - risk.min_cash_reserve,
            "max_utilization_frac": risk.max_utilization_frac * nw - state.at_risk - budget.spent,
            "max_new_capital_per_cycle_frac": risk.max_new_capital_per_cycle_frac * nw - budget.spent,
        }
        amount = intent.amount
        for name, room in caps.items():
            room = max(0.0, room)
            decision.checks.append({"limit": name, "room": round(room, 2), "ok": room >= intent.amount})
            if room < amount:
                amount = room
                decision.reasons.append(f"reduced by {name}")
        amount = float(int(amount))
        if amount < risk.min_order_mana:
            binding = min(caps, key=lambda k: caps[k])
            return block(f"no room under {binding}")
        decision.allowed = True
        decision.amount = amount
        return decision
