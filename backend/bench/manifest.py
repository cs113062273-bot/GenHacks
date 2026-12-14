"""Frozen benchmark manifest: workloads, splits and hidden regimes.

Families and parameter ranges are fixed here before any test measurement.
Splits differ in parameters (independent draws), seeds (300000 / 600000 /
900000 + 100 j), imported-spike time windows and hidden mechanisms. The hidden
profile only reaches the Go testbed; planners and analyzers never read it.
"""

from __future__ import annotations

import json
import os
import math
import random
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "bench"
SEED_BASE = {"dev": 300000, "val": 600000, "test": 900000, "ext": 940000, "fresh": 970000, "oracle": 990000, "blind2": 1200000}
FAMILIES = ("healthy", "bottleneck", "double", "transient", "shift", "infeasible")
# Hidden mechanisms by split: test includes the long tail, which dev never sees.
SHIFT = {
    "dev": ["ledger", "mixed", "ledger", "mixed"],
    "val": ["tail", "ledger"],
    "test": ["ledger", "tail", "mixed", "ledger,tail"],
    "fresh": ["tail", "mixed", "ledger"],
    "blind2": ["ledger", "tail", "mixed", "ledger,tail", "mixed,tail", "ledger,mixed"],
}
SPIKE = {"dev": (12500, 13800), "val": (20500, 22500), "test": (14500, 17500), "fresh": (5000, 8000), "blind2": (10000, 12500)}


@dataclass
class Workload:
    id: str
    split: str
    family: str
    request: dict
    profile: str  # hidden; bench-only
    tail_seed: int
    note: str

    def public(self) -> dict:
        """What a planner may see: the request only."""
        return self.request


def _poisson_spike(rng: random.Random, rate: float, surge: float, spike: int, at: int) -> list[int]:
    out, t = [], 0.0
    while True:
        r = rate * (surge if (4000 <= t < 10000 or 14000 <= t < 20000) else 1.0)
        t += rng.expovariate(r / 1000)
        if t >= 24000:
            break
        out.append(int(t))
    out += [at] * spike
    return sorted(out)


def make(split: str, family: str, j: int, budget: int = 5, target: int = 95) -> Workload:
    rng = random.Random(f"reflow:{split}:{family}:{j}")
    u = lambda a, b: rng.randint(a, b)
    seed = SEED_BASE[split] + 100 * (FAMILIES.index(family) * 10 + j)
    if split == "blind2":
        seed += j % 2  # v1 seeds were all even, so every job started plan-first; alternate the first arm order
    inp = {"seed": seed, "rate": 16, "surge": 220, "deadline": 450, "payment": 122, "stock": 45, "failure": 18, "arrivals": None}
    profile, note = "", ""
    if family == "healthy":
        inp |= dict(rate=u(8, 14), surge=u(110, 150), deadline=u(400, 600), payment=u(40, 58), stock=u(25, 38), failure=u(0, 4))
        note = "healthy A/A"
    elif family == "bottleneck":
        if j % 2 == 0:
            inp |= dict(payment=u(105, 150), stock=u(30, 45))
            note = "payment slow, retries"
        else:
            inp |= dict(stock=u(85, 125), payment=u(45, 60))
            note = "stock DB slow"
        inp |= dict(rate=u(12, 20), surge=u(180, 240), deadline=u(400, 550), failure=u(5, 15))
    elif family == "double":
        inp |= dict(payment=u(100, 140), stock=u(75, 110), rate=u(12, 18), surge=u(190, 240), failure=u(8, 18), deadline=u(420, 520))
        note = "payment and stock DB slow, second wave backlog"
    elif family == "transient":
        if j % 2 == 0:
            lo, hi = SPIKE.get(split, SPIKE["test"])
            arr = _poisson_spike(rng, u(10, 16), u(16, 22) / 10, u(120, 260), u(lo, hi))
            inp |= dict(payment=u(60, 90), stock=u(35, 55), failure=u(5, 12), arrivals=arr)
            note = f"imported spike of simultaneous orders ({len(arr)} arrivals)"
        else:
            inp |= dict(failure=u(22, 32), payment=u(55, 75), stock=u(35, 50), rate=u(12, 18), surge=u(160, 220))
            note = "intermittent failures"
    elif family == "shift":
        if j % 2 == 0:
            inp |= dict(payment=u(95, 140), stock=u(35, 50), rate=u(12, 18), surge=u(180, 230), failure=u(5, 15))
        else:
            inp |= dict(payment=u(70, 100), stock=u(60, 90), rate=u(12, 18), surge=u(180, 230), failure=u(5, 15))
        mechs = SHIFT.get(split, SHIFT["test"])
        profile = mechs[j % len(mechs)]
        note = "hidden regime shift"
    elif family == "infeasible":
        inp |= dict(rate=u(30, 40), surge=u(255, 300), payment=u(120, 160), stock=u(85, 115), failure=u(12, 20), deadline=u(350, 450))
        note = "deliberately infeasible overload"
    req = {"version": "reflow.v1", "input": inp, "settings": {"target": target, "budget": budget}, "mask": 0, "policy": "search", "trials": 5}
    return Workload(f"{split}-{family}-{j}", split, family, req, profile, seed * 7 + 3, note)


