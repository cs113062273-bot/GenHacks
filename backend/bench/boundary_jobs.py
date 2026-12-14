"""Export the blind2 jobs and the plans each strategy locked for the failure-boundary benchmark.

Reads only the request manifest and the stored offline strategy results; measures nothing.
Output: data/bench2/boundary/jobs.json (input for backend/bench/boundary.mjs).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from manifest import DATA, split  # noqa: E402

OFF = DATA.parent / "bench2" / "offline" / "blind2"
OUT = DATA.parent / "bench2" / "boundary" / "jobs.json"


def main() -> None:
    jobs = []
    for w in split("blind2"):
        row = {"id": w.id, "family": w.family, "profile": w.profile, "request": w.request}
        for strat in ("v2", "fast"):
            d = json.loads((OFF / strat / f"{w.id}.json").read_text())
            row[strat] = {k: d.get(k) for k in ("locked", "verdict", "labels", "labelValid", "labelPass")}
        jobs.append(row)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"split": "blind2", "jobs": jobs}, indent=1))
    print(f"{len(jobs)} jobs -> {OUT}")


if __name__ == "__main__":
    main()
