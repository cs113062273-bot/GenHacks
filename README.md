# Reflow

**Find the cheapest fix for a checkout incident, find the smallest change that breaks it, then test both on a real system.**

During an outage, engineers change timeouts, retry limits and pool sizes by feel. Retries can turn a slow payment provider into a retry storm. A fix that holds today can fail on the next surge. Reflow replays the same orders through the incident and every candidate fix, picks the cheapest plan that meets the target, then attacks that plan until it fails.

![Checkout retry storm: the payment queue backs up and 16 retries loop back from checkout](docs/screens/lab.png)

## Fix → Break → Prove

| | What Reflow does | Opening case |
|---|---|---|
| **Fix** | Simulates all 64 combinations of six interventions against the same orders and picks the cheapest plan that meets the target overall and in every surge. | On-time orders **20.8% → 98.0%**. 464 orders rescued, 0 regressed, cost 3 of 5. |
| **Break** | Searches for the smallest combined worsening of traffic, surges, latency and errors that makes at least 90% of 24 simulated draws miss, then checks that every one-step smaller change no longer does. | Traffic +6%, surge peaks +4%, payment latency +8%, errors +2 points: **22 of 24 draws miss**. On a local HTTP testbed the plan missed at that change in 3 of 3 rounds (91.08–94.95%) and passed unchanged in 3 of 3 (97.09–97.57%). |
| **Prove** | Runs the same loop on [Online Boutique](https://github.com/GoogleCloudPlatform/microservices-demo), Google's open-source microservice shop. Seven native services serve real gRPC checkouts while a sidecar injects faults and applies the plan. | **66 live runs** with plans frozen before measurement. The predicted pass or fail matched **61 of 66**. Plans missed at their breaking change in 6 of 6 runs, and repairs met the target there in 4 of 4. |

Every result can be traced to individual orders: pick one and compare its calls with and without the plan.

![Order 416: three refused payments in the incident, finished in 257 ms with the plan](docs/screens/order-detail.png)

## Try it in one minute

Open **[the live lab](https://cs113062273-bot.github.io/GenHacks/)** in desktop Chrome. Everything below runs in the browser.

1. **Recovery lab** opens on a retry storm. Press **Preview recovery**. The payment queue drains and the orange orders turn green in place.
2. Press **Break this plan**. Drag the stress slider and watch the draws fail. **Replay a missed draw** loads that condition into the lab and jumps to the worst moment. **Repair the break** tunes timeouts, retries and pools for that condition and shows which of 24 new draws it rescues.
3. Press **Measure on local services**. **Local testbed** shows recorded HTTP measurements, including a plan that passed a fast check but missed a surge under adaptive search.
4. Open **Real system** to see the same loop on Online Boutique. Choose **Follow the same 813 carts** to compare individual carts across four runs.
5. **Plans** ranks all 64 preset combinations. **Orders** compares any order across both runs. **Export** saves a reopenable configuration and a Markdown handoff.

![Raising the pressure until the plan breaks](docs/screens/pressure.png)

## Run locally

Use Node.js 24 and desktop Chrome. In PowerShell, from this directory:

~~~powershell
npm.cmd ci
npm.cmd run build
npm.cmd run preview
~~~

Open http://127.0.0.1:48173/. The lab, plans, orders and recorded experiments run fully in the browser with no account, key or backend.

**Optional live runner.** **Local testbed** measures plans against six real local HTTP services. It needs Windows, Python 3.13 and about 1 GB of local downloads (Go toolchain, PyTorch). Nothing is installed globally.

~~~powershell
powershell -ExecutionPolicy Bypass -File backend\setup.ps1
powershell -ExecutionPolicy Bypass -File backend\start.ps1 -Background   # http://127.0.0.1:8787/
powershell -ExecutionPolicy Bypass -File backend\start.ps1 -Stop
~~~

## How it works

- **Simulator** (`src/engine.ts`). A discrete-event model of a six-service checkout with worker pools, per-attempt timeouts, retries with jitter and two traffic surges. The incident and each plan share arrival times and service-time draws, so every difference is caused by the plan.
- **Plan search** (`src/engine.ts`, Web Worker). Exhaustive over the 64 combinations under a cost budget, ranked by cost and then by the worst surge.
- **Tuned repair** (`src/synthesis.ts`). Searches continuous settings (timeout, retries, backoff, queue limit, three pool sizes) at each stress level. An attacker probes 18 nearby conditions per round, adds any it breaks, and the search repeats for up to three rounds. A plan qualifies only if at least 22 of 24 search draws and 22 of 24 fresh confirmation draws meet the target.
- **Failure boundary** (`src/boundary.ts`). Bisects along a joint direction inside a fixed stress box, then reduces one factor at a time until any one-step smaller change no longer breaks the plan. Each candidate is scored over 24 planning draws. It also finds the cheapest repair that still holds at the breaking change.
- **Measured planner** (`backend/reflow`). Ranks plans across an ensemble of 24 simulated seeds, then measures them on the local testbed. By default it explores adaptively, using a Gaussian-process correction and knowledge-gradient stopping. **Fast check** skips exploration and measures two confirmation pairs.
- **Real-system loop** (`backend/ob`). Fits a plan from one 40-second observation of call durations and status codes, freezes it by hash, then measures it under the incident, under stress and with a repair.

## Evidence

| Experiment | Result | Source |
|---|---|---|
| Online Boutique, 3 incidents, 66 live runs | Predicted pass or fail matched 61/66. One miss: on the slow-shipping incident the plan was predicted to pass on 24/24 draws but measured 94.6% and 94.8%, and no qualifying repair exists among the 32 combinations modeled. | [report](docs/ob-loop.json) · [records](docs/evidence/ob-checkout.zip) · [check](tests/audit_ob.py) |
| Same 813 carts, four restarted runs | Worst cart group 96.81% → 93.36% under stress → 98.58% with the repair. 95.26% without the payment retry, exactly the minimum passing count (201/211). | [records](docs/evidence/ob-matched.zip) · [check](tests/ob_matched.py) |
| Blind evaluation, 36 new synthetic workloads, 3 held-out rounds each | Reflow v2 passed 70/108 rounds versus 65 for a single-seed recommendation (paired 95% interval includes zero). All 22 plans it endorsed passed all three rounds. | [audit](backend/AUDIT-v2.md) |
| Tuned repair vs. random search with the same evaluation budget, 5 workloads × 8 stress levels, re-scored on 24 held-out draws | Of the 28 levels where either method found a plan, tuned plans held at 25 and random ones at 27. Where both held (24 levels), the tuned plan was cheaper at 20 and never more expensive. At 13 levels no preset qualifies but a tuned plan does. Nothing qualifies on the flash-sale overload. | [results](docs/synthesis.json) · [script](tests/synthesis.mjs) |
| Failure boundary on the 21 plans endorsed in the blind evaluation | Every plan has a breaking change inside the stress box. At it, 20 of 21 missed in both measured rounds. | [study](docs/boundary-v1.json) · [live pairs](docs/boundary-live.json) |

Reproduce without starting any services:

~~~powershell
npm.cmd test                                   # engine and boundary invariants
python tests/audit_ob.py                       # recount all 66 runs from raw records
python tests/ob_matched.py                     # recount the 813-cart comparison
node --experimental-strip-types tests/audit_boundary.mjs
~~~

## Limits

- Checkout scenarios are synthetic. The Azure workload reuses real arrival times from the [Azure Functions Invocation Trace 2021](https://github.com/Azure/AzurePublicDataset/blob/master/AzureFunctionsInvocationTrace2021.md) (CC BY 4.0), accelerated 20×. All checkout outcomes are simulated or measured locally.
- Incidents on Online Boutique are injected by the sidecar, and their strength was chosen by the developer. A breaking change is a stress test, not a forecast of how often production reaches it.
- The pass share over 24 draws is not a calibrated production probability. No on-call engineers have used Reflow yet.
- The recorded runs retried payments on gRPC Unavailable. The current sidecar retries only refusals that happen before forwarding ([regression test](tests/audit_retry.ps1)). Keep these experiments away from real payments.

More detail: [backend](backend/README.md) · [experiment record](backend/REMEDIATION.md) · [design notes](docs/design.md) · [research and competitors](docs/decision.md) · [wire contract](contracts/wire.ts)

## Built with

React, TypeScript, Vite, Three.js, D3, Zod, Lucide, Manrope and IBM Plex Sans in the browser. Python, Go and .NET for the local runner and the Online Boutique build. See [third-party notices](public/THIRD-PARTY.txt), package-lock.json and [backend dependencies](backend/requirements.lock). Online Boutique (Apache-2.0) is built from upstream source on the local machine and is not redistributed.

**AI assistance.** Developed with OpenAI Codex for research, design, frontend implementation, independent audit, tooling and documentation, and with Claude for backend implementation, testing and product review.
