# Reflow

What would make a passing checkout fix fail again? Reflow searches for a small change in traffic or service behavior that breaks the target. Engineers can inspect the missed orders, test a repair, or see when none of the available changes offers enough headroom.

[Open the lab on this machine](http://127.0.0.1:48173/) · [Research & experiments](docs/decision.md) · [Backend specification for Claude](backend_prompt.md) · [Wire contract](contracts/wire.ts)

[Read the independent audit](FINAL_AUDIT.md) · [Inspect a measured repair](docs/screens/boutique.png) · [Download the experiment records](docs/evidence/ob-checkout.zip)

![Checkout retry storm with a congested payment queue and two proposed changes](docs/screens/recovery.png)

## Run locally

Use Node.js 24 and npm. In PowerShell, from this directory, run

~~~powershell
npm.cmd ci
npm.cmd run build
npm.cmd run preview
~~~

Open http://127.0.0.1:48173/ in desktop Chrome. For live editing, run npm.cmd run dev and use the address printed by Vite. A local installation contains all fonts, graphics and simulation inputs. No hosted account, model download, API key or backend is required to explore the lab.

### Local runner (optional)

The Sandbox page can replay a workload against six real local HTTP services and compare measured with predicted gains. It needs Windows, Python 3.13 and about 1 GB of downloads (Go toolchain, PyTorch). Nothing is installed globally.

~~~powershell
powershell -ExecutionPolicy Bypass -File backend\setup.ps1
powershell -ExecutionPolicy Bypass -File backend\start.ps1 -Background   # UI and API at http://127.0.0.1:8787/
powershell -ExecutionPolicy Bypass -File backend\start.ps1 -Stop
~~~

See [backend/README.md](backend/README.md) for the command line, tests and benchmark. The [Fast check audit](backend/AUDIT-v2.2.md) covers the product release. The [blind2 audit](backend/AUDIT-v2.md) covers the original v2 planner and the [first audit](backend/AUDIT.md) covers v1.

## Inspect a decision

1. On **Recovery lab**, switch between **Incident** and **With plan** at the same timestamp. Select Payment to inspect the queue. Drag the timeline to follow the second surge.
2. Open **Why this plan?** to remove one change at a time and check twelve other seeds. The starting case is deliberately chosen to expose interaction between timeouts and worker capacity.
3. On **Plans**, run **Stress-test plans**. Open a case where a plan fails, replay it, then restore the original inputs. The eight variations probe sensitivity. Their pass count is not an estimated production probability.
4. On **Orders**, compare the same ID across both paths. Export results or a reopenable configuration. Under **Edit workload**, load the configuration or supply a CSV with a single at_ms column and 1–4,500 nondecreasing integer arrivals from 0 to 23,999. Use only relative timestamps.
5. On **Sandbox**, choose **Adaptive search** to explore and confirm a plan with a budget of 3–12 rounds. **Fast check** ranks plans across 24 planning seeds, then measures two confirmation pairs with no exploration. **Selected plan only** measures your own plan once. Each pair runs the incident and a plan against the same traffic. Vite proxies /api to the local runner on 127.0.0.1:8787.

### Find where a passing plan breaks

Under **Recovery lab**, the **Failure boundary** row below the target shows the change that breaks the current plan. The search worsens five factors inside a fixed stress box: traffic, surge peaks, payment and stock DB latency in surges, and error rate. Each candidate condition is scored over the 24 planning draws the runner reserves. The search first probes all factors together for a condition where at least 90% of draws miss. It then lowers one factor at a time to check whether the failure survives a one-step reduction (1 ms, 1 request/s or 1 point for generated traffic). This gives a local result. A smaller combination elsewhere may exist. The pass share is only roughly monotone in these factors: one input step can add or remove a draw or two, so that last check runs step by step and counts against the search budget. Open the row to see each factor's headroom on its own, what more headroom costs across all 64 plans, and the cheapest plan that holds at the breaking change. **Replay a missed draw in the lab** loads the failing condition. Choose **Inspect worst group misses** to trace individual orders. **Restore original** returns to the starting plan.

On the opening case, the recommended plan meets the target on 23 of 24 draws. Traffic +6%, surge peaks +4%, payment latency +8% and errors +2 points together make 22 of 24 draws miss, and no combination of the six changes holds there. On the local testbed, that plan missed the target in all three rounds at the breaking change (91.08%, 93.58%, 94.95%) and passed all three unchanged (97.09–97.57%). These rounds are used by no trial, label or planning draw.

In the [original boundary study](docs/boundary-v1.json) on blind2, the fast check endorsed 21 plans, and all 21 passed three held-out rounds. Every one of them still has a breaking change inside the stress box. In [42 measured pairs](docs/boundary-live.json), 20 of the 21 plans missed the target in both rounds at their breaking change. Eight plans have a repair that holds at the breaking change on at least 90% of draws. Six of those repairs passed all four measured pairs. A breaking change is a constructed stress condition, not a forecast of how often production reaches it. The testbed replays the simulator's service-time draws through real local HTTP services, so close agreement is expected wherever no hidden mechanism applies. The largest gaps came from jobs with hidden regime shifts. The [revised search](docs/boundary.json) changed six conditions, including four of those 21 plans. The live results above still belong to the original conditions.

### Test the loop on a real system

**Real system** shows the same loop run on [Online Boutique](https://github.com/GoogleCloudPlatform/microservices-demo), Google's open-source microservice shop. Its seven checkout services run natively, unchanged apart from a Windows build fix, and serve real gRPC checkouts. A sidecar between checkout and its dependencies injects delays and refused connections and applies the chosen actions. Reflow sees only each call's duration and status code. It offers an action only where the method allows it: caching for pure reads, hedging for idempotent calls, a queue for the confirmation email, whose result checkout ignores, and a retry that resends only requests the sidecar refused before forwarding them, never a call that reached the service. Each plan is fitted from one 40-second observation and frozen by hash before its live runs.

Across three constructed incidents and 66 live runs, the frozen prediction of whether a run meets the target matched the measurement 61 times. The plan missed the target at its counterexample in 6 of 6 runs. The repair met it at the same counterexample in 4 of 4 runs. One plan missed: for the slow shipping provider, the plan was predicted to pass on all 24 draws and measured 94.6% and 94.8% at the original incident. Refitting after the runs on that incident's two no-action runs gives 18 and 21 of 24. The short observation is one plausible contributor. The shipping case has no qualifying repair among the 32 combinations tested in the model. See [the experiment report](backend/REMEDIATION.md) §10.3 and [the independent audit](FINAL_AUDIT.md).

**Lab use only.** The recorded sidecar retries Charge on gRPC Unavailable. Injected refusals happen before dispatch. An upstream error may arrive after payment. The [retry regression](tests/audit_retry.ps1) reproduces duplicate dispatch in memory, and the [backend handoff](backend_final_prompt.md) specifies the tested change. Do not use this policy with real payments.

![Recorded runs on Online Boutique](docs/screens/boutique.png)

Select **Payment & email → Follow the same 813 carts**. In a separate audit we restarted all services for each of four runs. The worst group went from 96.81% at the original load to 93.36% under stress, then 98.58% with the repair. Without the payment retry it reached 95.26%, exactly the minimum passing count of 201/211. The same carts and arrival times were offered, but faults could land on different calls. These four runs are excluded from the 66 above.

![Order outcomes that worsened in the separate four-run audit](docs/screens/matched.png)

### Verify without starting any services

The [evidence archive](docs/evidence/ob-checkout.zip) includes three frozen plans, calibration and observation data, and filtered order and call records. The default audit runs with Python 3.13 and the standard library. The optional planner replay needs the backend Python environment and rebuilds all three plans in a temporary directory with no injection settings or evaluation outcomes.

~~~powershell
python tests/audit_ob.py
python tests/ob_matched.py
.venv\Scripts\python.exe tests/audit_ob.py --replay
node --experimental-strip-types tests/audit_boundary.mjs
~~~

### See why two checks can disagree

On **Sandbox**, use **Open a report or compare two** and select [search.json](docs/evidence/seed-271/search.json) and [fast.json](docs/evidence/seed-271/fast.json) together. These are independent local testbed runs of the same synthetic workload. Both picked the same plan and passed both confirmation rounds. **View trial** shows where the search observed an earlier miss. The comparison works offline, keeps each verdict separate and never starts a new run.

Recovery lab simulates a fixed six-service system in the browser. Costs are illustrative change points. A minimum is exact only for the specified actions, input, budget and simulator. Sandbox measures a controlled local HTTP testbed. In the [v1 evaluation](backend/AUDIT.md), both methods passed confirmation on 17 of 24 workloads.

The [blind2 evaluation](backend/AUDIT-v2.md) used three held-out rounds per plan on 36 new synthetic workloads. Reflow v2 passed 70 of 108 rounds versus 65 for the single-seed recommendation. The paired 95% interval for the difference included zero. All 22 plans endorsed by v2 passed all three rounds. Ranking across seeds followed by two confirmation pairs passed 71 of 108 rounds without online exploration. End-user validation remains outstanding.

## Reproduce the checks

~~~powershell
npm.cmd test
npm.cmd run contract
npm.cmd run bench
~~~

The first command checks engine invariants. The others regenerate the JSON schemas from the Zod contract and rewrite three benchmark reports under docs. The external arrival schedules are already included. To regenerate them from source see [data attribution and preprocessing](docs/decision.md#資料歸屬與重現).

With preview running in a separate shell, Chrome installed, and the backend stopped, run

~~~powershell
$env:REFLOW_URL = 'http://127.0.0.1:48173'
npm.cmd run browser
npm.cmd run test:contract
~~~

The first script operates desktop Chrome and updates docs/screens. The second intercepts requests in Playwright only, to check client state transitions. It provides no server evidence. The optional tests/gpu_probe.py times representative tensor operations with local PyTorch. It does not train a model.

## Provenance

Developed with OpenAI Codex assistance for research, design, frontend implementation, independent audit, tooling and documentation, and Claude assistance for backend implementation and testing. React, TypeScript, Vite, Three.js, D3, Zod, Lucide, Manrope and IBM Plex Sans are used locally. See [third-party notices](public/THIRD-PARTY.txt), package-lock.json and the [backend dependencies](backend/requirements.lock). Synthetic checkout scenarios were created for Reflow. The external experiment builds Online Boutique (Apache-2.0) from its upstream source on the local machine; it is not redistributed.

The Azure workload adapts the [Microsoft Azure Functions Invocation Trace 2021](https://github.com/Azure/AzurePublicDataset/blob/master/AzureFunctionsInvocationTrace2021.md) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), associated with [Zhang et al., SOSP 2021](https://www.microsoft.com/en-us/research/publication/faster-and-cheaper-serverless-computing-on-harvested-resources/). It extracts 28 windows, strips identifiers and accelerates arrival times by 20×. All checkout outcomes are simulated. No endorsement is implied.
