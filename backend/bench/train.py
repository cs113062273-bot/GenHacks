"""Fit GP hyperparameters on development jobs; early-stop and accept on validation jobs.

Loss: per-job marginal NLL normalised by its observation count, averaged across
jobs, plus an L2 prior on log-parameters around the initial values. Adam,
lr 0.03, at most 150 steps, best validation checkpoint, patience 15. If the
tuned prior is worse on validation than the untuned one, the untuned prior is
frozen and recorded.

    python backend/bench/train.py
"""

from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone

import torch

from cache import ArmStore, ProjStore
from manifest import DATA, split
from reflow import posterior
from reflow.config import CHECKPOINT, cost
from reflow.jobs import add_residuals

L2 = 0.05


def job_data(w, masks, projs: ProjStore, store: ArmStore, rounds=None, offset=True):
    """Table and residual observations of one planned job (quality-ok pairs only)."""
    p1 = projs.get(w, 1)
    feas = [m for m in range(64) if cost(m) <= w.request["settings"]["budget"]]
    tab = posterior.build_table(feas, p1, offset)
    obs = posterior.Obs()
    meta = []
    for t, m in enumerate(masks, start=1):
        if rounds is not None and t not in rounds:
            continue
        pt = projs.get(w, t)
        b = store.arm(w, t, pt, "b", 0)
        c = store.arm(w, t, pt, "c", m)
        ok = b.quality["ok"] and c.quality["ok"]
        meta.append({"round": t, "mask": m, "ok": ok})
        if ok:
            add_residuals(obs, tab, pt, t, [(0, b), (m, c)], offset)
    return tab, obs, meta


def load(split_name: str, projs, store):
    design = json.loads((DATA / "devval.json").read_text())
    out = []
    for w in split(split_name):
        if w.id in design:
            tab, obs, meta = job_data(w, design[w.id]["masks"], projs, store)
            if len(obs):
                out.append((w, tab, obs))
    return out


def loss(t: dict, jobs, opt) -> torch.Tensor:
    return torch.stack([posterior.nll(t, tab, obs, opt) for _, tab, obs in jobs]).mean()


def penalty(t: dict, t0: dict) -> torch.Tensor:
    return L2 * sum(((t[k] - t0[k]) ** 2).sum() for k in t)


def fit(dev, val, opt=posterior.Options(), steps=150, patience=15):
    h0 = posterior.Hyper()
    t0 = h0.tensors()
    t = h0.tensors(grad=True)
    adam = torch.optim.Adam(list(t.values()), lr=0.03)
    with torch.no_grad():
        init_val = float(loss(t0, val, opt))
        init_dev = float(loss(t0, dev, opt))
    best = (init_val, {k: v.detach().clone() for k, v in t.items()}, 0)
    hist, wait = [], 0
    for step in range(1, steps + 1):
        adam.zero_grad()
        lo = loss(t, dev, opt) + penalty(t, t0)
        lo.backward()
        adam.step()
        with torch.no_grad():
            for k in ("log_sigma", "log_lh", "log_lf"):
                t[k].clamp_(math.log(0.15), math.log(6))
            v = float(loss(t, val, opt))
        hist.append({"step": step, "dev": float(lo), "val": v})
        if v < best[0] - 1e-6:
            best, wait = (v, {k: x.detach().clone() for k, x in t.items()}, step), 0
        else:
            wait += 1
            if wait >= patience:
                break
    return {"initVal": init_val, "initDev": init_dev, "bestVal": best[0], "bestStep": best[2], "params": best[1], "history": hist}


def main():
    torch.set_num_threads(6)
    projs, store = ProjStore(), ArmStore(allow_measure=False)
    t_start = time.time()
    dev, val = load("dev", projs, store), load("val", projs, store)
    r = fit(dev, val)
    h = posterior.Hyper.from_tensors(r["params"], "trained")
    frozen = r["bestVal"] >= r["initVal"]
    out = {
        "version": "trained-" + datetime.now(timezone.utc).strftime("%Y%m%d"),
        "frozen": "prior" if frozen else None,
        "hyper": {k: v for k, v in h.__dict__.items() if k != "source"},
        "readable": h.readable(),
        "dev": {"jobs": len(dev), "observations": sum(len(o) for _, _, o in dev), "ids": [w.id for w, _, _ in dev]},
        "val": {"jobs": len(val), "observations": sum(len(o) for _, _, o in val), "ids": [w.id for w, _, _ in val],
                "nllUntuned": r["initVal"], "nllTuned": r["bestVal"]},
        "bestStep": r["bestStep"], "history": r["history"], "l2": L2, "seconds": time.time() - t_start,
        "fittedAt": datetime.now(timezone.utc).isoformat(),
    }
    CHECKPOINT.write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in ("version", "frozen", "readable", "dev", "val", "bestStep")}, indent=1))


if __name__ == "__main__":
    main()
