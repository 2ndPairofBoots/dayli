"""Market features for the statistical model.

One function builds features for both live estimation and backtesting, so the model
is always served exactly what it was trained on.

Leakage rules (the reason some obvious features are absent):

* Every input is "as of" a decision time ``t``; :class:`PriceHistory` only exposes
  bets created at or before ``t``.
* Nothing derived from the close or resolution time is used. The API reports
  ``closeTime`` as min(creator's date, resolution time), so on historical markets it
  encodes *when* the market resolved, which is strongly predictive of *how*.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from ..discovery.categorize import CATEGORIES, is_deadline_question

DAY = 86400.0


def clip_prob(p: float, lo: float = 0.01, hi: float = 0.99) -> float:
    return min(hi, max(lo, p))


def logit(p: float) -> float:
    p = clip_prob(p, 1e-4, 1 - 1e-4)
    return math.log(p / (1 - p))


def sigmoid(x: float) -> float:
    if x >= 0:
        return 1 / (1 + math.exp(-x))
    e = math.exp(x)
    return e / (1 + e)


@dataclass
class PriceHistory:
    """Time-ordered bet history of one market (times in seconds)."""

    times: np.ndarray
    prob_after: np.ndarray
    amounts: np.ndarray
    users: np.ndarray
    initial_prob: float

    @classmethod
    def from_rows(cls, rows: Sequence[Sequence[float]], initial_prob: float | None = None) -> "PriceHistory":
        """``rows`` are ``[time_s, prob_before, prob_after, amount, user_index]`` in any order."""
        if not rows:
            return cls(np.empty(0), np.empty(0), np.empty(0), np.empty(0, dtype=np.int64), initial_prob if initial_prob is not None else 0.5)
        arr = np.asarray(rows, dtype=float)
        arr = arr[np.argsort(arr[:, 0], kind="stable")]
        first = float(arr[0, 1]) if initial_prob is None else initial_prob
        return cls(arr[:, 0], arr[:, 2], np.abs(arr[:, 3]), arr[:, 4].astype(np.int64), first)

    def _count(self, t: float) -> int:
        return int(np.searchsorted(self.times, t, side="right"))

    def prob_at(self, t: float) -> float:
        n = self._count(t)
        return float(self.prob_after[n - 1]) if n else self.initial_prob

    def volume_until(self, t: float) -> float:
        return float(self.amounts[: self._count(t)].sum())

    def volume_between(self, t0: float, t1: float) -> float:
        return float(self.amounts[self._count(t0) : self._count(t1)].sum())

    def bettors_until(self, t: float) -> int:
        n = self._count(t)
        if not n:
            return 0
        active = self.users[:n][self.amounts[:n] > 0]
        return int(np.unique(active).size)

    def last_bet_time(self, t: float) -> float | None:
        n = self._count(t)
        return float(self.times[n - 1]) if n else None

    def n_bets_until(self, t: float) -> int:
        return self._count(t)

    def logit_volatility(self, t: float, days: int = 14) -> float:
        """Std-dev of daily logit changes over the trailing window (0 if too short)."""
        points = [logit(self.prob_at(t - i * DAY)) for i in range(days + 1)]
        diffs = np.diff(points)
        return float(np.std(diffs)) if len(diffs) >= 2 else 0.0


NUMERIC_FEATURES = (
    "logit_p",
    "abs_dist",
    "log_liquidity",
    "log_volume",
    "log_bettors",
    "log_age_days",
    "chg_1d",
    "chg_7d",
    "recent_volume_share",
    "log_days_since_bet",
    "volatility_14d",
    "is_deadline",
    "q_len",
)
FEATURE_NAMES: tuple[str, ...] = NUMERIC_FEATURES + tuple(f"cat_{c}" for c in CATEGORIES)


def build_features(
    *,
    prob: float,
    now: float,
    created_time: float,
    total_liquidity: float,
    question: str,
    category: str,
    history: PriceHistory | None = None,
    volume: float | None = None,
    bettors: int | None = None,
) -> dict[str, float]:
    """Feature dict for one market at decision time ``now``.

    ``history`` supplies as-of momentum, volume and bettor counts. When it is absent
    (cheap live screening), momentum terms are zero and ``volume``/``bettors`` come
    from the market record.
    """
    p = clip_prob(prob)
    lp = logit(p)
    age_days = max(0.0, (now - created_time) / DAY)

    if history is not None:
        vol = history.volume_until(now)
        n_bettors = history.bettors_until(now)
        chg_1d = lp - logit(clip_prob(history.prob_at(now - DAY))) if age_days >= 1 else lp - logit(clip_prob(history.initial_prob))
        chg_7d = lp - logit(clip_prob(history.prob_at(now - 7 * DAY))) if age_days >= 7 else lp - logit(clip_prob(history.initial_prob))
        recent = history.volume_between(now - 7 * DAY, now)
        recent_share = recent / vol if vol > 0 else 0.0
        last = history.last_bet_time(now)
        since_bet = (now - last) / DAY if last is not None else age_days
        volatility = history.logit_volatility(now)
    else:
        vol = float(volume or 0.0)
        n_bettors = int(bettors or 0)
        chg_1d = chg_7d = 0.0
        recent_share = 0.0
        since_bet = 0.0
        volatility = 0.0

    features = {
        "logit_p": lp,
        "abs_dist": abs(p - 0.5),
        "log_liquidity": math.log1p(max(0.0, total_liquidity)),
        "log_volume": math.log1p(max(0.0, vol)),
        "log_bettors": math.log1p(max(0, n_bettors)),
        "log_age_days": math.log1p(age_days),
        "chg_1d": float(np.clip(chg_1d, -6, 6)),
        "chg_7d": float(np.clip(chg_7d, -6, 6)),
        "recent_volume_share": float(np.clip(recent_share, 0, 1)),
        "log_days_since_bet": math.log1p(max(0.0, since_bet)),
        "volatility_14d": float(min(volatility, 5.0)),
        "is_deadline": 1.0 if is_deadline_question(question) else 0.0,
        "q_len": min(len(question or ""), 300) / 100.0,
    }
    for cat in CATEGORIES:
        features[f"cat_{cat}"] = 1.0 if category == cat else 0.0
    return features


def to_vector(features: dict[str, float]) -> np.ndarray:
    return np.array([features[name] for name in FEATURE_NAMES], dtype=float)
