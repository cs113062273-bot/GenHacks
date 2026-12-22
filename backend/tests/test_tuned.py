from copy import deepcopy
import json
import pytest

from reflow import wire, design, projection
from reflow.config import REPO, tuned_cost

RECORDS = json.loads((REPO / "docs/evidence/seed-271/receipts.json").read_text())
BODY = RECORDS[0]["report"]["request"]


def test_exact_settings_project_without_mask_fallback():
    req = wire.validate_request(deepcopy(BODY))
    assert tuned_cost(req["tuning"]) == 6.5
    p = projection.project(req)
    assert p.ranking == [64]
    assert p.results[64]["policy"] == req["tuning"]
    assert p.results[64]["waves"][0] == {"onTime": 205, "offered": 218}
    assert len(p.draws[0][3]) == 4
    assert design.pct(207 / 218) == "94.95%"


@pytest.mark.parametrize("field,value", [
    ("timeout", 61), ("timeout", 460), ("retries", 4), ("drop", 1),
    ("jitter", None), ("pay", 13), ("ledger", 7), ("stock", 0), ("queue", 0),
])
def test_tuning_boundaries(field, value):
    req = deepcopy(BODY)
    req["tuning"][field] = value
    with pytest.raises(wire.WireError):
        wire.validate_request(req)


@pytest.mark.parametrize("overrides", [
    {"mask": 0}, {"trials": 3}, {"policy": "fast"}, {"policy": "search"},
    {"settings": {"budget": 6, "target": 95}}, {"tuning": None},
])
def test_no_silent_substitution(overrides):
    with pytest.raises(wire.WireError):
        wire.validate_request(BODY | overrides)


def test_recorded_jobs():
    for case in RECORDS:
        report = wire.validate_job(deepcopy(case["report"]))
        report["trials"][0]["mask"] = 10
        with pytest.raises(wire.WireError):
            wire.validate_job(report)
