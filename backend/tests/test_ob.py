"""Online Boutique closed loop: the pieces its claims rest on."""
import ast
import json
import sys
from pathlib import Path

import numpy as np

OB = Path(__file__).resolve().parents[1] / "ob"
sys.path.insert(0, str(OB))

import model  # noqa: E402
import search  # noqa: E402
import spec  # noqa: E402


def imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            out.add(n.module or "")
    return out


def test_planner_cannot_see_the_injected_fault():
    for f in ("model.py", "search.py", "spec.py"):
        assert not imports(OB / f) & {"scenarios", "measure"}, f


def test_planner_reads_only_access_log_fields(tmp_path):
    rec = {"t": 1.0, "route": "payment", "method": "Charge", "ms": 210.0, "code": "OK",
           "attempts": 1, "delay_ms": 200.0, "aborts": 0, "up_ms": 2.0}
    (tmp_path / "calls.jsonl").write_text(json.dumps(rec) + "\n")
    assert model.load_calls(tmp_path) == [{"t": 1.0, "method": "Charge", "ms": 210.0, "code": "OK"}]


def test_kaplan_meier_keeps_censored_mass_open():
    t = np.array([10.0, 20.0, 30.0, 40.0])
    v, cum = model.kaplan_meier(t, np.array([False, True, False, True]))
    assert v.tolist() == [10.0, 30.0]
    # 1/4 at 10; then 2 at risk after the censored 20, so 3/4 * 1/2 at 30; 3/8 never observed to end
    assert np.allclose(cum, [0.25, 0.625])


def test_harness_and_model_shift_the_same_way():
    hidden = {"payment": {"delay_p": 0.1, "delay_median_ms": 200.0, "delay_sigma": 0.4, "abort_p": 0.02, "scale": 1.0}}
    x = [0.5, 0.25, 0.5, 1.0, 0.0]
    rate, f = spec.shift(20.0, hidden, x)
    assert rate == 20.0 * (1 + 0.6 * 0.5)
    assert np.isclose(f["payment"]["delay_p"], 0.1 + 0.12 * 0.25)
    assert np.isclose(f["payment"]["abort_p"], 0.02 + 0.04)
    assert np.isclose(f["payment"]["scale"], 1.5)
    zero = {"payment": {"delay_p": 0.0, "scale": 1.0, "abort_p": 0.0}}
    _, d = spec.shift(20.0, zero, x)  # what the model adds to its own fit
    assert np.isclose(d["payment"]["delay_p"], f["payment"]["delay_p"] - 0.1)
    assert np.isclose(d["payment"]["scale"], f["payment"]["scale"])


def test_actions_follow_method_semantics():
    deg = {m: {"delay": True, "abort": True} for m in spec.ROUTE}
    acts = spec.actions(deg, {m: 1.0 for m in spec.ROUTE})
    kinds = {(a.kind, a.method) for a in acts}
    assert ("hedge", "Charge") not in kinds and ("hedge", "ShipOrder") not in kinds  # not idempotent
    assert ("cache", "GetQuote") not in kinds  # depends on the cart
    assert ("async", "SendOrderConfirmation") in kinds and ("retry", "Charge") in kinds


class Box:
    """Synthetic pass share: fails when a weighted sum of factors passes a threshold, with a
    non-monotone notch to show minimality is checked rather than assumed."""
    def share(self, acts, mask, x):
        s = 0.3 * x[0] + x[1] + 0.5 * x[2]
        notch = abs(x[1] - 0.25) < 1e-9 and x[2] > 0.3
        return 1.0 if notch else (0.0 if s >= 0.5 else 1.0)


def test_counterexample_is_one_minimal_on_the_grid():
    o = search.Oracle(Box(), [])
    b = search.boundary(o, 0)
    x = b["counterexample"]["x"]
    assert b["minimal"] and o.share(0, x) < 0.1
    for i in range(search.N):
        if x[i] > 0:
            y = list(x)
            y[i] = round((x[i] - spec.UNIT) * search.G) / search.G
            assert o.share(0, y) >= 0.1


