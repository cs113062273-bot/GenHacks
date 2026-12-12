import { simulate, worst, difference } from "./engine";
self.onmessage = ({ data: c }) => {
  const rows = [];
  for (let i = 1; i <= 12; i++) {
    const input = {
      ...c.input,
      seed: ((c.input.seed - 1 + i) % 2147483647) + 1,
    };
    const a = simulate(input, 0),
      b = simulate(input, c.mask);
    rows.push({
      seed: input.seed,
      ...difference(a, b),
      before: a.result,
      after: b.result,
      min: worst(b.result),
    });
  }
  self.postMessage(rows);
};
