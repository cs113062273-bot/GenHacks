"""Development study for the v2 risk model: does the planning ensemble predict real per-seed passes better?

Uses only the v1 splits (dev, val, test, oracle), which are development data for v2; the v2 blind
split is never read here. For each job the GP is conditioned on the quality-ok pairs of rounds 1-2,
then every quality-ok candidate arm measured on a later round (3-8, label 11, oracle 21-23) is a
target: did the plan reach W >= tau on that draw? Predictions:

  v1        pass probability on the fixed first-round template z0 (the v1 planner)
  ens_sim   share of planning seeds whose simulated W passes (no measured data)
  v2(s)     ensemble with the conditioned GP and round discrepancy sigma_e = s

    python backend/bench/calib_v2.py
"""

from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reflow import aggregate, design, ensemble as E, posterior  # noqa: E402
from reflow.config import cost  # noqa: E402
from reflow.jobs import add_residuals  # noqa: E402

import ensemble as ens_store  # noqa: E402
from cache import ArmStore, ProjStore  # noqa: E402
from manifest import DATA, split  # noqa: E402

SIGMAS = (0.0, 0.25, 0.5, 0.75, 1.0, 1.5)
OUT = DATA.parent / "bench2" / "calib-v2.json"


def rounds_of(w) -> list[int]:
    d = DATA / "arms" / w.id
    return sorted(int(p.name[1:]) for p in d.glob("r*") if p.is_dir())


def arm_or_none(store, w, t, proj, role, m):
    try:
        a = store.arm(w, t, proj, role, m)
    except (LookupError, aggregate.InvalidArm):
        return None
    return a


def job_rows(w, projs, store, hyper, goal) -> list[dict]:
    p1 = projs.get(w, 1)
    feas = [m for m in range(64) if cost(m) <= w.request["settings"]["budget"]]
    tab = posterior.build_table(feas, p1)
    obs = posterior.Obs()
    rows = []
    rs = rounds_of(w)
    for t in [r for r in rs if r <= 2]:
        pt = projs.get(w, t)
        b = arm_or_none(store, w, t, pt, "b", 0)
        if b is None or not b.quality["ok"]:
            continue
        pairs = [(0, b)]
        for d in sorted((DATA / "arms" / w.id / f"r{t}").glob("c*")):
            m = int(d.name[1:])
            c = arm_or_none(store, w, t, pt, "c", m)
            if m in feas and c is not None and c.quality["ok"]:
                pairs.append((m, c))
        add_residuals(obs, tab, pt, t, pairs)
    post = posterior.condition(tab, obs, hyper, posterior.Options())
    v1 = {r["mask"]: r["pPass"] for r in design.summarize(post, goal)["rows"]}
    counts = ens_store.get(w)
    ens = E.from_counts(tab, counts, list(E.PLAN_ROUNDS[:len(counts)]))
    # simulator-only share of passing seeds
    W_sim = aggregate_sim(counts, tab, goal)
    v2 = {s: {r["mask"]: r["pPass"] for r in E.summarize(post, ens, goal, s)["rows"]} for s in SIGMAS}
    for t in [r for r in rs if r >= 3]:
        pt = projs.get(w, t)
        b = arm_or_none(store, w, t, pt, "b", 0)
        for d in sorted((DATA / "arms" / w.id / f"r{t}").glob("c*")):
            m = int(d.name[1:])
            if m not in feas:
                continue
            c = arm_or_none(store, w, t, pt, "c", m)
            if c is None or not c.quality["ok"]:
                continue
            y = aggregate.worst(c.groups) + 1e-9 >= goal.tau
            rows.append({"job": w.id, "split": w.split, "round": t, "mask": m, "y": bool(y), "v1": v1[m], "ens_sim": W_sim[m],
                         **{f"v2_{s}": v2[s][m] for s in SIGMAS}})
    return rows


def aggregate_sim(counts: np.ndarray, tab, goal) -> dict[int, float]:
    out = {}
    for m in tab.masks:
        c = counts[:, m]  # (K, 3, 2)
        tot_k, tot_n = c[:, :, 0].sum(1), c[:, :, 1].sum(1)
        rates = [tot_k / np.maximum(tot_n, 1)]
        for j in (1, 2):
            n = c[:, j, 1]
            rates.append(np.where(n > 0, c[:, j, 0] / np.maximum(n, 1), 1.0))
        W = np.min(np.stack(rates), 0)
        out[m] = float((W + 1e-9 >= goal.tau).mean())
    return out


def scores(rows: list[dict], key: str) -> dict:
    y = np.array([r["y"] for r in rows], float)
    p = np.clip(np.array([r[key] for r in rows], float), 1e-3, 1 - 1e-3)
    brier = float(np.mean((p - y) ** 2))
    ll = float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))
    # false confidence: predicted >= 0.9 but the draw failed
    hi = p >= 0.9
    return {"n": len(rows), "brier": round(brier, 4), "logloss": round(ll, 4), "highConf": int(hi.sum()),
            "highConfFail": int((hi & (y == 0)).sum())}


def main():
    torch.set_num_threads(6)
    projs, store = ProjStore(), ArmStore(allow_measure=False)
    hyper = posterior.load_hyper()
    allrows = []
    for name in ("dev", "val", "oracle", "test"):
        for w in split(name):
            goal = design.Goal(w.request["settings"]["target"] / 100)
            allrows += job_rows(w, projs, store, hyper, goal)
        print(name, sum(r["split"] == name for r in allrows), flush=True)
    keys = ["v1", "ens_sim"] + [f"v2_{s}" for s in SIGMAS]
    table = {}
    for name in ("dev", "val", "oracle", "test", "all"):
        rr = [r for r in allrows if name == "all" or r["split"] == name]
        # each job weighs equally in 'jobs' sense is not needed for this diagnostic; arms are reported as counts
        table[name] = {k: scores(rr, k) for k in keys}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"table": table, "rows": allrows}, indent=1))
    for name, t in table.items():
        print(name, t["v1"]["n"])
        for k in keys:
            print(f"   {k:8s} brier {t[k]['brier']:.4f} logloss {t[k]['logloss']:.4f} highConf {t[k]['highConf']:4d} fail {t[k]['highConfFail']}")


if __name__ == "__main__":
    main()
