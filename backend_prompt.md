# Claude 實作任務｜Reflow 本機干預驗證引擎

**blind2 完成後的下一次修改請直接執行 [後端修正指令](backend_fix_prompt.md)。** 下文保留原始設計供查閱。不要重跑原評估流程。

你負責實作、執行、實驗、修正與交付後端。請在本專案直接完成程式，不要只回覆計畫。先讀根目錄 research.txt、skill/main_SKILL.md、skill/aux_champion_SKILL.md、README.md、docs/decision.md、contracts/wire.ts、contracts/project.mjs、src/{engine,robust}.ts、src/Sandbox.tsx 以及測試。遵循所有適用的本地 Skill 與使用者最新指示。桌面版、零額外預算、禁止付費 API，不用 computer-use，不做影片、不對外發布。不要用歷史專案的程式。保持前端與既有研究檔，必要契約變更須同步所有消費者並記錄。用英文傳回 UI 文案，文件與結案說明可用繁中。

## 1. 使用者、產品邊界、完成定義

值班工程師遇到結帳逾時。提高逾時上限會延後發現失敗，盲目增加重試可能讓已失去呼叫者的工作耗盡資源，單看成功請求 p95 又可能獎勵大量失敗。給定變更預算，找出讓同一批訂單在期限內收到兩個必要分支回應的低成本措施組合。分別檢查全程、第一波與第二波，保留少數方案反而害到的訂單。

瀏覽器已能跑精確到整數毫秒的離散事件模擬、枚舉 64 個組合、重播、單項消融、跨種子與壓力分析。你的核心責任是補上「模型可能錯，下一次有限的真實測試花在哪裡，以及何時應拒絕背書」這一段。以同一批外生事件，分別驅動未調整與已調整的真實本機 HTTP 服務，量測實際排程、傳輸、佇列及結果，再更新實驗決策。以上為受控微服務測試床，服務需求與故障由參數注入。沒有使用真實信用卡、商店或客戶，不能聲稱恢復真實營收或可直接部署到任意叢集。

不可把模擬摘要、固定 JSON、回放、預設案例答案、瀏覽器送來的數字或重新命名的 sleep 曲線填入實測。以 ID 對齊呼叫者實收事件和服務端紀錄。只在本機隔離環境執行，不接收任意 URL、命令或檔案路徑，不改使用者系統服務。啟動命令只能管理自己建立的程序。失敗要報錯，沒有真實 runner 時保持離線。

## 2. 開發與交付結構

- 在 backend/ 新建 Python 3.13 套件 reflow、鎖定依賴、Go module、測試、Windows 的 setup.ps1、start.ps1、bench.ps1 與說明。既有前端用 Node 24、npm ci、npm run dev。不要另建前端。優先用專案 .venv，記錄 Python、torch、Go、Windows、Node 及 GPU 驅動版本。此機查到 Python 3.13.5、torch 2.6.0+cu124 可用，PATH 未找到 go 或 docker。請用官方免費 Go Windows amd64 發行版（支援中的穩定版，至少 1.23），解到專案忽略的工具目錄，鎖版本，命令內設定 PATH。不要求安裝 Docker Desktop、WSL 或全域變更。
- reflow/api.py 使用 FastAPI、Pydantic v2、uvicorn 單個程序，綁 127.0.0.1:8787。jobs.py 管理非同步工作、持久化、取消、恢復讀取。一次一個實測 job，避免機器競爭。CPU/GPU 計算及 Node、Go 子程序不能阻塞 API event loop。透過同源 Vite proxy。若提供單程序入口可在 /api 後掛載 dist，SPA fallback 不得吞掉 API 錯誤。
- projection.py 用 subprocess argv 呼叫 node --experimental-strip-types contracts/project.mjs，cwd 為 repo 根，一次從 stdin 傳 UTF-8 request，讀 stdout JSON。只產生低保真先驗和外生亂數。不要移植第二套隨機流程。保留 stderr 診斷，避免預設小型 stdout buffer 截斷。預測與實測分目錄保存。
- cmd/lab、internal/service、internal/load、internal/telemetry 用 Go 原生 net/http、monotonic clock、獨立 FIFO、結構化 JSONL、OpenTelemetry Go SDK（可用本地檔案 exporter）實作真服務。預先 build，避免量測時編譯。runner.py 限制範圍、管理就緒、重設與收尾。aggregate.py 從逐單資料獨立重算，posterior.py、design.py 負責模型與選樣，evidence.py 生成 job 與檔案。bench/ 分開切分、oracle、基準、消融、分析。
- artifacts/<id>/ 保存 request.json、版本與執行環境、投影、每輪選擇前的預測與決策、兩個 arm 的 offered.jsonl、orders.jsonl、spans.jsonl、queues.jsonl、worker 統計、分析、job.json 及可讀 report.md。以 SQLite 或同目錄暫存檔原子替換更新進度。中斷重啟後原進行中的 job 清楚標為 failed，不得憑空續出結果。版本控制不加入大型原始資料、工具鏈、模型快取或使用者匯入的檔案。另留少量自有合成流量實測樣本與可重算指令供審計。

