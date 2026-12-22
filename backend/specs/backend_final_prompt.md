# 給 Claude 的最後修正單

先處理會造成副作用與混用證據的兩件事。保留歷史量測、凍結計畫、原始 `docs/ob-loop.json`、`docs/evidence`、`data/ob` 和 blind2 原檔。下列都是當前分支的實作任務。只動後端和必要測試。不要重選事故、重新計算提交分數、改判 66 次結果、開啟 guided、commit 或製作影片。

## 1. P0 付款在上游執行後若回應遺失，禁止重送

`backend/ob/cmd/obmesh/main.go` 的 `(*route).call` 約第 228 行會對任何 `codes.Unavailable` 重試。現有 `attempt` 僅在本代理自己拒絕、還沒呼叫 `r.conn.Invoke` 時才會設 `aborted=true`。本專案提供的是「轉送前拒絕可重試」。將迴圈尾端退出條件改為下列已在 Go overlay 測過的條件。不要用錯誤文字、狀態碼、耗時或 UpMs 為零來猜測是否送達。

~~~go
if !res.aborted || ctx.Err() != nil {
    break
}
~~~

- `tests/audit_retry.ps1` 原版在記憶體內模擬上游已經處理、回應卻遺失。Charge、ShipOrder 和 SendOrderConfirmation 在啟用重試時都會出現兩次 dispatch 且最後 OK。這是策略測試。66 次資料裡沒有啟用 ShipOrder 重試。先在目前版本跑紅燈，再用 `-Candidate` 看修正的結果。改完以不帶參數的版本全綠為準。這個測試沒有連線到任何支付業者。
- 只於前置拒絕時沿用既有次數上限。非同步郵件使用同一個 call。不要將已確認完成與未知結果合併統計。保留後端模擬的 pre-dispatch 情境，明確標示副作用未知的外部錯誤不支援自動重試。對新量測把 `attempts`、`preDispatchRefusals`、`forwarded`、`unknownOutcome` 分開記錄，保留原欄位。非同步接受、送達、失敗要分開。
- `model.fit` 不能只憑 Unavailable 推論可安全重送。若規劃器拿不到可信的前置拒絕資訊，禁掉非冪等方法的 retry 候選，或僅允許支援此保證的代理自動攔截，並在輸出寫明限定範圍。不得把 injector 的隱藏參數當作觀測欄位。觀測可以使用由代理實際路徑產生的送出事件。與舊版資料和回放分開版本化。
- 更新 Policy.Retry 註解、動作說明與測試。勿宣稱 queue 有持久送達保障。現有程式為背景 goroutine。不得把它延伸成 EmptyCart 的通用非同步保證，因為晚到的清空會影響新購物車。

~~~powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tests/audit_retry.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File tests/audit_retry.ps1 -Candidate
~~~

## 2. P0 凍結計畫與量測必須同源

`backend/ob/measure.py::run` 見到 meta.json 就直接回傳，`loop.py::report` 又把新 plan 的條件接到同 ID 舊資料上。獨立審計確認現有 66 筆都匹配，以下是防止往後製造錯誤結論的必要修正。

1. 每次量測用獨立 experiment 目錄與 manifest，記錄版本、上游 commit、工具與執行檔版本、seed、秒數、deadline、rate、完整條件、policy、fault、plan digest。凍結後禁止原地寫回 plan、觀測與校準。重跑需明確的新輸出位置，不能默認改寫已發表的 docs。
2. 續跑命中已存在資料時，比對 manifest 與現有 meta 的完整配置，核對訂單與呼叫數、ID 唯一、窗口完整和所有群組非空。任何不同停止，附指出該筆與欄位。報告端也須獨立驗證 plan／digest／meta.condition／實際設定／版本。缺資料要顯示 incomplete，不能用部分分母輸出完整結果。舊資料透過明確的歷史讀取路徑查驗。
3. 在暫存目錄做回歸測試。保持 condition ID 相同，分別改 mask、seed、注入值、deadline、plan digest，截短 orders 或 calls，必須被攔下。完整一致的重啟可命中，不新增量測。禁止在真實紀錄上做負例。
4. 第一次啟動需要 gRPC readiness 與可辨認的暖機，不只檢查 TCP。catalog-currency / incident-none-0 的 46 筆 SETUP_Unavailable 仍保留在歷史分母。新資料分列 offered、setup 失敗、已發出 PlaceOrder、成功且準時。若再出現 setup 失敗，保留該輪並標記環境異常，同時列出含／不含 setup 的分母，禁止偷偷重抽。
5. `ob/setup.ps1` 在每個 native build、git apply、npm ci、pip、dotnet publish 之後檢查 LASTEXITCODE，失敗不得輸出 built。清空機器上可重建的判準是七服務各有可執行檔或依賴、通過測試訂單，並可正常停止。勿以本機快取存在當作此判準。

## 3. P1 讓規劃器對輸入限制誠實

- `read_share` 實際作用到整條 shipping route，包含 ShipOrder。保留舊數值，將顯示名稱更正為 catalog、currency、shipping 慢呼叫比例。若要限制為讀取，須同時改 simulator 與 mesh，另外凍結新版，不能沿用舊標籤。
- `model.py` 現在每個 item slot 各算首次 cache 填充，與代理按方法加請求 bytes 跨 slot 共用不一致。特別是運費換匯金額不只由幣別決定。新模型按同一個方法的實際鍵跨 slot 共用，只有成功回覆後可命中，用 call log 比對 hit rate。沒有證據時註明近似。方法順序的計數相符並不能證明同一時間線相符。
- 計畫的 24 次 draw 結果只顯示為預測。沒有獨立實測，或任何必要群組確認未過，禁止對外顯示已驗證。物流案例凍結的 24/24 與兩次未達標必須一直都看得見。P10–P90 原始覆蓋與另外擴張 ±0.5 個百分點的覆蓋分欄輸出，不准合稱為校準度。
- 上述修正完成後，先跑獨立審計與既有套件，另用新目錄做一次小規模原生煙霧測試。交付變更檔、紅綠測試結果、尚未處理的風險及原始紀錄是否保持。既有資料只證明歷史版本，修正後若沒有重新量測，明寫尚未重新量測。不要追加長時間研究來取代這些修正。
