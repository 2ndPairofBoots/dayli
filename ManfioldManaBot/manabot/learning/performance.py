"""Learning and performance: score what the system predicted against what happened.

Everything here is measurement. The only thing it can change is to *propose* new
ensemble weights as a candidate model version, which does nothing until a human
activates it (and can be rolled back afterwards). It cannot touch code, risk
limits or configuration.

Forecast scoring uses one estimate per market (the first one that included
research) so that a market estimated fifty times does not count fifty times, and
always reports the market price's score on the same markets as the benchmark.
"""
from __future__ import annotations

import logging
import math
import time
from typing import Any

import numpy as np

from ..db.store import Store, loads
from ..discovery.engine import DiscoveryEngine
from ..estimation.ensemble import DEFAULT_ENSEMBLE
from ..estimation.registry import ModelRegistry
from ..portfolio.manager import PortfolioManager

log = logging.getLogger(__name__)

MIN_MARKETS_FOR_PROPOSAL = 40
WEIGHT_GRID = [round(0.05 * i, 2) for i in range(17)]  # 0 .. 0.8


def _outcome(resolution: str | None, resolution_prob: float | None) -> float | None:
    if resolution == "YES":
        return 1.0
    if resolution == "NO":
        return 0.0
    if resolution == "MKT" and resolution_prob is not None:
        return float(resolution_prob)
    return None  # CANCEL / N/A: no outcome to score against


def _logit(p: float) -> float:
    p = min(1 - 1e-4, max(1e-4, p))
    return math.log(p / (1 - p))


def _point_losses(p: np.ndarray, y: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def _log_loss(p: np.ndarray, y: np.ndarray) -> float:
    return float(np.mean(_point_losses(p, y)))


def _mean_ci(diff: np.ndarray, reps: int = 2000) -> list[float] | None:
    if len(diff) < 10:
        return None
    rng = np.random.default_rng(3)
    means = diff[rng.integers(0, len(diff), size=(reps, len(diff)))].mean(axis=1)
    return [float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))]


