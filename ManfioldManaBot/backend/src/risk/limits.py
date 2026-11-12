"""Correlation and concentration limits beyond simple category caps."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from api.models import Market
from portfolio.manager import PortfolioManager


@dataclass
class LimitDecision:
    ok: bool
    reason: str = ""


def extract_group_slug(market: Market) -> str:
    raw = market.raw_data or {}
    slugs = raw.get("groupSlugs")
    if isinstance(slugs, list) and slugs:
        return str(slugs[0])
    return "unknown"


def extract_creator_id(market: Market) -> str:
    raw = market.raw_data or {}
    return str(raw.get("creatorId") or raw.get("creatorUsername") or "unknown")


class CorrelationLimiter:
    def __init__(
        self,
        portfolio: PortfolioManager,
        max_group_exposure_ratio: float = 0.12,
        max_creator_exposure_ratio: float = 0.08,
    ):
        self.portfolio = portfolio
        self.max_group_exposure_ratio = float(max_group_exposure_ratio)
        self.max_creator_exposure_ratio = float(max_creator_exposure_ratio)

    def check(self, market: Market, additional_notional: float) -> LimitDecision:
        group = extract_group_slug(market)
        if not self.portfolio.can_add_group_exposure(group, additional_notional, self.max_group_exposure_ratio):
            return LimitDecision(False, f"group exposure cap: {group}")
        # Creator exposure placeholder (can be expanded later)
        return LimitDecision(True, "")

