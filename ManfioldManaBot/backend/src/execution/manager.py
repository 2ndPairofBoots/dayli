"""Execution manager for slippage-aware, limit-first trading."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Dict, Any

from api.client import ManifoldClient
from api.models import Market, ProposedBet, Bet
from execution.cpmm import build_state_from_market, simulate_cpmm_execution

logger = logging.getLogger(__name__)


@dataclass
class ExecutionDecision:
    mode: str  # market|limit|paper
    limit_prob: Optional[float]
    estimated_avg_price: float
    estimated_slippage: float


class IdempotencyStore:
    """Tiny persistence to avoid re-trading the same key across restarts."""

    def __init__(self, path: str = "state/executed_keys.json", max_keys: int = 50_000):
        self.path = Path(path)
        self.max_keys = max_keys
        self._keys: Dict[str, float] = {}
        self._loaded = False

    def load(self):
        if self._loaded:
            return
        self._loaded = True
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._keys = {str(k): float(v) for k, v in raw.items()}
        except Exception:
            self._keys = {}

    def seen(self, key: str) -> bool:
        self.load()
        return str(key) in self._keys

    def mark(self, key: str, ts: float):
        self.load()
        self._keys[str(key)] = float(ts)
        if len(self._keys) > self.max_keys:
            # Drop oldest ~10% keys
            items = sorted(self._keys.items(), key=lambda kv: kv[1], reverse=True)
            self._keys = dict(items[: int(self.max_keys * 0.9)])
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._keys), encoding="utf-8")


class ExecutionManager:
    def __init__(
        self,
        client: ManifoldClient,
        slip_cap: float = 0.02,
        estimated_fee_rate: float = 0.02,
        limit_first_min_size: float = 50.0,
        idempotency: Optional[IdempotencyStore] = None,
    ):
        self.client = client
        self.slip_cap = max(0.0, float(slip_cap))
        self.estimated_fee_rate = max(0.0, float(estimated_fee_rate))
        self.limit_first_min_size = max(0.0, float(limit_first_min_size))
        self.idempotency = idempotency or IdempotencyStore()

    def decide(self, market: Market, proposed: ProposedBet) -> ExecutionDecision:
        state = build_state_from_market(market)
        est = simulate_cpmm_execution(
            state,
            proposed.outcome,
            amount=float(proposed.size),
            fee_rate=self.estimated_fee_rate,
        )

        # If slippage is high or trade is big, use limit.
        use_limit = est.slippage >= self.slip_cap or float(proposed.size) >= self.limit_first_min_size

        limit_prob = None
        if use_limit:
            # limitProb is expressed in YES-probability space in Manifold.
            prob_yes = float(market.get_answer_probability("YES"))
            if proposed.outcome == "YES":
                limit_prob = min(0.99, max(0.01, prob_yes + self.slip_cap))
            else:
                limit_prob = min(0.99, max(0.01, prob_yes - self.slip_cap))

        return ExecutionDecision(
            mode="limit" if use_limit else "market",
            limit_prob=limit_prob,
            estimated_avg_price=float(est.avg_price),
            estimated_slippage=float(est.slippage),
        )

    async def execute(
        self,
        market: Market,
        proposed: ProposedBet,
        cycle_key: str,
        paper_trading: bool,
        now_ts: float,
    ) -> tuple[Optional[Bet], ExecutionDecision]:
        """Execute bet with persistence guard. Returns (bet, decision)."""
        if self.idempotency.seen(cycle_key):
            logger.info("Skipping %s: already executed previously", cycle_key)
            return None, ExecutionDecision("skipped", None, 0.0, 0.0)

        decision = self.decide(market, proposed)

        if paper_trading:
            self.idempotency.mark(cycle_key, now_ts)
            return None, ExecutionDecision(
                mode="paper",
                limit_prob=decision.limit_prob,
                estimated_avg_price=decision.estimated_avg_price,
                estimated_slippage=decision.estimated_slippage,
            )

        bet = await self.client.place_bet(
            market.id,
            proposed.outcome,
            int(proposed.size),
            limit_prob=decision.limit_prob,
        )
        if bet:
            self.idempotency.mark(cycle_key, now_ts)
        return bet, decision

