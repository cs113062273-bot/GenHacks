"""Small native smoke test of the corrected harness, in a new experiment directory.

    python backend/ob/smoke.py --data data/ob-smoke

Starts the stack if it is not running (startup includes the gRPC readiness checkouts),
then measures three 10-second runs with the schema-2 mesh: fault-free; the payment-email
incident with retry on Charge and a queue for the confirmation email; the same request
again, which must be reused from disk, not measured. It checks the dispatch counters,
the asynchronous accounting, the manifest and the setup accounting, writes smoke.json
and stops the stack if it started it. This is a check of the harness, not an experiment:
it re-measures none of the 66 published conditions.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loop  # noqa: E402
import measure  # noqa: E402
import spec  # noqa: E402
import stack  # noqa: E402
from scenarios import SCENARIOS  # noqa: E402  (harness side)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    loop.DATA = ap.parse_args().data.resolve()
    loop.writable()
    started = not all(stack.status().values())
    if started:
        stack.start()
    try:
        sc = SCENARIOS["payment-email"]
        faults = {r: {"scale": 1.0, **f} for r, f in sc["faults"].items()}
        acts = [spec.Action("retry", "Charge", 1), spec.Action("async", "SendOrderConfirmation")]
        runs = {
            "fault-free": dict(faults={}, policy={}, rate=20.0, seed=7_100_000, seconds=10.0, deadline=spec.DEADLINE_MS, meta={"role": "smoke"}),
            "payment-email-retry-queue": dict(faults=faults, policy=spec.policy(acts, 3), rate=20.0, seed=7_100_001, deadline=spec.DEADLINE_MS,
                                              seconds=10.0, meta={"role": "smoke"}),
        }
        out = {}
        for name, cfg in runs.items():
            t0 = time.time()
            meta = measure.run(loop.DATA / "smoke" / name, **cfg)
            out[name] = {"wall_s": round(time.time() - t0, 1), "accounting": meta["accounting"],
                         "warmup": meta["warmup"], "mesh": meta["mesh"]}
        t0 = time.time()
        again = measure.run(loop.DATA / "smoke" / "payment-email-retry-queue", **runs["payment-email-retry-queue"])
        out["identical-request-reused_s"] = round(time.time() - t0, 2)

        calls = [json.loads(l) for l in (loop.DATA / "smoke" / "payment-email-retry-queue" / "calls.jsonl")
                 .read_text(encoding="utf-8").splitlines() if l]
        charge = [c for c in calls if c["method"] == "Charge"]
        counters = {k: sum(c[k] for c in charge) for k in ("attempts", "pre_dispatch_refusals",
                                                             "cancelled_before_dispatch", "forwarded", "unknown_outcome")}
        out["charge"] = {"calls": len(charge), **counters,
                         "retried_after_forwarding": sum(c["forwarded"] > 1 for c in charge)}
        mesh = again["mesh"]
        checks = {
            "schema 2 log": mesh.get("schema") == 2 and all("forwarded" in c for c in calls),
            "refusals were retried": counters["pre_dispatch_refusals"] > 0 and counters["attempts"] > len(charge),
            "no attempt forwarded twice": out["charge"]["retried_after_forwarding"] == 0,
            "attempts = refusals + cancelled + forwarded": counters["attempts"] == counters["pre_dispatch_refusals"]
            + counters["cancelled_before_dispatch"] + counters["forwarded"],
            "queue accepted = delivered + failed": mesh["async_accepted"] == mesh["async_delivered"] + mesh["async_failed"],
            "no setup failures": all(v["accounting"]["setup_failed"] == 0 for k, v in out.items() if isinstance(v, dict) and "accounting" in v),
            "manifest verified": bool(measure.verify(loop.DATA / "smoke" / "fault-free", measure.manifest(**runs["fault-free"]))),
            "identical request reused": out["identical-request-reused_s"] < 5,
        }
        out["checks"] = checks
        (loop.DATA / "smoke.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
        print(json.dumps(out, indent=1))
        if not all(checks.values()):
            raise SystemExit("smoke test failed: " + ", ".join(k for k, v in checks.items() if not v))
    finally:
        if started:
            stack.stop()


if __name__ == "__main__":
    main()
