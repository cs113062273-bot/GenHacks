"""reflow.v1 HTTP contract: every success and error body is schema-checked. No testbed runs here."""

import copy
import json

import pytest
from fastapi.testclient import TestClient

from reflow import api, runner, wire
from reflow.jobs import Manager

REQ = {"version": "reflow.v1", "input": {"seed": 271, "rate": 16, "surge": 220, "deadline": 450, "payment": 122, "stock": 45,
                                          "failure": 18, "arrivals": None}, "settings": {"target": 95, "budget": 5}, "mask": 10,
       "policy": "search", "trials": 5}


class Idle(Manager):
    def submit(self, request, first=None):
        raise RuntimeError("run-busy")


class Fake:
    def __init__(self, n):
        self.schedule = list(range(n))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "health", lambda: (True, "ready"))
    app = api.create_app(Manager(tmp_path), dist=tmp_path / "nodist")
    return TestClient(app)


def post(c, body, raw=None):
    return c.post("/api/v1/runs", content=raw if raw is not None else json.dumps(body), headers={"Content-Type": "application/json"})


def err(r, code):
    assert r.status_code == code, r.text
    wire.check("error", r.json())
    assert r.headers["cache-control"] == "no-store"
    return r.json()["message"]


def test_health(client):
    r = client.get("/api/v1/health")
    wire.check("health", r.json())
    assert r.json()["ready"] is True


@pytest.mark.parametrize("mutate,needle", [
    (lambda b: b["input"].__setitem__("rate", True), "Invalid request"),
    (lambda b: b.__setitem__("extra", 1), "Invalid request"),
    (lambda b: b["settings"].__setitem__("budget", 2), "budget"),
    (lambda b: b["input"].__setitem__("arrivals", [5, 3]), "sorted"),
    (lambda b: b.__setitem__("trials", 2), "adaptive search"),
    (lambda b: b.update(policy="paired"), "exactly one"),
    (lambda b: b["input"].pop("arrivals"), "Invalid request"),
    (lambda b: b["input"].update(rate=100, surge=350), "at most 4500"),
])
def test_rejects_invalid_requests(client, mutate, needle):
    body = copy.deepcopy(REQ)
    mutate(body)
    msg = err(post(client, body), 422)
    assert needle.split()[0].lower() in msg.lower() or needle in msg


def test_rejects_non_finite_and_non_json(client):
    err(post(client, None, raw=json.dumps(REQ).replace("16", "NaN", 1)), 422)
    err(client.post("/api/v1/runs", content="x", headers={"Content-Type": "text/plain"}), 422)


def test_unknown_and_malformed_ids(client):
    err(client.get("/api/v1/runs/nope"), 404)
    err(client.get("/api/v1/runs/" + "a" * 81), 404)
    err(client.post("/api/v1/runs/nope/cancel"), 404)
    err(client.get("/api/v1/unknown"), 404)


def test_busy_and_not_ready(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "health", lambda: (True, "ready"))
    monkeypatch.setattr(api, "project", lambda body: Fake(700))
    c = TestClient(api.create_app(Idle(tmp_path), dist=tmp_path / "nodist"))
    assert "in progress" in err(post(c, REQ), 409)
    monkeypatch.setattr(runner, "health", lambda: (False, "Testbed binary missing. Run backend/setup.ps1 to build it."))
    c2 = TestClient(api.create_app(Manager(tmp_path / "b"), dist=tmp_path / "nodist"))
    c2.app.state  # noqa: B018
    assert "setup.ps1" in err(post(c2, REQ), 503)
    h = c2.get("/api/v1/health").json()
    wire.check("health", h)
    assert h["ready"] is False


