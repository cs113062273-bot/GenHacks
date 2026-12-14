"""Small empirical oracle: every plan within budget 3 measured on three independent rounds (21-23).

Gives an empirical upper bound and the regret of each policy's locked plan. The
oracle table is read only by the evaluator. Use --budget 5 for the full mode.

    python backend/bench/oracle.py [--budget 3] [--reps 3]
"""

from __future__ import annotations

import argparse
import json
import os

import numpy as np

from cache import ArmStore, ProjStore, order_of
from manifest import DATA, lane, split
from reflow import aggregate
from reflow.config import cost

ROUNDS = (21, 22, 23, 24, 25)


def U(W: float, q: float, c: int, tau: float) -> float:
    return 2 * (W + 1e-9 >= tau) + W + 0.2 * q - 0.015 * c - 2 * max(0.0, tau - W)


def table(w, budget: int, reps: int, store: ArmStore, projs: ProjStore, tau: float = 0.95) -> dict:
    feas = [m for m in range(64) if cost(m) <= budget]
    rows = {m: [] for m in feas}
    for t in ROUNDS[:reps]:
        p = projs.get(w, t)
        for m in feas:
            arm = store.pair(w, t, m, order_of(w, t), p).cand
            k = arm.counts["onTime"] / arm.counts["offered"]
            Wv = aggregate.worst(arm.groups)
            rows[m].append({"W": Wv, "q": k, "U": U(Wv, k, cost(m), tau), "ok": arm.quality["ok"]})
    out = {}
    rng = np.random.default_rng(0)
    Um = np.array([[r["U"] for r in rows[m]] for m in feas])  # (M, reps)
    wins = np.zeros(len(feas))
    for _ in range(2000):
        pick = rng.integers(0, reps, size=reps)
        wins[np.argmax(Um[:, pick].mean(1) - 1e-6 * np.array([cost(m) for m in feas]))] += 1
    for i, m in enumerate(feas):
        out[m] = {"meanU": float(Um[i].mean()), "meanW": float(np.mean([r["W"] for r in rows[m]])),
                  "passRate": float(np.mean([r["W"] + 1e-9 >= tau for r in rows[m]])), "pBest": wins[i] / 2000, "reps": rows[m]}
    best = max(feas, key=lambda m: (out[m]["meanU"], -cost(m)))
    return {"workload": w.id, "budget": budget, "best": best, "plans": out}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--budget", type=int, default=3)
    ap.add_argument("--reps", type=int, default=3)
    a = ap.parse_args()
    store, projs = ArmStore(), ProjStore()
    res = []
    suffix = f".lane{os.environ['REFLOW_LANES'][0]}" if os.environ.get("REFLOW_LANES") else ""
    for w in lane(split("oracle")):
        r = table(w, a.budget, a.reps, store, projs)
        res.append(r)
        b = r["plans"][r["best"]]
        print(f"{w.id} best {r['best']} meanU {b['meanU']:.3f} W {b['meanW']:.3f} pBest {b['pBest']:.2f}", flush=True)
        (DATA / f"oracle-b{a.budget}{suffix}.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
