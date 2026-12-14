"""Measurement overhead: the same arm with OTel tracing + JSONL spans (product), JSONL spans only, and neither.

Configurations alternate within each repetition so slow drifts of the machine hit all three alike.

    python backend/bench/overhead.py [--reps 3]      -> data/bench/overhead.json
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics

from cache import ProjStore
from manifest import DATA, split
from reflow import aggregate, runner

CONFIGS = {"otel+spans": (True, True), "spans": (False, True), "none": (False, False)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    a = ap.parse_args()
    w = split("dev")[1]
    proj = ProjStore().get(w, 1)
    root = DATA / "overhead"
    rows = []
    for mask in (0, 10):
        for rep in range(a.reps):
            order = list(CONFIGS) if rep % 2 == 0 else list(CONFIGS)[::-1]
            for name in order:
                tracing, spans = CONFIGS[name]
                d = root / f"m{mask}-{name}-{rep}"
                if d.exists():
                    shutil.rmtree(d)
                spec = proj.arm_spec("overhead", f"{name}-{rep}", mask, w.request["input"], tracing=tracing, spans=spans)
                run = runner.run_arm(spec, d, profile=w.profile, tail_seed=w.tail_seed)
                arm = aggregate.load_arm(d, proj.schedule, w.request["input"]["deadline"])
                sizes = {f.name: f.stat().st_size for f in d.glob("*.jsonl")}
                row = {"mask": mask, "config": name, "rep": rep, "onTime": arm.counts["onTime"], "offered": arm.counts["offered"],
                       "p95Ms": arm.counts["p95Ms"], "cpuSeconds": run.cpu_seconds, "rssPeak": run.rss_peak, "wall": run.wall,
                       "lagP95Us": arm.quality["dispatchLag"]["p95Us"], "quality": arm.quality["ok"], "bytes": sizes}
                rows.append(row)
                print(json.dumps(row), flush=True)
                for f in d.glob("*.jsonl"):
                    f.unlink()  # keep summaries only
    summary = {}
    for mask in (0, 10):
        for name in CONFIGS:
            rs = [r for r in rows if r["mask"] == mask and r["config"] == name]
            summary[f"m{mask}/{name}"] = {k: statistics.median([r[k] for r in rs if r[k] is not None])
                                          for k in ("onTime", "p95Ms", "cpuSeconds", "lagP95Us", "rssPeak")}
    (DATA / "overhead.json").write_text(json.dumps({"workload": w.id, "rows": rows, "median": summary}, indent=1))
    for k, v in summary.items():
        print(k, v)


if __name__ == "__main__":
    main()
