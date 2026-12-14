"""Multi-output GP on the simulator-to-testbed discrepancy of cohort logits.

Latent f(m, g) = z_real(m, g) - z_sim(m, g) for plan m and exclusive cohort g.
K((m,g),(m',g')) = sigma^2 K_m(m,m') B[g,g'], FP64 Cholesky, no explicit inverse.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass, field
from itertools import combinations

import torch

from .config import CHECKPOINT, cost
from .projection import GROUPS, Projection

DT = torch.float64
PAIRS = list(combinations(range(6), 2))
SHARED_SD = 0.1
NOISE_FLOOR = 0.08**2


def logit(k: float, n: float) -> float:
    return math.log((k + 0.5) / (n - k + 0.5))


@dataclass
class Hyper:
    log_sigma: float = 0.0
    log_lh: float = math.log(2.0)
    log_lf: float = 0.0
    w_logits: tuple = (math.log(0.4), math.log(0.2), math.log(0.4))
    rho_logit: float = math.log((0.4 / 0.9) / (1 - 0.4 / 0.9))
    source: str = "prior"

    def tensors(self, grad: bool = False) -> dict:
        t = {k: torch.tensor(v, dtype=DT, requires_grad=grad) for k, v in asdict(self).items() if k != "source"}
        return t

    @staticmethod
    def from_tensors(t: dict, source: str) -> "Hyper":
        return Hyper(float(t["log_sigma"]), float(t["log_lh"]), float(t["log_lf"]), tuple(float(x) for x in t["w_logits"]),
                     float(t["rho_logit"]), source)

    def readable(self) -> dict:
        w = torch.softmax(torch.tensor(self.w_logits), 0).tolist()
        return {"sigma": math.exp(self.log_sigma), "hammingScale": math.exp(self.log_lh), "featureScale": math.exp(self.log_lf),
                "weights": {"hamming": w[0], "pairwise": w[1], "features": w[2]},
                "rho": 0.9 / (1 + math.exp(-self.rho_logit)), "source": self.source}


def load_hyper() -> Hyper:
    if CHECKPOINT.exists():
        d = json.loads(CHECKPOINT.read_text(encoding="utf-8"))
        if d.get("frozen") == "prior":
            return Hyper(source="prior (training did not improve validation)")
        h = d["hyper"]
        return Hyper(h["log_sigma"], h["log_lh"], h["log_lf"], tuple(h["w_logits"]), h["rho_logit"], d.get("version", "trained"))
    return Hyper()


@dataclass
class Options:
    pairwise: bool = True
    features: bool = True
    offset: bool = True  # mechanistic projection as offset and feature source
    shared_noise: bool = True


@dataclass
class Table:
    """The job's full feasible candidate table and its fixed first-round template."""

    masks: list[int]
    groups: list[str]
    n: dict[str, int]
    S: torch.Tensor
    P: torch.Tensor
    F: torch.Tensor
    z0: torch.Tensor  # (M, G) first-round projection logits
    k0: torch.Tensor  # (M, G) simulated successes, for noise of untested points
    cost: torch.Tensor

    @property
    def M(self) -> int:
        return len(self.masks)

    @property
    def G(self) -> int:
        return len(self.groups)

    def cell(self, mask: int, group: str) -> int:
        return self.masks.index(mask) * self.G + self.groups.index(group)


def build_table(masks: list[int], proj: Projection, offset: bool = True) -> Table:
    counts = {m: proj.group_counts(m) for m in masks}
    first = counts[masks[0]]
    groups = [g for g in GROUPS if first[g][1] > 0]
    n = {g: first[g][1] for g in groups}
    S = torch.tensor([[m >> i & 1 for i in range(6)] for m in masks], dtype=DT)
    P = torch.stack([S[:, i] * S[:, j] for i, j in PAIRS], 1)
    total = sum(n.values())
    rows = []
    for m in masks:
        r = proj.results[m]
        z = [logit(*counts[m][g]) if counts[m][g][1] else 0.0 for g in GROUPS]
        rows.append(z + [math.log1p(r["orphanMs"] / total), r["attempts"] / total, cost(m) / 10])
    F = torch.tensor(rows, dtype=DT)
    F = (F - F.mean(0)) / F.std(0, unbiased=False).clamp_min(0.1)
    z0 = torch.tensor([[logit(*counts[m][g]) for g in groups] for m in masks], dtype=DT)
    k0 = torch.tensor([[counts[m][g][0] for g in groups] for m in masks], dtype=DT)
    if not offset:
        z0 = torch.zeros_like(z0)
        F = torch.zeros_like(F)
    return Table(masks, groups, n, S, P, F, z0, k0, torch.tensor([cost(m) for m in masks], dtype=DT))


def mask_kernel(t: dict, A: tuple, B: tuple, opt: Options) -> torch.Tensor:
    (S1, P1, F1), (S2, P2, F2) = A, B
    w = torch.softmax(t["w_logits"], 0)
    lh = t["log_lh"].exp().clamp(0.15, 6)
    lf = t["log_lf"].exp().clamp(0.15, 6)
    d = torch.cdist(S1, S2, p=1)
    k = w[0] * torch.exp(-d / lh)
    if opt.pairwise:
        k = k + w[1] * (1 + P1 @ P2.T) / 16
    if opt.features:
        k = k + w[2] * torch.exp(-torch.cdist(F1, F2).square() / (2 * F1.shape[1] * lf**2))
    return k


