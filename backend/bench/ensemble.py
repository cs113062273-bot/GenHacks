"""Planning ensemble: simulator cohort counts of every plan on K reserved, never-measured seeds.

Round numbers PLAN_ROUNDS feed config.round_seed like measured rounds do, but no arm is ever run on
them, so the ensemble describes how a plan behaves across exogenous draws without touching any
confirmation or label draw. Only cohort counts are kept (the draws are not needed for planning).

    python backend/bench/ensemble.py dev val test oracle
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reflow.projection import GROUPS, project  # noqa: E402
from reflow.ensemble import PLAN_ROUNDS  # noqa: E402

from manifest import DATA  # noqa: E402

ROOT = DATA.parent / "bench2" / "ensemble"


def counts(proj) -> list:
    """(64, 3, 2) successes and offered per exclusive cohort, every mask."""
    out = []
    for m in range(64):
        g = proj.group_counts(m)
        out.append([list(g[c]) for c in GROUPS])
    return out


def get(w, k: int = len(PLAN_ROUNDS)) -> np.ndarray:
    """(K, 64, 3, 2) int array for workload w, cached on disk."""
    f = ROOT / f"{w.id}.json"
    have = json.loads(f.read_text()) if f.exists() else {}
    if have.get("seed") != w.request["input"]["seed"] or len(have.get("rounds", [])) < k:
        first = project(w.request, 1)
        rounds = [counts(project(w.request, t, first.schedule)) for t in PLAN_ROUNDS[:k]]
        have = {"seed": w.request["input"]["seed"], "rounds": rounds, "planRounds": PLAN_ROUNDS[:k]}
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(have))
    return np.asarray(have["rounds"][:k], dtype=np.int64)


def _one(wid: str) -> str:
    from manifest import split

    name = wid.split("-")[0]
    w = next(x for x in split(name) if x.id == wid)
    get(w)
    return wid


if __name__ == "__main__":
    # Simulation only (no arm runs): safe to parallelise, but never while arms are being measured.
    import time
    from concurrent.futures import ProcessPoolExecutor

    from manifest import split

    ids = [w.id for name in sys.argv[1:] for w in split(name)]
    t0 = time.time()
    with ProcessPoolExecutor(6) as ex:
        for k, wid in enumerate(ex.map(_one, ids), 1):
            print(f"[{k}/{len(ids)}] {wid} {time.time() - t0:.0f} s", flush=True)
