"""Read-only check of blind2 path coverage against the original physical pair inventory.

Prints a gap ledger to stdout with --csv. No imports from the planner or evaluator.
Incomplete strategies have no efficacy estimates, even for the complete-case subset.
"""
import argparse
import csv
import json
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path

BASE = Path(__file__).resolve().parents[2] / "data" / "bench2"
OLD = BASE / "blind2-T5-b5-t95" / "results"
NEW = BASE / "offline" / "blind2"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check(ok, *context):
    if not ok:
        raise ValueError(context)


def worst(summary):
    parts = [summary, *summary["waves"]]
    return min(c["onTime"] / c["offered"] for c in parts if c["offered"])


def inventory(frozen):
    archive = BASE / "archive" / "blind2-source"
    check(read(archive / "freeze-blind2.json") == frozen, "archive manifest")
    files = read(archive / "archive.json")["files"]
    for name, digest in frozen["files"].items():
        rel = ("backend/" if "/" in name else "backend/bench/") + name
        check(files[rel] == digest, name)
    check(files["backend/.tools/bin/lab.exe"] == frozen["labBinarySha256"], "binary")
    for rel, digest in files.items():
        check(sha256((archive / rel).read_bytes()).hexdigest() == digest, rel)
    index = {}
    for line in (BASE / "measurements.jsonl").read_text().splitlines():
        record = json.loads(line)
        w, t, m = (record[k] for k in ("workload", "round", "mask"))
        if w not in frozen["jobs"]:
            continue
        key = w, t, m
        folder = BASE / "pairs" / w / f"r{t}" / f"m{m}"
        meta = read(folder / "pair.json")["key"]
        check(key not in index and meta["binary"] == frozen["labBinarySha256"], key)
        check(all(meta[k] == record[k] for k in ("workload", "round", "mask", "order")), key)
        b, c = (read(folder / role / "summary.json") for role in "bc")
        check(b["quality"]["ok"] and c["quality"]["ok"], key, "quality failure")
        index[key] = (meta["order"], b["counts"], c["counts"])
    check(len(index) == 444, "unexpected physical inventory", len(index))
    return index


def labels(index, w, m):
    return [worst(index[w, t, m][2]) for t in (101, 102, 103)]


def check_lock(w, fast, v2):
    folder = OLD.parent / "runs" / "reflow" / w / "rounds"

    def ranks(t):
        rows = read(folder / str(t) / "decision.json")["posterior"]["rows"]
        return sorted(rows, key=lambda x: (-x["utility"], -x["pPass"], x["cost"], x["mask"]))

    initial = ranks(1)
    check(fast["locked"] == initial[0]["mask"], w, "initial ranking")
    check(fast["lock"]["lockReason"] == "ensemble_rank", w)
    lock, tests = v2["lock"], v2["tests"]
    final = ranks(len(tests) + 1)
    check(lock["initialLeader"] == initial[0]["mask"], w)
    check(lock["leaderBeforeLastTest"] == ranks(len(tests))[0]["mask"], w)
    check(lock["globalLeader"]["mask"] == final[0]["mask"], w)
    for rows, key in [(initial, "pPassAtStart"), (final, "pPassAtLock")]:
        chosen = next(row for row in rows if row["mask"] == v2["locked"])
        check(lock[key] == chosen["pPass"], w, key)
    check(lock["utilityGap"] == final[0]["utility"] - chosen["utility"], w)
    qualified = []
    for row in final:
        rates = [s["W"] for s in tests if s["mask"] == row["mask"]]
        if row["mask"] == 0:
            rates.extend(s["Wbase"] for s in tests)
        if rates and min(rates) >= .95 and row["pPass"] >= .95:
            qualified.append(row["mask"])
    check(lock["eligibleMasks"] == qualified, w)
    if len(tests) < 3:
        check(qualified and qualified[0] == v2["locked"] and lock["lockReason"] == "early_stop", w)
    elif lock["leaderBeforeLastTest"] != v2["locked"] and not lock["testedBeforeLock"]:
        check(lock["lockReason"] == "unexplored_after_update", w)
    else:
        check(lock["lockReason"] == "highest_utility", w)


