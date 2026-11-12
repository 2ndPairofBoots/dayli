"""Validated models for Manifold API payloads.

Field names and semantics follow https://docs.manifold.markets/api (checked 2026-11).
API responses are external input: everything is type-checked and range-checked here,
unknown fields are ignored, and anything malformed raises instead of flowing onward.
Manifold timestamps are milliseconds; they are converted to seconds on the way in.
"""
from __future__ import annotations

import math
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator


def _seconds(value: Any) -> float | None:
    if value is None:
        return None
    ts = float(value)
    if not math.isfinite(ts) or ts <= 0:
        return None
    return ts / 1000.0 if ts > 1e11 else ts


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class Market(_Model):
    id: str = Field(min_length=1)
    question: str = ""
    url: str = ""
    slug: str = ""
    creator_id: str = Field("", alias="creatorId")
    creator_username: str = Field("", alias="creatorUsername")
    outcome_type: str = Field("", alias="outcomeType")
    mechanism: str = ""
    token: str = "MANA"
    created_time: float | None = Field(None, alias="createdTime")
    close_time: float | None = Field(None, alias="closeTime")
    is_resolved: bool = Field(False, alias="isResolved")
    resolution: str | None = None
    resolution_probability: float | None = Field(None, alias="resolutionProbability")
    resolution_time: float | None = Field(None, alias="resolutionTime")
    probability: float | None = Field(None, validation_alias=AliasChoices("probability", "prob"))
    pool: dict[str, float] | None = None
    p: float | None = None
    total_liquidity: float | None = Field(None, alias="totalLiquidity")
    volume: float = 0.0
    volume_24h: float = Field(0.0, alias="volume24Hours")
    unique_bettor_count: int = Field(0, alias="uniqueBettorCount")
    last_bet_time: float | None = Field(None, alias="lastBetTime")
    last_updated_time: float | None = Field(None, alias="lastUpdatedTime")
    group_slugs: list[str] = Field(default_factory=list, alias="groupSlugs")
    text_description: str = Field("", alias="textDescription")

    @field_validator("created_time", "close_time", "resolution_time", "last_bet_time", "last_updated_time", mode="before")
    @classmethod
    def _to_seconds(cls, v: Any) -> float | None:
        return _seconds(v)

    @field_validator("probability", "p", "resolution_probability", mode="before")
    @classmethod
    def _unit_interval(cls, v: Any) -> float | None:
        if v is None:
            return None
        x = float(v)
        if not math.isfinite(x) or x < 0 or x > 1:
            return None
        return x

    @field_validator("pool", mode="before")
    @classmethod
    def _pool(cls, v: Any) -> dict[str, float] | None:
        if not isinstance(v, dict):
            return None
        out: dict[str, float] = {}
        for key, value in v.items():
            try:
                x = float(value)
            except (TypeError, ValueError):
                return None
            if not math.isfinite(x) or x < 0:
                return None
            out[str(key)] = x
        return out or None

    @field_validator("group_slugs", mode="before")
    @classmethod
    def _slugs(cls, v: Any) -> list[str]:
        return [str(s) for s in v] if isinstance(v, list) else []

    @field_validator("question", "text_description", mode="before")
    @classmethod
    def _text(cls, v: Any) -> str:
        return v if isinstance(v, str) else ""

    @property
    def is_binary_cpmm(self) -> bool:
        return self.outcome_type == "BINARY" and self.mechanism == "cpmm-1"

    @property
    def has_pool(self) -> bool:
        pool = self.pool or {}
        return (
            self.p is not None
            and 0 < self.p < 1
            and pool.get("YES", 0) > 0
            and pool.get("NO", 0) > 0
        )


class Fill(_Model):
    amount: float = 0.0
    shares: float = 0.0
    matched_bet_id: str | None = Field(None, alias="matchedBetId")
    timestamp: float | None = None

    @field_validator("timestamp", mode="before")
    @classmethod
    def _to_seconds(cls, v: Any) -> float | None:
        return _seconds(v)


