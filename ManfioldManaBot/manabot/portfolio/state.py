"""Immutable-ish view of the portfolio at one moment, shared by strategy, risk and UI."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field


@dataclass
class PositionView:
    market_id: str
    question: str
    side: str  # YES | NO (the side with shares)
    shares: float
    cost_basis: float
    value: float  # mark-to-market: shares * current price of the held side
    price: float  # current price of the held side
    source: str = "bot"  # bot | external (opened outside this system)
    category: str = "other"
    cluster_id: str = ""
    loan: float = 0.0
    strategy: str = ""
    entry_prob: float | None = None
    entry_est_prob: float | None = None
    opened_ts: float | None = None
    close_time: float | None = None
    binary: bool = True

    @property
    def unrealized_pnl(self) -> float:
        return self.value - self.cost_basis

    @property
    def at_risk(self) -> float:
        """Mana that can still be lost on this position: its current value.

        Shares pay between 0 and 1 each, so a long position can fall to zero and no
        further. Loans against it stay owed regardless and are netted in net worth.
        """
        return max(0.0, self.value)

    @property
    def exposure(self) -> float:
        """Figure used for concentration limits: the larger of cost and current value.

        Using value alone would shrink a losing position's exposure and invite
        averaging down into it; using cost alone would ignore a winner's growth.
        """
        return max(self.cost_basis, self.value, 0.0)


@dataclass
class PortfolioState:
    mode: str
    ts: float
    balance: float
    positions: list[PositionView] = field(default_factory=list)
    loans: float = 0.0
    open_order_commitment: float = 0.0  # mana reserved by resting limit orders
    realized_pnl: float = 0.0
    peak_net_worth: float = 0.0
    day_start_net_worth: float = 0.0
    reported_net_worth: float | None = None  # Manifold: balance + investmentValue
    investment_value: float | None = None  # Manifold portfolio investmentValue (net of loans)
    data_ok: bool = True
    notes: list[str] = field(default_factory=list)

    @property
    def position_value(self) -> float:
        """Mark-to-market of shares from per-contract metrics (gross; loans are separate)."""
        return sum(p.value for p in self.positions)

    @property
    def invested(self) -> float:
        if self.investment_value is not None:
            return max(0.0, self.investment_value)
        return sum(p.cost_basis for p in self.positions)

    @property
    def unrealized_pnl(self) -> float:
        return sum(p.unrealized_pnl for p in self.positions)

    @property
    def net_worth(self) -> float:
        """Account equity. Live uses Manifold's balance + investmentValue (loans already netted there)."""
        if self.reported_net_worth is not None:
            return self.reported_net_worth
        return self.balance + self.position_value - self.loans

    @property
    def at_risk(self) -> float:
        """Capital tied up in positions (Manifold investmentValue when live) plus resting orders."""
        if self.investment_value is not None:
            return max(0.0, self.investment_value) + self.open_order_commitment
        return sum(p.at_risk for p in self.positions) + self.open_order_commitment

    @property
    def utilization(self) -> float:
        return self.at_risk / self.net_worth if self.net_worth > 0 else 1.0

    @property
    def available_cash(self) -> float:
        return self.balance - self.open_order_commitment

    @property
    def bot_positions(self) -> list[PositionView]:
        return [p for p in self.positions if p.source == "bot"]

    @property
    def drawdown(self) -> float:
        peak = max(self.peak_net_worth, self.net_worth)
        return (peak - self.net_worth) / peak if peak > 0 else 0.0

    @property
    def daily_loss(self) -> float:
        start = self.day_start_net_worth
        return (start - self.net_worth) / start if start > 0 else 0.0

    def position(self, market_id: str) -> PositionView | None:
        return next((p for p in self.positions if p.market_id == market_id), None)

    def exposure_by(self, attr: str) -> dict[str, float]:
        out: dict[str, float] = defaultdict(float)
        for p in self.positions:
            out[getattr(p, attr) or p.market_id] += p.exposure
        return dict(out)

    def market_exposure(self, market_id: str) -> float:
        return sum(p.exposure for p in self.positions if p.market_id == market_id)

    def cluster_exposure(self, cluster_id: str) -> float:
        return sum(p.exposure for p in self.positions if (p.cluster_id or p.market_id) == cluster_id)

    def category_exposure(self, category: str) -> float:
        return sum(p.exposure for p in self.positions if p.category == category)
