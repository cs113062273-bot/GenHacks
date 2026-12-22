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
export const tuning = z.strictObject({
 drop:z.boolean(), timeout:int(60,440).multipleOf(20), retries:int(0,3), jitter:z.boolean(),
 queue:int(1,12), pay:int(4,12), stock:int(3,9), ledger:int(2,6)
});
// 64 is reserved for a paired trial carrying an explicit policy, never a preset bit mask.
export const request = z.union([config.extend({
  version,
  // fast: plan ranked across planning seeds, two confirmations on rounds 4 and 5 (trials must be 5).
  // Offered only when GET /api/v1/capabilities lists it.
  policy: z.enum(["paired", "search", "fast"]),
  trials: int(1, 12),
}), z.strictObject({version,input,settings,mask:z.literal(64),tuning,policy:z.literal("paired"),trials:z.literal(1)})]);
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
  mask: int(0, 64),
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
// Supplemental constraints over a structurally validated Job. The same
// partial schema feeds Zod and the Python validator via generate.mjs.
export const FAST_TRIALS = 5;
export const FAST_CONFIRMS = 2;
const confirmations = z
  .array(z.looseObject({ phase: z.literal("confirm") }))
  .max(FAST_CONFIRMS);
export const fastEvidence = z
  .looseObject({
    request: z.looseObject({ trials: z.literal(FAST_TRIALS) }),
    trials: confirmations,
  })
  .and(
    z.union([
      z.looseObject({
        status: z.enum(["queued", "running", "cancelled", "failed"]),
        decision: z.null(),
      }),
      z.looseObject({
        status: z.literal("completed"),
        trials: confirmations.length(FAST_CONFIRMS),
        decision: z.looseObject({
          verdict: z.enum(["supported", "missed", "inconclusive"]),
        }),
      }),
      // A lost confirmation leaves one recorded pair and cannot be decisive.
      z.looseObject({
        status: z.literal("completed"),
        trials: confirmations.length(1),
        decision: z.looseObject({ verdict: z.literal("inconclusive") }),
      }),
    ]),
  );
export const job = z
  .strictObject({
    version,
    id: z.string().regex(/^[a-zA-Z0-9_-]{1,80}$/),
    request,
    status: z.enum(["queued", "running", "completed", "cancelled", "failed"]),
    message: z.string(),
    trials: z.array(trial).max(12),
    decision: z
      .strictObject({
        mask: int(0, 64),
        verdict: z.enum(["supported", "inconclusive", "missed"]),
        detail: z.string().min(1),
      })
      .nullable(),
  })
  .refine(
    (j) => j.request.policy !== "fast" || fastEvidence.safeParse(j).success,
    "Inconsistent experiment evidence. Check the runner output.",
  );
export type Job = z.infer<typeof job>;
export const health = z.strictObject({
  version,
  ready: z.boolean(),
  message: z.string(),
});
export const error = z.strictObject({ message: z.string() });
export const capabilities = z.strictObject({
  version,
  tunedPair: z.boolean().optional(),
  policies: z.array(z.enum(["paired", "search", "fast"])).min(1),
});