class Bet(_Model):
    id: str = Field("", validation_alias=AliasChoices("id", "betId"))
    contract_id: str = Field("", alias="contractId")
    user_id: str = Field("", alias="userId")
    outcome: str = ""
    amount: float = 0.0  # mana actually filled (negative for sales)
    shares: float = 0.0
    order_amount: float | None = Field(None, alias="orderAmount")
    limit_prob: float | None = Field(None, alias="limitProb")
    prob_before: float | None = Field(None, alias="probBefore")
    prob_after: float | None = Field(None, alias="probAfter")
    is_filled: bool | None = Field(None, alias="isFilled")
    is_cancelled: bool | None = Field(None, alias="isCancelled")
    is_redemption: bool = Field(False, alias="isRedemption")
    is_api: bool = Field(False, alias="isApi")
    created_time: float | None = Field(None, alias="createdTime")
    expires_at: float | None = Field(None, alias="expiresAt")
    fees: dict[str, float] = Field(default_factory=dict)
    fills: list[Fill] = Field(default_factory=list)
    answer_id: str | None = Field(None, alias="answerId")

    @field_validator("created_time", "expires_at", mode="before")
    @classmethod
    def _to_seconds(cls, v: Any) -> float | None:
        return _seconds(v)

    @field_validator("fees", mode="before")
    @classmethod
    def _fees(cls, v: Any) -> dict[str, float]:
        if not isinstance(v, dict):
            return {}
        return {str(k): float(x) for k, x in v.items() if isinstance(x, (int, float))}

    @property
    def total_fees(self) -> float:
        return sum(self.fees.values())

    @property
    def avg_price(self) -> float | None:
        return self.amount / self.shares if self.shares > 0 and self.amount > 0 else None

    @property
    def remaining(self) -> float:
        """Unfilled mana on a limit order."""
        if self.order_amount is None:
            return 0.0
        return max(0.0, self.order_amount - self.amount)


class LimitOrder(_Model):
    """An open resting limit order on a binary market's book."""

    id: str = ""
    user_id: str = Field("", alias="userId")
    outcome: str
    limit_prob: float = Field(alias="limitProb", gt=0, lt=1)
    order_amount: float = Field(alias="orderAmount", ge=0)
    amount: float = Field(0.0, ge=0)
    is_filled: bool = Field(False, alias="isFilled")
    is_cancelled: bool = Field(False, alias="isCancelled")
    expires_at: float | None = Field(None, alias="expiresAt")
    answer_id: str | None = Field(None, alias="answerId")

    @field_validator("expires_at", mode="before")
    @classmethod
    def _to_seconds(cls, v: Any) -> float | None:
        return _seconds(v)

    @property
    def remaining(self) -> float:
        return max(0.0, self.order_amount - self.amount)


class User(_Model):
    id: str = Field(min_length=1)
    username: str = ""
    name: str = ""
    balance: float = 0.0  # mana. (cashBalance is sweepstakes cash, a different token.)
    total_deposits: float = Field(0.0, alias="totalDeposits")
    is_bot: bool = Field(False, alias="isBot")
    created_time: float | None = Field(None, alias="createdTime")

    @field_validator("created_time", mode="before")
    @classmethod
    def _to_seconds(cls, v: Any) -> float | None:
        return _seconds(v)


class PortfolioMetrics(_Model):
    user_id: str = Field("", alias="userId")
    balance: float = 0.0
    investment_value: float = Field(0.0, alias="investmentValue")
    loan_total: float = Field(0.0, alias="loanTotal")
    total_deposits: float = Field(0.0, alias="totalDeposits")
    daily_profit: float | None = Field(None, alias="dailyProfit")
    profit: float | None = None
    timestamp: float | None = None

    @field_validator("timestamp", mode="before")
    @classmethod
    def _to_seconds(cls, v: Any) -> float | None:
        return _seconds(v)


class ContractMetric(_Model):
    contract_id: str = Field(alias="contractId")
    answer_id: str | None = Field(None, alias="answerId")
    has_shares: bool = Field(False, alias="hasShares")
    invested: float = 0.0
    loan: float = 0.0
    margin_loan: float = Field(0.0, alias="marginLoan")
    payout: float = 0.0  # current mark-to-market value of the shares
    profit: float = 0.0
    total_shares: dict[str, float] = Field(default_factory=dict, alias="totalShares")
    max_shares_outcome: str | None = Field(None, alias="maxSharesOutcome")
    last_bet_time: float | None = Field(None, alias="lastBetTime")

    @field_validator("last_bet_time", mode="before")
    @classmethod
    def _to_seconds(cls, v: Any) -> float | None:
        return _seconds(v)

    @field_validator("total_shares", mode="before")
    @classmethod
    def _shares(cls, v: Any) -> dict[str, float]:
        if not isinstance(v, dict):
            return {}
        return {str(k): float(x) for k, x in v.items() if isinstance(x, (int, float))}

    @field_validator("loan", "margin_loan", "invested", "payout", "profit", mode="before")
    @classmethod
    def _number(cls, v: Any) -> float:
        return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else 0.0

    @property
    def total_loan(self) -> float:
        return self.loan + self.margin_loan
