import { arrivals, simulate, worst, type Policy } from "./engine";
import {
  Oracle,
  boundary,
  holdings,
  frontier,
  repair,
  shift,
  planningSeeds,
} from "./boundary";
import type { Input } from "../contracts/wire";

// A draw on which the plan misses at the counterexample, for replay in the lab. The job's own draw is
// preferred; otherwise a planning draw on the shifted schedule.
function replay(c: Input, mask: number | Policy, x: number[], target: number): Input {
  const s = shift(c, x);
  const miss = (v: Input) => worst(simulate(v, mask, false).result) * 100 + 1e-9 < target;
  if (miss(s)) return s;
  const fixed = { ...s, arrivals: s.arrivals ?? arrivals(s) };
  for (const seed of planningSeeds(c.seed))
    if (miss({ ...fixed, seed })) return { ...fixed, seed };
  return s;
}

self.onmessage = ({ data }) => {
  const { input, mask, target } = data as { input: Input; mask: number | Policy; target: number };
  const o = new Oracle(input, target);
  const b = boundary(o, mask);
  self.postMessage({
    kind: "boundary",
    boundary: b,
    replay: b.counterexample && b.base >= 0.1 ? replay(input, mask, b.counterexample.x, target) : null,
  });
  if(!data.showFrontier)return;
  const masks = Array.from({ length: 64 }, (_, m) => m);
  const rows = [];
  for (let i = 0; i < masks.length; i += 8) {
    rows.push(...holdings(o, masks.slice(i, i + 8)));
    self.postMessage({ kind: "progress", done: rows.length, total: masks.length });
  }
  const fix = b.counterexample ? repair(o, rows, b.counterexample.x, 0) : null;
  self.postMessage({
    kind: "frontier",
    rows,
    front: frontier(rows),
    repair: fix && { ...fix, atCounterexample: o.share(fix.mask, b.counterexample!.x) },
  });
};
