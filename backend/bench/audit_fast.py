"""Offline verification of two complete, quality-clean product runs at target 95.

Usage: python backend/bench/audit_fast.py SEARCH_RUN_DIRECTORY FAST_RUN_DIRECTORY
Reads raw events and pre-measurement decisions. No runner or planner calls.
"""
import argparse
import json
from math import ceil
from pathlib import Path

from audit_blind2 import W, check_verdict
from check_raw import read


def events(folder, name):
    lines = (folder / f"{name}.jsonl").read_text(encoding="utf8").splitlines()
    return sorted(map(json.loads, lines), key=lambda row: row["id"])


def check_arm(folder, role, job, trial, t, schedule):
    spec, meta = read(folder / "spec.json"), read(folder / "meta.json")
    assert spec["run"] == meta["run"] == f"{job['id']}-r{t}"
    assert spec["mask"] == meta["mask"] == (0 if role == "baseline" else trial["mask"])
    assert spec["arm"] == meta["arm"] == role
    assert spec["schedule"] == schedule
    for key in ("deadline", "payment", "stock", "failure"):
        assert spec[key] == job["request"]["input"][key]
    assert meta["complete"] and meta["drainUs"] <= meta["drainLimitUs"]
    offered, orders = events(folder, "offered"), events(folder, "orders")
    bits, lags, starts = [], [], []
    for i, (f, o, ms) in enumerate(zip(offered, orders, schedule, strict=True)):
        assert f["id"] == o["id"] == i and f["sched"] == o["sched"] == ms * 1000
        assert f["sent"] and f["dispatched"] == o["dispatched"] and f["start"] == o["start"]
        assert o["sched"] <= o["dispatched"] <= o["start"] <= o["received"]
        assert o["deadline"] == (ms + spec["deadline"]) * 1000 and o["status"] != "transport"
        ok = o["status"] == "ok" and o["received"] <= o["deadline"]
        assert ok == o["onTime"]
        bits.append(int(ok))
        lags.append(o["dispatched"] - o["sched"])
        starts.append(o["start"] - o["sched"])
    k = ceil(.95 * len(schedule)) - 1
    assert sorted(lags)[k] == meta["dispatch"]["lagP95Us"] <= 10000
    assert sorted(starts)[k] == meta["dispatch"]["startLagP95Us"]
    counts = trial[role]
    assert sum(bits) == counts["onTime"] and len(bits) == counts["offered"]
    for start, wave in zip((4000, 14000), counts["waves"], strict=True):
        group = [v for v, ms in zip(bits, schedule) if start <= ms < start + 6000]
        assert wave == {"offered": len(group), "onTime": sum(group)}
    return {"success": bits}


def verify(root, policy):
    job = read(root / "job.json")
    request = job["request"]
    assert job["status"] == "completed" and request["policy"] == policy
    assert request["settings"]["target"] == 95 and request["trials"] == 5
    assert read(root / "request.json") == request
    lock = read(root / "lock.json")
    decision = read(root / "decision.json")
    assert decision["mask"] == job["decision"]["mask"] == lock["lockedMask"]
    assert decision["verdict"] == job["decision"]["verdict"]
    assert lock["requestedMask"] == request["mask"]
    manifest = read(root / "manifest.json")
    assert manifest["strategy"] == ("fast" if policy == "fast" else "v2")
    assert manifest["risk"]["planRounds"] == list(range(201, 225))
    schedule = read(root / "projection/round-1.json")["schedule"]
    times = sorted(int(d.name) for d in (root / "rounds").iterdir() if d.is_dir())
    if policy == "fast":
        assert times == [4, 5] and lock["lockReason"] == "ensemble_rank"
        assert not lock["validTestRounds"] and not lock["testedBeforeLock"]
        assert lock["initialLeader"] == lock["lockedMask"]
    else:
        assert 3 <= len(times) <= 5 and times == list(range(1, len(times) + 1))
    confirms, tests, pairs = [], [], []
    frozen, initial = None, None
    for i, (t, trial) in enumerate(zip(times, job["trials"], strict=True), 1):
        folder = root / "rounds" / str(t)
        d, a = read(folder / "decision.json"), read(folder / "analysis.json")
        assert d["round"] == t and trial["index"] == i
        assert trial["mask"] == d["mask"] == a["mask"] and trial["reason"] == d["reason"]
        assert trial["phase"] == d["phase"] == ("confirm" if t in times[-2:] else "test")
        assert a["order"] == ("AB" if request["input"]["seed"] % 2 == t % 2 else "BA")
        assert all(a["quality"][role]["ok"] for role in ("baseline", "candidate"))
        pair = [check_arm(root / "arms" / f"r{t}-{role}", role, job, trial, t, schedule)
                for role in ("baseline", "candidate")]
        flags = list(zip(pair[0]["success"], pair[1]["success"]))
        assert (flags.count((0, 1)), flags.count((1, 0))) == (trial["rescued"], trial["regressed"])
        if initial is None:
            initial = d["posterior"]
            assert d["observations"] == 0
        if d["phase"] == "test":
            tests.append(trial)
            continue
        assert d["mask"] == lock["lockedMask"]
        if frozen is None:
            assert d["lockContext"] == lock
            frozen = d
        assert d["posterior"] == frozen["posterior"] and d["residuals"] == frozen["residuals"]
        confirms.append(trial)
        pairs.append(pair)
        assert f"Confirmation {len(confirms)} of 2" in trial["reason"]
    for tab, field in [(initial, "pPassAtStart"), (frozen["posterior"], "pPassAtLock")]:
        row = next(r for r in tab["rows"] if r["mask"] == lock["lockedMask"])
        assert row["pPass"] == lock[field]
    # The independent block resampler below is specialized to the 95% target.
    # When locking no change, every measured incident arm also tests that choice.
    evidence = list(tests)
    if lock["lockedMask"] == 0:
        evidence.extend(dict(mask=0, candidate=x["baseline"]) for x in tests)
    obj = dict(locked=lock["lockedMask"], confirms=confirms, tests=evidence, stats=decision["stats"])
    actual = check_verdict(obj, pairs, schedule)
    assert actual == decision["verdict"]
    assert W([x["candidate"] for x in confirms]) == decision["stats"]["worst"]
    return dict(run=job["id"], policy=policy, mask=lock["lockedMask"], trials=len(times),
                confirmationRounds=times[-2:], orderRecords=2 * len(times) * len(schedule),
                pPassAtLock=lock["pPassAtLock"], pooledW=decision["stats"]["worst"],
                wLower95=decision["stats"].get("wLower95"), verdict=actual,
                confirmationOnlyDiagnostic=check_verdict(dict(obj, tests=[]), pairs, schedule)), initial


def compare(search, fast):
    a, b = read(search / "request.json"), read(fast / "request.json")
    assert dict(a, policy="fast") == b
    results, priors = zip(verify(search, "search"), verify(fast, "fast"))
    assert priors[0] == priors[1]
    same_rounds = results[0]["confirmationRounds"] == results[1]["confirmationRounds"]
    same_plan = results[0]["mask"] == results[1]["mask"]
    if same_rounds and same_plan:
        for t in (4, 5):
            for role in ("baseline", "candidate"):
                rel = Path("arms") / f"r{t}-{role}" / "spec.json"
                x, y = read(search / rel), read(fast / rel)
                assert x.pop("run") != y.pop("run") and x == y
    return dict(reports=results, sameConfirmationInputs=same_rounds and same_plan)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("search", type=Path)
    parser.add_argument("fast", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.search, args.fast), indent=2, allow_nan=False))
