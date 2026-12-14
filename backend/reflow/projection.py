"""Low-fidelity prior and exogenous draws from contracts/project.mjs.

The simulator is the browser engine itself, run by Node. Nothing here
re-implements its random streams.
"""

from __future__ import annotations

import copy
import json
import subprocess
import threading
import time
from dataclasses import dataclass

from . import runner
from .config import NODE, REPO, round_seed

GROUPS = ("offpeak", "wave1", "wave2")


class ProjectionError(RuntimeError):
    pass


@dataclass
class Projection:
    round: int
    seed: int
    schedule: list[int]
    draws: list
    results: list[dict]
    ranking: list[int]
    seconds: float

    def group_counts(self, mask: int) -> dict[str, tuple[int, int]]:
        """Mutually exclusive cohorts: (successes, offered)."""
        r = self.results[mask]
        w1, w2 = r["waves"]
        off_n = r["offered"] - w1["offered"] - w2["offered"]
        off_k = r["onTime"] - w1["onTime"] - w2["onTime"]
        return {"offpeak": (off_k, off_n), "wave1": (w1["onTime"], w1["offered"]), "wave2": (w2["onTime"], w2["offered"])}

    def arm_spec(self, run: str, arm: str, mask: int, inp: dict, tracing: bool = True, spans: bool = True) -> dict:
        """Only the schedule, draws and settings reach the testbed: never results or ranking."""
        return {
            "run": run,
            "arm": arm,
            "mask": mask,
            "deadline": inp["deadline"],
            "payment": inp["payment"],
            "stock": inp["stock"],
            "failure": inp["failure"],
            "schedule": self.schedule,
            "service": [d[:6] for d in self.draws],
            "jitter": [d[6] for d in self.draws],
            "tracing": tracing,
            "spans": spans,
        }


def _argv() -> list[str]:
    return [NODE, "--experimental-strip-types", "--no-warnings", "contracts/project.mjs"]


def _call(body: dict, timeout: float = 600, cancel: threading.Event | None = None) -> tuple[dict, float]:
    """Run one projection in its own child process.

    The child is registered with the job's cancel event, so Manager.cancel stops it through runner.kill_owned;
    a cancel or timeout seen here kills only this child, drains its pipes and reaps it.
    """
    t = time.perf_counter()
    proc = subprocess.Popen(_argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=REPO)
    with runner._lock:
        runner._children[proc] = cancel
    data: bytes | None = json.dumps(body).encode("utf-8")
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise runner.Cancelled()
            if time.perf_counter() - t > timeout:
                raise ProjectionError(f"projection exceeded {timeout:.0f} s")
            try:
                out, err = proc.communicate(data, timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                data = None  # the input was handed over on the first call; later calls only keep draining
        if cancel is not None and cancel.is_set():
            raise runner.Cancelled()
    except BaseException:
        if proc.poll() is None:
            proc.kill()
        proc.communicate()
        raise
    finally:
        with runner._lock:
            runner._children.pop(proc, None)
    if proc.returncode != 0:
        raise ProjectionError(err.decode("utf-8", "replace").strip()[-4000:] or "projection failed")
    try:
        return json.loads(out.decode("utf-8")), time.perf_counter() - t
    except json.JSONDecodeError as e:
        raise ProjectionError(f"projection returned invalid JSON: {e}") from e


def project(request: dict, t: int = 1, schedule: list[int] | None = None, cancel: threading.Event | None = None) -> Projection:
    """Project round t. Rounds after the first fix the original schedule and shift the seed."""
    body = copy.deepcopy(request)
    seed = round_seed(request["input"]["seed"], t)
    body["input"]["seed"] = seed
    if t > 1:
        if schedule is None:
            raise ValueError("later rounds need the original schedule")
        body["input"]["arrivals"] = schedule
    out, secs = _call(body, cancel=cancel)
    if out.get("source") != "simulation" or out.get("version") != "reflow.v1":
        raise ProjectionError("unexpected projection header")
    if schedule is not None and out["schedule"] != schedule:
        raise ProjectionError("projection changed the schedule within a job")
    return Projection(t, seed, out["schedule"], out["draws"], out["results"], out["ranking"], secs)
