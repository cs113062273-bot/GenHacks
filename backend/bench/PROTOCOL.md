# Reflow 後端評估協定（測試前凍結）

本檔在任何 test、ext、fresh、oracle 量測前寫定。之後若改規則，另開新的盲測切分並在 AUDIT.md 記錄，不改寫本檔既有條目。

## 切分與資料

- dev 24 jobs、val 8 jobs、test 24 jobs（六族各 4：healthy、bottleneck、double、transient、shift、infeasible）、fresh 6 jobs、oracle 6 jobs、ext 28 個 Azure 窗口。定義在 `manifest.py`，種子起點 300000 / 600000 / 900000 / 970000 / 990000 / 940000，job 間隔 100，`check_seeds()` 確認第 1–7 輪偏移不相撞。
- 切分在工作負載參數（獨立抽樣）、匯入尖峰時間窗（dev 12.5–13.8 s、val 20.5–22.5 s、test 14.5–17.5 s、fresh 5–8 s）、隱藏機制（dev 無長尾；test 含 ledger、tail、mixed、ledger+tail）與種子上分組。
- 隱藏 profile 只經 `lab -profile` 進入 Go 測試床；planner、analyzer 與 wire 都讀不到。
- 外部段：Azure Functions Invocation Trace 2021（CC BY 4.0），每半日第 3600 秒起 480 秒、壓縮 20 倍；空窗或逾 4500 筆列不支援。實際 28/28 可用。服務參數沿用前端 Azure 案例（payment 122、stock 45、failure 18、deadline 450）。
- 先驗只用 dev 擬合、val 早停與驗收；test 之前凍結 `reflow/prior.json`。若調參後 val NLL 不優於未調參，凍結未調參先驗。

## 每個方法看到的東西

- 相同 request：mask 設為該 budget/target 下模擬器第一名（實驗室 UI 預設送出的方案），trials=5，最後 2 輪確認（3、8 輪掃描各 C=1、2）。
- 第 1..T−C 輪 test、第 T−C+1..T 輪確認，每輪外生 draws 由 `round_seed` 決定，同輪兩臂共用。A/B 順序由 seed 奇偶與輪次交替。
- 方法間以 reveal-only 快取共用 (workload, round, role, mask) 的真實量測：策略選完才揭露，重複查詢標為 offline replay，按完整試驗成本計分。API 互動 runs 永遠重新執行。
- 只用模擬的方法（unchanged、retry1、sim_rank、best_single、greedy、stress_greedy）不做 test，直接確認其選擇。用真 trace 的方法（queue_wait、crisp、uniform、br_ts、gp_ei、surrogate、reflow）第 1 輪的事故 probe 計入預算。
- 標籤：所有方法鎖定後，對每個被鎖定的 mask 量測第 11 輪凍結驗證對；標籤只給評估器。

## 主要比較（唯一的預先指定比較）

- Reflow vs sim_rank（實驗室既有的模擬器推薦），held-out synthetic test 24 jobs。
- 指標：每 job 最終獨立確認是否達標（確認輪匯總後最差群 W ≥ τ），分母含刻意無解 job；另列經驗可行子集（任一方法鎖定的方案在標籤對上達標）。
- 以 job 為單位配對 bootstrap 10000 次，報差值、95% 區間、分子分母與 seeds。只有區間排除 0 才能宣稱方向性優勢。

## 次要指標

supported 數與 coverage、誤背書（supported 但標籤未達標）、每 1000 單淨救回與退步、首次達標所用試驗數（無則截尾為 T+1）、量測牆鐘、變更點數、orphan worker-seconds、attempts、成功 p95、預測增益 MAE、P(pass) Brier、與最強基準的差。oracle（budget 3，每個合規 mask 三次獨立重複，第 21–23 輪）給經驗上界與 regret。

## 不做的事

不刪失敗 job、不在看過 test 後改效用、門檻、族群或標籤規則；平手或更差直寫並分析機制。