## 3. 唯一線上契約 reflow.v1

以 contracts/wire.ts 為權威，執行 npm run contract 生成 draft 2020-12 的 request、health、job、trial、error、config.schema.json。直接拿 schema 驗證真 API、CLI、測試輸出。object 為 strict、unknown keys 拒絕，每個欄位都必填，nullable 也要給 null。數值用有限 JSON number，整數欄不接受 bool。所有 keys 區分大小寫。UTF-8、application/json，API 結果不快取。src/Sandbox.tsx 已經會呼叫以下路徑。

|Method / path|成功回覆|行為|
|---|---|---|
|GET /api/v1/health|200 health|即時給 version、ready、message。缺工具或測試床不可用時 ready=false 並給可操作原因。忙碌仍可讀狀態。|
|POST /api/v1/runs|202 job|body 嚴格 request，驗證後立即回 queued 或 running。UI 請求逾時 6 s，不在此等待試驗。|
|GET /api/v1/runs/{id}|200 job|完整快照，UI 每 1.4 s 查一次。id 限英數底線連字號、1–80 字。|
|POST /api/v1/runs/{id}/cancel|200 job|無 body。送出取消訊號，停止排新試驗，結束所屬子程序，回 cancelled，或若已終止則回最終原狀。禁止遲到結果蓋過取消。|

失敗統一回單欄物件 {"message":"..."}。404 未知 ID、409 正忙、422 結構或語意錯誤、503 未就緒、500 非預期錯誤。worker 已受理後的失敗走 job.status=failed。不能直接回 FastAPI detail 陣列。保留最後有效的完整 trials，部分 arm 不列入。

可重跑的輸入範例（無任何測量結果）

~~~json
{"version":"reflow.v1","input":{"seed":271,"rate":16,"surge":220,"deadline":450,"payment":122,"stock":45,"failure":18,"arrivals":null},"settings":{"target":95,"budget":5},"mask":10,"policy":"search","trials":5}
~~~

- seed 1..2147483647。rate 為基本 orders/s 5..100，surge 為百分比 100..350。deadline 200..1500 ms。payment 20..350、stock 10..250 是兩個高峰內的平均服務毫秒。failure 0..35 是兩個分支各次 attempt 的獨立失敗百分比。arrivals 為 null 或 1..4500 個非遞減整數毫秒，0..23999，重複值代表同時到達，逐列獨立 ID。匯入時覆蓋 rate、surge 的到達生成，仍保留高峰服務時間。UI 支援 at_ms CSV，API 只收 JSON。settings.target 70..100 用百分數，budget 0..10 用變更點數。mask 0..63，成本不可超出 budget。
- paired 限 trials=1，僅做指定 mask 的獨立 confirm。search 限 3..12 整數輪，先測指定 mask，之後自適應，最後至少一輪 confirm。trials 是上限，含確認，1 輪 = 一個 baseline arm 加一個 candidate arm，非單個 HTTP 請求。mask=0 也是合法 A/A 對照。只剩 0 可測時做 A/A 校準，再確認並說明無可用變更。
- job 必有 version、id、request（原樣回傳）、status、message、trials、decision。status 依序 queued → running → completed 或 cancelled/failed。開始時 trials=[]，decision=null。message 包含現況、輪次與進度。completed 必有至少一筆屬於決策 mask 的 confirm。decision 只含 mask、verdict、detail。verdict 為 supported、inconclusive 或 missed，detail 用一句英文給目標、獨立確認與限制。結論主體是測試床上的候選方案。
- 每筆 trial 給連續 1-based index、mask、phase（test 或 confirm）、baseline、candidate、rescued、regressed、gainCI、predictedGain、reason。最後欄 human-readable，必須源於選樣紀錄，說明為何嘗試，包括成本、是否挑戰較便宜方案或確認。predictedGain 是測試前預測的全程成功率差，範圍 [-1,1]，缺失用 null。gainCI 是實測率差的 95% 區間 [low,high]，同樣為比例差，非百分點，不足時 null。UI 會乘 100。不得用事後真值重寫事前預測。
- 每個 arm 嚴格為 offered、onTime、attempts、p95Ms、orphanMs、waves。waves 固定兩項，依序各只含 offered、onTime。整體含非高峰，所有計數非負整數。兩臂每個 cohort 分母相等。p95Ms 是按原訂到達到成功結束的毫秒，以最近秩 ceil(0.95*n) 計，無成功為 null。attempts 只數 Checkout 對 Inventory 及 Payment 的實際呼叫（含首次與重試），不數 DB，不假定每單都來得及開始。orphanMs 是所有工作槽在其呼叫期限之後消耗的毫秒總和，可超過牆鐘時間。其他欄放 artifacts，不要偷加到 wire。
- 每筆都須滿足 rescued = |失敗→成功|，regressed = |成功→失敗|，rescued − regressed = candidate.onTime − baseline.onTime。兩臂互斥資料缺行時判定 trial 無效，不能自行縮小分母。JSON 的 order id 不用浮點，內部從 0 編號，UI 從 1 顯示。CLI 用相同 schema 匯出 job.json，前端可直接匯入。

