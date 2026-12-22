# Reflow 後端獨立審計

2026-12-13（台北） · 受查版本為本機未提交的 Claude 後端與整合測試，前端基點 8c56ee8。依 [後端規格](specs/backend_prompt.md) 與 [既有評估協定](bench/PROTOCOL.md) 審查。協定檔時間早於主測試，沒有不可變的事前版本可獨立證明凍結。本文保留所有既有量測、標籤與失敗，沒有重跑任何 arm 或調整門檻。

**既有紀錄與計算可重現。自適應搜尋未達技術勝出門檻，判定與取消問題仍阻擋產品驗收。** 使用者可以在受控測試床上比較一個方案。就目前證據，預設採模擬推薦再做確認較省實驗時間。保留自適應搜尋供研究。沒有證據支持自動部署、真實訂單收益或跨系統優越性。

[逐案資料表（1,630 列）](bench/audit-results.csv) 含每個方法、原始 seed、mask、成本、確認 W、品質、判定、獨立標籤、計費時間及順序異常。1,618 列來自共用量測設計，另 12 列為 fresh。多個政策重用資料，列數不能當作獨立樣本數。

## 1. 主要比較

每項工作以第 4、5 輪合併計數，W 取全程、第一波及第二波準時比例的最小值，空波跳過。預算 5 點，W ≥ 95% 算達標。主比較包含全部 24 個工作，每族 4 個。supported 要再滿足逐輪、品質、樣本量及區間等條件。凍結後第 11 輪是另一批服務抽樣的單次驗證標籤，本身也有隨機誤差。

|指標|Reflow|sim_rank|
|---|---:|---:|
|確認達標|17/24|17/24|
|至少有一個鎖定方案通過標籤的子集|16/16|16/16|
|supported|15/24|15/24|
|supported 中標籤未達標|1/15|2/15|
|第 11 輪達標|16/24|15/24|
|每工作量測對數|5|2|
|每工作按實測時間計費（分鐘）|4.099|1.639|
|平均變更點數，全部工作|2.667|2.833|
|平均變更點數，共同達標 17 組|2.412|2.176|
|每千單淨救回，工作等權|492.077|487.799|
|每千單退步，工作等權|0.096|0.096|
|平均每確認候選臂逾期工作秒數|16.71|31.39|
|平均分支嘗試次數|2,270.71|2,270.06|
|成功訂單 p95 的工作中位數（ms）|272.385|285.624|
|首次達標對數中位數（截尾工作）|1（6）|1（7）|

兩者在每一個工作上的通過與否都相同，19/24 連方案也相同。按工作配對重抽 10,000 次，NumPy default_rng(0)，達標差 0，95% 百分位區間 [0, 0]。所有實測配對差都是零，重抽必然退化，不能據此宣稱母體等效。淨救回差 +4.28/千單，區間 [−0.70, 11.04]。成本差 −0.167，區間 [−0.625, 0.250]。時間加總每次查詢兩臂的原始 wall，含重播計費，不含標籤、模型與離線分析。這比直接使用混入快取命中的 seconds 更適合比較。Reflow 用約 2.50 倍量測時間。

成本方向會隨分母改變。主比較共同通過案合計 41 對 37 點，共同失敗案 23 對 31 點。預算放寬到 10 也相同，達標案 40 對 37，失敗案 31 對 60。全部平均 2.96 對 4.04 的差異來自失敗案。未能證明成功修復更便宜。

### 反例與機制

- **test-bottleneck-1，mask 18**。兩方皆 supported。Reflow 對相同方案三次探索 W 為 99.25%、47.37%、45.49%，品質均合格。鎖定時 P(pass) 仍為 1.0。確認 W 為 98.31%，單側下界 95.68%。第 11 輪 W 降至 40.60%，第一波僅 108/266，Stock DB 佇列觸頂 36，拒絕 170 次。該輪發送 lag p95 僅 5 µs，模擬也得到第一波 108/266。沒有證據能把這次失敗歸咎於發送延遲。
- 第一輪投影固定，GP 學同輪模擬與實測的殘差。當兩者一起崩落，殘差仍可能很小。256 個後驗抽樣大多反映固定模板的模型不確定性，未涵蓋完整跨種子波動。第 2 輪模擬第一波為 262/266，實測卻為 126/266，另有模型失配。不能把顯示的 100% 讀成下一次重播一定通過。
- **test-double-1**。Reflow 鎖 10，sim_rank 鎖 2。兩者確認皆過，第 11 輪分別為 100% 和 88.75%。這是一個避免誤背書的例子，尚不足以推出一般效益。T=3 與 T=8 的一分優勢都來自同一個工作。主比較 14/24 個工作三次探索只選一種 mask，另 8 個選兩種，2 個選三種。

