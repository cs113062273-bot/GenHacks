"""Harness side: run one measurement on the live Online Boutique stack.

Only this module and scenarios.py know the injected fault. A run writes its
manifest (versions, seed, rate, window, deadline, faults, policies, condition, plan
digest), proves the stack ready with recorded fault-free checkouts, configures the
mesh, drives checkout with obload and stores orders.jsonl, calls.jsonl and meta.json.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import time
import urllib.request
from pathlib import Path

from spec import DEADLINE_MS, SECONDS

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "backend" / ".tools" / "obbin"
CONTROL = "http://127.0.0.1:19000"


def _post(path: str, body: bytes = b"") -> dict:
    req = urllib.request.Request(CONTROL + path, data=body, method="POST")
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read() or b"{}")


def injector(faults: dict[str, dict]) -> dict[str, dict]:
    """{route: {delay_p, delay_median_ms, delay_sigma, scale, abort_p}} -> mesh fault JSON."""
    return {r: {"delay_p": f.get("delay_p", 0.0),
                "delay_median_ms": f.get("delay_median_ms", 0.0) * f.get("scale", 1.0),
                "delay_sigma": f.get("delay_sigma", 0.0), "abort_p": f.get("abort_p", 0.0)}
            for r, f in faults.items()}


class Mismatch(RuntimeError):
    """A stored run does not match what was asked for, or its files are incomplete."""


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def versions() -> dict:
    """What produced a run: binaries, upstream commit, planner version."""
    import spec
    ob = ROOT / "backend" / ".tools" / "ob"
    try:
        commit = subprocess.run(["git", "-C", str(ob), "rev-parse", "HEAD"], capture_output=True,
                                text=True, timeout=10).stdout.strip()
    except OSError:
        commit = ""
    return {"obmesh": _sha(BIN / "obmesh.exe"), "obload": _sha(BIN / "obload.exe"),
            "upstream_commit": commit, "planner": spec.PLANNER}


def manifest(*, faults, policy, rate, seed, seconds, deadline, meta) -> dict:
    routes = {}
    for r in sorted(set(faults) | set(policy)):
        routes[r] = {"fault": injector({r: faults.get(r, {})})[r], "policy": policy.get(r, {})}
    return {"manifest": 1, "versions": versions(), "seed": seed, "rate": rate, "seconds": seconds,
            "deadline": deadline, "routes": routes, "meta": meta or {}}


def _diff(a, b, path="") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            out += _diff(a.get(k, "<missing>"), b.get(k, "<missing>"), f"{path}.{k}" if path else k)
        return out
    if isinstance(a, float) or isinstance(b, float):
        try:
            return [] if abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(a))) else [f"{path}: {a!r} != {b!r}"]
        except (TypeError, ValueError):
            pass
    return [] if a == b else [f"{path}: {a!r} != {b!r}"]


def accounting(orders: list[dict], deadline: float) -> dict:
    """Offered orders, orders lost in cart setup (never reached checkout), PlaceOrder sent,
    succeeded, succeeded within the deadline."""
    setup = sum(o["code"].startswith("SETUP") for o in orders)
    ok = sum(o["code"] == "OK" for o in orders)
    return {"offered": len(orders), "setup_failed": setup, "placed": len(orders) - setup, "ok": ok,
            "on_time": sum(o["code"] == "OK" and o["ms"] <= deadline for o in orders)}


def verify(out: Path, want: dict | None = None, legacy: dict | None = None) -> dict:
    """Check a stored run against the manifest it should match (new runs) or the meta fields
    it should carry (schema-1 runs), and check its files are complete. Raises Mismatch."""
    import spec
    where = str(out)
    if not (out / "meta.json").exists():
        raise Mismatch(f"{where}: no meta.json (run missing or interrupted)")
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    errs = []
    if want is not None:
        if not (out / "manifest.json").exists():
            raise Mismatch(f"{where}: no manifest.json; read schema-1 runs through the historical path")
        have = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        errs += _diff(have, want)
        if meta.get("manifest_sha256") != _sha(out / "manifest.json"):
            errs.append("meta.manifest_sha256 does not match manifest.json")
    if legacy is not None:
        errs += _diff({k: meta.get(k, "<missing>") for k in legacy}, legacy)
    for f in ("orders.jsonl", "calls.jsonl"):
        if not (out / f).exists():
            errs.append(f"{f} missing")
    if errs:
        raise Mismatch(f"{where}: " + "; ".join(errs[:8]))
    orders = [json.loads(l) for l in (out / "orders.jsonl").read_text(encoding="utf-8").splitlines() if l]
    calls = sum(1 for l in (out / "calls.jsonl").read_text(encoding="utf-8").splitlines() if l)
    ids = [o["i"] for o in orders]
    if len(orders) != meta["load"]["orders"]:
        errs.append(f"orders.jsonl has {len(orders)} orders, meta.load.orders {meta['load']['orders']}")
    if sum(o["code"] == "OK" and o["ms"] <= meta["deadline"] for o in orders) != meta["load"]["ok"]:
        errs.append("on-time OK count differs from meta.load.ok")
    if len(set(ids)) != len(ids) or sorted(ids) != list(range(len(ids))):
        errs.append("order ids not unique and contiguous")
    if calls != meta["mesh"]["calls"]:
        errs.append(f"calls.jsonl has {calls} calls, meta.mesh.calls {meta['mesh']['calls']}")
    span = meta["seconds"] * 1000
    if orders and (max(o["at"] for o in orders) > span or max(o["at"] for o in orders) < 0.9 * span):
        errs.append("arrivals do not cover the run window")
    n = [0] * len(spec.COHORTS)
    for o in orders:
        n[spec.cohort(len(o["items"]))] += 1
    if not all(n):
        errs.append(f"empty cart-size cohort {n}")
    if errs:
        raise Mismatch(f"{where}: " + "; ".join(errs))
    return meta


def warmup(out: Path, tries: int = 3) -> dict:
    """gRPC readiness: real checkouts through the whole path with no fault, recorded apart
    from the run. Raises if the stack never answers every order."""
    for i in range(tries):
        _post("/config", json.dumps({"seed": 0, "routes": {}}).encode())
        f = out / f"warmup-{i}.jsonl"
        p = subprocess.run([str(BIN / "obload.exe"), "-rate", "5", "-seconds", "3", "-seed", str(9_000_000 + i),
                            "-deadline", "2000", "-out", str(f)], capture_output=True, text=True, timeout=120)
        if p.returncode == 0:
            load = json.loads(p.stdout)
            if load["orders"] and load["ok"] == load["orders"]:
                return {"tries": i + 1, **load}
    raise RuntimeError(f"stack not ready after {tries} warmups: {out}")


def run(out: Path, *, faults: dict[str, dict], policy: dict[str, dict], rate: float, seed: int,
        seconds: float = SECONDS, deadline: float = DEADLINE_MS, meta: dict | None = None) -> dict:
    """Measure one condition into its own directory. A directory that already holds a run is
    reused only if its manifest matches this request exactly and its files are complete;
    anything else stops with the differing fields. Nothing is overwritten or redrawn."""
    want = manifest(faults=faults, policy=policy, rate=rate, seed=seed, seconds=seconds,
                    deadline=deadline, meta=meta)
    if (out / "meta.json").exists() or (out / "manifest.json").exists():
        return verify(out, want)
    out.mkdir(parents=True, exist_ok=True)
    (out / "manifest.json").write_text(json.dumps(want, indent=1), encoding="utf-8")
    ready = warmup(out)
    _post("/config", json.dumps({"seed": seed, "routes": want["routes"]}).encode())
    t0 = time.time()
    p = subprocess.run([str(BIN / "obload.exe"), "-rate", f"{rate:.4f}", "-seconds", str(seconds),
                        "-seed", str(seed), "-deadline", str(deadline), "-out", str(out / "orders.jsonl")],
                       capture_output=True, text=True, timeout=seconds + 120)
    if p.returncode:
        raise RuntimeError(p.stderr)
    dump = _post("/dump?path=" + urllib.request.pathname2url(str(out / "calls.jsonl")).lstrip("/"))
    orders = [json.loads(l) for l in (out / "orders.jsonl").read_text(encoding="utf-8").splitlines() if l]
    acc = accounting(orders, deadline)
    m = {"seed": seed, "rate": rate, "seconds": seconds, "deadline": deadline, "hidden": want["routes"],
         "load": json.loads(p.stdout), "mesh": dump, "accounting": acc, "warmup": ready,
         "environment_anomaly": acc["setup_failed"] > 0, "manifest_sha256": _sha(out / "manifest.json"),
         "wall_s": round(time.time() - t0, 1), **(meta or {})}
    (out / "meta.json").write_text(json.dumps(m, indent=1), encoding="utf-8")
    if acc["setup_failed"]:
        print(f"environment anomaly: {acc['setup_failed']} orders failed in cart setup in {out}; kept, not redrawn",
              flush=True)
    return verify(out, want)
