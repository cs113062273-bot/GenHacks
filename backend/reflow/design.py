"""Utility, posterior summaries, one-step knowledge gradient, plan lock and verdict.

All selection randomness comes from fixed seeds here, independent of the
runner's exogenous draws.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import torch

from . import aggregate
from .config import cost, plan_name
from .posterior import DT, NOISE_FLOOR, SHARED_SD, Posterior, Table, robust_cholesky, sobol_normal

KG_SEED = 20261212


@dataclass
class Goal:
    tau: float
    groups: bool = True  # False: ablation that ignores surge cohorts


def utility(X: torch.Tensor, tab: Table, z: torch.Tensor, goal: Goal):
    """X (..., L) latent residual draws -> U, W, q_all each (..., M)."""
    q = torch.sigmoid(z.reshape(-1) + X).reshape(*X.shape[:-1], tab.M, tab.G)
    w = torch.tensor([tab.n[g] for g in tab.groups], dtype=DT, device=X.device)
    qall = (q * w).sum(-1) / w.sum()
    rates = [qall] + [q[..., tab.groups.index(g)] for g in ("wave1", "wave2") if g in tab.groups]
    W = torch.stack(rates, -1).amin(-1) if goal.groups else qall
    sat = (W + 1e-9 >= goal.tau).to(DT)
    U = 2 * sat + W + 0.2 * qall - 0.015 * tab.cost - 2 * torch.relu(goal.tau - W)
    return U, W, qall


def summarize(post: Posterior, goal: Goal, n: int = 256) -> dict:
    """Posterior summaries of every candidate on 256 common Sobol draws."""
    X = post.draws(n)
    U, W, qall = utility(X, post.tab, post.tab.z0, goal)
    best = U.max(-1).values
    rows = []
    zero = post.tab.masks.index(0) if 0 in post.tab.masks else None
    for i, m in enumerate(post.tab.masks):
        gain = qall[:, i] - (qall[:, zero] if zero is not None else 0)
        rows.append({
            "mask": m, "plan": plan_name(m), "cost": cost(m),
            "utility": float(U[:, i].mean()), "pPass": float((W[:, i] + 1e-9 >= goal.tau).to(DT).mean()),
            "worst": float(W[:, i].mean()), "qAll": float(qall[:, i].mean()),
            "gain": float(gain.mean()), "gainLo": float(gain.quantile(0.05)), "gainHi": float(gain.quantile(0.95)),
            "regretMean": float((best - U[:, i]).mean()), "regretP90": float((best - U[:, i]).quantile(0.9)),
        })
    return {"rows": rows, "value": float(U.mean(0).max())}


def order_key(row: dict, score: str):
    return (-row[score], -row["pPass"], row["cost"], row["mask"])


def lock(summary: dict) -> dict:
    return min(summary["rows"], key=lambda r: order_key(r, "utility"))


def predicted_gain(post: Posterior, z_round: torch.Tensor, mask: int, goal: Goal, n: int = 256) -> float:
    """Pre-measurement posterior mean of q_all(m) - q_all(0) using that round's projection as offset."""
    if mask == 0:
        return 0.0
    X = post.draws(n)
    _, _, qall = utility(X, post.tab, z_round, goal)
    i, j = post.tab.masks.index(mask), post.tab.masks.index(0)
    return float(max(-1.0, min(1.0, (qall[:, i] - qall[:, j]).mean())))


def new_noise(tab: Table, mask: int) -> list[float]:
    """Noise of a future observation: binomial logit variance at the simulated count."""
    i = tab.masks.index(mask)
    out = []
    for gi, g in enumerate(tab.groups):
        k, n = float(tab.k0[i, gi]), tab.n[g]
        out.append(max(NOISE_FLOOR, 1 / (k + 0.5) + 1 / (n - k + 0.5)))
    return out


