"""Cross-seed risk: posterior utility and pass probability averaged over a planning ensemble.

The v1 planner added the learned discrepancy to one fixed first-round template. When the simulator
saturates on that template (for example 266/266 orders, logit 6.3), even a large negative residual
leaves the predicted rate near 99%, although the same plan collapses on other exogenous draws. Here
every prediction is made on K simulator projections of reserved, never-measured seeds, each with its
own cohort logits, so a plan that sits near a queueing tipping point shows the collapse on the seeds
where it happens. A round-level discrepancy term e ~ N(0, sigma_e^2), shared by all plans of one
seed, carries the real-versus-simulated variation that the population GP mean does not.

    q_s(m, g) = sigmoid(z_s(m, g) + f(m, g) + e_s(g)),  f ~ GP posterior,  s = 1..K
    P(pass m) = mean over f draws and seeds of 1[W_s(m) >= tau]
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import torch

from .config import cost, plan_name
from .posterior import DT, Posterior, Table, logit, robust_cholesky, sobol_normal
from .projection import GROUPS, Projection, project

# Reserved planning rounds: projected only, never measured, disjoint from search rounds 1..12,
# benchmark label rounds 101..103 and the oracle rounds 21..23.
PLAN_ROUNDS = tuple(range(201, 225))
E_SEED = 20261214
# Frozen from the development study (bench/calib_v2.py, bench/tune_v2.py) before the v2 blind split.
SIGMA_E = 0.25
STOP_P = 0.95
KG_MIN = 1e-3  # below this, measuring any plan is not expected to change the lock


@dataclass
class Ensemble:
    """Cohort logits of the job's candidate table on K planning seeds."""

    Z: torch.Tensor  # (K, M, G)
    rounds: list[int]
    seconds: float

    @property
    def K(self) -> int:
        return self.Z.shape[0]


def from_projections(tab: Table, projs: list[Projection], rounds: list[int], seconds: float = 0.0) -> Ensemble:
    Z = torch.tensor([[[logit(*p.group_counts(m)[g]) for g in tab.groups] for m in tab.masks] for p in projs], dtype=DT)
    return Ensemble(Z, rounds, seconds)


def from_counts(tab: Table, counts, rounds: list[int]) -> Ensemble:
    """counts: (K, 64, 3, 2) successes/offered per mask and exclusive cohort, as bench/ensemble.py stores them."""
    gi = [GROUPS.index(g) for g in tab.groups]
    Z = torch.tensor([[[logit(float(c[m][j][0]), float(c[m][j][1])) for j in gi] for m in tab.masks] for c in counts], dtype=DT)
    return Ensemble(Z, list(rounds), 0.0)


def build(request: dict, tab: Table, schedule: list[int], k: int = len(PLAN_ROUNDS), cancel=None) -> Ensemble:
    """Project the K planning seeds one after another; a set cancel event stops before the next projection starts."""
    from .runner import Cancelled

    t0 = time.perf_counter()
    rounds = list(PLAN_ROUNDS[:k])
    projs = []
    for t in rounds:
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        projs.append(project(request, t, schedule, cancel=cancel))
        if cancel is not None and cancel.is_set():
            raise Cancelled()
    return from_projections(tab, projs, rounds, time.perf_counter() - t0)


def utility_draws(X: torch.Tensor, tab: Table, ens: Ensemble, goal, sigma_e: float, seed: int = E_SEED):
    """X (..., L) latent discrepancy draws -> U, W, q_all each (..., K, M) over the ensemble seeds."""
    from .design import utility

    K, M, G = ens.Z.shape
    Z = ens.Z.to(X.device).reshape(K, M * G)
    lead = X.shape[:-1]
    Xs = X.unsqueeze(-2) + Z  # (..., K, L)
    if sigma_e > 0:
        # One discrepancy per (inner draw, seed, cohort), shared by every plan of that seed and reused across
        # fantasies (common random numbers), so plan comparisons are not blurred by independent noise.
        gen = torch.Generator().manual_seed(seed)
        e = torch.randn(lead[-1], K, 1, G, generator=gen, dtype=DT).to(X.device) * sigma_e
        Xs = Xs + e.expand(lead[-1], K, M, G).reshape(lead[-1], K, M * G)
    return utility(Xs, tab, torch.zeros(M * G, dtype=DT, device=X.device), goal)


def summarize(post: Posterior, ens: Ensemble, goal, sigma_e: float, n: int = 256) -> dict:
    """Same rows as design.summarize, with every quantity averaged over the planning seeds."""
    X = post.draws(n)
    U, W, qall = utility_draws(X, post.tab, ens, goal, sigma_e)  # (n, K, M)
    Uf, Wf, qf = U.reshape(-1, U.shape[-1]), W.reshape(-1, W.shape[-1]), qall.reshape(-1, qall.shape[-1])
    best = Uf.max(-1).values
    tab = post.tab
    zero = tab.masks.index(0) if 0 in tab.masks else None
    seed_pass = (W + 1e-9 >= goal.tau).to(DT).mean(0)  # (K, M) pass rate per seed over f draws
    rows = []
    for i, m in enumerate(tab.masks):
        gain = qf[:, i] - (qf[:, zero] if zero is not None else 0)
        rows.append({
            "mask": m, "plan": plan_name(m), "cost": cost(m),
            "utility": float(Uf[:, i].mean()), "pPass": float((Wf[:, i] + 1e-9 >= goal.tau).to(DT).mean()),
            "worst": float(Wf[:, i].mean()), "worstP10": float(Wf[:, i].quantile(0.1)), "qAll": float(qf[:, i].mean()),
            "gain": float(gain.mean()), "gainLo": float(gain.quantile(0.05)), "gainHi": float(gain.quantile(0.95)),
            "regretMean": float((best - Uf[:, i]).mean()), "regretP90": float((best - Uf[:, i]).quantile(0.9)),
            "seedsFailing": int((seed_pass[:, i] < 0.5).sum()),
        })
    return {"rows": rows, "value": float(U.mean((0, 1)).max()), "seeds": ens.K, "sigmaE": sigma_e}


