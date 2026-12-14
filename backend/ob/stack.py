"""Start and stop the local Online Boutique checkout stack.

Seven upstream services (Go, C#, Node.js, Python) run as native processes.
The only source change is productcatalog-windows.patch, which moves a Unix signal
handler into build-tagged files so the catalog compiles on Windows.
checkoutservice reaches every dependency through obmesh, the sidecar that
injects faults and applies traffic policies. The load generator talks to
checkoutservice and, for cart setup only, straight to cartservice.

    python backend/ob/stack.py start | stop | status
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "backend" / ".tools"
SRC = TOOLS / "ob" / "src"
BIN = TOOLS / "obbin"
STATE = ROOT / "data" / "ob-stack"  # process state; experiment data lives elsewhere
LOGS = STATE / "logs"
PIDS = STATE / "stack.json"

HOST = "127.0.0.1"
# service -> (port, mesh port). Checkout calls the mesh port; the mesh forwards.
PORTS = {
    "catalog": (3550, 13550),
    "currency": (7000, 17000),
    "cart": (7070, 17070),
    "shipping": (50051, 15051),
    "payment": (50052, 15052),
    "email": (8080, 18080),
}
CHECKOUT = 25050
CONTROL = 19000
ADDR_ENV = {
    "catalog": "PRODUCT_CATALOG_SERVICE_ADDR",
    "currency": "CURRENCY_SERVICE_ADDR",
    "cart": "CART_SERVICE_ADDR",
    "shipping": "SHIPPING_SERVICE_ADDR",
    "payment": "PAYMENT_SERVICE_ADDR",
    "email": "EMAIL_SERVICE_ADDR",
}
QUIET = {"DISABLE_PROFILER": "1", "DISABLE_TRACING": "1", "DISABLE_STATS": "1"}


def commands() -> list[tuple[str, list[str], Path, dict[str, str]]]:
    dotnet = TOOLS / "dotnet"
    return [
        ("catalog", [str(BIN / "productcatalogservice.exe")], SRC / "productcatalogservice",
         {"PORT": "3550"}),
        ("currency", ["node", "server.js"], SRC / "currencyservice", {"PORT": "7000"}),
        ("payment", ["node", "index.js"], SRC / "paymentservice", {"PORT": "50052"}),
        ("shipping", [str(BIN / "shippingservice.exe")], SRC / "shippingservice", {"PORT": "50051"}),
        ("email", [str(TOOLS / "pyemail" / "Scripts" / "python.exe"), "email_server.py"],
         SRC / "emailservice", {"PORT": "8080"}),
        ("cart", [str(dotnet / "dotnet.exe"), str(BIN / "cart" / "cartservice.dll")], BIN / "cart",
         {"ASPNETCORE_URLS": f"http://{HOST}:7070", "DOTNET_ROOT": str(dotnet),
          "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}),
        ("mesh", [str(BIN / "obmesh.exe"), "-control", f"{HOST}:{CONTROL}", "-routes",
                  ",".join(f"{n}={HOST}:{m}>{HOST}:{p}" for n, (p, m) in PORTS.items())], STATE, {}),
        ("checkout", [str(BIN / "checkoutservice.exe")], STATE,
         {"PORT": str(CHECKOUT), **{ADDR_ENV[n]: f"{HOST}:{m}" for n, (_, m) in PORTS.items()}}),
    ]


def listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex((HOST, port)) == 0


def ports() -> dict[str, int]:
    out = {n: p for n, (p, _) in PORTS.items()}
    out["mesh"] = CONTROL
    out["checkout"] = CHECKOUT
    return out


def start(keep_logs: bool = False) -> dict[str, int]:
    """Service logs go to the null device unless keep_logs: synchronous writes of
    per-request log lines to a file stalled whole processes for up to 0.3 s here."""
    if PIDS.exists():
        raise SystemExit(f"stack already recorded in {PIDS}; run stop first")
    busy = [n for n, p in ports().items() if listening(p)]
    if busy:
        raise SystemExit(f"ports already in use: {busy}")
    LOGS.mkdir(parents=True, exist_ok=True)
    pids: dict[str, int] = {}
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    for name, cmd, cwd, env in commands():
        log = open(LOGS / f"{name}.log", "ab") if keep_logs or name == "mesh" else subprocess.DEVNULL
        proc = subprocess.Popen(cmd, cwd=cwd, env={**os.environ, **QUIET, **env},
                                stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
        pids[name] = proc.pid
        PIDS.write_text(json.dumps(pids, indent=1))
        deadline = time.time() + 60
        while not listening(ports()[name]):
            if proc.poll() is not None:
                stop()
                raise SystemExit(f"{name} exited; see {LOGS / (name + '.log')}")
            if time.time() > deadline:
                stop()
                raise SystemExit(f"{name} did not listen on {ports()[name]}")
            time.sleep(0.2)
    # A listening port is not readiness: prove the whole checkout path with real orders.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import measure
    (STATE / "ready").mkdir(parents=True, exist_ok=True)
    try:
        ready = measure.warmup(STATE / "ready", tries=5)
    except RuntimeError:
        stop()
        raise SystemExit("stack started but never completed a fault-free checkout; stopped")
    (STATE / "ready.json").write_text(json.dumps(ready, indent=1))
    return pids


def stop() -> None:
    if not PIDS.exists():
        return
    for name, pid in json.loads(PIDS.read_text()).items():
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    PIDS.unlink()


def status() -> dict[str, bool]:
    return {n: listening(p) for n, p in ports().items()}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "start":
        print(json.dumps(start("--logs" in sys.argv)))
    elif cmd == "stop":
        stop()
        print("stopped")
    else:
        print(json.dumps(status()))
