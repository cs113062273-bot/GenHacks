# Reflow 選題、證據與交接紀錄

2026-12-12 · GenHacks · AI, Agentic Systems, Cybersecurity, and Dev Tools

## 決定

保留 research.txt 的微服務干預問題，放棄面面俱到的 FaultLab 診斷平台。以一個明確決策定義產品。結帳流量爆增時，工程師該改哪幾個設定，才能在可接受的變更成本內讓兩波訂單都及時完成？失敗重試造成的連鎖負載可參考 [Google SRE](https://sre.google/sre-book/addressing-cascading-failures/) 和 [USENIX 的事故彙整](https://www.usenix.org/publications/loginonline/metastable-failures-wild)。實際使用者價值仍需透過操作測試與獨立服務實驗佐證。

### 賽制與機會成本

[GenHacks 首頁](https://genhacks-open.devpost.com/) 說明主辦方希望不同程度的學生都能創造新作品。[Rules](https://genhacks-open.devpost.com/rules) 允許年滿 13 歲的學生單人參賽並使用 AI 工具與開源資源，須列在專案說明。作品須於賽期開始後開發。起始時間依 Rules 的 11/1 17:00 ET 比 [Schedule](https://genhacks-open.devpost.com/details/dates) 午夜保守，這次從零開發晚於兩者。截止為台北 2026-12-27 06:00。無指定付費平台，須交專案頁、程式碼連結、三分鐘以內可嵌入 YouTube/Vimeo 的影片並列隊員。這輪不做影片。主辦方先分軌評分、再選全場前三，可調換賽道。學生資格、所在地標準例外與領獎方式仍須依個人情況確認。未查得明文同分決勝或台灣收款細節。

四項各 25%。Impact 以每千單淨救回及退步數揭露使用者影響。Technical execution 以固定樣本重算、真服務量測及預測偏差證明。Creativity 以最便宜可行組合、反例及預算內選擇下一次實驗表達。Presentation 讓第一次使用的人切換前後、看到一筆訂單與不成立的情境。沒有用 UI 精美度替代任何一項。這些是產品推論，官方沒有逐項指定指標。

[當屆 Gallery](https://genhacks-open.devpost.com/project-gallery) 查閱時未發布。沒有核實同一系列歷屆主獎，討論頁也沒取到可靠補充。外部標竿採 [GitLab Transcend 官方得獎評語](https://gitlab-transcend-june-2026.devpost.com/updates/44639-winners-announcement-gitlab-transcend-hackathon-how-the-community-built-on-orbit)。CrossCut 的強點是將圖分析變成能少跑哪些測試的具體決策。其效果是主辦方描述，沒有在本機重測。主辦者的 [Dextera](https://devpost.com/software/dextera-jmp8w6) 是另外一場作品，能參考其機構與操作的對應，未推定硬體加分。

|競爭方向|最強替代與證據|取捨|
|---|---|---|
|套件升級|[uv](https://docs.astral.sh/uv/reference/internals/resolver/) 已能依版本、標記分叉與相依不相容做約束求解|要主張超越需測執行相容性及遷移代價，難用 resolver 成功率代表使用者收益|
|資料修復|[SQLMesh](https://sqlmesh.readthedocs.io/en/stable/concepts/plans/) 已支援局部 restatement 與級聯重算|更細粒度的資料影響追蹤仍有價值，但需跨 SQL 方言及業務真值|
|程式變更或 agent 安全|GitLab 同場已有大量程式影響分析，使用者也已有 agent 方向的經驗|差異需新的獨立可驗證成果，避免把既有工作移入本賽|
|GPU 調度、健康或硬體|單卡可精測單機效能，無跨卡現場與臨床資料|外推成本比可控制的雙分支試驗高。沒有證據顯示其他賽道競爭較弱|
|故障修復|閉環有強競品，但可在同一台機器控制到達與故障，觀察組合失敗與決策反轉|以結帳為固定測試床，證明同等實驗預算下能否改善決策。代價是不能宣稱任意拓撲通用|

### 哪些能力已有人做

|直接比較|查閱深度及對設計的影響|
|---|---|
|[Sage](https://people.csail.mit.edu/delimitrou/papers/2021.asplos.sage.pdf) §§3–7|查閱方法、actuation、驗證與限制。CBN + graphical VAE 生成反事實，先服務再資源，§4.2 已逐次加入最大降延遲服務。多點退化並非空白。故必設逐步加入 baseline，另量多動作交互項與實驗次數。|
|[CRISP](https://www.usenix.org/system/files/atc22-zhang-zhizhou.pdf) §§5–7 與附錄|由最後結束子節點反走、聚合多條 critical calling context tree。時鐘與未記錄同步點限制推論。記錄 client 分支結束、實際等待與晚到工作，不能相加平行跨度。|
|[Slowpoke](https://www.usenix.org/system/files/nsdi26-xie.pdf) §§3–7|以協調暫停與瓶頸等價轉換推斷 throughput。固定資源假設、共享資源及動態調整是限制。這裡針對時限、重試和失敗率，不能直接比較誤差百分比。|
|[Backoff Lab](https://github.com/qsxustc/backoff-lab)|檢視公開原始碼、模型說明及截圖。已有策略對照、個別客戶回放。其文件描述無排隊的容量拒絕。本作追到佇列、並行分支、DB 和未被 caller 等待的工作。|
|[Stability Sim](https://github.com/marcbrooker/stability-sim)、[Breakscale](https://github.com/workersio/breakscale)|公開產品說明已有負載、故障及拓樸互動。前者在通用建模更廣。本作預先固定六服務，能對一筆 missed order 列出所有可救回方案，並驗證最小成本。|
|[Grafana Tempo](https://grafana.com/docs/grafana/latest/datasources/tempo/service-graph/)、[Bits](https://docs.datadoghq.com/bits_ai/bits_remediation/)、[Dynatrace](https://docs.dynatrace.com/latest/intelligence/sre-agent)|查閱文件與 Tempo 截圖。服務圖、調查與修復建議均已有產品。選用兩支固定位置的 3D 佇列與同尺度 A/B 時間軸，讓人能看出未恢復的下游。未操作付費服務。|
|[Netflix concurrency-limits](https://github.com/Netflix/concurrency-limits)、[Steadybit](https://docs.steadybit.com/concepts/actions)、[k6](https://grafana.com/docs/k6/latest/using-k6/scenarios/concepts/dropped-iterations/)|已有適應性併發限制、情境驗證與負載工具。這裡要求將 generator 遺漏留在分母，使用同樣的逐單輸入校正規劃。|
|[BOCS](https://proceedings.mlr.press/v80/baptista18a.html)、[BoTorch](https://botorch.org/docs/tutorials/discrete_multi_fidelity_bo)|離散組合優化與多資訊源 KG 均有先例。本案提出的假設限於用排隊投影加配對殘差、分開確認，能否在真服務上更少誤判。|

沒有重現學術系統或獨立證實商業產品優劣。只以可控制的自建 baseline 報數字。線上規劃器、訓練與後端量測規格見 [backend_prompt.md](../backend/specs/backend_prompt.md)。

## 實驗結果

使用 target 95%，每波與全程都達標才算一次成功，預算 5 點。每組固定選擇後才載入評估 seed，無條件保留失敗。三組分母含義不同，不能合併。結果全為模擬，沒有正式環境效能或真人操作成績。

|策略|五組預設換種子 [60 組](simulation.json)|參數偏移 [36 組](transfer.json)|Azure 時序 [28 組](azure-results.json)|
|---|---:|---:|---:|
|不變更|12|0|0|
|單措施或不變更|23|6|0|
|逐步貪婪|40|18|未測|
|完整枚舉，依原輸入排序|40|22|3|
|壓力情境逐步貪婪|未測|26|4|
|壓力情境完整搜尋|未測|27|4|

1. 五組各 12 對，合計 44,320 筆。貪婪與完整枚舉皆用平均 2.57 點，分別有 29,523 和 29,479 筆準時。過載預設兩者皆 0/12。這促成額外的壓力分析。
2. 第二套按 tests/transfer.mjs 固定亂數生成 36 組。8 個變體透過改變流量 ±10%、Payment 與 Stock DB 平均時間各 ±15% 和 seed 排序。測試用另一獨立種子與區間內連續偏移。壓力搜尋 21,597/25,157 筆準時，平均 4.81 點，壓力貪婪 21,391 筆及 4.78 點。多達標一組不構成普遍優勢。相對不變更，壓力搜尋救回 17,174 筆，也使 4 筆退步。
3. Azure 28 段換服務種子。兩種壓力法均 13,813/20,159 筆準時、平均 4.18 點、救回 12,619 並退步 2 筆。兩者都只 4/28 達標。這是刻意保留的失敗證據。單一方法可能大幅增加成功量卻未滿足每波門檻。匯入時間固定，壓力測試中的流量維度由不同亂數取代。方法間模擬評估次數不同，沒有證據支持節省真實實驗成本。

主案例特意用來看出組合效果，不能當盲測。seed 271、601 單中按序為未變更 125、只延長嘗試 204、只增加 Payment 容量 141、兩者並用 589。差分交互項 369。九個更便宜的方案都沒通過。固定兩個變更後另十二個 seeds 有 11 次通過，但加入服務時間偏移只有 5/8。壓力排序偏好再丟棄 stale work，最差兩情境平均由 40.4% 升到 81.9%，達標次數仍 5/8。預設案例的成功訂單 p95 反而從 244 ms 上升到 327 ms，正是不能唯 p95 論的原因。

## 資料歸屬與重現

[Microsoft Azure Functions Invocation Trace 2021](https://github.com/Azure/AzurePublicDataset/blob/77ed9f007086c68a9780a2091a1259523fef508d/AzureFunctionsInvocationTrace2021.md)，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。Yanqi Zhang、Íñigo Goiri、Gohar Irfan Chaudhry、Rodrigo Fonseca、Sameh Elnikety、Christina Delimitrou、Ricardo Bianchini，[Faster and Cheaper Serverless Computing on Harvested Resources](https://www.microsoft.com/en-us/research/publication/faster-and-cheaper-serverless-computing-on-harvested-resources/)，SOSP 2021。

原資料提供者已修改時間戳。總 README 與該資料專頁單位不一致，採專頁與兩週範圍吻合的秒。從 1,980,951 列以 end_timestamp 減 duration，不保留 ID。每半日取首 480 秒，時間除 20、轉毫秒向下取整並排序。28 段全保留，預設 Azure 案例按長度取較低中位數，為第 24 段。這些是跨服務彙總、時間壓縮的到達型態，沒有真實結帳結果。下載該頁 RAR，解出同名 txt 後用 python tests/azure.py <path> 可重建 docs/azure-windows.json。其餘固定輸入均為本次原創合成案例。

## 下輪審計

確認獨立 HTTP runner 的時間來源、分母、重試及無假成功，檢查 hidden regime、holdout、消融與最強等預算 baseline。高優先風險是模擬失配、評估標籤洩漏、固定拓樸的外推以及觀察者負載。尚未做外部使用者研究、實際 production replay 或後端效能宣稱。
