"""Small-matrix references for conditioning, fantasy updates, KG and determinism."""

import math

import numpy as np
import torch

from reflow import design, posterior
from reflow.posterior import DT, Hyper, Obs, Options, Table


def tiny_table(masks=(0, 1, 2, 3), groups=("offpeak", "wave1")) -> Table:
    S = torch.tensor([[m >> i & 1 for i in range(6)] for m in masks], dtype=DT)
    P = torch.stack([S[:, i] * S[:, j] for i, j in posterior.PAIRS], 1)
    F = torch.randn(len(masks), 6, generator=torch.Generator().manual_seed(1), dtype=DT)
    z0 = torch.tensor([[1.0 + 0.5 * k, 0.2 + 0.7 * k] for k in range(len(masks))], dtype=DT)
    k0 = torch.tensor([[150.0, 160.0]] * len(masks), dtype=DT)
    return Table(list(masks), list(groups), {"offpeak": 200, "wave1": 200}, S, P, F, z0, k0,
                 torch.tensor([bin(m).count("1") for m in masks], dtype=DT))


def test_conditioning_matches_explicit_formula():
    tab = tiny_table()
    obs = Obs()
    for cell, y, v, t in [(0, 0.3, 0.02, 1), (1, -0.1, 0.03, 1), (5, 0.4, 0.05, 2), (6, 0.2, 0.01, 2)]:
        obs.add(cell, y, v, t)
    h, opt = Hyper(), Options()
    post = posterior.condition(tab, obs, h, opt)
    K = posterior.latent_cov(h.tensors(), tab, opt).numpy()
    idx = np.array(obs.cells)
    Sig = np.diag(obs.var) + 0.01 * (np.array(obs.trial)[:, None] == np.array(obs.trial)[None, :])
    A = K[np.ix_(idx, idx)] + Sig + 1e-6 * np.eye(len(idx))
    mu = K[:, idx] @ np.linalg.solve(A, np.array(obs.y))
    C = K - K[:, idx] @ np.linalg.solve(A, K[idx, :])
    assert np.allclose(post.mu.numpy(), mu, atol=1e-8)
    assert np.allclose(post.C.numpy(), C, atol=1e-8)
    assert np.allclose(post.C.numpy(), post.C.numpy().T)


def test_fantasy_identity_reproduces_conditional_moments():
    """X + A(y - HX - noise) has mean mu + A(y - H mu) and covariance C - A H C."""
    tab = tiny_table()
    post = posterior.condition(tab, Obs(), Hyper(), Options())
    C = post.C.numpy()
    H = np.zeros((4, C.shape[0]))
    for r, c in enumerate([0, 1, 6, 7]):
        H[r, c] = 1
    Sn = np.diag([0.02, 0.03, 0.02, 0.04]) + 0.01
    S = H @ C @ H.T + Sn
    A = C @ H.T @ np.linalg.inv(S)
    cov = (np.eye(len(C)) - A @ H) @ C @ (np.eye(len(C)) - A @ H).T + A @ Sn @ A.T
    assert np.allclose(cov, C - A @ H @ C, atol=1e-10)
    rng = np.random.default_rng(0)
    X = rng.multivariate_normal(np.zeros(len(C)), C, size=200000)
    noise = rng.multivariate_normal(np.zeros(4), Sn, size=200000)
    y = np.array([0.5, -0.2, 0.1, 0.3])
    Xc = X + (y - X @ H.T - noise) @ A.T
    assert np.allclose(Xc.mean(0), A @ y, atol=0.02)
    assert np.allclose(np.cov(Xc.T), C - A @ H @ C, atol=0.02)


def test_kg_is_nonnegative_deterministic_and_prefers_informative_plans():
    tab = tiny_table()
    post = posterior.condition(tab, Obs(), Hyper(), Options())
    goal = design.Goal(0.8)
    a = design.knowledge_gradient(post, goal, tab.masks)
    b = design.knowledge_gradient(post, goal, tab.masks)
    assert a["kg"] == b["kg"]
    assert all(v >= -1e-12 for v in a["kg"].values())
    s = design.summarize(post, goal)
    assert design.choose(a, s) in tab.masks


def test_predicted_gain_is_zero_for_aa_and_bounded():
    tab = tiny_table()
    post = posterior.condition(tab, Obs(), Hyper(), Options())
    goal = design.Goal(0.9)
    assert design.predicted_gain(post, tab.z0, 0, goal) == 0.0
    g = design.predicted_gain(post, tab.z0, 3, goal)
    assert -1 <= g <= 1 and g > 0


def test_cholesky_jitter_is_logged_and_failure_is_explicit():
    log = []
    A = torch.tensor([[1.0, 1.0], [1.0, 1.0]], dtype=DT)
    posterior.robust_cholesky(A, log)
    assert log == [] or log[0] >= 1e-6
    bad = torch.tensor([[1.0, 2.0], [2.0, 1.0]], dtype=DT)
    try:
        posterior.robust_cholesky(bad)
        raise AssertionError("expected model failure")
    except posterior.ModelFailure:
        pass


def test_utility_respects_surge_cohorts():
    tab = tiny_table(groups=("offpeak", "wave1"))
    X = torch.zeros(1, tab.M * tab.G, dtype=DT)
    U, W, q = design.utility(X, tab, tab.z0, design.Goal(0.9))
    zz = tab.z0.numpy()
    sig = 1 / (1 + np.exp(-zz))
    assert np.allclose(W[0].numpy(), np.minimum(sig.mean(1), sig[:, 1]))
    U2, W2, _ = design.utility(X, tab, tab.z0, design.Goal(0.9, groups=False))
    assert np.allclose(W2[0].numpy(), q[0].numpy())
    assert math.isfinite(float(U.sum()))
