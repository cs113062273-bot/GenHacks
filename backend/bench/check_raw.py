"""Offline cross-check of the benchmark's raw client events. Never imports the runner."""
from pathlib import Path
import gzip
import json
from collections import Counter
from math import ceil

DATA = Path(__file__).resolve().parents[2] / "data" / "bench"


def read(p):
    return json.loads(p.read_text(encoding="utf8"))


def events(folder, kind):
    with gzip.open(folder / (kind + ".jsonl.gz"), "rt", encoding="utf8") as f:
        return sorted(map(json.loads, f), key=lambda e: e["id"])


def check(path, schedule, deadline, *, expected_arm=None):
    summary = read(path / "summary.json")
    meta = read(path / "meta.json")
    arm = expected_arm or path.name
    assert meta["arm"] == arm and meta["mask"] == int(arm[1:]), path
    records, offers = events(path, "orders"), events(path, "offered")
    groups = {k: [0, 0] for k in ("offpeak", "wave1", "wave2")}
    bits, lag, durations, starts = [], [], [], []
    good = meta["complete"]
    for i, (o, f, ms) in enumerate(zip(records, offers, schedule, strict=True)):
        assert i == o["id"] == f["id"] and f["sched"] == ms * 1000 == o["sched"], path
        assert f["dispatched"] == o["dispatched"] and o["received"] >= f["dispatched"] >= f["sched"], path
        assert f["lag"] == f["dispatched"] - f["sched"], path
        assert o["deadline"] == (ms + deadline) * 1000, path
        good &= f["sent"] and o["status"] != "transport"
        if f["sent"]:
            lag.append(f["lag"])
            if expected_arm is not None:
                assert f["start"] == o["start"] and f["dispatched"] <= o["start"] <= o["received"], path
                starts.append(o["start"] - o["sched"])
        passed = f["sent"] and o["status"] == "ok" and o["received"] <= o["deadline"]
        assert passed == o["onTime"] and (o["status"] == "ok") == o["ok"], path
        bits.append("1" if passed else "0")
        if passed:
            durations.append((o["received"] - o["sched"]) / 1000)
        key = "wave1" if 4000 <= ms < 10000 else "wave2" if 14000 <= ms < 20000 else "offpeak"
        groups[key][0] += int(passed)
        groups[key][1] += 1
    counts = summary["counts"]
    assert "".join(bits) == summary["success"] and groups == summary["groups"], path
    assert counts["onTime"] == len(durations) and counts["offered"] == len(schedule), path
    assert counts["waves"] == [dict(onTime=groups[k][0], offered=groups[k][1]) for k in ("wave1", "wave2")], path
    p95 = lambda a: sorted(a)[ceil(.95 * len(a)) - 1] if a else None
    if starts:
        assert p95(starts) == meta["dispatch"]["startLagP95Us"], path
    assert counts["p95Ms"] == p95(durations) and summary["quality"]["dispatchLag"]["p95Us"] == p95(lag), path
    assert (good and p95(lag) <= 10000) == summary["quality"]["ok"], path
    workers = read(path / "workers.json")
    assert all(w["peakBusy"] <= w["slots"] for w in workers["nodes"]), path
    assert workers["attempts"] == counts["attempts"], path
    assert sum(w["orphanUs"] for w in workers["nodes"]) / 1000 == counts["orphanMs"], path
    assert workers["ledgerKeys"] == workers["ledgerCommits"] <= len(schedule), path
    return summary, meta["network"]


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    manifest = {w["id"]: w["request"]["input"] for ws in read(DATA / "manifest.json").values() for w in ws}
    for i, schedule in enumerate(read(DATA.parent / "external/azure-3600.json")["schedules"]):
        manifest[f"ext-azure-{i}"] = dict(seed=940000 + i * 100, deadline=450, arrivals=schedule)
    logs, spans = Counter(), []
    for line in (DATA / "measurements.jsonl").read_text().splitlines():
        r = json.loads(line)
        spans.append((r["at"], r["at"] + r["wall"]))
        logs[r["workload"], r["round"], r["role"] + str(r["mask"]), r["at"], r["quality"]] += 1
    spans.sort()
    assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), "Concurrent measurements"
    seen, net, quality, bad = Counter(), Counter(), Counter(), []
    orders = 0
    roots = [DATA / "arms", *sorted((DATA / "fresh").glob("*/arms"))]
    for root in roots:
        for job in sorted(root.iterdir()):
            inp = manifest[job.name]
            schedule = read(DATA / "proj" / job.name / "r1.json")["schedule"]
            if inp["arrivals"] is not None:
                assert inp["arrivals"] == schedule
            for rd in job.iterdir():
                idx = int(rd.name[1:])
                p = read(DATA / "proj" / job.name / (rd.name + ".json"))
                assert p["schedule"] == schedule and p["seed"] == inp["seed"] + 104729 * (idx - 1), rd
                for arm in rd.iterdir():
                    s, network = check(arm, schedule, inp["deadline"])
                    net[network] += 1
                    ok = s["quality"]["ok"]
                    quality[ok] += 1
                    seen[job.name, idx, arm.name, s["at"], ok] += 1
                    orders += len(schedule)
                    if not ok:
                        bad.append([arm.relative_to(DATA).as_posix(), s["quality"]["reasons"]])
    assert seen == logs and seen, (seen - logs, logs - seen)
    report = dict(arms=seen.total(), clientRows=orders, network=net, quality=quality, failedArms=sorted(bad))
    (DATA / "audit-raw.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report)


if __name__ == "__main__":
    main()
