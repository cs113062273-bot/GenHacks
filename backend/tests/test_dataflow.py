"""Data-flow and reproducibility checks for the benchmark policies.

A guard store stands in for the arm cache. It returns synthetic arms built from simulator counts (a test double
for code paths only; nothing here is a measurement) and fails the test if a policy asks for a round it may not see:
label round 11, oracle rounds 21-23, or anything after the request's trial budget. File reads of oracle, label or
result files during planning also fail.
"""

import builtins
import copy
import pathlib
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))

import cache  # noqa: E402
import policies as P  # noqa: E402
from manifest import split  # noqa: E402
from reflow import aggregate, jobs, posterior  # noqa: E402
from reflow.projection import project  # noqa: E402

FORBIDDEN = ("oracle-b", "results", "analysis-", "label")


class Guard(cache.ArmStore):
    def __init__(self, T, root):
        super().__init__(root, allow_measure=False)
        self.T, self.seen = T, []

    def has(self, w, t, role, mask):
        return False

    def arm(self, w, t, proj, role, mask):
        assert 1 <= t <= self.T, f"policy asked for round {t} with T={self.T}"
        assert t != P.LABEL_ROUND and not 21 <= t <= 23
        self.seen.append((t, role, mask))
        r = proj.results[mask]
        rng = np.random.default_rng(t * 1000 + mask * 2 + (role == "b"))
        sched = np.asarray(proj.schedule)
        succ = np.zeros(len(sched), np.int8)
        succ[rng.permutation(len(sched))[: r["onTime"]]] = 1
        groups = {g: (int(succ[[aggregate.group_of(x) == g for x in sched]].sum()),
                      int(sum(aggregate.group_of(x) == g for x in sched))) for g in aggregate.GROUPS}
        counts = {k: r[k] for k in ("offered", "attempts", "p95Ms", "orphanMs")}
        counts["onTime"] = int(succ.sum())
        counts["waves"] = [{"offered": groups[g][1], "onTime": groups[g][0]} for g in ("wave1", "wave2")]
        q = {"ok": True, "reasons": [], "dispatchLag": {"p50Us": 1, "p95Us": 1, "maxUs": 1}, "misses": 0, "drainMs": 0,
             "timer": {}, "complete": True}
        return aggregate.Arm(counts, succ, sched, q, groups, {}, self.root)


class Projs(cache.ProjStore):
    def __init__(self, root, T):
        super().__init__(root)
        self.T = T

    def get(self, w, t, request=None):
        assert t <= self.T, f"policy asked for projection round {t} with T={self.T}"
        return super().get(w, t, request)


@pytest.fixture(scope="module")
def setup(tmp_path_factory, monkeypatch_module):
    jobs.default_device = lambda: "cpu"
    # Guard returns synthetic arms without trace files. Stub trace diagnostics only;
    # the planning and round-access checks still exercise the real policy paths.
    monkeypatch_module.setattr(aggregate, "diagnose", lambda path, ids: {i: {} for i in ids})
    w = split("dev")[4]
    req = copy.deepcopy(w.request)
    req["trials"] = 5
    tmp = tmp_path_factory.mktemp("flow")
    P.DATA = tmp  # Reflow's light job files go to the test directory, not data/bench/runs
    projs = Projs(tmp / "proj", 5)
    req["mask"] = P.rank(projs.get(w, 1).results, 5, 95)[0]
    return w, req, projs, tmp


@pytest.fixture(scope="module")
def monkeypatch_module():
    with pytest.MonkeyPatch.context() as patch:
        yield patch


@pytest.fixture
def no_peeking(monkeypatch):
    real_open, real_read = builtins.open, pathlib.Path.read_text

    def check(p):
        s = str(p).replace("\\", "/")
        if "/data/bench/" in s and any(f in s for f in FORBIDDEN):
            raise AssertionError(f"planner read {s}")

    monkeypatch.setattr(builtins, "open", lambda f, *a, **k: (check(f), real_open(f, *a, **k))[1])
    monkeypatch.setattr(pathlib.Path, "read_text", lambda self, *a, **k: (check(self), real_read(self, *a, **k))[1])


