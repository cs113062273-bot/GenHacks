"""Failure-boundary search on the Online Boutique model (same method as src/boundary.ts).

Points live on the 1/64 grid of the stress box, the resolution of the factors.
Bisection gets close; a unit descent then lowers single factors one step at a time
until no step keeps the failure, so the counterexample is one-minimal on the grid
without assuming the pass share is monotone. Every evaluation counts.
"""
from __future__ import annotations

import math

import numpy as np

from spec import FACTORS, UNIT, Action, mask_cost

N = len(FACTORS)
G = round(1 / UNIT)


class OutOfBudget(Exception):
    pass


def snap(x) -> tuple[int, ...]:
    return tuple(int(round(v * G)) for v in x)


class Oracle:
    def __init__(self, model, acts: list[Action], limit: float = math.inf):
        self.model, self.acts, self.limit = model, acts, limit
        self.memo: dict = {}
        self.evals = 0

    def share(self, mask: int, x) -> float:
        key = (mask, snap(x))
        if key in self.memo:
            return self.memo[key]
        if self.evals >= self.limit:
            raise OutOfBudget
        self.evals += 1
        v = self.model.share(self.acts, mask, [k / G for k in key[1]])
        self.memo[key] = v
        return v


def bisect(fails, lo: float = 0.0, hi: float = 1.0) -> float:
    while hi - lo > UNIT + 1e-12:
        mid = round((lo + hi) / 2 * G) / G
        if mid in (lo, hi):
            break
        if fails(mid):
            hi = mid
        else:
            lo = mid
    return hi


def boundary(o: Oracle, mask: int, qm: float = 0.5, qb: float = 0.1) -> dict:
    out = {"mask": mask, "base": None, "margin": None, "axes": [None] * N, "counterexample": None,
           "minimal": False, "evals": 0}
    at = lambda x: o.share(mask, x)
    diag = lambda t: [t] * N
    axis = lambda i, t: [t if j == i else 0.0 for j in range(N)]
    start = o.evals
    try:
        out["base"] = at([0.0] * N)
        x = None
        if out["base"] < qb:
            x = [0.0] * N
        elif at(diag(1)) < qb:
            x = diag(bisect(lambda t: at(diag(t)) < qb))
        if x is not None:
            out["counterexample"] = {"x": x, "share": at(x)}
            solo = [at(axis(i, x[i])) if x[i] else 1 for i in range(N)]
            order = sorted(range(N), key=lambda i: (-solo[i], i))
            for i in order:
                if not x[i]:
                    continue
                y = list(x)
                y[i] = 0.0
                if at(y) < qb:
                    x = y
                else:
                    def f(t, i=i, y=y):
                        y[i] = t
                        return at(y) < qb
                    t = bisect(f, 0.0, x[i])
                    y[i] = t
                    if at(y) < qb:
                        x = list(y)
                out["counterexample"] = {"x": x, "share": at(x)}
            moved = True
            while moved:
                moved = False
                for i in order:
                    if x[i] <= 0:
                        continue
                    y = list(x)
                    y[i] = max(0.0, round((x[i] - UNIT) * G) / G)
                    if at(y) < qb:
                        x, moved = y, True
                        out["counterexample"] = {"x": x, "share": at(x)}
            out["minimal"] = True
        if out["base"] < qm:
            out["margin"] = 0.0
        elif at(diag(1)) < qm:
            out["margin"] = bisect(lambda t: at(diag(t)) < qm)
        for i in range(N):
            if out["base"] < qm:
                out["axes"][i] = 0.0
            elif at(axis(i, 1)) < qm:
                out["axes"][i] = bisect(lambda t, i=i: at(axis(i, t)) < qm)
    except OutOfBudget:
        pass
    out["evals"] = o.evals - start
    return out


def margin(o: Oracle, mask: int, q: float = 0.5):
    base = o.share(mask, [0.0] * N)
    if base < q:
        return base, 0.0
    if o.share(mask, [1.0] * N) >= q:
        return base, None
    return base, bisect(lambda t: o.share(mask, [t] * N) < q)


def reach(base: float, m) -> float:
    return 1 + base if m is None else m


def sobol(n: int) -> list[list[float]]:
    dirs, poly = [[], [1], [1, 3], [1, 3, 1], [1, 1, 1]], [0, 0, 1, 1, 2]
    V = []
    for d, mm in enumerate(dirs):
        v = [0] * 32
        if d == 0:
            v = [1 << (31 - k) for k in range(32)]
        else:
            s = len(mm)
            for k in range(s):
                v[k] = mm[k] << (31 - k)
            for k in range(s, 32):
                w = v[k - s] ^ (v[k - s] >> s)
                for j in range(1, s):
                    if (poly[d] >> (s - 1 - j)) & 1:
                        w ^= v[k - j]
                v[k] = w
        V.append(v)
    cur = [0] * N
    out = []
    for i in range(1, n + 1):
        c = 0
        while ((i - 1) >> c) & 1:
            c += 1
        for d in range(N):
            cur[d] ^= V[d][c]
        out.append([u / 2 ** 32 for u in cur])
    return out


def uniform(n: int, seed: int) -> list[list[float]]:
    return np.random.default_rng(seed).random((n, N)).tolist()


def sample(o: Oracle, mask: int, points, q: float = 0.1):
    best = None
    try:
        for x in points:
            x = [k / G for k in snap(x)]
            s = o.share(mask, x)
            if s < q and (best is None or max(x) < max(best["x"])):
                best = {"x": x, "share": s}
    except OutOfBudget:
        pass
    return best


def plan(o: Oracle, masks, q: float = 0.9, at=None) -> int | None:
    """Cheapest plan with share >= q at the incident (and at `at` if given); at equal cost the
    higher share, then the lower mask."""
    rows = sorted(masks, key=lambda m: (mask_cost(o.acts, m), m))
    best = None
    for m in rows:
        if best is not None and mask_cost(o.acts, m) > mask_cost(o.acts, best[1]):
            break
        s = o.share(m, [0.0] * N)
        if s >= q and at is not None:
            s = min(s, o.share(m, at))
        if s >= q and (best is None or s > best[0]):
            best = (s, m)
    return None if best is None else best[1]
