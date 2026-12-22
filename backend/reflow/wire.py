"""reflow.v1 validation against the JSON Schemas generated from contracts/wire.ts.

The schemas are the authority. Semantic checks the schema cannot express
(budget, sorted arrivals, trial counts, schedule size) live here too.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache

from jsonschema import Draft202012Validator

from .config import tuned_cost, CONTRACTS, MAX_ORDERS, cost

NAMES = ("request", "health", "job", "trial", "error", "config", "capabilities")
POLICIES = ["paired", "search", "fast"]  # what this runner accepts; GET /api/v1/capabilities
FAST_TRIALS = 5  # fast confirms on rounds 4 and 5, the rounds ens_rank used in blind2


class WireError(ValueError):
    pass


@lru_cache(maxsize=None)
def validator(name: str) -> Draft202012Validator:
    schema = json.loads((CONTRACTS / f"{name}.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _reject_constant(c: str):
    raise WireError(f"Non-finite number {c} is not valid JSON.")


def parse_json(raw: bytes):
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise WireError("Body must be UTF-8 JSON.") from e
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except json.JSONDecodeError as e:
        raise WireError(f"Body is not valid JSON: {e.msg} at line {e.lineno}.") from e


def check(name: str, data) -> None:
    errors = sorted(validator(name).iter_errors(data), key=lambda e: list(e.absolute_path))
    if errors:
        e = errors[0]
        where = "/".join(str(p) for p in e.absolute_path) or "body"
        raise WireError(f"Invalid {name} at {where}: {e.message}")


def expected_orders(inp: dict) -> float:
    """Expected generated arrivals: 12 s of surge at rate*surge, 12 s off-peak at rate."""
    return inp["rate"] * inp["surge"] / 100 * 12 + inp["rate"] * 12


def validate_request(data) -> dict:
    """Structural then semantic validation. Raises WireError with one readable message."""
    check("request", data)
    inp, st = data["input"], data["settings"]
    if "tuning" in data and tuned_cost(data["tuning"]) > st["budget"] + 1e-9:
        raise WireError("The tuned plan exceeds its budget.")
    if cost(int(data["mask"])) > st["budget"]:
        raise WireError(f"The plan costs {cost(int(data['mask']))} points, above the budget of {st['budget']}.")
    arr = inp["arrivals"]
    if arr is not None and any(arr[i] < arr[i - 1] for i in range(1, len(arr))):
        raise WireError("Arrival times must be sorted in nondecreasing order.")
    if data["policy"] == "paired" and data["trials"] != 1:
        raise WireError("A paired run uses exactly one trial.")
    if data["policy"] == "search" and not 3 <= data["trials"] <= 12:
        raise WireError("An adaptive search uses 3 to 12 trials.")
    if data["policy"] == "fast" and data["trials"] != FAST_TRIALS:
        raise WireError(f"A fast check uses trials = {FAST_TRIALS}: two confirmations on rounds 4 and 5.")
    # Early rejection only where an exact count at or below the cap is practically impossible (expected count
    # 25% above it, many standard deviations of the arrival process); the API then checks the projected schedule.
    if arr is None and expected_orders(inp) > MAX_ORDERS * 1.25:
        raise WireError(f"This workload generates about {expected_orders(inp):.0f} orders; the local testbed accepts at most {MAX_ORDERS} per arm.")
    for k in ("target", "budget"):
        if isinstance(st[k], float) and not math.isfinite(st[k]):
            raise WireError("Settings must be finite.")
    return data


def validate_job(job: dict) -> dict:
    check("job", job)
    req = validate_request(job["request"])
    for t in job["trials"]:
        if (t["mask"] == 64) != ("tuning" in req) or ("tuning" in req and (t["phase"] != "confirm" or t["index"] != 1)):
            raise WireError("A tuned plan requires exactly one matching paired confirmation.")
        b, c = t["baseline"], t["candidate"]
        if b["offered"] != c["offered"] or any(x["offered"] != y["offered"] for x, y in zip(b["waves"], c["waves"])):
            raise WireError("Arms of a trial have different denominators.")
        if t["rescued"] - t["regressed"] != c["onTime"] - b["onTime"]:
            raise WireError("Rescued minus regressed does not match the on-time change.")
    idx = [t["index"] for t in job["trials"]]
    if idx != list(range(1, len(idx) + 1)):
        raise WireError("Trial indexes must be consecutive from 1.")
    if job["status"] == "completed":
        d = job["decision"]
        if not d or not any(t["phase"] == "confirm" and t["mask"] == d["mask"] for t in job["trials"]):
            raise WireError("A completed job needs a confirmation of its decision.")
    return job
