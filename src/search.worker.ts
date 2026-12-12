import { simulate } from "./engine";
self.onmessage = ({ data }) => {
  const results = [];
  const success = [];
  for (let mask = 0; mask < 64; mask++) {
    const { orders, result } = simulate(data, mask, false);
    results.push(result);
    success.push(Uint8Array.from(orders, (o) => Number(o.done !== null)));
  }
  self.postMessage({ results, success });
};
