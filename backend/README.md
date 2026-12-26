# Backend

The live runner starts six HTTP services on `127.0.0.1`, sends them the same orders with and without a plan, and compares the two runs order by order. The planner that picks what to measure next is in `reflow/`, the services are in `cmd/` and `internal/`, and the Online Boutique loop is in `ob/`.

## Requirements

- Windows 11 x64, PowerShell 5.1 or later, Node.js 24, Python 3.13.
- `setup.ps1` downloads a pinned Go toolchain into `backend/.tools/` and Python packages into `.venv/`. An NVIDIA GPU speeds up the planner. Pass `-Cpu` to run without one.

## Run

```powershell
powershell -ExecutionPolicy Bypass -File backend\setup.ps1
powershell -ExecutionPolicy Bypass -File backend\start.ps1 -Background   # http://127.0.0.1:8787/
powershell -ExecutionPolicy Bypass -File backend\start.ps1 -Stop
```

The runner serves the built app and the API together. It runs one job at a time and answers 409 to a second one.

Without the app:

```powershell
$env:PYTHONPATH = 'backend'
.venv\Scripts\python.exe -m reflow run backend\samples\paired.json     # one pair, about 1 minute
.venv\Scripts\python.exe -m reflow run backend\samples\fast.json       # rank 24 simulated seeds, then two pairs
.venv\Scripts\python.exe -m reflow run backend\samples\search3.json    # adaptive search
.venv\Scripts\python.exe -m reflow validate artifacts\<id>\job.json
```

The request and report formats are in [contracts/wire.ts](../contracts/wire.ts). Every job writes its projections, decisions and raw orders to `artifacts/<id>/`.

## Test

```powershell
$env:PYTHONPATH = 'backend'
.venv\Scripts\python.exe -m pytest backend\tests -m "not testbed"   # about 40 seconds
.venv\Scripts\python.exe -m pytest backend\tests -m testbed         # starts the services, about 6 minutes
node --experimental-strip-types tests/integration.mjs               # drives the app, runner must be on, about 12 minutes
```

## Online Boutique

[Online Boutique](https://github.com/GoogleCloudPlatform/microservices-demo) (Apache-2.0, commit d2e4dbdd) runs as seven native processes. The only source change is a [patch](ob/productcatalog-windows.patch) that lets the catalog service compile on Windows.

- The [sidecar](ob/cmd/obmesh/main.go) sits between checkout and its dependencies. It adds delays and UNAVAILABLE errors before forwarding, and applies caching, hedging, retries and an async queue.
- [spec.py](ob/spec.py) offers only actions that are safe for a method: caching for pure reads, hedging for idempotent calls, a queue where checkout ignores the result, and retries for refusals that happen before forwarding.
- [model.py](ob/model.py) reads call times, durations and status codes. It never sees the injected settings.

```powershell
powershell -ExecutionPolicy Bypass -File backend\ob\setup.ps1
python backend\ob\stack.py start
$d = 'data\ob-new'
python backend\ob\loop.py --data $d calibrate
python backend\ob\loop.py --data $d observe payment-email      # also catalog-currency, shipping-payment
python backend\ob\loop.py --data $d plan payment-email         # writes and freezes plan.json
python backend\ob\loop.py --data $d measure payment-email
python backend\ob\loop.py --data $d report
python backend\ob\stack.py stop
```

This is a local demo store. Do not use the retry policy on real payments.

Results are in [docs/evaluation.md](../docs/evaluation.md).
