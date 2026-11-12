"""Statistical probability model: a logistic model over market features.

The deployed model is deliberately a plain logistic regression. Its parameters are
a short list of numbers that serialise to JSON, can be read and diffed by a human,
and reproduce exactly on reload. Gradient boosting is evaluated in the backtester
for comparison but is not deployed unless it earns its extra opacity.

Because ``logit_p`` (the market price in log-odds) is a feature, the model is best
read as "the market price, recalibrated and nudged by context". With no real signal
it collapses to the identity and contributes nothing.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .features import FEATURE_NAMES, sigmoid


@dataclass
class StatModel:
    version: str
    feature_names: tuple[str, ...]
    mean: np.ndarray
    scale: np.ndarray
    coef: np.ndarray
    intercept: float
    shrink: float  # weight given to this model's shift away from the market, 0..1
    sigma: float  # typical error of the estimate, in probability units

    @classmethod
    def from_params(cls, version: str, params: dict[str, Any]) -> "StatModel":
        names = tuple(params["feature_names"])
        model = cls(
            version=version,
            feature_names=names,
            mean=np.asarray(params["mean"], dtype=float),
            scale=np.asarray(params["scale"], dtype=float),
            coef=np.asarray(params["coef"], dtype=float),
            intercept=float(params["intercept"]),
            shrink=float(np.clip(params.get("shrink", 0.5), 0.0, 1.0)),
            sigma=float(params.get("sigma", 0.08)),
        )
        if not (len(names) == model.mean.size == model.scale.size == model.coef.size):
            raise ValueError("stat model parameter lengths do not match its feature list")
        return model

    def to_params(self) -> dict[str, Any]:
        return {
            "kind": "logistic",
            "feature_names": list(self.feature_names),
            "mean": self.mean.tolist(),
            "scale": self.scale.tolist(),
            "coef": self.coef.tolist(),
            "intercept": self.intercept,
            "shrink": self.shrink,
            "sigma": self.sigma,
        }

    def _z(self, features: dict[str, float]) -> np.ndarray:
        x = np.array([features.get(name, 0.0) for name in self.feature_names], dtype=float)
        return (x - self.mean) / self.scale

    def predict(self, features: dict[str, float]) -> float:
        return sigmoid(float(self._z(features) @ self.coef + self.intercept))

    def contributions(self, features: dict[str, float], top: int = 5) -> list[tuple[str, float]]:
        """Largest per-feature contributions to the log-odds, excluding the market price itself."""
        contrib = self._z(features) * self.coef
        pairs = [(name, float(c)) for name, c in zip(self.feature_names, contrib) if name != "logit_p" and abs(c) > 1e-6]
        pairs.sort(key=lambda kv: -abs(kv[1]))
        return pairs[:top]


def fit_logistic(
    X: np.ndarray,
    y: np.ndarray,
    *,
    C: float = 0.3,
    sample_weight: np.ndarray | None = None,
    feature_names: tuple[str, ...] = FEATURE_NAMES,
) -> dict[str, Any]:
    """Fit an L2-regularised logistic regression and return JSON-ready parameters.

    ``C`` follows the usual convention (smaller is stronger regularisation), applied
    to standardised features.
    """
    from .learners import fit_logistic_newton

    mean = X.mean(axis=0)
    scale = X.std(axis=0)
    scale[scale < 1e-9] = 1.0
    coef, intercept = fit_logistic_newton((X - mean) / scale, y, C=C, sample_weight=sample_weight)
    return {
        "kind": "logistic",
        "feature_names": list(feature_names),
        "mean": mean.tolist(),
        "scale": scale.tolist(),
        "coef": coef.tolist(),
        "intercept": intercept,
    }


def predict_matrix(params: dict[str, Any], X: np.ndarray) -> np.ndarray:
    z = (X - np.asarray(params["mean"])) / np.asarray(params["scale"])
    logits = z @ np.asarray(params["coef"]) + params["intercept"]
    return 1 / (1 + np.exp(-np.clip(logits, -30, 30)))
