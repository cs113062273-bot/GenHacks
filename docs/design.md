# Reflow · 桌面版產品審查

2026-12-19 · 自行操作審查

**保留結帳事故這個題目。主角是同一筆訂單，可以被救回，也能在加壓後再次失敗。** [GenHacks](https://genhacks-open.devpost.com/) 把影響、技術執行、創意、表達各列為四分之一。選 Dev Tools 有直接對應。工程師要判斷哪個方案值得採用，以及何時該放棄。這個決策讓第一次接觸的人也能從結帳成敗理解題目。

[Datadog Service Map](https://docs.datadoghq.com/tracing/services/services_map/) 和 [Grafana Service Graph](https://grafana.com/docs/grafana/latest/datasources/tempo/service-graph/) 已能呈現依賴關係與瓶頸。這次沿用[前期競品分析](decision.md)，把設計重點放在可操作的前後對照，沒有主張全面領先。同屆[作品牆](https://genhacks-open.devpost.com/project-gallery)查閱時未公開。沒有依評審職稱推測個人偏好。

| 原版的問題 | 實際改動與查驗 |
|---|---|
| 六個節點太相似，切換後看不出誰被救回 | [事故](screens/lab.png)裡付款卡升高，重試形成回圈。[修復](screens/recovered.png)後堆疊下降，原位訂單換色。每層代表至多一個工作池，軌道上的動態符號表達呼叫活動。 |
| 圖與明細分離 | 點時間軸上的[第 416 筆](screens/order-detail.png)，能對照三次付款遭拒與修復後 257 ms 完成。回到地圖會保留時間與選取。 |
| 通過一次讓人誤以為修復已經足夠 | [Break this plan](screens/pressure.png) 逐步改變條件。選一欄就能回放該欄最弱的一輪，定位[哪一波失敗](screens/pressure-orders.png)。各欄可能有不同訂單數，同列固定的是模擬種子。 |
| 斷線時 Sandbox 空白，實測資料很難找到 | [離線對照](screens/sandbox.png)標明既有案例。另一套商店的[購物車比較](screens/matched.png)只畫結果改變的訂單，原本準時卻退步的也能逐筆查。 |
| 桌面高度改變會截斷操作 | 讓側欄依剩餘高度分配六個選項。檢視[小視窗](screens/compact.png)、[寬螢幕](screens/wide.png)、縮放、平移、2D、還原、鍵盤與報告匯出。 |

## 風險與交付邊界

- [規則](https://genhacks-open.devpost.com/rules)要求學生身分、年滿 13 歲，並揭露工具與開源資源。個人資格未核實。台北時間 2026-12-27 06:00 截止。投稿頁、程式碼連結、團隊名單和可嵌入的三分鐘內影片屬正式提交事項，這輪沒有製作影片或投稿。
- 瀏覽器畫面經本機 Chrome 操作。沒有外部受試者。舊版代理的歷史量測與新模擬分開，未重跑整套服務。新版代理已通過記憶體內重試測試，參見[修正紀錄](../backend/REMEDIATION.md)第 11 節。
- 仍需確認第一次使用的人能否自行找到壓力測試，指出哪一波沒達標。這是我認為最有價值的下一輪試用題目。

## Original interaction decisions

The operator needs to see where retries accumulate, compare remedies under identical arrivals and challenge the apparent winner. I discarded the KPI strip and floating topology cards because they forced the user to match two sets of numbers by eye. The queue itself is the bar chart.

```
Reflow    lab / plans / sandbox                 help   export
scenario + workload                A/B   | on-time yield and net change
                                          | intervention switches
projected service network + queue heights | budget and target
                                          | compare action
time cursor and aligned traces            | order evidence
```

Left alignment, Manrope for titles and totals, IBM Plex Sans for controls and data. Porcelain #f6f8fa, graphite #192330, signal orange #ed5627, mint #00866b, steel #637080, white #ffffff. Warm saturation indicates congestion, green indicates improvement. Counts and text carry meaning independently.

One fixed checkout call graph, read left to right. Orthographic projection preserves height as a queue scale across depth. Stable ranks and a common camera for both runs avoid losing the fan-out. HTML controls keep type sharp and accessible. The timeline and order table retain precise comparisons even when the queue encoding saturates. The fallback is a labeled planar graph. The default timeline keeps one mark per order. Alternate D3 plots show retry rates, on-time shares and queue depth. No force layout, map search or minimap for six named services. Replay is user controlled. Static inspection remains possible at every frame. JSON carries source IDs, inputs, results and provenance. Markdown carries the handoff.
