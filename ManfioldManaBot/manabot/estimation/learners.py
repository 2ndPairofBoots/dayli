"""Small numpy implementations of the two learners the system uses.

Written here rather than imported from scikit-learn because scikit-learn's compiled
extensions (via scipy) are blocked by the Windows Application Control policy on the
machine this bot runs on. Both learners are standard and deliberately simple:

* L2-regularised logistic regression, fitted by Newton's method.
* Gradient-boosted depth-limited trees on logistic loss with histogram splits.

They are covered by tests against data with a known answer.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-np.clip(x, -30, 30)))


# --------------------------------------------------------------------------
# Logistic regression
# --------------------------------------------------------------------------
def fit_logistic_newton(Z: np.ndarray, y: np.ndarray, *, C: float = 1.0, sample_weight: np.ndarray | None = None, max_iter: int = 100, tol: float = 1e-8) -> tuple[np.ndarray, float]:
    """Minimise ``0.5*|coef|^2 + C * sum(w_i * logloss_i)``; the intercept is not penalised.

    ``Z`` should already be standardised. Returns ``(coef, intercept)``.
    """
    n, d = Z.shape
    w = np.ones(n) if sample_weight is None else np.asarray(sample_weight, dtype=float)
    A = np.hstack([Z, np.ones((n, 1))])
    beta = np.zeros(d + 1)
    penalty = np.ones(d + 1) / C
    penalty[-1] = 0.0

    def objective(b: np.ndarray) -> float:
        z = A @ b
        loss = np.sum(w * (np.logaddexp(0, z) - y * z))
        return float(loss + 0.5 * np.sum(penalty * b * b))

    current = objective(beta)
    for _ in range(max_iter):
        p = _sigmoid(A @ beta)
        grad = A.T @ (w * (p - y)) + penalty * beta
        hess = (A * (w * p * (1 - p))[:, None]).T @ A + np.diag(penalty + 1e-10)
        step = np.linalg.solve(hess, grad)
        scale = 1.0
        while scale > 1e-4:  # backtracking keeps the objective decreasing
            candidate = beta - scale * step
            value = objective(candidate)
            if value <= current:
                break
            scale /= 2
        else:
            break
        improvement = current - value
        beta, current = candidate, value
        if improvement < tol * max(1.0, abs(current)):
            break
    return beta[:-1], float(beta[-1])


# --------------------------------------------------------------------------
# Gradient-boosted trees
# --------------------------------------------------------------------------
@dataclass
class _Tree:
    feature: np.ndarray  # per internal node; -1 marks a leaf
    threshold_bin: np.ndarray
    left: np.ndarray
    right: np.ndarray
    value: np.ndarray


@dataclass
class GradientBoostedTrees:
    """Binary classifier: additive depth-limited trees fitted to logistic-loss gradients."""

    n_trees: int = 150
    max_depth: int = 3
    learning_rate: float = 0.05
    l2: float = 1.0
    min_samples_leaf: int = 40
    max_bins: int = 32
    edges: list[np.ndarray] = field(default_factory=list, repr=False)
    trees: list[_Tree] = field(default_factory=list, repr=False)
    base: float = 0.0

    def _bin(self, X: np.ndarray) -> np.ndarray:
        out = np.empty(X.shape, dtype=np.int64)
        for j, edges in enumerate(self.edges):
            out[:, j] = np.searchsorted(edges, X[:, j], side="right")
        return out

    def fit(self, X: np.ndarray, y: np.ndarray, sample_weight: np.ndarray | None = None) -> "GradientBoostedTrees":
        n, d = X.shape
        w = np.ones(n) if sample_weight is None else np.asarray(sample_weight, dtype=float)
        quantiles = np.linspace(0, 1, self.max_bins + 1)[1:-1]
        self.edges = [np.unique(np.quantile(X[:, j], quantiles)) for j in range(d)]
        B = self._bin(X)
        n_bins = self.max_bins
        offsets = np.arange(d) * n_bins
        flat = B + offsets  # one histogram index per (feature, bin)

        mean = float(np.clip(np.average(y, weights=w), 1e-4, 1 - 1e-4))
        self.base = float(np.log(mean / (1 - mean)))
        score = np.full(n, self.base)
        self.trees = []
        for _ in range(self.n_trees):
            p = _sigmoid(score)
            g = w * (p - y)
            h = w * p * (1 - p)
            tree = self._grow(flat, B, g, h, d, n_bins)
            self.trees.append(tree)
            score += self._predict_tree(tree, B)
        return self

    def _grow(self, flat: np.ndarray, B: np.ndarray, g: np.ndarray, h: np.ndarray, d: int, n_bins: int) -> _Tree:
        feature, threshold, left, right, value = [], [], [], [], []

        def add_node() -> int:
            for arr, default in ((feature, -1), (threshold, 0), (left, -1), (right, -1), (value, 0.0)):
                arr.append(default)
            return len(feature) - 1

        def build(rows: np.ndarray, depth: int) -> int:
            node = add_node()
            G, H = g[rows].sum(), h[rows].sum()
            value[node] = -self.learning_rate * G / (H + self.l2)
            if depth >= self.max_depth or rows.size < 2 * self.min_samples_leaf:
                return node
            idx = flat[rows].ravel()
            size = d * n_bins
            hist_g = np.bincount(idx, weights=np.repeat(g[rows], d), minlength=size).reshape(d, n_bins)
            hist_h = np.bincount(idx, weights=np.repeat(h[rows], d), minlength=size).reshape(d, n_bins)
            hist_n = np.bincount(idx, minlength=size).reshape(d, n_bins)
            GL, HL, NL = np.cumsum(hist_g, axis=1)[:, :-1], np.cumsum(hist_h, axis=1)[:, :-1], np.cumsum(hist_n, axis=1)[:, :-1]
            GR, HR, NR = G - GL, H - HL, rows.size - NL
            gain = GL**2 / (HL + self.l2) + GR**2 / (HR + self.l2) - G**2 / (H + self.l2)
            gain[(NL < self.min_samples_leaf) | (NR < self.min_samples_leaf)] = -np.inf
            best = int(np.argmax(gain))
            j, b = divmod(best, n_bins - 1)
            if not np.isfinite(gain[j, b]) or gain[j, b] <= 1e-12:
                return node
            go_left = B[rows, j] <= b
            feature[node], threshold[node] = j, b
            left[node] = build(rows[go_left], depth + 1)
            right[node] = build(rows[~go_left], depth + 1)
            return node

        build(np.arange(B.shape[0]), 0)
        return _Tree(np.array(feature), np.array(threshold), np.array(left), np.array(right), np.array(value))

    @staticmethod
    def _predict_tree(tree: _Tree, B: np.ndarray) -> np.ndarray:
        node = np.zeros(B.shape[0], dtype=np.int64)
        while True:
            feat = tree.feature[node]
            active = feat >= 0
            if not active.any():
                break
            rows = np.flatnonzero(active)
            go_left = B[rows, feat[rows]] <= tree.threshold_bin[node[rows]]
            node[rows] = np.where(go_left, tree.left[node[rows]], tree.right[node[rows]])
        return tree.value[node]

    def decision_function(self, X: np.ndarray) -> np.ndarray:
        B = self._bin(X)
        score = np.full(X.shape[0], self.base)
        for tree in self.trees:
            score += self._predict_tree(tree, B)
        return score

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        return _sigmoid(self.decision_function(X))
