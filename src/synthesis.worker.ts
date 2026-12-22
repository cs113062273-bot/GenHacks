import { hardenLevel, reconcile, type Level } from "./synthesis";
import type { Input } from "../contracts/wire";

type Job =
  | { kind: "level"; input: Input; target: number; k: number }
  | { kind: "reconcile"; input: Input; target: number; rows: Level[] };
self.onmessage = ({ data }: { data: Job }) => {
  if (data.kind === "level")
    self.postMessage(hardenLevel(data.input, data.target, data.k));
  else self.postMessage(reconcile(data.input, data.target, data.rows));
};
