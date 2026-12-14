# Reflow 本機干預驗證引擎（backend）

本機每個量測臂各啟動一個 Go 程序，內含六個 HTTP 服務。兩臂共用到達排程與服務抽樣，依序量測事故原狀與候選變更，逐單比對救回與退步。API 監聽 127.0.0.1。

預設搜尋 v2 將候選方案投影到 24 個保留規劃種子，以多輸出 GP 修正模擬與實測的落差，逐種子估計達標機率與效用。搜尋用 knowledge gradient 選擇下一個實測方案。最後一次探索優先量測當下尚未測過的領先方案，更新後排名仍可能改變。提前停止時，從實測全過且預測達標機率至少 95% 的方案中選效用最高者。確認輪決定 supported / inconclusive / missed。`Settings(risk=False)` 使用 v1 規劃器，沿用新版判定規則。詳見 [v2 獨立審計](AUDIT-v2.md)、[修正紀錄](REMEDIATION.md) 與 [v1 審計](AUDIT.md)。

## 需求

- Windows 11 x64、PowerShell 5.1 以上、Node.js 24（npm）、Python 3.13（`py -3.13` 或 `python`）。
- 不需要 Docker、WSL、雲端帳號或付費 API。Go 由 setup 下載官方 1.27.5 windows-amd64 壓縮檔（SHA-256 固定）到 `backend/.tools/`，只在命令內設定 PATH。
- 可選 NVIDIA GPU（CUDA 12.4 版 torch）；沒有 GPU 時加 `-Cpu`，演算法相同，只是 acquisition 較慢。

## 安裝、啟動、停止

```powershell
powershell -ExecutionPolicy Bypass -File backend\setup.ps1          # Go、.venv、鎖定依賴、build lab.exe、npm ci、npm run build
powershell -ExecutionPolicy Bypass -File backend\start.ps1          # http://127.0.0.1:8787/ 前景執行，Ctrl+C 停止
powershell -ExecutionPolicy Bypass -File backend\start.ps1 -Background
powershell -ExecutionPolicy Bypass -File backend\start.ps1 -Stop    # 只結束此腳本記錄的程序樹
```

UI 與 API 同一個程序（`python -m reflow serve --dist`）。要即時改前端時保持 start.ps1 執行，另開 `npm.cmd run dev`，Vite 會把 `/api` 代理到 8787。Sandbox 頁的 **Run experiment** 送出目前設定；**Cancel experiment** 會停止排程並結束該 job 啟動的 lab.exe。

## 不經 UI 跑 JSON

```powershell
$env:PYTHONPATH = 'backend'
.venv\Scripts\python.exe -m reflow run backend\samples\paired.json      # 一對確認，約 1 分鐘
.venv\Scripts\python.exe -m reflow run backend\samples\search3.json     # 三輪搜尋
.venv\Scripts\python.exe -m reflow run backend\samples\fast.json        # fast check：量測前跨種子選案，第 4、5 輪兩對確認，約 2 分鐘
.venv\Scripts\python.exe -m reflow validate artifacts\<id>\job.json
```

請求格式即 `contracts/wire.ts` 的 reflow.v1 request。輸出在 `artifacts/<id>/`：request.json、environment.json、`projection/round-k.json`（模擬投影）、`rounds/k/decision.json`（選擇前 posterior、KG、utility、殘差與原因）與 `rounds/k/analysis.json`（配對分析、區間、診斷）、`arms/rk-baseline|candidate/`（offered/orders/spans/queues/otel JSONL、workers.json、meta.json、process.json、spec.json）、job.json、decision.json、manifest.json、report.md。

UI 不中斷時要做實驗，請用 CLI 或 bench；兩者共用同一台機器，量測期間不要同時跑訓練、瀏覽器壓測或另一個 arm（API 一次只執行一個 job，第二個回 409）。

## 測試

```powershell
$env:PYTHONPATH = 'backend'
.venv\Scripts\python.exe -m pytest backend\tests -m "not testbed"   # 模型、API、資料流、可重算性（不啟動 arm）
.venv\Scripts\python.exe -m pytest backend\tests -m testbed         # 真 testbed 事件驗收與 deliberate mismatch（約 6 分鐘）
node --experimental-strip-types tests/integration.mjs               # 真 Playwright：需先 start.ps1 -Background，約 12 分鐘
```

v2 可提前停止，所以整合測試的搜尋只要求 3–5 個連續 trial，且最後兩個是鎖定方案的確認。完成的工作另寫 lock.json，記錄鎖定原因、全體領先者、合格集合，以及鎖定前是否量過該方案。

