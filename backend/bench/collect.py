"""Measure the fixed development and validation designs used to fit and check the GP prior.

Each job tests four planned masks on rounds 1..4: an A/A (mask 0), the best
single action by simulation, the simulator's top plan, and a random
multi-action interaction. Plans depend only on the simulator and a fixed RNG.

    python backend/bench/collect.py dev val
"""

from __future__ import annotations

import json
import random
import sys
import time

from cache import ArmStore, ProjStore, order_of
from manifest import DATA, split
from reflow.config import cost


def plan(w, p1) -> list[int]:
    budget = w.request["settings"]["budget"]
    feas = [m for m in range(64) if cost(m) <= budget]
    singles = [m for m in p1.ranking if bin(m).count("1") == 1]
    rng = random.Random(f"plan:{w.id}")
    multi = [m for m in feas if bin(m).count("1") >= 2]
    masks = [0, singles[0] if singles else 0, p1.ranking[0], rng.choice(multi)]
    out = []
    for m in masks:
        while m in out:
            m = rng.choice(feas)
        out.append(m)
    return out


def main(splits: list[str]) -> None:
    projs, store = ProjStore(), ArmStore()
    design = {}
    f = DATA / "devval.json"
    if f.exists():
        design = json.loads(f.read_text())
    t0 = time.time()
    jobs = [w for s in splits for w in split(s)]
    for k, w in enumerate(jobs):
        p1 = projs.get(w, 1)
        masks = plan(w, p1)
        design[w.id] = {"split": w.split, "family": w.family, "masks": masks}
        for t, m in enumerate(masks, start=1):
            store.pair(w, t, m, order_of(w, t), projs.get(w, t))
        f.write_text(json.dumps(design, indent=1))
        el = time.time() - t0
        print(f"[{k + 1}/{len(jobs)}] {w.id} masks {masks} · {store.measured} arms measured · {el / 60:.1f} min", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
