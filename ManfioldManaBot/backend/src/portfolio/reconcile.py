"""Reconciliation of local portfolio state against Manifold.

This module is used to make the bot restart-safe by rebuilding positions from
Manifold's contract metrics endpoints rather than trusting in-memory state.
"""

from __future__ import annotations

import logging
from typing import Dict, Any

from api.models import Position
from api.client import ManifoldClient
from portfolio.manager import PortfolioManager

logger = logging.getLogger(__name__)


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


async def reconcile_portfolio_from_manifold(
    client: ManifoldClient,
    portfolio: PortfolioManager,
    user_id: str,
    limit: int = 250,
) -> int:
    """Rebuild PortfolioManager.positions from Manifold contract metrics.

    Returns the number of positions loaded.
    """
    payload = await client.get_user_contract_metrics_with_contracts(
        user_id=user_id,
        limit=limit,
        per_answer=False,
        order="lastBetTime",
    )

    metrics_by_contract = payload.get("metricsByContract") if isinstance(payload, dict) else None
    contracts = payload.get("contracts") if isinstance(payload, dict) else None
    if not isinstance(metrics_by_contract, dict) or not isinstance(contracts, list):
        logger.warning("Reconcile: unexpected payload shape; skipping")
        return 0

    contract_by_id: Dict[str, dict] = {
        str(c.get("id")): c for c in contracts if isinstance(c, dict) and c.get("id")
    }

    rebuilt: Dict[str, Position] = {}

    for contract_id, metrics_list in metrics_by_contract.items():
        if not metrics_list or not isinstance(metrics_list, list):
            continue
        metric = metrics_list[0] if isinstance(metrics_list[0], dict) else None
        if not metric:
            continue

        total_shares = metric.get("totalShares")
        if not isinstance(total_shares, dict):
            continue

        contract = contract_by_id.get(str(contract_id), {})
        question = str(contract.get("question") or contract_id)
        prob_yes = _safe_float(contract.get("probability"), 0.0)
        if prob_yes <= 0.0:
            # Some payloads use "prob"; keep fallback.
            prob_yes = _safe_float(contract.get("prob"), 0.0)

        invested_total = _safe_float(metric.get("invested"), 0.0)

        for outcome in ("YES", "NO"):
            shares = _safe_float(total_shares.get(outcome), 0.0)
            if shares <= 0:
                continue

            # Approximate average cost: invested / total shares held for this outcome.
            # Note: Manifold metrics include loans and other components; this is an estimate.
            avg_cost = (invested_total / shares) if shares > 0 else 0.0
            current_price = prob_yes if outcome == "YES" else (1.0 - prob_yes)

            rebuilt[str(contract_id)] = Position(
                market_id=str(contract_id),
                market_question=question,
                outcome=outcome,
                shares=shares,
                avg_cost=avg_cost,
                current_price=current_price,
            )

    # Update cash/total balances separately from positions.
    user = await client.get_user()
    balance = user.cash_balance if user else portfolio.balance

    portfolio.reset_positions(rebuilt, balance=balance)
    logger.info("Reconcile: loaded %s positions from Manifold", len(rebuilt))
    return len(rebuilt)

