"""Independent check of raw call traces on primary confirmations and round 11."""
from collections import Counter, defaultdict
import gzip
import json
from check_raw import DATA, events, read


def check(folder):
    orders = events(folder, "orders")
    stats = Counter()
    settles, commits = Counter(), set()
    spans, work, intervals = {}, {}, defaultdict(list)
    expected = read(folder / "workers.json")
    with gzip.open(folder / "spans.jsonl.gz", "rt", encoding="utf8") as src:
        for s in map(json.loads, src):
            i = s["id"]
            assert orders[i]["trace"] == s["trace"] and s["span"] not in spans, folder
            spans[s["span"]] = s
            if s["kind"] == "call":
                if s["from"] == 1:
                    stats["attempts"] += 1
                    if s["outcome"] == "accepted":
                        assert s["reply"] == "ok" and s["observed"] <= s["until"], folder
                        settles[i, s["to"]] += 1
                    if s["outcome"] == "timeout" and s["reply"] == "ok" and s["observed"] <= s["until"]:
                        stats["timerWonAgainstTimelyRead"] += 1
                continue
            n = s["node"]
            key = (i, n, s["attempt"])
            assert key not in work and s["queued"] <= s["start"] <= s["end"] <= s["responded"], folder
            work[key] = s
            if s["status"] in ("ok", "error"):
                intervals[n].extend([(s["start"], 1), (s["end"], -1)])
                stats["orphanUs"] += max(0, s["end"] - max(s["until"], s["start"]))
            if s["commit"] == "commit":
                assert n == 5 and i not in commits, folder
                commits.add(i)
    for s in spans.values():
        if s["kind"] == "call":
            child = work[s["id"], s["to"], s["attempt"]]
            assert child["parent"] == s["span"] and child["reply"] == s["reply"], folder
            assert s["issued"] <= child["arrival"] <= child["responded"] <= s["observed"], folder
            if s["outcome"] == "accepted":
                db = work[s["id"], s["to"]+2, s["attempt"]]
                assert db["status"] == "ok" and db["reply"] == "ok", folder
    for n, ev in intervals.items():
        busy = 0
        for _, d in sorted(ev):
            busy += d
            assert busy <= expected["nodes"][n]["slots"], folder
        assert busy == 0
    assert all(n == 1 for n in settles.values()) and len(commits) == expected["ledgerCommits"], folder
    for o in orders:
        i = o["id"]
        assert o["ok"] == (settles[i, 2] == settles[i, 3] == 1), folder
        if o["ok"]:
            assert i in commits, folder
    counts = read(folder / "summary.json")["counts"]
    assert stats["attempts"] == counts["attempts"] and stats["orphanUs"]/1000 == counts["orphanMs"], folder
    stats.update(arms=1, orders=len(orders), spans=len(spans))
    return stats


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    folders = set()
    for policy in ("sim_rank", "reflow"):
        for w in read(DATA / "manifest.json")["test"]:
            wid = w["id"]
            r = read(DATA / "results" / "T5-b5-t95" / policy / (wid + ".json"))
            for t in (4, 5, 11):
                root = DATA / "arms" / wid / f"r{t}"
                folders.update([root / "b0", root / f"c{r['locked']}"])
    stats = Counter()
    for path in sorted(folders):
        stats.update(check(path))
    print(stats)
