"""Regenerate blind2 simulator inputs in memory. No testbed and no cache writes."""
from concurrent.futures import ThreadPoolExecutor

from check_blind2 import D, read
from manifest import DATA, split
from reflow.projection import project


def verify(w):
    first = project(w.request)
    for t in (1, 2, 3, 4, 5, 101, 102, 103):
        p = first if t == 1 else project(w.request, t, first.schedule)
        saved = read(DATA / "proj" / w.id / f"r{t}.json")
        for key in ("seed", "schedule", "draws", "results", "ranking"):
            assert getattr(p, key) == saved[key], (w.id, t, key)

    cached = read(D / "ensemble" / f"{w.id}.json")
    for t, expected in zip(range(201, 225), cached["rounds"], strict=True):
        p = project(w.request, t, first.schedule)
        actual = []
        for r in p.results:
            a, b = r["waves"]
            counts = [[r[k] - a[k] - b[k] for k in ("onTime", "offered")]]
            actual.append(counts + [[x["onTime"], x["offered"]] for x in (a, b)])
        assert actual == expected, (w.id, t, "planning counts")
    return w.id


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    with ThreadPoolExecutor(max_workers=6) as pool:
        for i, wid in enumerate(pool.map(verify, split("blind2")), 1):
            print(i, wid, flush=True)
