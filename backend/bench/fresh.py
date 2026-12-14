"""End-to-end fresh runs: Reflow and the strongest baseline on the 'fresh' split, nothing shared.

Every policy gets its own empty arm store, so each of its pairs (and its frozen label pair) is a new real
measurement; no observation is reused between policies or with the cached benchmark.

    python backend/bench/fresh.py --baseline sim_rank

Results: data/bench/fresh/{policy}/{workload}.json and arms under data/bench/fresh/{policy}/arms/.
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", default="auto", help="policy name, or auto = best baseline on the frozen test analysis")
    ap.add_argument("--trials", type=int, default=5)
    a = ap.parse_args()
    torch.set_num_threads(6)
    if a.baseline == "auto":
        table = json.loads((DATA / "analysis-test-T5-b5-t95.json").read_text())["table"]
        a.baseline = max((k for k in table if k in P.BASELINES and table[k]),
                         key=lambda k: (table[k]["passRate"], -table[k]["meanCost"], -table[k]["regressedPer1000"]))
        print("strongest baseline on test:", a.baseline, flush=True)
    hyper = posterior.load_hyper()
    sur = None
    if a.baseline == "surrogate":
        from run import surrogate_model
        sur = surrogate_model()
    projs = ProjStore()
    root = DATA / "fresh"
    ws = lane(split("fresh"))
    t0 = time.time()
    for k, w in enumerate(ws):
        req = copy.deepcopy(w.request)
        req["trials"] = a.trials
        req["mask"] = P.rank(projs.get(w, 1).results, req["settings"]["budget"], req["settings"]["target"])[0]
        for name in ("reflow", a.baseline):
            f = root / name / f"{w.id}.json"
            if f.exists():
                continue
            store = ArmStore(root / name / "arms")
            ctx = P.Ctx(w, req, store, projs)
            s = time.time()
            try:
                res = P.run(name, ctx, hyper, sur)
                # Label pair from the same policy-private store, measured after the lock.
                lab = store.pair(w, P.LABEL_ROUND, res["locked"], order_of(w, P.LABEL_ROUND), projs.get(w, P.LABEL_ROUND))
                res["label"] = {"base": lab.base.counts, "cand": lab.cand.counts, "groupsCand": lab.cand.groups,
                                "quality": [lab.base.quality["ok"], lab.cand.quality["ok"]]}
            except Exception as e:
                traceback.print_exc()
                res = {"policy": name, "workload": w.id, "error": f"{type(e).__name__}: {e}"}
            res.update(seconds=time.time() - s, request=req, armsMeasured=store.measured, fresh=True)
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(res))
        el = time.time() - t0
        print(f"[{k + 1}/{len(ws)}] {w.id} · {el / 60:.1f} min · ~{el / (k + 1) * (len(ws) - k - 1) / 60:.0f} min left", flush=True)


if __name__ == "__main__":
    main()
