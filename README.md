# Reflow

Reflow lets an on-call engineer test a checkout recovery plan against the very same orders that missed their deadlines. The lab searches all 64 combinations of six interventions. It checks the entire incident and two surge windows, then shows the cheapest passing change set or how far the available choices fall short.

[Open the lab on this machine](http://127.0.0.1:48173/) · [Research & experiments](docs/decision.md) · [Backend specification for Claude](backend_prompt.md) · [Wire contract](contracts/wire.ts)

![Checkout retry storm with a congested payment queue and two proposed changes](docs/screens/lab.png)

## Run locally

Use Node.js 24 and npm. In PowerShell, from this directory, run

~~~powershell
npm.cmd ci
npm.cmd run build
npm.cmd run preview
~~~

Open http://127.0.0.1:48173/ in desktop Chrome. For live editing, run npm.cmd run dev and use the address printed by Vite. A local installation contains all fonts, graphics and simulation inputs. No hosted account, model download, API key or backend is required to explore the lab.

## Inspect a decision

1. On **Recovery lab**, switch between **Incident** and **With plan** at the same timestamp. Select Payment to inspect the queue. Drag the timeline to follow the second surge.
2. Open **Why this plan?** to remove one change at a time and check twelve other seeds. The starting case is deliberately chosen to expose interaction between timeouts and worker capacity.
3. On **Plans**, run **Stress-test plans**. Open a case where a plan fails, replay it, then restore the original inputs. The eight variations probe sensitivity. Their pass count is not an estimated production probability.
4. On **Orders**, compare the same ID across both paths. Export results or a reopenable configuration. Under **Edit workload**, load the configuration or supply a CSV with a single at_ms column and 1–4,500 nondecreasing integer arrivals from 0 to 23,999. Use only relative timestamps.
5. On **Sandbox**, export the actual run request. The runner stays offline until a compatible service listens on 127.0.0.1:8787. Vite proxies /api to that address. Only send workloads you intend the local runner to receive.

The implemented product is a deterministic discrete-event simulation of a fixed six-service system. Costs are illustrative change points. A minimum is exact only for the specified actions, input, budget and simulator. Each workload is recomputed in the browser. Local HTTP measurements, model calibration, an independent audit and end-user validation remain outstanding. See the [design notes](docs/design.md) and [failed cases](docs/decision.md).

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

Developed with OpenAI Codex assistance for research, design, implementation, testing and documentation. React, TypeScript, Vite, Three.js, D3, Zod, Lucide, Manrope and IBM Plex Sans are used locally. See [third-party notices](public/THIRD-PARTY.txt) and package-lock.json. Synthetic checkout scenarios were created for Reflow.

The Azure workload adapts the [Microsoft Azure Functions Invocation Trace 2021](https://github.com/Azure/AzurePublicDataset/blob/master/AzureFunctionsInvocationTrace2021.md) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), associated with [Zhang et al., SOSP 2021](https://www.microsoft.com/en-us/research/publication/faster-and-cheaper-serverless-computing-on-harvested-resources/). It extracts 28 windows, strips identifiers and accelerates arrival times by 20×. All checkout outcomes are simulated. No endorsement is implied.
