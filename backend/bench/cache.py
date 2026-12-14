"""Reveal-only stores for benchmark projections and real arm measurements.

An arm is keyed by (workload, round, role, mask). It is measured on the Go
testbed the first time any policy asks for it, after that policy has chosen;
later identical queries are offline replays of the same raw events and are
charged the full trial cost by the evaluator. Interactive API runs never use
this store.
"""

from __future__ import annotations

import gzip
import json
import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reflow import aggregate, runner  # noqa: E402
from reflow.jobs import Measured  # noqa: E402
from reflow.projection import Projection, project  # noqa: E402

from manifest import DATA, Workload  # noqa: E402

LOG = DATA / ("measurements.jsonl" if not os.environ.get("REFLOW_LANES") else f"measurements.lane{os.environ['REFLOW_LANES'][0]}.jsonl")


class ProjStore:
    def __init__(self, root: Path = DATA / "proj"):
        self.root = root
        self.mem: dict[tuple, Projection] = {}

    def get(self, w: Workload, t: int, request: dict | None = None) -> Projection:
        key = (w.id, t)
        if key in self.mem:
            return self.mem[key]
        f = self.root / w.id / f"r{t}.json"
        if f.exists():
            d = json.loads(f.read_text())
            p = Projection(t, d["seed"], d["schedule"], d["draws"], d["results"], d["ranking"], d["seconds"])
        else:
            req = request or w.request
            sched = self.get(w, 1, req).schedule if t > 1 else None
            p = project(req, t, sched)
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"seed": p.seed, "schedule": p.schedule, "draws": p.draws, "results": p.results,
                                     "ranking": p.ranking, "seconds": p.seconds}))
        self.mem[key] = p
        if len(self.mem) > 400:
            self.mem.pop(next(iter(self.mem)))
        return p


@dataclass
class Query:
    workload: str
    round: int
    mask: int
    fresh: bool


class ArmStore:
    def __init__(self, root: Path = DATA / "arms", allow_measure: bool = True):
        self.root = root
        self.allow = allow_measure
        self.measured = 0

    def dir(self, w: Workload, t: int, role: str, mask: int) -> Path:
        return self.root / w.id / f"r{t}" / f"{role}{mask}"

    def has(self, w: Workload, t: int, role: str, mask: int) -> bool:
        return (self.dir(w, t, role, mask) / "summary.json").exists()

    def arm(self, w: Workload, t: int, proj: Projection, role: str, mask: int) -> aggregate.Arm:
        d = self.dir(w, t, role, mask)
        s = d / "summary.json"
        if not s.exists():
            if not self.allow:
                raise LookupError(f"arm {w.id} r{t} {role}{mask} not measured")
            if d.exists():
                shutil.rmtree(d)
            spec = proj.arm_spec(f"bench-{w.id}-r{t}", f"{role}{mask}", mask, w.request["input"])
            t0 = time.time()
            run = runner.run_arm(spec, d, profile=w.profile, tail_seed=w.tail_seed)
            arm = aggregate.load_arm(d, proj.schedule, w.request["input"]["deadline"])
            s.write_text(json.dumps({"counts": arm.counts, "groups": arm.groups, "quality": arm.quality, "crosscheck": arm.crosscheck,
                                     "success": "".join(map(str, arm.success.tolist())), "wall": run.wall, "cpu": run.cpu_seconds,
                                     "rss": run.rss_peak, "at": t0}))
            (d / "spec.json").unlink()
            for name in ("spans.jsonl", "otel.jsonl", "orders.jsonl", "offered.jsonl", "queues.jsonl"):
                f = d / name
                if f.exists():
                    with f.open("rb") as src, gzip.open(d / (name + ".gz"), "wb", compresslevel=3) as dst:
                        shutil.copyfileobj(src, dst)
                    f.unlink()
            self.measured += 1
            with LOG.open("a") as f:
                f.write(json.dumps({"workload": w.id, "round": t, "role": role, "mask": mask, "wall": run.wall, "cpu": run.cpu_seconds,
                                    "quality": arm.quality["ok"], "at": t0}) + "\n")
            return arm
        d_ = json.loads(s.read_text())
        succ = np.frombuffer(d_["success"].encode(), dtype=np.uint8) - 48
        return aggregate.Arm(d_["counts"], succ.astype(np.int8), np.asarray(proj.schedule, dtype=np.int64), d_["quality"], d_["groups"],
                             d_["crosscheck"], d)

    def pair(self, w: Workload, t: int, mask: int, order: str, proj: Projection) -> Measured:
        roles = [("b", 0), ("c", mask)] if order == "AB" else [("c", mask), ("b", 0)]
        got = {}
        for role, m in roles:
            got[role] = self.arm(w, t, proj, role, m)
        return Measured(got["b"], got["c"], order, 0.0, 0.0, 0)

    def measure_fn(self, w: Workload, proj_of, log: list):
        def measure(t: int, mask: int, order: str, proj: Projection) -> Measured:
            fresh = not (self.has(w, t, "b", 0) and self.has(w, t, "c", mask))
            log.append(Query(w.id, t, mask, fresh))
            return self.pair(w, t, mask, order, proj)
        return measure


def order_of(w: Workload, t: int) -> str:
    first = "AB" if w.request["input"]["seed"] % 2 else "BA"
    return first if t % 2 == 1 else first[::-1]
