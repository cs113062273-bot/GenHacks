# 給 Claude 的下一次實作任務

直接修改後端並交付測試。先完成第一部分，再加第二部分的獨立候選策略。不要再跑一輪 blind2，不要追加實測追顯著。保留前端、API v1、原始資料與所有既有報告。從根目錄讀 backend/AUDIT-v2.md、backend/bench/PROTOCOL-v2.md 與 backend_prompt.md 的原始約束。禁止 computer-use、付費 API、影片和自動 commit。

## 先保留可重播的版本

在修改前執行 backend/bench/check_blind2.py。依 data/bench2/freeze-blind2.json 的 files 建立唯讀來源快照到 data/bench2/archive/blind2-source，路徑規則同 check_blind2.py。另存 lab.exe、src/engine.ts、contracts/project.mjs、contracts/wire.ts、依賴鎖檔和審計腳本。逐檔比對，不覆蓋已存在而不同的檔案。後續改工作樹時保留凍結 manifest 原文。將舊版重播指令指向隔離副本，避免把修改後的程式當成原本盲測版本。

## 1. 先交付可上線的正確性修正

### 1.1 統一方案證據

在 backend/reflow/jobs.py 將 measured_tests 和最後組裝 tests 的兩段程式合成單一純函式 exploration_evidence(rounds, mask)。

- 只取 phase == "test" 且有 measured 的輪次。把量測對拆成 (m, quality_ok)。候選 mask 相符時加入 m.cand，查詢 mask 0 時另加入 m.base。A/A 的兩臂各保留一次，記下 role 及 round。無效或不合格測量保留紀錄但不能算成功、反例或先前有效探索。
- 提前停止、驗證領先者、最終 design.verdict(tests=...) 三處都從此函式取得資料。傳給 verdict 的每個項目用 {"cand": arm, "ok": quality_ok}。不要把基準臂當成非零方案的證據。判定不讀預測、KG 或標籤。
- 保留原本的缺失處理。對有合格或不合格實測紀錄的確認，交給 design.verdict，planned 維持原定 C。若沒有任何可序列化的確認紀錄，維持 job.status="failed"、decision=null 和明確訊息，避免破壞前端要求 completed 必須有確認紀錄的契約。不補量。

### 1.2 讓使用者知道為何換案

在第一次進入 confirm 時，固定這一刻的摘要，用 design.lock(summary) 算全體領先者，另由合格證據篩選 safe 集合並依 design.order_key(row, "utility") 排序。寫入 rounds/{t}/decision.json 的 lockContext，再複製到最終 decision.json 的旁檔 lock.json。勿增加 strict wire job 欄位。

記錄 requestedMask、initialLeader、leaderBeforeLastTest、globalLeader、eligibleMasks、lockedMask、lockReason、testedBeforeLock、validTestRounds、pPassAtStart、pPassAtLock、utilityGap。兩個 pPass 都針對最終鎖定的同一 mask。utilityGap = globalLeader.utility − locked.utility。無值用 null。唯一的對外文字來源為 Trial.reason，由鎖定分支產生，確認期間禁止更新後驗。

| 分支 | 傳給前端的英文說明 |
|---|---|
| paired | Testing the selected plan once against the incident. |
| 提前停止 | This plan ranked first among the plans that passed every valid test and met the probability threshold. |
| 用完探索預算後改鎖未探索方案 | The final update changed the leading plan. These confirmations are its first direct tests. |
| 一般鎖定 | This plan had the highest estimated utility after exploration. |

遇到提前停止且 globalLeader 不同，補上更高分方案的名稱，以及它缺少測試或未滿足哪項門檻。不要固定套用最高效用文案。加入實際確認序號和分母。pPass 以預估單輪達標率命名，和最終背書分開。

### 1.3 修等待和取消

在 ensemble.build 的每次 project 前後檢查目前 job 的取消事件，取消就停止排入其他種子。將 projection._call 改成可取消的 Popen，管線需持續排空，逾時或取消時只終止自己建立的子程序並 wait 回收。保留未傳取消事件的呼叫相容性。api.py 在首次投影返回後、submit 前再次檢查 request.is_disconnected()，若已斷線就不提交。斷線檢查仍有競態，不可宣稱完整冪等。測試慢投影、取消、另一個工作正常啟動與舊 ID 再取消。不得以全域掃描終止 Node。

