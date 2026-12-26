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
3. Press **Measure on local services**. With the live runner on, the same orders go to six HTTP services and the simulated and measured results appear side by side. On the live site you see recorded runs.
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

Open http://127.0.0.1:48173/.

**Live runner.** **Local testbed** measures plans against six real HTTP services on your machine. It needs Windows, Python 3.13 and about 1 GB of downloads, all kept inside this folder. See [backend](backend/README.md).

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

| Experiment | Result |
|---|---|
| Online Boutique, 3 incidents, 66 live runs | Predicted pass or fail matched 61 of 66. On the slow-shipping incident the plan was predicted to pass but missed by one order in both runs, and none of the 32 modeled combinations repairs it. |
| The same 813 carts in four restarted runs | Worst cart group 96.81% → 93.36% under stress → 98.58% with the repair. |
| 48 live pairs at a plan's breaking change, 22 workloads | The plan missed the target in 46. |
| Breaking-point search, 33 plans, 48 evaluations each | Found a smaller breaking change than random and Sobol sampling every time, at about half the pressure in the median case. |
| Blind evaluation, 36 new workloads, 3 held-out rounds each | 70 of 108 rounds passed, against 65 for a single-seed recommendation (paired 95% interval 0 to 12 points, not significant). |

[Evaluation](docs/evaluation.md) has the full tables, raw records and limits. Recount them without starting any services:

~~~powershell
npm.cmd test
python tests/audit_ob.py
python tests/ob_matched.py
node --experimental-strip-types tests/audit_boundary.mjs
~~~

## Limits

- The checkout scenarios are synthetic, and the Online Boutique incidents are injected. Everything was measured on one machine.
- A breaking change is a stress test. It says nothing about how often production reaches it.
- No on-call engineer has used Reflow yet. Keep the retry experiments away from real payments.

## Built with

React, TypeScript, Vite, Three.js, D3, Zod, Lucide, Manrope and IBM Plex Sans in the browser. Python, Go and .NET for the local runner and the Online Boutique build. See [third-party notices](public/THIRD-PARTY.txt), package-lock.json and [backend dependencies](backend/requirements.lock). Online Boutique (Apache-2.0) is built from upstream source on the local machine and is not redistributed.

**AI assistance.** Developed with OpenAI Codex for research, design, frontend implementation, independent audit, tooling and documentation, and with Claude for backend implementation, testing and product review.

## License

Source is available for evaluation only. See [LICENSE](LICENSE).
