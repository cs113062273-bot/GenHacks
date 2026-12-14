"""Offline analysis. No runner imports, no measurement and no update of frozen results.

Default: summarize the private fresh stores. --all also checks every frozen
comparison against its original analysis, and calculates oracle regret.
"""
from collections import Counter
from functools import lru_cache
from pathlib import Path
from statistics import mean
import argparse
import csv
import json
import numpy as np

D = Path(__file__).resolve().parents[2] / "data" / "bench"
TAG = "T5-b5-t95"
BASE = "unchanged retry1 sim_rank best_single greedy stress_greedy queue_wait crisp uniform br_ts gp_ei surrogate".split()
ABL = "abl_unpaired abl_nopairwise abl_noprojection abl_nofeatures abl_nogroups abl_exploit abl_untrained abl_noshared".split()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(name, value):
    path = D / name
    path.write_text(json.dumps(value, indent=1, allow_nan=False) + "\n", encoding="utf-8")
    print(path)


@lru_cache(maxsize=4096)
def arm(root, wid, t, role):
    return read(root / wid / f"r{t}" / role / "summary.json")


def cost(mask):
    return sum(c for i, c in enumerate([1, 1, 1, 2, 2, 3]) if mask & (1 << i))


def worst(counts):
    rates = []
    for j in range(3):
        parts = [v if j == 0 else v["waves"][j - 1] for v in counts]
        n = sum(v["offered"] for v in parts)
        if n:
            rates.append(sum(v["onTime"] for v in parts) / n)
    return min(rates)


def row(directory, root, policy, w, tag, private):
    wid = w["id"]
    path = directory / policy / (wid + ".json")
    r = read(path)
    if "error" in r or not r.get("confirms"):
        raise ValueError(f"Unscorable job, keep in denominator and review: {path}")
    req, mask = r["request"], r["locked"]
    st, T = req["settings"], req["trials"]
    tau = st["target"] / 100
    assert tag == f"T{T}-b{st['budget']}-t{st['target']}", path
    assert r["workload"] == wid and r["policy"] == policy and req["input"] == w["request"]["input"], path
    assert 0 <= mask < 64 and cost(mask) == r["cost"] <= st["budget"], path
    C = 1 if T <= 4 else 2 if T <= 8 else 3
    ts, cs = r["tests"], r["confirms"]
    assert [x["round"] for x in cs] == list(range(T-C+1, T+1)), path
    assert all(x["mask"] == mask for x in cs), path
    assert [x["round"] for x in ts] == ([] if policy in BASE[:6] else list(range(1, T-C+1))), path
    assert [(x["round"], x["mask"]) for x in ts + cs] == [(x["round"], x["mask"]) for x in r["queries"]], path
    if private:
        assert r["fresh"] and all(q["fresh"] for q in r["queries"]) and r["armsMeasured"] == 2 * (len(cs + ts) + 1), path
    bad, reversed_order, wall = [], [], 0.
    for x in ts + cs:
        t, m = x["round"], x["mask"]
        assert 0 <= m < 64 and cost(m) <= st["budget"], path
        b, c = arm(root, wid, t, "b0"), arm(root, wid, t, f"c{m}")
        if (b["at"] < c["at"]) != ((req["input"]["seed"] + t) % 2 == 0):
            reversed_order.append(t)
        assert b["counts"] == x["baseline"] and c["counts"] == x["candidate"], path
        assert c["groups"] == x["groupsCand"] and b["groups"] == x["groupsBase"], path
        flags = Counter(zip(b["success"], c["success"], strict=True))
        assert flags["0", "1"] == x["rescued"] and flags["1", "0"] == x["regressed"], path
        assert x["ok"] == (b["quality"]["ok"] and c["quality"]["ok"]), path
        if not x["ok"]:
            bad.append(t)
        wall += b["wall"] + c["wall"]
    lb, lc = arm(root, wid, 11, "b0"), arm(root, wid, 11, f"c{mask}")
    quality = [lb["quality"]["ok"], lc["quality"]["ok"]]
    if private:
        assert r["label"] == dict(quality=quality, base=lb["counts"], cand=lc["counts"], groupsCand=lc["groups"]), path
    W, label = worst([x["candidate"] for x in cs]), worst([lc["counts"]])
    assert abs(W - r["stats"]["worst"]) < 1e-12, path
    clean = all(x["ok"] for x in cs)
    if r["verdict"] == "supported":
        assert clean and all(worst([x["candidate"]]) >= tau for x in cs), path
    return dict(workload=wid, seed=req["input"]["seed"], mask=mask, cost=cost(mask),
                W=W, passed=W >= tau, verdict=r["verdict"], invalidRounds=bad,
                confirmOK=clean, labelW=label, labelPass=label >= tau, labelArmOK=quality,
                pairs=len(ts+cs), chargedMinutes=wall/60, orderMismatch=reversed_order,
                net1000=mean(1000*(x["rescued"]-x["regressed"])/x["baseline"]["offered"] for x in cs),
                regressed1000=mean(1000*x["regressed"]/x["baseline"]["offered"] for x in cs))


