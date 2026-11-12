"""Shared types for external probability signals."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ExternalMarket:
    """A binary market (or sportsbook line) from somewhere other than Manifold."""

    source: str
    external_id: str
    question: str
    yes_prob: float
    url: str = ""
    liquidity: float | None = None
    volume_24h: float | None = None
    close_time: float | None = None
    sport: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class DataSignal:
    """A probability for a Manifold market taken from external data."""

    market_id: str
    source: str  # polymarket | kalshi | asset_price | sportsbook
    kind: str  # cross_market | threshold | sports
    yes_prob: float
    match_score: float
    external_id: str
    external_question: str
    url: str = ""
    liquidity: float | None = None
    volume_24h: float | None = None
    as_of: float = 0.0
    details: dict[str, Any] = field(default_factory=dict)
    id: int | None = None

    def to_row(self) -> dict[str, Any]:
        row = asdict(self)
        row.pop("id", None)
        return row