## 4. 固定測試床、因果配對及測量

### 4.1 低保真與高保真共用的設計

contracts/project.mjs 會回 version、source=simulation、schedule、draws、results、ranking。schedule 是已生成的到達毫秒陣列。draws[id][node][attempt] 給 [uService,uError]，draws[id][6][branch-2] 給 jitter，均在 [0,1)。results[mask] 包含模擬的全程、兩波、總嘗試、重試、逾期工作、p95、成本等。ranking 是可行 mask 的排序。只把 schedule 和 draws 以及必要設定送入 Go；runner 不得讀取 results 或 ranking。這個界面讓預測誤差可觀測。

每個 job 使用 request 的同一個 schedule。第一輪採原始 draws；之後第 t 輪（從 1 起）把 seed 改為 1 + ((原 seed − 1 + 104729×(t−1)) mod 2147483647)，arrivals 指定原 schedule 後再投影。確認採尚未用過的 draws。每個 arm 共用該輪外生事件，同一 id/node/attempt 未被使用的亂數直接略過，不能以 PRNG 執行順序決定。禁止看確認實測再挑 mask。壓力測試與外部 workload 的 schedule 可以不同，但一輪內絕不不同。

|node|服務、流向|工作槽|平均需求 ms|
|---|---|---|---|
|0|Gateway → Checkout|6|7|
|1|Checkout 同步啟動 2 和 3，等待兩條完整鏈|8|12|
|2|Inventory → Stock DB|5|20|
|3|Payment → Ledger|4 或 8|普通 52，高峰 payment|
|4|Stock DB 回應查詢|3 或 6|普通 32，高峰 stock|
|5|Ledger 回應冪等寫入|2 或 4|36|

時間起點為該 arm 的發令時間。按進入各節點佇列時刻判斷是否在 [4000,10000)、[14000,20000) ms 高峰。單筆需求 max(1,floor(mean×(0.68+0.64×uService)+0.5)) ms。2 和 3 於本地處理結束時若 uError < failure/100 回傳 retryable failure，不呼叫 DB。資料庫請求沿用分支 attempt。Ledger 用 run/arm/order 作冪等鍵，真正更新本機記憶體帳本，記錄重複請求但只 commit 一次。Stock DB 以同樣 ID 存取測試商品表。不能用成功寫入帳本代替 checkout 收到完整回應。

各節點本地工作完成即釋放本地工作槽，再由協調 coroutine 等下游，不得跨 RPC 持有 worker。0/1 FIFO 不因池滿拒絕。2..5 排隊容量為 6×該 arm 的工作槽數（不含執行中），進入時若無槽且已達上限，立即拒絕並記錄。從 0 和 1 到各分支使用絕對 order deadline = scheduled arrival + deadline。第 0 次 attempt 立即啟動，每次 until = min(order deadline, 分支開始 + timeout)。收到錯誤、拒絕或逾時可重試，預設最多再試 2 次，每次等 5 ms，到了訂單期限就不再發新呼叫。成功必須兩條分支各有一個在自己 until 內完成的有效回應，且最終 load client 在 order deadline 內實收成功。每條分支只能 settle 一次；上一個已過期的 attempt 即使完成也不能當新一次的答案。某分支失敗時另一條照自身預算走完。未啟動、拒絕、超時、重試耗盡和遲到全都留在分母。

服務端已排隊或開工的預設工作會繼續，晚到也會觸發下游。協調者在 timeout 後忽略結果，與 server-side 工作取消分開。不能讓客戶端 timeout 自動清除所有下游工作。使用 detached context 加顯式 attempt deadline，強制 job cancel 例外。orphanMs 累加 max(0,finish−max(start,expire))，不含排隊、未執行或 socket wait。該定義僅量逾期工作，不推論所有無效工作。

|mask bit 值|措施|點數|
|---|---|---|
|1|取出 FIFO 時若已逾期跳過，逾期後不再發起下一層 DB 工作，不中斷執行中的需求|1|
|2|分支 timeout 從 120 改 320 ms，仍受訂單期限限制|1|
|4|最多一次重試，等待 10+floor(70×jitter) ms|1|
|8|Payment 4→8|2|
|16|Stock DB 3→6|2|
|32|Ledger 2→4|3|

mask 用 OR，成本相加，是變更複雜度權重。若要談真資源用量，另量 CPU-seconds、RSS、slot-ms 和實驗牆鐘。不可把點數換成貨幣。

### 4.2 高保真執行