def summarize(rows):
    passed = [r for r in rows if r["passed"]]
    supported = [r for r in rows if r["verdict"] == "supported"]
    return dict(n=len(rows), passes=len(passed), supported=len(supported),
                falseSupported=[r["workload"] for r in supported if not r["labelPass"]],
                labelPasses=sum(r["labelPass"] for r in rows),
                invalidConfirmation=[r["workload"] for r in rows if not r["confirmOK"]],
                invalidLabel=[r["workload"] for r in rows if not all(r["labelArmOK"])],
                meanCost=mean(r["cost"] for r in rows), passCost=mean(r["cost"] for r in passed) if passed else None,
                net1000=mean(r["net1000"] for r in rows), regressed1000=mean(r["regressed1000"] for r in rows),
                pairs=sum(r["pairs"] for r in rows), orderMismatch=sum(len(r["orderMismatch"]) for r in rows),
                wallMinutes=mean(r["chargedMinutes"] for r in rows))


def compare(a, b):
    pairs = list(zip(a, b, strict=True))
    assert pairs and all(x["workload"] == y["workload"] for x, y in pairs)
    clean = [(x, y) for x, y in pairs if x["confirmOK"] and y["confirmOK"]]
    d = [x["passed"] - y["passed"] for x, y in pairs]
    samples = np.random.default_rng(0).choice(d, (10000, len(d))).mean(axis=1)
    return dict(difference=mean(d), ci95=np.quantile(samples, [.025, .975]).tolist(),
                discordant=[x["workload"] for x, y in pairs if x["passed"] != y["passed"]],
                samePlan=sum(x["mask"] == y["mask"] for x, y in pairs),
                sensitivityOnly=dict(n=len(clean), reflow=sum(x["passed"] for x, _ in clean),
                                     baseline=sum(y["passed"] for _, y in clean)))


def fresh(manifest, baseline):
    folder = D / "fresh"
    if baseline == "auto":
        found = [p for p in BASE if (folder / p).is_dir()]
        if len(found) != 1:
            raise ValueError("Specify --baseline for exactly one measured comparator")
        baseline = found[0]
    names = ["reflow", baseline]
    rows = {p: [row(folder, folder / p / "arms", p, w, TAG, True)
                for w in sorted(manifest["fresh"], key=lambda x: x["id"])] for p in names}
    table = {p: summarize(rows[p]) for p in names}
    comparison = compare(*rows.values())
    print("Fresh confirmation passes", {p: table[p]["passes"] for p in names},
          "round 11 label passes", {p: table[p]["labelPasses"] for p in names}, comparison)
    save("analysis-fresh-" + TAG + ".json", dict(tag=TAG, split="fresh", baseline=baseline, table=table,
         comparison=comparison, rows=rows, note="All jobs retained. Quality sensitivity is exploratory."))


