"""Closed loop on the real Online Boutique checkout path.

    python backend/ob/loop.py --data DIR calibrate        fault-free runs at five order rates
    python backend/ob/loop.py --data DIR observe  <name>  one incident run: telemetry for the planner
    python backend/ob/loop.py --data DIR plan     <name>  planner only: fit, plan, boundary, repair, predictions
    python backend/ob/loop.py --data DIR measure  <name>  harness: every planned condition on fresh rounds
    python backend/ob/loop.py [--data DIR] report [--publish]   verified predictions vs measurements
    python backend/ob/loop.py [--data DIR] posthoc        refit on the no-action runs (diagnosis only)

Without --data the commands read the historical first loop in data/ob (planner 1,
schema-1 logs). It is read-only: calibrate, observe, plan and measure need a new
experiment directory, which records its versions in experiment.json. The report
goes to DIR/report.json; --publish also writes docs/ob-loop.json.

The planner stage reads the calibration runs, the incident's calls.jsonl (method,
duration, status) and the order rate. It never reads scenarios.py or the hidden
injector settings in meta.json. Its output is frozen (hashed) before any
measurement of the conditions it predicts.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import model  # noqa: E402
import search  # noqa: E402
import spec  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
HISTORICAL = ROOT / "data" / "ob"
DATA = HISTORICAL
PLANNER = spec.PLANNER  # for new plans; a stored plan carries its own version
CAL_RATES = [16.0, 20.0, 24.0, 28.0, 32.0]
DRAWS = 24
ROUNDS = 2
HELD_OUT = 8
NAMES = ["payment-email", "catalog-currency", "shipping-payment"]


def seed_of(name: str, i: int) -> int:
    return 100_000 * (NAMES.index(name) + 1) + i


def planner_of(plan: dict) -> int:
    return plan.get("planner", 1)


def writable() -> None:
    """Refuse to add to or change the historical loop; open or check an experiment directory."""
    import measure
    if DATA.resolve() == HISTORICAL.resolve():
        raise SystemExit("data/ob holds the published first loop and is read-only; pass --data <new directory>")
    DATA.mkdir(parents=True, exist_ok=True)
    f = DATA / "experiment.json"
    want = {"planner": PLANNER, "versions": measure.versions()}
    if f.exists():
        have = json.loads(f.read_text(encoding="utf-8"))
        diff = measure._diff(have, want)
        if diff:
            raise SystemExit(f"{f} was started with other versions: {diff}")
    else:
        f.write_text(json.dumps(want, indent=1), encoding="utf-8")


def calibration() -> model.Calibration:
    return model.Calibration.from_runs([(r, DATA / "calib" / f"r{r:g}") for r in CAL_RATES])


# ---------------------------------------------------------------- harness
def calibrate() -> None:
    import measure
    writable()
    measure.run(DATA / "calib" / "warmup", faults={}, policy={}, rate=20, seed=6999, seconds=15)
    for i, r in enumerate(CAL_RATES):
        m = measure.run(DATA / "calib" / f"r{r:g}", faults={}, policy={}, rate=r, seed=7000 + i)
        print(f"calibration {r:g}/s: {m['load']}", flush=True)


def hidden(name: str) -> dict:
    from scenarios import SCENARIOS
    return SCENARIOS[name]


def observe(name: str) -> None:
    import measure
    writable()
    sc = hidden(name)
    m = measure.run(DATA / name / "observe", faults=sc["faults"], policy={}, rate=sc["rate"],
                    seed=seed_of(name, 0), meta={"scenario": name, "role": "observe"})
    print(f"observe {name}: {m['load']}")


def frozen_plan(name: str) -> tuple[dict, str]:
    plan = json.loads((DATA / name / "plan.json").read_text(encoding="utf-8"))
    frozen = hashlib.sha256((DATA / name / "plan.json").read_bytes()).hexdigest()
    if (DATA / name / "plan.sha256").read_text().strip() != frozen:
        raise SystemExit(f"{name}: plan.json changed after it was frozen")
    return plan, frozen


def condition_config(name: str, plan: dict, frozen: str, i: int) -> dict:
    """Everything a condition's run must have been measured with."""
    sc = hidden(name)
    c = plan["conditions"][i]
    acts = [spec.Action(**a) for a in plan["actions"]]
    rate, faults = spec.shift(sc["rate"], {r: {"scale": 1.0, **f} for r, f in sc["faults"].items()}, c["x"])
    return {"faults": faults, "policy": spec.policy(acts, c["mask"]), "rate": rate, "seed": seed_of(name, 1000 + i),
            "seconds": spec.SECONDS, "deadline": spec.DEADLINE_MS,
            "meta": {"scenario": name, "condition": c, "plan_sha256": frozen}}


