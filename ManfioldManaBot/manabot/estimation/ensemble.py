"""Probability estimation: combine the market, external data, optional research, and an optional statistical model.

The market price is the prior. Each other signal moves the estimate away from it
in log-odds space by a *fraction* of its disagreement:

    logit(p) = logit(p_mkt) + w_data*(logit(p_data) - logit(p_mkt))
                            + w_stat*(logit(p_stat) - logit(p_mkt))
                            + w_llm *(logit(p_llm)  - logit(p_mkt))

External data (Polymarket, Kalshi, sportsbooks, spot thresholds) is the primary
edge source. LLM research is optional and off by default.
"""
from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from ..config import AppConfig
from ..data.models import DataSignal
from ..db.store import Store, loads
from .features import PriceHistory, build_features, logit, sigmoid
from .registry import ModelRegistry
from .statmodel import StatModel

DEFAULT_ENSEMBLE: dict[str, Any] = {
    "w_data": 0.70,  # strong cross-market match; scaled down by match_score and liquidity
    "w_llm": {"1": 0.15, "2": 0.40},
    "w_stat": 1.0,  # multiplies the stat model's own validated shrink factor
    "category_multiplier": {},
    "max_logit_shift": 1.5,
    "prob_floor": 0.02,
    "prob_ceil": 0.98,
}
SIGMA_MIN, SIGMA_MAX = 0.03, 0.30
NO_SIGNAL_SIGMA = 0.10
WEIGHT_UNCERTAINTY = 0.5


@dataclass
class Estimate:
    market_id: str
    ts: float
    market_prob: float
    prob: float
    prob_low: float
    prob_high: float
    sigma: float
    components: dict[str, Any] = field(default_factory=dict)
    drivers: list[dict[str, Any]] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    model_version: str = ""
    research_id: int | None = None
    research_tier: int = 0
    data_signal_id: int | None = None
    category: str = "other"
    id: int | None = None

    def side_prob(self, side: str) -> float:
        return self.prob if side == "YES" else 1 - self.prob