def test_budget_counts_every_evaluation():
    o = search.Oracle(Box(), [], limit=7)
    b = search.boundary(o, 0)
    assert b["evals"] <= 7 and o.evals <= 7


# ---------------------------------------------------------------- measurement provenance
import measure  # noqa: E402
import pytest  # noqa: E402

VERSIONS = {"obmesh": "a" * 64, "obload": "b" * 64, "upstream_commit": "d2e4dbdd", "planner": 2}
FAULTS = {"payment": {"delay_p": 0.08, "delay_median_ms": 200.0, "delay_sigma": 0.4, "abort_p": 0.02, "scale": 1.0}}
COND = {"id": "cx-plan-0", "role": "plan at counterexample", "x": [0.0, 0.25, 0.1, 0.0, 0.0], "mask": 16}


def config(**over):
    acts = [spec.Action("retry", "Charge", 1), spec.Action("async", "SendOrderConfirmation")]
    c = {"faults": FAULTS, "policy": spec.policy(acts, over.pop("mask", 1)), "rate": 20.0, "seed": 101000,
         "seconds": 10.0, "deadline": 500.0,
         "meta": {"scenario": "payment-email", "condition": COND, "plan_sha256": "f" * 64}}
    c.update(over)
    return c


def stored_run(d, cfg):
    """A complete run written the way measure.run writes one, without the live stack."""
    d.mkdir(parents=True)
    want = measure.manifest(**cfg)
    (d / "manifest.json").write_text(json.dumps(want, indent=1))
    orders = [{"i": i, "at": 50.0 + i * 100, "items": ["OLJCESPC7Z"] * (1 + i % 8), "code": "OK", "ms": 20.0}
              for i in range(99)]
    (d / "orders.jsonl").write_text("".join(json.dumps(o) + "\n" for o in orders))
    (d / "calls.jsonl").write_text("".join(json.dumps({"t": 1, "method": "Charge", "ms": 1, "code": "OK"}) + "\n"
                                           for _ in range(99)))
    meta = {"seed": cfg["seed"], "rate": cfg["rate"], "seconds": cfg["seconds"], "deadline": cfg["deadline"],
            "hidden": want["routes"], "load": {"orders": 99, "ok": 99}, "mesh": {"calls": 99},
            "manifest_sha256": measure._sha(d / "manifest.json"), **cfg["meta"]}
    (d / "meta.json").write_text(json.dumps(meta))


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(measure, "versions", lambda: dict(VERSIONS))

    def no_stack(*a, **k):
        raise AssertionError("a stored run must not be measured again")
    monkeypatch.setattr(measure.subprocess, "run", no_stack)
    monkeypatch.setattr(measure, "_post", no_stack)


def test_identical_rerun_reuses_the_stored_run(tmp_path, offline):
    stored_run(tmp_path / "r", config())
    assert measure.run(tmp_path / "r", **config())["load"]["orders"] == 99


@pytest.mark.parametrize("change", [
    {"mask": 3},                                                     # other policy, same condition id
    {"seed": 101001},
    {"faults": {"payment": {**FAULTS["payment"], "abort_p": 0.03}}},  # other injected value
    {"deadline": 450.0},
    {"meta": {"scenario": "payment-email", "condition": COND, "plan_sha256": "e" * 64}},
])
def test_a_different_request_is_refused(tmp_path, offline, change):
    stored_run(tmp_path / "r", config())
    with pytest.raises(measure.Mismatch):
        measure.run(tmp_path / "r", **config(**change))


@pytest.mark.parametrize("cut", ["orders.jsonl", "calls.jsonl"])
def test_truncated_files_are_refused(tmp_path, offline, cut):
    stored_run(tmp_path / "r", config())
    f = tmp_path / "r" / cut
    f.write_text("".join(f.read_text().splitlines(keepends=True)[:-5]))
    with pytest.raises(measure.Mismatch):
        measure.run(tmp_path / "r", **config())