def knowledge_gradient(post: Posterior, goal: Goal, actions: list[int], nf: int = 64, ni: int = 64, batch: int = 8,
                       shared: bool = True, device: str = "cpu") -> dict:
    """Finite one-step KG with common fantasies and inner samples.

    KG(a) = mean_f[max_m E[U(m)|f] - E[U(m_cur)|f]], non-negative by construction.
    X_cond = X + C H^T S^-1 (y' - H X - noise) reuses one batch of X and noise.
    """
    t0 = time.perf_counter()
    tab = post.tab
    dev = torch.device(device)
    mu, C = post.mu.to(dev), post.C.to(dev)
    Lc = robust_cholesky(C.cpu(), post.jitter).to(dev)
    L = mu.numel()
    G = tab.G
    gen = torch.Generator().manual_seed(KG_SEED)
    X = (torch.randn(ni, L, generator=gen, dtype=DT).to(dev) @ Lc.T) + mu
    eta = torch.randn(ni, 2 * G, generator=gen, dtype=DT).to(dev)
    eps_all = torch.randn(256, 2 * G, generator=gen, dtype=DT).to(dev)
    z = tab.z0.to(dev)
    tab_dev = _on(tab, dev)
    U0, _, _ = utility(X, tab_dev, z, goal)
    cur = int(U0.mean(0).argmax())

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
                A = torch.cholesky_solve(C[:, Hi].T, Ls).T  # C H^T S^-1  (L, h)
                Hs.append(Hi)
                As.append(A)
                Ys.append(mu[Hi] + eps @ Ls.T)  # (nf, h)
                Ns.append(eta @ torch.linalg.cholesky(Sn).T)  # (ni, h)
            A = torch.stack(As)  # (b, L, h)
            HX = torch.stack([X[:, h] for h in Hs])  # (b, ni, h)
            base = X[None] - (HX + torch.stack(Ns)) @ A.transpose(1, 2)  # (b, ni, L)
            shift = torch.stack(Ys) @ A.transpose(1, 2)  # (b, nf, L)
            Xc = base[:, None] + shift[:, :, None]  # (b, nf, ni, L)
            U, _, _ = utility(Xc, tab_dev, z, goal)
            E = U.mean(2)  # (b, nf, M)
            out += (E.max(-1).values - E[..., cur]).mean(1).tolist()
        return out

    kg = dict(zip(actions, run(actions, nf)))
    ranked = sorted(actions, key=lambda a: -kg[a])
    refined = False
    if len(ranked) > 1 and kg[ranked[0]] - kg[ranked[1]] <= max(1e-3, 0.05 * abs(kg[ranked[0]])):
        top = ranked[:2]
        kg.update(dict(zip(top, run(top, 256))))
        refined = True
    return {"kg": kg, "current": tab.masks[cur], "refinedTop2": refined, "seconds": time.perf_counter() - t0,
            "fantasies": nf, "inner": ni, "device": device}


def _on(tab: Table, dev) -> Table:
    if dev.type == "cpu":
        return tab
    return Table(tab.masks, tab.groups, tab.n, tab.S.to(dev), tab.P.to(dev), tab.F.to(dev), tab.z0.to(dev), tab.k0.to(dev),
                 tab.cost.to(dev))


def choose(kg: dict, summary: dict) -> int:
    rows = {r["mask"]: r for r in summary["rows"]}
    return min(kg["kg"], key=lambda a: (-round(kg["kg"][a], 9), -rows[a]["pPass"], rows[a]["cost"], a))


# ---------------------------------------------------------------- verdict

def pct(x: float) -> str:
    v = 100 * x
    for digits in range(1, 5):
        label = f"{v:.{digits}f}"
        if float(label) <= v + 1e-9 or not float(label).is_integer():
            return label + "%"
    return f"<{round(v)}%"


def _pooled_worst(pairs: list[dict]) -> float:
    agg = {g: [0, 0] for g in aggregate.GROUPS}
    for c in pairs:
        for g, (k, nn) in c["cand"].groups.items():
            agg[g][0] += k
            agg[g][1] += nn
    return aggregate.worst({g: tuple(v) for g, v in agg.items()})


