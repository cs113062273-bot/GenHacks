"""Pair-level reveal-only store for the v2 benchmark.

The unit is a whole trial: (workload, round, mask) measured as one baseline arm and one candidate
arm, back to back, in the protocol's A/B order for that round. Nothing is shared between pairs (the
v1 store reused one baseline arm for every candidate of a round, so the physical order of many pairs
differed from the protocol). A stored pair is only reused when its key matches: testbed binary,
hidden profile, tail seed, order, and the round's design (seed and schedule hash). In the mixed regime
the first arm calibrates the JSON work rate and the second arm runs at that same rate, so both arms
execute the same work for the same demand.

Later identical queries by another policy are offline replays of the same raw events and are charged
the full trial cost by the evaluator. Interactive API runs never use this store.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import sys
import time
from functools import lru_cache
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reflow import aggregate, runner  # noqa: E402
from reflow.config import LAB  # noqa: E402
from reflow.jobs import Measured  # noqa: E402
from reflow.projection import Projection  # noqa: E402

from manifest import DATA, Workload  # noqa: E402

ROOT2 = DATA.parent / "bench2"
LOG = ROOT2 / "measurements.jsonl"


@lru_cache(maxsize=1)
def binary_sha() -> str:
    return hashlib.sha256(Path(LAB).read_bytes()).hexdigest()


def design_key(proj: Projection) -> dict:
    h = hashlib.sha256(json.dumps(proj.schedule).encode()).hexdigest()[:16]
    return {"seed": proj.seed, "orders": len(proj.schedule), "schedule": h}


def order_of(w: Workload, t: int) -> str:
    first = "AB" if w.request["input"]["seed"] % 2 else "BA"
    return first if t % 2 == 1 else first[::-1]


class PairMissing(LookupError):
    """No stored pair matches (workload, round, mask, order, design) and measuring is not allowed."""


class PairStore:
    def __init__(self, root: Path = ROOT2 / "pairs", allow_measure: bool = True):
        self.root = root
        self.allow = allow_measure
        self.measured = 0  # pairs measured in this process
        self._archive_sha = None

    @classmethod
    def blind2_archive(cls):
        """Reproduce the frozen run with its original binary identity. Never execute a new arm."""
        frozen = json.loads((ROOT2 / "freeze-blind2.json").read_text())
        digest = frozen["labBinarySha256"]
        if frozen["split"] != "blind2" or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("Invalid blind2 freeze record")
        store = cls(allow_measure=False)
        store._archive_sha = digest
        return store

    def dir(self, w: Workload, t: int, mask: int) -> Path:
        return self.root / w.id / f"r{t}" / f"m{mask}"

    def key(self, w: Workload, t: int, mask: int, order: str, proj: Projection) -> dict:
        return {"workload": w.id, "round": t, "mask": mask, "order": order, "profile": w.profile, "tailSeed": w.tail_seed,
                "binary": self._archive_sha or binary_sha(), "design": design_key(proj)}

    def has(self, w: Workload, t: int, mask: int, order: str, proj: Projection) -> bool:
        f = self.dir(w, t, mask) / "pair.json"
        return f.exists() and json.loads(f.read_text())["key"] == self.key(w, t, mask, order, proj)

    def _load(self, d: Path, role: str, proj: Projection, deadline: int) -> aggregate.Arm:
        s = json.loads((d / role / "summary.json").read_text())
        succ = np.frombuffer(s["success"].encode(), dtype=np.uint8) - 48
        return aggregate.Arm(s["counts"], succ.astype(np.int8), np.asarray(proj.schedule, dtype=np.int64), s["quality"], s["groups"],
                             s["crosscheck"], d / role)

    def _run(self, w: Workload, t: int, mask: int, role: str, d: Path, proj: Projection, units: float | None):
        m = 0 if role == "b" else mask
        spec = proj.arm_spec(f"bench2-{w.id}-r{t}-m{mask}", f"{role}{m}", m, w.request["input"])
        t0 = time.time()
        run = runner.run_arm(spec, d / role, profile=w.profile, tail_seed=w.tail_seed, units=units)
        arm = aggregate.load_arm(d / role, proj.schedule, w.request["input"]["deadline"])
        workers = json.loads((d / role / "workers.json").read_text())
        (d / role / "summary.json").write_text(json.dumps({
            "counts": arm.counts, "groups": arm.groups, "quality": arm.quality, "crosscheck": arm.crosscheck,
            "success": "".join(map(str, arm.success.tolist())), "wall": run.wall, "cpu": run.cpu_seconds, "rss": run.rss_peak,
            "at": t0, "end": time.time(), "unitsPerMs": workers.get("mixedUnitsPerMs")}))
        (d / role / "spec.json").unlink()
        for name in ("spans.jsonl", "otel.jsonl", "orders.jsonl", "offered.jsonl", "queues.jsonl"):
            f = d / role / name
            if f.exists():
                with f.open("rb") as src, gzip.open(d / role / (name + ".gz"), "wb", compresslevel=3) as dst:
                    shutil.copyfileobj(src, dst)
                f.unlink()
        return arm, run, t0, workers.get("mixedUnitsPerMs")

    def pair(self, w: Workload, t: int, mask: int, order: str, proj: Projection) -> Measured:
        d = self.dir(w, t, mask)
        key = self.key(w, t, mask, order, proj)
        deadline = w.request["input"]["deadline"]
        if self.has(w, t, mask, order, proj):
            meta = json.loads((d / "pair.json").read_text())
            return Measured(self._load(d, "b", proj, deadline), self._load(d, "c", proj, deadline), order, meta["wall"], meta["cpu"], 0)
        if not self.allow or self._archive_sha is not None:
            raise PairMissing(f"pair {w.id} r{t} m{mask} {order} not measured")
        if (d / "pair.json").is_file():
            old = json.loads((d / "pair.json").read_text())
            if old["key"]["binary"] != key["binary"]:
                raise PairMissing("A different testbed binary owns this pair. Use a separate measurement directory.")
        if d.exists():
            shutil.rmtree(d)  # an interrupted or stale pair is measured again as a whole
        d.mkdir(parents=True)
        roles = ["b", "c"] if order == "AB" else ["c", "b"]
        got, starts, units = {}, {}, None
        wall = cpu = 0.0
        for role in roles:
            arm, run, t0, u = self._run(w, t, mask, role, d, proj, units)
            got[role], starts[role] = arm, t0
            wall += run.wall
            cpu += run.cpu_seconds
            if units is None and u:
                units = u  # the second arm reuses the first arm's calibrated rate
        meta = {"key": key, "starts": starts, "wall": wall, "cpu": cpu, "unitsPerMs": units,
                "quality": {r: got[r].quality["ok"] for r in got}}
        (d / "pair.json").write_text(json.dumps(meta))
        self.measured += 1
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(json.dumps({"workload": w.id, "round": t, "mask": mask, "order": order, "starts": starts, "wall": wall,
                                "quality": meta["quality"], "unitsPerMs": units}) + "\n")
        return Measured(got["b"], got["c"], order, wall, cpu, 0)
