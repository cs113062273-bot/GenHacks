"""Out-of-distribution arrival shapes from the Azure Functions Invocation Trace 2021 (CC BY 4.0).

Fixed window rule, chosen before any measurement: every half day, the 480 s
starting at second 3600, compressed 20x to milliseconds and sorted. This never
overlaps the first-480 s windows already inspected in docs/azure-windows.json.
Empty windows or windows above 4500 arrivals are reported as unsupported.

    python backend/bench/external.py data/external/AzureFunctionsInvocationTraceForTwoWeeksJan2021.txt
"""

from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "external" / "azure-3600.json"


def windows(path: Path, offset: int) -> tuple[list[list[int]], int]:
    starts = [43200 * i for i in range(28)]
    sched = [[] for _ in starts]
    rows = 0
    with path.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            rows += 1
            arrival = float(r["end_timestamp"]) - float(r["duration"])
            half = math.floor(arrival / 43200)
            if 0 <= half < 28:
                off = arrival - starts[half] - offset
                if 0 <= off < 480:
                    sched[half].append(math.floor(off * 50))
    for s in sched:
        s.sort()
    return sched, rows


def main() -> None:
    src = Path(sys.argv[1])
    first, rows = windows(src, 0)
    published = json.loads((ROOT / "docs" / "azure-windows.json").read_text())
    same = first == published
    held, _ = windows(src, 3600)
    meta = [{"window": i, "orders": len(s), "supported": 0 < len(s) <= 4500} for i, s in enumerate(held)]
    OUT.write_text(json.dumps({"rule": "half-day start + 3600 s, 480 s, /20, floor ms", "rows": rows,
                               "reproducesPublishedFirstWindows": same, "windows": meta, "schedules": held}))
    print(rows, "rows; first-480s windows reproduce docs/azure-windows.json:", same)
    print([m["orders"] for m in meta], sum(m["supported"] for m in meta), "supported")


if __name__ == "__main__":
    main()