def check_path(index, w, seed, strategy, result):
    check(result["strategy"] == strategy and result["workload"] == w, w, strategy)
    queries = result["queries"]
    for pos, q in enumerate(queries):
        t, m = q["round"], q["mask"]
        check(1 <= t <= 5, w, strategy, "non-search query", t)
        order = "AB" if seed % 2 == t % 2 else "BA"
        key = w, t, m
        if key not in index:
            check(strategy == "guided" and pos == len(queries)-1 and q["fresh"], key)
            check(result["missing_pair"] == dict(round=t, mask=m, order=order), key)
            check(not (BASE / "pairs" / w / f"r{t}" / f"m{m}" / "pair.json").exists(), key)
            # The structured key and absence from both stores establish the gap.
            # Error text is descriptive and changed when PairMissing added order.
            check(bool(result.get("error")), key)
            check(not {"locked", "labelPass", "labels", "verdict"}.intersection(result), key)
            return
        check(index[key][0] == order and not q["fresh"], key, order)
    check("missing_pair" not in result, w, "false missing")
    steps = result["tests"] + result["confirms"]
    check(len(queries) == len(steps) <= 5, w, strategy, "path length")
    for q, step in zip(queries, steps, strict=True):
        t, m = q["round"], q["mask"]
        _, b, c = index[w, t, m]
        check((step["round"], step["mask"]) == (t, m), w, t, m)
        check(step["ok"] and step["candidate"] == c and step["baseline"] == b, w, t, m)
        check(step["W"] == worst(c) and step["Wbase"] == worst(b), w, t, m)
    lock, mask = result["lock"], result["locked"]
    check(len(result["confirms"]) == 2 and lock["lockedMask"] == mask, w)
    check(all(x["mask"] == mask for x in result["confirms"]), w, mask)
    if strategy != "v2":
        check([x["round"] for x in result["confirms"]] == [4, 5], w, strategy)
    seen = [s["round"] for s in result["tests"] if s["mask"] == mask or mask == 0]
    check(lock["validTestRounds"] == seen and lock["testedBeforeLock"] == bool(seen), w)
    observed = labels(index, w, mask)
    check(observed == result["labels"], w, strategy)
    check(sum(x >= .95 for x in observed) == result["labelPass"], w, strategy)
    if "labelValid" in result:
        check(result["labelValid"] == 3 and result["labelShare"] == result["labelPass"] / 3, w, strategy)


def audit():
    frozen = read(BASE / "freeze-blind2.json")
    jobs = frozen["jobs"]
    check(len(jobs) == len(set(jobs)) == 36, "jobs")
    index = inventory(frozen)
    gaps, counts = [], Counter()
    for w in jobs:
        filename = w + ".json"
        original = read(OLD / "reflow" / filename)
        seed = original["request"]["input"]["seed"]
        fast, v2, guided = (read(NEW / s / filename) for s in ("fast", "v2", "guided"))
        for strategy, result in (("fast", fast), ("v2", v2), ("guided", guided)):
            check_path(index, w, seed, strategy, result)
        for current, ref in [(fast, read(OLD / "ens_rank" / filename)), (v2, original)]:
            for key in ("locked", "verdict", "cost"):
                check(current[key] == ref[key], w, key)
            for key in ("tests", "confirms"):
                expected = [{k: v for k, v in s.items() if k != "predictedGain"} for s in ref[key]]
                check(current[key] == expected, w, key)
        check(not fast["tests"], w)
        check_lock(w, fast, v2)
        counts["v2Early"] += v2["lock"]["lockReason"] == "early_stop"
        counts["v2ChangedToUntested"] += v2["lock"]["lockReason"] == "unexplored_after_update"
        counts["v2BelowGlobal"] += v2["lock"]["utilityGap"] > 0
        check(guided["queries"][0]["round"] == 1 and guided["queries"][0]["mask"] == fast["locked"], w)
        counts["fastPass"] += fast["labelPass"]
        counts["fastPairs"] += len(fast["queries"])
        counts["v2Pairs"] += len(v2["queries"])
        counts["v2Pass"] += v2["labelPass"]
        counts["fastNotAll"] += fast["labelPass"] < 3
        # An in-sample ceiling only over masks that actually have three labels.
        masks = {m for job, t, m in index if job == w and t == 101}
        counts["labelledPlans"] += len(masks)
        counts["bestObservedPass"] += max(sum(x >= .95 for x in labels(index, w, m)) for m in masks)
        if "missing_pair" in guided:
            q = guided["missing_pair"]
            counts[f"missingRound{q['round']}"] += 1
            counts["missingFastNotAll"] += fast["labelPass"] < 3
            gaps.append(dict(workload=w, **q, fastMask=fast["locked"], fastLabelsPassed=fast["labelPass"]))
        elif guided["locked"] != fast["locked"]:
            counts["observedMaskChanges"] += 1
    return dict(jobs=len(jobs), physicalPairs=len(index), incomplete=len(gaps), **counts), gaps


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", action="store_true", help="print only first missing pairs")
    args = parser.parse_args()
    summary, gaps = audit()
    if args.csv:
        out = csv.DictWriter(sys.stdout, fieldnames=["workload", "round", "mask", "order", "fastMask", "fastLabelsPassed"],
                             lineterminator="\n")
        out.writeheader()
        out.writerows(gaps)
    else:
        print(json.dumps(summary, indent=2))