@pytest.mark.parametrize("name", ["reflow", *[b for b in P.BASELINES if b != "surrogate"], *[k for k in P.ABLATIONS if k != "reflow"]])
def test_policies_see_only_their_rounds(setup, no_peeking, name):
    w, req, projs, tmp = setup
    store = Guard(5, tmp / name)
    res = P.run(name, P.Ctx(w, req, store, projs), posterior.load_hyper(), None)
    assert res["locked"] in range(64)
    rounds = sorted({t for t, _, _ in store.seen})
    assert rounds and rounds[-1] <= 5
    confirm = [t for t, role, m in store.seen if role == "c" and m == res["locked"] and t > 5 - jobs.confirm_rounds(5)]
    assert confirm, "the locked plan must be confirmed on the last rounds"


def test_same_budget_and_seed_reproduce(setup):
    w, req, projs, tmp = setup
    a = P.run("reflow", P.Ctx(w, req, Guard(5, tmp / "a"), projs), posterior.load_hyper(), None)
    b = P.run("reflow", P.Ctx(w, req, Guard(5, tmp / "b"), projs), posterior.load_hyper(), None)
    strip = lambda r: {k: v for k, v in r.items() if k not in ("seconds", "acqSeconds", "runtime")}
    assert strip(a) == strip(b)


def test_arm_spec_carries_no_results_or_ranking():
    req = {"version": "reflow.v1", "input": {"seed": 7, "rate": 16, "surge": 220, "deadline": 450, "payment": 122, "stock": 45,
                                            "failure": 18, "arrivals": None},
           "settings": {"target": 95, "budget": 5}, "mask": 10, "policy": "paired", "trials": 1}
    p = project(req)
    spec = p.arm_spec("r", "a", 10, req["input"])
    assert set(spec) == {"run", "arm", "mask", "deadline", "payment", "stock", "failure", "schedule", "service", "jitter",
                         "tracing", "spans"}
    flat = repr(spec)
    assert "onTime" not in flat and "ranking" not in flat


# ---------------------------------------------------------------- v2 harness (bench/run2.py)

import ensemble as ens_store  # noqa: E402
import run2  # noqa: E402
from reflow import ensemble as E  # noqa: E402


class PairGuard:
    """Stands in for pairs.PairStore with synthetic pairs; fails on label rounds or rounds past the budget."""

    def __init__(self, T, root):
        self.g = Guard(T, root)
        self.measured = 0

    def has(self, w, t, mask, order, proj):
        return False

    def pair(self, w, t, mask, order, proj):
        assert t not in run2.LABEL_ROUNDS
        b = self.g.arm(w, t, proj, "b", 0)
        c = self.g.arm(w, t, proj, "c", mask)
        return jobs.Measured(b, c, order, 0.0, 0.0, 0)


@pytest.mark.parametrize("name", run2.POLICIES)
def test_v2_policies_never_see_labels_and_reproduce(setup, no_peeking, monkeypatch, name):
    w, req, projs, tmp = setup
    seen_plan = []
    real_get = ens_store.get

    def plan_get(w_, k=len(E.PLAN_ROUNDS)):
        seen_plan.append(w_.id)
        return real_get(w_, k)

    monkeypatch.setattr(ens_store, "get", plan_get)
    outs = []
    for k in range(2):
        store = PairGuard(5, tmp / f"v2-{name}-{k}")
        res = run2.run_policy(name, run2.Ctx(w, req, store, projs), posterior.load_hyper(), tmp / f"v2out-{k}")
        assert res["locked"] in range(64)
        rounds = sorted({t for t, _, _ in store.g.seen})
        assert rounds and rounds[-1] <= 5
        assert any(role == "c" and m == res["locked"] for t, role, m in store.g.seen)
        outs.append({k_: v for k_, v in res.items() if k_ not in ("seconds",)})
    assert outs[0] == outs[1]
    if name in ("reflow", "ens_rank"):
        assert seen_plan, "the v2 planners read the planning ensemble"
