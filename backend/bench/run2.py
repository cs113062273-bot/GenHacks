"""v2 benchmark: policies on a split with the pair-level store, then three frozen label pairs per locked plan.

    python backend/bench/run2.py blind2                    # every policy of PROTOCOL-v2.md
    python backend/bench/run2.py blind2 --only blind2-double-3
    python backend/bench/run2.py test --policies reflow --dry   # development replay without measuring

Policies (PROTOCOL-v2.md):
  sim_rank   the lab's simulator recommendation, confirmed on rounds T-1, T (2 pairs)
  sim_rank5  the same plan confirmed on all five rounds (same measurement budget as the adaptive planners)
  ens_rank   the planning ensemble's choice before any measurement, confirmed on rounds T-1, T (2 pairs)
  reflow_v1  the v1 planner (fixed first-round template), unchanged except for the shared verdict rules
  reflow     the v2 planner (cross-seed risk, verify-before-lock, adaptive stopping)

Labels: rounds 101-103, measured for every locked plan after all policies of the job have locked;
never visible to a planner. Results: data/bench2/results/<tag>/<policy>/<workload>.json (resumable).
"""

from __future__ import annotations

import argparse
import copy
import json
import time
import traceback

import torch

import ensemble as ens_store
import policies as P
from cache import ProjStore
from manifest import DATA, split
from pairs import ROOT2, PairStore, order_of
from reflow import aggregate, design, ensemble, posterior, strategy
from reflow.config import cost
from reflow.jobs import Experiment, Settings, confirm_rounds

LABEL_ROUNDS = (101, 102, 103)
POLICIES = ["sim_rank", "sim_rank5", "ens_rank", "reflow_v1", "reflow"]


class LegacyStore:
    """Development replays over the v1 arm store (shared baseline arms); never measures. Not for blind results."""

    def __init__(self):
        from cache import ArmStore

        self.s = ArmStore(allow_measure=False)
        self.measured = 0

    def has(self, w, t, mask, order, proj) -> bool:
        return self.s.has(w, t, "b", 0) and self.s.has(w, t, "c", mask)

    def pair(self, w, t, mask, order, proj):
        return self.s.pair(w, t, mask, order, proj)


class Ctx:
    def __init__(self, w, request, store: PairStore, projs: ProjStore):
        self.w, self.request, self.store, self.projs = w, request, store, projs
        self.log: list[dict] = []

    @property
    def T(self) -> int:
        return self.request["trials"]

    @property
    def C(self) -> int:
        return confirm_rounds(self.T)

    @property
    def tau(self) -> float:
        return self.request["settings"]["target"] / 100

    def proj(self, t: int):
        return self.projs.get(self.w, t)

    def query(self, t: int, mask: int):
        p = self.proj(t)
        o = order_of(self.w, t)
        self.log.append({"round": t, "mask": mask, "fresh": not self.store.has(self.w, t, mask, o, p)})
        return self.store.pair(self.w, t, mask, o, p)

    def measure_fn(self):
        def measure(t, mask, order, proj):
            assert order == order_of(self.w, t)
            return self.query(t, mask)
        return measure

    def ensemble(self, tab):
        counts = ens_store.get(self.w)
        return ensemble.from_counts(tab, counts, list(ensemble.PLAN_ROUNDS[:len(counts)]))


def row(t: int, mask: int, phase: str, m) -> dict:
    pr = aggregate.pair(m.base, m.cand)
    return {"round": t, "mask": mask, "phase": phase, "baseline": m.base.counts, "candidate": m.cand.counts,
            "rescued": pr["rescued"], "regressed": pr["regressed"], "groupsBase": m.base.groups, "groupsCand": m.cand.groups,
            "ok": m.base.quality["ok"] and m.cand.quality["ok"], "W": aggregate.worst(m.cand.groups), "Wbase": aggregate.worst(m.base.groups)}


def confirm_only(ctx: Ctx, name: str, mask: int, rounds: list[int], extra: dict | None = None) -> dict:
    """Simulation-only choices: no exploration, confirmations on the given rounds, shared verdict rules."""
    confirms, rows = [], []
    for t in rounds:
        m = ctx.query(t, mask)
        confirms.append({"base": m.base, "cand": m.cand, "ok": m.base.quality["ok"] and m.cand.quality["ok"]})
        rows.append(row(t, mask, "confirm", m))
    v, detail, stats = design.verdict(mask, confirms, ctx.tau, ctx.request["settings"]["target"], planned=len(rounds), tests=[])
    return {"policy": name, "workload": ctx.w.id, "locked": mask, "cost": cost(mask), "tests": [], "confirms": rows, "verdict": v,
            "detail": detail, "stats": stats, "queries": ctx.log} | (extra or {})