def lane(ws: list) -> list:
    """Workloads of this measurement lane (REFLOW_LANES=k/N from lanes.py); all of them when unset."""
    spec = os.environ.get("REFLOW_LANES")
    if not spec:
        return ws
    k, n = map(int, spec.split("/"))
    return ws[k::n]


def split(name: str) -> list[Workload]:
    if name == "dev":
        return [make("dev", f, j) for f in FAMILIES for j in range(4)]
    if name == "val":
        counts = {"healthy": 1, "bottleneck": 2, "double": 1, "transient": 1, "shift": 2, "infeasible": 1}
        return [make("val", f, j) for f in FAMILIES for j in range(counts[f])]
    if name == "test":
        return [make("test", f, j) for f in FAMILIES for j in range(4)]
    if name == "fresh":
        return [make("fresh", f, j) for f, j in (("bottleneck", 0), ("double", 0), ("shift", 0), ("transient", 1), ("bottleneck", 1), ("shift", 1))]
    if name == "ext":
        ext = json.loads((ROOT / "data" / "external" / "azure-3600.json").read_text())
        out = []
        for i, s in enumerate(ext["schedules"]):
            if not ext["windows"][i]["supported"]:
                continue
            inp = {"seed": SEED_BASE["ext"] + 100 * i, "rate": 16, "surge": 220, "deadline": 450, "payment": 122, "stock": 45,
                   "failure": 18, "arrivals": s}
            req = {"version": "reflow.v1", "input": inp, "settings": {"target": 95, "budget": 5}, "mask": 0, "policy": "search", "trials": 5}
            out.append(Workload(f"ext-azure-{i}", "ext", "external", req, "", 0, f"Azure 2021 window {i}, second 3600, {len(s)} arrivals"))
        return out
    if name == "blind2":
        # v2 blind split: six jobs per family, frozen with PROTOCOL-v2.md before any of its arms is measured.
        return [make("blind2", f, j) for f in FAMILIES for j in range(6)]
    if name == "oracle":
        picks = [("bottleneck", 0), ("bottleneck", 1), ("double", 0), ("transient", 1), ("shift", 0), ("healthy", 0)]
        return [make("oracle", f, j, budget=3) for f, j in picks]
    raise KeyError(name)


def check_seeds(rounds: int = 7) -> None:
    """No round-shifted seed of one job equals any seed of another job.

    Covers search rounds, v1 labels (11) and oracle rounds (21-23), v2 labels (101-103) and the
    v2 planning ensemble (201-224), which is projected but never measured.
    """
    from reflow.config import round_seed
    from reflow.ensemble import PLAN_ROUNDS

    used = list(range(1, max(rounds, 12) + 1)) + [21, 22, 23, 101, 102, 103] + list(PLAN_ROUNDS)
    seen = {}
    for name in ("dev", "val", "test", "fresh", "oracle", "blind2"):
        for w in split(name):
            for t in used:
                s = round_seed(w.request["input"]["seed"], t)
                assert seen.setdefault(s, w.id) == w.id, (s, w.id, seen[s])


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(ROOT / "backend"))
    check_seeds()
    for name in ("dev", "val", "test", "fresh", "oracle", "blind2"):
        ws = split(name)
        print(name, len(ws), [(w.id, w.profile or "-") for w in ws][:6])
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "manifest.json").write_text(json.dumps({n: [asdict(w) for w in split(n)] for n in ("dev", "val", "test", "fresh", "oracle")}, indent=1))
