"""Independent offline blind2 scoring. Reads archived summaries, no planner imports or measurements."""
from collections import Counter
import csv
import json
from statistics import mean
import numpy as np

from check_blind2 import D, R, read

POLICIES = ["sim_rank", "sim_rank5", "ens_rank", "reflow_v1", "reflow"]


def W(counts):
    rates = []
    for j in [None, 0, 1]:
        part = [c if j is None else c["waves"][j] for c in counts]
        n = sum(x["offered"] for x in part)
        if n:
            rates.append(sum(x["onTime"] for x in part)/n)
    return min(rates)


def paired(x, y):
    diff = np.array(x, float) - np.array(y, float)
    sample = np.random.default_rng(0).choice(diff, (10000, len(diff))).mean(axis=1)
    return dict(diff=float(diff.mean()), ci=np.percentile(sample,[2.5,97.5]).tolist(),
                wins=int((diff>0).sum()), losses=int((diff<0).sum()))


def errors(probs, shares):
    p, y = np.array(probs), np.array(shares)
    out = {"shareMSE": (p-y)**2, "brierPerLabel": (p-y)**2 + y*(1-y)}
    for eps in (1e-6, 1e-3):
        z = np.clip(p, eps, 1-eps)
        out[f"logLoss{eps}"] = -y*np.log(z) - (1-y)*np.log1p(-z)
    return out


def cost(m):
    return sum(v for j,v in enumerate([1,1,1,2,2,3]) if m >> j & 1)