def oracle_regret(rows):
    oracle = read(D / "oracle-b3.json")
    assert {s["workload"] for s in oracle} == {r["workload"] for r in rows["reflow"]}
    regret = {k: [] for k in rows}
    for job in oracle:
        wid = job["workload"]
        values = {}
        for m in range(64):
            if cost(m) > 3:
                continue
            values[m] = []
            for t in [21, 22, 23]:
                c = arm(D / "arms", wid, t, f"c{m}")["counts"]
                w, q = worst([c]), c["onTime"]/c["offered"]
                values[m].append(2*(w >= .95) + w + .2*q - .015*cost(m) - 2*max(0, .95-w))
            assert abs(mean(values[m]) - job["plans"][str(m)]["meanU"]) < 1e-12
        best = max(mean(x) for x in values.values())
        for k, rr in rows.items():
            mask = next(r["mask"] for r in rr if r["workload"] == wid)
            regret[k].append(best - mean(values[mask]))
    return {k: mean(v) for k, v in regret.items()}


def full(manifest):
    ext = read(D.parent / "external/azure-3600.json")
    manifest["ext"] = [dict(id=f"ext-azure-{i}", request=dict(input=dict(seed=940000+100*i, rate=16, surge=220,
                        deadline=450, payment=122, stock=45, failure=18, arrivals=arr)))
                       for i, arr in enumerate(ext["schedules"]) if ext["windows"][i]["supported"]]
    tags = [TAG, "T3-b5-t95", "T8-b5-t95", "T5-b1-t95", "T5-b3-t95", "T5-b10-t95", "T5-b5-t90", "T5-b5-t99"]
    output = {}
    for split, tag in [("test", t) for t in tags] + [("oracle", "T5-b3-t95"), ("ext", TAG)]:
        expected = ["reflow", *BASE]
        if split == "ext":
            expected = expected[:7]
        elif split == "test":
            expected = expected + ABL if tag == TAG else ["reflow", "sim_rank", "greedy", "best_single", "unchanged"]
        orig = read(D / f"analysis-{split}-{tag}.json")
        assert set(expected) == set(orig["table"]), (split, tag)
        ws = sorted(manifest[split], key=lambda w: w["id"])
        rows = {p: [row(D / "results" / tag, D / "arms", p, w, tag, False) for w in ws] for p in expected}
        table = {p: summarize(rr) for p, rr in rows.items()}
        comparison = compare(rows["reflow"], rows["sim_rank"])
        assert comparison["ci95"] == orig["comparisons"]["sim_rank"]["pass"]["ci"]
        for p, rr in rows.items():
            old = orig["table"][p]
            assert table[p]["n"] == old["jobs"] and table[p]["passes"] == old["passes"]
            for k, key in [("meanCost","meanCost"), ("wallMinutes","wallMinutesMean"),
                           ("net1000","rescuedPer1000"), ("regressed1000","regressedPer1000")]:
                assert abs(table[p][k] - old[key]) < 1e-9, (p, tag, k)
            oldrows = {r["workload"]: r for r in orig["rows"][p]}
            for x in rr:
                prior = oldrows[x["workload"]]
                assert x["W"] == prior["confirmW"] and x["labelW"] == prior["label"]["W"]
        group = dict(table=table, comparison=comparison, rows=rows)
        if split == "oracle":
            group["regret"] = oracle_regret(rows)
        output[split + "-" + tag] = group
        print(split, tag, table["reflow"]["passes"], table["sim_rank"]["passes"], comparison)
    save("audit-comparisons.json", output)
    # Small, shareable evidence table, excluding trace IDs, machine paths and arrivals.
    output["fresh-" + TAG] = read(D / ("analysis-fresh-" + TAG + ".json"))
    with (D / "audit-results.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = None
        for scenario, group in output.items():
            for method, rows in group["rows"].items():
                for r in rows:
                    if writer is None:
                        writer = csv.DictWriter(stream, fieldnames=["scenario", "policy", *r])
                        writer.writeheader()
                    writer.writerow(dict(scenario=scenario, policy=method, **r))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", default="auto", choices=["auto", *BASE])
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()
    manifest = read(D / "manifest.json")
    fresh(manifest, args.baseline)
    if args.all:
        full(manifest)
