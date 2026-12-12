import { evaluate } from "./robust";
self.onmessage = ({ data: { input, plans, target } }) => {
  for (const p of plans) self.postMessage(evaluate(input, p, target));
};