1. 每個 arm 以專用 Go 程序啟動六個 loopback HTTP listener，彼此有獨立 queue、pool、路由、統計與真實 socket 呼叫。不准在記憶體直接串函式代替 HTTP。每輪清空狀態，先做不入帳的連線預熱，warmup drain 後重設。配置足夠 idle HTTP connections，避免隱藏 transport queue。需求可用受控 timer 模擬 I/O，仍需實際路由、工作與負載。另做有實際 JSON 編解碼及資料查寫的 CPU/I/O 混合 regime 檢驗模型偏移。
2. 同程序共用 monotonic epoch 以減少跨程序時差，另記牆鐘供稽核。先量 timer overshoot 分布，記錄 OS、Go runtime，參考 [Go time](https://pkg.go.dev/time)。開迴路用絕對時間發送，不能等待上一筆完成。報 scheduled→actual dispatch lag p50/p95/max 與未發出數。任何未發出的項目都留下 miss 和原因。若 p95 lag > 10 ms 或有生成器遺失，標記實驗品質不足，不能 supported，保留該次結果並計入成本。記錄等待所有已接受工作 drain 的額外時間。若超出 60 秒 drain 上限則不完整，不可當有效觀測。
3. 每個 trial 順序執行 A/B 或 B/A，第一輪由 seed 奇偶決定，之後交替。不可共用工作槽、快取與帳本或讓兩臂互搶資源。每輪最少約 48 秒外加啟動、排空及推理，UI message 明示哪一臂與已經過時間。中斷不得偽造第二臂。每次量測保留一樣的 trace 成本，做一次有無 tracing 的觀測偏差比較。
4. W3C traceparent 傳遞，每個訂單一個 trace。保留 originalOrdinal、node、branch、attempt、parent、trace/span id、scheduled、arrival、queued、start、end、until、responseObserved、status、queue depth、commit、late flag。以單調時間微秒記錄原始值，匯總再轉 ms。每 250 ms 記實際 queue 和槽數。完整送出明細，檔案批次寫入避免同步磁碟阻塞量測。
5. 診斷要分解 queue / local / downstream / backoff / transport。從 client 實收結束點逆走最後完成的必要分支，將 fan-out 重疊區間只算一次。逾時只歸因至 caller 等待邊界，分離 detached work。列出變差的具體 ID、對應兩條 trace 和等待改變，不以最大耗時直接宣稱根因。所有匯總從落盤原始事件獨立重算。

## 5. 決策演算法

### 5.1 精確投影、對照與差異化

訂單 i 的結果 Y_i 屬於 {0,1}。群組成功率 q_g = ΣY_i / N_g。面向使用者的最差值 W = min(q_all,q_wave1,q_wave2)，跳過空群；target 除以 100 得 τ。可行域為 cost(m) ≤ budget。模擬器先選 W≥τ 的低成本方案，同成本取更高 W、更多成功、更低逾期工作、更少嘗試、更小 mask。若全數失敗，改成依 W、成功數、低成本、低 orphanMs、低 attempts、低 mask 排序並清楚標示無解。只有完整模擬枚舉可對該固定輸入宣稱最低成本，絕不推廣成真實最低成本。

實測昂貴，不能把 64 次枚舉搬到真機當產品策略。以已知排隊模型作為結構化先驗，使用跨方案、跨時段的高斯過程學習模擬與測試床間的落差。每輪取得回應後，估計再量某個方案對最終選擇的價值。將最後的確認預算和探索分開。記錄 baseline 與 chosen 的 2×2 配對表，若有兩個動作 i、j，另報 interaction = successes(ij) − successes(i) − successes(j) + successes(0)。只有實測四格在相同外生設計下完備時才報實測交互作用，其他用 simulation 標明。此機制與 [Sage §4.2–4.3](https://people.csail.mit.edu/delimitrou/papers/2021.asplos.sage.pdf) 已有的多服務反事實及執行控制區分，核心可檢驗假設是同等實測預算下能提升獨立確認率、降低誤背書或節省變更。

### 5.2 樣本、專用代理模型與訓練

每輪抓取所有合規 masks 的投影。採用互斥 g∈{offpeak,wave1,wave2}，避免重複計 all；offpeak 的 N 和成功數由總數扣兩個高峰。空群移除。輸入 x=(m,g)。本次的 external schedule 固定，所以 N_g 固定。計數 k,n 的穩定 logit z = log((k+0.5)/(n-k+0.5))，觀測為 y_tmg = z_real(t,m,g) − z_sim(t,m,g)。兩臂各存一組觀測，A/A 也保留兩次獨立測量，不能把基準後驗當真值。每次使用同種子同輪模擬扣除該輪外生擾動。真實輸出不進入投影。只用已完成、品質合格的 test 更新，confirm 永不回流。模型估母體落差，固定投影模板取 job 第一輪的 z_sim，不因後續確認樣本更改決策。預測新種子時使用該輪投影作 offset。保存殘差矩陣與 fit 時間戳。

初始實作為精確多輸出 GP，PyTorch 線性代數或 GPyTorch，禁止只做固定加權打分。

- s 是每個 mask 六個 0/1，d 是 Hamming 距離。p(s) 為 15 個二階交乘 s_i×s_j。f_m 取第一輪模擬的三組 z、log1p(orphanMs/N)、attempts/N、cost/10，群空時該 z 補 0 並移除其訓練行。按這次完整候選表中心化、標準差下限 0.1。不得用真實標籤標準化特徵。
- K_m = 0.40 exp(−d/2) + 0.20 (1+p·p')/16 + 0.40 exp(−||f−f'||²/(2 dim f))。B = 0.6 I + 0.4 11ᵀ。K((m,g),(m',g')) = σ² K_m B_gg'。另在同 trial 的觀測噪音 block 加 0.1² 11ᵀ 表示共用機器狀態，不加到 latent test covariance。初始 σ=1，常數均值 0。對角噪音下限 0.08²，初值 max(0.08²,1/(k+0.5)+1/(n-k+0.5))，每輪以到達時間的配對 block bootstrap 方差取更大者。新點尚無 k 時用該 mask 模擬 k，記為 observation noise，不誤當 posterior mean。
- 在固定開發資料集上用分 job 的 marginal negative log likelihood 加 log 參數 L2 先驗，fit σ、兩個 length scale、三分量 softmax 權重、B 的等相關係數（sigmoid 限 0..0.9）。初值如上，Adam lr=0.03、最多 150 步，驗證 NLL 15 步無改善取最佳 checkpoint，尺度限制 [0.15,6]。各 job 獨立建 covariance，loss 依有效觀測數正規化再跨 job 平均。開發與驗證按 workload family/參數分組，至少 20 個開發 jobs、8 個驗證 jobs，各計畫 3–5 個實測 masks，包含 A/A、單項與交互作用。可從已收集之合格 dev trials 建庫，嚴禁讀 held-out 標籤。另保存未調參初值的比較。若調參在驗證集惡化，凍結先驗版本並記錄，不能略過實驗。
- 線上固定 hyperparameters，每新增合格 trial 用完整歷史重新 condition。L=chol(K_oo+Σ+1e−6 I)，μ=K_*o solve(Lᵀ,solve(L,y))，C=K_** − VᵀV，V=solve(L,K_o*)。取對稱，分解使用 FP64，數值失敗逐級 jitter 到 1e−3 並記錄，仍失敗就明示模型失敗。不可 explicit inverse。沒有 checkpoint 也能以明示的 prior 模式工作。先驗與訓練版於 manifest 記清楚。
- 在所有候選×時段上同步抽 256 個共同隨機向量（固定 Sobol scrambled seed，inverse normal 截端點），輸出 sigmoid(z_sim+sample)，以 N_g 加權還原 q_all，再計 W、P(W≥τ)、全程增益分布、期望成本與後悔值。高峰不能被 offpeak 平均掩蓋。predictedGain 存該輪執行前 posterior 平均 q_all(m)−q_all(0)。A/A 預測差為 0。

模型選擇需在本任務上證明。[BoTorch 多資訊源 KG](https://botorch.org/docs/tutorials/discrete_multi_fidelity_bo) 提供多保真選樣參考，[BOCS](https://proceedings.mlr.press/v80/baptista18a.html) 可對照二階布林結構，[SMAC3](https://github.com/automl/SMAC3) 使用 RF 類代理。[TabICLv2](https://github.com/soda-inria/tabicl) 提供可本機執行的表格回歸預訓練模型；確認權重授權後，以官方 regression v2 checkpoint、只用 dev 與當前已觀測特徵、在 validation 對照殘差 MAE 與排序，記錄版本、推理與載入成本。若無合法權重存取，保留具體阻礙與完整 RF、二階 Bayesian ridge、GP 結果。另查 [TabPFN](https://github.com/PriorLabs/TabPFN) 的權重限制，較新版本有獨立非商業條款，不可把程式庫授權套到權重。[Erms](https://github.com/Cloud-and-Distributed-Systems/Erms)、Sage 的資源建模與圖神經網路適合較多變的拓樸；此處固定六服務、每次最多十二對樣本，需要跨備選的 joint covariance。無文字生成、分類或 embedding 任務，不引入聊天模型決策。

### 5.3 下一次試驗與停止

search 的最後 C 輪保留給單一鎖定方案確認，C=1（3–4 trials）、2（5–8）、3（9–12）。首個 test 為指定 mask，後續僅用 test 結果。若候選已耗盡，允許以預期資訊價值最高的重複量測，不得重播舊值。對零預算或只有一個候選，略過多餘的探索並回報原因。paired 沒有探索，僅用指定 mask。短預算的確認只代表該次條件。

每個後驗樣本下的 utility（預先固定，另做敏感度分析）為

~~~text
satisfied = 1[W >= τ]
U = 2*satisfied + W + 0.2*q_all - 0.015*cost - 2*max(0,τ-W)
V(posterior) = max_m E[U(m)]
~~~

只在可行成本集合上比較。用有限集合的 one-step knowledge gradient，而非單純最大變異。對每個可能的下一輪 a，選擇 H 抽取 (0,a) 的所有非空群觀測，S=HCHᵀ+Σ_next。生成 64 個共同的標準常態 fantasy，y'=Hμ+chol(S)ε。更新 μ'=μ+CHᵀS⁻¹(y'−Hμ)，C'=C−CHᵀS⁻¹HC。對 C' 用 64 個共同內層樣本估 V，計 KG(a) = mean(V')−V。為減少 Monte Carlo 最大值偏差，對同一批 fantasies 也評估當前最佳固定 mask 的期望作 control variate，以 mean_f(max_m E[U|f]−E[U(m_current)|f]) 實作非負估計。臨近同分以 256 fantasies 對前兩名重算。剩餘探索每輪選最高 KG，再依較高可行率、較低點數、較小 mask 破同分。不要以試驗 cost 重除已包含的變更成本。記錄所有 KG、utility、選擇原因與觀測前 posterior，用新結果重算。最後鎖定 mask 選 posterior mean utility 最大者，允許從未測過的 mask 但必須真做確認。保留全候選排名與 posterior oracle regret 分布。測量 acquisition overhead。

實作時每批處理 4–16 個候選，使用 batched triangular solves 和矩陣向量化。避免為每個 fantasy 做一次大 Cholesky。可用條件抽樣恆等式 X_cond = X + CHᵀS⁻¹(y'−HX−noise)，X 與 noise 獨立於 fantasy；每個 fantasy 重用同一批 X/noise。比較含共同噪音與不含的 ablation。所有選樣 RNG 獨立於 runner 使用的隨機流。

### 5.4 確認與不確定性

每輪以 scheduled arrival 為群聚鍵，對兩臂同步重抽 1 s 連續區塊，依 offpeak、wave1、wave2 分層，區塊內全部訂單一起取。2000 次 bootstrap，重算總增益（比例差）的 2.5/97.5 百分位。每輪少於 8 個非空區塊或任何有效分母無法穩定估計時 gainCI=null。確認階段先抽 confirm pairs 再抽配對區塊，計每次最差 W 及增益。記錄 0.5 s / 2 s 區塊敏感度。跨佇列累積使區塊有相關性，區間是實驗性穩定度指標，不保證統計覆蓋。

- missed 若有效確認資料匯總後 W<τ。品質不足、缺資料、確認間方向矛盾、點估計過關但證據不足則 inconclusive。未達標不改 target。
- supported 僅在每輪確認皆過關、每個非空群每輪至少 30 單、至少 8 個活躍區塊、量測品質合格、bootstrap W 的單側 95% 下界 ≥ τ 且非零方案的增益下界 >0 時成立。mask=0 僅檢查兩臂達標與穩定度，detail 說明維持原狀。單一 confirm 要寫明是 single replay。若沒有有效資料禁止 supported。若實測失敗，不可換用預測掩飾。
- verdict 不代表部署授權。decision.detail 包含「確認幾對、最差率、證據範圍或未通過原因」。保留基準更快卻少成功、沒有單一修復奏效、實測反轉、無解以及健康 A/A 等反例。

## 6. 硬體與預算

已在本機以 tests/gpu_probe.py 測試 PyTorch FP64 192 latent cells、36 訓練觀測、256 draws 等矩陣運算，CPU 6 threads 約 5.14 ms/block、4070 SUPER 約 3.47 ms/block、allocated peak 19.7 MiB。這只是 shape probe，沒有完整 KG、模型品質或吞吐保證。GPU 總量 12282 MiB，首次觀測桌面已使用約 1405 MiB。不要用總量直接配置模型。

- 令 Go、Node、Python 分時工作。16 logical CPU，初始 GOMAXPROCS=6，torch.set_num_threads(6)，量測期間不並跑訓練或瀏覽器壓測。記錄每輪 CPU、RAM、GPU、負載生成抖動。32 GB RAM 下原始事件串流寫檔，限制後端工作集在 16 GiB 內；當下剩餘空間先查，資料取樣按小時處理。
- GP 不量化，FP64 Cholesky，posterior draws 可對照 FP32 版本，若改變選擇須記錄。根據完整推理 p50/p95 和記憶體選 CPU 或 CUDA。CUDA 保留至少 2 GiB 桌面餘裕，工作程序峰值上限 min(8 GiB,當下 free−2 GiB)，減少同時候選批量保持總樣本數。每次報 allocated、reserved、nvidia-smi peak，不能只報權重大小。TabICL 做獨立對照，先測 FP32，再依官方支援 BF16 autocast 分批，驗證與原精度排名和誤差。無需 4-bit LLM 或付費推論。嚴禁把 shape probe 寫成已完成模型訓練。

## 7. 資料來源、切分與競爭基準

### 7.1 分清三層證據

1. 基準層為合成模擬。tests/compare.mjs、tests/transfer.mjs、tests/azure.mjs 和 docs/*.json 可重算，只能用來校對前端與規劃先驗。已經看過這些種子與表格，禁止當作未使用的後端 holdout。前端 Stress-test plans 掃描 src/robust.ts 定義的 8 個變體，依通過數、滿 7 時先取低成本、最差兩個 W 平均、平均成功率、較低成本、mask 破同分。固定方案另外 12 個 seeds 只做敏感度分析。
2. 主要證據為六服務 controlled HTTP testbed。必測健康 A/A、Payment 慢且反覆 retry、Stock DB 慢、兩者同時慢、間歇性失敗、匯入瞬間尖峰、第二波仍積壓、刻意無解、低預算。用不同機制驗證模型偏移。除了與模擬同分布，加入隱藏的週期性 ledger stall（相對 arm 起點每 2 秒的前 150 ms，Ledger 額外 70 ms），以及 JSON/資料處理負載、服務時間長尾。對長尾用獨立共享亂數產生 5% 三倍需求，其他乘 0.89473684 保持均值。這些 profile 只在 bench manifest 設定，不偽造 UI 輸入或傳給分析器，不可透露 injected truth。配對兩臂必須相同。
3. 外部 arrival shape 使用已附 docs/azure-windows.json。來源與處理見 [Azure Functions Invocation Trace 2021](https://github.com/Azure/AzurePublicDataset/blob/master/AzureFunctionsInvocationTrace2021.md)、tests/azure.py、docs/decision.md。依該資料專頁以秒解讀，end−duration 為到達，起點每 12 小時，480 秒壓縮 20 倍，時間戳已由提供方修改。保留 CC BY 4.0 歸屬。只評估 arrival pattern transfer，並非 Azure checkout 實績。用原始 trace 另取每半日第 3600 秒開始的 480 秒為獨立分布外測試，固定窗口選擇規則，不重疊已檢視段。空窗或超過 4500 筆時列為不支援並報數，不得挑輸贏。保留原來的高峰 service slowdown。若做第二來源，[Alibaba v2022](https://github.com/alibaba/clusterdata/blob/master/cluster-trace-microservices-v2022/README.md) 的 MCR 是正規化聚合值，僅能作負載形狀，不能當逐筆真實到達或修復真值。先核授權。RCAEval 沒有本題動作配對標籤，不拿 root-cause Top-1 冒充修復率。

### 7.2 實驗設計

- 先固定 manifest 與 evaluation CLI。dev、validation、blind test 在 workload 參數、時間窗、故障機制與 seeds 分組，避免同一事件切到兩側。分別用 300000、600000、900000 起始 seed，每 job 間隔 100，檢查與各輪偏移不相撞。固定 settings.target=95、budget=5 為主，budget 1/3/10 和 target 90/99 另報。將失敗、超時、取消、資源上限及成本記錄對齊。
- 必須測完整決策。獨立測試至少 24 個 synthetic workloads（健康、單瓶頸、雙故障、暫態、隱藏偏移、不可行各至少四個）及外部段。主比較每方法上限 5 對，最後 2 對確認，另掃 3、8 對。每個方法看到相同輸入、同批測量機會和預測先驗，特殊無先驗消融例外。測試前凍結參數與規則。若要節省時間，可對同一 workload、trial index、mask、機器 regime、seed、順序完全相同的離線實驗共用真實觀測，實作 reveal-only cache，策略選完才揭露；標為 offline replay，按完整查詢成本計分。交互式 runs 每次均重新執行。另至少對最強 baseline 和主方法做 6 組不共用的端到端新跑。先按 48 秒/對估牆鐘，提供斷點續跑與剩餘時間，不把子集宣稱完整。
- 小型 oracle 至少 6 個情境限 budget=3，完整測完所有合規 mask，各至少 3 對獨立重複，平均 W 與成本建立經驗上界。oracle 只給評估器，不能污染模型。報 oracle uncertainty，不把 noise winner 當真實最佳。提供完整 budget=5 的可重跑模式。
- Baselines 必有維持原狀、只改 mask=4、最長 queue wait 對應可執行資源動作、[CRISP](https://www.usenix.org/conference/atc22/presentation/zhang-zhizhou) 啟發的最後完成分支 exclusive time 排序、最佳單項、逐步貪婪、壓力貪婪、純模擬排序及均勻可行抽樣。另加 Bayesian ridge 二階 action features+Thompson sampling、無模擬 offset 的同 kernel GP+EI 與最佳驗證集代理。耗用真 trace 的方法將首次 baseline probe 算入預算，任何單次完整枚舉只限低保真。貪婪每次加一個符合剩餘成本且改善排序的 bit，達標或無改善停止。壓力版用相同 8 個變體與 src/robust.ts 排序。不能聲稱重現了完整 Sage/CRISP。
- 消融去除 paired seeds、pairwise term、機理投影、模擬衍生 f、群組約束、KG（換 posterior exploit）、未訓練 GP、取消最後確認（只作離線誤背書對照）。固定其他因素。測 acquisition runtime、負載量測 overhead、timing sensitivity、舊版本與本機 calibration。
- 主要指標是 held-out 每 job 最終獨立確認達標率（分母含無解，另列 oracle-feasible 子集）、supported 的錯誤率與 coverage、每 1000 筆淨救回、退步訂單、首次達標消耗試驗數與牆鐘。沒有成功時不要只刪掉失敗 job，報截尾與上限。次要指標包含變更點數、orphan worker-seconds、attempts、成功 p95、預測增益 MAE、P(pass) Brier 與分箱校準、區間覆蓋、oracle regret = U(oracle)−U(selected) 及通過者成本差。若要判定誤背書，以額外凍結驗證對作標籤，這批結果不能提供給 planner。以 job 為配對抽樣單位做 10000 次 bootstrap，報差值與 95% 區間、分子分母及實際 seeds，不用同一 job 內每筆訂單膨脹樣本數。
- 技術勝出門檻是新資料上相對最強的同預算 baseline，有可重現的達標率增益或相近達標率下更低試驗成本，且誤背書、退步訂單及變更成本同時可接受。只有預先指定主要比較且差值區間排除 0 可宣稱有方向性優勢。結果平手或更差要直寫，分析失敗機制，修改後另開新的盲測切分。不要用條件不同的論文數字或事後改指標填補差距。

### 7.3 競品邊界

[Backoff Lab](https://github.com/qsxustc/backoff-lab) 有重試策略比較與單客戶回放，[Stability Sim](https://github.com/marcbrooker/stability-sim) 有離散事件多組件建模，[Grafana](https://grafana.com/docs/grafana/latest/datasources/tempo/service-graph/) 有服務圖，[Datadog](https://docs.datadoghq.com/bits_ai/bits_remediation/) 與 [Dynatrace](https://docs.dynatrace.com/latest/intelligence/sre-agent) 有調查或修復支援，[Steadybit](https://docs.steadybit.com/concepts/actions) 能組合負載與驗證。Sage 已有多服務聯合診斷，[Slowpoke](https://www.usenix.org/conference/nsdi26/presentation/xie) 研究吞吐變化，[自適應斷路與重試](https://acme.able.cs.cmu.edu/pubs/uploads/pdf/Mohammad___Paper___6.pdf) 也已有先例。不可宣稱全球首創。這次要讓人能從成本受限的聯合修改，追到逐單反事實，再追到同流量真實服務配對結果與為何改判。未操作的競品只作能力對照。

## 8. 驗收與交接

1. 在乾淨的專案環境完成一條命令啟動，交付確切 Windows 指令、安裝及停止方法、CLI 跑 JSON、不中斷 UI 的實驗方法。保留 package-lock、Python 與 Go 鎖檔和重新產生資料的腳本。不要改動系統服務、雲端或提交平台。
2. npm test、npm run build、node tests/contract-ui.mjs 是前端與協議檢查；後者是測試攔截，不能當後端驗收。npm run browser 是離線路徑。另撰寫真實 Playwright integration，不攔截 HTTP，不使用 computer-use。實際跑一次 paired、一次 5 輪 search、一次取消，測重新載入後續查、匯出再匯入、預算越界、無效排程、找不到 ID 及服務無法啟動。各端點成功與錯誤均通過 schema；job 回應包含正確 request。
3. 用單訂單、同時突發、已過期回應到達、前一個失敗而重試成功、兩支同時成功、雙重 ledger reply、無到達的高峰做事件驗收。證明真實 HTTP 由程序監聽及跨服務 trace 可查，沒有 oversubscription、重複成功、時間倒流、分母縮小或錯誤清除 in-flight 工作。對兩個案例獨立從 JSONL 重算，計數需一致，時間聚合允許檔案精度誤差。測試 deliberate mismatch，使實測改變排序或拒絕背書，保留真實失敗證據。
4. 提供 conditioning 與 fantasy 的小矩陣參考測試、策略不能接觸 oracle 的資料流檢查、同 budget 及固定 seed 可重算性。驗證估計 utility、KG、候選排名與事前快照。提交 dev/validation/test 明細、所有方法完整表、消融、成本、失敗案例、學到的 hyperparameters、模型與資料來源授權、外推限制。保留模型沒有改善的結果。
5. 完成後寫 backend/AUDIT.md，列出可重跑命令、真實跑過的版本、實驗總分母、未完成項、已知風險、關鍵原始證據路徑、前端接線變動、AI 工具及第三方依賴揭露。不要替下一輪獨立審計下結論。交付目標是可從 UI 觀測、可被獨立推翻的完整本機產品。
