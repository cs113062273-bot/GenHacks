"""Read-only independent audit. Default uses the portable exhibit, no stack, numpy or network.
--pack rebuilds the exhibit from local measurements. --replay also runs the planner with
only a redacted observation and calibration. Requires the project's Python environment.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import mean
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data/ob"
ZIP = ROOT / "docs/evidence/ob-checkout.zip"
DOC = json.loads((ROOT / "docs/ob-loop.json").read_bytes())
NAMES = ["payment-email", "catalog-currency", "shipping-payment"]
CALIB = [f"calib/r{n}" for n in (16, 20, 24, 28, 32)]
if not __debug__:
    sys.exit("Run without -O to enable all audit checks.")


def pack():
    # Whitelist fields. The published capsule contains no exception messages, addresses or order IDs
    # beyond run-local ordinals. Preserve byte-exact frozen plans (including original newlines).
    with ZipFile(ZIP, "w", ZIP_DEFLATED, compresslevel=6) as z:
        folders = CALIB.copy()
        for name in NAMES:
            for file in ("plan.json", "plan.sha256"):
                z.write(RAW / name / file, f"{name}/{file}")
            folders.append(f"{name}/observe")
            folders.extend(f"{name}/runs/{c['id']}" for c in json.loads((RAW/name/"plan.json").read_bytes())["conditions"])
        for key in folders:
            d = RAW / key
            z.write(d/"meta.json", f"{key}/meta.json")
            for typ, fields in [
                ("orders", ("i", "items", "ms", "code", "at", "start", "setup_ms")),
                ("calls", ("method", "t", "ms", "code") if "/runs/" not in key else
                 ("method", "attempts", "aborts", "code", "async", "hit", "hedged")),
            ]:
                with z.open(f"{key}/{typ}.jsonl", "w") as out, (d/f"{typ}.jsonl").open(encoding="utf8") as src:
                    for line in src:
                        r = json.loads(line)
                        sample = {k:r[k] for k in fields if k in r}
                        if "/runs/" in key and r.get("method") == "ShipOrder" and r.get("delay_ms"):
                            sample["delay_ms"] = r["delay_ms"]
                        out.write((json.dumps(sample, separators=(",",":"))+"\n").encode())


def records(z, key, kind):
    with z.open(f"{key}/{kind}.jsonl") as f:
        for line in f:
            yield json.loads(line)


def audit(z):
    target, deadline = DOC["target"], DOC["deadline_ms"]
    assert (target, deadline) == (.95, 500)
    seeds = set()
    by_run = {(r["scenario"], r["id"]): r for r in DOC["runs"]}
    assert len(by_run) == len(DOC["runs"]) == 66
    tally, by_role, mismatches = Counter(), {}, []
    errors, losses, counts, digests = [], [], {}, {}
    for d in CALIB + [f"{name}/observe" for name in NAMES]:
        meta = json.loads(z.read(d+"/meta.json"))
        seeds.add(meta["seed"])
        orders = list(records(z, d, "orders"))
        if d in CALIB:
            assert all(o["code"]=="OK" and o["ms"] <= deadline for o in orders)
            tally["calibration"] += len(orders)
    assert len(seeds) == 8
    for name in NAMES:
        data = z.read(name+"/plan.json")
        plan = json.loads(data)
        digest = sha256(data).hexdigest()
        digests[name] = digest
        assert digest == z.read(name+"/plan.sha256").decode().strip() == DOC["scenarios"][name]["sha256"]
        assert (plan["target"],plan["deadline_ms"],plan["draws"]) == (target,deadline,24)
        sc = DOC["scenarios"][name]
        for k in ("repair","plan","boundary","counterexample","fit","compare","local"):
            assert plan[k] == sc[k], (name,k)
        for c in plan["conditions"]:
            key = f"{name}/runs/{c['id']}"
            m = json.loads(z.read(key+"/meta.json"))
            r = by_run.pop((name,c["id"]))
            assert m["scenario"] == name and m["condition"] == c and m["plan_sha256"] == digest
            assert all(r[k]==v for k,v in c.items()) and m["mesh"] == r["mesh"]
            assert m["seed"] not in seeds and m["seconds"] == 40 and m["deadline"] == deadline
            seeds.add(m["seed"])
            enabled = set()
            for cfg in m["hidden"].values():
                for action, methods in cfg["policy"].items():
                    for method in methods:
                        enabled.add(("hedge" if action=="hedge_ms" else action, method))
            assert enabled == {(a["kind"],a["method"]) for i,a in enumerate(plan["actions"]) if c["mask"] & (1<<i)}
            orders = list(records(z, key, "orders"))
            assert sorted(o["i"] for o in orders) == list(range(m["load"]["orders"]))
            n, ok = [0]*3, [0]*3
            for o in orders:
                assert 1 <= len(o["items"]) <= 8
                k = (len(o["items"])-1)//3
                n[k] += 1
                ok[k] += int(o["code"]=="OK" and o["ms"] <= deadline)
                tally["setup_failed"] += int(o["code"].startswith("SETUP_"))
            assert sum(ok)==m["load"]["ok"] and n==r["measured"]["n"]
            checkout = [o for o in orders if not o["code"].startswith("SETUP_")]
            counts[name+"/"+c["id"]] = {"ok":ok, "setupFailed":len(orders)-len(checkout)}
            if len(checkout)!=len(orders):
                eligible = Counter((len(o["items"])-1)//3 for o in checkout)
                counts[name+"/"+c["id"]]["withoutSetup"] = min(ok[i]/eligible[i] for i in range(3))
            rates = [x/y for x,y in zip(ok,n)]
            assert all(math.isclose(x/y,v,abs_tol=.000050001) and round(y*v)==x for x,y,v in zip(ok,n,r["measured"]["cohorts"]))
            v, pred = min(rates), c["predicted"]
            meets, forecast = v >= target, pred["share"] >= .5
            assert v==r["measured"]["worst"] and meets==r["measured"]["pass"]
            errors.append(abs(v-pred["worst_median"]))
            losses.append((pred["share"]-meets)**2)
            tally["orders"] += sum(n)
            tally["success"] += sum(ok)
            tally["inside"] += pred["worst_p10"] <= v <= pred["worst_p90"]
            tally["inside_plus_half"] += pred["worst_p10"]-.005 <= v <= pred["worst_p90"]+.005
            tally["agree"] += forecast==meets
            tally["tie_draws"] += pred["share"]==.5
            role = by_role.setdefault(c["role"], Counter())
            role.update({"runs":1,"passed":meets,"predicted_pass":forecast,"agree":meets==forecast})
            if forecast != meets:
                k = rates.index(v)
                mismatches.append([name,c["id"],round(pred["share"]*24),k,ok[k],n[k],math.ceil(n[k]*target)-ok[k]])
            calls = 0
            for a in records(z, key, "calls"):
                calls += 1
                if a["method"]=="Charge" and a["attempts"]>1:
                    tally["retried_charge"] += 1
                    tally["too_few_aborts"] += a.get("aborts",0)<a["attempts"]-1
                    tally["two_aborts"] += a.get("aborts",0)==2
                if a["method"]=="ShipOrder" and a.get("delay_ms",0):
                    tally["delayed_ship"] += 1
            assert calls == m["mesh"]["calls"]
            tally["calls"] += calls
            tally["async_failed"] += m["mesh"]["async_failed"]
    s = DOC["summary"]
    assert not by_run and by_role==s["by_role"] and s["agree"]==tally["agree"]
    assert math.isclose(mean(errors),s["worst_mae"]) and math.isclose(mean(losses),s["brier"])
    assert math.isclose(tally["inside_plus_half"]/len(errors),s["inside_p10_p90"])
    print(json.dumps(dict(tally), indent=2))
    print("Mismatches [scenario, run, passing draws, cohort index, on time, orders, deficit]")
    for row in mismatches:
        print(row)
    print("Agreement",tally["agree"],"/",len(errors),"MAE (pp)",mean(errors)*100,"Brier",mean(losses))
    path=ZIP.with_name("ob-counts.json")
    evidence = {"plans":digests,"runs":counts}
    if args.pack:
        path.write_text(json.dumps(evidence,indent=1)+"\n",encoding="utf8")
    else:
        assert json.loads(path.read_bytes())==evidence


def replay(z):
    sys.path.insert(0, str(ROOT/"backend/ob"))
    import loop
    loop.PLANNER = 1  # the frozen plans are planner 1; planner 2 is the default for new plans
    with TemporaryDirectory() as temp:
        loop.DATA = Path(temp)
        for d in CALIB + [f"{name}/observe" for name in NAMES]:
            path = loop.DATA/d
            path.mkdir(parents=True)
            (path/"calls.jsonl").write_bytes(z.read(d+"/calls.jsonl"))
            if d in CALIB:
                (path/"orders.jsonl").write_bytes(z.read(d+"/orders.jsonl"))
            else:
                rate = json.loads(z.read(d+"/meta.json"))["rate"]
                (path/"meta.json").write_text(json.dumps({"rate":rate}))
        for name in NAMES:
            loop.plan(name)
            actual = json.loads((loop.DATA/name/"plan.json").read_bytes())
            frozen = json.loads(z.read(name+"/plan.json"))
            assert actual == frozen, [k for k in frozen if actual.get(k)!=frozen[k]]
            print(name, len(actual["conditions"]), "reproduced without injector or outcomes",flush=True)


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--pack",action="store_true")
    p.add_argument("--replay",action="store_true")
    args = p.parse_args()
    if args.pack:
        pack()
    with ZipFile(ZIP) as exhibit:
        audit(exhibit)
        if args.replay:
            replay(exhibit)
