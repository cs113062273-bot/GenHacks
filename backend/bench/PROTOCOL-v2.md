# Reflow v2 evaluation protocol (frozen before any blind2 arm is measured)

This file is written after the independent audit of v1 ([AUDIT.md](../AUDIT.md)) and before any arm of the
`blind2` split exists. The v1 splits (dev, val, test, oracle, fresh, ext) have all been seen, so they are
development data for v2. v1 results and [PROTOCOL.md](PROTOCOL.md) stay as they are. Rules here are not changed
after blind2 measurement starts; a later change needs another new split.

## What changed in the planner, and why

The audit's central counterexample, test-bottleneck-1, shows the v1 model's failure: the plan it locked measured
99.25%, 47.37% and 45.49% in three exploration rounds and v1 still reported a 100% pass probability. v1 added the
learned simulator-to-testbed discrepancy to one fixed first-round template. That template was saturated (264/266
in the first surge), so even a residual of −4.2 logits left the predicted rate near 99%. The simulator itself
collapsed for that plan on other seeds (143/266 on round 3, 108/266 on round 11), which v1 never looked at.

v2 (`reflow/ensemble.py`, default in `reflow/jobs.py`):

1. **Cross-seed risk.** Every plan is projected on 24 reserved planning seeds (rounds 201–224, simulation only,
   never measured). Predictions are made per seed, q_s = sigmoid(z_s + f + e_s), with f from the unchanged GP
   posterior and a round discrepancy e_s ~ N(0, σ_e²) shared by all plans of a seed. Utility, pass probability,
   knowledge gradient and the lock are averaged over the seeds.
2. **Verify before lock.** If the plan the model would lock was never measured, the last exploration round
   measures it on fresh draws (a direct search for a counterexample before confirmations are spent).
   The same happens earlier when no plan has a knowledge gradient above KG_MIN (measuring anything else is not
   expected to change the lock).
3. **Adaptive stopping, measured evidence first.** From round 2, if any plan has passed every quality-ok measured
   round (incident arms count as measurements of no change) and keeps a cross-seed pass probability of at least
   STOP_P, exploration stops and the highest-utility such plan is locked. Confirmations follow immediately, so a
   search may use fewer pairs than its budget.
4. **Verdict rules shared by every policy** (`design.verdict`): measurement quality, the planned number of
   confirmations and direction agreement are checked before the target; a lost or poor-quality confirmation gives
   inconclusive, never missed or supported; a quality-ok exploration round of the locked plan below target blocks
   supported.

Frozen constants: σ_e = 0.25, STOP_P = 0.95, KG_MIN = 0.001 (`reflow/ensemble.py`), the GP hyperparameters in
`reflow/prior.json` (unchanged from v1), 24 planning seeds, KG on 8 evenly spaced planning seeds with 64 fantasies
and 32 inner samples. They were chosen on development data only (see `bench/calib_v2.py`,
`data/bench2/calib-v2.json` and the development replay in `data/bench2/dry/`).

Development evidence for the risk model (`bench/calib_v2.py`, all 1,254 quality-ok candidate arms of the v1
splits measured after the conditioning rounds; arms of one job are not independent, so this is a diagnostic,
not a claim):

| prediction | Brier | log loss | predicted ≥ 90% but failed |
|---|---:|---:|---:|
| v1, fixed first-round template | 0.0343 | 0.1438 | 20 / 342 |
| simulator ensemble only | 0.0276 | 0.1456 | 20 / 361 |
| v2, σ_e = 0 | 0.0247 | 0.0907 | 5 / 284 |
| v2, σ_e = 0.25 (frozen) | 0.0251 | 0.0908 | 3 / 244 |
| v2, σ_e = 0.5 | 0.0269 | 0.0953 | 3 / 232 |

σ_e = 0.25 was chosen because its log loss is within 0.1% of the best grid value while it has fewer confident
failures. STOP_P and KG_MIN were checked in a development replay over the v1 arm store (`run2.py test --dry`);
replays that asked for an arm the v1 store never measured stop with an error and are not scored.

## Measurement

- Testbed binary built from this commit (sha256 recorded in every `pair.json`); v1 data used the previous binary,
  kept as `.tools/bin/lab-v1.exe`. The new binary also records when each order's HTTP call actually starts
  (`start`, `startLag*` in the dispatch summary) and accepts `-units` to fix the mixed-regime work rate.
- Pair-level store (`bench/pairs.py`): each trial is one baseline arm and one candidate arm measured back to back
  in the protocol order (first arm by seed parity, alternating by round). No arm is shared between pairs. A
  stored pair is reused by another policy only when workload, round, mask, order, binary, profile, tail seed and
  round design match; reuse is an offline replay charged the full trial cost. In the mixed regime the second arm
  runs at the first arm's calibrated work rate.
- Single measurement lane, sequential, nothing else CPU-heavy while arms run. Arms failing the lag or drain
  quality gate are kept, counted and never re-measured or replaced.

## Split

`blind2`: 36 synthetic jobs, six per family (healthy, bottleneck, double, transient, shift, infeasible), drawn
by the same generator as v1 with split key `blind2`, seeds 1,200,000 + 100·(10·family + j) + (j mod 2) so half
the jobs start with the incident arm. Imported spikes at 10.0–12.5 s. Hidden profiles for the shift family:
ledger, tail, mixed, ledger+tail, mixed+tail, ledger+mixed. `manifest.check_seeds()` confirms that no seed of
search rounds 1–12, labels 101–103, oracle rounds 21–23 or planning rounds 201–224 collides across jobs.

Settings: target 95, budget 5, trials 5 (two confirmations). The request mask is the simulator's top plan, as the
lab sends it.

## Policies

| name | exploration | confirmation |
|---|---|---|
| sim_rank | none; the request plan | rounds 4, 5 |
| sim_rank5 | none; the request plan | rounds 1–5 (same pair budget as the adaptive planners) |
| ens_rank | none; the planning ensemble's lock before any measurement | rounds 4, 5 |
| reflow_v1 | v1 planner: request plan, then KG on the fixed template | 2 rounds after exploration |
| reflow | v2 planner as above | 2 rounds after exploration (early when stopped) |

All share `design.verdict`. Planners never see labels, hidden profiles or other policies' results.

## Labels

After every policy of a job has locked, each distinct locked plan is measured on three label rounds (101, 102,
103) against the incident. Labels never reach a planner. A label pair counts only if both arms pass the quality
gate.

## Metrics

**Primary (the only pre-specified comparison):** per-job label pass share of the locked plan = quality-ok label
pairs with W ≥ τ divided by quality-ok label pairs. Reflow (v2) minus sim_rank, job-level paired bootstrap,
10,000 resamples, `numpy.random.default_rng(0)`, 95% percentile interval. A directional advantage is claimed only
if the interval excludes 0. Ties or losses are reported as they are.

Secondary, no multiplicity correction, reported with numerators and denominators: the same share against
reflow_v1, ens_rank and sim_rank5; jobs passing all three labels; confirmation pass (the v1 primary metric);
supported count; false support (supported but at most one of three labels passes) and fragile support
(supported but any label fails); measured pairs and arm wall minutes per job; change cost, also restricted to
jobs where both methods pass every label; net rescued and regressed orders per 1,000; early stops; quality
failures of confirmations and labels.

## What is not done

No job is dropped, no arm is re-measured, no threshold, utility, label rule or constant is changed after blind2
measurement starts. If the result is a tie or worse, it is written as such with the failure mechanism, and any
later revision is evaluated on another new split.
