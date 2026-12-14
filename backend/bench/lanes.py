"""Run a bench script in N parallel measurement lanes, each pinned to its own performance cores.

    python backend/bench/lanes.py 2 run.py test --policies main

Lane k gets REFLOW_LANES=k/N; the script keeps workloads[k::N]. Every workload, with all of its policies
and its label pair, stays in one lane, so a within-workload comparison never mixes lanes. Child processes
(lab.exe) inherit the lane's CPU affinity; efficiency cores are left to the OS. Lanes are used only after
lanecheck.py passes (data/bench/lanecheck.json).
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[1] / "data" / "bench"


def perf_cores() -> list[list[int]]:
    """Logical processors of the highest efficiency class, grouped by physical core (Windows)."""
    k = ctypes.windll.kernel32
    n = ctypes.c_ulong(0)
    k.GetSystemCpuSetInformation(None, 0, ctypes.byref(n), None, 0)
    buf = ctypes.create_string_buffer(n.value)
    if not k.GetSystemCpuSetInformation(buf, n, ctypes.byref(n), None, 0):
        raise OSError("GetSystemCpuSetInformation failed")
    raw, off, rows = buf.raw, 0, []
    while off < n.value:
        size = int.from_bytes(raw[off:off + 4], "little")
        rows.append((raw[off + 14], raw[off + 15], raw[off + 18]))  # logical index, core index, efficiency class
        off += size
    top = max(r[2] for r in rows)
    cores: dict[int, list[int]] = {}
    for lp, core, eff in rows:
        if eff == top:
            cores.setdefault(core, []).append(lp)
    return [cores[c] for c in sorted(cores)]


def lane_cpus(n: int) -> list[list[int]]:
    cores = perf_cores()
    per = len(cores) // n
    if per < 2:
        raise SystemExit(f"{len(cores)} performance cores cannot host {n} lanes")
    return [[lp for c in cores[i * per:(i + 1) * per] for lp in c] for i in range(n)]


def main() -> int:
    n, script, args = int(sys.argv[1]), sys.argv[2], sys.argv[3:]
    cpus = lane_cpus(n)
    procs = []
    for k in range(n):
        env = dict(os.environ, REFLOW_LANES=f"{k}/{n}")
        log = (DATA / f"lane{k}-{Path(script).stem}.log").open("a", encoding="utf-8")
        log.write(f"=== {time.strftime('%F %T')} {script} {' '.join(args)} · cpus {cpus[k]}\n")
        log.flush()
        p = subprocess.Popen([sys.executable, script, *args], cwd=HERE, env=env, stdout=log, stderr=subprocess.STDOUT)
        psutil.Process(p.pid).cpu_affinity(cpus[k])
        procs.append((p, log))
        print(f"lane {k}: pid {p.pid} cpus {cpus[k]}", flush=True)
    codes = []
    for p, log in procs:
        codes.append(p.wait())
        log.close()
    print("lane exit codes", codes, flush=True)
    return max(codes)


if __name__ == "__main__":
    sys.exit(main())
