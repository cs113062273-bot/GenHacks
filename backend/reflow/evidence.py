"""Job artifacts: atomic JSON, environment record, per-round analysis and report.md."""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

from . import aggregate
from .config import tuned_cost, LAB, NODE, cost, plan_name


def write_json(path: Path, data, indent: int | None = 1) -> None:
    """Write to a temporary file in the same directory, then replace atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=indent, ensure_ascii=False, allow_nan=False)
    os.replace(tmp, path)


def _run(argv: list[str]) -> str:
    try:
        out = subprocess.run(argv, capture_output=True, timeout=20)
        return out.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


@lru_cache(maxsize=1)
def environment() -> dict:
    import numpy
    import psutil
    import torch

    lab = _run([str(LAB), "version"])
    gpu = _run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"])
    return {
        "python": sys.version.split()[0],
        "torch": torch.__version__,
        "cuda": torch.version.cuda,
        "numpy": numpy.__version__,
        "node": _run([NODE, "--version"]),
        "lab": json.loads(lab) if lab.startswith("{") else lab,
        "os": platform.platform(),
        "cpu": {"logical": psutil.cpu_count(), "physical": psutil.cpu_count(logical=False)},
        "ramGiB": round(psutil.virtual_memory().total / 2**30, 1),
        "gpu": gpu,
    }


def gpu_used_mib() -> int | None:
    s = _run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"])
    return int(s.splitlines()[0]) if s[:1].isdigit() else None


def round_analysis(base: aggregate.Arm, cand: aggregate.Arm, mask: int, sim_base: dict, sim_cand: dict) -> dict:
    """Paired table, sensitivity of the interval to block width, regressions with traces."""
    p = aggregate.pair(base, cand)
    ci, info = aggregate.gain_ci(base, cand)
    sens = {}
    for w in (500, 2000):
        c, i = aggregate.gain_ci(base, cand, width_ms=w)
        sens[str(w)] = {"gainCI": c, **i}
    regressed = [int(i) for i in ((base.success == 1) & (cand.success == 0)).nonzero()[0]]
    rescued = [int(i) for i in ((base.success == 0) & (cand.success == 1)).nonzero()[0]]
    ids = regressed[:20] + rescued[:10]
    db = aggregate.diagnose(base.path, ids)
    dc = aggregate.diagnose(cand.path, ids)
    detail = []
    for i in ids:
        a, b = db[i], dc[i]
        detail.append({
            "id": i, "display": i + 1, "change": "regressed" if i in regressed else "rescued",
            "baseline": a, "candidate": b,
            "waitChangeMs": None if a.get("queueMs") is None or b.get("queueMs") is None else round(b["queueMs"] - a["queueMs"], 3),
        })
    return {
        "mask": mask,
        "plan": plan_name(mask),
        **p,
        "gainCI": ci,
        "blocks": info,
        "sensitivity": sens,
        "measuredGain": (cand.counts["onTime"] - base.counts["onTime"]) / base.counts["offered"],
        "simulated": {"baseline": _sim_counts(sim_base), "candidate": _sim_counts(sim_cand)},
        "groups": {"baseline": base.groups, "candidate": cand.groups},
        "quality": {"baseline": base.quality, "candidate": cand.quality},
        "crosscheck": {"baseline": base.crosscheck, "candidate": cand.crosscheck},
        "orders": detail,
        "regressedIds": regressed,
    }


def _sim_counts(r: dict) -> dict:
    return {k: r[k] for k in ("offered", "onTime", "attempts", "p95Ms", "orphanMs", "waves")}


def interaction(mask: int, proj, measured: dict[int, int] | None = None) -> dict | None:
    """successes(ij) - successes(i) - successes(j) + successes(0) for a two-action plan."""
    bits = [1 << i for i in range(6) if mask >> i & 1]
    if len(bits) != 2:
        return None
    i, j = bits
    cells = (mask, i, j, 0)
    if measured and all(c in measured for c in cells):
        v = measured[mask] - measured[i] - measured[j] + measured[0]
        return {"value": v, "source": "measured", "cells": {plan_name(c): measured[c] for c in cells}}
    s = {c: proj.results[c]["onTime"] for c in cells}
    return {"value": s[mask] - s[i] - s[j] + s[0], "source": "simulation", "cells": {plan_name(c): s[c] for c in cells}}


def report(job: dict, rounds: list[dict], manifest: dict) -> str:
    """Readable handoff. Every number is copied from job.json or round records."""
    r = job["request"]
    lines = [f"# Reflow run {job['id']}", "",
             f"Status **{job['status']}** · policy {r['policy']} · up to {r['trials']} trials · seed {r['input']['seed']} · "
             f"target {r['settings']['target']}% · budget {r['settings']['budget']} points", "",
             "Controlled local testbed: six loopback HTTP services with injected demand and failures. No real cards, stores or "
             "customers. A verdict is not a deployment approval.", ""]
    if "tuning" in r:
        lines += ["Tuned settings", "", json.dumps(r["tuning"], sort_keys=True), ""]
    d = job["decision"]
    if d:
        lines += [f"## Decision: {d['verdict']} · {plan_name(d['mask'])} (cost {tuned_cost(r['tuning']) if 'tuning' in r else cost(d['mask']):g})", "", d["detail"], ""]
    lines += ["## Trials", "", "| # | Phase | Plan | Incident on time | Plan on time | Rescued | Regressed | Predicted gain | Measured gain | 95% interval |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for t in job["trials"]:
        b, c = t["baseline"], t["candidate"]
        g = (c["onTime"] - b["onTime"]) / b["offered"]
        pg = "–" if t["predictedGain"] is None else f"{100 * t['predictedGain']:+.1f} pp"
        ci = "–" if t["gainCI"] is None else f"{100 * t['gainCI'][0]:+.1f} to {100 * t['gainCI'][1]:+.1f} pp"
        lines.append(f"| {t['index']} | {t['phase']} | {plan_name(t['mask'])} | {b['onTime']}/{b['offered']} | {c['onTime']}/{c['offered']} | "
                     f"{t['rescued']} | {t['regressed']} | {pg} | {100 * g:+.1f} pp | {ci} |")
    lines += ["", "## Why each trial ran", ""]
    for t in job["trials"]:
        lines.append(f"{t['index']}. {t['reason']}")
    for rd in rounds:
        lines += ["", f"## Round {rd['round']} · {rd['phase']} · {plan_name(rd['mask'])}", ""]
        q = rd.get("quality")
        if q:
            for arm in ("baseline", "candidate"):
                lag = q[arm]["dispatchLag"]
                lines.append(f"- {arm}: dispatch lag p50/p95/max {lag['p50Us'] / 1000:.2f}/{lag['p95Us'] / 1000:.2f}/{lag['maxUs'] / 1000:.2f} ms, "
                             f"misses {q[arm]['misses']}, drain {q[arm]['drainMs']:.0f} ms, quality {'ok' if q[arm]['ok'] else '; '.join(q[arm]['reasons'])}")
        if rd.get("table"):
            tb = rd["table"]
            lines.append(f"- Paired 2×2: both {tb['both']}, incident only {tb['baselineOnly']}, plan only {tb['candidateOnly']}, neither {tb['neither']}")
        if rd.get("top"):
            lines.append("- Before measurement, top candidates by knowledge gradient: " + "; ".join(
                f"{plan_name(x['mask'])} KG {x['kg']:.4f}, P(pass) {100 * x['pPass']:.0f}%" for x in rd["top"]))
        regs = rd.get("regressed") or []
        if regs:
            lines.append(f"- {len(rd.get('regressedIds', []))} regressed orders. First examples (display ID, baseline trace → plan trace, wait change):")
            for o in regs[:5]:
                lines.append(f"  - #{o['display']}: {o['baseline']['trace']} → {o['candidate']['trace']}, queue {o['waitChangeMs']:+.1f} ms, "
                             f"plan branches {o['candidate'].get('branches')}")
        if rd.get("invalid"):
            lines.append(f"- Round invalid: {rd['invalid']}")
    if manifest.get("interaction"):
        it = manifest["interaction"]
        lines += ["", f"Interaction of the two chosen actions: {it['value']:+d} orders ({it['source']})."]
    lines += ["", "## Model and environment", "", f"- Prior: {manifest['hyper']}", f"- Environment: {json.dumps(manifest['environment'])}",
              "", "Raw evidence: arms/*/orders.jsonl, spans.jsonl, queues.jsonl, offered.jsonl, otel.jsonl; projections in projection/; "
              "pre-measurement decisions in rounds/*/decision.json."]
    return "\n".join(lines) + "\n"
