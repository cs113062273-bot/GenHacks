"""Shared exploration evidence, lock records and the guided strategy. No testbed runs here.

The last tests replay stored blind2 pairs (development data since the audit) through the real Experiment;
they skip when the local data set is absent.
"""

import copy
import itertools
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from reflow import aggregate, design, ensemble, jobs, projection, runner, strategy
from reflow.config import plan_name
from reflow.jobs import Manager, Measured

from test_jobs import REQ, arm, pair, wait

TAU = 0.95


def explored(t, mask, base, cand, ok=True, phase="test"):
    return {"round": t, "phase": phase, "mask": mask, "measured": (Measured(base, cand, "AB", 0, 0, 0), ok)}


def ev_from(rounds):
    return lambda m: strategy.exploration_evidence(rounds, m)


# ---------------------------------------------------------------- 1.1 one evidence rule

def test_incident_arm_below_target_blocks_support_of_no_change():
    # Exploration of plan 10: the incident arm misses (wave 1 at 130/300) while the candidate passes.
    rounds = [explored(1, 10, base=arm(130), cand=arm(300))]
    ev = strategy.exploration_evidence(rounds, 0)
    assert [e["role"] for e in ev] == ["baseline"] and strategy.has_counterexample(ev, TAU)
    good = [pair(300, k_base=300), pair(300, k_base=300)]  # both confirmations of no change pass
    v, detail, stats = design.verdict(0, good, TAU, 95, planned=2, tests=strategy.for_verdict(ev))
    assert v != "supported" and stats["testsBelowTarget"] == 1
    # The same miss inside a poor-quality pair is kept on record but is not a counterexample.
    poor = [explored(1, 10, base=arm(130), cand=arm(300), ok=False)]
    ev = strategy.exploration_evidence(poor, 0)
    assert len(ev) == 1 and not strategy.has_counterexample(ev, TAU) and not strategy.passed_all(ev, TAU)
    _, _, stats = design.verdict(0, good, TAU, 95, planned=2, tests=strategy.for_verdict(ev))
    assert stats.get("testsBelowTarget", 0) == 0


def test_aa_pair_counts_each_arm_once_and_invalid_rounds_are_never_success():
    rounds = [explored(1, 0, base=arm(300), cand=arm(290)), {"round": 2, "phase": "test", "mask": 0, "invalid": "x"},
              explored(3, 0, base=arm(300), cand=arm(300), phase="confirm")]
    ev = strategy.exploration_evidence(rounds, 0)
    assert [(e["role"], e["round"]) for e in ev] == [("candidate", 1), ("baseline", 1), ("invalid", 2)]
    assert strategy.valid_rates(ev) == [aggregate.worst(arm(290).groups), aggregate.worst(arm(300).groups)]
    assert strategy.for_verdict(ev) == [{"cand": e["cand"], "ok": True} for e in ev[:2]]
    # a plan's evidence never includes another plan's candidate arm
    assert strategy.exploration_evidence([explored(1, 10, arm(300), arm(100))], 14) == []


# ---------------------------------------------------------------- bottleneck-0 pattern

def rows_b0(s=14, l=11, us=3.034, ps=0.960, ul=3.061, pl=0.969):
    return [{"mask": s, "utility": us, "pPass": ps, "cost": 3}, {"mask": l, "utility": ul, "pPass": pl, "cost": 3},
            {"mask": 10, "utility": 2.9, "pPass": 0.99, "cost": 2}, {"mask": 0, "utility": 1.0, "pPass": 0.2, "cost": 0}]


def b0_rounds(s=14):
    return [explored(1, 10, base=arm(150), cand=arm(299)), explored(2, s, base=arm(150), cand=arm(299))]


def test_early_stop_text_is_limited_to_plans_that_passed():
    rows, ev = rows_b0(), ev_from(b0_rounds())
    safe = strategy.safe_rows(rows, ev, TAU, 0.95)
    assert [r["mask"] for r in safe] == [14, 10]  # v2 locks 14, the best plan that passed its tests
    ctx = strategy.lock_context(requested=10, locked=14, branch="early_stop", start_rows=rows, rows=rows, leader_before_last_test=11,
                                eligible=[r["mask"] for r in safe], evidence=ev, tau=TAU)
    assert ctx["globalLeader"]["mask"] == 11 and ctx["utilityGap"] == pytest.approx(0.027)
    assert ctx["testedBeforeLock"] and ctx["validTestRounds"] == [2]
    text = strategy.confirm_reason(ctx, rows, 1, 2, ev, TAU, 0.95, 24)
    assert "ranked first among the plans that passed every valid test" in text
    assert f"{plan_name(11)} had a higher estimated utility" in text and "no valid test" in text
    assert "Confirmation 1 of 2" in text and "highest estimated utility after" not in text


