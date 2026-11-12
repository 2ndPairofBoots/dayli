"""Market candidate selection for deeper evaluation.

Keeps API usage low by evaluating only a shortlist each cycle.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

from api.models import Market


@dataclass
class Candidate:
    market: Market
    score: float
    prob_delta: float = 0.0


def select_candidates(
    markets: List[Market],
    prev_prob_by_market: Optional[Dict[str, float]] = None,
    limit: int = 150,
    min_liquidity: float = 50.0,
    min_volume: float = 250.0,
) -> List[Candidate]:
    prev_prob_by_market = prev_prob_by_market or {}
    out: List[Candidate] = []

    for m in markets or []:
        raw = m.raw_data or {}
        if str(raw.get("outcomeType", "")).upper() != "BINARY":
            continue
        if str(raw.get("mechanism", "")).lower() not in ("cpmm-1", "cpmm"):
            continue
        if m.is_closed():
            continue
        if float(m.liquidity or 0.0) < float(min_liquidity):
            continue
        if float(m.volume or 0.0) < float(min_volume):
            continue

        p_yes = float(m.get_answer_probability("YES") or 0.0)
        if p_yes <= 0.0 or p_yes >= 1.0:
            continue

        prev = prev_prob_by_market.get(m.id)
        delta = 0.0 if prev is None else float(p_yes - prev)

        # Heuristic score: prefer active, liquid markets and large recent moves.
        vol = float(m.volume or 0.0)
        liq = float(m.liquidity or 0.0)
        move = abs(delta)
        dist = abs(p_yes - 0.5)

        score = (vol ** 0.5) * 0.6 + (liq ** 0.5) * 0.3 + (move * 100.0) * 1.0 + (dist * 10.0) * 0.2
        out.append(Candidate(market=m, score=score, prob_delta=delta))

    out.sort(key=lambda c: c.score, reverse=True)
    return out[: max(1, int(limit))]

