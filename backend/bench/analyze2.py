"""v2 blind evaluation (docs/evaluation.md, section 4). Stops on any missing or errored job instead of shrinking a denominator.

Primary, pre-registered: per-job label pass share of the locked plan (quality-ok label pairs on rounds
101-103 with W >= tau, divided by the quality-ok label pairs), Reflow v2 minus sim_rank, job-level
paired bootstrap (10000, numpy default_rng(0)). A directional claim needs the 95% interval to exclude 0.

    python backend/bench/analyze2.py [--split blind2]
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict

import numpy as np

from cache import ProjStore
from manifest import split
from pairs import ROOT2, PairStore, order_of
from reflow import aggregate
from run2 import LABEL_ROUNDS, POLICIES


def pooled_W(rows: list[dict]) -> float | None:
    rows = [r for r in rows if r["ok"]]
    if not rows:
        return None
    agg = defaultdict(lambda: [0, 0])
    for c in rows:
        for g, (k, n) in c["groupsCand"].items():
            agg[g][0] += k
            agg[g][1] += n
    return aggregate.worst({g: tuple(v) for g, v in agg.items()})


def labels(store: PairStore, projs: ProjStore, w, mask: int, tau: float) -> dict:
    out = []
    for t in LABEL_ROUNDS:
        p = projs.get(w, t)
        m = store.pair(w, t, mask, order_of(w, t), p)
        ok = m.base.quality["ok"] and m.cand.quality["ok"]
        out.append({"round": t, "W": aggregate.worst(m.cand.groups), "ok": ok,
                    "gain": (m.cand.counts["onTime"] - m.base.counts["onTime"]) / m.base.counts["offered"]})
    good = [x for x in out if x["ok"]]
    share = float(np.mean([x["W"] + 1e-9 >= tau for x in good])) if good else None
    return {"draws": out, "ok": len(good), "share": share, "meanW": float(np.mean([x["W"] for x in good])) if good else None}


def pair_wall(store: PairStore, w, q) -> float:
    f = store.dir(w, q["round"], q["mask"]) / "pair.json"
    return json.loads(f.read_text())["wall"] if f.exists() else 0.0


def boot(a: np.ndarray, b: np.ndarray, reps: int = 10000) -> dict:
    rng = np.random.default_rng(0)
    d = a - b
    idx = rng.integers(0, len(d), (reps, len(d)))
    m = d[idx].mean(1)
    lo, hi = np.percentile(m, [2.5, 97.5])
    return {"n": len(d), "diff": float(d.mean()), "ci": [float(lo), float(hi)], "excludesZero": bool(lo > 0 or hi < 0),
            "wins": int((d > 0).sum()), "losses": int((d < 0).sum())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="blind2")
    a = ap.parse_args()
    root = ROOT2 / f"{a.split}-T5-b5-t95"
    ws = split(a.split)
    store, projs = PairStore(allow_measure=False), ProjStore()
    res, bad = defaultdict(dict), []
    for pol in POLICIES:
        for w in ws:
            f = root / "results" / pol / f"{w.id}.json"
            if not f.exists():
                bad.append(f"{pol}/{w.id}: missing")
                continue
            r = json.loads(f.read_text())
            if "locked" not in r:
                bad.append(f"{pol}/{w.id}: {r.get('error')}")
                continue
            res[pol][w.id] = r
    if bad:
        raise SystemExit("Incomplete results, nothing scored:\n  " + "\n  ".join(bad))
    rows = []
    for pol in POLICIES:
        for w in ws:
            r = res[pol][w.id]
            tau = r["request"]["settings"]["target"] / 100
            lab = labels(store, projs, w, r["locked"], tau)
            cw = pooled_W(r["confirms"])
            conf = r["confirms"]
            rows.append({
                "policy": pol, "workload": w.id, "family": w.family, "locked": r["locked"], "cost": r["cost"], "verdict": r["verdict"],
                "confirmW": cw, "confirmPass": cw is not None and cw + 1e-9 >= tau, "confirmOK": all(c["ok"] for c in conf),
                "labelShare": lab["share"], "labelOK": lab["ok"], "labelMeanW": lab["meanW"], "labelDraws": lab["draws"],
                "pairs": len(r["queries"]), "wallMin": sum(pair_wall(store, w, q) for q in r["queries"]) / 60,
                "rescued1000": float(np.mean([1000 * (c["candidate"]["onTime"] - c["baseline"]["onTime"]) / c["baseline"]["offered"] for c in conf])),
                "regressed1000": float(np.mean([1000 * c["regressed"] / c["baseline"]["offered"] for c in conf])),
                "stoppedEarly": r.get("stoppedEarly"), "pPass": r.get("pPass"),
                "testsBelowTarget": r["stats"].get("testsBelowTarget", 0),
            })
    by = defaultdict(dict)
    for x in rows:
        by[x["policy"]][x["workload"]] = x
    if any(x["labelShare"] is None for x in rows):
        raise SystemExit("A locked plan has no quality-ok label pair; report it before scoring.")
    summary = {}
    for pol in POLICIES:
        xs = list(by[pol].values())
        sup = [x for x in xs if x["verdict"] == "supported"]
        summary[pol] = {
            "jobs": len(xs), "labelShareMean": float(np.mean([x["labelShare"] for x in xs])),
            "labelAllPass": sum(x["labelShare"] == 1 for x in xs), "labelMajorityPass": sum(x["labelShare"] > 0.5 for x in xs),
            "confirmPass": sum(x["confirmPass"] for x in xs), "supported": len(sup),
            "falseSupport": sum(x["labelShare"] <= 0.5 for x in sup), "fragileSupport": sum(x["labelShare"] < 1 for x in sup),
            "pairsMean": float(np.mean([x["pairs"] for x in xs])), "wallMinMean": float(np.mean([x["wallMin"] for x in xs])),
            "costMean": float(np.mean([x["cost"] for x in xs])), "rescued1000": float(np.mean([x["rescued1000"] for x in xs])),
            "regressed1000": float(np.mean([x["regressed1000"] for x in xs])),
            "stoppedEarly": sum(bool(x["stoppedEarly"]) for x in xs), "confirmQualityFailures": sum(not x["confirmOK"] for x in xs),
            "labelPairsNotOK": sum(len(LABEL_ROUNDS) - x["labelOK"] for x in xs),
        }
    ids = [w.id for w in ws]
    share = {p: np.array([by[p][i]["labelShare"] for i in ids]) for p in POLICIES}
    comps = {"primary: reflow - sim_rank (label share)": boot(share["reflow"], share["sim_rank"])}
    for other in ("reflow_v1", "ens_rank", "sim_rank5"):
        comps[f"reflow - {other} (label share)"] = boot(share["reflow"], share[other])
    for p in ("reflow", "ens_rank"):
        sup = lambda q: np.array([float(by[q][i]["verdict"] == "supported" and by[q][i]["labelShare"] <= 0.5) for i in ids])
        comps[f"{p} - sim_rank (false support)"] = boot(sup(p), sup("sim_rank"))
    pairs = {p: np.array([by[p][i]["pairs"] for i in ids], float) for p in POLICIES}
    comps["reflow - reflow_v1 (pairs)"] = boot(pairs["reflow"], pairs["reflow_v1"])
    both = [i for i in ids if by["reflow"][i]["labelShare"] == 1 and by["sim_rank"][i]["labelShare"] == 1]
    comps["cost on jobs both pass every label (reflow, sim_rank)"] = {
        "n": len(both), "reflow": float(np.mean([by["reflow"][i]["cost"] for i in both])) if both else None,
        "sim_rank": float(np.mean([by["sim_rank"][i]["cost"] for i in both])) if both else None}
    out = {"split": a.split, "summary": summary, "comparisons": comps, "rows": rows}
    (root / "analysis.json").write_text(json.dumps(out, indent=1))
    hdr = f"{'policy':10s} {'share':>6s} {'all3':>5s} {'maj':>4s} {'conf':>5s} {'sup':>4s} {'false':>5s} {'frag':>5s} {'pairs':>6s} {'min':>6s} {'cost':>5s} {'stop':>5s}"
    print(hdr)
    for p, s in summary.items():
        print(f"{p:10s} {s['labelShareMean']:6.3f} {s['labelAllPass']:5d} {s['labelMajorityPass']:4d} {s['confirmPass']:5d} {s['supported']:4d} "
              f"{s['falseSupport']:5d} {s['fragileSupport']:5d} {s['pairsMean']:6.2f} {s['wallMinMean']:6.2f} {s['costMean']:5.2f} {s['stoppedEarly']:5d}")
    for k, v in comps.items():
        print(k, json.dumps(v))


if __name__ == "__main__":
    main()
