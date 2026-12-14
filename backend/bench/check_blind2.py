"""Verify blind2 inventory, timing, and raw client evidence. No runner calls or writes."""
from collections import Counter
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import json

from check_raw import check, read
from check_traces import check as traces
from manifest import DATA, split

B = Path(__file__).resolve().parents[1]
D = DATA.parent / "bench2"
R = D / "blind2-T5-b5-t95"


def main():
    if not __debug__:
        raise RuntimeError("Assertions required")
    frozen = read(D / "freeze-blind2.json")
    for name, digest in frozen["files"].items():
        p = (B if "/" in name else B / "bench") / name
        assert sha256(p.read_bytes()).hexdigest() == digest, p
    binary = sha256((B / ".tools/bin/lab.exe").read_bytes()).hexdigest()
    assert binary == frozen["labBinarySha256"] and frozen["armsMeasuredBefore"] == 0
    ws = split("blind2")
    assert frozen["jobs"] == [w.id for w in ws]
    by_id = {w.id: w for w in ws}
    sched, designs, seen, closed = {}, {}, set(), set()
    for i, w in enumerate(ws):
        seed = 1200000 + 100 * (10 * (i // 6) + i % 6) + i % 2
        assert seed == w.request["input"]["seed"]
        ens = read(D / "ensemble" / (w.id + ".json"))
        assert ens["seed"] == seed and ens["planRounds"] == list(range(201,225)) and len(ens["rounds"]) == 24
        for t in [1,2,3,4,5,101,102,103]:
            p = read(DATA / "proj" / w.id / f"r{t}.json")
            assert p["seed"] == seed + (t-1)*104729
            assert sched.setdefault(w.id, p["schedule"]) == p["schedule"]
            h = sha256(json.dumps(p["schedule"]).encode()).hexdigest()[:16]
            designs[w.id,t] = dict(orders=len(p["schedule"]), seed=p["seed"], schedule=h)
    last = datetime.fromisoformat(frozen["frozenAt"]).timestamp()
    stats, trace_stats = Counter(), Counter()
    p95_start, p95_dispatch = [], []
    for x in map(json.loads, (D / "measurements.jsonl").read_text().splitlines()):
        wid, t, m = x["workload"], x["round"], x["mask"]
        w = by_id[wid]
        path = D / "pairs" / wid / f"r{t}" / f"m{m}"
        pair = read(path / "pair.json")
        assert path not in seen and all(pair[k] == x[k] for k in ("starts","quality","wall","unitsPerMs")), path
        seen.add(path)
        order = "AB" if t%2 == w.request["input"]["seed"]%2 else "BA"
        assert x["order"] == order and pair["key"] == dict(workload=wid, round=t, mask=m, order=order,
            profile=w.profile, tailSeed=w.tail_seed, binary=binary, design=designs[wid,t]), path
        if t >= 101:
            closed.add(wid)
        else:
            assert wid not in closed, path
        stats["labels" if t >= 101 else "other"] += 1
        secs = 0
        for role in ("bc" if order == "AB" else "cb"):
            d = path / role
            s, net = check(d, sched[wid], w.request["input"]["deadline"], expected_arm=role+str(m if role=="c" else 0))
            assert net == "unix" and s["at"] == x["starts"][role] and last <= s["at"] < s["end"], d
            last = s["end"]
            secs += s["wall"]
            assert s["quality"]["ok"] == pair["quality"][role]
            assert abs(s["unitsPerMs"] - (pair["unitsPerMs"] or 0)) <= 5.01e-7
            meta = read(d / "meta.json")
            assert meta["run"] == f"bench2-{wid}-r{t}-m{m}"
            p95_start.append(meta["dispatch"]["startLagP95Us"])
            p95_dispatch.append(meta["dispatch"]["lagP95Us"])
            stats.update(arms=1, orders=len(s["success"]), failed=int(not s["quality"]["ok"]))
            if t >= 101 and wid in ("blind2-shift-1","blind2-shift-2","blind2-shift-4","blind2-bottleneck-0"):
                trace_stats.update(traces(d))
        assert abs(secs - x["wall"]) < 1e-8
    assert seen == {p.parent for p in (D/"pairs").glob("blind2-*/r*/m*/pair.json")}
    print("Verified files", len(frozen["files"]), "and lab binary")
    print(stats, "max dispatch/start p95 us", max(p95_dispatch), max(p95_start))
    print("Selected label traces", trace_stats)


if __name__ == "__main__":
    main()
