"""Offline evaluation of the fast and guided strategies over stored pairs. Never measures.

    python backend/bench/eval_strategies.py blind2              # both strategies, every job of the split
    python backend/bench/eval_strategies.py blind2 --strategies fast
    python backend/bench/eval_strategies.py blind2 --strategies v2   # edited v2 against the original blind2 reflow run

A strategy path that needs a (job, round, mask, order) pair the store does not hold stops there and is
reported as missing_pair (pairs.PairMissing only); nothing is filled from labels, other rounds or
simulation. Any other failure, such as a missing projection, stops the script. Labels (rounds 101-103) are
read only after the path locked. A label pair whose arm failed measurement quality is not a label and is
not re-measured; the job's share is passes over valid labels. A job with an unmeasured label pair is
label_missing, one with no valid label is label_insufficient. Pass shares are printed only when every
job completed with at least one valid label, so no subset win rate is ever reported. The fast strategy
runs through the product entry (request policy "fast", trials 5).

Written for stored blind2 pairs that all passed quality. Do not point it at a new blind run: that run
needs its own output directory and protocol.

fast must reproduce the stored ens_rank choice on every job (same plan, same two confirmation rounds,
same verdict); the script fails otherwise. blind2 is development data since the audit: these are
replays, not a blind result. Output: data/bench2/offline/<split>/<strategy>/<job>.json and summary.json.
"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import torch

import policies as P
from cache import ProjStore
from manifest import split
from pairs import ROOT2, PairMissing, PairStore, order_of
from run2 import LABEL_ROUNDS, Ctx, row
from reflow import aggregate, ensemble, posterior
from reflow.config import cost
from reflow.jobs import Experiment, Settings


class ReadOnlyProjs(ProjStore):
    def get(self, w, t, request=None):
        if not (self.root / w.id / f"r{t}.json").is_file():
            raise FileNotFoundError(f"projection {w.id}/r{t} missing")
        return super().get(w, t, request)


class StoredCtx(Ctx):
    """Planning ensemble from the stored blind2 counts, as replay_blind2.py reads it."""

    def ensemble(self, tab):
        obj = json.loads((ROOT2 / "ensemble" / f"{self.w.id}.json").read_text())
        assert obj["seed"] == self.request["input"]["seed"] and obj["planRounds"] == list(ensemble.PLAN_ROUNDS)
        return ensemble.from_counts(tab, obj["rounds"], obj["planRounds"])


def run_strategy(name: str, w, req, store, projs, hyper) -> dict:
    if name == "fast":
        req = req | {"policy": "fast", "trials": 5}  # the product entry, not a benchmark-only switch
    ctx = StoredCtx(w, req, store, projs)
    job = {"version": "reflow.v1", "id": f"offline-{name}-{w.id}", "request": req, "status": "queued", "message": "", "trials": [],
           "decision": None}
    with TemporaryDirectory() as tmp:
        exp = Experiment(job, Path(tmp), measure=ctx.measure_fn(), projector=ctx.proj, light=True,
                         settings=Settings(hyper=hyper, ensemble_source=ctx.ensemble, strategy="v2" if name == "fast" else name))
        try:
            exp.run()
        except PairMissing as e:
            q = ctx.log[-1] if ctx.log else {}
            return {"strategy": name, "workload": w.id, "missing_pair": {"round": q.get("round"), "mask": q.get("mask"),
                                                                       "order": order_of(w, q["round"]) if q else None},
                    "error": str(e), "queries": ctx.log}
        lock = json.loads((Path(tmp) / "lock.json").read_text())
        decisions = {r["round"]: json.loads((Path(tmp) / "rounds" / str(r["round"]) / "decision.json").read_text()) for r in exp.rounds}
    tests, confirms = [], []
    for r in exp.rounds:
        if r.get("measured"):
            (tests if r["phase"] == "test" else confirms).append(row(r["round"], r["mask"], r["phase"], r["measured"][0]))
    locked = job["decision"]["mask"]
    return {"strategy": name, "workload": w.id, "locked": locked, "cost": cost(locked), "tests": tests, "confirms": confirms,
            "verdict": job["decision"]["verdict"], "detail": job["decision"]["detail"], "lock": lock, "queries": ctx.log,
            "guided": {t: d.get("guided") for t, d in decisions.items() if d.get("guided")}}


def labels(w, mask: int, store: PairStore, projs) -> list[float | None] | None:
    """Worst-cohort rate of each label round, None for a pair that failed quality; None overall if any is unmeasured."""
    out = []
    for t in LABEL_ROUNDS:
        p = projs.get(w, t)
        if not store.has(w, t, mask, order_of(w, t), p):
            return None
        m = store.pair(w, t, mask, order_of(w, t), p)
        out.append(aggregate.worst(m.cand.groups) if m.base.quality["ok"] and m.cand.quality["ok"] else None)
    return out


def score_labels(r: dict, lab: list[float | None] | None, tau: float) -> None:
    r["labels"] = lab
    valid = [x for x in lab or [] if x is not None]
    r["labelValid"] = len(valid)
    r["labelPass"] = sum(x + 1e-9 >= tau for x in valid)
    r["labelShare"] = r["labelPass"] / len(valid) if valid else None


def main():
    if not __debug__:
        raise RuntimeError("Assertions required")
    ap = argparse.ArgumentParser()
    ap.add_argument("split")
    ap.add_argument("--strategies", default="fast,guided")
    a = ap.parse_args()
    torch.set_num_threads(6)
    hyper = posterior.load_hyper()
    store = PairStore.blind2_archive() if a.split == "blind2" else PairStore(allow_measure=False)
    saved = ROOT2 / f"{a.split}-T5-b5-t95" / "results"
    out = ROOT2 / "offline" / a.split
    summary = {}
    for name in a.strategies.split(","):
        res = []
        for w in split(a.split):
            projs = ReadOnlyProjs()
            req = copy.deepcopy(w.request)
            req["mask"] = P.rank(projs.get(w, 1).results, req["settings"]["budget"], req["settings"]["target"])[0]
            r = run_strategy(name, w, req, store, projs, hyper)
            tau = req["settings"]["target"] / 100
            if "locked" in r:
                score_labels(r, labels(w, r["locked"], store, projs), tau)
            if name == "fast":
                ref = json.loads((saved / "ens_rank" / f"{w.id}.json").read_text())
                same = (r.get("locked") == ref["locked"] and [c["round"] for c in r["confirms"]] == [c["round"] for c in ref["confirms"]]
                        and r["verdict"] == ref["verdict"] and json.loads(json.dumps(r["confirms"])) == ref["confirms"])
                r["sameAsEnsRank"] = same
                assert same, (w.id, r.get("locked"), ref["locked"])
            if name == "v2" and "locked" in r:
                ref = json.loads((saved / "reflow" / f"{w.id}.json").read_text())
                r["sameAsBlind2"] = {"locked": r["locked"] == ref["locked"], "verdict": r["verdict"] == ref["verdict"],
                                     "tests": json.loads(json.dumps(r["tests"])) == [{k: v for k, v in x.items() if k != "predictedGain"}
                                                                                     for x in ref["tests"]]}
            f = out / name / f"{w.id}.json"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(r))
            res.append(r)
            state = ("missing_pair " + json.dumps(r["missing_pair"]) if "missing_pair" in r else
                     f"locked {r['locked']} · {len(r['tests'])} tests · {r['verdict']} · labels "
                     + ("missing" if r["labels"] is None else f"{r['labelPass']}/{r['labelValid']} valid"))
            print(f"{name:6s} {w.id:24s} {state}", flush=True)
        done = [r for r in res if "locked" in r]
        s = {"jobs": len(res), "completed": len(done), "missingPair": len(res) - len(done),
             "labelMissing": sum(r["labels"] is None for r in done),
             "labelInsufficient": sum(r["labels"] is not None and not r["labelValid"] for r in done),
             "pairs": sum(len(r["tests"]) + len(r["confirms"]) for r in done),
             "verdicts": {v: sum(r["verdict"] == v for r in done) for v in ("supported", "inconclusive", "missed")}}
        if s["completed"] == len(res) and not s["labelMissing"] and not s["labelInsufficient"]:
            s["labelPassShare"] = sum(r["labelShare"] for r in done) / len(done)  # job-weighted, valid denominators
        if name == "fast":
            s["sameAsEnsRank"] = sum(r["sameAsEnsRank"] for r in res)
        if name == "v2":
            s["sameAsBlind2"] = {k: sum(r["sameAsBlind2"][k] for r in done) for k in ("locked", "verdict", "tests")}
        summary[name] = s
        print(name, json.dumps(s), flush=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    assert store.measured == 0


if __name__ == "__main__":
    main()