請求的 `policy` 可為 `paired`、`search`、`fast`。`fast` 必須搭配 `trials: 5`，確認固定在第 4、5 輪。伺服器支援的清單由 `GET /api/v1/capabilities` 公布，前端只在清單含 fast 時顯示 Fast check。fast 不做探索，背書只依兩次確認，見 [REMEDIATION.md](REMEDIATION.md) 第 8 節的同工作對照。

搜尋模式的規劃策略由 `Settings.strategy` 選擇：`v2`（產品預設）、`fast`（量測前跨種子排名加兩次確認）、`guided`（先量領先者的有條件探索，只供離線評估）。離線比較：`python backend/bench/eval_strategies.py blind2`，不會量測。

## 基準實驗

已保留完整量測資料的機器可執行以下離線查核。第一行只做 fresh 彙整，第二行查核全套資料並在記憶體重算 GP。兩者都不啟動量測。逐工作結果另存於 [audit-results.csv](bench/audit-results.csv)。

~~~powershell
powershell -ExecutionPolicy Bypass -File backend\bench.ps1 -Step analyzeFresh
powershell -ExecutionPolicy Bypass -File backend\bench.ps1 -Step audit
~~~

從頭執行時在獨立副本準備 data/external/AzureFunctionsInvocationTraceForTwoWeeksJan2021.txt，來源見 [資料說明](../docs/decision.md#資料歸屬與重現)。預先登錄的協定見 [bench/PROTOCOL.md](bench/PROTOCOL.md)。bench.ps1 的 all 會更新 prior、重用同名快取並執行主實驗、oracle、fresh、外部測試、消融與掃描。不要在凍結資料上重跑 all。lanecheck、acq 與 overhead 為另行測量，詳見 [AUDIT.md](AUDIT.md)。

### 失效邊界

`backend/bench/boundary.mjs` 在 blind2 每個鎖定方案上搜尋盒內最小反例，並與 Sobol、隨機取樣做等預算比較（只模擬）。`backend/bench/boundary_live.py run` 在測試床第 301–303 輪重現反例與修復。結果與限制見 [REMEDIATION.md](REMEDIATION.md) 第 9 節；反例的逐格極小化、局部非單調檢查與 v1 封存見第 10 節。

### 外部系統：Online Boutique 結帳閉環

**先看[最終獨立審計](../FINAL_AUDIT.md)。** 離線查驗原始結果請在專案根目錄執行 `python tests/audit_ob.py`。若需從移除注入設定的資料重新規劃，使用 `.venv\Scripts\python.exe tests/audit_ob.py --replay`。兩者都不會開啟服務或覆寫量測。下方是歷史實驗建置流程，請在獨立副本及空的 data/ob 中重建，避免舊的目錄快取與新計畫混用。report 會改寫 docs/ob-loop.json。

歷史版代理對一般 Unavailable 也會重試。只有確認尚未送達時才符合這組實驗的付款重試假設。這個實驗使用本機模擬商店，不可把策略用於實際付款。[修正與測試](../backend_final_prompt.md)。

在 Google 的 [Online Boutique](https://github.com/GoogleCloudPlatform/microservices-demo)（Apache-2.0，commit d2e4dbdd）上跑完整閉環：原始事故、反例搜尋、實測失敗、修復、獨立重測。七個上游服務以原生程序執行（Go、C#、Node.js、Python），cartservice 用內建記憶體模式。唯一的原始碼修改是 [productcatalog-windows.patch](ob/productcatalog-windows.patch)：把 Unix 訊號處理移到 build tag 檔，讓目錄服務能在 Windows 編譯。

- **故障與措施在服務之外。** checkoutservice 經由 sidecar [obmesh](ob/cmd/obmesh/main.go) 呼叫所有相依服務。obmesh 依 Istio 故障注入的語意，在轉送前加延遲或回 UNAVAILABLE，並執行快取、對沖、重試被拒呼叫、非同步佇列四種政策。服務本身的執行時間不被替換或重播。
- **措施由方法語意產生**（[spec.py](ob/spec.py)），只對規劃器在紀錄中看到退化的方法提供：快取只給純讀取（GetProduct、Convert），對沖只給冪等且不可快取的方法，佇列只給結果被 checkout 忽略的方法（SendOrderConfirmation、EmptyCart），重試只給出現過代理轉送前拒絕的方法，而且代理只重送這種拒絕，轉送後的錯誤一律不重送。ShipOrder 與 Charge 不冪等，不能對沖。
- **規劃器看不到注入設定。** [model.py](ob/model.py) 只讀每次呼叫的時間、方法、耗時與狀態碼。測試 `test_ob.py` 檢查規劃模組不匯入 [scenarios.py](ob/scenarios.py) 與 [measure.py](ob/measure.py)。
- **資料分開。** 無故障校準在 16–32 單/秒五個負載各 40 秒；每個事故的觀測是一次 40 秒、未套用措施的執行。規劃以 SHA-256 凍結後才量測，量測種子與觀測、校準都不同。

~~~powershell
powershell -ExecutionPolicy Bypass -File backend\ob\setup.ps1   # 一次性：上游原始碼、.NET 10 SDK（SHA-512 驗證）、建置、測試結帳後停止
python backend\ob\stack.py start                                  # 啟動並以無故障結帳確認就緒；stop 只結束 data\ob-stack\stack.json 的 PID
$d = 'data\ob-v2'                                                  # 新實驗目錄；data\ob 是唯讀的第一次閉環
python backend\ob\loop.py --data $d calibrate
python backend\ob\loop.py --data $d observe payment-email         # 另有 catalog-currency、shipping-payment
python backend\ob\loop.py --data $d plan payment-email            # 規劃器 2；寫入並凍結 plan.json
python backend\ob\loop.py --data $d measure payment-email         # 每次量測寫 manifest；續跑時逐欄核對
python backend\ob\loop.py --data $d report                        # $d\report.json；加 --publish 才寫 docs/ob-loop.json
python backend\ob\stack.py stop
python backend\ob\loop.py report                                  # 歷史資料：逐次核對後寫 data\ob\report.json
~~~

結果與限制見 [REMEDIATION.md](REMEDIATION.md) 第 10.3 節；重試只限代理轉送前的拒絕、量測同源與規劃器 2 見第 11 節。

### v2 盲測（blind2）

**目前版本見 [v2.2 Fast check 驗收](AUDIT-v2.2.md)。** 產品預設仍為 v2 搜尋，可選 fast，guided 只供離線研究。直接執行 `.venv\Scripts\python.exe backend/bench/audit_strategies.py` 可查核既有離線結果。加上 `--csv` 可列出 guided 各路徑缺少的第一個實測對。此命令不會補量。[v2.1 獨立審計](AUDIT-v2.1.md) 保留尚未開放 fast 時的紀錄。

協定凍結於 [bench/PROTOCOL-v2.md](bench/PROTOCOL-v2.md)，凍結雜湊在 data/bench2/freeze-blind2.json。量測以整對快取（同一輪的基準與候選連續量測），可中斷續跑。

以下三行是原版量測流程，只能在備妥舊版來源與獨立資料目錄的環境重建。查核現存結果請使用上方離線命令。

~~~powershell
$env:PYTHONPATH = 'backend'
.venv\Scripts\python.exe backend/bench/ensemble.py blind2          # 規劃種子投影，只模擬
.venv\Scripts\python.exe backend/bench/run2.py blind2              # 36 個工作 × 5 個政策 + 標籤，實測 372 分鐘
.venv\Scripts\python.exe backend/bench/analyze2.py --split blind2  # 主要比較：reflow − sim_rank 標籤通過率
~~~

凍結後工作樹已修改（v2.1，見 [REMEDIATION.md](REMEDIATION.md) 第 7 節）。舊版查核與重播請改用隔離快照：`backend/bench/archive_blind2.py run check_blind2.py`、`... run replay_blind2.py`。直接執行工作樹中的 check_blind2.py 會因雜湊不符而停止，這是預期行為。

主要比較為 +4.6 個百分點，95% CI [0, +12.0]，2 勝 34 和 0 負，未達顯著。v2 的 22 個 supported 全部通過三輪保留標籤，五個政策均未觀察到錯誤 supported。ens_rank 以跨種子模型選案，跳過探索後仍實測兩對確認。它的標籤通過數為 71/108，v2 為 70/108。v2 相較 v1 平均少用 1.03 對探索。校準、歸因限制與無需新量測的重現命令見 [第二輪獨立審計](AUDIT-v2.md)。原始報告見 [REMEDIATION.md](REMEDIATION.md) 第 4–5 節。

## 量測環境的已知事項

- 服務間預設走 Unix domain socket 上的 HTTP/1.1（`REFLOW_NET=unix`）。可用 `REFLOW_NET=tcp` 改走 TCP。未獨立確認先前 TCP 延遲的原因。
- arm 時鐘使用 QueryPerformanceCounter（解析度 100 ns），Go 在此機的 monotonic 讀數約每 0.5–1 ms 才跳一次。
- 每個 arm 結束後檢查發送延遲、排空、客戶端傳輸錯誤和計數。Reflow 的 GP 僅使用兩臂皆合格的探索輪。目前的判定先查品質與對數，確認對不合格一律 inconclusive；v1 歷史報表中的 missed 可能包含品質不合格的確認輪，須查看原始品質欄位。
