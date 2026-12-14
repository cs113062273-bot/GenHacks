"""Job-level evaluation tables from benchmark results and frozen label pairs.

Pre-specified primary comparison (backend/bench/PROTOCOL.md): Reflow vs sim_rank (the lab's simulator recommendation),
on the held-out synthetic test split, metric = final independent confirmation pass rate, job-level paired bootstrap
(10000 resamples). Every other comparison is secondary.

    python backend/bench/analyze.py [--tag T5-b5-t95] [--split test]
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict

import numpy as np

from cache import ArmStore, ProjStore
from manifest import DATA, split
from policies import LABEL_ROUND
from reflow import aggregate
from reflow.config import cost


def wall_of(store: ArmStore, w, queries) -> float:
    s = 0.0
    for q in queries:
        for role, m in (("b", 0), ("c", q["mask"])):
            f = store.dir(w, q["round"], role, m) / "summary.json"
            if f.exists():
                s += json.loads(f.read_text())["wall"]
    return s


def confirm_W(res: dict) -> float:
    agg = defaultdict(lambda: [0, 0])
    for c in res["confirms"]:
        for g, (k, n) in c["groupsCand"].items():
            agg[g][0] += k
            agg[g][1] += n
    return aggregate.worst({g: tuple(v) for g, v in agg.items()})


def label(store, projs, w, mask, tau):
    p = projs.get(w, LABEL_ROUND)
    try:
        m = store.pair(w, LABEL_ROUND, mask, "AB", p)
    except LookupError:
        return None
    return {"W": aggregate.worst(m.cand.groups), "pass": aggregate.worst(m.cand.groups) + 1e-9 >= tau,
            "ok": m.base.quality["ok"] and m.cand.quality["ok"],
            "gain": (m.cand.counts["onTime"] - m.base.counts["onTime"]) / m.base.counts["offered"]}


def load(tag: str, split_name: str):
    root = DATA / "results" / tag
    out = defaultdict(dict)
    ids = {w.id for w in split(split_name)}
    bad = []
    for pdir in root.glob("*"):
        for f in pdir.glob("*.json"):
            r = json.loads(f.read_text())
            if r["workload"] not in ids:
                continue
            if "locked" not in r:
                bad.append(f"{pdir.name}/{r['workload']}: {r.get('error', 'no locked plan')}")
                continue
            out[pdir.name][r["workload"]] = r
    for pol, byw in out.items():
        missing = sorted(ids - set(byw))
        if missing:
            bad.append(f"{pol}: missing {len(missing)} jobs ({', '.join(missing[:4])})")
    if bad:
        # A partial table would silently shrink the denominator; stop instead.
        raise SystemExit("Incomplete results, nothing scored:\n  " + "\n  ".join(bad))
    return out


def metrics(res_by_w: dict, labels: dict, store, ws, tau: float, feasible: set) -> dict:
    rows = []
    for w in ws:
        r = res_by_w.get(w.id)
        if r is None:
            continue
        lab = labels.get((w.id, r["locked"]))
        trials = r["tests"] + r["confirms"]
        first = next((i + 1 for i, t in enumerate(trials) if t["W"] + 1e-9 >= tau), None)
        cw = confirm_W(r)
        conf = r["confirms"]
        rows.append({
            "workload": w.id, "family": w.family, "locked": r["locked"], "cost": cost(r["locked"]), "verdict": r["verdict"],
            "T": r["request"]["trials"], "confirmOK": all(c["ok"] for c in conf),
            "labelOK": None if lab is None else lab.get("ok"),
            "confirmW": cw, "pass": cw + 1e-9 >= tau, "label": lab,
            "rescued1000": 1000 * np.mean([(c["candidate"]["onTime"] - c["baseline"]["onTime"]) / c["baseline"]["offered"] for c in conf]),
            "regressed1000": 1000 * np.mean([c["regressed"] / c["baseline"]["offered"] for c in conf]),
            "firstPass": first, "trialsUsed": len(trials), "wall": wall_of(store, w, r["queries"]),
            "compute": r.get("seconds", 0.0),
            "orphanS": np.mean([c["candidate"]["orphanMs"] / 1000 for c in conf]),
            "attempts": np.mean([c["candidate"]["attempts"] for c in conf]),
            "p95": np.median([c["candidate"]["p95Ms"] for c in conf if c["candidate"]["p95Ms"] is not None] or [np.nan]),
            "predErr": [abs(t["predictedGain"] - (t["candidate"]["onTime"] - t["baseline"]["onTime"]) / t["baseline"]["offered"])
                        for t in trials if t.get("predictedGain") is not None],
            "pPass": r.get("pPass"),
            "feasible": w.id in feasible,
            "fresh": sum(q["fresh"] for q in r["queries"]), "queries": len(r["queries"]),
        })
    return rows


def summarize(rows: list[dict], tau: float) -> dict:
    n = len(rows)
    if not n:
        return {}
    sup = [r for r in rows if r["verdict"] == "supported"]
    false = [r for r in sup if r["label"] is not None and not r["label"]["pass"]]
    labeled = [r for r in rows if r["label"] is not None and r["pPass"] is not None]
    fe = [r for r in rows if r["feasible"]]
    errs = [e for r in rows for e in r["predErr"]]
    fp = [r["firstPass"] if r["firstPass"] is not None else r["T"] + 1 for r in rows]  # protocol: censored at T+1
    return {
        "jobs": n, "passes": sum(r["pass"] for r in rows), "passRate": float(np.mean([r["pass"] for r in rows])),
        "feasibleJobs": len(fe), "feasiblePasses": sum(r["pass"] for r in fe),
        "supported": len(sup), "coverage": len(sup) / n, "falseSupported": len(false),
        "falseSupportRate": (len(false) / len(sup)) if sup else None,
        "rescuedPer1000": float(np.mean([r["rescued1000"] for r in rows])),
        "regressedPer1000": float(np.mean([r["regressed1000"] for r in rows])),
        "meanCost": float(np.mean([r["cost"] for r in rows])),
        "passCostMean": float(np.mean([r["cost"] for r in rows if r["pass"]])) if any(r["pass"] for r in rows) else None,
        "firstPassMedian": float(np.median(fp)), "censoredFirstPass": sum(r["firstPass"] is None for r in rows),
        "confirmQualityFailures": sum(not r["confirmOK"] for r in rows),
        "labelQualityFailures": sum(r["labelOK"] is False for r in rows),
        "trialsMean": float(np.mean([r["trialsUsed"] for r in rows])),
        "wallMinutesMean": float(np.mean([r["wall"] for r in rows]) / 60),
        "orphanSecondsMean": float(np.mean([r["orphanS"] for r in rows])),
        "attemptsMean": float(np.mean([r["attempts"] for r in rows])),
        "p95Median": float(np.nanmedian([r["p95"] for r in rows])),
        "predGainMAE": float(np.mean(errs)) if errs else None,
        "brier": float(np.mean([(r["pPass"] - r["label"]["pass"]) ** 2 for r in labeled])) if labeled else None,
        "computeSecondsMean": float(np.mean([r["compute"] for r in rows])),
        "freshQueries": sum(r["fresh"] for r in rows), "queries": sum(r["queries"] for r in rows),
    }


def paired_bootstrap(a: list[dict], b: list[dict], key: str, reps: int = 10000, seed: int = 0) -> dict:
    ma = {r["workload"]: float(r[key]) for r in a}
    mb = {r["workload"]: float(r[key]) for r in b}
    ids = sorted(set(ma) & set(mb))
    d = np.array([ma[i] - mb[i] for i in ids])
    rng = np.random.default_rng(seed)
    bs = d[rng.integers(0, len(d), size=(reps, len(d)))].mean(1)
    lo, hi = np.percentile(bs, [2.5, 97.5])
    return {"n": len(ids), "diff": float(d.mean()), "ci": [float(lo), float(hi)], "a": sum(ma[i] for i in ids), "b": sum(mb[i] for i in ids),
            "excludesZero": bool(lo > 0 or hi < 0)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="T5-b5-t95")
    ap.add_argument("--split", default="test")
    ap.add_argument("--primary", default="sim_rank")
    a = ap.parse_args()
    store, projs = ArmStore(allow_measure=False), ProjStore()
    target = int(a.tag.split("-t")[1])
    tau = target / 100
    ws = split(a.split)
    res = load(a.tag, a.split)
    labels = {}
    for pol in res.values():
        for wid, r in pol.items():
            w = next(x for x in ws if x.id == wid)
            if (wid, r["locked"]) not in labels:
                labels[(wid, r["locked"])] = label(store, projs, w, r["locked"], tau)
    feasible = {wid for (wid, m), lab in labels.items() if lab and lab["pass"]}
    table = {}
    rows_by = {}
    for pol in sorted(res):
        rows = metrics(res[pol], labels, store, ws, tau, feasible)
        rows_by[pol] = rows
        table[pol] = summarize(rows, tau)
    comps = {}
    if "reflow" in rows_by:
        for pol in rows_by:
            if pol != "reflow":
                comps[pol] = {k: paired_bootstrap(rows_by["reflow"], rows_by[pol], k) for k in ("pass", "cost", "rescued1000")}
    out = {"tag": a.tag, "split": a.split, "jobs": len(ws), "primary": f"reflow vs {a.primary}", "table": table, "comparisons": comps,
           "rows": rows_by, "feasibleJobs": sorted(feasible)}
    f = DATA / f"analysis-{a.split}-{a.tag}.json"
    f.write_text(json.dumps(out, indent=1, default=float))
    print(f"{'policy':16s} jobs pass  feas  sup false cost  resc/1k  firstP  trials  wall(min)  MAE   Brier")
    for pol, s in sorted(table.items(), key=lambda kv: -kv[1].get("passRate", 0)):
        if not s:
            continue
        print(f"{pol:16s} {s['jobs']:4d} {s['passes']:4d} {s['feasiblePasses']:3d}/{s['feasibleJobs']:<3d} {s['supported']:3d} {s['falseSupported']:4d} "
              f"{s['meanCost']:5.2f} {s['rescuedPer1000']:7.1f} {s['firstPassMedian']:6.1f} {s['trialsMean']:6.1f} {s['wallMinutesMean']:8.1f} "
              f"{s['predGainMAE'] if s['predGainMAE'] is not None else float('nan'):6.3f} {s['brier'] if s['brier'] is not None else float('nan'):6.3f}")
    if a.primary in comps:
        print("primary", json.dumps(comps[a.primary]["pass"]))


if __name__ == "__main__":
    main()