def test_guided_measures_the_untested_leader_before_choosing():
    rows, ev = rows_b0(), ev_from(b0_rounds())
    step = strategy.guided_step(rows, ev, TAU, 0.95, budget_left=1)
    assert step["action"] == "measure" and step["mask"] == 11 and step["safe"] == 14
    # Only after the result is back does it choose: a pass locks 11, a valid miss removes 11 and locks 14.
    passed = b0_rounds() + [explored(3, 11, arm(150), arm(299))]
    step = strategy.guided_step(rows, ev_from(passed), TAU, 0.95, budget_left=0)
    assert step["action"] == "lock" and step["mask"] == 11
    missed = b0_rounds() + [explored(3, 11, arm(150), arm(200))]
    step = strategy.guided_step(rows, ev_from(missed), TAU, 0.95, budget_left=1)
    assert step["action"] == "lock" and step["mask"] == 14 and step["why"] == "early_stop" and 11 not in step["eligible"]


def test_guided_choice_depends_on_scores_not_masks_or_input_order():
    # swap the masks of S and L
    step = strategy.guided_step(rows_b0(s=11, l=14), ev_from(b0_rounds(s=11)), TAU, 0.95, 1)
    assert step["action"] == "measure" and step["mask"] == 14
    # every input order gives the same action
    rows, ev = rows_b0(), ev_from(b0_rounds())
    for perm in itertools.permutations(rows):
        assert strategy.guided_step(list(perm), ev, TAU, 0.95, 1)["mask"] == 11
    # exact tie in utility and pPass: the existing tie break (cost, then mask) decides, not position
    tie = rows_b0(us=3.05, ul=3.05, ps=0.97, pl=0.97)
    for perm in itertools.permutations(tie):
        assert strategy.ranked(list(perm))[0]["mask"] == 11
        assert strategy.guided_step(list(perm), ev, TAU, 0.95, 1)["mask"] == 11  # 11 < 14 at equal cost, untested


def test_lock_after_last_update_changed_the_leader():
    # A was tested last; the update made B the leader and no exploration remains.
    rows = [{"mask": 5, "utility": 2.0, "pPass": 0.8, "cost": 2}, {"mask": 9, "utility": 2.2, "pPass": 0.85, "cost": 3}]
    rounds = [explored(3, 5, arm(300), arm(280))]
    ev = ev_from(rounds)
    step = strategy.guided_step(rows, ev, TAU, 0.95, budget_left=0)
    assert step["action"] == "lock" and step["mask"] == 9
    branch = strategy.lock_branch(True, 5, 9, strategy.passed_all(ev(9), TAU))
    assert branch == "unexplored_after_update"
    ctx = strategy.lock_context(requested=5, locked=9, branch=branch, start_rows=rows, rows=rows, leader_before_last_test=5,
                                eligible=[], evidence=ev, tau=TAU)
    assert ctx["testedBeforeLock"] is False and ctx["validTestRounds"] == []
    assert "first direct tests" in strategy.confirm_reason(ctx, rows, 2, 2, ev, TAU, 0.95, 24)
    assert strategy.lock_branch(True, 9, 9, False) == "highest_utility"


def test_no_plan_without_a_counterexample_falls_back_without_bypassing_the_verdict():
    rows = rows_b0()
    rounds = [explored(t, m, arm(300), arm(100)) for t, m in enumerate((14, 11, 10), start=1)]
    rounds.append(explored(4, 0, arm(100), arm(100)))
    step = strategy.guided_step(rows, ev_from(rounds), TAU, 0.95, 1)
    assert step["action"] == "lock" and step["why"] == "no_plan_passed" and step["mask"] == 11
    tests = strategy.for_verdict(ev_from(rounds)(11))
    v, _, _ = design.verdict(11, [pair(300), pair(300)], TAU, 95, planned=2, tests=tests)
    assert v == "inconclusive"


def test_restricted_kg_only_ends_on_the_eligible_plans():
    from test_ensemble import fragile_case

    from reflow import posterior
    from reflow.posterior import Hyper, Obs, Options

    tab, ens = fragile_case()
    obs = Obs()
    obs.add(tab.cell(1, "wave1"), -0.5, 0.2, 1)
    post = posterior.condition(tab, obs, Hyper(), Options())
    goal = design.Goal(0.95)
    masks = tab.masks
    allkg = ensemble.knowledge_gradient(post, ens, goal, masks, 0.25, nf=16, ni=16, k_seeds=4)
    again = ensemble.knowledge_gradient(post, ens, goal, masks, 0.25, nf=16, ni=16, k_seeds=4, terminal=None)
    assert allkg["kg"] == again["kg"]
    sub = masks[1:]
    kg = ensemble.knowledge_gradient(post, ens, goal, sub, 0.25, nf=16, ni=16, k_seeds=4, terminal=sub)
    assert kg["current"] in sub and set(kg["kg"]) == set(sub) and min(kg["kg"].values()) >= -1e-12


