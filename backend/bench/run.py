"""Run policies on a split with a shared reveal-only arm store, then measure frozen label pairs.

    python backend/bench/run.py test --policies main          # Reflow + all baselines
    python backend/bench/run.py test --policies ablations
    python backend/bench/run.py ext --policies reflow,greedy,sim_rank,unchanged
    python backend/bench/run.py test --trials 3 --policies reflow,greedy
    python backend/bench/run.py test --budget 3 --policies reflow,greedy

Results: data/bench/results/T{T}-b{budget}-t{target}/{policy}/{workload}.json; resumable.
The request mask is the simulator's top plan for the run's budget and target, as the lab sends it.
"""

from __future__ import annotations

import argparse
import copy
import json
import time
import traceback

import torch

import policies as P
from cache import ArmStore, ProjStore, order_of
from manifest import DATA, lane, split
from reflow import posterior
from reflow.config import cost


def surrogate_model():
    import surrogates
    from train import job_data

    res = json.loads((DATA / "surrogates.json").read_text())
    name = min((m for m in res["methods"] if m in ("rf", "bayes_ridge2", "tabicl_v2")),
               key=lambda m: (res["methods"][m]["residualMAE"], -res["methods"][m]["pairOrder"]))
    projs, store = ProjStore(), ArmStore(allow_measure=False)
    design = json.loads((DATA / "devval.json").read_text())
    dev = []
    for w in split("dev") + split("val"):
        tab, obs, _ = job_data(w, design[w.id]["masks"], projs, store)
        if len(obs):
            dev.append((w, tab, obs))
    return surrogates.make_models(dev, name == "tabicl_v2")[name]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("split")
    ap.add_argument("--policies", default="main")
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--budget", type=int, default=None)
    ap.add_argument("--target", type=int, default=None)
    ap.add_argument("--only", default="")
    ap.add_argument("--no-labels", action="store_true")
    a = ap.parse_args()
    torch.set_num_threads(6)
    names = {"main": ["reflow", *P.BASELINES], "ablations": [k for k in P.ABLATIONS if k != "reflow"]}
    pols = [p for x in a.policies.split(",") for p in names.get(x, [x])]
    hyper = posterior.load_hyper()
    projs, store = ProjStore(), ArmStore()
    sur = surrogate_model() if "surrogate" in pols else None
    ws = lane(split(a.split))
    if a.only:
        ws = [w for w in ws if w.id in a.only.split(",")]
    t_start, arms0 = time.time(), 0
    for k, w in enumerate(ws):
        req = copy.deepcopy(w.request)
        req["trials"] = a.trials
        if a.budget is not None:
            req["settings"]["budget"] = a.budget
        if a.target is not None:
            req["settings"]["target"] = a.target
        tag = f"T{a.trials}-b{req['settings']['budget']}-t{req['settings']['target']}"
        req["mask"] = P.rank(projs.get(w, 1).results, req["settings"]["budget"], req["settings"]["target"])[0]
        out_dir = DATA / "results" / tag
        locked = set()
        for name in pols:
            f = out_dir / name / f"{w.id}.json"
            if f.exists():
                prev = json.loads(f.read_text())
                if "locked" in prev:
                    locked.add(prev["locked"])
                continue
            ctx = P.Ctx(w, req, store, projs)
            t0 = time.time()
            try:
                res = P.run(name, ctx, hyper, sur)
            except Exception as e:
                traceback.print_exc()
                res = {"policy": name, "workload": w.id, "error": f"{type(e).__name__}: {e}"}
            res["seconds"] = time.time() - t0
            res["request"] = req
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(res))
            if "locked" in res:
                locked.add(res["locked"])
        if not a.no_labels:
            # Frozen label pairs: measured only after every policy has locked; never read by a planner.
            for m in sorted(locked):
                store.pair(w, P.LABEL_ROUND, m, order_of(w, P.LABEL_ROUND), projs.get(w, P.LABEL_ROUND))
        el = time.time() - t_start
        rate = el / max(1, k + 1)
        print(f"[{k + 1}/{len(ws)}] {w.id} · locked {sorted(locked)} · {store.measured} arms measured this run · "
              f"{el / 60:.1f} min elapsed · ~{rate * (len(ws) - k - 1) / 60:.0f} min left", flush=True)


if __name__ == "__main__":
    main()
