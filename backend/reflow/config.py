"""Paths and fixed settings of the local runner."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
CONTRACTS = REPO / "contracts"
ARTIFACTS = Path(os.environ.get("REFLOW_ARTIFACTS", REPO / "artifacts")).resolve()
LAB = Path(os.environ.get("REFLOW_LAB", BACKEND / ".tools" / "bin" / ("lab.exe" if os.name == "nt" else "lab")))
NODE = os.environ.get("REFLOW_NODE") or shutil.which("node") or "node"
CHECKPOINT = BACKEND / "reflow" / "prior.json"

VERSION = "reflow.v1"
HOST = "127.0.0.1"
PORT = int(os.environ.get("REFLOW_PORT", "8787"))  # loopback only; HOST is fixed
GOMAXPROCS = 6
# Service-to-service transport. TCP loopback on this host loses segments under the Npcap loopback filter
# (retransmission timeouts of 0.3 s ... 9.3 s); Unix-domain sockets keep real HTTP servers and sockets without that path.
NETWORK = os.environ.get("REFLOW_NET", "unix")
TORCH_THREADS = 6
# Schedule spans 24 s; one arm is about 27 s including start, warm-up and drain.
ARM_SECONDS = 27
MAX_LAG_P95_US = 10_000
DRAIN_LIMIT_MS = 60_000
MAX_ORDERS = 4500

COSTS = (1, 1, 1, 2, 2, 3)
ACTIONS = (
    "Drop stale work",
    "Extend attempt timeout",
    "Limit retries",
    "Expand payment pool",
    "Expand stock pool",
    "Expand ledger pool",
)


def cost(mask: int) -> int:
    return sum(c for i, c in enumerate(COSTS) if mask >> i & 1)


def tuned_cost(p: dict) -> float:
    return (p["drop"] + (p["timeout"] != 120) + (p["retries"] != 2 or p["jitter"]) + (p["queue"] != 6)
            + (p["pay"] - 4) / 2 + (p["stock"] - 3) * 2 / 3 + (p["ledger"] - 2) * 1.5)


def plan_name(mask: int) -> str:
    if mask == 64:
        return "Tuned plan"
    if not mask:
        return "No change"
    return " + ".join(a for i, a in enumerate(ACTIONS) if mask >> i & 1)


def round_seed(seed: int, t: int) -> int:
    """Seed of round t (1-based). Round 1 keeps the request seed."""
    return 1 + ((seed - 1 + 104729 * (t - 1)) % 2147483647)