class LearningEngine:
    def __init__(self, store: Store, discovery: DiscoveryEngine, portfolio: PortfolioManager):
        self.store = store
        self.discovery = discovery
        self.portfolio = portfolio
        self.registry = ModelRegistry(store)

    # ---- resolution tracking ----------------------------------------------
    async def check_resolutions(self, limit: int = 60) -> int:
        """Refresh tracked markets, record any that resolved, and settle paper positions."""
        now = time.time()
        rows = self.store.query(
            """
            SELECT m.id FROM markets m
            WHERE m.is_resolved = 0
              AND (m.id IN (SELECT market_id FROM positions WHERE status = 'open')
                   OR m.id IN (SELECT market_id FROM estimates WHERE research_tier >= 1))
            ORDER BY (m.close_time IS NOT NULL AND m.close_time < ?) DESC, m.price_ts ASC
            LIMIT ?
            """,
            (now, limit),
        )
        for row in rows:
            await self.discovery.hydrate(row["id"])
        return self.record_resolutions(now)

    def record_resolutions(self, now: float | None = None) -> int:
        """Record resolved markets not yet in ``resolutions`` (works from the local market table)."""
        now = now or time.time()
        pending = self.store.query(
            """
            SELECT m.* FROM markets m
            WHERE m.is_resolved = 1 AND m.id NOT IN (SELECT market_id FROM resolutions)
              AND (m.id IN (SELECT market_id FROM positions) OR m.id IN (SELECT market_id FROM estimates))
            """
        )
        for market in pending:
            resolution = market["resolution"] or "UNKNOWN"
            outcome = _outcome(resolution, market["resolution_prob"])
            paper_pnl = self.portfolio.paper_settle(market["id"], resolution, market["resolution_prob"], now)
            review = self._review(market, outcome, paper_pnl)
            self.store.insert(
                "resolutions",
                {"market_id": market["id"], "resolution": resolution, "outcome": outcome, "resolved_ts": market["resolution_time"], "recorded_ts": now, "review": review},
            )
            self.store.event("info", "learning", f"market resolved {resolution}", market_id=market["id"], verdict=review.get("verdict"), paper_pnl=paper_pnl)
        return len(pending)

    def _first_researched(self, market_id: str) -> dict[str, Any] | None:
        return self.store.one(
            """
            SELECT e.*, r.prob AS llm_prob, r.evidence_quality, r.injection_suspected
            FROM estimates e LEFT JOIN research r ON r.id = e.research_id
            WHERE e.market_id = ? AND e.research_tier >= 1 ORDER BY e.ts ASC, e.id ASC LIMIT 1
            """,
            (market_id,),
        )

    def _review(self, market: dict[str, Any], outcome: float | None, paper_pnl: float | None) -> dict[str, Any]:
        """Plain attribution of what happened on one market. Stored, not acted on."""
        review: dict[str, Any] = {"category": market["category"], "paper_pnl": None if paper_pnl is None else round(paper_pnl, 2)}
        est = self._first_researched(market["id"]) or self.store.one("SELECT * FROM estimates WHERE market_id = ? ORDER BY ts ASC, id ASC LIMIT 1", (market["id"],))
        if est is None or outcome is None:
            review["verdict"] = "not_scored" if outcome is None else "no_estimate"
            return review
        ours, mkt = (est["prob"] - outcome) ** 2, (est["market_prob"] - outcome) ** 2
        review.update(
            est_prob=est["prob"], market_prob_at_estimate=est["market_prob"], research_tier=est["research_tier"],
            brier_ours=round(ours, 4), brier_market=round(mkt, 4), beat_market=bool(ours < mkt - 1e-9),
            llm_prob=est.get("llm_prob"), evidence_quality=est.get("evidence_quality"),
        )
        traded = paper_pnl is not None or bool(
            self.store.one("SELECT 1 AS x FROM orders WHERE market_id = ? AND kind = 'buy' AND filled_amount > 0 LIMIT 1", (market["id"],))
        )
        if not traded:
            review["verdict"] = "forecast_only"
        elif paper_pnl is not None and paper_pnl >= 0:
            review["verdict"] = "win"
        elif ours < mkt:
            # Closer than the market and still lost: the price moved against a bet that was right to make.
            review["verdict"] = "loss_despite_better_estimate"
        elif est.get("evidence_quality") is not None and est["evidence_quality"] < 0.4:
            review["verdict"] = "loss_thin_evidence"
        elif abs(est["prob"] - est["market_prob"]) > 0.15:
            review["verdict"] = "loss_large_disagreement_was_wrong"
        else:
            review["verdict"] = "loss_estimate_error"
        return review

    # ---- forecast scoring --------------------------------------------------
    def _scored_rows(self) -> list[dict[str, Any]]:
        """One row per resolved market: first estimate with research *or* a data signal."""
        return self.store.query(
            """
            SELECT e.market_id, e.ts, e.prob, e.market_prob, e.research_tier, e.category, e.components,
                   r.prob AS llm_prob, r.evidence_quality, r.injection_suspected, x.outcome
            FROM estimates e
            JOIN resolutions x ON x.market_id = e.market_id AND x.outcome IS NOT NULL
            LEFT JOIN research r ON r.id = e.research_id
            WHERE (
                e.research_tier >= 1
                OR EXISTS (
                    SELECT 1 FROM data_signals d
                    WHERE d.market_id = e.market_id AND d.as_of <= e.ts + 1
                )
              )
              AND e.id = (
                  SELECT e2.id FROM estimates e2
                  WHERE e2.market_id = e.market_id
                    AND (
                      e2.research_tier >= 1
                      OR EXISTS (
                          SELECT 1 FROM data_signals d2
                          WHERE d2.market_id = e2.market_id AND d2.as_of <= e2.ts + 1
                      )
                    )
                  ORDER BY e2.ts ASC, e2.id ASC LIMIT 1
              )
            """
        )

    @staticmethod
    def _score(rows: list[dict[str, Any]]) -> dict[str, Any]:
        if not rows:
            return {"n": 0}
        y = np.array([r["outcome"] for r in rows])
        ours = np.array([r["prob"] for r in rows])
        mkt = np.array([r["market_prob"] for r in rows])
        out: dict[str, Any] = {
            "n": len(rows),
            "brier_ours": float(np.mean((ours - y) ** 2)), "brier_market": float(np.mean((mkt - y) ** 2)),
            "log_loss_ours": _log_loss(ours, y), "log_loss_market": _log_loss(mkt, y),
        }
        diff = (ours - y) ** 2 - (mkt - y) ** 2
        out["brier_diff"] = float(diff.mean())
        out["brier_diff_ci95"] = _mean_ci(diff)
        ci = out["brier_diff_ci95"]
        out["verdict"] = "not enough resolved markets to tell" if ci is None else ("better than market" if ci[1] < 0 else "worse than market" if ci[0] > 0 else "no measurable difference from market")
        llm_rows = [r for r in rows if r["llm_prob"] is not None]
        if llm_rows:
            ly = np.array([r["outcome"] for r in llm_rows])
            lp = np.array([r["llm_prob"] for r in llm_rows])
            out["brier_llm_alone"] = float(np.mean((lp - ly) ** 2))
        return out

    def forecast_report(self) -> dict[str, Any]:
        rows = self._scored_rows()
        report: dict[str, Any] = {"overall": self._score(rows), "by_category": {}, "by_tier": {}, "calibration": []}
        for key, field in (("by_category", "category"), ("by_tier", "research_tier")):
            groups: dict[Any, list[dict[str, Any]]] = {}
            for r in rows:
                groups.setdefault(r[field], []).append(r)
            report[key] = {str(k): self._score(v) for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))}
        if rows:
            p = np.array([r["prob"] for r in rows])
            y = np.array([r["outcome"] for r in rows])
            for lo in np.arange(0, 1, 0.1):
                sel = (p >= lo) & (p < lo + 0.1 if lo < 0.9 else p <= 1.0)
                if sel.any():
                    report["calibration"].append({"bin": f"{lo:.1f}-{lo + 0.1:.1f}", "n": int(sel.sum()), "mean_pred": float(p[sel].mean()), "observed": float(y[sel].mean())})
        return report

    # ---- trading results ---------------------------------------------------
    def trading_report(self, mode: str) -> dict[str, Any]:
        closed = self.store.query(
            """
            SELECT p.market_id, p.strategy, p.realized_pnl, p.status, m.category,
                   (SELECT COALESCE(SUM(o.filled_amount), 0) FROM orders o WHERE o.mode = p.mode AND o.market_id = p.market_id AND o.kind = 'buy') AS staked
            FROM positions p LEFT JOIN markets m ON m.id = p.market_id
            WHERE p.mode = ? AND p.source = 'bot' AND p.status IN ('closed', 'resolved')
            """,
            (mode,),
        )

        def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
            staked = sum(r["staked"] or 0 for r in rows)
            pnl = sum(r["realized_pnl"] or 0 for r in rows)
            wins = sum(1 for r in rows if (r["realized_pnl"] or 0) > 0)
            return {
                "n": len(rows), "wins": wins, "win_rate": wins / len(rows) if rows else None, "staked": round(staked, 2),
                "pnl": round(pnl, 2), "roi": pnl / staked if staked > 0 else None,
            }

        report: dict[str, Any] = {"mode": mode, "closed": summarise(closed), "by_strategy": {}, "by_category": {}}
        for key, field in (("by_strategy", "strategy"), ("by_category", "category")):
            groups: dict[str, list[dict[str, Any]]] = {}
            for r in closed:
                groups.setdefault(r[field] or "unknown", []).append(r)
            report[key] = {k: summarise(v) for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))}
        pnls = np.array([r["realized_pnl"] or 0.0 for r in closed])
        staked = np.array([r["staked"] or 0.0 for r in closed])
        if len(pnls) >= 10 and staked.sum() > 0:
            rng = np.random.default_rng(9)
            pick = rng.integers(0, len(pnls), size=(2000, len(pnls)))
            samples = pnls[pick].sum(axis=1) / np.maximum(staked[pick].sum(axis=1), 1e-9)
            report["closed"]["roi_ci95"] = [float(np.percentile(samples, 2.5)), float(np.percentile(samples, 97.5))]
        n = report["closed"]["n"]
        ci = report["closed"].get("roi_ci95")
        if n == 0:
            report["verdict"] = "No closed positions yet, so there is nothing to say about profitability."
        elif n < 30:
            report["verdict"] = f"Only {n} closed position{'' if n == 1 else 's'}: too few to say whether the strategy is profitable."
        elif ci and ci[0] > 0:
            report["verdict"] = "Closed positions show a positive return whose 95% interval excludes zero."
        elif ci and ci[1] < 0:
            report["verdict"] = "Closed positions show a loss whose 95% interval excludes zero."
        else:
            report["verdict"] = "Results so far are consistent with zero edge."
        verdicts = self.store.query("SELECT review FROM resolutions")
        counts: dict[str, int] = {}
        for row in verdicts:
            v = (loads(row["review"], {}) or {}).get("verdict", "unknown")
            counts[v] = counts.get(v, 0) + 1
        report["resolution_verdicts"] = counts
        return report

    # ---- model improvement (proposal only) --------------------------------
    def propose_ensemble_weights(self, actor: str = "learning") -> dict[str, Any]:
        """Fit research weights to resolved markets and register them as a *candidate* version.

        The fitted weight is the smallest one not measurably worse than the best (so
        research that has shown nothing loses weight instead of drifting), and the
        proposal moves only part of the way there, in proportion to how much data
        there is. The score is in-sample, so the candidate's metrics say so.
        """
        rows = [r for r in self._scored_rows() if r["llm_prob"] is not None and not r["injection_suspected"]]
        if len(rows) < MIN_MARKETS_FOR_PROPOSAL:
            return {"proposed": False, "reason": f"{len(rows)} resolved researched markets; {MIN_MARKETS_FOR_PROPOSAL} needed"}
        current_row = self.registry.active("ensemble")
        current = {**DEFAULT_ENSEMBLE, **(current_row["params"] if current_row else {})}
        new_w = dict(current["w_llm"])
        metrics: dict[str, Any] = {"in_sample": True, "tiers": {}}
        for tier in ("1", "2"):
            tier_rows = [r for r in rows if str(r["research_tier"]) == tier]
            if len(tier_rows) < MIN_MARKETS_FOR_PROPOSAL // 2:
                continue
            y = np.array([r["outcome"] for r in tier_rows])
            lm = np.array([_logit(r["market_prob"]) for r in tier_rows])
            ll = np.array([_logit(min(0.99, max(0.01, r["llm_prob"]))) for r in tier_rows])
            q = np.array([0.35 + 0.65 * (r["evidence_quality"] or 0.0) for r in tier_rows])
            per_market = np.array([_point_losses(1 / (1 + np.exp(-(lm + w * q * (ll - lm)))), y) for w in WEIGHT_GRID])
            losses = [float(row.mean()) for row in per_market]
            lowest = int(np.argmin(losses))
            n = len(tier_rows)
            # One-standard-error rule: the smallest weight that is not measurably worse than
            # the best one. When research adds nothing the loss is flat in the weight, and
            # taking the raw minimum would move the weight to wherever the noise happens to dip.
            chosen = lowest
            for i in range(lowest):
                gap = per_market[i] - per_market[lowest]
                if gap.mean() <= gap.std(ddof=1) / math.sqrt(n):
                    chosen = i
                    break
            best = WEIGHT_GRID[chosen]
            trust = n / (n + 100.0)
            old = float(current["w_llm"].get(tier, 0.0))
            new_w[tier] = round(old + trust * (best - old), 3)
            metrics["tiers"][tier] = {
                "n": n, "best_fit_weight": best, "lowest_loss_weight": WEIGHT_GRID[lowest], "previous_weight": old, "proposed_weight": new_w[tier],
                "log_loss_market_only": losses[0], "log_loss_at_best_fit": losses[chosen], "log_loss_lowest": losses[lowest],
            }
        if not metrics["tiers"]:
            return {"proposed": False, "reason": "not enough resolved markets in any research tier"}
        params = {**current, "w_llm": new_w}
        version = self.registry.register("ensemble", params, metrics, notes="Proposed from resolved markets; in-sample fit; activate manually after review.", actor=actor)
        return {"proposed": True, "version": version, "metrics": metrics}