def test_other_binaries_are_refused(tmp_path, offline, monkeypatch):
    stored_run(tmp_path / "r", config())
    monkeypatch.setattr(measure, "versions", lambda: {**VERSIONS, "obmesh": "c" * 64})
    with pytest.raises(measure.Mismatch):
        measure.run(tmp_path / "r", **config())


def test_an_interrupted_run_is_not_silently_redrawn(tmp_path, offline):
    stored_run(tmp_path / "r", config())
    (tmp_path / "r" / "meta.json").unlink()
    with pytest.raises(measure.Mismatch):
        measure.run(tmp_path / "r", **config())


def test_setup_failures_are_counted_apart():
    orders = [{"code": "SETUP_Unavailable", "ms": 0}, {"code": "OK", "ms": 20}, {"code": "OK", "ms": 600},
              {"code": "DeadlineExceeded", "ms": 500}]
    assert measure.accounting(orders, 500.0) == {"offered": 4, "setup_failed": 1, "placed": 3, "ok": 2, "on_time": 1}


def test_historical_data_is_read_only():
    import loop
    assert loop.DATA == loop.HISTORICAL
    with pytest.raises(SystemExit):
        loop.writable()


# ---------------------------------------------------------------- planner 2
def test_dispatch_counters_decide_what_is_retryable():
    pre = {"code": "Unavailable", "attempts": 2, "pre_dispatch_refusals": 2, "forwarded": 0, "unknown_outcome": 0}
    lost = {"code": "Unavailable", "attempts": 1, "pre_dispatch_refusals": 0, "forwarded": 1, "unknown_outcome": 1}
    late = {"code": "DeadlineExceeded", "attempts": 1, "pre_dispatch_refusals": 0, "forwarded": 1, "unknown_outcome": 1}
    old = {"code": "Unavailable", "attempts": 1, "aborts": 1}          # schema-1 log of a mesh refusal
    assert model.dispatch(pre) == (True, False)
    assert model.dispatch(lost) == (False, True)     # forwarded: outcome unknown, never retried
    assert model.dispatch(late) == (False, False)    # censored by the deadline: a slow call
    assert model.dispatch(old) == (True, False)


def test_forwarded_errors_offer_no_retry():
    calib = model.Calibration([20.0], {20.0: {1: np.array([5.0])}}, {"Charge": np.array([1.0] * 100)})
    calls = [{"t": 0, "method": "Charge", "ms": 1.0, "code": "Unavailable", "refused": False, "unknown": True}] * 30 + \
            [{"t": 0, "method": "Charge", "ms": 1.0, "code": "OK", "refused": False, "unknown": False}] * 970
    f = model.fit(calls, calib, version=2)
    assert f["Charge"].abort == 0 and np.isclose(f["Charge"].unknown, 0.03)
    assert not any(a.kind == "retry" for a in spec.actions(model.degraded(f), {"Charge": 1.0}, 2))
    v1 = model.fit([{k: c[k] for k in model.FIELDS} for c in calls], calib)   # planner 1 took them as refusals
    assert np.isclose(v1["Charge"].abort, 0.03)


def test_planner_2_semantics_and_keys():
    assert spec.SEMANTICS_V2["EmptyCart"][2] is False           # a late EmptyCart would empty a new cart
    acts = spec.actions({"EmptyCart": {"delay": True, "abort": False}}, {"EmptyCart": 1.0}, 2)
    assert [a.kind for a in acts] == ["hedge"]
    # Convert's request is (amount, currency): equal prices share a key, and 8.99 is the shipping quote.
    cents = spec.PRICE_CENTS
    assert cents[1] == cents[5] == 1899 and cents[8] == spec.SHIPPING_CENTS
    assert spec.describe(20.0, [0, 0, 0, 0, 1.0], 1)[0].startswith("share of slow reads")
    assert spec.describe(20.0, [0, 0, 0, 0, 1.0], 2)[0].startswith("share of slow catalog, currency and shipping")
