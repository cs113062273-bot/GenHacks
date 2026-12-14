"""Job lifecycle and verdict rules that the decision depends on. No testbed runs here."""

import subprocess
import sys
import threading
import time

import numpy as np

from reflow import aggregate, design, jobs, runner
from reflow.jobs import Manager

REQ = {"version": "reflow.v1", "input": {"seed": 271, "rate": 16, "surge": 220, "deadline": 450, "payment": 122, "stock": 45,
                                          "failure": 18, "arrivals": None}, "settings": {"target": 95, "budget": 5}, "mask": 10,
       "policy": "search", "trials": 5}


# ---------------------------------------------------------------- cancellation

class SleepExperiment:
    """Stands in for Experiment: owns one real child process, registered like run_arm registers the testbed."""

    started: dict = {}

    def __init__(self, job, root, emit=None, cancel=None, first=None, **kw):
        self.job, self.cancel, self.emit = job, cancel, emit

    def run(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        with runner._lock:
            runner._children[proc] = self.cancel
        SleepExperiment.started[self.job["id"]] = proc
        try:
            self.job.update(status="running", message="sleeping")
            self.emit(self.job)
            while proc.poll() is None:
                if self.cancel.is_set():
                    raise runner.Cancelled()
                time.sleep(0.05)
        finally:
            with runner._lock:
                runner._children.pop(proc, None)


def wait(pred, limit=10.0):
    t = time.monotonic()
    while not pred():
        assert time.monotonic() - t < limit
        time.sleep(0.05)


def test_repeated_cancel_of_an_old_job_never_stops_a_new_one(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "Experiment", SleepExperiment)
    m = Manager(tmp_path)
    a = m.submit(REQ)["id"]
    wait(lambda: a in SleepExperiment.started)
    assert m.cancel(a)["status"] == "cancelled"
    wait(lambda: m.busy() is None)
    assert SleepExperiment.started[a].poll() is not None  # A's own child was stopped

    b = m.submit(REQ)["id"]
    wait(lambda: b in SleepExperiment.started)
    for _ in range(3):
        assert m.cancel(a)["status"] == "cancelled"  # resending A's cancel is a no-op
    time.sleep(0.3)
    assert SleepExperiment.started[b].poll() is None, "cancelling A stopped B's process"
    assert m.get(b)["status"] == "running"
    m.cancel(b)
    wait(lambda: SleepExperiment.started[b].poll() is not None)


def test_kill_owned_only_touches_its_own_processes():
    ea, eb = threading.Event(), threading.Event()
    pa = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    pb = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with runner._lock:
        runner._children[pa] = ea
        runner._children[pb] = eb
    try:
        assert runner.kill_owned(ea) == 1
        pa.wait(10)
        assert pb.poll() is None
    finally:
        pb.kill()
        with runner._lock:
            runner._children.pop(pa, None)
            runner._children.pop(pb, None)


# ---------------------------------------------------------------- verdict

def arm(k_wave1: int, n_wave1: int = 300, k_off: int = 1200, n_off: int = 1200, k_w2: int = 300) -> aggregate.Arm:
    """A synthetic arm with orders spread over 24 one-second blocks."""
    n = n_off + n_wave1 + 300
    sched = np.concatenate([np.linspace(0, 3999, n_off // 2), np.linspace(4000, 9999, n_wave1), np.linspace(10000, 13999, n_off // 2),
                            np.linspace(14000, 19999, 300)]).astype(np.int64)
    success = np.concatenate([np.ones(k_off // 2), np.zeros(n_off // 2 - k_off // 2), np.ones(k_wave1), np.zeros(n_wave1 - k_wave1),
                              np.ones(k_off - k_off // 2), np.zeros(n_off - k_off - (n_off // 2 - k_off // 2)), np.ones(k_w2),
                              np.zeros(300 - k_w2)]).astype(np.int8)
    groups = {"offpeak": (k_off, n_off), "wave1": (k_wave1, n_wave1), "wave2": (k_w2, 300)}
    on = int(success.sum())
    counts = {"offered": n, "onTime": on, "attempts": n * 2, "p95Ms": 200, "orphanMs": 0,
              "waves": [{"offered": n_wave1, "onTime": k_wave1}, {"offered": 300, "onTime": k_w2}]}
    return aggregate.Arm(counts, success, sched, {"ok": True}, groups, {}, None)


def pair(k_cand: int, ok: bool = True, k_base: int = 100) -> dict:
    return {"base": arm(k_base), "cand": arm(k_cand), "ok": ok}


def test_two_poor_quality_confirmations_are_inconclusive_not_missed():
    v, detail, stats = design.verdict(10, [pair(50, ok=False), pair(60, ok=False)], 0.95, 95, planned=2)
    assert v == "inconclusive" and "quality" in detail


def test_a_lost_confirmation_blocks_support():
    v, detail, _ = design.verdict(10, [pair(300)], 0.95, 95, planned=2)
    assert v == "inconclusive" and "1 of 2" in detail


def test_one_good_one_poor_confirmation_is_inconclusive_even_below_target():
    v, _, _ = design.verdict(10, [pair(50), pair(300, ok=False)], 0.95, 95, planned=2)
    assert v == "inconclusive"


def test_confirmations_with_opposite_gains_are_inconclusive():
    v, detail, _ = design.verdict(10, [pair(300, k_base=100), pair(150, k_base=250)], 0.95, 95, planned=2)
    assert v == "inconclusive" and "direction" in detail


def test_complete_failing_confirmations_are_missed():
    v, _, _ = design.verdict(10, [pair(60), pair(70)], 0.95, 95, planned=2)
    assert v == "missed"


def test_supported_needs_agreeing_exploration_of_the_same_plan():
    good = [pair(300), pair(300)]
    v, _, _ = design.verdict(10, good, 0.95, 95, planned=2)
    assert v == "supported"
    v, detail, stats = design.verdict(10, good, 0.95, 95, planned=2, tests=[{"cand": arm(130), "ok": True}])
    assert v == "inconclusive" and "exploration" in detail and stats["testsBelowTarget"] == 1
    # a poor-quality exploration is not evidence either way
    v, _, _ = design.verdict(10, good, 0.95, 95, planned=2, tests=[{"cand": arm(130), "ok": False}])
    assert v == "supported"