def verdict(mask: int, confirms: list[dict], tau: float, target: int, planned: int | None = None,
            tests: list[dict] | None = None) -> tuple[str, str, dict]:
    """Verdict of the locked plan from its confirmation pairs.

    confirms: every measured confirmation pair of `mask`, as dicts with base, cand (aggregate.Arm) and ok (quality).
    planned: confirmation pairs the request reserved; pairs lost to invalid arms count as missing.
    tests: quality-checked exploration pairs of the same plan ({"cand": Arm, "ok": bool}); a valid one below target
    means the measured evidence disagrees, so the plan cannot be supported.

    Evidence checks come first, the target second: missing or poor-quality confirmations and disagreeing
    confirmations give inconclusive whatever the pooled rate, so a failed measurement can never read as missed.
    """
    planned = len(confirms) if planned is None else planned
    valid = [c for c in confirms if c["ok"]]
    n = len(valid)
    pairs_txt = "single replay" if n == 1 else f"{n} independent confirmation pairs"
    stats: dict = {"pairs": n, "planned": planned, "measured": len(confirms)}
    if not n:
        why = "no confirmation pair met measurement quality" if confirms else "no confirmation pair was measured"
        return "inconclusive", (f"Against the {target}% target {why} ({len(confirms)} of {planned} measured), "
                                f"so the plan is not endorsed on this controlled testbed."), stats | {"reasons": [why]}
    W = _pooled_worst(valid)
    stats["worst"] = W
    if n < planned:
        lost = planned - n
        why = f"{lost} of {planned} confirmation pairs {'was' if lost == 1 else 'were'} missing or failed measurement quality"
        return "inconclusive", (f"Against the {target}% target the {pairs_txt} that met measurement quality reached {pct(W)} in the "
                                f"worst cohort but {why}, so evidence is insufficient on this controlled testbed."), stats | {"reasons": [why]}
    gains = [c["cand"].counts["onTime"] - c["base"].counts["onTime"] for c in valid]
    if mask and n > 1 and (min(gains) < 0 < max(gains)):
        why = "confirmations disagreed in direction"
        return "inconclusive", (f"Against the {target}% target the {pairs_txt} reached {pct(W)} in the worst cohort but {why}, "
                                f"so evidence is insufficient on this controlled testbed."), stats | {"reasons": [why]}
    if W + 1e-9 < tau:
        return "missed", (f"Against the {target}% target the {pairs_txt} reached only {pct(W)} in the worst cohort, "
                          f"so {plan_name(mask).lower()} misses on this controlled testbed."), stats
    reasons = []
    per = [aggregate.worst(c["cand"].groups) for c in valid]
    if any(w + 1e-9 < tau for w in per):
        reasons.append("not every confirmation passed")
    failed_tests = [aggregate.worst(x["cand"].groups) for x in (tests or []) if x["ok"] and aggregate.worst(x["cand"].groups) + 1e-9 < tau]
    stats["testsBelowTarget"] = len(failed_tests)
    if failed_tests:
        reasons.append(f"an exploration pair of the same plan reached only {pct(min(failed_tests))}")
    if mask == 0 and any(aggregate.worst(c["base"].groups) + 1e-9 < tau for c in valid):
        reasons.append("the incident arm fell short")
    if any(0 < nn < 30 for c in valid for (_, nn) in c["cand"].groups.values()):
        reasons.append("a cohort had fewer than 30 orders")
    blocks = min(aggregate.block_sums(c["base"].sched_ms, [c["base"].success])[0].astype(bool).sum() for c in valid)
    if blocks < 8:
        reasons.append("fewer than 8 active one-second blocks")
    boot = aggregate.confirm_bootstrap([(c["base"], c["cand"]) for c in valid])
    stats.update(boot)
    if boot["wLower95"] + 1e-9 < tau:
        reasons.append(f"the worst-rate lower bound was {pct(boot['wLower95'])}")
    if mask and boot["gainLower95"] <= 0:
        reasons.append("the gain lower bound did not exclude zero")
    if reasons:
        return "inconclusive", (f"Against the {target}% target the {pairs_txt} reached {pct(W)} in the worst cohort but "
                                f"{reasons[0]}, so evidence is insufficient on this controlled testbed."), stats | {"reasons": reasons}
    if mask == 0:
        return "supported", (f"Against the {target}% target the {pairs_txt} kept both arms above target with a worst cohort of {pct(W)} "
                             f"(lower bound {pct(boot['wLower95'])}), so keep the current configuration on this controlled testbed."), stats
    lo = boot["gainLower95"]
    return "supported", (f"Against the {target}% target the {pairs_txt} reached a worst cohort of {pct(W)} (one-sided 95% bound "
                         f"{pct(boot['wLower95'])}) with gain above {100 * lo:+.1f} pp, on this controlled testbed only."), stats
