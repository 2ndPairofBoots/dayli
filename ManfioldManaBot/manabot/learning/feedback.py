"""Turn closed-trade feedback into runtime config changes.

Called after resolutions / on a schedule. Never loosens risk limits; only tightens
filters or shrinks size when a strategy is losing.
"""
from __future__ import annotations

import logging
from typing import Any

from ..config import AppConfig
from ..db.store import Store

log = logging.getLogger(__name__)

# Need a real sample before auto-tightening; early losses must not freeze activity.
_MIN_STRATEGY_N = 20
_MIN_OVERALL_N = 20


def apply_trading_feedback(bot: Any) -> dict[str, Any]:
    """Inspect paper+live closed P&L and tighten knobs when a strategy is bleeding."""
    store: Store = bot.store
    config: AppConfig = bot.config
    report_paper = bot.learning.trading_report("paper")
    report_live = bot.learning.trading_report("live")
    changes: dict[str, dict[str, Any]] = {}
    notes: list[str] = []

    def strategy_pnl(report: dict[str, Any], name: str) -> tuple[float, int]:
        block = (report.get("by_strategy") or {}).get(name) or {}
        return float(block.get("pnl") or 0.0), int(block.get("n") or 0)

    # Combine paper + live closed results for each strategy.
    for name in ("live_sports_edge", "data_edge"):
        pnl_p, n_p = strategy_pnl(report_paper, name)
        pnl_l, n_l = strategy_pnl(report_live, name)
        pnl, n = pnl_p + pnl_l, n_p + n_l
        if n < _MIN_STRATEGY_N:
            continue
        if name == "live_sports_edge" and pnl < 0:
            # Losing live-sports book: require larger WP moves and higher match quality.
            cur_move = float(config.data.live_games_trade_move)
            cur_match = float(config.data.min_match_score)
            new_move = min(0.08, max(cur_move, 0.04))
            new_match = min(0.75, max(cur_match, 0.65))
            if new_move > cur_move or new_match > cur_match:
                changes.setdefault("data", {})
                changes["data"]["live_games_trade_move"] = new_move
                changes["data"]["min_match_score"] = new_match
                notes.append(f"{name}: pnl={pnl:.1f} on {n} → trade_move={new_move}, min_match={new_match}")
        if name == "data_edge" and pnl < -20:
            cur_edge = float(config.strategy.min_edge)
            cur_match = float(config.data.min_match_score)
            new_edge = min(0.12, max(cur_edge, 0.08))
            new_match = min(0.70, max(cur_match, 0.60))
            changes.setdefault("strategy", {})
            changes.setdefault("data", {})
            changes["strategy"]["min_edge"] = new_edge
            changes["data"]["min_match_score"] = new_match
            notes.append(f"{name}: pnl={pnl:.1f} on {n} → min_edge={new_edge}, min_match={new_match}")

    # If overall closed ROI is clearly negative with enough trades, shrink size.
    live_closed = report_live.get("closed") or {}
    paper_closed = report_paper.get("closed") or {}
    use = live_closed if (live_closed.get("n") or 0) >= 5 else paper_closed
    n = int(use.get("n") or 0)
    pnl = float(use.get("pnl") or 0.0)
    if n >= _MIN_OVERALL_N and pnl < 0:
        cur_k = float(config.risk.kelly_multiplier)
        cur_ord = float(config.risk.max_order_mana)
        new_k = max(0.10, round(cur_k * 0.75, 3))
        # Do not claw back intentionally uncapped order ceilings.
        new_ord = cur_ord if cur_ord >= 10_000 else max(15.0, round(cur_ord * 0.75, 1))
        if new_k < cur_k or new_ord < cur_ord:
            changes.setdefault("risk", {})
            changes["risk"]["kelly_multiplier"] = new_k
            if new_ord < cur_ord:
                changes["risk"]["max_order_mana"] = new_ord
            notes.append(f"overall closed pnl={pnl:.1f} n={n} → kelly={new_k}, max_order={new_ord}")

    applied = False
    if changes:
        bot.update_config(changes, "feedback")
        applied = True
        store.event("info", "feedback", "applied trading feedback", notes=notes, changes=changes)
        log.info("trading feedback applied: %s", "; ".join(notes))
    result = {"applied": applied, "notes": notes, "changes": changes, "paper": report_paper.get("closed"), "live": report_live.get("closed")}
    store.kv_set("bot.last_feedback", result)
    return result