## 2. 次要結果與更正

|設定|Reflow|對照|確認率差 95% 區間，百分點|
|---|---:|---:|---|
|oracle 工作，3 點|5/6|5/6|[0, 0]|
|fresh，對照為 surrogate|4/6|5/6|[−50, 0]|
|外部到達時序|4/28|4/28|[0, 0]|
|T=3|15/24|14/24|[0, 12.5]|
|T=8|15/24|14/24|[0, 12.5]|
|成本上限 1、3、10|7、15、17 / 24|7、15、17 / 24|各 [0, 0]|
|門檻 90%|17/24|17/24|[0, 0]|
|門檻 99%|6/24|7/24|[−12.5, 0]|

除 fresh 外對照皆為 sim_rank。掃描共用工作和部分實測，屬探索性結果。比較表中的區間不作多重比較推論。

**fresh** 的 5 比 5 是第 11 輪候選標籤數。依原確認指標，兩方六案全部選相同 mask，四案共同通過，fresh-shift-0 共同失敗。唯一分歧 fresh-shift-1 都鎖 2，合併 W 為 16.20% 與 99.35%，兩方各兩個確認對均有品質失敗，原判定分別 missed 與 inconclusive。第 11 輪兩候選皆 99.54%，surrogate 的基準臂仍不合格。兩方各 supported 4/6。僅作敏感度檢查時，共同確認品質合格者 4/5 對 4/5。原分母維持 6。surrogate 是依主測試基準的達標率、成本、退步依序選出，實際採 RF。各方法各 72 個私有 arm，含標籤，先執行 Reflow，未平衡方法順序。fresh 是 Python 策略到 Go 的實跑，沒有經完整瀏覽器路徑。

**99% 的落後**來自品質合格的 test-double-2。Reflow 選 26，W=98.7864%，sim_rank 選 10，W=99.0291%，後者判定仍為 inconclusive。品質異常在 test-shift-2，該案雙方都沒過。即使只看共同合格確認，99% 仍是 6/23 對 7/23，T=8 為 15/23 對 14/23。不能刪除異常後宣稱翻盤。

**Oracle** 另取六案，每案完整列出成本 ≤3 的 17 個 mask，各量 3 次（21–23 輪），共 306 個候選臂，基準臂在同一工作與輪次共用。以每方案平均 U 重算，Reflow 和 sim_rank 的平均 regret 是 0.0025 與 0，平均成本 2.333 與 2.167。唯一方案差異 oracle-transient-1 選 3 與 2，前者多一點，效用少 0.015。oracle-double-0 的經驗最佳 mask 7 在三輪重抽中勝率僅 73.65%，其餘五案 100%。三次重複提供的辨識力有限。

