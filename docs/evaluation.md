# Evaluation

Every number in the README, the app and the demo video comes from the files linked here. "Worst group" is the lowest on-time share across the groups of a run (off-peak and two surges in the checkout lab, three cart sizes on Online Boutique). A run passes when every group reaches 95%.

## 1. The opening case

Checkout retry storm, 601 orders, 450 ms deadline, seed 271. The incident and every plan share arrival times and service-time draws.

| | On time | Change |
|---|---:|---|
| Incident | 125 / 601 (20.8%) | |
| Longer attempt timeout + larger payment pool, cost 3 | 589 / 601 (98.0%) | 464 rescued, 0 regressed |

- 9 cheaper combinations exist and none meets the target.
- Breaking change: base traffic +6%, surge peaks +4%, payment latency +8%, errors +2 points. 22 of 24 planning draws miss. Reducing any one factor by one input step brings the share of misses below 90%.
- On six local HTTP services, the plan missed at that change in 3 of 3 rounds (91.08–94.95%) and passed at the original load in 3 of 3 (97.09–97.57%). [Data](evidence/seed-271/boundary.json)
- Tuned repair at that change: 3 of 24 new draws pass before, 22 of 24 after. The new draws take no part in the search.

## 2. Failure boundary on local HTTP services

A breaking change was computed for each of the 21 plans that Fast check endorsed in the blind evaluation (two rounds each) and for two plans on the opening case (three rounds each), 22 workloads in all. The plans were then measured in rounds the search never saw. [Data](boundary-live.json)

| Condition | Pairs | Met the target | Prediction agreed |
|---|---:|---:|---:|
| Plan at its breaking change | 48 | 2 | 47 |
| Plan at the original load | 6 | 6 | 6 |
| Repair at the breaking change | 16 | 14 | 15 |
| Repair at the original load | 16 | 16 | 16 |

In simulation with 48 evaluations each, the boundary search found a smaller breaking change than random and Sobol sampling in 33 of 33 cases. Plain bisection ties it on the size of the largest single factor in 24 of 33 and is larger in the other 9. The one-factor descent lowers the summed change in all 33. [Data](boundary.json) · [check](../tests/audit_boundary.mjs)

## 3. Online Boutique

[Google's microservice demo](https://github.com/GoogleCloudPlatform/microservices-demo) at commit d2e4dbdd. Seven native services process real gRPC checkouts. A sidecar injects faults and applies plans. The planner reads call times, durations and status codes from one 40-second observation and never sees the injected settings. Plans were frozen before measurement. [Report](ob-loop.json) · [records](evidence/ob-checkout.zip) · [check](../tests/audit_ob.py)

| Incident | Prediction agreed | Plan at the incident | Plan at its breaking change | Repair there |
|---|---:|---:|---:|---:|
| Payment and email | 26 / 26 | 2 / 2 | 0 / 2 | 2 / 2 |
| Catalog and currency | 26 / 26 | 2 / 2 | 0 / 2 | 2 / 2 |
| Shipping and payment | 9 / 14 | 0 / 2 | 0 / 2 | no repair exists |
| All | **61 / 66** | 4 / 6 | 0 / 6 | 4 / 4 |

The records cover 57,261 orders and 913,919 proxied calls. On the shipping incident the plan was predicted to pass and missed by one order in both runs. None of the 32 modeled combinations repairs it.

### The same 813 carts

Four runs with restarted services and identical carts, times and quantities. [Records](evidence/ob-matched.zip) · [check](../tests/ob_matched.py)

| Condition | 1–3 items | 4–6 items | 7–8 items | Worst group | On time |
|---|---:|---:|---:|---:|---:|
| Plan | 283 / 289 | 303 / 313 | 207 / 211 | 96.81% | 793 |
| Plan under stress | 276 / 289 | 297 / 313 | 197 / 211 | 93.36% | 770 |
| Repair under stress | 285 / 289 | 311 / 313 | 208 / 211 | 98.58% | 804 |
| Repair without the payment retry | 279 / 289 | 302 / 313 | 201 / 211 | 95.26% | 782 |

Each condition ran once. Carts are matched, but an order can meet different injected faults across runs.

## 4. Blind evaluation

36 new synthetic workloads, 444 measured pairs, protocol fixed in advance. After every method chose a plan, that plan was measured in three held-out rounds.

| Method | Held-out rounds passed |
|---|---:|
| Plan ranked across 24 simulated seeds, then two confirmations (Fast check) | 71 / 108 |
| Adaptive search | 70 / 108 |
| Single-seed recommendation | 65 / 108 |

The primary comparison, adaptive search against the single-seed recommendation, is +4.6 points with a paired 95% interval of 0 to 12, so it is not significant. All 22 plans endorsed by adaptive search passed all three rounds. The gain comes from ranking across seeds. Exploration saves 1.03 measured pairs per job.

## 5. Tuned repair against random search

5 workloads × 8 stress levels, the same evaluation budget, re-scored on 24 held-out draws. [Data](synthesis.json) · [script](../tests/synthesis.mjs)

Either method finds a plan at 28 of 40 levels. Tuned plans hold at 25 and random ones at 27. Both hold at 24, where the tuned plan is cheaper at 20 and never costs more. At 13 levels no preset qualifies and a tuned plan does. Nothing qualifies on the flash-sale workload.

## 6. Simulation baselines

| Method | Presets with new seeds, 60 | Shifted parameters, 36 | Azure arrival times, 28 |
|---|---:|---:|---:|
| No change | 12 | 0 | 0 |
| One change at most | 23 | 6 | 0 |
| Greedy, one change at a time | 40 | 18 | not tested |
| Exhaustive on the given input | 40 | 22 | 3 |
| Greedy across stress cases | not tested | 26 | 4 |
| Exhaustive across stress cases | not tested | 27 | 4 |

Workloads that meet the target. [Presets](simulation.json) · [shifted](transfer.json) · [Azure](azure-results.json)

## Scope

- Checkout scenarios are synthetic. Azure workloads use real arrival times from the [Azure Functions Invocation Trace 2021](https://github.com/Azure/AzurePublicDataset/blob/master/AzureFunctionsInvocationTrace2021.md) (Zhang et al., SOSP 2021, CC BY 4.0), replayed at 20× speed. Checkout outcomes are simulated or measured on one machine.
- Incidents on Online Boutique are injected and their strength was chosen by the developer. A breaking change is a stress test and says nothing about how often production reaches it.
- The pass share over 24 draws is not a calibrated production probability.
- The recorded Online Boutique runs retried payments on gRPC Unavailable. The current sidecar retries only refusals that happen before forwarding ([test](../tests/audit_retry.ps1)). Keep these experiments away from real payments.
- No on-call engineer has used Reflow yet.
