// Pure simulator adapter. Pipe one request on stdin. Nothing here launches a service.
import { request } from "./wire.ts";
import {
  arrivals,
  draw,
  simulate,
  rank,
  validateConfig,
} from "../src/engine.ts";
import { readFileSync } from "node:fs";
const body = validateConfig(
  request.parse(JSON.parse(readFileSync(0, "utf8").replace(/^\uFEFF/, ""))),
);
const { input: c, settings } = body;
if (
  (body.policy === "paired" && body.trials !== 1) ||
  (body.policy === "search" && body.trials < 3) ||
  (body.policy === "fast" && body.trials !== 5)
)
  throw Error("invalid trial count");
const schedule = arrivals(c);
const results = Array.from(
  { length: 64 },
  (_, m) => simulate(c, m, false).result,
);
const draws = schedule.map((_, id) => [
  ...Array.from({ length: 6 }, (_, n) =>
    Array.from({ length: 3 }, (_, a) => {
      const k = 10 + n * 20 + a * 3;
      return [draw(c.seed, id, k), draw(c.seed, id, k + 1)];
    }),
  ),
  [draw(c.seed, id, 202), draw(c.seed, id, 203)],
]);
process.stdout.write(
  JSON.stringify({
    version: body.version,
    source: "simulation",
    schedule,
    draws,
    results,
    ranking: rank(results, settings).map((r) => r.mask),
  }),
);