def check_verdict(obj, pairs, schedule):
    """Rebuild the decision for this quality-clean archive, including block confidence bounds."""
    m = obj["locked"]
    cc = obj["confirms"]
    gains = [r["candidate"]["onTime"] - r["baseline"]["onTime"] for r in cc]
    if m and min(gains) < 0 < max(gains):
        return "inconclusive"
    if W([r["candidate"] for r in cc]) < .95:
        return "missed"

    seconds, index = np.unique(np.asarray(schedule) // 1000, return_inverse=True)
    strata = {}
    for i, sec in enumerate(seconds):
        group = 1 if 4 <= sec < 10 else 2 if 14 <= sec < 20 else 0
        strata.setdefault(group, []).append(i)
    assert set(strata) == {0, 1, 2} and len(seconds) >= 8
    # Each row stores offered, baseline on time and candidate on time for one second.
    blocks = np.array([
        np.stack([np.bincount(index)] + [
            np.bincount(index, weights=list(map(int, arm["success"]))) for arm in pair
        ], axis=1) for pair in pairs
    ])
    sizes = [len(members) for members in strata.values()]
    assert all(blocks[0, members, 0].sum() >= 30 for members in strata.values())
    rng = np.random.default_rng(0)
    n = len(pairs)
    selected = np.empty((2000, n), dtype=int)
    draws = {g: np.empty((2000, n, len(ids)), dtype=int) for g, ids in strata.items()}
    for i in range(2000):
        selected[i] = rng.integers(n, size=n)
        for j in range(n):
            for g, size in zip(strata, sizes):
                draws[g][i, j] = rng.integers(size, size=size)
    sums = {g: blocks[selected[:, :, None], np.asarray(ids)[draws[g]]].sum(axis=(1, 2))
            for g, ids in strata.items()}
    total = sum(sums.values())
    worst = np.min([a[:, 2] / a[:, 0] for a in (total, sums[1], sums[2])], axis=0)
    gain = (total[:, 2] - total[:, 1]) / total[:, 0]
    lower_w, lower_gain = np.percentile([worst, gain], 5, axis=1)
    assert lower_w == obj["stats"]["wLower95"] and lower_gain == obj["stats"]["gainLower95"]
    bad = any(W([r["candidate"]]) < .95 for r in cc + obj["tests"] if r["mask"] == m)
    if not m:
        bad |= any(W([r["baseline"]]) < .95 for r in cc)
    if bad or lower_w < .95 or (m and lower_gain <= 0):
        return "inconclusive"
    return "supported"


def main():
    if not __debug__:
        raise RuntimeError("Assertions required")
    jobs = read(D/"freeze-blind2.json")["jobs"]
    assert len(set(jobs)) == len(jobs) == 36
    events = {(x["workload"],x["round"],x["mask"]): x for x in
              map(json.loads, (D/"measurements.jsonl").read_text().splitlines())}
    seen = set()
    def pair(w,t,m):
        key = (w,t,m)
        event = events[key]
        seen.add(key)
        root = D/"pairs"/w/f"r{t}"/f"m{m}"
        b,c = [read(root/r/"summary.json") for r in "bc"]
        # Strict reproduction of this completed dataset. Never silently discard a failed pair.
        assert b["quality"]["ok"] and c["quality"]["ok"], key
        return b,c,event["wall"]

    rows, diag = [], []
    for w in jobs:
        by = {}
        schedule = read(D.parent/"bench"/"proj"/w/"r1.json")["schedule"]
        first_label = min(min(x["starts"].values()) for (job,t,m),x in events.items() if job==w and t>=101)
        for policy in POLICIES:
            result = R/"results"/policy/(w+".json")
            assert result.stat().st_mtime < first_label, (w,policy,"check original file dates")
            obj = read(result)
            m = obj["locked"]
            assert obj["cost"] == cost(m) <= 5 and obj["request"]["settings"] == {"budget":5,"target":95}
            tt,cc = obj["tests"],obj["confirms"]
            n = len(tt)+len(cc)
            expected = [4, 5] if policy in ("sim_rank", "ens_rank") else [1, 2, 3, 4, 5]
            if policy == "reflow":
                assert 3 <= n <= 5
                expected = expected[:n]
            assert [x["round"] for x in tt+cc] == expected
            assert all(x["phase"]=="test" for x in tt) and all(x["phase"]=="confirm" for x in cc)
            assert len(cc)==(5 if policy=="sim_rank5" else 2)
            assert [(x["round"],x["mask"]) for x in tt+cc]==[(q["round"],q["mask"]) for q in obj["queries"]]
            assert all(x["mask"]==m for x in cc)
            secs, net, harm, confirms = 0, [], [], []
            for x in tt+cc:
                b,c,s = pair(w,x["round"],x["mask"])
                secs += s
                assert x["ok"] and c["counts"]==x["candidate"] and b["counts"]==x["baseline"]
                flags=Counter(zip(b["success"],c["success"],strict=True))
                assert (flags["0","1"],flags["1","0"])==(x["rescued"],x["regressed"])
                if x["phase"]=="confirm":
                    confirms.append((b,c))
                    denom=len(b["success"])
                    net.append(1000*(flags["0","1"]-flags["1","0"])/denom)
                    harm.append(1000*flags["1","0"]/denom)
            labels=[W([pair(w,t,m)[1]["counts"]]) for t in (101,102,103)]
            share=sum(x>=.95 for x in labels)/3
            cw=W([x["candidate"] for x in cc])
            stop=policy=="reflow" and n<5
            assert stop==bool(obj.get("stoppedEarly"))
            if stop:
                assert obj["pPass"]>=.95 and any(x["mask"]==m or m==0 for x in tt)
            assert obj["verdict"] == check_verdict(obj, confirms, schedule), (w,policy)
            by[policy]=dict(workload=w,policy=policy,mask=m,cost=cost(m),pPass=obj.get("pPass"),
                            W101=labels[0],W102=labels[1],W103=labels[2],labelShare=share,confirmW=cw,
                            verdict=obj["verdict"],trials=n,early=stop,armMinutes=secs/60,
                            net1000=mean(net),regressed1000=mean(harm))
            rows.append(by[policy])
        v = by["reflow"]
        def snapshot(t):
            return read(R/"runs/reflow"/w/"rounds"/str(t)/"decision.json")
        def post(t):
            return {x["mask"]:x for x in snapshot(t)["posterior"]["rows"]}
        at_start, at_lock = post(1), post(v["trials"]-1)
        lead = max(at_lock,key=lambda k:at_lock[k]["utility"])
        ref = by["ens_rank"]
        assert at_start[ref["mask"]]["pPass"]==ref["pPass"]
        assert at_lock[v["mask"]]["pPass"]==v["pPass"]
        tested={0}|{snapshot(i)["mask"] for i in range(1,v["trials"]-1)}
        diag.append(dict(workload=w,ensMask=ref["mask"],ensLabels=ref["labelShare"],before=ref["pPass"],
                         after=at_lock[ref["mask"]]["pPass"],v2Mask=v["mask"],early=v["early"],
                         bestUtilityMask=lead,explored=v["mask"] in tested))
    assert set(events)==seen
    summary, losses = {}, {}
    for p in POLICIES:
        a=[x for x in rows if x["policy"]==p]
        sup=[x for x in a if x["verdict"]=="supported"]
        summary[p]=dict(labels=sum(round(3*x["labelShare"]) for x in a), all3=sum(x["labelShare"]==1 for x in a),
            confirms=sum(x["confirmW"]>=.95 for x in a), supported=len(sup),
            false=sum(x["labelShare"]<=.5 for x in sup), fragile=sum(x["labelShare"]<1 for x in sup),
            early=sum(x["early"] for x in a), pairs=sum(x["trials"] for x in a),
            **{k:mean(x[k] for x in a) for k in ("cost","net1000","regressed1000","armMinutes")})
        if a[0]["pPass"] is not None:
            losses[p]=errors([x["pPass"] for x in a],[x["labelShare"] for x in a])
            summary[p].update({k:float(v.mean()) for k,v in losses[p].items()})
            summary[p]["high"]=sum(x["pPass"]>=.9 for x in a)
            summary[p]["highMiss"]=sum(x["pPass"]>=.9 and x["labelShare"]<1 for x in a)
    def col(p,k):
        return [x[k] for x in rows if x["policy"]==p]
    comps = {p:paired(col("reflow","labelShare"),col(p,"labelShare")) for p in POLICIES[:-1]}
    comps["pairsV1"]=paired(col("reflow","trials"),col("reflow_v1","trials"))
    both = [i for i, (a,b) in enumerate(zip(col("reflow","labelShare"),col("sim_rank","labelShare"))) if a==b==1]
    paired_cost = {p:mean(col(p,"cost")[i] for i in both) for p in ("reflow","sim_rank")}
    # Post hoc diagnostic only. Hold each job's original ensemble choice and labels fixed.
    fixed = {s:errors([x[s] for x in diag],[x["ensLabels"] for x in diag]) for s in ("before","after")}
    diff = fixed["before"]["shareMSE"]-fixed["after"]["shareMSE"]
    report=dict(summary=summary,comparisons=comps, costBothAllPass=dict(n=len(both), **paired_cost),
        lossesVsV1={k:paired(l,losses["reflow_v1"][k]) for k,l in losses["reflow"].items()},
        fixedPlan={s:{k:float(v.mean()) for k,v in e.items()} for s,e in fixed.items()},
        shift4Share=float(diff[jobs.index("blind2-shift-4")]/diff.sum()),
        untested=[x["workload"] for x in diag if not x["explored"]],
        notGlobalLeader=[x["workload"] for x in diag if x["bestUtilityMask"]!=x["v2Mask"]])
    old=read(R/"analysis.json")
    lookup={(x["workload"],x["policy"]):x for x in old["rows"]}
    assert len(rows)==len(lookup)==len(old["rows"])
    for x in rows:
        prev=lookup[x["workload"],x["policy"]]
        assert x["verdict"] == prev["verdict"] and x["mask"] == prev["locked"]
        assert x["trials"] == prev["pairs"] and x["cost"] == prev["cost"] and x["pPass"] == prev["pPass"]
        assert abs(x["regressed1000"] - prev["regressed1000"]) < 1e-8
        assert x["labelShare"]==prev["labelShare"] and x["confirmW"]==prev["confirmW"]
        assert abs(x["armMinutes"]-prev["wallMin"])<1e-9 and abs(x["net1000"]-prev["rescued1000"])<1e-8
    assert comps["sim_rank"]["ci"]==old["comparisons"]["primary: reflow - sim_rank (label share)"]["ci"]
    for key,table in [("audit-results",rows),("audit-risk",diag)]:
        with (R/(key+".csv")).open("w",encoding="utf8",newline="") as f:
            out=csv.DictWriter(f,fieldnames=list(table[0]),lineterminator="\n")
            out.writeheader()
            out.writerows(table)
    (R/"audit.json").write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf8")
    print(json.dumps(report,indent=1))


if __name__=="__main__":
    main()