class EstimationEngine:
    def __init__(self, store: Store, config: AppConfig):
        self.store = store
        self.config = config
        self.registry = ModelRegistry(store)

    # ---- models ------------------------------------------------------------
    def ensemble_params(self) -> tuple[str, dict[str, Any]]:
        row = self.registry.active("ensemble")
        if not row:
            return "ensemble-default", DEFAULT_ENSEMBLE
        return row["version"], {**DEFAULT_ENSEMBLE, **row["params"]}

    def stat_model(self) -> StatModel | None:
        row = self.registry.active("stat")
        if not row:
            return None
        try:
            return StatModel.from_params(row["version"], row["params"])
        except (KeyError, ValueError):
            self.store.event("error", "estimation", "active stat model is unreadable; ignoring it", version=row["version"])
            return None

    # ---- estimation --------------------------------------------------------
    def estimate(
        self,
        market: dict[str, Any],
        research: dict[str, Any] | None = None,
        history: PriceHistory | None = None,
        data_signal: DataSignal | dict[str, Any] | None = None,
        *,
        now: float | None = None,
        persist: bool = True,
    ) -> Estimate:
        now = now or time.time()
        p_mkt = min(0.999, max(0.001, float(market["prob"])))
        l_mkt = logit(p_mkt)
        version, params = self.ensemble_params()
        category = market.get("category") or "other"
        components: dict[str, Any] = {"market": {"prob": round(p_mkt, 4)}}
        drivers: list[dict[str, Any]] = []
        assumptions = ["Market price is used as the prior; other signals shift it by a fraction of their disagreement."]
        shift = 0.0
        sigma_terms: list[float] = []
        data_signal_id: int | None = None
        has_external = False

        # -- external data (primary)
        signal = self._as_signal(data_signal)
        if signal is not None:
            data_signal_id = signal.id
            p_data = min(0.99, max(0.01, float(signal.yes_prob)))
            match = min(1.0, max(0.0, float(signal.match_score)))
            base_w = float(params.get("w_data", 0.70))
            # Thin external books get less weight; strong match + liquid book gets more.
            liq = signal.liquidity or 0.0
            liq_factor = 0.75 + 0.25 * min(1.0, math.log10(max(liq, 10.0)) / 5.0) if liq > 0 else 0.85
            if signal.source == "sportsbook":
                liq_factor = 0.95  # consensus across books; liquidity is not on the same scale
            if signal.source == "asset_price":
                # Spot thresholds are only trusted when near-certain (already crossed / hopeless).
                liq_factor = 1.0 if match >= 0.8 else 0.5
            live_espn = signal.kind == "live_sports" and signal.source == "espn"
            if live_espn:
                # In-play ESPN win probability is the primary edge; don't haircut like a thin Polymarket book.
                liq_factor = 1.0
                base_w = max(base_w, 0.90)
            cat_mult = float(params["category_multiplier"].get(category, 1.0))
            w_cap = 0.95 if live_espn else 0.85
            w_data = min(w_cap, base_w * match * liq_factor * cat_mult)
            delta = w_data * (logit(p_data) - l_mkt)
            shift += delta
            has_external = True
            components["data"] = {
                "prob": round(p_data, 4), "weight": round(w_data, 3), "shift_logit": round(delta, 4),
                "source": signal.source, "kind": signal.kind, "match_score": round(match, 3),
                "external_id": signal.external_id, "external_question": signal.external_question,
                "url": signal.url, "liquidity": signal.liquidity, "volume_24h": signal.volume_24h,
            }
            drivers.append({"source": "data", "name": f"{signal.source} {signal.kind}", "logit": round(delta, 4)})
            assumptions.append(
                f"{signal.source} signal weighted {w_data:.2f} (match {match:.2f}): {signal.external_question[:120]}"
            )
            disagreement = abs(p_data - p_mkt)
            if live_espn:
                sigma_terms.append(max(0.015, (1 - match) * 0.08 + disagreement * 0.08 * (1 - w_data)))
            else:
                sigma_terms.append(max(0.02, (1 - match) * 0.12 + disagreement * 0.15 * (1 - w_data)))

        # -- statistical model
        stat = self.stat_model()
        stat_sigma: float | None = None
        if stat and history is not None:
            feats = build_features(
                prob=p_mkt, now=now, created_time=market.get("created_time") or now,
                total_liquidity=market.get("total_liquidity") or 0.0, question=market.get("question") or "",
                category=category, history=history,
            )
            p_stat = stat.predict(feats)
            w_stat = float(params["w_stat"]) * stat.shrink
            delta = w_stat * (logit(p_stat) - l_mkt)
            shift += delta
            stat_sigma = stat.sigma
            components["stat"] = {"prob": round(p_stat, 4), "weight": round(w_stat, 3), "shift_logit": round(delta, 4), "version": stat.version}
            for name, contribution in stat.contributions(feats):
                drivers.append({"source": "stat", "name": name, "logit": round(contribution * w_stat, 4)})
            assumptions.append(f"Statistical model {stat.version} applied at weight {w_stat:.2f}.")
            version = f"{version}+{stat.version}"
            has_external = True
        elif stat:
            assumptions.append("Statistical model skipped: no bet history was loaded for this market.")

        # -- optional LLM research
        research_id, tier = None, 0
        usable = research is not None and research.get("status") == "ok" and research.get("prob") is not None
        if usable and research["injection_suspected"]:
            assumptions.append("Research ignored: possible prompt injection in the market's content.")
            components["llm"] = {"prob": research["prob"], "weight": 0.0, "ignored": "injection_suspected"}
            usable = False
        if usable:
            research_id, tier = research["id"], int(research["tier"])
            p_llm = min(0.99, max(0.01, float(research["prob"])))
            quality = float(research.get("evidence_quality") or 0.0)
            samples = loads(research.get("sample_probs"), []) or [p_llm]
            spread = _std(samples) if len(samples) > 1 else 0.0
            stated_range = max(0.0, (research.get("prob_high") or p_llm) - (research.get("prob_low") or p_llm))

            base_w = float(params["w_llm"].get(str(tier), 0.0))
            quality_factor = 0.35 + 0.65 * quality
            agreement = 1.0 / (1.0 + (spread / 0.08) ** 2)
            range_factor = 0.6 if stated_range > 0.5 else 1.0
            cat_mult = float(params["category_multiplier"].get(category, 1.0))
            w_llm = min(0.8, base_w * quality_factor * agreement * range_factor * cat_mult)

            delta = w_llm * (logit(p_llm) - l_mkt)
            shift += delta
            has_external = True
            components["llm"] = {
                "prob": round(p_llm, 4), "weight": round(w_llm, 3), "shift_logit": round(delta, 4), "tier": tier,
                "evidence_quality": quality, "sample_spread": round(spread, 4), "samples": samples,
                "factors": {"base": base_w, "quality": round(quality_factor, 3), "agreement": round(agreement, 3), "range": range_factor, "category": cat_mult},
            }
            drivers.append({"source": "research", "name": "independent research estimate", "logit": round(delta, 4)})
            assumptions.append(
                f"Tier-{tier} research weighted {w_llm:.2f} (evidence quality {quality:.2f}, sample agreement {agreement:.2f})."
            )
            sigma_terms.append(w_llm * max(spread, stated_range / 4))
            sigma_terms.append(0.02 + 0.05 * (1 - quality))

        if not has_external:
            sigma_terms.append(stat_sigma if stat_sigma is not None else NO_SIGNAL_SIGMA)
            assumptions.append("No external data signal: the estimate is the market price.")

        max_shift = float(params["max_logit_shift"])
        if abs(shift) > max_shift:
            assumptions.append(f"Total shift capped at {max_shift} log-odds.")
            shift = math.copysign(max_shift, shift)
        prob = sigmoid(l_mkt + shift)
        prob = min(float(params["prob_ceil"]), max(float(params["prob_floor"]), prob))
        # ε-contamination: shrink toward the market (Bayes justification for fractional Kelly).
        eps = float(getattr(self.config.strategy, "contamination_epsilon", 0.0) or 0.0)
        if eps > 0 and has_external:
            raw = prob
            prob = (1.0 - eps) * prob + eps * p_mkt
            assumptions.append(f"ε-contamination shrink {eps:.2f}: {raw:.3f} → {prob:.3f} toward market {p_mkt:.3f}.")
            components["contamination"] = {"epsilon": round(eps, 3), "raw_prob": round(raw, 4), "shrunk_prob": round(prob, 4)}
        sigma_terms.append(WEIGHT_UNCERTAINTY * abs(prob - p_mkt))
        if eps > 0:
            sigma_terms.append(0.5 * eps * abs(prob - p_mkt) + 0.01 * eps)
        sigma = min(SIGMA_MAX, max(SIGMA_MIN, math.sqrt(sum(t * t for t in sigma_terms))))

        estimate = Estimate(
            market_id=market["id"], ts=now, market_prob=round(p_mkt, 4), prob=round(prob, 4),
            prob_low=round(max(0.01, prob - 1.28 * sigma), 4), prob_high=round(min(0.99, prob + 1.28 * sigma), 4),
            sigma=round(sigma, 4), components=components, drivers=drivers, assumptions=assumptions,
            model_version=version, research_id=research_id, research_tier=tier, data_signal_id=data_signal_id,
            category=category,
        )
        if persist:
            row = asdict(estimate)
            row.pop("id")
            estimate.id = self.store.insert("estimates", row)
        return estimate

    def latest(self, market_id: str) -> dict[str, Any] | None:
        row = self.store.one("SELECT * FROM estimates WHERE market_id = ? ORDER BY ts DESC, id DESC LIMIT 1", (market_id,))
        if row:
            for key, default in (("components", {}), ("drivers", []), ("assumptions", [])):
                row[key] = loads(row[key], default)
        return row

    def _as_signal(self, value: DataSignal | dict[str, Any] | None) -> DataSignal | None:
        if value is None:
            return None
        if isinstance(value, DataSignal):
            return value
        try:
            return DataSignal(
                market_id=value["market_id"], source=value["source"], kind=value["kind"],
                yes_prob=float(value["yes_prob"]), match_score=float(value["match_score"]),
                external_id=value.get("external_id") or "", external_question=value.get("external_question") or "",
                url=value.get("url") or "", liquidity=value.get("liquidity"), volume_24h=value.get("volume_24h"),
                as_of=float(value.get("as_of") or time.time()), details=loads(value.get("details"), {}) or {},
                id=value.get("id"),
            )
        except (KeyError, TypeError, ValueError):
            return None


def _std(values: list[float]) -> float:
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))