**外部時序** 來自 [Microsoft Azure Functions Invocation Trace 2021](https://github.com/Azure/AzurePublicDataset/blob/master/AzureFunctionsInvocationTrace2021.md)，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)，作者與原始論文見 [資料歸屬](../docs/decision.md#資料歸屬與重現)。每半日自 3600 秒取 480 秒，移除 ID，壓縮 20 倍，28 個窗口共 22,162 筆排程。與前端已知窗口分開，結果來自本機結帳測試床。Reflow 確認達標的窗口（從 0 編號）0、11、15、22，標籤僅 11 維持，0、15、22 由 97.09%、95.83%、97.50% 降到 94.19%、94.44%、94.68%。窗口 1 反向由 93.75% 升到 99.03%。兩方法的 supported 均為 0/28，不能把三次反轉算成三次誤背書。

### 全部主設定與消融

|方法|確認通過 /24|supported|其中標籤沒過|點數均值|
|---|---:|---:|---:|---:|
|Reflow|17|15|1|2.67|
|sim_rank|17|15|2|2.83|
|surrogate|17|14|1|2.75|
|gp_ei|17|15|2|2.88|
|br_ts|17|14|2|3.33|
|queue_wait|17|14|2|2.96|
|crisp（啟發式）|17|14|2|2.92|
|uniform|17|14|2|2.88|
|stress_greedy|16|14|1|3.58|
|greedy|15|13|2|2.79|
|best_single|7|7|1|0.83|
|retry1|4|0|0|1.00|
|unchanged|4|4|0|0.00|
|abl_noprojection|16|13|1|3.00|
|abl_nogroups|17|15|2|2.29|
|abl_exploit|17|14|1|2.71|
|abl_untrained|17|14|1|2.79|
|abl_unpaired|17|15|1|2.71|
|abl_nofeatures|17|15|1|2.58|
|abl_nopairwise|17|15|1|2.67|
|abl_noshared|17|15|1|2.67|

所有使用實測的方法首輪都能拿到模擬第一名。uniform 也有此起點。abl_unpaired 仍共用 A/B 抽樣，只將殘差參考改成第一輪。abl_noprojection 同時拿掉 offset 與特徵，仍使用模擬首選及 k0 噪音。這些比較無法獨立歸因於配對、投影或 KG。真正取消配對種子、取消確認、效用敏感度及完整區間覆蓋率仍缺。

## 3. 品質、程序與獨立查核

- 正式 measurements.jsonl 有 2,794 筆，依序為 dev 192、val 64、test（含掃描）1,282、oracle 491、ext 621、fresh 144。各筆時間區間沒有重疊，累計 19.10 小時 arm wall。全部使用 HTTP over Unix domain sockets，每臂一個 Go 程序內有六個服務。沒有量測六台主機的網路效應。
- 雙通道驗證另做 64 臂，其中 4 臂品質失敗。W 平均差 −1.46 個百分點，95% 區間約 [−3.53, −0.001] 個百分點，超過允許的 ±0.5。差值標準差 0.0756，單通道 A/A 為 0.00317，也超過 1.5 倍門檻。lanecheck.json 記錄 pass=false、lanes=1。**正式量測全程單通道**。雙通道及 overhead 不併入 2,794。
- [逐筆查核](bench/check_raw.py) 從所有 offered 與 orders gzip 重新驗證 1,991,517 筆客戶端紀錄的 ID、到達與收件時間、準時、波段、成功向量、p95、品質、Go 計數及量測日誌。兩臂與不同輪次重複同一排程，這個總數不代表獨立顧客。
- [事件查核](bench/check_traces.py) 讀取主比較雙方第 4、5、11 輪共 159 個相異 arm、120,465 筆訂單、1,880,835 筆 spans、478,434 次分支嘗試。核對實收、trace、呼叫方向、DB 回覆、分支期限及唯一成功、ledger 去重、工作槽上限和逾期工作。檢查通過。其餘臂未逐條重建所有內部 span。
- [獨立彙整](bench/audit.py) 從 arm 成功向量、分群與計數重組確認、逐單救回與退步、計費、標籤和 regret。共用設計的 10 張既有分析表都對得上。fresh 使用各自私有庫，另核對兩臂品質與 12 個輸出檔。新增工具遇缺工作、錯誤或關鍵欄不一致會停止，避免默默縮分母。
- 正式 20/2,794 臂（0.72%）不合格，全為 mixed 情境發送 lag p95 >10 ms。沒有重測或替補。品質問題集中於以下三案，比例低仍足以扭曲小樣本比較。

|工作|不合格臂|實際影響|
|---|---:|---|
|dev-shift-1|1|第 4 輪 c28，13.6 ms。train.job_data 排除整對，僅 1–3 輪各 6 筆。GP 與 dev 代理資料都走這條路。|
|fresh-shift-1|13|Reflow 8、surrogate 5。Reflow 探索 3 對全失效，鎖定前 observations=0。surrogate 的 r2 基準、r3 候選不合格仍進入線上更新。兩邊 r4、r5 都不可靠。|
|test-shift-2|6|T=8 的 r7、r8 c10，影響 Reflow、sim_rank、greedy。99% 下 Reflow 的 r2、4、5、11 c26。r2 探索被 GP 排除，r4、5 確認與 r11 標籤卻仍進統計。合格 r3 的 W=98.88%，仍低於 99%。主設定的確認及標籤沒有用到這些失敗臂。|

**量測條件有額外變因。** [service.go](internal/service/service.go#L310) 每臂各自校準 JSON 工作量。同一 test-shift-2/c26 在 r3、4、5 的 mixedUnitsPerMs 約 233.46、117.61、143.89。每毫秒實際執行指令量不同，不能把差異全歸因於 mask 或單一故障。外加 [load.go](internal/load/load.go) 在建立 goroutine 前已記 dispatched，發送延遲不含 goroutine 排程與真正開始 HTTP 的時間。應另存實際發出時間，區分發令器慢與服務阻塞。

**觀測成本。** overhead.json 的兩種 mask × 三種模式 × 三次，18 次都 280/280，p95 範圍 135.908–137.747 ms。僅 spans 的 CPU 秒數中位數為 0.734 / 0.703，關閉兩者反而 0.984 / 1.016。runner 每 0.5 秒輪詢，記錄末次存活樣本，缺少退出時總量。單一健康工作、重複少，不能推斷追蹤降低 CPU 或完全沒有開銷。

## 4. 模型與資料流

[模型重播](bench/check_model.py) 在記憶體重算開發 24 工作 570 筆、驗證 8 工作 192 筆。驗證 NLL 由 1.311762 降至 1.260368，第 29 步參數與 [prior.json](reflow/prior.json) 一致。用 CPU 重播 24 個主測試工作共 120 輪和 48 次 KG。逐輪核對當時可見殘差、效用、選樣、預測、確認鎖定與時間先後，皆一致。此部分沿用模型原始函式，證明程式能重現，不構成另一套數學實作的獨立證明。未發現主方法讀取未來實測或 oracle 標籤的證據。

|驗證方法|logit 殘差 MAE|記錄的排序正確率|
|---|---:|---:|
|模擬|0.2754|97.62%|
|GP 原始|0.2211|97.62%|
|GP 調參|0.2429|97.62%|
|RF|0.2153|97.62%|
|二階 Bayesian ridge|0.3125|100%|
|TabICLv2|0.2240|95.24%|

NLL 改善與殘差 MAE 惡化同時成立。排序僅有 42 對，且 [surrogates.py](bench/surrogates.py#L139) 把留出輪的殘差加回第一輪 z0，得到的目標與該輪真實準時率有別。rateMAE 與排序不能作為真實 q 的驗證。RF 依殘差 MAE 選出。最終 run.surrogate_model 以 dev+val 重擬合，與 GP 只在 dev 學參數的設計不同。沒有讀取 test 標籤訓練的證據。

主測試 predictedGain MAE 約 1.15 個百分點。按第 11 輪標籤計 P(pass) Brier，test 0.0581、ext 0.0847。事後以 0.2 寬度分箱，列非空箱的平均預測與實際標籤通過數。

|集合|[0, .2)|[.6, .8)|[.8, 1]|
|---|---|---|---|
|test|0.000，0/6|0.625，0/1|0.995，16/17|
|ext|0.019，1/25|0.770，0/1|0.885，1/2|

硬體記錄為 Windows 11、10 核 16 執行緒、31.8 GiB RAM、RTX 4070 SUPER 12,282 MiB，驅動 610.88。Python 3.13.5、NumPy 2.2.6、Torch 2.6.0+cu124、Node 24.14.0、Go 1.27.5、OTel 1.48.0。acquisition.json 四個開發案例在 64 個合規方案下，FP64 KG p95 為 CUDA 76.9–83.8 ms、CPU 543.6–587.4 ms。峰值 allocated 234.85 MiB、reserved 394 MiB。acq.py 排除了 0 動作，產品會包含它，不能當作完整 job 延遲。實驗時間主要由 HTTP 量測決定。

## 5. 尚未通過的驗收項目

以下是對受查版本的發現及給 Claude 的修正條件。審計沒有修改受查的決策、服務、演算法或凍結協定。

1. **高，品質與確認數。** [design.py](reflow/design.py#L181) 先判 W<τ，之後才處理品質與方向矛盾。以原始失敗 pair 直接呼叫 verdict，fresh-shift-1 與 99% 的 test-shift-2 都在兩對皆不合格時回 missed。[jobs.py](reflow/jobs.py#L253) 略過 InvalidArm 後只要求至少一對，可能用剩下一對就給 supported。應先判品質、實際與預定確認數、方向衝突，再判達標。保留所有失敗與成本，缺失時回 inconclusive 或無有效確認時 failed。加測兩輪少一輪、兩輪皆差、正反增益矛盾。歷史 raw pass 保持原定義。
2. **高，舊取消可能中斷新工作。** [Manager.cancel](reflow/jobs.py#L399) 對已取消的舊 ID 仍呼叫全域 kill_children。隔離測試以攔截函式驗證，未實際結束其他程序。只允許正在轉態的工作以其專屬取消事件終止自己的 child。測 A 取消、B 啟動、重送 A 取消，B 需完成。另需處理兩個 Manager 指向同一 artifacts 時 recover 誤判其他活躍工作，尤其是測試的第二服務。
3. **高，快取與物理順序。** [cache.py](bench/cache.py#L80) 按工作、輪、角色與 mask 逐臂保存。多個候選共用 b0，訂單一致不代表實驗順序一致。依 at 時間戳，主比較 Reflow 0/120、sim_rank 5/48 對偏離預定順序，均為不同方案的第 5 輪。每次應先跑候選，實際在 b0 後約 2.5 分鐘才跑。ext 的 sim_rank 亦有 8/56。種子均偶數，工作間沒有平衡起始順序。新實驗需以完整對為快取單位，綁定 profile、順序、二進位、資料設計與輸入版本，並固定每對 mixed 工作量。舊資料無法還原未發生的順序。
4. **高，彙整與對照品質不對稱。** [analyze.py](bench/analyze.py#L54) 跳過無 locked 的錯誤檔，忽略確認和標籤品質，未成功時以 trialsUsed+1 截尾，與協定的 T+1 有差。本次結果完整，主比較中位數不變。br_ts、gp_ei、surrogate 未一致排除壞探索輪。新增 audit 工具已檢查完整性並另列品質，下一版須統一所有政策規則。協定未授權選擇性重測。
5. **中，推論與診斷。** 建議新研究分開估計跨抽樣波動與模擬偏差，鎖定前針對不同外生種子計算風險。確認用新的重複驗證，不得拿舊標籤改門檻。paired 只有一次且沿用 UI seed，屬同抽樣的實測重播。aggregate.diagnose 把第一次到最後一次發起的整段時間歸為 backoff，包含嘗試本身，timeout 的排隊亦可能算到等待界線之後。須拆開先前 RPC、重試等待與 detached work，驗收時檢查分解守恆。
6. **中，契約與可重現性。** wire.validate_request 以預期訂單量 >4,275 提早拒絕部分實際可能 ≤4,500 的合法設定。health 同步執行兩次有 20 秒 timeout 的 subprocess，可能超過 UI 的 6 秒。曾有 ETIMEDOUT，但沒有證據確認因果。標籤固定 r11，未來若將 benchmark 擴至 T≥11 會與實驗輪衝突，應先保留獨立範圍。未釐清前限本次 T=3、5、8 設計。

## 6. 重現、交接與限制

從專案根目錄執行。以下命令不量測、不覆蓋 prior 或原始分析表。完整查核需保有本機 data/bench、data/external/azure-3600.json 和原版本程式，資料目錄不隨 Git 發布。只要檢查各案結論可直接讀 [CSV 快照](bench/audit-results.csv)。CSV 的 passed 是原規則，confirmOK 為所有確認對皆合格，labelArmOK 按基準、候選排序。orderMismatch 只列預算內的查詢輪。

~~~powershell
powershell -ExecutionPolicy Bypass -File backend\bench.ps1 -Step analyzeFresh
powershell -ExecutionPolicy Bypass -File backend\bench.ps1 -Step audit
~~~

個別步驟可從根目錄分別執行。

~~~powershell
$env:PYTHONPATH = 'backend'
$py = '.venv\Scripts\python.exe'
& $py backend/bench/check_raw.py
& $py backend/bench/audit.py --all
& $py backend/bench/check_traces.py
& $py backend/bench/check_model.py
& $py -m pytest backend/tests -m 'not testbed' -q
~~~

- 新增輸出為 data/bench/audit-raw.json、analysis-fresh-T5-b5-t95.json、audit-comparisons.json、audit-results.csv。按用途保留原始的 measurements.jsonl、manifest.json、devval.json、surrogates.json、acquisition.json、oracle-b3.json、lanecheck.json、overhead.json 和 pipeline.log。原始事件在 arms/工作/r輪次/b0 或 c方案，fresh 在 fresh/方法/arms 下。查核用 summary.json、workers.json、meta.json、orders/offered/spans.jsonl.gz，預測快照在 runs/設定/方法/工作/rounds/輪次/decision.json。測試工作 seed 公式為 900000 + 1000 × 族序 + 100 × 族內索引，族序從 healthy、bottleneck、double、transient、shift、infeasible 依序 0–5。後續抽樣 seed 每輪加 104729。
- [完整實驗入口](bench.ps1) 的 all 在**新的工作副本**使用，需先按 [README](README.md) 放好原始 TXT。這會訓練並啟動大量實測。有資料的副本會重用既有快取，無法視為新盲測。額外診斷由 backend/bench/ 中的 lanes.py 2 lanecheck.py measure、lanecheck.py analyze、acq.py、overhead.py --reps 3 各自執行。正式實驗不要開雙通道。新的比較必須另開工作、資料路徑與事前協定，保留這批資料作迴歸。
- 原 pipeline.log 記錄早期 pytest 失敗、兩次 Playwright 選擇器失敗、一次 8787 連線逾時及數次續跑。最後一次自 04:45:49 續跑，沿用較早已通過的測試，22:50:06 pipeline done。既有紀錄為非測試床 41 通過、測試床 7 通過，[真實整合腳本](../tests/integration.mjs) 通過 paired、五輪 search、重載、匯入匯出、取消與錯誤處理。沒有 HTTP 攔截。最後整合產物在 artifacts/run-20261213-044556-e0ms、044648-e29i、045059-pffe（後兩者共用 run-20261213- 前綴）。既有 9 個 job.json 均可由 wire 驗證，其中也有較早中斷的 failed 工作。這次沒有重跑耗時的 7 個實測測試、瀏覽器整合或任何有爭議的量測。
- 獨立審計重跑非測試床 41 項，另在隔離的 CPU Python 3.13 環境依 [重建鎖檔](requirements.lock) 安裝，pip check、TabICL 匯入、runner 就緒及相同 41 項通過。Go vet 和獨立編譯成功。原 .venv 會讀取系統套件，原本缺 requirements.lock。新鎖檔從已安裝套件的依賴關係重建，非事前證據。修正 setup 使用的 Torch 變體及健康檢查工作目錄、失敗退出，並補齊 bench 的外部資料參數、fresh 所需主分析、離線彙整與掃描分析。未做全新 CUDA 下載安裝或重跑完整 pipeline。沒有改前端接線，仍使用 reflow.v1 與 8787，前端測試攔截程式和真實整合分開。
- 使用 Claude 實作後端與整合測試，OpenAI Codex 進行前端、規格、獨立查核及重現工具工作。主要依賴見 [Python 鎖檔](requirements.lock)、[Go modules](go.mod)、[前端套件](../package.json)。本機 Go 與 OpenTelemetry、FastAPI、Uvicorn、PyTorch、NumPy、scikit-learn、psutil、jsonschema。驗證比較使用 TabICL 2.2.1 的 tabicl-regressor-v2-20260212.ckpt，預設服務使用 GP。沒有把模型權重放進交付檔，依賴版本不代表權重授權；權重條款、可分發性、獨立載入成本與 BF16 對照仍缺完整證明。未進行使用者研究或 production 驗證。

**下一版的優先順序。** 先修品質與取消，消除共用單臂和獨立校準造成的順序差異。再把「給定初始推薦，是否值得多花三對量測」作為可否證的研究問題。用探索期異質性與多種子投影預測確認風險，預先設定停止規則。與固定兩對的 sim_rank、同成本多次確認、同上限自適應方法比較，報同一批達標案的成本、誤背書、拒絕背書比例及實際試驗時間。在新資料證明前，避免把 GP 的複雜度或單次漂亮案例寫成勝出證據。