def test_recovery_marks_interrupted_jobs_failed(tmp_path):
    d = tmp_path / "run-x"
    d.mkdir()
    job = {"version": "reflow.v1", "id": "run-x", "request": REQ, "status": "running", "message": "Round 2", "trials": [], "decision": None}
    (d / "job.json").write_text(json.dumps(job))
    m = Manager(tmp_path)
    j = m.get("run-x")
    wire.validate_job(j)
    assert j["status"] == "failed" and "Interrupted" in j["message"] and j["decision"] is None


def test_order_cap_uses_the_projected_schedule(tmp_path, monkeypatch):
    """Expected counts just under the cap are no longer rejected early; the exact projected count decides."""
    monkeypatch.setattr(runner, "health", lambda: (True, "ready"))
    got = []

    class Capture(Manager):
        def submit(self, request, first=None):
            got.append(len(first.schedule))
            raise RuntimeError("run-busy")

    req = copy.deepcopy(REQ)
    req["input"].update(rate=100, surge=258)  # about 4,296 expected orders: rejected by the old 95% rule
    assert wire.expected_orders(req["input"]) > 4275
    c = TestClient(api.create_app(Capture(tmp_path), dist=tmp_path / "nodist"))
    monkeypatch.setattr(api, "project", lambda body: Fake(4500))
    err(post(c, req), 409)
    assert got == [4500]
    monkeypatch.setattr(api, "project", lambda body: Fake(4501))
    assert "4501 orders" in err(post(c, req), 422)


def test_recovery_leaves_jobs_of_a_live_manager_alone(tmp_path):
    first = Manager(tmp_path)
    d = tmp_path / "run-live"
    d.mkdir()
    job = {"version": "reflow.v1", "id": "run-live", "request": REQ, "status": "running", "message": "Round 2", "trials": [], "decision": None}
    (d / "job.json").write_text(json.dumps(job))
    (d / "owner.json").write_text(json.dumps(first._owner()))
    Manager(tmp_path)  # a second service over the same artifacts
    assert json.loads((d / "job.json").read_text())["status"] == "running"
    (d / "owner.json").write_text(json.dumps(first._owner() | {"released": True}))
    Manager(tmp_path)
    assert json.loads((d / "job.json").read_text())["status"] == "failed"


def test_client_gone_during_first_projection_submits_nothing(tmp_path, monkeypatch):
    """The disconnect check runs after the first projection and before submit. It narrows a race; it is not idempotency."""
    from starlette.requests import Request

    monkeypatch.setattr(runner, "health", lambda: (True, "ready"))
    calls = []

    class Count(Manager):
        def submit(self, request, first=None):
            calls.append(request)
            raise RuntimeError("run-busy")

    async def gone(self):
        return True

    c = TestClient(api.create_app(Count(tmp_path), dist=tmp_path / "nodist"))
    monkeypatch.setattr(api, "project", lambda body: Fake(100))
    monkeypatch.setattr(Request, "is_disconnected", gone)
    assert "disconnected" in err(post(c, REQ), 409)
    assert calls == []


def test_capabilities_list_the_fast_check(client):
    r = client.get("/api/v1/capabilities")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    wire.check("capabilities", r.json())
    assert r.json()["policies"] == ["paired", "search", "fast"]


@pytest.mark.parametrize("trials", [1, 2, 4, 6, 12])
def test_fast_check_accepts_only_five_trials(client, trials):
    req = copy.deepcopy(REQ) | {"policy": "fast", "trials": trials}
    assert "rounds 4 and 5" in err(post(client, req), 422)


def test_fast_check_with_five_trials_reaches_submission(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "health", lambda: (True, "ready"))
    got = []

    class Capture(Manager):
        def submit(self, request, first=None):
            got.append(request)
            raise RuntimeError("run-busy")

    c = TestClient(api.create_app(Capture(tmp_path), dist=tmp_path / "nodist"))
    monkeypatch.setattr(api, "project", lambda body: Fake(100))
    err(post(c, copy.deepcopy(REQ) | {"policy": "fast", "trials": 5}), 409)
    assert got and got[0]["policy"] == "fast" and got[0]["trials"] == 5
