import numpy as np

from manabot.estimation.learners import GradientBoostedTrees, fit_logistic_newton
from manabot.estimation.statmodel import StatModel, fit_logistic, predict_matrix


def _logloss(p, y):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def test_logistic_recovers_known_coefficients():
    rng = np.random.default_rng(0)
    Z = rng.normal(size=(20_000, 3))
    true = np.array([1.5, -0.7, 0.0])
    y = (rng.random(20_000) < 1 / (1 + np.exp(-(Z @ true + 0.3)))).astype(float)
    coef, intercept = fit_logistic_newton(Z, y, C=100.0)
    assert np.allclose(coef, true, atol=0.08)
    assert abs(intercept - 0.3) < 0.08


def test_logistic_regularisation_shrinks_coefficients():
    rng = np.random.default_rng(1)
    Z = rng.normal(size=(500, 4))
    y = (rng.random(500) < 1 / (1 + np.exp(-Z[:, 0]))).astype(float)
    loose, _ = fit_logistic_newton(Z, y, C=100.0)
    tight, _ = fit_logistic_newton(Z, y, C=0.001)
    assert np.linalg.norm(tight) < 0.5 * np.linalg.norm(loose)


def test_logistic_sample_weights_equal_duplication():
    rng = np.random.default_rng(2)
    Z = rng.normal(size=(300, 2))
    y = (rng.random(300) < 1 / (1 + np.exp(-Z[:, 0]))).astype(float)
    w = np.ones(300)
    w[:50] = 2.0
    weighted = fit_logistic_newton(Z, y, C=1.0, sample_weight=w)
    duplicated = fit_logistic_newton(np.vstack([Z, Z[:50]]), np.concatenate([y, y[:50]]), C=1.0)
    assert np.allclose(weighted[0], duplicated[0], atol=1e-5)
    assert abs(weighted[1] - duplicated[1]) < 1e-5


def test_fit_logistic_round_trips_through_stat_model():
    rng = np.random.default_rng(3)
    X = rng.normal(loc=2.0, scale=3.0, size=(2_000, 2))
    y = (rng.random(2_000) < 1 / (1 + np.exp(-(0.4 * X[:, 0] - 1)))).astype(float)
    params = fit_logistic(X, y, C=10.0, feature_names=("a", "b"))
    model = StatModel.from_params("v1", {**params, "shrink": 1.0, "sigma": 0.05})
    batch = predict_matrix(params, X[:5])
    single = [model.predict({"a": row[0], "b": row[1]}) for row in X[:5]]
    assert np.allclose(batch, single, atol=1e-9)
    assert StatModel.from_params("v1", model.to_params()).predict({"a": 1.0, "b": 2.0}) == model.predict({"a": 1.0, "b": 2.0})


def test_gbm_learns_an_interaction_a_linear_model_cannot():
    rng = np.random.default_rng(4)
    X = rng.uniform(-1, 1, size=(6_000, 3))
    p = np.where(X[:, 0] * X[:, 1] > 0, 0.85, 0.15)  # XOR-like: no linear signal
    y = (rng.random(6_000) < p).astype(float)
    train, test = slice(0, 4_000), slice(4_000, None)
    gbm = GradientBoostedTrees(n_trees=80, max_depth=3, learning_rate=0.1, min_samples_leaf=20).fit(X[train], y[train])
    coef, intercept = fit_logistic_newton(X[train], y[train], C=1.0)
    linear = 1 / (1 + np.exp(-(X[test] @ coef + intercept)))
    assert _logloss(gbm.predict_proba(X[test]), y[test]) < 0.50
    assert _logloss(linear, y[test]) > 0.68


def test_gbm_does_not_invent_signal_from_noise():
    rng = np.random.default_rng(5)
    X = rng.normal(size=(3_000, 5))
    y = (rng.random(3_000) < 0.3).astype(float)
    gbm = GradientBoostedTrees(n_trees=50, min_samples_leaf=60).fit(X[:2_000], y[:2_000])
    preds = gbm.predict_proba(X[2_000:])
    assert abs(preds.mean() - 0.3) < 0.05
    assert _logloss(preds, y[2_000:]) < _logloss(np.full(1_000, 0.3), y[2_000:]) + 0.03
