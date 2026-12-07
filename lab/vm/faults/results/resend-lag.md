# 條件消失後 Alertmanager 拿掉 alert 的延遲（`resend_lag.py`）

由 `python3 lab/vm/faults/resend_lag.py` 從 `results/faults-*.jsonl` 產生。定義見腳本檔頭：事件＝vmalert 自己的 `/api/v1/alerts` 裡某條 alert（不含 Watchdog）由 firing 變成不是 firing 的那一筆取樣；lag＝Alertmanager active 清單第一次沒有這條 alert 的取樣時間減掉事件那一筆的時間（同一筆就不見算 0）。時間是牆上時間、每 5 秒一筆，誤差約 ±5 秒；檔案內時間從 warmup 開始算。

## 每個事件

| 檔案 | 階段 | alert | vmalert | 事件取樣（秒） | Alertmanager 不見的取樣（秒） | lag（秒） | 到下一筆取樣（秒） |
|---|---|---|---|---|---|---|---|
| faults-rf1.jsonl | warmup | EventsTooLowDocParam | default | 243.4 | 243.4 | 0.0 | 8.3 |
| faults-rf1.jsonl | warmup | EventsTooLow | default | 251.7 | 251.7 | 0.0 | 5.0 |
| faults-rf1.jsonl | warmup | EventsTooLowRealParam | default | 266.7 | 266.7 | 0.0 | 5.0 |
| faults-rf1.jsonl | vmstorage-3-down | EventsTooLowDocParam | default | 472.6 | 472.6 | 0.0 | 4.9 |
| faults-rf1.jsonl | vmstorage-3-down | EventsTooLow | default | 485.8 | 485.8 | 0.0 | 5.0 |
| faults-rf1.jsonl | warmup | EventsTooLowDocParam | resend3m | 243.4 | 243.4 | 0.0 | 8.3 |
| faults-rf1.jsonl | warmup | EventsTooLow | resend3m | 251.7 | 251.7 | 0.0 | 5.0 |
| faults-rf1.jsonl | warmup | EventsTooLowRealParam | resend3m | 266.7 | 266.7 | 0.0 | 5.0 |
| faults-rf1.jsonl | vmstorage-3-down | EventsTooLowDocParam | resend3m | 472.6 | 472.6 | 0.0 | 4.9 |
| faults-rf1.jsonl | vmstorage-3-down | EventsTooLow | resend3m | 485.8 | 485.8 | 0.0 | 5.0 |
| faults-rf1b.jsonl | warmup | EventsTooLowDocParam | default | 220.0 | 220.0 | 0.0 | 8.3 |
| faults-rf1b.jsonl | warmup | EventsTooLow | default | 233.3 | 233.3 | 0.0 | 5.0 |
| faults-rf1b.jsonl | warmup | EventsTooLowRealParam | default | 248.3 | 248.3 | 0.0 | 5.0 |
| faults-rf1b.jsonl | readonly-on | Heartbeat | default | 516.6 | 516.6 | 0.0 | 5.0 |
| faults-rf1b.jsonl | readonly-off | EventsTooLowDocParam | default | 584.8 | 584.8 | 0.0 | 5.0 |
| faults-rf1b.jsonl | readonly-off | EventsTooLow | default | 598.1 | 598.1 | 0.0 | 5.0 |
| faults-rf1b.jsonl | readonly-off | EventsTooLowRealParam | default | 613.1 | 613.1 | 0.0 | 5.0 |
| faults-rf1b.jsonl | vminsert-down | Heartbeat | default | 918.5 | 918.5 | 0.0 | 5.0 |
| faults-rf1b.jsonl | vminsert-down | EventsTooLowDocParam | default | 985.2 | 985.2 | 0.0 | 5.0 |
| faults-rf1b.jsonl | vminsert-down | EventsTooLow | default | 998.5 | 998.5 | 0.0 | 5.0 |
| faults-rf1b.jsonl | vminsert-down | EventsTooLowRealParam | default | 1013.5 | 1013.5 | 0.0 | 5.0 |
| faults-rf1b.jsonl | vminsert-down | CondAlive | default | 1118.5 | 1118.5 | 0.0 | 5.0 |
| faults-rf1b.jsonl | vminsert-down | ItemUp | default | 1118.5 | 1118.5 | 0.0 | 5.0 |
| faults-rf1b.jsonl | warmup | EventsTooLowDocParam | resend3m | 220.0 | 220.0 | 0.0 | 8.3 |
| faults-rf1b.jsonl | warmup | EventsTooLow | resend3m | 233.3 | 233.3 | 0.0 | 5.0 |
| faults-rf1b.jsonl | warmup | EventsTooLowRealParam | resend3m | 248.3 | 248.3 | 0.0 | 5.0 |
| faults-rf1b.jsonl | readonly-on | Heartbeat | resend3m | 516.6 | 516.6 | 0.0 | 5.0 |
| faults-rf1b.jsonl | readonly-off | EventsTooLowDocParam | resend3m | 584.8 | 584.8 | 0.0 | 5.0 |
| faults-rf1b.jsonl | readonly-off | EventsTooLow | resend3m | 598.1 | 598.1 | 0.0 | 5.0 |
| faults-rf1b.jsonl | readonly-off | EventsTooLowRealParam | resend3m | 613.1 | 613.1 | 0.0 | 5.0 |
| faults-rf1b.jsonl | vminsert-down | Heartbeat | resend3m | 918.5 | 918.5 | 0.0 | 5.0 |
| faults-rf1b.jsonl | vminsert-down | EventsTooLowDocParam | resend3m | 985.2 | 985.2 | 0.0 | 5.0 |
| faults-rf1b.jsonl | vminsert-down | EventsTooLow | resend3m | 998.5 | 1165.6 | 167.1 | 5.0 |
| faults-rf1b.jsonl | vminsert-down | EventsTooLowRealParam | resend3m | 1013.5 | 1213.9 | 200.4 | 5.0 |
| faults-rf1b.jsonl | vminsert-down | CondAlive | resend3m | 1118.5 | 1118.5 | 0.0 | 5.0 |
| faults-rf1b.jsonl | vminsert-down | ItemUp | resend3m | 1118.5 | 1118.5 | 0.0 | 5.0 |
| faults-rf2.jsonl | warmup | EventsTooLowDocParam | default | 210.0 | 210.0 | 0.0 | 8.3 |
| faults-rf2.jsonl | warmup | EventsTooLow | default | 218.3 | 218.3 | 0.0 | 5.1 |
| faults-rf2.jsonl | warmup | EventsTooLowRealParam | default | 233.4 | 233.4 | 0.0 | 4.9 |
| faults-rf2.jsonl | vmagent-down | Heartbeat | default | 906.6 | 906.6 | 0.0 | 5.0 |
| faults-rf2.jsonl | vmagent-down | EventsTooLowDocParam | default | 973.3 | 973.3 | 0.0 | 5.0 |
| faults-rf2.jsonl | vmagent-down | EventsTooLow | default | 986.6 | 986.6 | 0.0 | 5.0 |
| faults-rf2.jsonl | vmagent-down | EventsTooLowRealParam | default | 1001.6 | 1001.6 | 0.0 | 5.0 |
| faults-rf2.jsonl | vmagent-down | CondAlive | default | 1106.7 | 1106.7 | 0.0 | 5.0 |
| faults-rf2.jsonl | vmagent-down | ItemUp | default | 1106.7 | 1106.7 | 0.0 | 5.0 |
| faults-rf2.jsonl | warmup | EventsTooLowDocParam | resend3m | 210.0 | 210.0 | 0.0 | 8.3 |
| faults-rf2.jsonl | warmup | EventsTooLow | resend3m | 218.3 | 218.3 | 0.0 | 5.1 |
| faults-rf2.jsonl | warmup | EventsTooLowRealParam | resend3m | 233.4 | 367.4 | 134.0 | 4.9 |
| faults-rf2.jsonl | vmagent-down | Heartbeat | resend3m | 906.6 | 906.6 | 0.0 | 5.0 |
| faults-rf2.jsonl | vmagent-down | EventsTooLowDocParam | resend3m | 973.3 | 973.3 | 0.0 | 5.0 |
| faults-rf2.jsonl | vmagent-down | EventsTooLow | resend3m | 986.6 | 1153.3 | 166.7 | 5.0 |
| faults-rf2.jsonl | vmagent-down | EventsTooLowRealParam | resend3m | 1001.6 | 1202.0 | 200.4 | 5.0 |
| faults-rf2.jsonl | vmagent-down | CondAlive | resend3m | 1106.7 | 1106.7 | 0.0 | 5.0 |
| faults-rf2.jsonl | vmagent-down | ItemUp | resend3m | 1106.7 | 1106.7 | 0.0 | 5.0 |

## 小計

lag 大於一個取樣間隔＝lag 大於事件那一筆到下一筆取樣的時間差；範圍只算這些事件。

| vmalert | 範圍 | 事件數 | 到檔案結束都沒有不見 | lag 大於一個取樣間隔 | 這些 lag 的最小–最大 |
|---|---|---|---|---|---|
| default | 全部 | 27 | 0 | 0 | — |
| default | 不含暖機 | 18 | 0 | 0 | — |
| resend3m | 全部 | 27 | 0 | 5 | 134.0–200.4 秒 |
| resend3m | 不含暖機 | 18 | 0 | 4 | 166.7–200.4 秒 |