def run_ens_rank(ctx: Ctx, hyper) -> dict:
    feas = [m for m in range(64) if cost(m) <= ctx.request["settings"]["budget"]]
    tab = posterior.build_table(feas, ctx.proj(1))
    s = strategy.prior_summary(tab, ctx.ensemble(tab), hyper, design.Goal(ctx.tau), ensemble.SIGMA_E)
    lead = design.lock(s)
    return confirm_only(ctx, "ens_rank", lead["mask"], list(range(ctx.T - ctx.C + 1, ctx.T + 1)), {"pPass": lead["pPass"]})


def run_planner(ctx: Ctx, name: str, hyper, out_root) -> dict:
    settings = Settings(hyper=hyper, risk=(name == "reflow"), ensemble_source=ctx.ensemble)
    job = {"version": "reflow.v1", "id": f"bench2-{name}-{ctx.w.id}", "request": ctx.request, "status": "queued", "message": "",
           "trials": [], "decision": None}
    root = out_root / "runs" / name / ctx.w.id
    exp = Experiment(job, root, measure=ctx.measure_fn(), settings=settings, projector=ctx.proj, light=True)
    exp.run()
    tests, confirms = [], []
    for r in exp.rounds:
        if r.get("measured"):
            (tests if r["phase"] == "test" else confirms).append(row(r["round"], r["mask"], r["phase"], r["measured"][0]))
    preds = {t["index"]: t["predictedGain"] for t in job["trials"]}
    for i, x in enumerate(tests + confirms, start=1):
        x["predictedGain"] = preds.get(i)
    locked = job["decision"]["mask"]
    lock_round = min(r["round"] for r in exp.rounds if r["phase"] == "confirm")
    dec = json.loads((root / "rounds" / str(lock_round) / "decision.json").read_text())
    p_pass = next(x["pPass"] for x in dec["posterior"]["rows"] if x["mask"] == locked)
    stats = json.loads((root / "decision.json").read_text())["stats"]
    return {"policy": name, "workload": ctx.w.id, "locked": locked, "cost": cost(locked), "tests": tests, "confirms": confirms,
            "verdict": job["decision"]["verdict"], "detail": job["decision"]["detail"], "stats": stats, "queries": ctx.log,
            "pPass": p_pass, "trials": job["trials"], "stoppedEarly": len(tests) < ctx.T - ctx.C}


def run_policy(name: str, ctx: Ctx, hyper, out_root) -> dict:
    if name == "sim_rank":
        return confirm_only(ctx, name, ctx.request["mask"], list(range(ctx.T - ctx.C + 1, ctx.T + 1)))
    if name == "sim_rank5":
        return confirm_only(ctx, name, ctx.request["mask"], list(range(1, ctx.T + 1)))
    if name == "ens_rank":
        return run_ens_rank(ctx, hyper)
    if name in ("reflow", "reflow_v1"):
        return run_planner(ctx, name, hyper, out_root)
    raise KeyError(name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("split")
    ap.add_argument("--policies", default=",".join(POLICIES))
    ap.add_argument("--only", default="")
    ap.add_argument("--no-labels", action="store_true")
    ap.add_argument("--dry", action="store_true", help="never measure: development replays over stored pairs only")
    a = ap.parse_args()
    torch.set_num_threads(6)
    pols = a.policies.split(",")
    hyper = posterior.load_hyper()
    projs = ProjStore()
    store = LegacyStore() if a.dry else PairStore()
    ws = split(a.split)
    if a.only:
        ws = [w for w in ws if w.id in a.only.split(",")]
    out_root = ROOT2 / ("dry" if a.dry else "") / f"{a.split}-T5-b5-t95"
    t_start = time.time()
    for k, w in enumerate(ws):
        req = copy.deepcopy(w.request)
        req["mask"] = P.rank(projs.get(w, 1).results, req["settings"]["budget"], req["settings"]["target"])[0]
        locked = set()
        for name in pols:
            f = out_root / "results" / name / f"{w.id}.json"
            if f.exists():
                prev = json.loads(f.read_text())
                if "locked" in prev:
                    locked.add(prev["locked"])
                    continue
            ctx = Ctx(w, req, store, projs)
            t0 = time.time()
            try:
                res = run_policy(name, ctx, hyper, out_root)
            except Exception as e:
                traceback.print_exc()
                res = {"policy": name, "workload": w.id, "error": f"{type(e).__name__}: {e}", "queries": ctx.log}
            res["seconds"] = time.time() - t0
            res["request"] = req
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(res))
            if "locked" in res:
                locked.add(res["locked"])
        if not a.no_labels and not a.dry:
            for m in sorted(locked):
                for t in LABEL_ROUNDS:
                    store.pair(w, t, m, order_of(w, t), projs.get(w, t))
        el = time.time() - t_start
        print(f"[{k + 1}/{len(ws)}] {w.id} · locked {sorted(locked)} · {store.measured} pairs measured this run · "
              f"{el / 60:.1f} min elapsed · ~{el / (k + 1) * (len(ws) - k - 1) / 60:.0f} min left", flush=True)


if __name__ == "__main__":
    main()
