"""Event acceptance on the real Go testbed: listeners, traces, slots, settlement, ledger, denominators.

Each case runs real arms (a few seconds each) and checks invariants from the raw JSONL, then recomputes the
counts a second, independent way.
"""

import json
from collections import defaultdict
from pathlib import Path

import pytest

from reflow import aggregate, runner
from reflow.projection import project

pytestmark = pytest.mark.testbed


def req(**inp):
    base = {"seed": 271, "rate": 16, "surge": 220, "deadline": 450, "payment": 122, "stock": 45, "failure": 18, "arrivals": None}
    base.update(inp)
    return {"version": "reflow.v1", "input": base, "settings": {"target": 95, "budget": 10}, "mask": 0, "policy": "paired", "trials": 1}


def run(tmp: Path, r: dict, mask: int, name: str, profile: str = ""):
    p = project(r)
    out = tmp / name
    runner.run_arm(p.arm_spec("evt", name, mask, r["input"]), out, profile=profile, tail_seed=5)
    arm = aggregate.load_arm(out, p.schedule, r["input"]["deadline"])
    spans = aggregate.jsonl(out / "spans.jsonl")
    check_invariants(out, arm, spans, p.schedule, r["input"]["deadline"], mask)
    return p, arm, spans, out


def check_invariants(out, arm, spans, schedule, deadline, mask):
    workers = json.loads((out / "workers.json").read_text())
    slots = {i: n["slots"] for i, n in enumerate(workers["nodes"])}
    work = [s for s in spans if s["kind"] == "work"]
    calls = [s for s in spans if s["kind"] == "call"]
    # No oversubscription: sweep executed intervals per node.
    for n in range(6):
        ev = sorted([(w["start"], 1) for w in work if w["node"] == n and w["status"] in ("ok", "error")] +
                    [(w["end"], -1) for w in work if w["node"] == n and w["status"] in ("ok", "error")], key=lambda x: (x[0], x[1]))
        cur = peak = 0
        for _, d in ev:
            cur += d
            peak = max(peak, cur)
        assert peak <= slots[n], (n, peak, slots[n])
    # Time never runs backwards.
    for w in work:
        assert w["queued"] <= w["start"] <= w["end"] <= w["responded"]
        assert w["arrival"] <= w["queued"]
    for c in calls:
        assert c["issued"] <= c["observed"]
    # Each branch settles at most once with an accepted answer, and only inside its attempt deadline.
    acc = defaultdict(int)
    for c in calls:
        if c["from"] == 1 and c["outcome"] == "accepted":
            acc[(c["id"], c["to"])] += 1
            assert c["observed"] <= c["until"]
    assert all(v == 1 for v in acc.values())
    orders = aggregate.jsonl(out / "orders.jsonl")
    for o in orders:
        if o["ok"]:
            assert acc[(o["id"], 2)] == 1 and acc[(o["id"], 3)] == 1
    # No double success, full denominator.
    assert len(orders) == len({o["id"] for o in orders}) == len(schedule)
    # Ledger commits at most once per order key.
    commits = defaultdict(int)
    for w in work:
        if w["commit"] == "commit":
            commits[w["id"]] += 1
    assert all(v == 1 for v in commits.values())
    # Independent recount: client receipt against the absolute order deadline, attempts from caller records.
    on_time = sum(1 for o in orders if o["ok"] and o["received"] <= (schedule[o["id"]] + deadline) * 1000)
    assert on_time == arm.counts["onTime"]
    assert sum(1 for c in calls if c["from"] == 1) == arm.counts["attempts"] == workers["attempts"]
    assert abs(arm.counts["orphanMs"] - sum(n["orphanUs"] for n in workers["nodes"]) / 1000) < 1e-6
    # Traces cross services: every work span of an order shares the client's trace id.
    trace = {o["id"]: o["trace"] for o in orders}
    assert all(w["trace"] == trace[w["id"]] for w in work)


def test_single_order_two_branches_succeed(tmp_path):
    p, arm, spans, out = run(tmp_path, req(failure=0, arrivals=[0]), 2, "single")
    assert arm.counts["onTime"] == 1 and arm.counts["attempts"] == 2
    nodes = sorted(s["node"] for s in spans if s["kind"] == "work")
    assert nodes == [0, 1, 2, 3, 4, 5]
    meta = json.loads((out / "meta.json").read_text())
    assert len(meta["ports"]) == 6 and len(set(meta["ports"])) == 6
    otel = [json.loads(line) for line in (out / "otel.jsonl").read_text(encoding="utf-8").splitlines()]
    ids = [span["SpanContext"]["TraceID"] for span in otel]
    orders = aggregate.jsonl(out / "orders.jsonl")
    assert len(ids) >= 12 and set(ids) == {orders[0]["trace"]}
    assert ids[0] != "0" * 32


