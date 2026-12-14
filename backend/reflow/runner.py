"""Launch, watch and tear down one measured arm of the Go testbed.

Only processes created here are tracked and killed. Inputs are fixed argv;
no URL, command or path from a request reaches this module.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from .config import DRAIN_LIMIT_MS, GOMAXPROCS, LAB, NETWORK, NODE, REPO


class Cancelled(Exception):
    pass


class ArmFailed(RuntimeError):
    pass


# Each live child is keyed to the cancel event of the job that started it, so cancelling one job
# can only stop that job's own processes.
_children: dict[subprocess.Popen, threading.Event | None] = {}
_lock = threading.Lock()


def kill_owned(cancel: threading.Event) -> int:
    """Terminate the live processes started under this cancel event only. Returns how many were stopped."""
    with _lock:
        procs = [p for p, owner in _children.items() if owner is cancel]
    n = 0
    for p in procs:
        if p.poll() is None:
            p.kill()
            n += 1
    return n


def kill_children() -> None:
    """Shutdown only: terminate every process this runner started and that is still alive."""
    with _lock:
        procs = list(_children)
    for p in procs:
        if p.poll() is None:
            p.kill()


def health() -> tuple[bool, str]:
    if not LAB.exists():
        return False, "Testbed binary missing. Run backend/setup.ps1 to build it."
    if not (REPO / "contracts" / "project.mjs").exists():
        return False, "contracts/project.mjs is missing."
    try:
        out = subprocess.run([str(LAB), "version"], capture_output=True, timeout=8)
        if out.returncode != 0:
            return False, "Testbed binary does not start: " + out.stderr.decode(errors="replace")[:200]
        node = subprocess.run([NODE, "--version"], capture_output=True, timeout=8)
        if node.returncode != 0 or not node.stdout.decode().startswith("v2"):
            return False, "Node.js 22 or newer is required for the projection."
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"Cannot start a local tool: {e}"
    return True, "Local runner ready. Six loopback services start per arm."


@dataclass
class ArmRun:
    out: Path
    returncode: int
    wall: float
    cpu_seconds: float
    rss_peak: int
    samples: list = field(default_factory=list)


def tcp_retransmits() -> int | None:
    """System-wide retransmitted TCP segments (Windows iphlpapi), to attribute transport stalls."""
    if os.name != "nt":
        return None
    import ctypes

    class MIB(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulong) for n in ("RtoAlgorithm", "RtoMin", "RtoMax", "MaxConn", "ActiveOpens", "PassiveOpens",
                                                  "AttemptFails", "EstabResets", "CurrEstab", "InSegs", "OutSegs", "RetransSegs",
                                                  "InErrs", "OutRsts", "NumConns")]

    m = MIB()
    if ctypes.windll.iphlpapi.GetTcpStatistics(ctypes.byref(m)) != 0:
        return None
    return int(m.RetransSegs)


def run_arm(spec: dict, out: Path, cancel: threading.Event | None = None, profile: str = "", tail_seed: int = 0,
            on_tick=None, network: str = NETWORK, units: float | None = None) -> ArmRun:
    """Run one arm to completion. Raises Cancelled or ArmFailed."""
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    spec_path = out / "spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    argv = [str(LAB), "run", "-spec", str(spec_path), "-out", str(out), "-gomaxprocs", str(GOMAXPROCS), "-drain", str(DRAIN_LIMIT_MS),
            "-net", network]
    retrans0 = tcp_retransmits()
    if profile:
        argv += ["-profile", profile, "-tailseed", str(tail_seed)]
    if units:
        argv += ["-units", f"{units:.6f}"]
    limit = max(spec["schedule"][-1], 0) / 1000 + spec["deadline"] / 1000 + DRAIN_LIMIT_MS / 1000 + 90
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with open(out / "lab.stdout", "wb") as so, open(out / "lab.stderr", "wb") as se:
        proc = subprocess.Popen(argv, stdout=so, stderr=se, cwd=out, creationflags=flags)
        with _lock:
            _children[proc] = cancel
        t0 = time.monotonic()
        ps = psutil.Process(proc.pid)
        cpu, rss, samples = 0.0, 0, []
        try:
            while proc.poll() is None:
                if cancel is not None and cancel.is_set():
                    proc.kill()
                    proc.wait()
                    raise Cancelled()
                if time.monotonic() - t0 > limit:
                    proc.kill()
                    proc.wait()
                    raise ArmFailed("testbed exceeded its time limit")
                try:
                    ct = ps.cpu_times()
                    mem = ps.memory_info().rss
                    cpu = ct.user + ct.system
                    rss = max(rss, mem)
                    samples.append((round(time.monotonic() - t0, 2), round(cpu, 3), mem))
                except psutil.Error:
                    pass
                if on_tick:
                    on_tick(time.monotonic() - t0)
                time.sleep(0.5)
        finally:
            with _lock:
                _children.pop(proc, None)
    run = ArmRun(out, proc.returncode, time.monotonic() - t0, cpu, rss, samples)
    r1 = tcp_retransmits()
    (out / "process.json").write_text(json.dumps({"returncode": run.returncode, "wall": run.wall, "cpuSeconds": cpu,
                                                  "rssPeak": rss, "samples": samples,
                                                  "systemTcpRetransmits": None if r1 is None or retrans0 is None else r1 - retrans0}),
                                      encoding="utf-8")
    if proc.returncode not in (0, 3):
        err = (out / "lab.stderr").read_text(errors="replace")[-500:]
        raise ArmFailed(f"testbed exited with {proc.returncode}: {err.strip()}")
    return run
