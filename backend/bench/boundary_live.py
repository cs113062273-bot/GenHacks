"""Reproduce failure-boundary counterexamples on the local Go testbed.

    python backend/bench/boundary_live.py plan     # choose plans and conditions -> data/bench2/boundary/live-plan.json
    python backend/bench/boundary_live.py run      # measure the missing pairs, one at a time (resumable)
    python backend/bench/boundary_live.py report   # -> docs/boundary-live.json

Plans: every plan the fast check endorsed on blind2 that also passed its three held-out label rounds, plus the
seed-271 lab case. Conditions come from docs/boundary-v1.json (the search as first run; simulation only):
    plan @ counterexample     expected to miss: at least 90% of planning draws miss there
    repair @ counterexample   cheapest plan that holds there on at least 90% of draws
    repair @ incident         the repair must still pass the unchanged incident
Rounds 301-302 (seed-271 case: 301-303) are used by no trial, label or planning draw. Each pair is one
incident arm and one plan arm under the same shifted traffic, as in every other trial. The simulator's
own prediction for each round is stored beside the measurement before the pair is run.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cache import ProjStore  # noqa: E402
from manifest import DATA, Workload, split  # noqa: E402
from pairs import PairStore, order_of  # noqa: E402
from reflow import aggregate  # noqa: E402
from reflow.config import NODE, REPO  # noqa: E402

ROOT = DATA.parent / "bench2" / "boundary"
PLAN = ROOT / "live-plan.json"
OUT = REPO / "docs" / "boundary-live.json"
ROUNDS = [301, 302]
HERO_ROUNDS = [301, 302, 303]


def shifted(inp: dict, x: list[float]) -> dict:
    out = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", "backend/bench/shift.mjs"], cwd=REPO,
                         input=json.dumps({"input": inp, "x": x}), capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def workloads() -> dict[str, Workload]:
    ws = {w.id: w for w in split("blind2")}
    hero = {"version": "reflow.v1", "input": {"seed": 271, "rate": 16, "surge": 220, "deadline": 450, "payment": 122,
            "stock": 45, "failure": 18, "arrivals": None}, "settings": {"target": 95, "budget": 5}, "mask": 10,
            "policy": "search", "trials": 5}
    ws["seed271"] = Workload("seed271", "lab", "preset", hero, "", 0, "Checkout retry storm lab case")
    return ws


def variant(w: Workload, tag: str, inp: dict) -> Workload:
    req = json.loads(json.dumps(w.request))
    req["input"] = inp
    return Workload(f"{w.id}~{tag}", w.split, w.family, req, w.profile, w.tail_seed, w.note)


def plan() -> None:
    doc = json.loads((REPO / "docs" / "boundary-v1.json").read_text(encoding="utf-8"))
    ws = workloads()
    picks = [p for p in doc["plans"] if "fast" in p["strategies"] and p["labels"]["verdict"] == "supported"
             and p["labels"]["labelPass"] == 3]
    picks = doc.get("heroes", []) + picks
    conds = []
    for p in picks:
        w, cx = ws[p["id"]], p["counterexample"]
        rounds = HERO_ROUNDS if p["id"] == "seed271" else ROUNDS
        if not cx:
            continue
        inp = shifted(w.request["input"], cx["x"])
        conds.append({"job": p["id"], "role": "plan@counterexample", "mask": p["mask"], "x": cx["x"], "input": inp, "rounds": rounds})
        if p["id"] == "seed271":
            conds.append({"job": p["id"], "role": "plan@incident", "mask": p["mask"], "x": [0] * 5, "input": w.request["input"], "rounds": rounds})
        r = p.get("repair")
        if r:
            conds.append({"job": p["id"], "role": "repair@counterexample", "mask": r["mask"], "x": cx["x"], "input": inp, "rounds": rounds})
            conds.append({"job": p["id"], "role": "repair@incident", "mask": r["mask"], "x": [0] * 5, "input": w.request["input"], "rounds": rounds})
    ROOT.mkdir(parents=True, exist_ok=True)
    PLAN.write_text(json.dumps({"rounds": ROUNDS, "heroRounds": HERO_ROUNDS, "conditions": conds}, indent=1))
    n = sum(len(c["rounds"]) for c in conds)
    print(f"{len(picks)} plans, {len(conds)} conditions, {n} pairs -> {PLAN}")


def tag(c: dict) -> str:
    return "incident" if not any(c["x"]) else "cx" + "-".join(f"{v:.4f}" for v in c["x"])


def measure(dry: bool) -> list[dict]:
    spec = json.loads(PLAN.read_text())
    ws = workloads()
    projs, store = ProjStore(ROOT / "proj"), PairStore(ROOT / "pairs", allow_measure=not dry)
    rows = []
    todo = [(c, t) for c in spec["conditions"] for t in c["rounds"]]
    for i, (c, t) in enumerate(todo):
        base = ws[c["job"]]
        w = variant(base, tag(c), c["input"])
        p = projs.get(w, t)
        tau = w.request["settings"]["target"] / 100
        predicted = aggregate.worst(p.group_counts(c["mask"]))
        row = {"job": c["job"], "role": c["role"], "mask": c["mask"], "round": t, "predicted": predicted,
               "predictedPass": predicted + 1e-9 >= tau}
        o = order_of(w, t)
        if dry and not store.has(w, t, c["mask"], o, p):
            rows.append(row | {"measured": None})
            continue
        print(f"[{i + 1}/{len(todo)}] {c['job']} {c['role']} m{c['mask']} r{t} predicted {100 * predicted:.1f}%", flush=True)
        m = store.pair(w, t, c["mask"], o, p)
        W = aggregate.worst(m.cand.groups)
        ok = bool(m.base.quality["ok"] and m.cand.quality["ok"])
        rows.append(row | {"measured": W, "pass": W + 1e-9 >= tau, "quality": ok, "groups": m.cand.groups})
    return rows


def report() -> None:
    rows = measure(dry=True)
    done = [r for r in rows if r["measured"] is not None and r["quality"]]
    summary = {}
    for role in ("plan@counterexample", "plan@incident", "repair@counterexample", "repair@incident"):
        rs = [r for r in done if r["role"] == role]
        summary[role] = {"pairs": len(rs), "passed": sum(r["pass"] for r in rs),
                         "predictedPass": sum(r["predictedPass"] for r in rs),
                         "agree": sum(r["pass"] == r["predictedPass"] for r in rs)}
    out = {"rounds": ROUNDS, "pending": sum(r["measured"] is None for r in rows),
           "invalid": sum(1 for r in rows if r["measured"] is not None and not r["quality"]), "summary": summary, "pairs": rows}
    OUT.write_text(json.dumps(out, indent=1))
    # The lab's opening case, shown beside the simulated boundary when the lab holds exactly this case.
    hero = [{k: r[k] for k in ("role", "mask", "round", "predicted", "measured", "quality")} for r in rows
            if r["job"] == "seed271" and r["measured"] is not None]
    if hero:
        spec = json.loads(PLAN.read_text())
        x = next(c["x"] for c in spec["conditions"] if c["job"] == "seed271" and any(c["x"]))
        ev = REPO / "docs" / "evidence" / "seed-271" / "boundary.json"
        ev.write_text(json.dumps({"source": "local testbed", "version": "reflow.v1", "seed": 271, "target": 95, "x": x,
                                  "pairs": hero}, indent=1))
    print(json.dumps(summary, indent=1), f"\npending {out['pending']}, invalid {out['invalid']} -> {OUT}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    if cmd == "plan":
        plan()
    elif cmd == "run":
        measure(dry=False)
        report()
    else:
        report()