def knowledge_gradient(post: Posterior, ens: Ensemble, goal, actions: list[int], sigma_e: float, nf: int = 64, ni: int = 32,
                       k_seeds: int = 8, batch: int = 4, shared: bool = True, device: str = "cpu",
                       terminal: list[int] | None = None) -> dict:
    """One-step KG of design.knowledge_gradient with the inner utility averaged over a seed subset.

    Same fantasy identity X_cond = X + C H^T S^-1 (y' - H X - noise) and the same non-negative control
    variate mean_f[max_m E[U|f] - E[U(m_cur)|f]]; k_seeds evenly spaced planning seeds keep memory bounded.
    terminal: plans the decision may end on (the current plan and the max range over them); None means all.
    """
    from .design import new_noise
    from .posterior import SHARED_SD

    t0 = time.perf_counter()
    tab = post.tab
    dev = torch.device(device)
    idx = torch.linspace(0, ens.K - 1, min(k_seeds, ens.K)).round().long()
    sub = Ensemble(ens.Z[idx], [ens.rounds[i] for i in idx.tolist()], 0.0)
    mu, C = post.mu.to(dev), post.C.to(dev)
    Lc = robust_cholesky(C.cpu(), post.jitter).to(dev)
    L, G = mu.numel(), tab.G
    gen = torch.Generator().manual_seed(20261212)
    X = (torch.randn(ni, L, generator=gen, dtype=DT).to(dev) @ Lc.T) + mu
    eta = torch.randn(ni, 2 * G, generator=gen, dtype=DT).to(dev)
    eps_all = torch.randn(256, 2 * G, generator=gen, dtype=DT).to(dev)
    tab_dev = tab if dev.type == "cpu" else Table(tab.masks, tab.groups, tab.n, tab.S.to(dev), tab.P.to(dev), tab.F.to(dev),
                                                  tab.z0.to(dev), tab.k0.to(dev), tab.cost.to(dev))
    U0, _, _ = utility_draws(X, tab_dev, sub, goal, sigma_e)
    term = None if terminal is None else torch.tensor([tab.masks.index(m) for m in terminal], device=dev)
    m0 = U0.mean((0, 1))
    cur = int(m0.argmax()) if term is None else int(term[int(m0[term].argmax())])

    def run(acts: list[int], n_f: int) -> list[float]:
        eps = eps_all[:n_f]
        out = []
        for s in range(0, len(acts), batch):
            chunk = acts[s:s + batch]
            Hs, As, Ys, Ns = [], [], [], []
            for a in chunk:
                H = [tab.cell(0, g) for g in tab.groups] + [tab.cell(a, g) for g in tab.groups]
                var = torch.tensor(new_noise(tab, 0) + new_noise(tab, a), dtype=DT, device=dev)
                Sn = torch.diag(var) + (SHARED_SD**2 if shared else 0.0)
                Hi = torch.tensor(H, device=dev)
                S = C[Hi][:, Hi] + Sn
                Ls = torch.linalg.cholesky(0.5 * (S + S.T))
                Hs.append(Hi)
                As.append(torch.cholesky_solve(C[:, Hi].T, Ls).T)
                Ys.append(mu[Hi] + eps @ Ls.T)
                Ns.append(eta @ torch.linalg.cholesky(Sn).T)
            A = torch.stack(As)
            HX = torch.stack([X[:, h] for h in Hs])
            base = X[None] - (HX + torch.stack(Ns)) @ A.transpose(1, 2)
            shift = torch.stack(Ys) @ A.transpose(1, 2)
            Xc = base[:, None] + shift[:, :, None]  # (b, nf, ni, L)
            U, _, _ = utility_draws(Xc, tab_dev, sub, goal, sigma_e)  # (b, nf, ni, K, M)
            E = U.mean((2, 3))
            top = E.max(-1).values if term is None else E[..., term].max(-1).values
            out += (top - E[..., cur]).mean(1).tolist()
        return out

    kg = dict(zip(actions, run(actions, nf)))
    ranked = sorted(actions, key=lambda a: -kg[a])
    refined = False
    if len(ranked) > 1 and kg[ranked[0]] - kg[ranked[1]] <= max(1e-3, 0.05 * abs(kg[ranked[0]])):
        kg.update(dict(zip(ranked[:2], run(ranked[:2], 256))))
        refined = True
    return {"kg": kg, "current": tab.masks[cur], "refinedTop2": refined, "seconds": time.perf_counter() - t0,
            "fantasies": nf, "inner": ni, "seeds": len(idx), "device": device}


__all__ = ["PLAN_ROUNDS", "Ensemble", "build", "from_counts", "from_projections", "knowledge_gradient", "summarize", "utility_draws",
           "sobol_normal"]