# ---------------------------------------------------------------- 1.3 cancellation

SLOW = [sys.executable, "-c", "import sys, time; sys.stdin.buffer.read(); time.sleep(60)"]
# A planning projection that takes 1.5 s and answers like contracts/project.mjs for schedule [0, 1].
SECONDS = [sys.executable, "-c", "import sys, time, json; sys.stdin.buffer.read(); time.sleep(1.5); print(json.dumps("
           "{'source': 'simulation', 'version': 'reflow.v1', 'schedule': [0, 1], 'draws': [], 'results': [], 'ranking': []}))"]


class EnsembleOnly:
    """Stands in for Experiment: only the planning-seed projections, with the job's cancel event."""

    def __init__(self, job, root, emit=None, cancel=None, first=None, **kw):
        self.job, self.cancel, self.emit = job, cancel, emit

    def run(self):
        self.job.update(status="running", message="projecting")
        self.emit(self.job)
        ensemble.build(self.job["request"], None, [0, 1], 24, cancel=self.cancel)


@pytest.fixture
def slow_projection(monkeypatch):
    started = []
    real = subprocess.Popen

    class Spy(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            started.append(self)

    monkeypatch.setattr(projection, "_argv", lambda: SECONDS)
    monkeypatch.setattr(projection.subprocess, "Popen", Spy)
    return started


def test_cancel_during_third_planning_seed_starts_no_fourth(tmp_path, monkeypatch, slow_projection):
    monkeypatch.setattr(jobs, "Experiment", EnsembleOnly)
    m = Manager(tmp_path)
    a = m.submit(REQ)["id"]
    wait(lambda: len(slow_projection) == 3)
    assert slow_projection[0].poll() is not None and slow_projection[2].poll() is None  # two seeds done, third running
    assert m.cancel(a)["status"] == "cancelled"
    wait(lambda: m.busy() is None)
    time.sleep(0.5)
    assert len(slow_projection) == 3, "a fourth planning projection started after the cancel"
    assert all(p.poll() is not None for p in slow_projection)
    with runner._lock:
        assert not any(p in runner._children for p in slow_projection)
    b = m.submit(REQ)["id"]  # the slot is free for a new ID
    wait(lambda: len(slow_projection) == 4)
    for _ in range(2):
        assert m.cancel(a)["status"] == "cancelled"  # the old ID again: no effect on b
    time.sleep(0.3)
    assert slow_projection[3].poll() is None and m.get(b)["status"] == "running"
    m.cancel(b)
    wait(lambda: m.busy() is None)
    assert slow_projection[3].poll() is not None


def test_projection_timeout_kills_and_reaps_only_its_child(slow_projection, monkeypatch):
    monkeypatch.setattr(projection, "_argv", lambda: SLOW)
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        with pytest.raises(projection.ProjectionError):
            projection._call({"x": 1}, timeout=0.5)
        assert slow_projection[-1].returncode is not None
        assert other.poll() is None
        ev = threading.Event()
        ev.set()
        with pytest.raises(runner.Cancelled):
            projection._call({"x": 1}, cancel=ev)
        assert slow_projection[-1].returncode is not None
    finally:
        other.kill()
        other.wait()


# ---------------------------------------------------------------- replays of stored blind2 pairs

BENCH = Path(__file__).resolve().parents[1] / "bench"
DATA2 = Path(__file__).resolve().parents[2] / "data" / "bench2"
needs_data = pytest.mark.skipif(not (DATA2 / "pairs" / "blind2-bottleneck-0").exists(), reason="local blind2 pairs absent")


@pytest.fixture(scope="module")
def offline():
    sys.path.insert(0, str(BENCH))
    import eval_strategies as E
    import policies as P
    from manifest import split
    from pairs import PairStore
    from reflow import posterior

    jobs.default_device = lambda: "cpu"
    ws = {w.id: w for w in split("blind2")}
    store = PairStore.blind2_archive()
    assert not store.allow

    def setup(wid):
        w = ws[wid]
        projs = E.ReadOnlyProjs()
        req = copy.deepcopy(w.request)
        req["mask"] = P.rank(projs.get(w, 1).results, 5, 95)[0]
        return w, req, projs

    return E, store, setup, posterior.load_hyper()


@needs_data
@pytest.mark.parametrize("wid", ["blind2-bottleneck-0", "blind2-shift-4"])
def test_fast_reproduces_ens_rank(offline, wid):
    E, store, setup, hyper = offline
    w, req, projs = setup(wid)
    r = E.run_strategy("fast", w, req, store, projs, hyper)
    ref = json.loads((DATA2 / "blind2-T5-b5-t95" / "results" / "ens_rank" / f"{wid}.json").read_text())
    assert r["locked"] == ref["locked"] and r["verdict"] == ref["verdict"] and r["tests"] == []
    assert [c["round"] for c in r["confirms"]] == [4, 5] == [c["round"] for c in ref["confirms"]]
    assert r["lock"]["lockReason"] == "ensemble_rank"


@needs_data
def test_v2_lock_after_last_update_still_confirms_twice(offline):
    E, store, setup, hyper = offline
    w, req, projs = setup("blind2-transient-5")
    r = E.run_strategy("v2", w, req, store, projs, hyper)
    assert r["lock"]["lockReason"] == "unexplored_after_update" and r["lock"]["testedBeforeLock"] is False
    assert r["lock"]["leaderBeforeLastTest"] != r["locked"] and len(r["confirms"]) == 2
    assert [c["round"] for c in r["confirms"]] == [4, 5]


@needs_data
@pytest.mark.parametrize("name", ["v2", "guided"])
def test_invalid_explorations_and_a_lost_confirmation_invent_nothing(offline, name):
    E, store, setup, hyper = offline
    w, req, projs = setup("blind2-bottleneck-0")
    ctx = E.StoredCtx(w, req, store, projs)
    real = ctx.measure_fn()

    def measure(t, mask, order, proj):
        if t in (1, 2, 3, 4):
            raise aggregate.InvalidArm("synthetic invalid arm")
        return real(t, mask, order, proj)

    job = {"version": "reflow.v1", "id": f"t-{name}", "request": req, "status": "queued", "message": "", "trials": [], "decision": None}
    root = Path(__import__("tempfile").mkdtemp())
    exp = jobs.Experiment(job, root, measure=measure, projector=ctx.proj, light=True,
                          settings=jobs.Settings(hyper=hyper, ensemble_source=ctx.ensemble, strategy=name))
    exp.run()
    assert [r["round"] for r in exp.rounds] == [1, 2, 3, 4, 5]  # no extra round for the lost ones
    assert len(job["trials"]) == 1 and job["trials"][0]["phase"] == "confirm"
    assert job["decision"]["verdict"] == "inconclusive" and "1 of 2" in job["decision"]["detail"]
    lock = json.loads((root / "lock.json").read_text())
    assert lock["testedBeforeLock"] is False and lock["validTestRounds"] == []


# ---------------------------------------------------------------- offline evaluation entry

def bad(a):
    a.quality = {"ok": False}
    return a


class LabelStore:
    """Label pairs with given candidate wave-1 counts; None marks a pair whose arm failed quality."""

    def __init__(self, k_wave1):
        self.k = list(k_wave1)

    def has(self, w, t, mask, order, proj):
        return True

    def pair(self, w, t, mask, order, proj):
        k = self.k[t - 101]
        return Measured(arm(300), bad(arm(300)) if k is None else arm(k), order, 0, 0, 0)


class AnyProjs:
    def get(self, w, t, request=None):
        return None


@pytest.fixture(scope="module")
def E_mod():
    sys.path.insert(0, str(BENCH))
    import eval_strategies as E
    return E


def test_label_pair_with_failed_quality_leaves_the_valid_denominator(E_mod):
    from types import SimpleNamespace

    w = SimpleNamespace(id="x", request=REQ)
    r = {}
    E_mod.score_labels(r, E_mod.labels(w, 10, LabelStore([300, None, 280]), AnyProjs()), TAU)
    assert r["labels"][1] is None and r["labelValid"] == 2 and r["labelPass"] == 1 and r["labelShare"] == 0.5
    E_mod.score_labels(r, E_mod.labels(w, 10, LabelStore([None, None, None]), AnyProjs()), TAU)
    assert r["labelValid"] == 0 and r["labelShare"] is None  # label_insufficient, never 0/3


def test_missing_projection_fails_instead_of_reading_as_a_missing_pair(E_mod, tmp_path):
    from types import SimpleNamespace

    class NoProjection(E_mod.ReadOnlyProjs):
        def __init__(self):
            super().__init__(tmp_path)

    w = SimpleNamespace(id="nowhere", request=REQ)
    with pytest.raises(FileNotFoundError):
        E_mod.run_strategy("fast", w, copy.deepcopy(REQ), LabelStore([300] * 3), NoProjection(), None)


@needs_data
def test_unmeasured_pair_is_reported_as_missing_pair(offline):
    E, store, setup, hyper = offline
    from pairs import PairMissing

    class Empty:
        def has(self, *a):
            return False

        def pair(self, w, t, mask, order, proj):
            raise PairMissing(f"{w.id} r{t} m{mask}")

    w, req, projs = setup("blind2-bottleneck-0")
    r = E.run_strategy("fast", w, req, Empty(), projs, hyper)
    from pairs import order_of

    assert r["missing_pair"] == {"round": 4, "mask": 11, "order": order_of(w, 4)}