def group_matrix(t: dict) -> torch.Tensor:
    rho = 0.9 * torch.sigmoid(t["rho_logit"])
    return (1 - rho) * torch.eye(3, dtype=DT) + rho


def latent_cov(t: dict, tab: Table, opt: Options) -> torch.Tensor:
    sig = t["log_sigma"].exp().clamp(0.15, 6)
    feats = (tab.S, tab.P, tab.F)
    km = mask_kernel(t, feats, feats, opt)
    gi = torch.tensor([GROUPS.index(g) for g in tab.groups])
    B = group_matrix(t)[gi][:, gi]
    return sig**2 * torch.kron(km, B)


@dataclass
class Obs:
    """Observations of residual logits. trial ids group the shared machine-state noise."""

    cells: list[int] = field(default_factory=list)
    y: list[float] = field(default_factory=list)
    var: list[float] = field(default_factory=list)
    trial: list[int] = field(default_factory=list)

    def add(self, cell: int, y: float, var: float, trial: int) -> None:
        self.cells.append(cell)
        self.y.append(y)
        self.var.append(max(NOISE_FLOOR, var))
        self.trial.append(trial)

    def __len__(self) -> int:
        return len(self.y)


def noise_matrix(var: list[float], trial: list[int], shared: bool) -> torch.Tensor:
    v = torch.tensor(var, dtype=DT)
    S = torch.diag(v)
    if shared and len(trial):
        tr = torch.tensor(trial)
        S = S + SHARED_SD**2 * (tr[:, None] == tr[None, :]).to(DT)
    return S


def robust_cholesky(A: torch.Tensor, log: list | None = None) -> torch.Tensor:
    A = 0.5 * (A + A.T)
    eye = torch.eye(A.shape[-1], dtype=A.dtype, device=A.device)
    for jitter in (1e-6, 1e-5, 1e-4, 1e-3):
        L, info = torch.linalg.cholesky_ex(A + jitter * eye)
        if int(info) == 0:
            if log is not None and jitter > 1e-6:
                log.append(jitter)
            return L
    raise ModelFailure("covariance not positive definite after jitter 1e-3")


class ModelFailure(RuntimeError):
    pass


@dataclass
class Posterior:
    tab: Table
    mu: torch.Tensor  # (L,)
    C: torch.Tensor  # (L, L)
    jitter: list
    fit_time: float
    hyper: Hyper
    opt: Options

    def draws(self, n: int = 256, seed: int = 7) -> torch.Tensor:
        """Common random numbers: scrambled Sobol, clipped, inverse normal."""
        return sobol_normal(n, self.mu.numel(), seed) @ robust_cholesky(self.C, self.jitter).T + self.mu


def sobol_normal(n: int, dim: int, seed: int) -> torch.Tensor:
    eng = torch.quasirandom.SobolEngine(dim, scramble=True, seed=seed)
    u = eng.draw(n, dtype=DT).clamp(1e-6, 1 - 1e-6)
    return torch.special.ndtri(u)


def condition(tab: Table, obs: Obs, hyper: Hyper, opt: Options) -> Posterior:
    t0 = time.perf_counter()
    t = hyper.tensors()
    K = latent_cov(t, tab, opt)
    jit: list = []
    if not len(obs):
        return Posterior(tab, torch.zeros(K.shape[0], dtype=DT), 0.5 * (K + K.T), jit, time.perf_counter() - t0, hyper, opt)
    idx = torch.tensor(obs.cells)
    Koo = K[idx][:, idx] + noise_matrix(obs.var, obs.trial, opt.shared_noise)
    L = robust_cholesky(Koo, jit)
    Ko = K[idx]  # (n, L)
    y = torch.tensor(obs.y, dtype=DT)[:, None]
    alpha = torch.cholesky_solve(y, L)
    mu = (Ko.T @ alpha)[:, 0]
    V = torch.linalg.solve_triangular(L, Ko, upper=False)
    C = K - V.T @ V
    return Posterior(tab, mu, 0.5 * (C + C.T), jit, time.perf_counter() - t0, hyper, opt)


def nll(t: dict, tab: Table, obs: Obs, opt: Options) -> torch.Tensor:
    """Marginal negative log likelihood per observation of one job."""
    K = latent_cov(t, tab, opt)
    idx = torch.tensor(obs.cells)
    Koo = K[idx][:, idx] + noise_matrix(obs.var, obs.trial, opt.shared_noise)
    L = robust_cholesky(Koo)
    y = torch.tensor(obs.y, dtype=DT)[:, None]
    a = torch.cholesky_solve(y, L)
    n = len(obs)
    return (0.5 * (y.T @ a)[0, 0] + L.diagonal().log().sum() + 0.5 * n * math.log(2 * math.pi)) / n
