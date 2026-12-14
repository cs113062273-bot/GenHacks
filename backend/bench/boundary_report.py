"""Summarize docs/boundary.json (simulation only) into the tables quoted in the docs.

    python backend/bench/boundary_report.py
"""

from __future__ import annotations

import json
import re
import statistics as st
from pathlib import Path

DOC = Path(__file__).resolve().parents[2] / "docs" / "boundary.json"


def main() -> None:
    d = json.loads(DOC.read_text(encoding="utf-8"))
    plans = d["plans"]
    endorsed = [p for p in plans if "fast" in p["strategies"] and p["labels"]["verdict"] == "supported"]
    held = [p for p in endorsed if p["labels"]["labelPass"] == 3]
    print(f"{len(plans)} locked plans; fast endorsed {len(endorsed)}, of which {len(held)} passed all three label rounds")

    def margins(ps):
        return [1.0 if p["margin"] is None else p["margin"] for p in ps]

    m = margins(held)
    print(f"endorsed+held margins: median {st.median(m):.3f}; <=0.10: {sum(v <= 0.10 for v in m)}; <=0.25: {sum(v <= 0.25 for v in m)};"
          f" whole box: {sum(p['margin'] is None for p in held)}")
    cx = [p for p in held if p["counterexample"]]
    print(f"counterexample found for {len(cx)}/{len(held)}; factors used median "
          f"{st.median(sum(v > 0 for v in p['counterexample']['x']) for p in cx) if cx else 0}")
    rep = [p for p in cx if p["repair"]]
    print(f"repair exists (>=90% at counterexample and incident): {len(rep)}/{len(cx)};"
          f" within budget: {sum(p['repair']['cost'] <= 5 for p in rep)}")
    print("\nequal-budget comparison over all plans with a counterexample in the box (severity = worst-factor shift, lower is better)")
    for n in map(str, d["budgets"]):
        found = {"reflow": 0, "sobol": 0, "random": 0}
        sev = {"reflow": [], "sobol": [], "random": []}
        spread = {"reflow": [], "sobol": [], "random": []}
        wins = ties = losses = 0
        pool = [p for p in plans if p["counterexample"] and any(p["counterexample"]["x"])]
        for p in pool:
            c = p["compare"][n]
            rnd = [r for r in c["random"]]
            for k, vals in (("reflow", [c["reflow"]]), ("sobol", [c["sobol"]]), ("random", rnd)):
                for v in vals:
                    if v:
                        found[k] += 1 / len(vals)
                        sev[k].append(v["severity"])
                        spread[k].append(v["spread"])
            r = c["reflow"]["severity"] if c["reflow"] else 9
            o = min([v["severity"] for v in [c["sobol"], *rnd] if v] or [9])
            if r < o - 1e-9:
                wins += 1
            elif r > o + 1e-9:
                losses += 1
            else:
                ties += 1
        row = " | ".join(f"{k} found {found[k]:.1f}/{len(pool)} sev {st.median(sev[k]) if sev[k] else float('nan'):.3f}"
                         f" L1 {st.median(spread[k]) if spread[k] else float('nan'):.2f}" for k in found)
        print(f"N={n}: {row} | reflow vs best baseline W/T/L {wins}/{ties}/{losses}")
    mono = sum(p["monotone"]["violations"] for p in plans), sum(p["monotone"]["checked"] for p in plans)
    print(f"\nmonotonicity, random ordered pairs: {mono[0]} of {mono[1]} raised the pass share")
    loc = [p["monotone"].get("local") for p in plans if p["monotone"].get("local")]
    if loc:
        v, c = sum(x["violations"] for x in loc), sum(x["checked"] for x in loc)
        hit = sum(x["violations"] > 0 for x in loc)
        print(f"monotonicity, one input unit at a time around each counterexample: {v} of {c} steps "
              f"({hit} of {len(loc)} plans) passed more draws under the worse condition")
        shown = [(p, e) for p in plans for e in (p["monotone"].get("local") or {}).get("examples", [])[:1]]
        for p, e in shown[:3]:
            print(f"  e.g. {p['id']} plan {p['mask']}: {e['from']} -> {e['to']}: "
                  f"{round(e['shares'][0] * 24)}/24 -> {round(e['shares'][1] * 24)}/24")
    if "minimal" in plans[0]:
        cx = [p for p in plans if p["counterexample"]]
        print(f"one-minimal at input resolution: {sum(p['minimal'] for p in cx)}/{len(cx)} counterexamples")
    old = DOC.with_name("boundary-v1.json")
    if old.exists():
        prev = {(p["id"], p["mask"]): p for p in json.loads(old.read_text(encoding="utf-8"))["plans"]}
        changed = []
        for p in plans:
            q = prev.get((p["id"], p["mask"]))
            if q and q["counterexample"] and p["counterexample"] and plain(q["counterexample"]["changes"]) != plain(p["counterexample"]["changes"]):
                changed.append((p, q))
        nz = [p for p in plans if p["counterexample"] and any(p["counterexample"]["x"])]
        print(f"\nvs the first run (docs/boundary-v1.json): {len(changed)} of {len(nz)} non-zero counterexamples changed")
        for p, q in changed:
            print(f"  {p['id']} plan {p['mask']}: {q['counterexample']['changes']} -> {p['counterexample']['changes']}"
                  f" (share {round(p['counterexample']['share'] * 24)}/24)")
        ev = [(p["evals"], prev[(p["id"], p["mask"])]["evals"]) for p in plans if (p["id"], p["mask"]) in prev]
        print(f"  search evaluations per plan: median {st.median(a for a, _ in ev)} (was {st.median(b for _, b in ev)})")


def plain(changes):
    """v1 wrote '20 → 21' and '9% → 11% errors'; v1.1 writes '20/s → 21/s'. Compare the numbers only."""
    return [re.sub(r"/s| ms|%| errors", "", c) for c in changes]


if __name__ == "__main__":
    main()
