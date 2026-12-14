"""Acquisition cost and precision: posterior fit + one-step KG on CPU and CUDA, FP64 (product) vs FP32 (comparison).

Posteriors are conditioned on real dev observations (rounds 1-3 of the collection design). Reports p50/p95 wall
time, CUDA allocated/reserved peaks and nvidia-smi usage, and whether FP32 or the device changes the chosen action.

    python backend/bench/acq.py            -> data/bench/acquisition.json
"""

from __future__ import annotations

import json
import statistics
import subprocess
import time

import numpy as np
import torch

from cache import ArmStore, ProjStore
from manifest import DATA, split
from reflow import design, posterior
from reflow.config import cost
from reflow.jobs import add_residuals


def smi_used() -> int | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], capture_output=True,
                             text=True, timeout=10)
        return int(out.stdout.strip().splitlines()[0])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def as32(post: posterior.Posterior) -> posterior.Posterior:
    t = post.tab
    f = lambda x: x.to(torch.float32)
    tab = posterior.Table(t.masks, t.groups, t.n, f(t.S), f(t.P), f(t.F), f(t.z0), f(t.k0), f(t.cost))
    return posterior.Posterior(tab, f(post.mu), f(post.C), post.jitter, post.fit_time, post.hyper, post.opt)


def kg_run(post, goal, acts, device, fp32):
    design.DT = torch.float32 if fp32 else torch.float64
    try:
        return design.knowledge_gradient(as32(post) if fp32 else post, goal, acts, device=device)
    finally:
        design.DT = torch.float64


def main():
    torch.set_num_threads(6)
    hyper = posterior.load_hyper()
    projs, store = ProjStore(), ArmStore(allow_measure=False)
    plan = json.loads((DATA / "devval.json").read_text())
    ws = [w for w in split("dev") if w.id in plan][::6][:4]
    configs = [("cpu", False), ("cpu", True)] + ([("cuda", False), ("cuda", True)] if torch.cuda.is_available() else [])
    rows = []
    for w in ws:
        p1 = projs.get(w, 1)
        for budget in (1, 3, 5, 10):
            feas = [m for m in range(64) if cost(m) <= budget]
            tab = posterior.build_table(feas, p1, True)
            obs = posterior.Obs()
            for t, m in enumerate(plan[w.id]["masks"][:3], start=1):
                if m not in feas:
                    continue
                pt = projs.get(w, t)
                b, c = store.arm(w, t, pt, "b", 0), store.arm(w, t, pt, "c", m)
                if b.quality["ok"] and c.quality["ok"]:
                    add_residuals(obs, tab, pt, t, [(0, b), (m, c)])
            fit = []
            for _ in range(5):
                t0 = time.perf_counter()
                post = posterior.condition(tab, obs, hyper, posterior.Options())
                fit.append(time.perf_counter() - t0)
            goal = design.Goal(w.request["settings"]["target"] / 100)
            acts = [m for m in feas if m != 0] or [0]
            ref = None
            for device, fp32 in configs:
                times, res = [], None
                if device == "cuda":
                    torch.cuda.synchronize()
                    torch.cuda.reset_peak_memory_stats()
                for rep in range(6):
                    t0 = time.perf_counter()
                    res = kg_run(post, goal, acts, device, fp32)
                    if device == "cuda":
                        torch.cuda.synchronize()
                    if rep:
                        times.append(time.perf_counter() - t0)
                kg = res["kg"]
                best = max(kg, key=lambda a: (kg[a], -a))
                row = {"workload": w.id, "budget": budget, "plans": len(feas), "obs": len(obs), "device": device,
                       "precision": "fp32" if fp32 else "fp64", "fitP50s": statistics.median(fit),
                       "kgP50s": statistics.median(times), "kgP95s": float(np.percentile(times, 95)), "best": best}
                if device == "cuda":
                    row.update(allocatedPeakMiB=torch.cuda.max_memory_allocated() / 2**20,
                               reservedPeakMiB=torch.cuda.max_memory_reserved() / 2**20, smiUsedMiB=smi_used())
                if ref is None:
                    ref = (kg, best)
                else:
                    a = np.array([ref[0][k] for k in acts])
                    b = np.array([kg[k] for k in acts])
                    row.update(sameChoice=best == ref[1], maxAbsKgDiff=float(np.abs(a - b).max()))
                rows.append(row)
                print(json.dumps(row), flush=True)
    (DATA / "acquisition.json").write_text(json.dumps({"rows": rows, "torch": torch.__version__,
                                                        "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None},
                                                       indent=1))


if __name__ == "__main__":
    main()
