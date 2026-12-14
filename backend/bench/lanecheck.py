"""Pre-registered check that two pinned parallel lanes reproduce the sequential measurements.

Fixed before any lane run (2026-12-13). Arms: the round-1 A/A pair (b0 and c0, identical specs) of every
dev and val workload, 64 arms, re-measured in two lanes into data/bench/lanecheck/arms. For each arm,
d = metric(lane) - metric(sequential cache). Noise reference: a = metric(c0) - metric(b0) within the
sequential cache; both are differences of two independent measurements of one condition. Metrics: on-time
share q and worst-group share W. Lanes pass only if all of these hold:
  1. every lane arm passes the quality gates;
  2. for q and W, the 95% bootstrap CI of mean(d) lies inside +/-0.005 (0.5 pp);
  3. for q and W, sd(d) <= 1.5 sd(a) (or both are below 0.001).
Otherwise every later measurement stays sequential.

    python backend/bench/lanes.py 2 lanecheck.py measure
    python backend/bench/lanecheck.py analyze        # writes data/bench/lanecheck.json
"""

from __future__ import annotations

import json
import sys

import numpy as np

from cache import ArmStore, ProjStore
from manifest import DATA, lane, split
from reflow import aggregate

MARGIN, SD_RATIO = 0.005, 1.5


def arms():
    return [(w, r) for w in split("dev") + split("val") for r in ("b", "c")]


def metrics(a: aggregate.Arm) -> tuple[float, float]:
    return a.counts["onTime"] / a.counts["offered"], aggregate.worst(a.groups)


def measure():
    store, projs = ArmStore(DATA / "lanecheck" / "arms"), ProjStore()
    for w in lane(split("dev") + split("val")):
        p = projs.get(w, 1)
        for role in ("b", "c"):
            a = store.arm(w, 1, p, role, 0)
            print(w.id, role, a.quality["ok"], metrics(a), flush=True)


def analyze():
    seq, par, projs = ArmStore(allow_measure=False), ArmStore(DATA / "lanecheck" / "arms", allow_measure=False), ProjStore()
    d, a, bad, lag = [], [], [], {"seq": [], "lane": []}
    for w in split("dev") + split("val"):
        p = projs.get(w, 1)
        s = {r: seq.arm(w, 1, p, r, 0) for r in ("b", "c")}
        a.append(np.subtract(metrics(s["c"]), metrics(s["b"])))
        for r in ("b", "c"):
            x = par.arm(w, 1, p, r, 0)
            if not x.quality["ok"]:
                bad.append(f"{w.id} {r}0")
            d.append(np.subtract(metrics(x), metrics(s[r])))
            lag["seq"].append(s[r].quality["dispatchLag"]["p95Us"])
            lag["lane"].append(x.quality["dispatchLag"]["p95Us"])
    d, a = np.array(d), np.array(a)
    rng = np.random.default_rng(0)
    boot = d[rng.integers(0, len(d), size=(10000, len(d)))].mean(1)
    out = {"arms": len(d), "qualityFailures": bad, "margin": MARGIN, "sdRatio": SD_RATIO, "metrics": {}}
    ok = not bad
    for i, name in enumerate(("q", "W")):
        lo, hi = np.quantile(boot[:, i], [0.025, 0.975])
        sd_d, sd_a = float(d[:, i].std(ddof=1)), float(a[:, i].std(ddof=1))
        c2 = bool(-MARGIN <= lo and hi <= MARGIN)
        c3 = bool(sd_d <= SD_RATIO * sd_a or max(sd_d, sd_a) < 1e-3)
        ok &= c2 and c3
        out["metrics"][name] = {"meanDiff": float(d[:, i].mean()), "ci95": [float(lo), float(hi)], "sdLaneMinusSeq": sd_d,
                                "sdAA": sd_a, "ciInsideMargin": c2, "sdWithinRatio": c3}
    out["lagP95Us"] = {k: {"median": float(np.median(v)), "max": float(np.max(v))} for k, v in lag.items()}
    out["pass"] = bool(ok)
    out["lanes"] = 2 if ok else 1
    (DATA / "lanecheck.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    {"measure": measure, "analyze": analyze}[sys.argv[1]]()
