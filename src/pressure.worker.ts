import { planningSeeds, shift } from "./boundary";
import { arrivals, simulate, worst } from "./engine";
import type { Lab } from "./engine";

// Each row keeps its service draw. Within a column all rows see the same arrivals.
self.onmessage = ({ data }: { data: { config: Lab; x: number[] } }) => {
  const {
    config: { input, mask, policy },
    x,
  } = data;
  const plan = policy ?? mask;
  const seeds = planningSeeds(input.seed);
  for (let step = 10; step >= 0; step--) {
    const s = shift(
      input,
      x.map((v) => (v * step) / 10),
    );
    const fixed = { ...s, arrivals: arrivals(s) };
    const rates = seeds.map((seed) =>
      worst(simulate({ ...fixed, seed }, plan, false).result),
    );
    self.postMessage({ step, rates });
  }
};