## 2. 讓下一次探索有明確用途

新增獨立策略模組與離線評估入口。既有 v2 預設保持可用。第一部分的證據判定共用。第二部分只在新策略開關啟用，先不改產品線上預設或 wire enum。

**快速基準** 複用 run2.run_ens_rank 的空觀測 GP、24 個規劃種子和 design.lock。只做兩對確認。它和現有 paired 單對模式分開。將核心選案移入 reflow 層，由 bench 呼叫，產品碼不反向 import bench。

**有條件探索** 先實測跨種子領先者。使用 search 的預算 T，預留 C = confirm_rounds(T)，最多 T−C 次探索。以每次觀測後的後驗重新執行以下決策。比較候選時使用完整精度與既有 tie break，不針對案例設特例。

1. 在預算內排除已有有效反例的方案，因為現行 verdict 已禁止背書這些方案。其餘集合記為 E。若 E 空，按全體效用選最高者進入確認，保留反例，絕不繞過判定。
2. 令 L 為 E 中最高效用者，S 為 E 中有合格實測、所有有效測量均達標、pPass ≥ STOP_P 的最高效用者。若還有探索額度且 L 尚無合格觀測，優先量 L，再更新。不要僅因 S 存在就跳過分數更高的 L。
3. 若 L = S，停止探索並確認。若 L 已量過且尚未達提前停止條件，使用既有 ensemble.knowledge_gradient，限制可選動作到 E，終端效用也在 E 上取最大。最大 KG < KG_MIN 則直接確認 L，否則量 KG 最大者。每次嘗試都扣額度，品質失敗不能額外加輪。
4. 額度耗盡時，依 E 中的當前最高效用鎖定，記錄是否探索過。固定方案後才讀確認，確認期間不能再換案。離線策略比較都以 T−C+1 到 T 的相同輪次確認，提前停下只省探索，不能因此取得不同確認種子。與歷史 v2 的結果分表。
5. 這是待驗證假設。不要把已知的 mask 11 寫成答案。若重播缺少某個 (工作、輪次、mask、順序) 的整對紀錄，輸出 missing_pair，該路徑停止。不得挪用標籤、其他輪或模擬值補洞，不得只報能完成的子集勝率。

## 3. 直接寫成回歸測試

| 測試輸入 | 必須得到的結果 |
|---|---|
| 合格探索中基準跌破目標，候選為非零，最終鎖 0，兩次確認都達標 | 禁止 supported。相同失敗來自品質不合格對時，不當作有效反例 |
| 已測 S 的效用 3.034、pPass 0.960，未測 L 為 3.061、0.969，剩一探索額度 | 原策略如鎖 S，文字限於合格集合。新策略下一動作測 L，結果回來後才能選案 |
| 同上，交換 mask、交換輸入順序、改成完全同分 | 按分數及既有 tie break，無 mask 常數或遍歷順序依賴 |
| 最後測 A 後 B 反超，沒有剩餘額度 | 可以鎖 B，testedBeforeLock 為 false，仍完成 C 次確認 |
| 三次連續無效探索、確認缺失、兩次確認方向相反 | 不能虛構成功、加輪或錯誤背書 |
| 第 3 個規劃種子期間取消 | 不啟動第 4 個子程序，工作槽釋放，另一 ID 可用 |
| 客戶端於首次投影時斷線 | 檢查到斷線時 submit 呼叫數為零 |
| 快速基準與現有 ens_rank | 36 個工作重播選案逐案相同，均只用兩次確認 |

執行非測試床 pytest、新增策略單元測試、npm run build 和離線契約測試。所有測試夾具只進測試目錄。交付變更檔案、執行指令、測試數、缺失的重播路徑與未驗證項目。無需先做另一場六小時量測。下一次盲測須另建全新切分，主比較先鎖定相對快速基準的邊際價值，確保候選策略值得多花量測時間。