def test_simultaneous_burst_rejects_at_capacity_and_keeps_denominator(tmp_path):
    p, arm, spans, out = run(tmp_path, req(arrivals=[5000] * 300), 0, "burst")
    assert arm.counts["offered"] == 300 and arm.counts["waves"][0]["offered"] == 300
    w = json.loads((out / "workers.json").read_text())
    assert sum(n["rejected"] for n in w["nodes"][2:]) > 0
    assert all(n["peakQueue"] <= n["queueCap"] for n in w["nodes"][2:])


def test_expired_response_is_observed_but_never_accepted_and_work_continues(tmp_path):
    p, arm, spans, out = run(tmp_path, req(payment=350, failure=0, arrivals=list(range(4000, 4400, 20))), 0, "expired")
    late = [c for c in spans if c["kind"] == "call" and c["from"] == 1 and c["outcome"] in ("timeout", "late")
            and c["observed"] > c["until"] and c["reply"] == "ok"]
    assert late, "expected successful replies observed after the attempt deadline"
    # Without drop-stale, detached work keeps running after the caller has left; it is counted, never accepted.
    work = [s for s in spans if s["kind"] == "work"]
    assert any(w["late"] for w in work)
    assert arm.counts["orphanMs"] > 0


def test_retry_after_failure_succeeds(tmp_path):
    p, arm, spans, out = run(tmp_path, req(failure=35, payment=40, stock=20, arrivals=list(range(0, 3000, 30))), 0, "retry")
    calls = [c for c in spans if c["kind"] == "call" and c["from"] == 1]
    first_err = {(c["id"], c["to"]) for c in calls if c["attempt"] == 0 and c["outcome"] == "error"}
    rescued = {(c["id"], c["to"]) for c in calls if c["attempt"] > 0 and c["outcome"] == "accepted"}
    assert first_err & rescued


def test_duplicate_ledger_requests_commit_once(tmp_path):
    p, arm, spans, out = run(tmp_path, req(payment=200, failure=0, arrivals=list(range(4000, 6000, 15))), 0, "ledger")
    w = json.loads((out / "workers.json").read_text())
    assert w["ledgerDuplicates"] > 0
    assert w["ledgerCommits"] == w["ledgerKeys"] <= arm.counts["offered"]


def test_surges_without_arrivals_drop_out_of_the_worst_cohort(tmp_path):
    p, arm, spans, out = run(tmp_path, req(failure=0, arrivals=[0, 100, 12000, 22000]), 0, "noarrival")
    assert [x["offered"] for x in arm.counts["waves"]] == [0, 0]
    assert arm.groups["wave1"] == (0, 0)
    assert aggregate.worst(arm.groups) == arm.counts["onTime"] / 4


def test_deliberate_mismatch_changes_the_measured_outcome(tmp_path):
    """A hidden ledger stall (testbed only, never in the simulator) must show up in the measurement and the evidence.

    The same paired request runs twice and retains raw arms in the pytest directory.
    """
    import threading

    from reflow.jobs import Experiment
    from reflow.wire import validate_job

    r = req()
    r["mask"] = 10
    out = {}
    for name, profile in (("nominal", ""), ("ledger-stall", "ledger")):
        root = tmp_path / f"mismatch-{name}"
        root.mkdir(parents=True)
        job = {"version": "reflow.v1", "id": f"run-20261213-000000-{'a' if profile == '' else 'b'}000", "request": r,
               "status": "queued", "message": "Queued", "trials": [], "decision": None}
        Experiment(job, root, cancel=threading.Event(), profile=profile, tail_seed=5).run()
        validate_job(job)
        out[name] = job
    a, b = out["nominal"]["trials"][0], out["ledger-stall"]["trials"][0]
    # Identical simulated prediction, different reality.
    assert a["predictedGain"] == b["predictedGain"]
    assert b["candidate"]["onTime"] < a["candidate"]["onTime"]
    # A common slowdown can affect both arms and cancel in the paired gain.
    # Compare each measured candidate directly against the same simulator result.
    nominal = json.loads((tmp_path / "mismatch-nominal" / "rounds" / "1" / "analysis.json").read_text())
    stalled = json.loads((tmp_path / "mismatch-ledger-stall" / "rounds" / "1" / "analysis.json").read_text())
    sim = nominal["simulated"]["candidate"]["onTime"]
    assert stalled["simulated"]["candidate"]["onTime"] == sim
    assert abs(b["candidate"]["onTime"] - sim) > abs(a["candidate"]["onTime"] - sim)
    assert out["ledger-stall"]["decision"]["verdict"] != "supported"
