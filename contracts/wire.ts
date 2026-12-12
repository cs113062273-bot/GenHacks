import { z } from "zod";
const int = (lo = 0, hi = 2147483647) => z.number().int().min(lo).max(hi);
export const input = z.strictObject({
  seed: int(1),
  rate: int(5, 100),
  surge: int(100, 350),
  deadline: int(200, 1500),
  payment: int(20, 350),
  stock: int(10, 250),
  failure: int(0, 35),
  // Imported arrivals replace the stochastic arrival process.
  arrivals: z.array(int(0, 23999)).min(1).max(4500).nullable(),
});
export type Input = z.infer<typeof input>;
export const settings = z.strictObject({
  target: int(70, 100),
  budget: int(0, 10),
});
export type Settings = z.infer<typeof settings>;
export const config = z.strictObject({ input, settings, mask: int(0, 63) });
export type Config = z.infer<typeof config>;
const version = z.literal("reflow.v1");
export const request = config.extend({
  version,
  policy: z.enum(["paired", "search"]),
  trials: int(1, 12),
});
export type RequestBody = z.infer<typeof request>;
const counts = z.strictObject({
  offered: int(),
  onTime: int(),
  attempts: int(),
  p95Ms: z.number().nonnegative().nullable(),
  orphanMs: z.number().nonnegative(),
  waves: z.array(z.strictObject({ offered: int(), onTime: int() })).length(2),
});
const interval = z.tuple([z.number(), z.number()]);
export const trial = z.strictObject({
  index: int(1, 12),
  mask: int(0, 63),
  phase: z.enum(["test", "confirm"]),
  baseline: counts,
  candidate: counts,
  rescued: int(),
  regressed: int(),
  gainCI: interval.nullable(),
  predictedGain: z.number().nullable(),
  reason: z.string().min(1),
});
export type Trial = z.infer<typeof trial>;
export const job = z.strictObject({
  version,
  id: z.string().regex(/^[a-zA-Z0-9_-]{1,80}$/),
  request,
  status: z.enum(["queued", "running", "completed", "cancelled", "failed"]),
  message: z.string(),
  trials: z.array(trial).max(12),
  decision: z
    .strictObject({
      mask: int(0, 63),
      verdict: z.enum(["supported", "inconclusive", "missed"]),
      detail: z.string().min(1),
    })
    .nullable(),
});
export type Job = z.infer<typeof job>;
export const health = z.strictObject({
  version,
  ready: z.boolean(),
  message: z.string(),
});
export const error = z.strictObject({ message: z.string() });