def measure_all(name: str) -> None:
    import measure
    writable()
    plan, frozen = frozen_plan(name)
    for i, c in enumerate(plan["conditions"]):
        d = DATA / name / "runs" / c["id"]
        t0 = time.time()
        m = measure.run(d, **condition_config(name, plan, frozen, i))
        res = model.outcome(model.load_orders(d))
        print(f"[{i + 1}/{len(plan['conditions'])}] {c['id']}: worst {res['worst']:.3f} "
              f"pred share {c['predicted']['share']:.2f} ({time.time() - t0:.0f}s)", flush=True)


# ---------------------------------------------------------------- planner
def describe_mask(acts, mask) -> list[str]:
    return [a.name for a in spec.mask_actions(acts, mask)]


def plan(name: str) -> None:
    version = PLANNER
    if (DATA / name / "plan.json").exists():
        raise SystemExit(f"{DATA / name / 'plan.json'} is frozen; plan into a new --data directory")
    calib = calibration()
    obs = DATA / name / "observe"
    calls = model.load_calls(obs, version)
    rate = json.loads((obs / "meta.json").read_text(encoding="utf-8"))["rate"]
    m = model.ensemble(calib, calls, rate, DRAWS, seed=NAMES.index(name) + 1, version=version)
    point = model.fit(calls, calib, version=version)
    acts = spec.actions(model.degraded(point), {k: 3 * calib.p99(k) for k in spec.ROUTE}, version)
    o = search.Oracle(m, acts)
    masks = list(range(1 << len(acts)))
    zero = [0.0] * search.N

    def predict(mask, x):
        w = m.worst(acts, mask, x)
        out = {"share": float((w >= spec.TARGET).mean()), "worst_median": float(np.median(w)),
               "worst_p10": float(np.quantile(w, 0.1)), "worst_p90": float(np.quantile(w, 0.9))}
        if version > 1 and any(a.kind == "cache" for a in spec.mask_actions(acts, mask)):
            h = m.worst(acts, mask, x, detail="hits")
            out["cache_hits"] = {k: float(np.mean([d[k] for d in h])) for k in h[0]}
        return out

    table = [{"mask": k, "cost": spec.mask_cost(acts, k), "actions": describe_mask(acts, k), **predict(k, zero)}
             for k in masks]
    chosen = search.plan(o, masks)
    out = {**({"planner": version} if version > 1 else {}),
           "scenario": name, "rate": rate, "draws": DRAWS, "target": spec.TARGET, "deadline_ms": spec.DEADLINE_MS,
           "cohorts": [c[0] for c in spec.COHORTS],
           "factors": [{**f.__dict__, "title": spec.TITLE_V1.get(f.key, f.title)} if version == 1 else f.__dict__
                       for f in spec.FACTORS],
           "topology_check": calib.check,
           "fit": {k: {"calls": g.n, "refused": round(g.abort, 4), "slow": round(g.p, 4), "slow_calls": g.slow,
                       "extra_median_ms": float(np.interp(0.5 * g.cum[-1], g.cum, g.values)) if len(g.values) else None,
                       "open_mass": float(1 - g.cum[-1]) if len(g.cum) else None}
                   for k, g in point.items()},
           "actions": [{"kind": a.kind, "method": a.method, "param": a.param} for a in acts],
           **({"action_scope": {a.name: a.scope for a in acts},
               "unknown_outcome": {k: round(g.unknown, 4) for k, g in point.items() if g.unknown}}
              if version > 1 else {}),
           "masks": table, "plan": chosen}
    conds = []

    def cond(cid, role, x, mask):
        conds.append({"id": cid, "role": role, "x": x, "mask": mask, "actions": describe_mask(acts, mask),
                      "predicted": predict(mask, x)})

    if chosen is None:
        out["boundary"] = None
    else:
        b = search.boundary(o, chosen)
        out["boundary"] = b
        cx = b["counterexample"]["x"] if b["counterexample"] else None
        if cx:
            out["counterexample"] = spec.describe(rate, cx, version)
            out["local"] = local_check(o, chosen, cx)
        fix = search.plan(o, masks, at=cx) if cx else None
        out["repair"] = fix
        if fix is not None:
            out["repair_boundary"] = search.boundary(search.Oracle(m, acts), fix)

        out["compare"] = compare(m, acts, chosen)
        for r in range(ROUNDS):
            cond(f"incident-none-{r}", "incident baseline", zero, 0)
            cond(f"incident-plan-{r}", "plan at incident", zero, chosen)
            if fix is not None:
                cond(f"incident-repair-{r}", "repair at incident", zero, fix)
            if cx:
                cond(f"cx-plan-{r}", "plan at counterexample", cx, chosen)
                if fix is not None:
                    cond(f"cx-repair-{r}", "repair at counterexample", cx, fix)
        pts = [[v / 2 for v in p] for p in search.sobol(HELD_OUT + 1)[1:]]
        for j, p in enumerate(pts):
            p = [k / search.G for k in search.snap(p)]
            cond(f"held-{j}-plan", "held-out condition, plan", p, chosen)
            if fix is not None:
                cond(f"held-{j}-repair", "held-out condition, repair", p, fix)
    out["conditions"] = conds
    out["evals"] = o.evals
    (DATA / name).mkdir(parents=True, exist_ok=True)
    (DATA / name / "plan.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    (DATA / name / "plan.sha256").write_text(hashlib.sha256((DATA / name / "plan.json").read_bytes()).hexdigest())
    print(json.dumps({k: out.get(k) for k in ("plan", "repair", "counterexample")}),
          describe_mask(acts, chosen) if chosen is not None else None)


def local_check(o, mask, cx, steps: int = 3) -> dict:
    """One grid unit at a time along each factor around the counterexample: does a worse
    condition ever pass more draws than the better one next to it?"""
    checked = violations = 0
    for i in range(search.N):
        line = [list(cx)]
        for _ in range(steps):
            y = list(line[-1])
            if y[i] + spec.UNIT > 1 + 1e-9:
                break
            y[i] = round((y[i] + spec.UNIT) * search.G) / search.G
            line.append(y)
        for _ in range(steps):
            y = list(line[0])
            if y[i] - spec.UNIT < -1e-9:
                break
            y[i] = round((y[i] - spec.UNIT) * search.G) / search.G
            line.insert(0, y)
        for a, b in zip(line, line[1:]):
            checked += 1
            violations += o.share(mask, b) > o.share(mask, a) + 1e-9
    return {"checked": checked, "violations": violations}


def compare(m, acts, mask) -> dict:
    out = {}
    for n in (24, 48):
        fresh = lambda: search.Oracle(m, acts, limit=n)
        pick = lambda p: None if p is None else {"severity": max(p["x"]), "x": p["x"]}
        out[n] = {"reflow": pick(search.boundary(fresh(), mask)["counterexample"]),
                  "sobol": pick(search.sample(fresh(), mask, search.sobol(n))),
                  "random": [pick(search.sample(fresh(), mask, search.uniform(n, 7919 * (r + 1)))) for r in range(5)]}
    return out


# ---------------------------------------------------------------- report
def measured_hits(d: Path) -> dict[str, float]:
    by: dict[str, list[int]] = {}
    for line in (d / "calls.jsonl").read_text(encoding="utf-8").splitlines():
        if line:
            r = json.loads(line)
            h = by.setdefault(r["method"], [0, 0])
            h[0] += bool(r.get("hit"))
            h[1] += 1
    return {m: v[0] / v[1] for m, v in by.items() if v[0]}


def report(publish: bool = False) -> None:
    """Every run is verified against the frozen plan and the configuration it must have been
    measured with (manifest for new runs; seed, rate, window, deadline, injector, policy,
    condition and plan digest from meta.json for schema-1 runs) before it is counted. Missing
    runs make the report incomplete: it lists them and gives no summary."""
    import measure
    rows, scen, missing = [], {}, []
    for name in NAMES:
        p = DATA / name / "plan.json"
        if not p.exists():
            missing.append(f"{name}: no plan")
            continue
        plan, frozen = frozen_plan(name)
        sc = hidden(name)
        truth = {r: {k: f.get(k, 0.0) for k in ("delay_p", "abort_p")} for r, f in sc["faults"].items()}
        acts = [spec.Action(**a) for a in plan["actions"]]
        for i, c in enumerate(plan["conditions"]):
            d = DATA / name / "runs" / c["id"]
            cfg = condition_config(name, plan, frozen, i)
            if not (d / "meta.json").exists():
                missing.append(f"{name}/{c['id']}")
                continue
            if (d / "manifest.json").exists():
                meta = measure.verify(d, measure.manifest(**cfg))
            else:
                legacy = {"seed": cfg["seed"], "rate": cfg["rate"], "seconds": cfg["seconds"],
                          "deadline": cfg["deadline"], "hidden": measure.manifest(**cfg)["routes"], **cfg["meta"]}
                meta = measure.verify(d, legacy=legacy)
            orders = model.load_orders(d)
            row = {"scenario": name, **c, "measured": model.outcome(orders),
                   "measured_placed": model.outcome([o for o in orders if not o["code"].startswith("SETUP")]),
                   "accounting": measure.accounting(orders, cfg["deadline"]), "mesh": meta["mesh"]}
            if any(a.kind == "cache" for a in spec.mask_actions(acts, c["mask"])):
                row["measured_cache_hits"] = measured_hits(d)
            rows.append(row)
        scen[name] = {"title": sc["title"], "planner": planner_of(plan), "rate": plan["rate"], "plan": plan["plan"],
                      "repair": plan.get("repair"),
                      "plan_actions": describe_mask(acts, plan["plan"]) if plan["plan"] is not None else None,
                      "repair_actions": describe_mask(acts, plan["repair"]) if plan.get("repair") is not None else None,
                      "counterexample": plan.get("counterexample"),
                      "boundary": plan.get("boundary"), "local": plan.get("local"), "compare": plan.get("compare"),
                      "fit": plan["fit"], "truth": truth, "topology_check": plan["topology_check"], "sha256": frozen}
    doc = {"system": "Online Boutique (GoogleCloudPlatform/microservices-demo, Apache-2.0), checkout path, "
                     "seven upstream services run natively (productcatalogservice's Unix signal handler moved to a "
                     "build-tagged file so it compiles on Windows; no other source change), faults and policies "
                     "applied by a sidecar mesh between checkout and its dependencies",
           "data": str(DATA.relative_to(ROOT)) if DATA.is_relative_to(ROOT) else str(DATA),
           "target": spec.TARGET, "deadline_ms": spec.DEADLINE_MS, "complete": not missing, "missing": missing,
           "summary": summary(rows) if rows and not missing else None, "scenarios": scen, "runs": rows}
    (DATA / "report.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    if publish:
        if missing:
            raise SystemExit(f"incomplete, not published: {missing}")
        (ROOT / "docs" / "ob-loop.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    print(json.dumps(doc["summary"], indent=1) if doc["summary"] else f"incomplete: {missing}")


def summary(rows: list[dict]) -> dict:
    pred = [r["predicted"]["share"] >= 0.5 for r in rows]
    meas = [r["measured"]["pass"] for r in rows]
    inside = lambda pad: sum(r["predicted"]["worst_p10"] - pad <= r["measured"]["worst"] <= r["predicted"]["worst_p90"] + pad
                             for r in rows)
    by_role: dict[str, dict] = {}
    for r, pp, mm in zip(rows, pred, meas):
        g = by_role.setdefault(r["role"], {"runs": 0, "passed": 0, "predicted_pass": 0, "agree": 0})
        g["runs"] += 1
        g["passed"] += mm
        g["predicted_pass"] += pp
        g["agree"] += pp == mm
    acc = [r["accounting"] for r in rows]
    return {"runs": len(rows), "agree": sum(p == m for p, m in zip(pred, meas)),
            "predicted_pass_measured_fail": sum(p and not m for p, m in zip(pred, meas)),
            "predicted_fail_measured_pass": sum(m and not p for p, m in zip(pred, meas)),
            "brier": float(np.mean([(r["predicted"]["share"] - r["measured"]["pass"]) ** 2 for r in rows])),
            "worst_mae": float(np.mean([abs(r["predicted"]["worst_median"] - r["measured"]["worst"]) for r in rows])),
            "inside_p10_p90": inside(0.0), "inside_p10_p90_widened_0_5pt": inside(0.005),
            "runs_with_setup_failures": sum(a["setup_failed"] > 0 for a in acc),
            "setup_failed_orders": sum(a["setup_failed"] for a in acc),
            "verdict_changes_without_setup_failures": sum(r["measured"]["pass"] != r["measured_placed"]["pass"] for r in rows),
            "by_role": by_role}


# ---------------------------------------------------------------- post hoc
def posthoc(publish: bool = False) -> None:
    """After all runs: refit each incident on its two measured no-action runs (independent seeds) and
    predict the frozen plan again. Diagnoses how much of a miss comes from the single observation.
    Never changes plan.json or any measured number."""
    doc = json.loads((DATA / "report.json").read_text(encoding="utf-8"))
    calib = calibration()
    for name, sc in doc["scenarios"].items():
        plan = json.loads((DATA / name / "plan.json").read_text(encoding="utf-8"))
        acts = [spec.Action(**a) for a in plan["actions"]]
        version = planner_of(plan)
        rows = []
        for src in ["observe"] + [f"runs/incident-none-{r}" for r in range(ROUNDS)]:
            calls = model.load_calls(DATA / name / src, version)
            m = model.ensemble(calib, calls, plan["rate"], DRAWS, seed=NAMES.index(name) + 1, version=version)
            w = m.worst(acts, plan["plan"], [0.0] * search.N)
            rows.append({"fit_from": src, "share": float((w >= spec.TARGET).mean()), "worst_median": float(np.median(w)),
                         "worst_p10": float(np.quantile(w, 0.1)), "worst_p90": float(np.quantile(w, 0.9))})
        sc["posthoc_refit"] = rows
    (DATA / "report.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    if publish:
        (ROOT / "docs" / "ob-loop.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    for n, sc in doc["scenarios"].items():
        print(n, [(r["fit_from"], round(r["share"] * DRAWS), round(r["worst_median"], 3)) for r in sc["posthoc_refit"]])


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, help="experiment directory (default: the read-only historical data/ob)")
    ap.add_argument("cmd", choices=["calibrate", "observe", "plan", "measure", "report", "posthoc"])
    ap.add_argument("name", nargs="?")
    ap.add_argument("--publish", action="store_true", help="report/posthoc: also write docs/ob-loop.json")
    args = ap.parse_args()
    if args.data:
        DATA = args.data.resolve()
    if args.cmd in ("observe", "plan", "measure") and args.name not in NAMES:
        ap.error(f"name must be one of {NAMES}")
    {"calibrate": lambda: calibrate(), "observe": lambda: observe(args.name), "plan": lambda: plan(args.name),
     "measure": lambda: measure_all(args.name), "report": lambda: report(args.publish),
     "posthoc": lambda: posthoc(args.publish)}[args.cmd]()
